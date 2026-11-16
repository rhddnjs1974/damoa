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
    if (Array.isArray(detail)) return '입력값이 허용 범위를 벗어났습니다. 숫자와 길이를 확인해 주세요'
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
  if (response.status === 204) return undefined as T // 본문 없는 성공(예: 유사 파일 처리)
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
  trigger: 'auto' | null // 하루 1회 자동 동기화가 만든 기록이면 'auto'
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
  auto_sync: boolean // 하루 1회 자동 동기화가 켜져 있는지(배포 서버 + CRON_SECRET)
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

// ---- 학기 타임라인(A안, 11/16) ---------------------------------------------

export type CreditBy = 'user' | 'rule' | 'unknown'

export type TimelineCourse = {
  id: string
  name: string
  section: string | null
  is_credit: boolean | null
  credit_by: CreditBy
  restricted: boolean
  assignment_count: number
  submitted_count: number
  file_count: number
  details_synced: boolean
}

export type TimelineTerm = {
  id: string | null
  label: string
  raw_name: string
  year: number | null
  season: string | null
  is_current: boolean
  is_past: boolean
  courses: TimelineCourse[]
}

export type TimelineEntry =
  | { kind: 'term'; term: TimelineTerm; gap: null }
  | { kind: 'gap'; term: null; gap: { from_label: string; to_label: string; missing: number } }

export type Timeline = {
  entries: TimelineEntry[]
  undated: TimelineTerm[]
  course_count: number
  credit_count: number
  first_label: string | null
  current_term_id: string | null
  needs_full_sync: boolean
}

export function getTimeline(): Promise<Timeline> {
  return fetchJson('/api/timeline')
}

export function setCredit(courseId: string, isCredit: boolean | null): Promise<{ is_credit: boolean | null; credit_by: CreditBy }> {
  return fetchJson(`/api/courses/${courseId}/credit`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ is_credit: isCredit }),
  })
}

export type RelatedCourse = {
  id: string
  name: string
  term_label: string
  term_year: number | null
  is_current: boolean
  relation: string
  evidence: string[]
  assignments: { id: string; title: string; state: string; score: number | null; points_possible: number | null; file_count: number }[]
}

export type Related = {
  catalog_links: number
  in_catalog: boolean
  earlier: RelatedCourse[]
  later: RelatedCourse[]
  same: RelatedCourse[]
  current_term_year: number | null
}

export function getRelated(courseId: string): Promise<Related> {
  return fetchJson(`/api/courses/${courseId}/related`)
}

export type Preview = {
  kind: 'text' | 'code' | 'zip' | 'image' | 'none'
  source: 'stored' | 'eclass' | 'upload'
  text: string | null
  truncated: boolean
  zip_entries: { name: string; size: number; is_dir: boolean }[]
  zip_total: number
  image_url: string | null
  open_url: string | null
  message: string | null
  assignment_title: string | null
  submitted_at: string | null
}

export function getPreview(fileId: string): Promise<Preview> {
  return fetchJson(`/api/files/${fileId}/preview`)
}

export type ReuseKind = 'course' | 'file' | 'related' | 'artifact'
export type ReuseVia = 'timeline' | 'course' | 'related' | 'search' | 'home' | 'tools'

// 지난 학기 자료·AI 결과물을 다시 열었다는 기록(자료 재사용률 바탕, 셀지는 서버가 정함). 화면 이동을 막지 않게 기다리지 않는다
export function recordReuse(kind: ReuseKind, id: string, via: ReuseVia): void {
  void fetch('/api/reuse', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ kind, id, via }),
    credentials: 'same-origin',
    keepalive: true,
  }).catch(() => undefined)
}

// ---- 업로드·자동 분류 ----------------------------------------------------

export type FileItem = {
  id: string
  filename: string
  size_bytes: number | null
  content_type: string | null
  origin: string
  course_id: string | null
  course_name: string | null
  term_name: string | null
  week_no: number | null
  created_at: string
  has_content: boolean
  version_count: number // 버전으로 묶인 이전 판 수(유사 파일 정리함 '합치기')
}

