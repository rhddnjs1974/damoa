// 파일럿 탐색 실험 과제 상태를 화면 여러 곳(실험 화면, 위쪽 띠)이 함께 쓴다
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { getSearchTasks, type SearchTask, type SearchTasksState } from '../api/searchTasks.ts'

export const SEARCH_TASKS_KEY = ['search-tasks'] as const
export const EXPERIMENT_PATH = '/experiment'
const POLL_MS = 5000 // 진행 중일 때 다른 탭에서 파일을 열어 성공했는지 다시 묻는 간격(정한 값)

export function activeTask(state: SearchTasksState | undefined): SearchTask | null {
  return state?.tasks.find((t) => t.status === 'active') ?? null
}

// 받은 순간 서버 시각과 이 컴퓨터 시각의 차이를 붙여 둔다(남은 시간을 서버 기준으로 세려고)
export type TimedTasksState = SearchTasksState & { clock_diff: number }

export function stampClock(state: SearchTasksState): TimedTasksState {
  return { ...state, clock_diff: new Date(state.server_now).getTime() - Date.now() }
}

export function useSearchTasks(enabled = true) {
  const query = useQuery({
    queryKey: SEARCH_TASKS_KEY,
    queryFn: async () => stampClock(await getSearchTasks()),
    enabled,
    staleTime: 30_000,
    refetchOnWindowFocus: true,
    refetchInterval: (q) => (activeTask(q.state.data) ? POLL_MS : false),
  })
  return query
}

// 남은 시간(밀리초). 0이 되면 상태를 다시 읽는다(서버가 시간 초과로 정리)
export function useRemainingMs(state: TimedTasksState | undefined, task: SearchTask | null): number | null {
  const queryClient = useQueryClient()
  const [now, setNow] = useState(() => Date.now())
  const deadline = task?.deadline_at ? new Date(task.deadline_at).getTime() : null
  useEffect(() => {
    if (deadline === null) return
    const tick = () => setNow(Date.now())
    const timer = window.setInterval(tick, 1000)
    const first = window.setTimeout(tick, 0) // 과제가 막 시작됐을 때 예전 시각으로 한 번 그려지지 않게
    return () => {
      window.clearInterval(timer)
      window.clearTimeout(first)
    }
  }, [deadline])
  const limit = (state?.limit_seconds ?? 600) * 1000
  const left = deadline === null ? null : Math.min(limit, Math.max(0, deadline - (now + (state?.clock_diff ?? 0))))
  const expired = left === 0
  useEffect(() => {
    if (expired) void queryClient.invalidateQueries({ queryKey: SEARCH_TASKS_KEY })
  }, [expired, queryClient])
  return left
}

export function clock(ms: number): string {
  const total = Math.ceil(ms / 1000)
  const m = Math.floor(total / 60)
  const s = total % 60
  return `${m}:${String(s).padStart(2, '0')}`
}

export function seconds(ms: number | null): string {
  return ms === null ? '-' : `${(ms / 1000).toFixed(1)}초`
}

export const STATUS_LABEL: Record<SearchTask['status'], string> = {
  waiting: '아직 시작 전',
  active: '찾는 중',
  found: '찾음',
  gave_up: '못 찾음',
  timeout: '시간 초과',
  cancelled: '취소',
}

export function hintPlace(task: SearchTask): string {
  const parts = [task.course_name ?? '과목 없음']
  if (task.week_no !== null) parts.push(`${task.week_no}주차`)
  return parts.join(' · ')
}
