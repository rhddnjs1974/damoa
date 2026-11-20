// 파일럿 탐색 실험(11/20 6번 묶음 후보 4). 서버: backend/app/api/search_tasks.py
// 공용 client.ts를 덜 건드리려고 따로 둔다(fetchJson만 빌려 쓴다)
import { fetchJson } from './client.ts'

export type SearchTaskStatus = 'waiting' | 'active' | 'found' | 'gave_up' | 'timeout' | 'cancelled'

export type SearchTask = {
  id: string
  position: number
  status: SearchTaskStatus
  hint: string // 시작하지 않은 과제는 빈칸
  course_name: string | null
  week_no: number | null
  started_at: string | null
  deadline_at: string | null
  ended_at: string | null
  elapsed_ms: number | null
  answer_name: string | null // 끝난 과제만
}

export type SearchTasksState = {
  tasks: SearchTask[]
  can_start: boolean
  eligible_files: number
  tasks_per_batch: number
  limit_seconds: number
  server_now: string
}

const post = (path: string): Promise<SearchTasksState> => fetchJson(path, { method: 'POST' })

export function getSearchTasks(): Promise<SearchTasksState> {
  return fetchJson('/api/search-tasks')
}

export function startSearchTaskBatch(): Promise<SearchTasksState> {
  return post('/api/search-tasks')
}

export function startSearchTask(id: string): Promise<SearchTasksState> {
  return post(`/api/search-tasks/${id}/start`)
}

export function giveUpSearchTask(id: string): Promise<SearchTasksState> {
  return post(`/api/search-tasks/${id}/give-up`)
}

export function stopSearchTasks(): Promise<SearchTasksState> {
  return post('/api/search-tasks/stop')
}

// ---- 관리자: M3 실험 비교 ----

export type ExperimentScope = 'pilot' | 'all'
export type ExperimentGroupName = 'usual' | 'm3-task' | 'm3-gdrive'

export type ExperimentGroup = {
  group: ExperimentGroupName
  tasks: number
  successes: number
  success_rate: number | null
  timed: number
  median_ms: number | null
  mean_ms: number | null
  success_median_ms: number | null
  success_mean_ms: number | null
  people: number | null
  entries: number | null
  in_progress: number
  outcomes: Record<string, number>
}

export type ExperimentSummary = {
  days: number
  scope: ExperimentScope
  start: string
  end: string
  groups: ExperimentGroup[]
}

export function getSearchExperiments(days: number, scope: ExperimentScope): Promise<ExperimentSummary> {
  const params = new URLSearchParams({ days: String(days), scope })
  return fetchJson(`/api/metrics/search-experiments?${params.toString()}`)
}

export type GdriveCohort = 'pilot' | 'team'
export type GdriveBatch = { batch: string; entered_at: string; cohort: GdriveCohort; tasks: number; successes: number }

export function listGdriveBatches(): Promise<GdriveBatch[]> {
  return fetchJson('/api/metrics/search-experiments/gdrive')
}

export function addGdriveBatch(cohort: GdriveCohort, tasks: { success: boolean; seconds: number }[]): Promise<GdriveBatch> {
  return fetchJson('/api/metrics/search-experiments/gdrive', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ cohort, tasks }),
  })
}

export function deleteGdriveBatch(batch: string): Promise<void> {
  return fetchJson(`/api/metrics/search-experiments/gdrive/${encodeURIComponent(batch)}`, { method: 'DELETE' })
}
