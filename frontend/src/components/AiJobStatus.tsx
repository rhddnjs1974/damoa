// AI 만들기를 누른 뒤 다른 화면으로 가도 '만드는 중'이 위쪽 막대에 남고, 끝나면 '결과 열기' 알림을 띄운다(11/19).
// 도구 화면에 머물러 있으면 그 화면이 결과로 바로 넘어가므로 알림을 띄우지 않는다.
import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { Link, useLocation } from 'react-router-dom'
import { elapsedSeconds, useAiJobs, useTicker, type AiJob } from '../ai/jobs.ts'

type Toast = { kind: 'done'; id: string; title: string } | { kind: 'error'; message: string }

function AiJobStatus() {
  const jobs = useAiJobs()
  const location = useLocation()
  const where = useRef(location.pathname)
  useEffect(() => {
    where.current = location.pathname
  }, [location.pathname])
  const running = jobs.filter((j) => j.status === 'pending').at(-1)
  const now = useTicker(!!running)
  const [toast, setToast] = useState<Toast | null>(null)
  // 이 화면이 처음 뜰 때 이미 끝나 있던 작업은 알리지 않는다
  const [seen] = useState(() => new Set(jobs.filter((j) => j.status !== 'pending').map((j) => j.id)))

  useEffect(() => {
    const fresh = jobs.filter((j: AiJob) => (j.status === 'success' || j.status === 'error') && !seen.has(j.id))
    if (fresh.length === 0) return
    for (const j of fresh) seen.add(j.id)
    const last = fresh.at(-1)!
    // 도구 화면에 있으면 그 화면이 결과로 넘어가거나 오류를 보인다. 그 이동을 기다렸다가 판단한다
    // 정리 함수로 지우지 않는다: 그 사이 다른 작업 상태가 바뀌어도 이 알림은 띄워야 한다
    window.setTimeout(() => {
      const path = where.current
      if (last.status === 'success' && last.data) {
        if (path === `/artifacts/${last.data.id}`) return // 도구 화면에 머물러 결과로 넘어감
        setToast({ kind: 'done', id: last.data.id, title: last.data.title })
      } else if (last.status === 'error' && !path.startsWith('/tools/')) {
        setToast({ kind: 'error', message: last.error?.message ?? 'AI 결과를 만들지 못했습니다' })
      }
    }, 400)
  }, [jobs, seen])

  return (
    <>
      {running && !location.pathname.startsWith('/tools/') && (
        <span className="ai-chip">
          {/* 낭독기는 시작만 읽고, 1초마다 바뀌는 숫자는 읽지 않는다 */}
          <span role="status">AI가 만드는 중</span>
          <span aria-hidden="true">… {elapsedSeconds(running, now)}초</span>
        </span>
      )}
      {/* 위쪽 막대(backdrop-filter)가 fixed 위치의 기준이 되므로 문서 맨 바깥에 그린다 */}
      {toast &&
        createPortal(
        <div className={`ai-toast ${toast.kind === 'error' ? 'ai-toast-error' : ''}`} role="status">
          {toast.kind === 'done' ? (
            <>
              <span>
                만든 결과가 준비됐습니다: <strong>{toast.title}</strong>
              </span>
              <Link to={`/artifacts/${toast.id}`} onClick={() => setToast(null)}>
                결과 열기
              </Link>
            </>
          ) : (
            <span>AI 결과를 만들지 못했습니다. {toast.message}</span>
          )}
          <button type="button" className="link-button" onClick={() => setToast(null)} aria-label="알림 닫기">
            닫기
          </button>
        </div>,
          document.body,
        )}
    </>
  )
}

export default AiJobStatus
