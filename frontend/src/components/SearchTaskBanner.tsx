// 자료 찾기 실험 과제가 진행 중이면 어느 화면에서나 위쪽에 힌트와 남은 시간을 띄운다(실험 화면에서는 숨김).
// 다른 탭에서 파일을 열어 성공했는지는 진행 중일 때만 5초마다 다시 묻는다(experiment/tasks.ts)
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Link, useLocation } from 'react-router-dom'
import { giveUpSearchTask, type SearchTasksState } from '../api/searchTasks.ts'
import {
  activeTask,
  clock,
  EXPERIMENT_PATH,
  hintPlace,
  SEARCH_TASKS_KEY,
  stampClock,
  useRemainingMs,
  useSearchTasks,
} from '../experiment/tasks.ts'

function SearchTaskBanner() {
  const location = useLocation()
  const queryClient = useQueryClient()
  const state = useSearchTasks()
  const task = activeTask(state.data)
  const left = useRemainingMs(state.data, task)
  const giveUp = useMutation({
    mutationFn: giveUpSearchTask,
    onSuccess: (next: SearchTasksState) => queryClient.setQueryData(SEARCH_TASKS_KEY, stampClock(next)),
  })
  if (!task || location.pathname === EXPERIMENT_PATH) return null
  return (
    <div className="task-banner" role="status">
      <span className="task-banner-label">자료 찾기 실험 · 과제 {task.position}</span>
      <span className="task-banner-hint">"{task.hint}"</span>
      <span className="muted">{hintPlace(task)}</span>
      {left !== null && <span className="task-clock">남은 시간 {clock(left)}</span>}
      <Link to={EXPERIMENT_PATH}>실험 화면</Link>
      <button type="button" onClick={() => giveUp.mutate(task.id)} disabled={giveUp.isPending}>
        못 찾겠어요
      </button>
    </div>
  )
}

export default SearchTaskBanner
