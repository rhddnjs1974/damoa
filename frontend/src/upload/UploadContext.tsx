// 자료 올리기 상태를 앱 전체에서 함께 쓴다(11/15).
// "자료 올리기" 상자, 페이지 어디에나 끌어 놓기, 홈의 과목 카드에 놓기가 모두 같은 흐름을 탄다:
// 폴더 읽기 → 30개씩 나눠 올리기 → 결과 카드. 읽거나 올리는 동안에는 새로 놓기를 막는다.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useMemo, useRef, useState, type ReactNode } from 'react'
import { getConfig, uploadFiles, uploadSorted, uploadViaBlob, type FileItem } from '../api/client.ts'
import { markTranscript } from '../api/enrich.ts'
import { isAudio, MODELS, transcribe, type ModelKey, type TranscribeProgress } from '../enrich/transcribe.ts'
import { chunks, collectDropped, collectPicked, entriesOf, skippedNotice, type Collected, type PickedFile } from './collect.ts'
import type { SortedOutcome, SortedPlan } from './sorted.ts'
import {
  outcomeOf,
  refreshAfterDecision,
  toDropTarget,
  UploadContext,
  type Decision,
  type DropTarget,
  type Place,
  type Progress,
  type Transcribing,
  type Uploaded,
} from './state.ts'

type Job = { files: PickedFile[]; target?: DropTarget }
type AudioJob = { picked: PickedFile; target?: DropTarget }

const MODEL_KEY = 'damoa.whisperModel'
function savedModel(): ModelKey {
  try {
    const v = localStorage.getItem(MODEL_KEY)
    return v && v in MODELS ? (v as ModelKey) : 'small'
  } catch {
    return 'small'
  }
}

// "3주차 강의.m4a" → "3주차 강의 전사본.txt"(같은 폴더 경로). 녹음 원본은 올리지 않는다(11/26 결정)
function transcriptPicked(picked: PickedFile, text: string): PickedFile {
  const stem = picked.file.name.replace(/\.[^.]+$/, '')
  const name = `${stem} 전사본.txt`
  const dir = picked.path.includes('/') ? picked.path.slice(0, picked.path.lastIndexOf('/') + 1) : ''
  const file = new File([text], name, { type: 'text/plain', lastModified: picked.file.lastModified })
  return { file, path: dir + name }
}

