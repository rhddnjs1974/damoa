// 백엔드 API 호출 도우미. 경로는 항상 /api 로 시작한다(개발 서버가 백엔드로 프록시).

export class ApiError extends Error {
  readonly status: number // 0이면 서버에 닿지 못함
  readonly path: string | null

  constructor(status: number, message: string, path: string | null = null, options?: ErrorOptions) {
    super(message, options)
    this.name = 'ApiError'
    this.status = status
    this.path = path
  }
}

// 서버가 사람이 읽을 문구를 주지 않았을 때(500 평문, Vercel 504 HTML 등) 상태 번호로 고르는 안내.
// 요청 경로는 화면에 내지 않는다(오류 경계의 '자세히'에만 남김)
function statusMessage(status: number): string {
  if (status === 401) return '로그인이 풀렸습니다. 다시 로그인해 주세요'
  if (status === 403) return '이 작업을 할 권한이 없습니다'
  if (status === 404) return '찾는 항목이 없습니다. 이미 지워졌을 수 있습니다'
  if (status === 413) return '보낸 내용이 너무 큽니다. 파일 크기를 확인해 주세요'
  if (status === 429) return '요청이 너무 많습니다. 잠시 뒤 다시 시도해 주세요'
  if (status === 502 || status === 503 || status === 504) return '서버가 잠시 응답하지 않습니다. 잠시 뒤 다시 시도해 주세요'
  if (status >= 500) return '서버에서 문제가 생겼습니다. 잠시 뒤 다시 시도해 주세요'
  return '요청을 처리하지 못했습니다. 잠시 뒤 다시 시도해 주세요'
}

// FastAPI 오류 응답 { detail: { message } } 또는 { detail: "..." }에서 사람이 읽을 문구를 꺼낸다
async function errorMessage(response: Response): Promise<string> {
  try {
    const body = (await response.json()) as { detail?: unknown }
    const detail = body.detail
    // 우리 API는 한국어로 답한다. 한글이 없는 문자열은 프레임워크 기본 문구('Not Found' 등)라 상태별 안내로 바꾼다
    if (typeof detail === 'string') return /[가-힣]/.test(detail) ? detail : statusMessage(response.status)
    if (detail && typeof detail === 'object' && 'message' in detail) {
      return String((detail as { message: unknown }).message)
    }
    if (Array.isArray(detail)) return '입력값이 허용 범위를 벗어났습니다. 숫자와 길이를 확인해 주세요'
  } catch {
    // JSON이 아닌 응답
  }
  return statusMessage(response.status)
}

// 서버에 닿지 못함(인터넷 끊김, 서버 꺼짐, CORS 등). fetch는 이때 영어 TypeError('Failed to fetch')를 던진다
export const OFFLINE_MESSAGE = '서버에 연결하지 못했습니다. 인터넷 연결을 확인하고 다시 시도해 주세요'

export const STALE_BUNDLE_MESSAGE = '새 버전이 올라와 화면 파일이 바뀌었습니다. 새로고침한 뒤 다시 해 주세요'

function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === 'AbortError'
}

// 배포 뒤 열려 있던 탭이 옛 화면 조각(Vite 동적 import)을 찾다 실패한 경우. 새로고침하면 새 파일을 받는다
export function isStaleBundle(error: unknown): boolean {
  return (
    error instanceof Error &&
    /dynamically imported module|Importing a module script failed|error loading dynamically imported module/i.test(error.message)
  )
}

// fetch 자체가 실패하면 상태 0의 ApiError로 바꾼다(취소는 그대로 던짐)
export async function request(path: string, init?: RequestInit): Promise<Response> {
  try {
    return await fetch(path, init)
  } catch (error) {
    if (isAbort(error)) throw error
    throw new ApiError(0, OFFLINE_MESSAGE, path)
  }
}

export async function fetchJson<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await request(path, {
    ...init,
    headers: { Accept: 'application/json', ...init?.headers },
  })
  if (!response.ok) {
    throw new ApiError(response.status, await errorMessage(response), path)
  }
  if (response.status === 204) return undefined as T // 본문 없는 성공(예: 유사 파일 처리)
  try {
    return (await response.json()) as T
  } catch (error) {
    if (isAbort(error)) throw error
    // 본문을 읽다 끊김(TypeError) 또는 JSON이 아닌 응답(프록시 오류 화면 등, SyntaxError)
    if (error instanceof SyntaxError) {
      throw new ApiError(response.status, '서버 응답을 읽지 못했습니다. 잠시 뒤 다시 시도해 주세요', path, { cause: error })
    }
    throw new ApiError(0, OFFLINE_MESSAGE, path, { cause: error })
  }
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
  // 진행 중일 때만: 'courses' 과목 목록 받는 중, 'details' 과목별 과제·주차(끝낸 과목 수/대상 과목 수)
  // 'lectures'(12/6): 동기화 뒤 이번 학기 eClass 강의 자료를 받는 중
  progress_stage: 'courses' | 'details' | 'lectures' | null
  progress_done: number | null
  progress_total: number | null
  lecture_imported?: number | null // 이 동기화 뒤 받은 eClass 강의 자료 수
}

// 진행 중 동기화를 한 줄로('과목 3/7'). 진행 정보가 없으면(옛 서버, 막 시작) null
export function syncProgressText(run: SyncRun | null | undefined): string | null {
  if (!run || run.status !== 'RUNNING' || !run.progress_stage) return null
  if (run.progress_stage === 'courses') return '과목 목록 받는 중'
  if (run.progress_stage === 'lectures') return 'eClass 강의 자료 받는 중'
  if (!run.progress_total) return '과목 정리 중'
  return `과목 ${run.progress_done ?? 0}/${run.progress_total}`
}

// 'auth': 저장된 토큰으로 연결하지 못함(만료·eClass에서 지움·서버가 토큰을 풀지 못함) → 새 토큰을 넣어야 함.
// 'sync': eClass가 과목 목록을 주지 않음 → 잠시 뒤 다시. 'internal': 우리 서버 쪽 오류(eClass 탓이 아님)
export type LmsProblem = 'auth' | 'sync' | 'internal'