export type Suggestion = {
  course_id: string | null
  course_name: string | null
  week_no: number | null
  week_reason: string | null
  confidence: number
  score: number
  reasons: string[]
  ranking: { course_id: string; course_name: string; score: number }[]
}

export type UploadResult = {
  file: FileItem
  suggestion: Suggestion
  text_method: string
  text_chars: number
  duplicate_of: { id: string; filename: string } | null
}

// path: 폴더를 놓았을 때 상대 경로("proj01/report_images/a.png"). 서버는 폴더 이름을 분류 근거로만 쓴다
// courseId: 홈의 과목 카드에 놓았을 때(그 과목에 넣고 주차만 찾는다)
// placement: 로컬 폴더 후보에서 승인한 자리(파일마다). 있으면 서버가 다시 분류하지 않고 그 자리에 넣는다
export type Placement = {
  course_id: string | null
  week_no: number | null
  suggested_course_id: string | null
  suggested_week: number | null
  confidence: number | null
}

export function uploadFiles(
  files: { file: File; path: string; placement?: Placement }[],
  courseId?: string,
): Promise<{ results: UploadResult[] }> {
  const form = new FormData()
  for (const { file, path, placement } of files) {
    form.append('files', file, file.name)
    form.append('modified_at', String(file.lastModified))
    form.append('relative_path', path.includes('/') ? path : '')
    form.append('placement', placement ? JSON.stringify(placement) : '')
  }
  if (courseId) form.append('course_id', courseId)
  return fetchJson('/api/files', { method: 'POST', body: form })
}