// userId: 배포 서버에서 Blob 경로(u/<id>/)를 만들 때 쓴다
export function UploadProvider({ children, userId }: { children: ReactNode; userId: string }) {
  const queryClient = useQueryClient()
  // 화면이 뜨자마자 올리면 설정을 아직 못 받았을 수 있다. 그때 내 PC 방식(서버로 직접)으로 보내면 배포 서버가 500을 내므로
  // (11/15 브라우저 자동 시험에서 찾음) 올리기 전에 설정을 꼭 받아 두고 정한다
  const configQuery = { queryKey: ['config'], queryFn: getConfig, staleTime: Infinity } as const
  useQuery(configQuery) // 미리 받아 두기
  const [notice, setNotice] = useState<string | null>(null)
  const [progress, setProgress] = useState<Progress | null>(null)
  const [batches, setBatches] = useState<Uploaded[][]>([])
  const [reading, setReading] = useState(false)
  const jobSeq = useRef(0)
  const [decisions, setDecisions] = useState<Record<string, Decision>>({})
  const [placed, setPlaced] = useState<Record<string, FileItem>>({})
  const [panelOpen, setPanelOpen] = useState(false)
  const [dropHint, setDropHint] = useState<string | null>(null)
  // 11/26 강의 녹음: 이 브라우저에서 받아 적은 뒤 글자 파일만 올린다
  // 기다리는 녹음과 '도는 중' 표시는 화면 상태가 아니라 ref(놓을 때 바로 이어 받기 위해)
  const audioQueue = useRef<AudioJob[]>([])
  const audioRunning = useRef(false)
  const [transcribing, setTranscribing] = useState<Transcribing | null>(null)
  const [audioModel, setAudioModelState] = useState<ModelKey>(savedModel)
  const audioModelRef = useRef<ModelKey>(audioModel)
  const audioAbort = useRef<AbortController | null>(null)
  const setAudioModel = useCallback((m: ModelKey) => {
    setAudioModelState(m)
    audioModelRef.current = m
    try {
      localStorage.setItem(MODEL_KEY, m)
    } catch {
      // 저장하지 못해도 이번 화면에서는 쓴다
    }
  }, [])
  const record = useCallback(
    (file: FileItem, original?: Place) => {
      const first = batches.flat().find((u) => u.result.file.id === file.id)?.result.file
      setDecisions((prev) => {
        const base = original ?? prev[file.id]?.original ?? (first ? { course_id: first.course_id, week_no: first.week_no } : null)
        if (!base) return prev // 이번에 올린 파일이 아님(과목 화면에서 예전 파일을 옮김)
        if (file.course_id === null) {
          // 다시 분류 안 됨: 판단할 차례로 돌린다
          const rest = { ...prev }
          delete rest[file.id]
          return rest
        }
        return { ...prev, [file.id]: { file, original: base, outcome: outcomeOf(file, base), at: Date.now() } }
      })
      if (first || original) setPlaced((prev) => ({ ...prev, [file.id]: file }))
    },
    [batches],
  )

  const forget = useCallback((fileId: string) => {
    setBatches((prev) => prev.map((b) => b.filter((u) => u.result.file.id !== fileId)).filter((b) => b.length > 0))
    setPlaced((prev) => {
      if (!(fileId in prev)) return prev
      const rest = { ...prev }
      delete rest[fileId]
      return rest
    })
  }, [])

  // 폴더 하나가 여러 요청으로 나뉘어도, 요청마다 결과를 바로 보여 준다. 하나가 실패하면 거기서 멈춘다
  const upload = useMutation({
    mutationFn: async ({ files, target }: Job) => {
      const config = await queryClient.ensureQueryData(configQuery)
      const blobMode = config.upload_mode === 'blob'
      const parts = chunks(files, blobMode ? config.max_request_bytes : Infinity)
      setProgress({ done: 0, total: files.length })
      const job = ++jobSeq.current
      let done = 0
      try {
        for (const part of parts) {
          const before = done
          // 12/8 파일 하나를 저장소로 보낼 때마다 숫자를 올린다(전에는 묶음이 다 끝나야 움직여 0/n에서 멈춘 것처럼 보였다)
          const data = blobMode
            ? await uploadViaBlob(part, userId, target, ({ index, fraction }) =>
                setProgress({ done: before + index + (fraction >= 1 ? 1 : 0), total: files.length }),
              )
            : await uploadFiles(part, target)
          const got = data.results.map((result, i) => ({ result, path: part[i]?.path ?? '', job }))
          setBatches((prev) => [got, ...prev])
          done += part.length
          setProgress({ done, total: files.length })
          try {
            // 놓은 자리에 이어서 할 일(항목에 내 필기로 붙이기 등). 올린 파일은 이미 저장됐으므로 실패해도 남는다
            await target?.after?.(data.results.map((r) => r.file))
          } catch (err) {
            const message = err instanceof Error ? err.message : String(err)
            throw new Error(`파일은 올렸지만 붙이지 못했습니다. 과목 화면에서 다시 붙여 주세요. ${message}`, { cause: err })
          } finally {
            refreshAfterDecision(queryClient)
          }
        }
      } catch (err) {
        const left = files.length - done
        const message = err instanceof Error ? err.message : String(err)
        throw new Error(done > 0 && left > 0 ? `${done}개를 올린 뒤 멈췄습니다(남은 ${left}개). ${message}` : message, { cause: err })
      } finally {
        setProgress(null)
      }
    },
    // 올리다 실패하면 창을 연다(다른 화면으로 옮겨 접혀 있어도 오류를 보게)
    onError: () => setPanelOpen(true),
  })
  const [sortedRunning, setSortedRunning] = useState(false) // 이미 정리된 폴더 올리기가 정한 자리로 넣는 중
  const busy = reading || upload.isPending || sortedRunning
  const mutate = upload.mutate

  // 녹음은 하나씩: 받아 적기 → 글자 파일 올리기(놓은 자리 그대로) → 전사본 표시(사전 교정·출제 암시 카드)
  const mutateAsync = upload.mutateAsync
  const pumpAudio = useCallback(async () => {
    if (audioRunning.current) return
    audioRunning.current = true
    try {
      for (let job = audioQueue.current.shift(); job; job = audioQueue.current.shift()) {
        const controller = new AbortController()
        audioAbort.current = controller
        const name = job.picked.file.name
        const target = job.target
        const left = () => audioQueue.current.length
        setTranscribing({ name, progress: { stage: 'decoding' }, left: left() })
        try {
          const result = await transcribe(
            job.picked.file,
            audioModelRef.current,
            (progress: TranscribeProgress) => setTranscribing({ name, progress, left: left() }),
            controller.signal,
          )
          if (!result.text.trim()) throw new Error('받아 적은 말이 없습니다(녹음이 비었거나 소리가 작습니다)')
          const picked = transcriptPicked(job.picked, result.text)
          const after = async (files: FileItem[]) => {
            await target?.after?.(files)
            if (files[0]) await markTranscript(files[0].id, name, Math.round(result.seconds))
          }
          await mutateAsync({ files: [picked], target: { ...(target ?? {}), after } })
          void queryClient.invalidateQueries({ queryKey: ['processing-pending'] }) // 전사본 본문 AI 교정이 이어진다(11/28)
          setNotice(`'${name}'을(를) 글자로 받아 적어 올렸습니다(${Math.round(result.elapsedMs / 1000)}초 걸림). 녹음 원본은 올리지 않았습니다.`)
        } catch (err) {
          if (err instanceof DOMException && err.name === 'AbortError') break
          setNotice(`'${name}'을(를) 받아 적지 못했습니다: ${err instanceof Error ? err.message : String(err)}`)
          setPanelOpen(true)
        }
      }
    } finally {
      audioAbort.current = null
      audioRunning.current = false
      setTranscribing(null)
    }
  }, [mutateAsync, queryClient])

  const cancelTranscribe = useCallback(() => {
    audioQueue.current = []
    audioAbort.current?.abort()
  }, [])

  // 이미 정리된 폴더 올리기(11/28). 정한 자리로 넣는 파일은 판단 창에 올리지 않는다(사용자가 이미 짝을 확인했다).
  // 서버도 분류 기록을 남기지 않는다. 도중에 실패하면 거기서 멈추고, 자동 분류·녹음도 보내지 않는다(결과 화면이 남은 수를 알린다)
  const sendSorted = useCallback(
    async (plan: SortedPlan): Promise<SortedOutcome> => {
      const outcome: SortedOutcome = { placed: [], auto: 0, audio: 0, error: null, left: 0 }
      const total = plan.assigned.length
      let done = 0
      setSortedRunning(true)
      try {
        if (total > 0) {
          setProgress({ done: 0, total })
          const config = await queryClient.ensureQueryData(configQuery)
          const blobMode = config.upload_mode === 'blob'
          for (const part of chunks(plan.assigned, blobMode ? config.max_request_bytes : Infinity)) {
            const data = await uploadSorted(part, userId, blobMode)
            outcome.placed.push(...data.results.map((r) => r.file))
            done += part.length
            setProgress({ done, total })
          }
        }
      } catch (err) {
        outcome.error = err instanceof Error ? err.message : String(err)
        outcome.left = total - done
      } finally {
        setProgress(null)
        setSortedRunning(false)
        refreshAfterDecision(queryClient)
        void queryClient.invalidateQueries({ queryKey: ['processing-pending'] }) // 사진·스캔 PDF는 필기 인식 차례로
      }
      if (outcome.error) return outcome
      if (plan.auto.length > 0) {
        mutate({ files: plan.auto }) // 지금처럼 자동 분류, 판단 창에서 확인
        outcome.auto = plan.auto.length
      }
      if (plan.audio.length > 0) {
        audioQueue.current.push(
          ...plan.audio.map(({ picked, courseId, week }) => ({ picked, target: courseId ? { courseId, week } : undefined })),
        )
        void pumpAudio()
        outcome.audio = plan.audio.length
      }
      return outcome
    },
    // configQuery는 바뀌지 않는 상수다
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [mutate, pumpAudio, queryClient, userId],
  )

  const send = useCallback(
    (collected: Collected, target?: DropTarget) => {
      const skipped = skippedNotice(collected)
      setNotice(skipped)
      if (skipped) setPanelOpen(true) // 건너뛴 파일 안내도 창에서 본다(창이 닫혀 있으면 아무 반응이 없어 보임)
      const audio = collected.files.filter((f) => isAudio(f.file))
      const rest = collected.files.filter((f) => !isAudio(f.file))
      if (audio.length > 0) {
        setPanelOpen(true)
        audioQueue.current.push(...audio.map((picked) => ({ picked, target })))
        void pumpAudio()
      }
      if (rest.length > 0) {
        setPanelOpen(true) // 어느 화면에서 놓았든 판단 창에서 진행과 결과를 본다
        mutate({ files: rest, target })
      }
    },
    [mutate, pumpAudio],
  )

  const dropFrom = useCallback(
    (dataTransfer: DataTransfer, place?: string | DropTarget) => {
      const target = toDropTarget(place)
      if (busy) {
        setNotice('올리는 중에는 새로 놓을 수 없습니다. 끝난 뒤 다시 놓아 주세요.')
        setPanelOpen(true)
        return
      }
      // 항목은 이벤트 처리 중에 바로 꺼내 둔다(이벤트가 끝나면 비워진다)
      const { entries, files } = entriesOf(dataTransfer)
      setReading(true)
      setPanelOpen(true)
      setNotice('폴더를 읽는 중…')
      collectDropped(entries, files)
        .then(
          (collected) => send(collected, target),
          (err: unknown) => setNotice(`폴더를 읽지 못했습니다: ${err instanceof Error ? err.message : String(err)}`),
        )
        .finally(() => setReading(false))
    },
    [busy, send],
  )

  const pick = useCallback(
    (list: FileList | null, place?: string | DropTarget) => {
      if (!busy) send(collectPicked(list), toDropTarget(place))
    },
    [busy, send],
  )

  const value = useMemo(
    () => ({
      busy,
      notice,
      progress,
      error: upload.error,
      batches,
      decisions,
      placed,
      record,
      forget,
      panelOpen,
      setPanelOpen,
      dropFrom,
      pick,
      dropHint,
      setDropHint,
      transcribing,
      cancelTranscribe,
      audioModel,
      setAudioModel,
      sendSorted,
    }),
    [
      busy, notice, progress, upload.error, batches, decisions, placed, record, forget, panelOpen, dropFrom, pick, dropHint,
      transcribing, cancelTranscribe, audioModel, setAudioModel, sendSorted,
    ],
  )
  return <UploadContext.Provider value={value}>{children}</UploadContext.Provider>
}
