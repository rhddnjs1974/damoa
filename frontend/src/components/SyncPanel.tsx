import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { getSyncState, startSync, syncProgressText, type SyncRun, type SyncScope } from '../api/client.ts'

const SCOPE_LABEL: Record<SyncScope, string> = {
  current_term: '이번 학기',
  all: '전체 학기',
}

const STATUS_LABEL: Record<SyncRun['status'], string> = {
  RUNNING: '진행 중',
  SUCCEEDED: '완료',
  PARTIAL: '일부 실패',
  FAILED: '실패',
}

function seconds(from: string, to: string | number): number {
  const end = typeof to === 'number' ? to : new Date(to).getTime()
  return Math.max(0, (end - new Date(from).getTime()) / 1000)
}

function formatTime(iso: string): string {
  return new Date(iso).toLocaleString('ko-KR', {
    month: 'numeric',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}

// 진행 중일 때 경과 시간을 1초마다 다시 그린다
function useNow(active: boolean): number {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (!active) return
    const timer = window.setInterval(() => setNow(Date.now()), 250)
    return () => window.clearInterval(timer)
  }, [active])
  return now
}

function RunSummary({ run, now }: { run: SyncRun; now: number }) {
  const scope = run.scope ? SCOPE_LABEL[run.scope] : '동기화'
  if (run.status === 'RUNNING') {
    const step = syncProgressText(run)
    const total = run.progress_stage === 'details' ? run.progress_total ?? 0 : 0
    return (
      <div className="status status-pending" role="status">
        {run.trigger === 'auto' ? '자동 ' : ''}
        {scope} 가져오는 중… {step ? `${step} · ` : ''}
        {seconds(run.started_at, now).toFixed(0)}초{run.scope === 'all' && ' (전체 학기는 1분 남짓 걸립니다)'}
        {total > 0 && (
          <div
            className="bar sync-bar"
            role="progressbar"
            aria-label="동기화 진행"
            aria-valuemin={0}
            aria-valuemax={total}
            aria-valuenow={run.progress_done ?? 0}
          >
            <i style={{ width: `${Math.min(100, ((run.progress_done ?? 0) / total) * 100)}%` }} />
          </div>
        )}
      </div>
    )
  }
  const tone = run.status === 'FAILED' ? 'error' : run.status === 'PARTIAL' ? 'warn' : 'ok'
  const parts = [
    `${formatTime(run.finished_at ?? run.started_at)} ${run.trigger === 'auto' ? '자동 ' : ''}${scope} 동기화 ${STATUS_LABEL[run.status]}`,
  ]
  if (run.current_term) parts.push(run.current_term)
  if (run.status !== 'FAILED') {
    parts.push(`과목 ${run.course_count}개 (과제·주차 ${run.detail_course_count ?? 0}개 과목)`)
  }
  if ((run.lecture_imported ?? 0) > 0) parts.push(`eClass 강의 자료 ${run.lecture_imported}개 받음`)
  if (run.finished_at) parts.push(`${seconds(run.started_at, run.finished_at).toFixed(1)}초`)
  if (run.error_count > 0) parts.push(`오류 ${run.error_count}건`)
  return (
    <p className={`status status-${tone}`} role="status">
      {parts.join(' · ')}
    </p>
  )
}

function SyncPanel() {
  const queryClient = useQueryClient()
  const state = useQuery({
    queryKey: ['sync'],
    queryFn: getSyncState,
    // 진행 중이면 1초마다 상태를 다시 묻는다
    refetchInterval: (query) => (query.state.data?.run?.status === 'RUNNING' ? 1000 : false),
  })
  const run = state.data?.run ?? null
  const running = run?.status === 'RUNNING'
  const now = useNow(running)

  const start = useMutation({
    mutationFn: startSync,
    // 배포 서버는 동기화가 끝날 때까지 이 요청이 기다린다. 그동안 진행 상태(RUNNING)를 읽도록 곧바로 다시 묻는다
    onMutate: () => {
      window.setTimeout(() => void queryClient.invalidateQueries({ queryKey: ['sync'] }), 700)
    },
    // 빨리 끝난 실패(토큰 만료)는 '진행 중'을 한 번도 못 볼 수 있어, 끝나면 연결 상태(['me'])도 다시 읽는다
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: ['sync'] })
      void queryClient.invalidateQueries({ queryKey: ['me'] })
    },
  })
  const resetStart = start.reset

  // 진행 중 → 끝남으로 바뀌면 과목 목록을 다시 불러오고, 그 실행에 대한 지난 오류(409 등)를 지운다
  const wasRunning = useRef(false)
  useEffect(() => {
    if (wasRunning.current && !running) {
      void queryClient.invalidateQueries({ queryKey: ['terms'] })
      void queryClient.invalidateQueries({ queryKey: ['timeline'] })
      void queryClient.invalidateQueries({ queryKey: ['course'] })
      void queryClient.invalidateQueries({ queryKey: ['related'] })
      resetStart()
    }
    wasRunning.current = running
  }, [running, queryClient, resetStart])

  if (state.isPending) {
    return <section className="card sync-panel">동기화 상태 확인 중…</section>
  }
  if (state.error) {
    return (
      <section className="card sync-panel">
        <p className="status status-error">동기화 상태를 읽지 못했습니다. {state.error.message}</p>
      </section>
    )
  }

  const data = state.data
  const busy = running || start.isPending
  return (
    <section className="card sync-panel" aria-label="eClass 동기화">
      <div className="sync-row">
        <div>
          <h2>eClass 동기화</h2>
          {!data.configured && (
            <p className="status status-error">위의 "내 eClass 연결"에 액세스 토큰을 먼저 넣어 주세요.</p>
          )}
          {run ? <RunSummary run={run} now={now} /> : <p className="status status-pending">아직 동기화한 적이 없습니다.</p>}
          {start.error && <p className="status status-error">{start.error.message}</p>}
          {data.configured && data.auto_sync && (
            <p className="muted">
              매일 오전 5~6시 사이에 이번 학기를 자동으로 가져옵니다. 그 전 6시간 안에 동기화했으면 건너뜁니다.
            </p>
          )}
        </div>
        <div className="sync-actions">
          <button
            type="button"
            className="primary"
            onClick={() => start.mutate('current_term')}
            disabled={busy || !data.configured}
          >
            이번 학기 동기화
          </button>
          <button type="button" onClick={() => start.mutate('all')} disabled={busy || !data.configured}>
            {data.has_full_sync ? '전체 학기 다시 가져오기' : '전체 학기 가져오기'}
          </button>
        </div>
      </div>
    </section>
  )
}

export default SyncPanel
