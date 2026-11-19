// 자료 올리기 상태를 앱 전체에서 함께 쓴다(11/15).
// "자료 올리기" 상자, 페이지 어디에나 끌어 놓기, 홈의 과목 카드에 놓기가 모두 같은 흐름을 탄다:
// 폴더 읽기 → 30개씩 나눠 올리기 → 결과 카드. 읽거나 올리는 동안에는 새로 놓기를 막는다.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useMemo, useRef, useState, type ReactNode } from 'react'
import { getConfig, uploadFiles, uploadViaBlob, type FileItem } from '../api/client.ts'
import { chunks, collectDropped, collectPicked, entriesOf, skippedNotice, type Collected, type PickedFile } from './collect.ts'
import {
  outcomeOf,
  refreshAfterDecision,
  toDropTarget,
  UploadContext,
  type Decision,
  type DropTarget,
  type Place,
  type Progress,
  type Uploaded,
} from './state.ts'

type Job = { files: PickedFile[]; target?: DropTarget }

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
          const data = blobMode ? await uploadViaBlob(part, userId, target) : await uploadFiles(part, target)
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
  const busy = reading || upload.isPending
  const mutate = upload.mutate

  const send = useCallback(
    (collected: Collected, target?: DropTarget) => {
      const skipped = skippedNotice(collected)
      setNotice(skipped)
      if (skipped) setPanelOpen(true) // 건너뛴 파일 안내도 창에서 본다(창이 닫혀 있으면 아무 반응이 없어 보임)
      if (collected.files.length > 0) {
        setPanelOpen(true) // 어느 화면에서 놓았든 판단 창에서 진행과 결과를 본다
        mutate({ files: collected.files, target })
      }
    },
    [mutate],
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
      panelOpen,
      setPanelOpen,
      dropFrom,
      pick,
      dropHint,
      setDropHint,
    }),
    [busy, notice, progress, upload.error, batches, decisions, placed, record, panelOpen, dropFrom, pick, dropHint],
  )
  return <UploadContext.Provider value={value}>{children}</UploadContext.Provider>
}
