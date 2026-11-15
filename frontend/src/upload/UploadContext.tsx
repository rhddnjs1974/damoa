// 자료 올리기 상태를 앱 전체에서 함께 쓴다(11/15).
// "자료 올리기" 상자, 페이지 어디에나 끌어 놓기, 홈의 과목 카드에 놓기가 모두 같은 흐름을 탄다:
// 폴더 읽기 → 30개씩 나눠 올리기 → 결과 카드. 읽거나 올리는 동안에는 새로 놓기를 막는다.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useMemo, useState, type ReactNode } from 'react'
import { getConfig, uploadFiles, uploadViaBlob } from '../api/client.ts'
import { chunks, collectDropped, collectPicked, entriesOf, skippedNotice, type Collected, type PickedFile } from './collect.ts'
import { refreshAfterDecision, UploadContext, type Progress, type Uploaded } from './state.ts'

type Job = { files: PickedFile[]; courseId?: string }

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

  // 폴더 하나가 여러 요청으로 나뉘어도, 요청마다 결과를 바로 보여 준다. 하나가 실패하면 거기서 멈춘다
  const upload = useMutation({
    mutationFn: async ({ files, courseId }: Job) => {
      const config = await queryClient.ensureQueryData(configQuery)
      const blobMode = config.upload_mode === 'blob'
      const parts = chunks(files, blobMode ? config.max_request_bytes : Infinity)
      setProgress({ done: 0, total: files.length })
      let done = 0
      try {
        for (const part of parts) {
          const data = blobMode ? await uploadViaBlob(part, userId, courseId) : await uploadFiles(part, courseId)
          const got = data.results.map((result, i) => ({ result, path: part[i]?.path ?? '' }))
          setBatches((prev) => [got, ...prev])
          refreshAfterDecision(queryClient)
          done += part.length
          setProgress({ done, total: files.length })
        }
      } catch (err) {
        const left = files.length - done
        const message = err instanceof Error ? err.message : String(err)
        throw new Error(done > 0 ? `${done}개를 올린 뒤 멈췄습니다(남은 ${left}개). ${message}` : message, { cause: err })
      } finally {
        setProgress(null)
      }
    },
  })
  const busy = reading || upload.isPending
  const mutate = upload.mutate

  const send = useCallback(
    (collected: Collected, courseId?: string) => {
      setNotice(skippedNotice(collected))
      if (collected.files.length > 0) mutate({ files: collected.files, courseId })
    },
    [mutate],
  )

  const dropFrom = useCallback(
    (dataTransfer: DataTransfer, courseId?: string) => {
      if (busy) {
        setNotice('올리는 중에는 새로 놓을 수 없습니다. 끝난 뒤 다시 놓아 주세요.')
        return
      }
      // 항목은 이벤트 처리 중에 바로 꺼내 둔다(이벤트가 끝나면 비워진다)
      const { entries, files } = entriesOf(dataTransfer)
      setReading(true)
      setNotice('폴더를 읽는 중…')
      collectDropped(entries, files)
        .then(
          (collected) => send(collected, courseId),
          (err: unknown) => setNotice(`폴더를 읽지 못했습니다: ${err instanceof Error ? err.message : String(err)}`),
        )
        .finally(() => setReading(false))
    },
    [busy, send],
  )

  const pick = useCallback(
    (list: FileList | null, courseId?: string) => {
      if (!busy) send(collectPicked(list), courseId)
    },
    [busy, send],
  )

  const value = useMemo(
    () => ({ busy, notice, progress, error: upload.error, batches, dropFrom, pick }),
    [busy, notice, progress, upload.error, batches, dropFrom, pick],
  )
  return <UploadContext.Provider value={value}>{children}</UploadContext.Provider>
}