export function patchFile(id: string, courseId: string | null, weekNo: number | null): Promise<FileItem> {
  return fetchJson(`/api/files/${id}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ course_id: courseId, week_no: weekNo }),
  })
}

export function confirmFile(id: string): Promise<FileItem> {
  return fetchJson(`/api/files/${id}/confirm`, { method: 'POST' })
}

export function fileContentUrl(id: string): string {
  return `/api/files/${id}/content`
}

// --- 유사 파일 정리함(11/16, 인수인계 9절 중복·버전 처리) ---

export type SimilarFile = FileItem & {
  modified_at: string | null // 파일 수정 시각(브라우저가 알려 준 값). 없으면 올린 시각만 안다
  text_chars: number
  is_image: boolean
  superseded_at: string | null
}

export type SimilarPair = {
  id: string
  kind: 'same' | 'similar' | 'name'
  score: number
  a: SimilarFile
  b: SimilarFile
  newer: 'a' | 'b' | null
}

export type DiffRow = { kind: 'same' | 'changed' | 'left' | 'right' | 'skip'; left: string | null; right: string | null; skipped: number }

export type Compare = { rows: DiffRow[]; same_ratio: number; left_chars: number; right_chars: number }

export type ResolveAction = 'overwrite' | 'keep_both' | 'merge'

export function getSimilar(): Promise<{ pairs: SimilarPair[]; backup_count: number }> {
  return fetchJson('/api/similar')
}

export function getBackups(): Promise<SimilarFile[]> {
  return fetchJson('/api/similar/backups')
}

export function comparePair(id: string): Promise<Compare> {
  return fetchJson(`/api/similar/${id}/compare`)
}

export async function resolvePair(
  id: string,
  body: { action: ResolveAction; keep?: 'a' | 'b'; names?: { a?: string; b?: string } },
): Promise<void> {
  await fetchJson<unknown>(`/api/similar/${id}/resolve`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
}

export function getVersions(fileId: string): Promise<SimilarFile[]> {
  return fetchJson(`/api/files/${fileId}/versions`)
}

export function restoreFile(fileId: string): Promise<FileItem> {
  return fetchJson(`/api/files/${fileId}/restore`, { method: 'POST' })
}

export type ClassificationMetric = {
  total: number
  auto_classified: number
  decided: number
  confirmed: number
  corrected: number
  correction_rate: number | null
  correction_rate_of_decided: number | null
}

export function getClassificationMetric(): Promise<ClassificationMetric> {
  return fetchJson('/api/metrics/classification')
}

export function getUnclassifiedFiles(): Promise<FileItem[]> {
  return fetchJson('/api/files?unclassified=true')
}

// ---- 과목 상세 ------------------------------------------------------------

export type CourseItem = { title: string; kind: string; html_url: string | null }

export type CourseAssignment = {
  id: string
  title: string
  due_at: string | null
  state: string | null
  submitted_at: string | null
  html_url: string | null
  points_possible: number | null
  score: number | null
  grade: string | null
  late: boolean
  missing: boolean
  submitted: boolean
  files: FileItem[]
}

export type CourseDetail = {
  id: string
  name: string
  term_name: string | null
  is_current: boolean
  term_id: string | null
  term_label: string
  term_year: number | null
  is_past: boolean
  is_credit: boolean | null
  credit_by: CreditBy
  restricted: boolean
  html_url: string | null
  details_synced: boolean
  upload_count: number
  current_term_year: number | null
  weeks: {
    week_no: number
    module_names: string[]
    items: CourseItem[]
    files: FileItem[]
  }[]
  sections: { name: string; items: CourseItem[] }[]
  unweeked_files: FileItem[]
  assignments: CourseAssignment[]
}

export function getCourse(id: string): Promise<CourseDetail> {
  return fetchJson(`/api/courses/${id}`)
}

// ---- 로그인·내 eClass 토큰 ------------------------------------------------------

export type LmsState = {
  base_url: string
  configured: boolean
  token_saved: boolean
  token_set_at: string | null
  status: string
  last_synced_at: string | null
}

export type Me = {
  id: string
  email: string | null
  display_name: string
  lms: LmsState
  is_admin: boolean // 지표 화면(배포 설정 ADMIN_EMAILS)
  // 사용 통계(Amplitude, 11/16 결정: 기본 꺼짐·동의해야 보냄). consent null = 아직 묻지 않음, api_key null = 받을 곳 없음
  analytics: { consent: boolean | null; api_key: string | null; server_zone: string }
}

export function setAnalyticsConsent(consent: boolean): Promise<Me> {
  return fetchJson('/api/auth/analytics', jsonInit('PUT', { consent }))
}

const jsonInit = (method: string, body: unknown): RequestInit => ({
  method,
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(body),
})

// 로그인 전이면 null(401). 다른 오류는 그대로 던진다
export async function getMe(): Promise<Me | null> {
  try {
    return await fetchJson<Me>('/api/auth/me')
  } catch (err) {
    if (err instanceof ApiError && err.status === 401) return null
    throw err
  }
}

export function login(email: string, password: string): Promise<Me> {
  return fetchJson('/api/auth/login', jsonInit('POST', { email, password }))
}

export function signup(input: { email: string; password: string; display_name: string; signup_code: string }): Promise<Me> {
  return fetchJson('/api/auth/signup', jsonInit('POST', input))
}

export async function logout(): Promise<void> {
  const response = await fetch('/api/auth/logout', { method: 'POST' })
  if (!response.ok && response.status !== 401) throw new ApiError(response.status, '로그아웃하지 못했습니다')
}

export function saveLmsToken(token: string): Promise<LmsState> {
  return fetchJson('/api/lms/token', jsonInit('PUT', { token }))
}

export function deleteLmsToken(): Promise<LmsState> {
  return fetchJson('/api/lms/token', { method: 'DELETE' })
}

// ---- 홈(달력·이번 주 할 일·과목 카드) ---------------------------------------------

export type DueState = 'done' | 'todo' | 'missed' | 'none'

export type DashboardAssignment = {
  id: string
  course_id: string
  course_name: string
  title: string
  due_at: string
  state: DueState
  html_url: string | null
}

export type CourseCard = {
  id: string
  name: string
  base_name: string
  file_count: number
  todo_this_week: number
  next_due: { title: string; due_at: string } | null
  latest_file: { id: string; filename: string; created_at: string } | null
}

export type Dashboard = {
  today: string
  current_term: { id: string; name: string; week_no: number | null; week_total: number | null } | null
  courses: CourseCard[]
  assignments: DashboardAssignment[]
  week: { start: string; total: number; done: number }
  upcoming: DashboardAssignment[] // 오늘 다음 날부터 7일 안 마감(달력 범위와 상관없이)
}

export function getDashboard(start: string, end: string): Promise<Dashboard> {
  return fetchJson(`/api/dashboard?start=${start}&end=${end}`)
}

// ---- 올리기 방식(내 PC: 서버로 바로 / 배포 서버: Vercel Blob에 올린 뒤 등록) -------------------------

export type ClientConfig = {
  upload_mode: 'direct' | 'blob'
  max_file_bytes: number
  max_files_per_request: number
  max_request_bytes: number
}

export function getConfig(): Promise<ClientConfig> {
  return fetchJson('/api/config')
}

// 배포 서버: Vercel 함수는 요청 하나에 4.5MB까지만 받으므로, 파일을 Vercel Blob(비공개)에 바로 올리고
// 서버에는 올라간 경로만 알린다. 경로는 u/<내 id>/ 아래(업로드 토큰 /api/blob-upload와 등록이 같은 규칙으로 확인)
export async function uploadViaBlob(
  files: { file: File; path: string; placement?: Placement }[],
  userId: string,
  courseId?: string,
): Promise<{ results: UploadResult[] }> {
  const { upload } = await import('@vercel/blob/client')
  const items = []
  for (const { file, path, placement } of files) {
    const safe = file.name.replace(/[^\w.\-가-힣]/g, '_').slice(-120) || 'file'
    const blob = await upload(`u/${userId}/${safe}`, file, {
      access: 'private',
      handleUploadUrl: '/api/blob-upload',
      multipart: file.size > 8 * 1024 * 1024,
      contentType: file.type || undefined,
    })
    items.push({
      pathname: blob.pathname,
      filename: file.name,
      content_type: file.type || null,
      modified_at: file.lastModified,
      relative_path: path.includes('/') ? path : '',
      placement: placement ?? null,
    })
  }
  return fetchJson('/api/files/register', jsonInit('POST', { items, course_id: courseId ?? null }))
}

// --- 검색(11/16, M3 자료 탐색 성공률·시간) ---

export type SearchKind = 'file' | 'assignment' | 'module_item' | 'course'

export type SearchHit = {
  kind: SearchKind
  id: string
  title: string
  snippet: string | null
  course_id: string | null
  course_name: string | null
  term_name: string | null
  week_no: number | null
  when: string | null
  has_content: boolean
  origin: string | null
  url: string | null
}

export type SearchResult = { event_id: string | null; total: number; results: SearchHit[] }

export function searchAll(q: string, kind: SearchKind | null, sessionKey: string): Promise<SearchResult> {
  const params = new URLSearchParams({ q, session_key: sessionKey })
  if (kind) params.set('kind', kind)
  return fetchJson(`/api/search?${params.toString()}`)
}

// 결과를 눌렀다(M3). 새 탭을 열거나 화면을 옮기는 중에도 끝까지 보내도록 keepalive. 실패해도 사용자 흐름은 막지 않는다
export function recordSearchClick(eventId: string, hit: SearchHit, rank: number): void {
  void fetch(`/api/search/${eventId}/click`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ kind: hit.kind, id: hit.id, rank }),
    keepalive: true,
  }).catch(() => undefined)
}

// ---- 포트폴리오(C안, 11/16) ---------------------------------------------------

export type ProjectTemplate = { key: string; kind: string; name: string; description: string; sections: string[] }
export type CourseRef = { id: string; name: string; term_label: string }
export type ProjectStatus = 'PLANNED' | 'IN_PROGRESS' | 'COMPLETED' | 'ARCHIVED'

export type ProjectSummary = {
  id: string
  kind: string
  kind_label: string
  title: string
  status: ProjectStatus
  related_course: CourseRef | null
  start_date: string | null
  end_date: string | null
  progress_done: number
  progress_total: number
  is_public: boolean
  updated_at: string
}

export type ProjectSection = { key: string; title: string; source: 'text' | 'role' | 'period' | 'files' | 'links'; body: string; filled: boolean }
export type ProjectLink = { label: string; url: string }

export type ProjectDetail = ProjectSummary & {
  template_key: string
  summary: string | null
  role: string | null
  sections: ProjectSection[]
  links: ProjectLink[]
  files: { file: FileItem; assignment_title: string | null }[]
}

export type ProjectPatch = Partial<{
  title: string
  summary: string | null
  role: string | null
  start_date: string | null
  end_date: string | null
  status: ProjectStatus
  related_course_id: string | null
  is_public: boolean
  sections: { key: string; body: string }[]
}>

export type Candidate = { file: FileItem; assignment_title: string | null; submitted_at: string | null; added: boolean }

export const getTemplates = (): Promise<ProjectTemplate[]> => fetchJson('/api/portfolio/templates')
export const getProjects = (): Promise<ProjectSummary[]> => fetchJson('/api/projects')
export const getProject = (id: string): Promise<ProjectDetail> => fetchJson(`/api/projects/${id}`)
export const createProject = (body: { template_key: string; title: string; related_course_id: string | null }): Promise<ProjectDetail> =>
  fetchJson('/api/projects', jsonInit('POST', body))
export const patchProject = (id: string, body: ProjectPatch): Promise<ProjectDetail> =>
  fetchJson(`/api/projects/${id}`, jsonInit('PATCH', body))
export const deleteProject = (id: string): Promise<void> => fetchJson(`/api/projects/${id}`, { method: 'DELETE' })
export const putLinks = (id: string, links: ProjectLink[]): Promise<ProjectDetail> =>
  fetchJson(`/api/projects/${id}/links`, jsonInit('PUT', links))
export const getCandidates = (id: string): Promise<Candidate[]> => fetchJson(`/api/projects/${id}/candidates`)
export const addProjectFile = (id: string, fileId: string): Promise<ProjectDetail> =>
  fetchJson(`/api/projects/${id}/files`, jsonInit('POST', { file_id: fileId }))
export const removeProjectFile = (id: string, fileId: string): Promise<ProjectDetail> =>
  fetchJson(`/api/projects/${id}/files/${fileId}`, { method: 'DELETE' })

export type ProfileItemKind = 'AWARD' | 'CERTIFICATION' | 'LANGUAGE_SCORE'
export type ExpiryState = 'none' | 'ok' | 'soon' | 'notify' | 'expired'

export type ProfileItem = {
  id: string
  kind: ProfileItemKind
  kind_label: string
  title: string
  issuer: string | null
  acquired_on: string | null
  expires_on: string | null
  score: string | null
  notify: boolean
  notify_days_before: number | null
  is_public: boolean
  days_left: number | null
  expiry_state: ExpiryState
  evidence: { id: string; filename: string; has_content: boolean } | null
  created_at: string
}

export type ProfileItemInput = {
  kind: ProfileItemKind
  title: string
  issuer: string | null
  acquired_on: string | null
  expires_on: string | null
  score: string | null
  notify: boolean
  is_public: boolean
}

export const getProfileItems = (): Promise<ProfileItem[]> => fetchJson('/api/profile-items')
export const createProfileItem = (body: ProfileItemInput): Promise<ProfileItem> => fetchJson('/api/profile-items', jsonInit('POST', body))
export const patchProfileItem = (id: string, body: Partial<ProfileItemInput>): Promise<ProfileItem> =>
  fetchJson(`/api/profile-items/${id}`, jsonInit('PATCH', body))
export const deleteProfileItem = (id: string): Promise<void> => fetchJson(`/api/profile-items/${id}`, { method: 'DELETE' })
export const unlinkEvidence = (id: string): Promise<ProfileItem> => fetchJson(`/api/profile-items/${id}/evidence`, { method: 'DELETE' })

// 증빙 파일: 배포 서버는 Blob에 올린 뒤 등록, 내 PC는 서버로 바로
export async function uploadEvidence(itemId: string, file: File, mode: 'blob' | 'direct', userId: string): Promise<ProfileItem> {
  if (mode === 'blob') {
    const { upload } = await import('@vercel/blob/client')
    const safe = file.name.replace(/[^\w.\-가-힣]/g, '_').slice(-120) || 'file'
    const blob = await upload(`u/${userId}/evidence-${safe}`, file, {
      access: 'private',
      handleUploadUrl: '/api/blob-upload',
      contentType: file.type || undefined,
    })
    return fetchJson(
      `/api/profile-items/${itemId}/evidence/register`,
      jsonInit('POST', { pathname: blob.pathname, filename: file.name, content_type: file.type || null }),
    )
  }
  const form = new FormData()
  form.append('file', file, file.name)
  return fetchJson(`/api/profile-items/${itemId}/evidence`, { method: 'POST', body: form })
}

export type PublicSettings = {
  slug: string | null
  suggested_slug: string
  is_enabled: boolean
  headline: string | null
  public_name: string | null
  affiliation: string | null
  default_name: string
  public_projects: number
  public_items: number
  hidden: number
}

export const getPublicSettings = (): Promise<PublicSettings> => fetchJson('/api/public-profile')
export const savePublicSettings = (body: {
  slug: string
  is_enabled: boolean
  headline: string | null
  public_name: string | null
  affiliation: string | null
}): Promise<PublicSettings> => fetchJson('/api/public-profile', jsonInit('PUT', body))

export type PublicProfileView = {
  name: string
  affiliation: string | null
  headline: string | null
  projects: {
    title: string
    kind_label: string
    status: ProjectStatus
    start_date: string | null
    end_date: string | null
    role: string | null
    summary: string | null
    sections: { title: string; body: string }[]
    links: ProjectLink[]
  }[]
  items: { kind: ProfileItemKind; kind_label: string; title: string; issuer: string | null; acquired_on: string | null; expires_on: string | null; score: string | null }[]
  updated_at: string
}

export const getPublicProfile = (slug: string): Promise<PublicProfileView> => fetchJson(`/api/public/${encodeURIComponent(slug)}`)

// ---- AI 학습 도구(C안, 11/16) -------------------------------------------------

export type ToolKey = 'vocab' | 'flowchart' | 'mindmap' | 'summary' | 'quiz' | 'compare'

export type AiStatus = {
  enabled: boolean
  model: string | null
  daily_limit: number
  used_today: number
  monthly_budget_usd: number
  spent_month_usd: number
  blocked_reason: string | null
  max_input_chars: number
}

export type AiSource = { key: string; kind: 'upload' | 'submission' | 'assignment'; title: string; week_no: number | null; chars: number; detail: string }

export type VocabData = { cards: { term: string; definition: string; example: string }[]; note: string }
// no: 판단 단계에서 '아니오'일 때 할 일(다음 단계는 늘 '예' 쪽). 11/16 이전 저장분에는 없다
export type FlowData = {
  title: string
  steps: { text: string; kind: 'start' | 'process' | 'decision' | 'end'; no?: string }[]
  note: string
}
export type MindData = { title: string; nodes: { id: number; parent: number; text: string }[]; note: string }
export type SummaryData = { title: string; sections: { heading: string; points: string[] }[]; key_terms: string[]; note: string }
export type QuizData = {
  blanks: { sentence: string; answer: string; explanation: string }[]
  questions: { question: string; choices: string[]; answer_index: number; explanation: string }[]
  note: string
}
export type CompareData = {
  missing: { concept: string; lecture_point: string; why: string }[]
  covered: { concept: string; note: string }[]
  emphasis: { point: string; evidence: string }[]
  mismatches: { lecture: string; notes: string; comment: string }[]
  note: string
}

export type ArtifactItem = {
  id: string
  kind: string
  tool: ToolKey | null
  title: string
  course_id: string | null
  course_name: string | null
  term_label: string | null
  week_no: number | null
  content: {
    version?: number
    tool?: ToolKey
    model?: string
    week_from?: number | null
    week_to?: number | null
    sources?: { key: string; title: string }[]
    note_sources?: { key: string; title: string }[]
    data?: unknown
    edited?: boolean
  }
  created_at: string
  updated_at: string
  attempts: { total: number; correct: number; at: string }[]
}

export const getAiStatus = (): Promise<AiStatus> => fetchJson('/api/ai/status')

export function getAiSources(courseId: string, weekFrom: number | null, weekTo: number | null): Promise<AiSource[]> {
  const p = new URLSearchParams({ course_id: courseId })
  if (weekFrom) p.set('week_from', String(weekFrom))
  if (weekTo) p.set('week_to', String(weekTo))
  return fetchJson(`/api/ai/sources?${p.toString()}`)
}

export const generateArtifact = (body: {
  tool: ToolKey
  course_id: string
  week_from: number | null
  week_to: number | null
  source_keys: string[]
  note_keys: string[]
  count: number | null
}): Promise<ArtifactItem> => fetchJson('/api/ai/generate', jsonInit('POST', body))

export function getArtifacts(courseId?: string): Promise<ArtifactItem[]> {
  return fetchJson(courseId ? `/api/artifacts?course_id=${courseId}` : '/api/artifacts')
}
export const getArtifact = (id: string): Promise<ArtifactItem> => fetchJson(`/api/artifacts/${id}`)
export const patchArtifact = (id: string, body: { title?: string; data?: unknown }): Promise<ArtifactItem> =>
  fetchJson(`/api/artifacts/${id}`, jsonInit('PATCH', body))
export const deleteArtifact = (id: string): Promise<void> => fetchJson(`/api/artifacts/${id}`, { method: 'DELETE' })
export const recordAttempt = (id: string, total: number, correct: number): Promise<void> =>
  fetchJson(`/api/artifacts/${id}/attempts`, jsonInit('POST', { total, correct, details: [] }))

// ---------------------------------------------------------------------------
// 지표 화면(11/16 결정: 관리자만, 서비스 전체 집계)
// ---------------------------------------------------------------------------

export type ReuseBehavior = 'past_material' | 'artifact_reopen' | 'quiz_retry' | 'portfolio_import'

export type ReuseWindow = {
  start: string
  end: string
  active_users: number
  reuse_users: number
  user_rate: number | null
  reused_materials: number
  eligible_materials: number
  material_rate: number | null
  behaviors: { behavior: ReuseBehavior; events: number; users: number }[]
}

export type ReuseMetric = { days: number; summary: ReuseWindow; weeks: ReuseWindow[] }

export function getReuseMetric(days: 7 | 30 | 90): Promise<ReuseMetric> {
  return fetchJson(`/api/metrics/reuse?days=${days}`)
}

// ---------------------------------------------------------------------------
// 로컬 폴더 후보(11/16, 멘토 중간안). 승인 전에는 이름·경로·크기·수정 시각·지문·본문 앞부분만 보내고 서버는 저장하지 않는다
// ---------------------------------------------------------------------------

export type LocalPreviewItem = {
  key: string
  filename: string
  path: string | null
  size: number
  modified_at: number | null
  sha256: string
  text: string
}

export type LocalPreview = {
  key: string
  status: 'same' | 'version' | 'new'
  existing: { file_id: string; filename: string; course_id: string | null; course_name: string | null; week_no: number | null } | null
  suggestion: Suggestion | null
}

export function previewLocal(items: LocalPreviewItem[]): Promise<{ items: LocalPreview[] }> {
  return fetchJson('/api/local/preview', jsonInit('POST', { items }))
}
