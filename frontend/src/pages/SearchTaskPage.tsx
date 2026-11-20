// 자료 찾기 실험(11/20 6번 묶음 후보 4, M3 파일럿 측정). 서버가 내 파일 하나를 골라 본문 속 구절과 과목·주차를 힌트로 보이면,
// 참가자는 평소처럼 위쪽 검색이나 메뉴로 그 파일을 찾아 연다. 열면 성공, '못 찾겠어요'는 실패, 10분이 지나면 시간 초과
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import {
  giveUpSearchTask,
  startSearchTask,
  startSearchTaskBatch,
  stopSearchTasks,
  type SearchTask,
  type SearchTasksState,
} from '../api/searchTasks.ts'
import {
  activeTask,
  clock,
  hintPlace,
  seconds,
  SEARCH_TASKS_KEY,
  stampClock,
  STATUS_LABEL,
  useRemainingMs,
  useSearchTasks,
  type TimedTasksState,
} from '../experiment/tasks.ts'

function TaskCard({
  task,
  state,
  canStart,
  onStart,
  onGiveUp,
  busy,
}: {
  task: SearchTask
  state: TimedTasksState
  canStart: boolean
  onStart: () => void
  onGiveUp: () => void
  busy: boolean
}) {
  const active = task.status === 'active'
  const left = useRemainingMs(state, active ? task : null)
  return (
    <li className={`task-card task-${task.status}`}>
      <div className="task-head">
        <span className="task-no">과제 {task.position}</span>
        <span className="task-state">{STATUS_LABEL[task.status]}</span>
        {active && left !== null && (
          <span className="task-clock" aria-label={`남은 시간 ${clock(left)}`}>
            남은 시간 {clock(left)}
          </span>
        )}
      </div>
      {task.hint ? (
        <>
          <blockquote className="task-hint">{task.hint}</blockquote>
          <div className="muted">{hintPlace(task)}</div>
        </>
      ) : (
        task.status === 'waiting' && <p className="muted">시작하면 힌트가 보이고 10분 시계가 돕니다.</p>
      )}
      {active && (
        <div className="task-actions">
          <span className="muted">위쪽 검색창이나 왼쪽 메뉴로 찾아서 파일을 열어 주세요. 열면 저절로 '찾음'이 됩니다.</span>
          <button type="button" onClick={onGiveUp} disabled={busy}>
            못 찾겠어요
          </button>
        </div>
      )}
      {task.status === 'waiting' && (
        <div className="task-actions">
          <button type="button" className="primary" onClick={onStart} disabled={busy || !canStart}>
            이 과제 시작
          </button>
        </div>
      )}
      {(task.status === 'found' || task.status === 'gave_up' || task.status === 'timeout') && (
        <p className="muted">
          걸린 시간 {seconds(task.elapsed_ms)}
          {task.answer_name && ` · 찾을 파일: ${task.answer_name}`}
        </p>
      )}
    </li>
  )
}

function SearchTaskPage() {
  const queryClient = useQueryClient()
  const state = useSearchTasks()
  const done = (next: SearchTasksState) => queryClient.setQueryData(SEARCH_TASKS_KEY, stampClock(next))
  const batch = useMutation({ mutationFn: startSearchTaskBatch, onSuccess: done })
  const start = useMutation({ mutationFn: startSearchTask, onSuccess: done })
  const giveUp = useMutation({ mutationFn: giveUpSearchTask, onSuccess: done })
  const stop = useMutation({ mutationFn: stopSearchTasks, onSuccess: done })
  const busy = batch.isPending || start.isPending || giveUp.isPending || stop.isPending
  const error = batch.error ?? start.error ?? giveUp.error ?? stop.error
  const s = state.data
  const running = activeTask(s)
  const open = s?.tasks.some((t) => t.status === 'waiting' || t.status === 'active') ?? false

  return (
    <div className="page">
      <div className="page-head">
        <h1>자료 찾기 실험</h1>
        <p className="lead">다모아에서 내 자료를 얼마나 빨리 찾는지 재는 파일럿 실험입니다. 한 번에 과제 {s?.tasks_per_batch ?? 3}개를 냅니다.</p>
      </div>
      <section className="card">
        <h2>하는 법</h2>
        <ul className="consent-list">
          <li>내가 올린 파일 가운데 하나를 서버가 무작위로 고르고, 그 파일 본문 속 구절과 과목·주차를 힌트로 보여 줍니다. 파일 이름은 보이지 않습니다.</li>
          <li>평소처럼 위쪽 검색창이나 왼쪽 메뉴(과목 화면 등)로 찾아서 그 파일을 열면 성공입니다.</li>
          <li>못 찾겠으면 '못 찾겠어요'를 누릅니다. 시작하고 {Math.round((s?.limit_seconds ?? 600) / 60)}분이 지나면 시간 초과로 끝납니다.</li>
          <li>남는 기록은 과제마다 성공 여부와 걸린 시간, 과제 동안 한 검색입니다. 관리자 지표에는 전체를 합친 수만 보이고 힌트·파일 이름은 보이지 않습니다.</li>
        </ul>
      </section>
      {state.isPending && <p className="muted">불러오는 중…</p>}
      {state.error && <p className="status status-error">{state.error.message}</p>}
      {error && <p className="status status-error">{error.message}</p>}
      {s && (
        <section className="card">
          <div className="task-toolbar">
            <h2>과제</h2>
            {s.can_start ? (
              <button
                type="button"
                className="primary"
                onClick={() => batch.mutate()}
                disabled={busy || s.eligible_files === 0}
              >
                {s.tasks.length > 0 ? '새 과제 받기' : '과제 받고 시작'}
              </button>
            ) : (
              open && (
                <button type="button" onClick={() => stop.mutate()} disabled={busy}>
                  그만하기
                </button>
              )
            )}
          </div>
          {s.eligible_files === 0 ? (
            <p className="placeholder">
              본문 글자를 읽을 수 있는 내 파일이 없어 과제를 만들 수 없습니다. PDF·PPT·한글 같은 파일을 올린 뒤 다시 와 주세요.{' '}
              <Link to="/">홈으로</Link>
            </p>
          ) : s.tasks.length === 0 ? (
            <p className="placeholder">과제를 받으면 첫 과제가 바로 시작됩니다.</p>
          ) : (
            <ol className="task-list">
              {s.tasks
                .filter((t) => t.status !== 'cancelled')
                .map((t) => (
                  <TaskCard
                    key={t.id}
                    task={t}
                    state={s}
                    canStart={!running}
                    busy={busy}
                    onStart={() => start.mutate(t.id)}
                    onGiveUp={() => giveUp.mutate(t.id)}
                  />
                ))}
            </ol>
          )}
          {s.can_start && s.tasks.length > 0 && (
            <p className="muted">이번 묶음이 끝났습니다. 참여해 주셔서 고맙습니다. 더 하고 싶으면 새 과제를 받을 수 있습니다.</p>
          )}
        </section>
      )}
    </div>
  )
}

export default SearchTaskPage
