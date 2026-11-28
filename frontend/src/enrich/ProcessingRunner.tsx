// 올린 사진·스캔 PDF의 필기 인식을 뒤에서 이어서 한다(11/26). 앱 어디에 있든 화면 아래 작은 줄로 진행을 보인다.
// 서버가 '할 차례'로 표시한 파일(/api/processing/pending)을 하나씩. AI가 꺼져 있으면 목록이 비어 아무것도 하지 않는다.
// 상한(하루 횟수, 한 달 예산)에 걸리면 멈추고 이유를 보인다. 탭을 닫으면 멈추고, 다음에 열면 이어서 한다.
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { ApiError } from '../api/client.ts'
import { getPendingProcessing } from '../api/enrich.ts'
import { useUpload } from '../upload/state.ts'
import { runHandwriting, runTranscriptFix } from './runner.ts'

type Run = { name: string; kind: 'handwriting' | 'transcript'; done: number; total: number | null } | null

export default function ProcessingRunner() {
  const queryClient = useQueryClient()
  const { batches } = useUpload()
  const pending = useQuery({ queryKey: ['processing-pending'], queryFn: getPendingProcessing, staleTime: 30_000, retry: false })
  const [run, setRun] = useState<Run>(null)
  const [stopped, setStopped] = useState<string | null>(null)
  const working = useRef(false)
  const skip = useRef(new Set<string>()) // 이번에 실패한 파일은 다시 시도하지 않는다(무한 반복 방지)
  // 목록이 새로 와도 하던 파일은 끊지 않는다(서버는 이미 그 걸음을 처리 중일 수 있다). 화면을 떠날 때만 멈춘다
  const controller = useRef<AbortController | null>(null)
  useEffect(() => () => controller.current?.abort(), [])

  // 새로 올리면 목록을 다시 받는다
  useEffect(() => {
    if (batches.length > 0) void queryClient.invalidateQueries({ queryKey: ['processing-pending'] })
  }, [batches.length, queryClient])

  useEffect(() => {
    const list = (pending.data ?? []).filter((f) => !skip.current.has(f.file_id))
    if (working.current || stopped || list.length === 0) return
    working.current = true
    controller.current = new AbortController()
    const signal = controller.current.signal
    void (async () => {
      try {
        for (const f of list) {
          setRun({ name: f.filename, kind: f.kind, done: f.pages_done, total: f.pages_total })
          try {
            const step = (p: { pages_done: number; pages_total: number | null }) =>
              setRun({ name: f.filename, kind: f.kind, done: p.pages_done, total: p.pages_total })
            if (f.kind === 'transcript') await runTranscriptFix(f.file_id, step, signal)
            else await runHandwriting(f.file_id, f.filename, step, signal)
          } catch (err) {
            if (err instanceof DOMException && err.name === 'AbortError') return
            skip.current.add(f.file_id)
            if (err instanceof ApiError && (err.status === 429 || err.status === 503)) {
              setStopped(err.message)
              return
            }
          }
          void queryClient.invalidateQueries({ queryKey: ['processing', f.file_id] })
          void queryClient.invalidateQueries({ queryKey: ['highlights', f.file_id] })
          void queryClient.invalidateQueries({ queryKey: ['course-highlights'] })
          void queryClient.invalidateQueries({ queryKey: ['course'] })
          void queryClient.invalidateQueries({ queryKey: ['files', 'unclassified'] })
        }
      } finally {
        working.current = false
        setRun(null)
        void queryClient.invalidateQueries({ queryKey: ['processing-pending'] })
      }
    })()
  }, [pending.data, stopped, queryClient])

  if (stopped) {
    return (
      <div className="en-runner" role="status">
        파일 처리를 멈췄습니다: {stopped}{' '}
        <button type="button" className="link-button" onClick={() => setStopped(null)}>
          닫기
        </button>
      </div>
    )
  }
  if (!run) return null
  return (
    <div className="en-runner" role="status" aria-live="polite">
      {run.kind === 'transcript' ? '전사본 오타를 고치는 중' : '손글씨까지 읽는 중'}: {run.name}
      {run.total && run.total > 1 ? ` (${run.done}/${run.total}${run.kind === 'transcript' ? '조각' : '쪽'})` : ''}
    </div>
  )
}