export type SyncState = {
  configured: boolean
  connection_status: string
  last_synced_at: string | null
  last_error: string | null
  problem: LmsProblem | null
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

// 직접 만든 프로젝트 과목(11/26). 과목 고르기·사이드바가 수업 과목과 따로 보인다
export type ProjectScope = 'SCHOOL' | 'EXTERNAL'

export type ProjectCourse = {
  id: string // 과목 id
  name: string
  project_id: string
  scope: ProjectScope
  status: ProjectStatus
  // 12/8 모음을 프로젝트로 합침: 종류(예전 모음 종류 포함), 포트폴리오에 넣었는지
  kind?: ProjectKind
  kind_label?: string
  in_portfolio?: boolean
}

export const SCOPE_LABEL: Record<ProjectScope, string> = { SCHOOL: '학교 프로젝트', EXTERNAL: '학교 밖 활동' }

export type TermsResponse = {
  terms: Term[]
  course_count: number // 수업 과목 수
  projects: ProjectCourse[]
  collections?: CollectionCourse[] // 11/29 모음
}

// ---- 모음(11/29, 11/28 팀 회의 '과목·프로젝트 말고도 여러 가지를 담기') ----
export type CollectionType = 'STUDY' | 'EXAM' | 'CLUB' | 'ACTIVITY' | 'CAREER' | 'OTHER'
export type CollectionCourse = { id: string; name: string; type: CollectionType; type_label: string; file_count: number }
// 서버 app/api/collections.py COLLECTION_TYPE_LABEL과 같은 순서·이름
export const COLLECTION_TYPES: { value: CollectionType; label: string; example: string }[] = [
  { value: 'STUDY', label: '개인 공부', example: '알고리즘 스터디' },
  { value: 'EXAM', label: '자격증·시험', example: '정보처리기사' },
  { value: 'CLUB', label: '동아리', example: '밴드 동아리' },
  { value: 'ACTIVITY', label: '대외활동', example: '서포터즈 7기' },
  { value: 'CAREER', label: '취업 준비', example: '자기소개서' },
  { value: 'OTHER', label: '기타', example: '읽을거리' },
]
// 11/29 다듬기: 빈 모음 화면에 종류별로 넣을 만한 것을 보인다(정한 예시)
const COLLECTION_EXAMPLES: Partial<Record<CollectionType, string>> = {
  STUDY: '강의 영상 정리, 책 요약, 문제 풀이 노트',
  EXAM: '기출 정리, 오답 노트, 접수 확인서·성적표',
  CLUB: '회의록, 발표 자료, 활동 사진',
  ACTIVITY: '활동 보고서, 수료증, 결과물',
  CAREER: '자기소개서, 이력서, 면접 준비 노트',
}

export function collectionExample(type: CollectionType | null | undefined): string | null {
  return (type && COLLECTION_EXAMPLES[type]) || null
}

export const createCollection = (body: { name: string; type: CollectionType }): Promise<CollectionCourse> =>
  fetchJson('/api/collections', jsonInit('POST', body))
export const patchCollection = (id: string, body: { name?: string; type?: CollectionType }): Promise<CollectionCourse> =>
  fetchJson(`/api/collections/${id}`, jsonInit('PATCH', body))
export const deleteCollection = (id: string): Promise<void> => fetchJson(`/api/collections/${id}`, { method: 'DELETE' })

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
  | { kind: 'gap'; term: null; gap: { from_label: string; to_label: string; missing: number; from_year?: number } }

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

export type OverlapCourse = {
  id: string
  name: string
  term_label: string
  is_current: boolean
  shared: string[]
  pair_count: number
  examples: { file_id: string; filename: string; other_file_id: string; other_filename: string }[]
}

export type Related = {
  catalog_links: number
  in_catalog: boolean
  earlier: RelatedCourse[]
  later: RelatedCourse[]
  same: RelatedCourse[]
  current_term_year: number | null
  overlap?: OverlapCourse[]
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
  module_item_id?: string | null // 이 파일을 내 필기로 붙인 강의안 항목(11/19)
  // 12/2 자료 종류. auto: 사용자가 고르지 않아 서버가 이름·출처로 추론한 것(reason에 이유)
  material_kind?: MaterialKind
  material_kind_auto?: boolean
  material_kind_reason?: string | null
  preview_text?: string | null // 12/2 과목 화면 카드 미리보기(본문 앞부분, 과목 화면에서만 옴)
  note_include?: boolean | null // 12/8 '요약에 넣기'에서 직접 고른 값(null = 기본값)
}

export type MaterialKind = 'LECTURE' | 'NOTE' | 'ASSIGNMENT' | 'OTHER' | 'SUMMARY'

export const MATERIAL_KIND_LABEL: Record<MaterialKind, string> = {
  LECTURE: '강의 자료',
  NOTE: '필기',
  ASSIGNMENT: '과제',
  OTHER: '그 밖',
  SUMMARY: '내 요약', // 12/7 시험 대비 '요약 추가'로 올린 요약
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
  // 과목 화면에 놓았는데 내용으로는 다른 과목으로 보이면 그 과목(score는 확신, 12/6)
  elsewhere?: { course_id: string; course_name: string; score: number } | null
  elsewhere_week?: number | null
  drop_date?: string | null // 달력 날짜 칸에 놓았을 때 그 날짜(과목을 못 찾았어도 남음, 11/19)
}

export type UploadResult = {
  file: FileItem
  suggestion: Suggestion
  text_method: string
  text_chars: number
  duplicate_of: { id: string; filename: string; pair_id?: string | null } | null
  similar?: SimilarHint[] // 이 파일로 새로 생긴 유사 쌍(11/19, 결정 5). 형식은 파일 끝 SimilarHint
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

// target: 과목 id(과목 카드) 또는 놓은 자리 { courseId, week, date }(11/19, 아래 UploadTarget)
export function uploadFiles(
  files: { file: File; path: string; placement?: Placement }[],
  target?: string | UploadTarget,
): Promise<{ results: UploadResult[] }> {
  const form = new FormData()
  for (const { file, path, placement } of files) {
    form.append('files', file, file.name)
    form.append('modified_at', String(file.lastModified))
    form.append('relative_path', path.includes('/') ? path : '')
    form.append('placement', placement ? JSON.stringify(placement) : '')
  }
  for (const [key, value] of Object.entries(targetFields(target))) if (value !== null) form.append(key, String(value))
  return fetchJson('/api/files', { method: 'POST', body: form })
}

// dropDate: 달력 날짜 칸에 놓았던 파일에 과목만 고르면 서버가 그 날짜로 주차를 정한다(주차를 비웠을 때만)
export function patchFile(id: string, courseId: string | null, weekNo: number | null, dropDate?: string | null): Promise<FileItem> {
  const body: Record<string, unknown> = { course_id: courseId, week_no: weekNo }
  if (dropDate && courseId && weekNo === null) body.drop_date = dropDate
  return fetchJson(`/api/files/${id}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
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
  supersede_kind?: 'version' | 'backup' | null // 옛 판이면 묶은 판(version) / 덮어쓴 판(backup)(11/19)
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

export type ResolveAction = 'overwrite' | 'keep_both' | 'merge' | 'not_similar'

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

// id: 강의안 항목 id(내 필기 붙이기), notes: 이 항목에 붙인 내 필기(11/19)
export type CourseItem = {
  id: string | null
  title: string
  kind: string
  html_url: string | null
  notes: FileItem[]
  // 12/8 eClass 강의 항목의 내용 종류(mp4, pdf, …)와 학교가 준 출석 상태(attendance | late | absent | none)·기간
  content_type?: string | null
  attendance?: string | null
  due_at?: string | null
  late_at?: string | null
  duration?: number | null
}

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
  week_no: number | null // 마감일이 학기 몇 주차인지(11/19)
  attached: FileItem[] // 내가 붙인 파일(eClass 제출 파일 files와 따로, 11/19)
}

// 과목 화면의 주차(11/19 4번 묶음): 기간(한국 날짜), 이번 주, 시험 주(이름 규칙으로 추정)
export type CourseWeek = {
  week_no: number
  module_names: string[]
  items: CourseItem[]
  files: FileItem[]
  start_date: string | null
  end_date: string | null
  is_current: boolean
  exam: string | null
  exam_reason: string | null
}

export type CourseDetail = {
  id: string
  name: string
  kind: 'LECTURE' | 'PROJECT' | 'COLLECTION' // 11/26 프로젝트 과목, 11/29 모음이면 주차 없이 자료 목록을 보인다
  project_id: string | null
  project_scope: ProjectScope | null
  collection_type?: CollectionType | null
  collection_type_label?: string | null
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
  // 12/6 eClass 강의 자료: 받아 둔 수, 이 과목에서 가져올 수 있는지(주차에 LearningX 강의 항목이 있음)
  lecture_material_count?: number
  lecture_source?: boolean
  current_term_year: number | null
  today: string | null // 서버가 본 오늘(한국 날짜)
  weeks: CourseWeek[]
  sections: { name: string; items: CourseItem[] }[]
  unweeked_files: FileItem[]
  // 11/28 '여러 곳에 속하게': 프로젝트 과목이면 다른 과목에서 연결한 파일, 수업 과목이면 파일마다 연결된 프로젝트
  linked_files?: FileItem[]
  file_projects?: Record<string, { project_id: string; course_id: string; name: string }[]>
  // 12/2 모음과 과목 연결: 모음이면 관련 과목, 수업 과목·프로젝트면 파일마다 들어간 모음
  related_courses?: CollectionRelatedCourse[]
  file_collections?: Record<string, { course_id: string; name: string }[]>
  assignments: CourseAssignment[]
  note_assignments?: boolean // 12/8 '과제 포함'(과목마다, 기본 꺼짐)
}

export type CollectionRelatedCourse = { id: string; name: string; term_label: string }

export function getCourse(id: string): Promise<CourseDetail> {
  return fetchJson(`/api/courses/${id}`)
}

// 12/6 eClass 강의 자료(PDF·파일)를 받는다. remaining이 0보다 크면 다시 부르면 이어 받는다
export type LectureImport = {
  imported: number
  same: number
  videos: number
  archives: number // 묶음 파일(ZIP 등)이라 받지 않음(12/7)
  remaining: number
  failed: number
  no_room: boolean
  errors: string[]
}

export function importLectureMaterials(courseId: string): Promise<LectureImport> {
  return fetchJson(`/api/courses/${courseId}/lecture-materials`, { method: 'POST' })
}

// ---- 로그인·내 eClass 토큰 ------------------------------------------------------

// 12/6: eClass를 연결할 수 있는 학교(서버 app/domain/services/schools.py의 목록)
export type School = { key: string; name: string; base_url: string }

export type LmsState = {
  base_url: string
  school?: School | null // 목록에 없는 주소(내 PC·테스트용)면 null
  schools?: School[]
  can_change_school?: boolean // eClass 토큰과 가져온 데이터가 없을 때만 true
  configured: boolean
  token_saved: boolean
  token_set_at: string | null
  status: string
  last_synced_at: string | null
  problem: LmsProblem | null
}

export type Me = {
  id: string
  email: string | null
  display_name: string
  lms: LmsState
  is_admin: boolean // 지표 화면(배포 설정 ADMIN_EMAILS)
  // 사용 통계(Amplitude, 11/16 결정: 기본 꺼짐·동의해야 보냄). consent null = 아직 묻지 않음, api_key null = 받을 곳 없음
  analytics: { consent: boolean | null; api_key: string | null; server_zone: string }
  ai_tools?: boolean // AI 학습 도구를 켰는지(서버 AI_TOOLS_ENABLED, 11/26 기본 꺼짐). 없으면 꺼진 것으로 본다(ai/enabled.ts)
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
  const response = await request('/api/auth/logout', { method: 'POST' })
  if (!response.ok && response.status !== 401) throw new ApiError(response.status, '로그아웃하지 못했습니다')
}

export function saveLmsToken(token: string): Promise<LmsState> {
  return fetchJson('/api/lms/token', jsonInit('PUT', { token }))
}

export function setLmsSchool(school: string): Promise<LmsState> {
  return fetchJson('/api/lms/school', jsonInit('PUT', { school }))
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
  // 12/9 eClass 강의 영상도 과제처럼 온다(kind 'video', id는 주차 항목). attendance는 학교가 준 출석 상태
  kind?: 'assignment' | 'video'
  attendance?: 'attendance' | 'late' | 'absent' | 'none' | null
  unlock_at?: string | null
  late_at?: string | null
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
  week: { start: string; total: number; done: number; video_total?: number; video_done?: number }
  upcoming: DashboardAssignment[] // 오늘 다음 날부터 7일 안 마감(달력 범위와 상관없이)
  // 12/6 이번 학기 과목의 제출 기한 없는 과제(교수님이 기한을 자료 안에만 적은 경우)
  undated?: { id: string; course_id: string; course_name: string; title: string; done: boolean; html_url: string | null }[]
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
// Vercel Blob 직접 올리기. 라이브러리 오류는 영어라('Vercel Blob: ...') 한국어 안내로 바꾸고 원래 오류는 cause에 둔다
// Blob 경로: u/<내 id>/<파일마다 새 32자리 16진수>/<이름>(11/20 재검토 4번). 서버는 이 꼴만 토큰을 준다. 경로가 파일마다
// 고유하고 무작위 꼬리·덮어쓰기가 없어 토큰 하나에 실물 하나이고, 서버가 그 경로가 등록됐는지로 '아직 등록 안 된 양'을 센다
export function blobPath(userId: string, name: string): string {
  const id = crypto.randomUUID().replace(/-/g, '')
  return `u/${userId}/${id}/${name}`
}

// 12/8 파일럿 '올리는 중 0/n에서 멈춤': 저장소로 보내는 요청 하나가 응답 없이 멈추면 화면이 끝없이 기다렸다
// (운영 기록: 업로드 허가 7개를 받은 뒤 등록 요청이 오지 않음). 진행이 STALL_MS 동안 없으면 끊고 다시 누르게 안내한다
const STALL_MS = 60_000 // 정한 값. 느린 와이파이에서도 1분 동안 한 바이트도 안 가면 멈춘 것으로 본다

export type BlobProgress = (p: { index: number; name: string; fraction: number }) => void

async function putBlob(
  pathname: string,
  file: File,
  multipart: boolean,
  onProgress?: (fraction: number) => void,
): Promise<{ pathname: string }> {
  const abort = new AbortController()
  let stalled = false
  let timer = 0
  const watch = () => {
    window.clearTimeout(timer)
    timer = window.setTimeout(() => {
      stalled = true
      abort.abort()
    }, STALL_MS)
  }
  try {
    const { put } = await import('@vercel/blob/client')
    // 업로드 토큰은 라이브러리의 upload() 대신 여기서 직접 받는다(11/20 재검토 5번). upload()는 토큰 요청이
    // 실패하면 응답 본문을 읽지 않고 상태도 버린 채 영어 BlobError('Failed to retrieve the client token')만 던진다
    // (@vercel/blob 2.8.2 dist/client.js retrieveClientToken). 그래서 서버의 429(한 시간 상한)·413(저장 공간)·401 안내가
    // 화면에 닿지 않았다. fetchJson으로 받으면 서버가 준 상태와 한국어 문구가 ApiError에 그대로 남는다.
    // 요청 본문과 응답은 upload()가 보내던 것과 같다(type, payload{pathname, clientPayload, multipart} → clientToken)
    const { clientToken } = await fetchJson<{ clientToken: string }>(
      '/api/blob-upload',
      jsonInit('POST', {
        type: 'blob.generate-client-token',
        payload: { pathname, clientPayload: JSON.stringify({ size: file.size }), multipart }, // 크기는 토큰 최대 크기와 남은 칸 계산에 쓴다
      }),
    )
    // 토큰을 넣은 put()은 upload()와 같은 함수(createPutMethod)이고 토큰을 얻는 단계만 없다
    watch()
    return await put(pathname, file, {
      access: 'private',
      token: clientToken,
      multipart,
      contentType: file.type || undefined,
      abortSignal: abort.signal,
      onUploadProgress: (e) => {
        watch()
        onProgress?.(e.total > 0 ? e.loaded / e.total : 0)
      },
    })
  } catch (error) {
    if (stalled)
      throw new ApiError(
        0,
        `'${file.name}'을(를) 올리는 중 1분 동안 진행이 없어 멈췄습니다. 인터넷 연결을 확인하고 다시 눌러 주세요. 다 올라간 파일은 다시 올리지 않습니다`,
        '/api/blob-upload',
        { cause: error },
      )
    // 토큰 단계의 서버 거절과 연결 실패는 fetchJson이 이미 한국어 ApiError로 바꿔 두었으므로 그대로 올린다
    if (isAbort(error) || error instanceof ApiError) throw error
    // 라이브러리는 연결 문제를 fetch의 TypeError 그대로 던진다(onLine은 와이파이가 흔들려도 true로 남는 일이 많음)
    const offline = (typeof navigator !== 'undefined' && navigator.onLine === false) || error instanceof TypeError
    if (!offline && !isStaleBundle(error)) {
      // 토큰을 받은 뒤 남은 칸보다 큰 파일(토큰에 적힌 최대 크기 초과)도 라이브러리는 영어 오류로 바꾼다(11/19 검토 4번).
      // 용량을 다시 읽어 넘쳤으면 서버와 같은 한국어 안내를 낸다(미리 확인을 같이 통과한 동시 올리기도 여기서 걸린다)
      const full = await storageFullAfterFailure(file.size)
      if (full) throw new ApiError(413, full, '/api/blob-upload', { cause: error })
    }
    // 여기까지 오면 토큰은 받았으므로(로그인은 살아 있음) 로그인 확인을 권하지 않는다(11/20 재검토 5번)
    const message = isStaleBundle(error)
      ? STALE_BUNDLE_MESSAGE
      : offline
        ? OFFLINE_MESSAGE
        : `'${file.name}'을(를) 파일 저장소에 올리지 못했습니다. 잠시 뒤에 다시 시도해 주세요`
    throw new ApiError(0, message, '/api/blob-upload', { cause: error })
  } finally {
    window.clearTimeout(timer)
  }
}

// 올리기 실패 뒤 용량을 다시 읽어, 이 파일이 들어갈 칸이 없으면 안내 문구를 돌려준다. 읽지 못하면 null(원래 안내를 씀)
async function storageFullAfterFailure(size: number): Promise<string | null> {
  try {
    const usage = await getStorage()
    return usage.used_bytes + size > usage.limit_bytes ? storageFullMessage(usage.used_bytes, usage.limit_bytes) : null
  } catch {
    return null
  }
}

export async function uploadViaBlob(
  files: { file: File; path: string; placement?: Placement }[],
  userId: string,
  target?: string | UploadTarget,
  onProgress?: BlobProgress, // 파일마다 저장소로 보낸 비율(묶음 안 순번). 등록 전에도 화면 숫자가 움직이게(12/8)
): Promise<{ results: UploadResult[] }> {
  await checkStorageRoom(files.map(({ file }) => file.size)) // 1인 저장 상한(11/19 결정 11)
  // 묶음(최대 30개)을 다 올린 뒤에 한 번에 등록한다. 도중에 한 파일이 실패하면(토큰 429·413, 연결 끊김) 그 오류를
  // 그대로 올리고 등록은 부르지 않는다. 이 묶음에서 앞서 올라간 실물은 등록되지 않은 채 남지만 용량에 잡히지 않고,
  // 서버의 고아 실물 정리(sweep_orphan_blobs)가 지운다(11/20 재검토 5번)
  const items = []
  for (const [index, { file, path, placement }] of files.entries()) {
    const safe = file.name.replace(/[^\w.\-가-힣]/g, '_').slice(-120) || 'file'
    onProgress?.({ index, name: file.name, fraction: 0 })
    const blob = await putBlob(blobPath(userId, safe), file, file.size > 8 * 1024 * 1024, (fraction) =>
      onProgress?.({ index, name: file.name, fraction }),
    )
    onProgress?.({ index, name: file.name, fraction: 1 })
    items.push({
      pathname: blob.pathname,
      filename: file.name,
      content_type: file.type || null,
      modified_at: file.lastModified,
      relative_path: path.includes('/') ? path : '',
      placement: placement ?? null,
    })
  }
  return fetchJson('/api/files/register', jsonInit('POST', { items, ...targetFields(target) }))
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
  course_id: string // 11/26 이 프로젝트의 과목(/courses/:course_id)
  scope: ProjectScope
  scope_label: string
  related_course: CourseRef | null
  start_date: string | null
  end_date: string | null
  progress_done: number
  progress_total: number
  is_public: boolean
  updated_at: string
  // 12/8 포트폴리오에 넣었는지(체크한 것만 포트폴리오 탭에), 다음 할 일 한 줄과 날짜
  in_portfolio?: boolean
  next_todo?: string | null
  next_due?: string | null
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
  scope: ProjectScope
  in_portfolio: boolean
  next_todo: string | null
  next_due: string | null
  kind: ProjectKind
}>

// 12/8 모음을 프로젝트로 합치며 예전 모음 종류(개인 공부·자격증·시험·동아리·취업 준비·기타)가 늘었다
export type ProjectKind =
  | 'TEAM_PROJECT'
  | 'PERSONAL_PROJECT'
  | 'EXTRACURRICULAR'
  | 'CONTEST'
  | 'STUDY'
  | 'EXAM'
  | 'CLUB'
  | 'CAREER'
  | 'OTHER'

export const PROJECT_KIND_LABEL: Record<ProjectKind, string> = {
  TEAM_PROJECT: '팀 프로젝트',
  PERSONAL_PROJECT: '개인 프로젝트',
  EXTRACURRICULAR: '대외활동',
  CONTEST: '공모전',
  STUDY: '개인 공부',
  EXAM: '자격증·시험',
  CLUB: '동아리',
  CAREER: '취업 준비',
  OTHER: '기타',
}

// 처음 만들 때 포트폴리오에 넣는 종류(서버 PORTFOLIO_KINDS와 같음). 나머지는 체크해야 들어간다
export const PORTFOLIO_KINDS: ProjectKind[] = ['TEAM_PROJECT', 'PERSONAL_PROJECT', 'EXTRACURRICULAR', 'CONTEST']
export const PROJECT_KINDS = Object.keys(PROJECT_KIND_LABEL) as ProjectKind[]
// 구분을 고르지 않았을 때: 팀 프로젝트는 학교, 나머지는 학교 밖(서버 기본값과 같음)
export function defaultScope(kind: ProjectKind): ProjectScope {
  return kind === 'TEAM_PROJECT' ? 'SCHOOL' : 'EXTERNAL'
}

// 11/26: 제목만으로 만들 수 있다. 템플릿을 고르지 않으면 종류의 템플릿
export type ProjectCreate = {
  title: string
  template_key?: string | null
  kind?: ProjectKind | null
  scope?: ProjectScope | null
  related_course_id?: string | null
  start_date?: string | null
  end_date?: string | null
  in_portfolio?: boolean | null
}

export type Candidate = { file: FileItem; assignment_title: string | null; submitted_at: string | null; added: boolean }

export const getTemplates = (): Promise<ProjectTemplate[]> => fetchJson('/api/portfolio/templates')
export const getProjects = (): Promise<ProjectSummary[]> => fetchJson('/api/projects')
export const getProject = (id: string): Promise<ProjectDetail> => fetchJson(`/api/projects/${id}`)
export const createProject = (body: ProjectCreate): Promise<ProjectDetail> =>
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
  photo: ProfilePhoto | null // 수상 사진(11/19). 내 화면에서만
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
  photo_file_id?: string | null // 새 수상은 필수(uploadProfilePhoto로 먼저 올림)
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
    await checkStorageRoom([file.size]) // 1인 저장 상한(11/19 결정 11, 검토 4번: 증빙도 내 용량에 든다)
    const safe = file.name.replace(/[^\w.\-가-힣]/g, '_').slice(-120) || 'file'
    const blob = await putBlob(blobPath(userId, `evidence-${safe}`), file, false)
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
// 서버는 보낸 칸만 고친다(11/19 검토 10번). 빠진 칸은 그대로 둔다
export const savePublicSettings = (body: {
  slug: string
  is_enabled: boolean
  headline?: string | null
  public_name?: string | null
  affiliation?: string | null
}): Promise<PublicSettings> => fetchJson('/api/public-profile', jsonInit('PUT', body))

export type PublicProfileView = {
  name: string
  affiliation: string | null
  headline: string | null
  desired_role: string | null
  skill_tags: string[]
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
  budget_for_user_usd: number // 내가 멈추는 서비스 전체 비용(예산 - 시연 몫, 11/19 결정 11)
  demo_reserve_usd: number // 나에게 적용한 시연 몫(관리자·시연 계정은 0)
  blocked_reason: string | null
  max_input_chars: number
  typical_seconds: Partial<Record<ToolKey, number>> // 도구별 보통 걸리는 시간(초). 기록이 없으면 빠짐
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

export type ReuseBehavior = 'past_material' | 'artifact_reopen' | 'quiz_retry' | 'portfolio_import' | 'processed_reopen' | 'related_open'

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

// --- 유사 파일 판단 검증·옛 판(11/19, 팀원 피드백 4-1, 4-3) ---

// 과목 화면 '내 자료' 맨 아래 옛 판 칸: 묶은 판과 덮어쓴 판, 대신 남은 대표 파일
export type OldVersion = SimilarFile & { kept_id: string; kept_filename: string }

export function getCourseOldVersions(courseId: string): Promise<OldVersion[]> {
  return fetchJson(`/api/courses/${courseId}/old-versions`)
}

// '비슷하지 않음'으로 처리한 쌍과 되돌리기
export function getDismissedPairs(): Promise<SimilarPair[]> {
  return fetchJson('/api/similar/dismissed')
}

export async function reopenPair(id: string): Promise<void> {
  await fetchJson<unknown>(`/api/similar/${id}/reopen`, { method: 'POST' })
}

// ---------------------------------------------------------------------------
// 관리자 지표: M2 자동 분류 수정률, M3 자료 탐색, M4 비용(11/19, 서비스 전체 집계만. 사람별 목록 없음)
// ---------------------------------------------------------------------------

export type ClassificationCount = {
  files: number
  auto_classified: number
  decided: number
  confirmed: number
  corrected: number
  users: number
  correction_rate: number | null
  correction_rate_of_decided: number | null
}

export type SearchGroup = {
  tag: string | null
  attempts: number
  successes: number
  success_rate: number | null
  timed_attempts: number
  median_ms: number | null
  mean_ms: number | null
  success_median_ms: number | null
  success_mean_ms: number | null
  rows: number
  zero_result_rows: number
  zero_result_rate: number | null
  users: number
  ranks: { rank: string; clicks: number }[]
}

export type CostWindow = {
  start: string
  end: string
  calls: number
  failed_calls: number
  cost_usd: number
  unknown_cost_calls: number
  ai_users: number
  active_users: number
  cost_per_active_user: number | null
  features: { feature: string; calls: number; cost_usd: number; unknown_cost_calls: number; users: number }[]
}

export type ServiceSummary = {
  days: number
  scope: 'all'
  start: string
  end: string
  classification: {
    total: ClassificationCount
    rows: number
    ways: { way: string; count: ClassificationCount }[]
    weeks: { start: string; end: string; count: ClassificationCount }[]
  }
  search: { rows: number; users: number; groups: SearchGroup[] }
  cost_period: CostWindow
  cost_month: CostWindow
  storage: { bytes: number; files: number; users: number }
}

export function getServiceSummary(days: 7 | 30 | 90): Promise<ServiceSummary> {
  return fetchJson(`/api/metrics/summary?days=${days}&scope=all`)
}

// ---------------------------------------------------------------------------
// AI 결과 정확도 검증(11/19): 근거 확인(1층), 사용자 수정·틀림 표시(2층). docs/ai-tools.md
// 항목 키(cards.0, nodes.12 등)는 늘 처음 만든 결과 기준이다
// ---------------------------------------------------------------------------

export type ArtifactGrounding = { rule: number; items: Record<string, boolean>; checked: number; found: number; rate: number | null }
export type ArtifactQuality = {
  grounding?: ArtifactGrounding // 11/19 이전에 만든 산출물에는 없다
  flags?: Record<string, string> // 틀림 표시한 항목 키 → 표시한 시각
  original?: { data: unknown; saved_at: string } // 처음 고쳐 저장할 때 한 번 보관한 AI 결과
}
export type ArtifactReview = {
  origin?: Record<string, string> | null // 지금 항목 키 → 그대로 남은 처음 항목 키(고친 적이 없으면 null)
  edit?: {
    items: number
    changed: number
    removed: number
    added: number
    moved?: number // 마인드맵: 글은 그대로이고 위 노드만 바뀐 항목(수정률에 넣지 않음)
    edit_rate: number | null
    known: boolean
  }
}
export const flagArtifactItem = (id: string, key: string, wrong: boolean): Promise<ArtifactItem> =>
  fetchJson(`/api/artifacts/${id}/flags`, jsonInit('POST', { key, wrong }))

// 판별·생성 품질(11/19, 관리자 지표 화면). 형식은 backend similar_quality, ai_quality 설명 그대로
export type QualityRate = { resolved: number; not_similar: number; not_similar_rate: number | null }
export type AiQualityRow = {
  artifacts: number
  grounded_artifacts: number
  avg_grounding_rate: number | null
  grounding_checked: number
  grounding_found: number
  edited_artifacts: number
  edited_ratio: number | null
  items: number
  changed_items: number
  removed_items: number
  added_items: number
  item_edit_rate: number | null
  flagged_items: number
  flagged_artifacts: number
  deleted_artifacts: number // artifacts 중 지운 산출물(지울 때 남긴 품질 요약으로 셈)
}
export type QualityMetrics = {
  days: number
  start: string // 기간(재사용률과 같음: 한국 날짜 N일, 오늘 포함)
  end: string
  similar: {
    resolved: number
    open: number
    by_resolution: Record<string, number>
    not_similar_rate: number | null
    by_kind: Record<string, QualityRate>
    by_score: (QualityRate & { band: string; low: number; high: number })[]
  }
  ai: { tools: Record<string, AiQualityRow>; total: AiQualityRow }
  // 11/28 파일 처리 단계(docs/enrich.md '지표'). 옛 서버 응답에는 없을 수 있다
  enrich?: EnrichQuality
}

export type EnrichQuality = {
  handwriting: Record<string, number> // 필기 인식 상태별 파일 수(pending·running·done·failed·skipped)
  transcripts: number
  highlights: Record<string, { cards: number; agree: number; disagree: number; agree_rate: number | null }> // rule | ai
  ai: { feature: string; calls: number; cost_usd: number; unknown_cost_calls: number }[]
}

export function getQualityMetrics(days: 7 | 30 | 90): Promise<QualityMetrics> {
  return fetchJson(`/api/metrics/quality?days=${days}`)
}

// ---- 놓은 자리로 올리기·내 파일 붙이기(11/19 4번 묶음) ----------------------------------------

// 올릴 때 정한 자리. courseId만: 과목 카드(주차는 서버가 찾음). courseId + week: 과목 화면 주차 칸(그대로 고정).
// date(YYYY-MM-DD, 한국 날짜): 달력 날짜 칸(과목은 자동 분류, 주차는 그 날짜의 학기 주차). date는 courseId와 함께 쓰지 않는다
export type UploadTarget = { courseId?: string | null; week?: number | null; date?: string | null }

function targetFields(target?: string | UploadTarget): { course_id: string | null; week_no: number | null; drop_date: string | null } {
  const t: UploadTarget = typeof target === 'string' ? { courseId: target } : (target ?? {})
  return { course_id: t.courseId || null, week_no: t.courseId && t.week != null ? t.week : null, drop_date: t.date || null }
}

// 내 필기를 강의안 항목에 붙이기(null이면 떼기). 붙이면 서버가 파일을 그 항목의 과목·주차로 옮긴다
export function setNoteItem(fileId: string, moduleItemId: string | null, asLecture = false): Promise<FileItem> {
  return fetchJson(`/api/files/${fileId}/module-item`, jsonInit('PUT', { module_item_id: moduleItemId, as_lecture: asLecture }))
}

// ---- 12/2 자료 종류, 세 번째 구역, 모음과 과목 연결(docs/plan-2026-12-02.md) ----

// 자료 종류 고르기. null이면 고른 값을 지우고 다시 추론
export function setMaterialKind(fileId: string, kind: MaterialKind | null): Promise<FileItem> {
  return fetchJson(`/api/files/${fileId}/material-kind`, jsonInit('PUT', { kind }))
}

// 12/8 '요약에 넣기'. null이면 기본값으로(과제물은 과목의 '과제 포함', 나머지는 넣음)
export function setNoteInclude(fileId: string, include: boolean | null): Promise<FileItem> {
  return fetchJson(`/api/files/${fileId}/note-include`, jsonInit('PUT', { include }))
}

// 12/8 과목마다 '과제 포함'(기본 꺼짐)
export function setNoteAssignments(courseId: string, on: boolean): Promise<{ on: boolean }> {
  return fetchJson(`/api/courses/${courseId}/note-assignments`, jsonInit('PUT', { on }))
}

// 노트에 들어가는지(직접 고른 값이 먼저, 없으면 과제물은 과목의 '과제 포함', 나머지는 넣음). 서버 course_notes.included와 같은 규칙
export function inNote(f: FileItem, noteAssignments: boolean): boolean {
  if (f.note_include !== null && f.note_include !== undefined) return f.note_include
  return f.material_kind === 'ASSIGNMENT' ? noteAssignments : true
}

export type WeekFocus = {
  week_no: number | null
  shared: { concept: string; lecture_files: string[]; my_files: string[] }[]
  emphasis: { text: string; file_id: string; filename: string }[]
}

export function getCourseFocus(courseId: string): Promise<WeekFocus[]> {
  return fetchJson(`/api/courses/${courseId}/focus`)
}

export function addCollectionFile(collectionId: string, fileId: string): Promise<void> {
  return fetchJson(`/api/collections/${collectionId}/files`, jsonInit('POST', { file_id: fileId }))
}

export function removeCollectionFile(collectionId: string, fileId: string): Promise<void> {
  return fetchJson(`/api/collections/${collectionId}/files/${fileId}`, { method: 'DELETE' })
}

export function setRelatedCourses(collectionId: string, courseIds: string[]): Promise<CollectionRelatedCourse[]> {
  return fetchJson(`/api/collections/${collectionId}/related-courses`, jsonInit('PUT', { course_ids: courseIds }))
}

export type CollectionRelatedFile = {
  id: string
  filename: string
  course_id: string
  course_name: string
  week_no: number | null
  shared: string[]
  in_collection: boolean
}

export function getCollectionRelated(collectionId: string): Promise<CollectionRelatedFile[]> {
  return fetchJson(`/api/collections/${collectionId}/related`)
}

// 과제에 내 파일 붙이기·떼기(eClass 제출물과 따로 '내가 붙인 파일')
export function attachToAssignment(assignmentId: string, fileId: string): Promise<FileItem> {
  return fetchJson(`/api/assignments/${assignmentId}/files`, jsonInit('POST', { file_id: fileId }))
}

export async function detachFromAssignment(assignmentId: string, fileId: string): Promise<void> {
  await fetchJson<unknown>(`/api/assignments/${assignmentId}/files/${fileId}`, { method: 'DELETE' })
}

// ---- 11/19 4번 묶음: 홈 달력 일정·과목 줄 ------------------------------------------------
// 같은 GET /api/dashboard 응답에 더해진 값(events, term_end, 과목 줄 값)을 쓰는 타입. 위 Dashboard는 그대로 둔다

// 직접 넣는 넷(개인·팀플·시험·수업)과 eClass가 주는 둘(일정·공지), 12/8 프로젝트 '다음 할 일'(날짜를 넣은 것만, 고치기는 프로젝트 화면에서)
export type CalendarKind = 'personal' | 'team' | 'exam' | 'class' | 'lms_event' | 'lms_announcement' | 'project_todo'
export type ManualCalendarKind = 'personal' | 'team' | 'exam' | 'class'

export type HomeEvent = {
  id: string
  kind: CalendarKind
  title: string
  start_at: string // 이번 횟수의 시작(반복이면 그날)
  end_at: string | null
  all_day: boolean
  repeat_days: number[] // 매주 반복 요일(월=0 … 일=6, 한국 시간). 비면 반복 없음
  repeat_until: string | null // 반복 마지막 날(YYYY-MM-DD, 그날 포함)
  series_start_at: string // 저장된 첫 시작(고치기 화면용)
  series_end_at: string | null
  course_id: string | null
  course_name: string | null
  memo: string | null
  source: 'manual' | 'canvas'
  html_url: string | null // eClass 일정·공지만
  editable: boolean // 직접 넣은 일정만
}

export type CourseRow = CourseCard & {
  week_item_count: number // 이번 주차 eClass 주차 항목 수
  week_first_item: string | null
  similar_count: number // 이 과목 파일이 낀 정리할 유사 파일 쌍 수
}

export type HomeDashboard = Omit<Dashboard, 'courses'> & {
  courses: CourseRow[]
  events: HomeEvent[]
  term_end: string | null // 이번 학기 마지막 날(매주 반복의 기본 끝)
}

export function getHomeDashboard(start: string, end: string): Promise<HomeDashboard> {
  return fetchJson(`/api/dashboard?start=${start}&end=${end}`)
}

export type CalendarEventInput = {
  kind: ManualCalendarKind
  title: string
  start_at: string // 시간대가 붙은 ISO(화면은 +09:00)
  end_at: string | null
  all_day: boolean
  repeat_days: number[]
  repeat_until: string | null // 비우면 서버가 이번 학기 마지막 날로
  course_id: string | null
  memo: string | null
}

export function createCalendarEvent(body: CalendarEventInput): Promise<HomeEvent> {
  return fetchJson('/api/calendar/events', jsonInit('POST', body))
}

export function updateCalendarEvent(id: string, body: Partial<CalendarEventInput>): Promise<HomeEvent> {
  return fetchJson(`/api/calendar/events/${id}`, jsonInit('PATCH', body))
}

export function deleteCalendarEvent(id: string): Promise<void> {
  return fetchJson(`/api/calendar/events/${id}`, { method: 'DELETE' })
}

// --- 유사 파일 홈 연동(11/19, 팀원 피드백 4-2·4-4, 결정 5) ---
// 올리기 응답의 결과마다 그 파일로 새로 생긴 유사 쌍의 상대 파일. duplicate_of(같은 내용)와 같은 상대는 여기 없고
// duplicate_of.pair_id로 온다. 판단 창 카드는 고르지 않아도 되는 '비슷한 파일 있음' 한 줄만 보인다
export type SimilarKindName = 'same' | 'similar' | 'name'
export type SimilarHint = { pair_id: string; file_id: string; filename: string; kind: SimilarKindName }


// ---- 수상 사진 갤러리와 프로필 카드(11/19 5번 묶음, 결정 7·후보 22) ------------------------------

export type ProfilePhoto = { id: string; filename: string; content_type: string | null; size_bytes: number | null; has_content: boolean }

// 사진은 화면에서 줄이고 촬영 정보를 지운 JPEG(frontend/src/portfolio/photo.ts)를 올린다. 등록·바꾸기 전에 먼저 올린다
export async function uploadProfilePhoto(file: File, mode: 'blob' | 'direct', userId: string): Promise<ProfilePhoto> {
  if (mode === 'blob') {
    await checkStorageRoom([file.size]) // 1인 저장 상한(11/19 결정 11, 검토 4번: 수상 사진도 내 용량에 든다)
    const safe = file.name.replace(/[^\w.\-가-힣]/g, '_').slice(-120) || 'photo.jpg'
    const blob = await putBlob(blobPath(userId, `photo-${safe}`), file, false)
    return fetchJson('/api/profile-photos/register', jsonInit('POST', { pathname: blob.pathname, filename: file.name }))
  }
  const form = new FormData()
  form.append('file', file, file.name)
  return fetchJson('/api/profile-photos', { method: 'POST', body: form })
}

export const setProfilePhoto = (itemId: string, photoFileId: string): Promise<ProfileItem> =>
  fetchJson(`/api/profile-items/${itemId}/photo`, jsonInit('PUT', { photo_file_id: photoFileId }))

export type ProfileCard = {
  name: string
  desired_role: string | null
  headline: string | null
  skill_tags: string[]
  tag_suggestions: string[] // 프로젝트 '사용 기술'에서 모은 후보
  counts: { awards: number; certifications: number; languages: number; projects: number }
  is_public: boolean
}

export const getProfileCard = (): Promise<ProfileCard> => fetchJson('/api/profile-card')
export const saveProfileCard = (body: Partial<{ desired_role: string | null; headline: string | null; skill_tags: string[] }>): Promise<ProfileCard> =>
  fetchJson('/api/profile-card', jsonInit('PUT', body))


// ---- 내가 쓴 용량과 내 파일 지우기(11/19 결정 11, 1인 저장 상한 200MB) -------------------------

// 수상 사진·증빙 파일의 쓰임(11/19 검토 1번). 지우면 그 수상·항목에서 사진·증빙이 빠지므로 목록과 확인 문구에 보인다
export type StorageUse = {
  kind: 'award_photo' | 'evidence' | 'unused_photo' | 'unused_evidence'
  title: string | null // award_photo·evidence일 때 수상·항목 이름
}

export type StorageFile = {
  id: string
  filename: string
  size_bytes: number
  origin: string
  course_id: string | null
  course_name: string | null
  created_at: string
  old_version: boolean // 옛 판·백업본(목록에서 빠진 파일)
  version_count: number // 지우면 함께 지워지는 옛 판 수
  uses: StorageUse[] // 수상 사진·증빙 파일만. 내가 올린 자료는 빈 목록
}

// 목록에 보이는 쓰임 한 줄
export function storageUseLabel(use: StorageUse): string {
  switch (use.kind) {
    case 'award_photo':
      return `'${use.title ?? ''}' 수상 사진`
    case 'evidence':
      return `'${use.title ?? ''}' 증빙`
    case 'unused_photo':
      return '쓰지 않는 사진'
    case 'unused_evidence':
      return '연결 없는 증빙'
  }
}

// 지우기 확인 문구에 덧붙이는 경고(연결된 사진·증빙만). 없으면 빈 문자열
export function storageUseWarning(uses: StorageUse[] | undefined): string {
  return (uses ?? [])
    .map((use) =>
      use.kind === 'award_photo'
        ? ` '${use.title ?? ''}' 수상의 사진도 빠집니다.`
        : use.kind === 'evidence'
          ? ` '${use.title ?? ''}'의 증빙도 빠집니다.`
          : '',
    )
    .join('')
}

export type StorageUsage = {
  used_bytes: number
  limit_bytes: number
  files: StorageFile[] // 실물이 있는 내 파일 큰 순 20개
}

export type DeleteFileResult = { deleted: number; old_versions: number; freed_bytes: number; used_bytes: number }

export function getStorage(): Promise<StorageUsage> {
  return fetchJson('/api/storage')
}

export function deleteMyFile(id: string): Promise<DeleteFileResult> {
  return fetchJson(`/api/files/${id}`, { method: 'DELETE' })
}

// 바이트를 MB 숫자로(소수 한 자리, .0은 뺌). 서버 안내 문구(my_files.mb_text)와 같은 꼴
export function mbText(bytes: number): string {
  const value = Math.round((bytes / (1024 * 1024)) * 10) / 10
  return Number.isInteger(value) ? value.toFixed(0) : value.toFixed(1)
}

export function storageFullMessage(used: number, limit: number): string {
  return `저장 공간 ${mbText(limit)}MB 중 ${mbText(used)} MB를 쓰고 있어 이 파일을 올릴 수 없습니다. 설정에서 안 쓰는 파일을 지워 주세요`
}

// 배포 서버(Blob 올리기) 전용 미리 확인: 업로드 토큰을 거절당하면 라이브러리가 영어 오류로 바꿔 버리므로,
// 올리기 전에 남은 칸을 보고 서버와 같은 한국어 안내를 낸다. 서버도 토큰을 줄 때와 등록할 때 다시 확인한다
async function checkStorageRoom(sizes: number[]): Promise<void> {
  const usage = await getStorage()
  const incoming = sizes.reduce((sum, size) => sum + size, 0)
  if (usage.used_bytes + incoming > usage.limit_bytes) {
    throw new ApiError(413, storageFullMessage(usage.used_bytes, usage.limit_bytes), '/api/storage')
  }
}

// ---- 계정 관리(11/20 6번 묶음): 개인정보 안내·동의, 비밀번호, 탈퇴, eClass 데이터 지우기 ----------------------
// 서버: backend/app/api/account.py. Me의 새 칸(cohort, privacy_required, privacy_version)은 아래 도우미로 읽는다
// (옛 서버 응답에는 없어서 없으면 동의 화면을 띄우지 않는다)

type MeAccount = Me & { cohort?: string; privacy_required?: boolean; privacy_version?: string }

export function privacyRequired(me: Me): boolean {
  return (me as MeAccount).privacy_required === true
}

export function isPilot(me: Me): boolean {
  return (me as MeAccount).cohort === 'pilot'
}

export type PrivacyInfo = {
  version: string // 안내 판 번호
  operator: string // 운영 주체
  contact: string | null // 문의 연락처. null이면 아직 정하지 않음
  pilot_delete_date: string // 파일럿 데이터를 지우는 날(YYYY-MM-DD)
  analytics_enabled: boolean // 이 서버에 사용 통계 받을 곳이 설정돼 있는지
}

export function getPrivacyInfo(): Promise<PrivacyInfo> {
  return fetchJson('/api/privacy')
}

export function agreePrivacy(version: string): Promise<Me> {
  return fetchJson('/api/auth/privacy', jsonInit('PUT', { version }))
}

export function signupWithConsent(input: {
  email: string
  password: string
  display_name: string
  signup_code: string
  privacy_agreed: boolean
}): Promise<Me> {
  return fetchJson('/api/auth/signup', jsonInit('POST', input))
}

export function changePassword(currentPassword: string, newPassword: string): Promise<void> {
  return fetchJson('/api/auth/password', jsonInit('POST', { current_password: currentPassword, new_password: newPassword }))
}

export function resetPassword(email: string, code: string, newPassword: string): Promise<void> {
  return fetchJson('/api/auth/password-reset', jsonInit('POST', { email, code, new_password: newPassword }))
}

export type ResetCode = { code: string; expires_at: string }

// 관리자만. 코드는 이 응답에서 한 번만 보인다
export function issueResetCode(email: string): Promise<ResetCode> {
  return fetchJson('/api/admin/password-reset-codes', jsonInit('POST', { email }))
}

export type EclassData = {
  connected: boolean
  terms: number
  courses: number
  assignments: number
  files: number // eClass 제출물 첨부
  lecture_materials?: number // 12/6 eClass에서 받은 강의 자료
  calendar_events: number
  artifacts: number // 과목과 함께 지워지는 내 AI 결과물
  my_files_unlinked: number // 남지만 과목 연결이 풀리는 내가 올린 파일
  assignment_links: number // 풀리는 '과제에 붙인 내 파일' 연결(다시 동기화해도 돌아오지 않음)
}

export function getEclassData(): Promise<EclassData> {
  return fetchJson('/api/account/eclass-data')
}

export function deleteEclassData(): Promise<EclassData> {
  return fetchJson('/api/account/eclass-data', { method: 'DELETE' })
}

export type AccountDeleted = { files: number; blob_failed: boolean; local_failed: number }

export const DELETE_CONFIRM_TEXT = '탈퇴' // 서버 account.DELETE_CONFIRM_TEXT와 같아야 한다

export function deleteAccount(password: string, confirm: string): Promise<AccountDeleted> {
  return fetchJson('/api/account/delete', jsonInit('POST', { password, confirm }))
}

// ---- 지표 범위·파일럿 현황·M1 동기화 정확도(11/20 6번 묶음) ------------------------------------
// 범위: pilot(파일럿 참가자만, 기본)·all(팀원+파일럿). 시연·시험 계정은 늘 뺀다. 정의는 docs/metrics.md '범위'

export type MetricScope = 'pilot' | 'all'
export type UserCohort = 'team' | 'pilot' | 'demo' | 'test'
// 응답마다 실리는 범위와 뺀 계정 수(구분별: team·demo·test)
export type ScopeInfo = { scope: MetricScope; excluded: Partial<Record<UserCohort, number>> }

// 사용자 구분(서버 /api/auth/me의 cohort). 옛 서버 응답에 없으면 팀원으로 본다
export function meCohort(me: Me): UserCohort {
  return (me as Me & { cohort?: UserCohort }).cohort ?? 'team'
}

export function getReuseMetricScoped(days: 7 | 30 | 90, scope: MetricScope): Promise<ReuseMetric & ScopeInfo> {
  return fetchJson(`/api/metrics/reuse?days=${days}&scope=${scope}`)
}

// 비용: cost_usd·calls·도구별은 실제 지출 그대로(범위와 상관없음), scope_*·사람 수·1인당은 범위 안
export type ScopedCostWindow = CostWindow & { scope_calls: number; scope_cost_usd: number; scope_unknown_cost_calls: number }
export type ScopedServiceSummary = Omit<ServiceSummary, 'scope' | 'cost_period' | 'cost_month'> &
  ScopeInfo & { cost_period: ScopedCostWindow; cost_month: ScopedCostWindow }

export function getServiceSummaryScoped(days: 7 | 30 | 90, scope: MetricScope): Promise<ScopedServiceSummary> {
  return fetchJson(`/api/metrics/summary?days=${days}&scope=${scope}`)
}

export function getQualityMetricsScoped(days: 7 | 30 | 90, scope: MetricScope): Promise<QualityMetrics & ScopeInfo> {
  return fetchJson(`/api/metrics/quality?days=${days}&scope=${scope}`)
}

// 파일럿 현황(수만, 사람별 목록 없음)
export type PilotStatus = {
  cohorts: Record<UserCohort, number>
  pilot_users: number
  signup_limit: number
  signup_open: boolean
  signup_closed_reason: string | null
  active_7d: number
  eclass_connected: number
  files: number
  file_users: number
  ai_cost_month_usd: number
  ai_calls_month: number
  ai_unknown_cost_calls_month: number
  month_start: string
}

export function getPilotStatus(): Promise<PilotStatus> {
  return fetchJson('/api/metrics/pilot')
}

// M1 동기화 정확도(관리자). 실행 통계는 기간 안, 일치율은 사람이 센 값을 넣은 실행 전체
export type SyncMetricGroup = {
  sync_scope: string // current_term(이번 학기) / all(전체 학기)
  runs: number
  timed_runs: number
  median_seconds: number | null
  mean_seconds: number | null
  mean_courses: number | null
  mean_assignments: number | null
}
export type SyncMetric = ScopeInfo & {
  days: number
  start: string
  end: string
  runs: {
    runs: number
    users: number
    by_status: Record<'RUNNING' | 'SUCCEEDED' | 'PARTIAL' | 'FAILED', number>
    succeeded: number
    failed: number
    groups: SyncMetricGroup[]
  }
  agreement: {
    verified_runs: number
    users: number
    course_runs: number
    course_rate: number | null
    course_exact: number
    assignment_runs: number
    assignment_rate: number | null
    assignment_exact: number
    detail_runs: number
    detail_courses: number
    detail_matched: number
    detail_rate: number | null
  }
}

export function getSyncMetric(days: 7 | 30 | 90, scope: MetricScope): Promise<SyncMetric> {
  return fetchJson(`/api/metrics/sync?days=${days}&scope=${scope}`)
}

// M1 사람 확인 입력(팀원만): 내 가장 최근의 끝난 동기화에 eClass에서 직접 센 과목 수·과제 수를 넣는다
export type VerifyRun = {
  id: string
  status: string
  sync_scope: string | null
  current_term: string | null
  started_at: string
  finished_at: string | null
  course_count: number
  assignment_count: number
  detail_course_count: number | null
  verified_course_count: number | null
  verified_assignment_count: number | null
  verified_at: string | null
}
export type SyncVerification = { allowed: boolean; run: VerifyRun | null }

export function getSyncVerification(): Promise<SyncVerification> {
  return fetchJson('/api/sync/verification')
}

export function saveSyncVerification(runId: string, courseCount: number, assignmentCount: number): Promise<SyncVerification> {
  return fetchJson('/api/sync/verification', jsonInit('PUT', { run_id: runId, course_count: courseCount, assignment_count: assignmentCount }))
}

export async function deleteSyncVerification(): Promise<void> {
  await fetchJson('/api/sync/verification', { method: 'DELETE' })
}

// ---- 앱 안 의견 보내기(11/20 6번 묶음, 후보 19) ----------------------------------
// 글과 종류, 화면 경로(질의 문자열 없이), 브라우저 이름·판만 보낸다. 파일 내용·토큰·검색어는 넣지 않는다

export type FeedbackKind = 'inconvenience' | 'bug' | 'suggestion'
export type FeedbackScope = 'pilot' | 'all'

export function sendFeedback(input: {
  kind: FeedbackKind
  body: string
  path: string | null
  browser: string | null
}): Promise<{ id: string; created_at: string }> {
  return fetchJson('/api/feedback', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(input) })
}

export type FeedbackItem = {
  id: string
  kind: FeedbackKind
  body: string
  path: string | null
  browser: string | null
  cohort: string
  status: 'new' | 'seen'
  created_at: string
}

export type FeedbackMetric = {
  days: number
  scope: FeedbackScope
  start: string
  end: string
  received: number
  by_kind: Record<FeedbackKind, number>
  users: number
  unseen: number // 기간과 상관없이 아직 확인하지 않은 수
  daily_limit: number
  recent: FeedbackItem[] // 기간과 상관없이 최근 50개
}

export function getFeedbackMetric(days: 7 | 30 | 90, scope: FeedbackScope): Promise<FeedbackMetric> {
  return fetchJson(`/api/metrics/feedback?days=${days}&scope=${scope}`)
}

export function markFeedbackSeen(id: string): Promise<FeedbackItem> {
  return fetchJson(`/api/metrics/feedback/${id}/seen`, { method: 'POST' })
}

// ---- 요금 안내 시안과 가격 반응(11/20 6번 묶음, 후보 21). 결제 없음 -----------------

export type PriceWhere = 'ai_limit' | 'settings'
export type PricePlan = { key: string; name: string; monthly_krw: number; features: string[] }
export type PriceAnswer = { plan: string | null; answer: 'yes' | 'no' | null; at: string }

export function getPricing(): Promise<{ plans: PricePlan[]; last: PriceAnswer | null }> {
  return fetchJson('/api/pricing')
}

export async function recordPriceShown(where: PriceWhere): Promise<void> {
  await fetchJson('/api/pricing/shown', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ where }) })
}

export function sendPriceResponse(input: { plan: string | null; answer: 'yes' | 'no'; where: PriceWhere }): Promise<PriceAnswer> {
  return fetchJson('/api/pricing/response', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(input) })
}

export type PricingMetric = {
  days: number
  scope: FeedbackScope
  start: string
  end: string
  shown_users: number
  shown_by_where: Record<PriceWhere, number>
  responded_users: number
  yes_users: number
  yes_rate: number | null
  by_plan: { plan: string; name: string | null; monthly_krw: number | null; yes: number; no: number }[]
  no_without_plan: number
}

export function getPricingMetric(days: 7 | 30 | 90, scope: FeedbackScope): Promise<PricingMetric> {
  return fetchJson(`/api/metrics/pricing?days=${days}&scope=${scope}`)
}

// ---- 외부 AI에 넣을 자료 글 내보내기(11/28 팀 회의, docs/text-export.md). 서버에 새 데이터를 만들지 않음 -----------------

export type TextExport = {
  markdown: string
  part: number // 1부터
  parts: number // 전체 부 수(부마다 part_chars자까지)
  files: number // 내보낸 파일 수(글 없는 파일 포함)
  with_text: number
  omitted: number // 부 수 상한 때문에 전부 또는 뒷부분을 넣지 못한 파일 수
  ignored: number // 고른 파일 중 이 과목에 없어(지움·옛 판) 뺀 수
  chars: number
  part_chars: number
  scope: 'course' | 'selected'
  title: string
}

// fileIds가 없으면 과목 전체, 있으면 고른 파일만
export function exportCourseText(courseId: string, input: { fileIds?: string[]; part?: number } = {}): Promise<TextExport> {
  return fetchJson(`/api/courses/${courseId}/text-export`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ file_ids: input.fileIds ?? null, part: input.part ?? 1 }),
  })
}

// ---------------------------------------------------------------------------
// 11/28 팀 회의: 분류 안 된 파일 묶음 '새 프로젝트로 만들까요?' 제안(backend/app/api/group_suggest.py)
// 묶음 계산은 서버가 자체 규칙으로 한다(AI 안 씀). '이 제안 숨기기'는 브라우저에만 저장한다(components/GroupSuggestions.tsx)
// ---------------------------------------------------------------------------

export type GroupSuggestionFile = {
  id: string
  filename: string
  created_at: string
  modified_at: string | null
  why: string
}

export type GroupSuggestion = {
  key: string
  basis: 'name' | 'concepts' | 'session'
  reason: string
  names: string[]
  files: GroupSuggestionFile[]
}

export type GroupSuggestions = {
  groups: GroupSuggestion[]
  pool: number
  elapsed_ms: number
  min_files: number
  concepts: 'ready' | 'filled' | 'skipped'
}

export function getGroupSuggestions(): Promise<GroupSuggestions> {
  return fetchJson('/api/group-suggestions')
}

export type GroupProjectCreated = { project_id: string; course_id: string; title: string; moved: number }

// 11/29 묶음으로 모음 만들기(프로젝트로 만들지 않는 분류)
export type GroupCollectionCreated = { course_id: string; title: string; moved: number }
export function createGroupCollection(input: {
  title: string
  file_ids: string[]
  type: CollectionType
  removed_count?: number
}): Promise<GroupCollectionCreated> {
  return fetchJson('/api/group-suggestions/collection', jsonInit('POST', input))
}

export function createGroupProject(input: {
  title: string
  file_ids: string[]
  kind?: ProjectKind
  removed_count?: number
}): Promise<GroupProjectCreated> {
  return fetchJson('/api/group-suggestions/project', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(input),
  })
}

// ---- 이미 정리된 폴더 올리기(11/28 팀 회의 결정) -----------------------------------------
// 과목별 폴더로 정리해 둔 자료: 서버가 폴더 이름을 내 과목에 짝지어 주고(/api/files/folder-match, 저장 안 함),
// 사용자가 짝을 확인·고친 뒤 파일마다 assigned를 붙여 올린다. 사용자가 정한 자리라 서버는 분류 기록을 남기지 않는다.

export type MatchCourse = { id: string; name: string; kind: 'lecture' | 'project'; term_name: string | null }
export type FolderMatchStatus = 'matched' | 'ambiguous' | 'none'
// key: 과목 폴더 경로(폴더에 들지 않은 파일은 ''). candidates: 짝 없음·여럿일 때 고를 만한 과목(자동으로 짝짓지 않음)
export type FolderGroup = {
  key: string
  status: FolderMatchStatus
  course: MatchCourse | null
  reason: string
  candidates: MatchCourse[]
  term_hint: string | null
}
export type FolderPlace = { path: string; group: string; week_no: number | null; week_reason: string | null }
export type FolderMatch = { groups: FolderGroup[]; folders: FolderPlace[] }

// folders: 파일마다 폴더 부분(파일 이름 뺀 경로, 폴더에 들지 않은 파일은 ''). 같은 경로는 한 번만 보낸다
export function matchFolders(folders: string[]): Promise<FolderMatch> {
  return fetchJson('/api/files/folder-match', jsonInit('POST', { folders }))
}

// 정한 자리. course_id가 null이면 '분류 안 됨으로 넣기'. week_no가 null이면 서버가 이름·날짜로 주차를 찾는다
export type Assigned = { course_id: string | null; week_no: number | null }
export type SortedFile = { file: File; path: string; assigned: Assigned }

// 내 PC(서버로 직접)와 배포 서버(Blob에 올린 뒤 등록) 두 방식. 묶음 나누기는 부르는 쪽(upload/UploadContext.tsx)이 한다
export async function uploadSorted(files: SortedFile[], userId: string, blobMode: boolean): Promise<{ results: UploadResult[] }> {
  if (!blobMode) {
    const form = new FormData()
    for (const { file, path, assigned } of files) {
      form.append('files', file, file.name)
      form.append('modified_at', String(file.lastModified))
      form.append('relative_path', path.includes('/') ? path : '')
      form.append('assigned', JSON.stringify(assigned))
    }
    return fetchJson('/api/files', { method: 'POST', body: form })
  }
  await checkStorageRoom(files.map(({ file }) => file.size)) // 1인 저장 상한(uploadViaBlob과 같음)
  const items = []
  for (const { file, path, assigned } of files) {
    const safe = file.name.replace(/[^\w.\-가-힣]/g, '_').slice(-120) || 'file'
    const blob = await putBlob(blobPath(userId, safe), file, file.size > 8 * 1024 * 1024)
    items.push({
      pathname: blob.pathname,
      filename: file.name,
      content_type: file.type || null,
      modified_at: file.lastModified,
      relative_path: path.includes('/') ? path : '',
      assigned,
    })
  }
  return fetchJson('/api/files/register', jsonInit('POST', { items }))
}
