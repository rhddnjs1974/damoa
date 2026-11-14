// 백엔드 API 호출 도우미. 경로는 항상 /api 로 시작한다(개발 서버가 백엔드로 프록시).

export class ApiError extends Error {
  readonly status: number

  constructor(status: number, message: string) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

// FastAPI 오류 응답 { detail: { message } } 또는 { detail: "..." }에서 사람이 읽을 문구를 꺼낸다
async function errorMessage(response: Response, path: string): Promise<string> {
  try {
    const body = (await response.json()) as { detail?: unknown }
    const detail = body.detail
    if (typeof detail === 'string') return detail
    if (detail && typeof detail === 'object' && 'message' in detail) {
      return String((detail as { message: unknown }).message)
    }
  } catch {
    // JSON이 아닌 응답
  }
  return `요청 실패 (${response.status}) ${path}`
}

export async function fetchJson<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    ...init,
    headers: { Accept: 'application/json', ...init?.headers },
  })
  if (!response.ok) {
    throw new ApiError(response.status, await errorMessage(response, path))
  }
  return (await response.json()) as T
}

export type Health = {
  status: string
  db: string
}

export function getHealth(): Promise<Health> {
  return fetchJson<Health>('/api/health')
}

// ---- 동기화 ---------------------------------------------------------------

export type SyncScope = 'current_term' | 'all'
export type SyncStatus = 'RUNNING' | 'SUCCEEDED' | 'PARTIAL' | 'FAILED'

export type SyncRun = {
  id: string
  status: SyncStatus
  scope: SyncScope | null
  current_term: string | null
  started_at: string
  finished_at: string | null
  course_count: number
  detail_course_count: number | null
  assignment_count: number
  module_count: number
  error_count: number
}

export type SyncState = {
  configured: boolean
  connection_status: string
  last_synced_at: string | null
  last_error: string | null
  has_full_sync: boolean
  run: SyncRun | null
}

export function getSyncState(): Promise<SyncState> {
  return fetchJson<SyncState>('/api/sync')
}

export function startSync(scope: SyncScope): Promise<SyncRun> {
  return fetchJson<SyncRun>('/api/sync', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ scope }),
  })
}

// ---- 학기·과목 ----------------------------------------------------------

export type Course = {
  id: string
  name: string
  section: string | null
  course_code: string | null
  lms_state: string | null
  assignment_count: number
  module_count: number
  details_synced: boolean
}

export type Term = {
  id: string | null
  name: string
  year: number | null
  season: string | null
  is_current: boolean
  courses: Course[]
}

export type TermsResponse = {
  terms: Term[]
  course_count: number
}

export function getTerms(): Promise<TermsResponse> {
  return fetchJson<TermsResponse>('/api/terms')
}
