# LMS 어댑터

학교 LMS(Canvas, Moodle 등)와 다모아 사이의 경계입니다. 이번 학기에는 **Canvas 어댑터만 구현**하고, Moodle은 같은 인터페이스의 스텁만 둡니다(인수인계 10절 4번).

- 인터페이스·DTO(우리가 정의): `backend/app/integrations/lms/base.py`
- Canvas 구현: `backend/app/integrations/lms/canvas/` (`auth.py`, `client.py`, `mapper.py`, `adapter.py`)
- Moodle 스텁: `backend/app/integrations/lms/moodle/adapter.py`
- 어댑터 고르기: `backend/app/integrations/lms/registry.py`의 `get_adapter(provider, settings)`
- 테스트: `backend/tests/integrations/` (합성 픽스처 `backend/tests/fixtures/canvas/*.json`, 네트워크 없음)
- 실제 eClass 확인: `scripts/canvas_smoke.py` (7절)

"미확인"은 Canvas 공개 문서에는 있지만 중앙대 eClass에서 직접 확인하지 않은 내용, "미검증"은 아직 코드로 시험하지 않은 계획입니다.

---

## 1. 왜 어댑터로 나누는가

- **다른 학교로 확장**: 공개 페이지 기준으로 Canvas 계열(중앙대 확인, 서울대 eTL, 성균관대, 한양대, 고려대, 광운대 — 추정 포함)과 Moodle 계열(연세대 LearnUs, 동국대, 부산대 PLATO, 이화여대 — 추정 포함)이 섞여 있습니다(인수인계 4.4). LMS마다 API가 전혀 다르므로, 도메인 코드는 LMS를 모르고 **공통 인터페이스**만 보게 합니다. Moodle 어댑터를 추가해도 `app/domain/`은 바뀌지 않습니다.
- **외부 제공 vs 자체 구현의 경계**: Canvas REST API는 외부가 제공하는 것이고, `base.py`의 인터페이스·LMS 중립 DTO, 응답 정규화(제출 상태·모듈 항목 종류), 오류 분류는 팀이 설계한 것입니다. 발표에서 "Canvas 응답을 그대로 쓰지 않고 우리 모델로 옮기는 층"으로 설명합니다.
- **테스트 가능**: 어댑터를 가짜 서버(`httpx.MockTransport`)로 돌려 실제 계정 없이 테스트합니다.

경계 규칙(테스트 `test_lms_integration_does_not_import_db_or_domain`, `tests/test_boundaries.py`로 확인):

- `integrations/lms/`는 DB·ORM(`app.db`, `app.domain`, `sqlalchemy`)을 import하지 않습니다. 외부 응답을 DTO로 바꿔 돌려주는 데까지만 합니다.
- `base.py`는 httpx도 import하지 않습니다(순수 파이썬). 도메인(`app/domain/`)은 `base.py`만 import하고 `canvas/`·`moodle/`·`registry`·httpx는 import하지 않습니다. 어댑터는 호출하는 쪽(API 라우터·스크립트)이 `registry.get_adapter`로 만들어 도메인 서비스에 넘깁니다.

```mermaid
flowchart LR
  SVC[domain/services 동기화] -->|LmsAdapter 인터페이스| BASE[lms/base.py]
  REG[lms/registry.py] --> CA[canvas/adapter.py]
  REG --> MO[moodle/adapter.py 스텁]
  CA --> MAP[canvas/mapper.py 순수 변환]
  CA --> CL[canvas/client.py httpx]
  CL --> AUTH[canvas/auth.py]
  CL -->|HTTPS| EXT[(eclass3.cau.ac.kr Canvas API)]
```

---

## 2. 인터페이스 (`LmsAdapter`)

동기 코드입니다. 한 어댑터 객체가 한 사용자의 한 LMS 연결을 맡고, `with get_adapter(...) as adapter:`로 쓰면 끝날 때 연결을 닫습니다.

| 메서드 | 반환 | 필요한 capability | 설명 |
|---|---|---|---|
| `get_current_user()` | `LmsUser` | CURRENT_USER | 연결된 계정. 연결 확인용 |
| `list_courses()` | `list[LmsCourse]` | COURSES, TERMS | 지난 학기 포함 전체 과목. 각 과목에 `term` |
| `list_assignments(course_external_id)` | `list[LmsAssignment]` | ASSIGNMENTS, SUBMISSIONS | 과제 + 내 제출물(`submission`) + 제출 파일(`attachments`) |
| `list_modules(course_external_id)` | `list[LmsModule]` | MODULES | 주차/모듈 구조와 항목 |
| `list_todo()` | `list[LmsTodoItem]` | TODO | 마감 임박 할 일 |
| `download_attachment(attachment)` | `bytes` | SUBMISSION_ATTACHMENTS | 내가 낸 제출 파일 내용 |
| `list_course_files(course_external_id)` | `list[LmsAttachment]` | COURSE_FILES | 강의자료 파일 목록. **Canvas@중앙대는 미지원**(4절) |
| `list_calendar_events(course_external_ids, start, end)` | `list[LmsCalendarEvent]` | CALENDAR | 11/19. 과목들의 달력 일정 중 [start, end)에 걸친 것. 기본 구현은 `LmsNotSupportedError` |
| `list_announcements(course_external_ids, start, end)` | `list[LmsAnnouncement]` | ANNOUNCEMENTS | 11/19. 과목들의 공지 중 그 기간에 올린 것(본문 없이). 기본 구현은 `LmsNotSupportedError` |
| `open_lecture_materials(course_external_id, tool_id, tool_url)` | 강의 자료 접속(`list_materials`, `download`, `close`) | LECTURE_MATERIALS | 12/6. 주차 항목의 외부 도구로 런치해 강의 자료 목록과 원본을 받음. Canvas만 구현, 기본 구현은 `LmsNotSupportedError` |
| `supports(cap)` / `require(cap)` | `bool` / 없음 | — | 호출 전에 지원 여부 확인. `require`는 미지원이면 `LmsNotSupportedError` |
| `capabilities` | `frozenset[LmsCapability]` | — | 어댑터가 실제로 가져올 수 있는 기능 집합 |

원칙: 지원하지 않는 기능은 빈 목록을 돌려주지 않고 **예외를 던집니다**(있는 척 금지). 빈 목록은 "정말 0개"라는 뜻입니다 — M1(동기화 정확도) 계산이 틀어지지 않게 하려는 것입니다.

### 2.1 DTO (frozen dataclass, 필드 이름은 LMS 중립)

모든 id는 문자열(`external_id`), 시각은 UTC timezone-aware `datetime`(없으면 `None`)입니다. 모든 DTO에 `raw`(LMS 원본 JSON, 디버깅용)가 있으며 비교·해시에서 제외됩니다. **`raw`는 DB·로그에 저장하지 마세요**(서명된 다운로드 URL·개인정보가 들어 있을 수 있음).

| DTO | 주요 필드 | DB 대응(docs/data-model.md) |
|---|---|---|
| `LmsUser` | external_id, name, short_name | lms_connections.external_user_id (name은 저장 안 함 — 실명. `users.display_name`은 사용자가 정함) |
| `LmsTerm` | external_id, name(원문 "2025년 2학기"), start_at, end_at, is_default | terms (연도·학기 파싱은 `domain/normalize`) |
| `LmsCourse` | external_id, name, course_code, term, start_at, end_at, state, enrollment_types, access_restricted, html_url | courses (분반 "01분반" 파싱은 `domain/normalize`) |
| `LmsAssignment` | external_id, course_external_id, title, description, due_at, unlock_at, lock_at, points_possible, submission_types, html_url, published, submission | assignments |
| `LmsSubmission` | external_id, assignment_external_id, state, raw_state, submitted_at, graded_at, score, grade, late, missing, excused, attempt, submission_type, attachments | submissions |
| `LmsAttachment` | external_id, filename, content_type, size_bytes, **download_url(단기 유효, 저장 금지)**, created_at, updated_at | files(origin=LMS_SUBMISSION) + submission_files |
| `LmsModule` | external_id, course_external_id, name, position, unlock_at, state, items_count, items, week_no | course_modules. `week_no`는 LMS가 주차를 직접 줄 때만 채우는 힌트(Canvas는 None, Moodle 주별 형식은 섹션 번호). 없으면 `domain/normalize`가 이름에서 파싱 |
| `LmsModuleItem` | external_id, module_external_id, title, kind, raw_type, position, indent, html_url, external_url, content_external_id, week_no | module_items (`week_no` 힌트는 위와 같음) |
| `LmsTodoItem` | kind, title, course_external_id, course_name, due_at, html_url, assignment, raw_kind | (저장 없이 화면 표시용, 또는 assignments로 합침) |
| `LmsCalendarEvent` (11/19) | external_id, course_external_id, title, start_at, end_at, all_day, html_url | calendar_events(`kind=lms_event`). 설명·장소 필드는 DTO에 없다(저장하지 않으므로) |
| `LmsAnnouncement` (11/19) | external_id, course_external_id, title, posted_at, html_url | calendar_events(`kind=lms_announcement`, 올린 시각에 표시). 본문(`message`)은 DTO에 없다 |

`base.py`에는 과목 목록에서 학기를 중복 없이 뽑는 `unique_terms(courses)`도 있습니다.

### 2.2 정규화 값

| 열거형 | Canvas 원본 → 정규화 |
|---|---|
| `SubmissionState` | `unsubmitted`→UNSUBMITTED, `submitted`→SUBMITTED, `graded`→GRADED, `pending_review`→PENDING_REVIEW, 값 없음→UNSUBMITTED, 그 밖→OTHER. 원본은 `raw_state`에 보존 |
| `ModuleItemKind` | `File`→FILE, `Page`→PAGE, `Assignment`→ASSIGNMENT, `Quiz`→QUIZ, `Discussion`→DISCUSSION, `ExternalTool`→EXTERNAL_TOOL, `ExternalUrl`→EXTERNAL_URL, `SubHeader`→SUBHEADER, 그 밖→OTHER. 원본은 `raw_type` |
| `TodoKind` | `submitting`→SUBMIT, `grading`→GRADE, 그 밖→OTHER. 원본은 `raw_kind` |
| `LmsProvider` | `canvas`, `moodle` (DB의 provider·source 값과 같음) |

과제가 응답에 `submission` 키 자체가 없으면 `LmsAssignment.submission`은 `None`입니다(제출 대상이 아닌 과제 등). 키는 있는데 상태가 `unsubmitted`이면 `submission.state == UNSUBMITTED`입니다.

### 2.3 오류 계층

메시지에는 토큰·쿠키·서명 URL의 쿼리 문자열이 들어가지 않습니다(`path`에는 쿼리 없이 경로만).

| 예외 | 언제 | 도메인(동기화 서비스)이 할 일 |
|---|---|---|
| `LmsError` | 최상위. 404, 5xx, 잘못된 JSON, 네트워크 오류, 다른 호스트 URL 거부 | `sync_runs.errors`에 기록 |
| `LmsAuthError` | 토큰/쿠키 없음·오류·만료(401 + `WWW-Authenticate` 또는 "Invalid access token", 로그인 페이지로 리다이렉트/HTML) | 연결 상태를 "재인증 필요"로 |
| `LmsPermissionError` | 인증은 됐지만 권한 없음(401 "권한이 없음", 403) | 그 기능만 건너뛰고 계속 |
| `LmsNotSupportedError` | 이 어댑터가 지원하지 않는 기능 | 호출 전 `supports()`로 거르기 |
| `LmsRateLimitError` | 403 "Rate Limit Exceeded" 또는 429 | 잠시 후 재시도 |
| `LmsTimeoutError` | 응답 시간 초과(기본: 연결 10초, 읽기·쓰기 각 20초) | 재시도 |

401을 인증 실패/권한 부족으로 나누는 순서: ① `WWW-Authenticate` 헤더·`status: "unauthenticated"`·"Invalid access token" → 인증 실패, ② `status: "unauthorized"`·"not authorized"·"권한이 없" → 권한 부족, ③ 본문으로 알 수 없으면 엔드포인트로 판단(`/courses/:id/files`처럼 권한 문제로 알려진 곳은 권한 부족, 나머지는 인증 실패).

### 2.4 사용 예 (어댑터를 만드는 쪽: API 라우터·스크립트)

```python
from app.config import settings
from app.integrations.lms.base import LmsCapability, LmsPermissionError
from app.integrations.lms.registry import get_adapter

with get_adapter("canvas", settings) as adapter:
    me = adapter.get_current_user()
    for course in adapter.list_courses():
        assignments = adapter.list_assignments(course.external_id)
        modules = adapter.list_modules(course.external_id)
    if adapter.supports(LmsCapability.COURSE_FILES):  # Canvas@중앙대는 False
        ...
```

---

## 3. Canvas: 엔드포인트 ↔ 메서드 ↔ DTO

엔드포인트와 파라미터는 인수인계 4.2에서 eClass(`eclass3.cau.ac.kr`)가 정상 응답한 것을 그대로 씁니다.

| 메서드 | Canvas 호출 | DTO | 실측 여부 |
|---|---|---|---|
| `get_current_user` | `GET /api/v1/users/self` | `LmsUser` | 확인(id, name) |
| `list_courses` | `GET /api/v1/courses?per_page=100&include[]=term` | `LmsCourse` + `LmsTerm` | 확인(67과목, 2021-1 ~ 2026-2) |
| `list_assignments` | `GET /api/v1/courses/:id/assignments?per_page=50&include[]=submission` | `LmsAssignment` + `LmsSubmission` + `LmsAttachment` | 확인 |
| `list_modules` | `GET /api/v1/courses/:id/modules?include[]=items&per_page=50` | `LmsModule` + `LmsModuleItem` | 확인 |
| (보충) | 모듈에 `items`가 없으면 `items_url`(없으면 `/api/v1/courses/:id/modules/:module_id/items`)를 `per_page=50`으로 추가 호출. `items_count == 0`이면 호출 안 함 | `LmsModuleItem` | Canvas 문서 기준, eClass 미확인 |
| `list_todo` | `GET /api/v1/users/self/todo` | `LmsTodoItem` | 확인 |
| `download_attachment` | 제출 파일의 `url`로 `GET` (리다이렉트 직접 처리) | `bytes` | eClass 미확인 |
| `list_course_files` | `GET /api/v1/courses/:id/files?per_page=100` | — | **401 확인** → `LmsPermissionError` |
| `list_calendar_events` (11/19) | `GET /api/v1/calendar_events?type=event&context_codes[]=course_:id…&start_date=…&end_date=…&per_page=50` | `LmsCalendarEvent` | **eClass 미확인**(Canvas 공식 문서 기준) |
| `list_announcements` (11/19) | `GET /api/v1/announcements?context_codes[]=course_:id…&start_date=…&end_date=…&per_page=50` | `LmsAnnouncement` | **eClass 미확인**(Canvas 공식 문서 기준) |

모든 목록 호출은 Link 헤더 `rel="next"`를 끝까지 따라갑니다(상한 200페이지).

### 3.0 달력 일정·공지(11/19, 최재원 결정 4)

- 공식 REST API 두 개만 씁니다. 크롤링, LearningX 내부 API, LTI는 쓰지 않습니다.
- `context_codes[]`는 Canvas가 한 요청에 10개까지 받으므로 어댑터가 과목을 10개씩 나눠 부르고 결과를 합칩니다(같은 id는 한 번만). 과목이 없으면 요청하지 않습니다.
- `start_date`·`end_date`는 UTC ISO 8601(`2026-08-31T15:00:00Z`). 동기화는 이번 학기 과목과 이번 학기 기간만 넘깁니다(`docs/data-model.md` 10.1).
- `type=event`: 교수가 넣은 일정만 받습니다(과제 마감은 이미 과제로 받으므로). `workflow_state=deleted`인 일정은 뺍니다.
- `context_code`가 `course_<id>`가 아니면(`user_`, `group_`) `course_external_id=None`이고 동기화가 저장하지 않습니다.
- 공지는 `posted_at`(없으면 예약 게시 `delayed_post_at`) 시각에 표시합니다. 본문 `message`는 DTO에도 담지 않습니다.
- **401은 권한 부족으로 봅니다**(`permission_scoped=True`). eClass가 학생에게 이 API를 막아 두었을 때 토큰 만료처럼 동기화 전체가 멈추고 '다시 연결'을 안내하는 일이 없게 하려는 것입니다. 본문에 "Invalid access token"이 있으면 그대로 인증 실패입니다.
- 동기화는 이 단계의 권한 오류·미지원을 다른 단계처럼 `errors`에 적고 계속합니다(`PARTIAL`). 어댑터 `capabilities`에 `CALENDAR`·`ANNOUNCEMENTS`가 없으면 `skipped_stages`에만 적고 오류로 세지 않습니다. 이때 홈은 직접 넣은 일정과 과제 마감만 보입니다.
- **실제 eClass가 이 API를 학생 토큰에 주는지는 아직 모릅니다**(최재원이 본인 토큰으로 따로 확인). 막혀 있으면 `canvas/adapter.py`의 `capabilities`에서 두 줄을 빼면 됩니다(매번 `PARTIAL`이 되는 것을 막음).

### 3.1 필드 매핑

| DTO 필드 | Canvas 필드 | 비고 |
|---|---|---|
| `LmsCourse.name` | `original_name` 있으면 그것, 없으면 `name` | 사용자가 과목 별명을 정하면 `name`이 별명이 됨(Canvas 문서) |
| `LmsCourse.term` | `term` (include[]=term) | `term`이 없거나 null이면 `None` |
| `LmsTerm.is_default` | `term.name == "Default Term"` | Canvas 기본 학기 이름. eClass의 "기타" 과목이 이 학기인지는 미확인 |
| `LmsCourse.state` | `workflow_state` | available/completed 등 원본 그대로 |
| `LmsCourse.enrollment_types` | `enrollments[].type` | student, ta 등 |
| `LmsCourse.access_restricted` | `access_restricted_by_date` | 기간이 지나 상세가 숨겨진 과목은 `id`만 옴 → `name == ""`. eClass에서 나오는지는 미확인 |
| `LmsCourse.html_url` | (조립) `{base}/courses/{id}` | Canvas 과목 객체에는 html_url이 없음 |
| `LmsAssignment.title` | `name` | |
| `LmsAssignment.submission_types` | `submission_types` | online_upload, none 등 원본 |
| `LmsSubmission.state` / `raw_state` | `workflow_state` | 2.2 표 |
| `LmsSubmission.late`·`missing`·`excused` | 같은 이름 | null → False |
| `LmsAttachment.filename` | `display_name`, 없으면 `filename` | |
| `LmsAttachment.content_type` | `content-type`(하이픈, Canvas File 객체 공식 표기), 없으면 `content_type` | 인수인계 4.2는 `content_type`으로 기록 → 둘 다 받음 |
| `LmsAttachment.size_bytes` | `size` | |
| `LmsAttachment.download_url` | `url` | `verifier=`가 붙은 단기 URL. **저장 금지** |
| `LmsModuleItem.kind` / `raw_type` | `type` | 2.2 표 |
| `LmsModuleItem.external_url` | `external_url` | 중앙대는 대부분 `/learningx/lti/lecture_attendance/items/view/...` |
| `LmsModuleItem.content_external_id` | `content_id` | 항목이 가리키는 과제·파일 id |
| `LmsTodoItem.title`·`due_at` | `assignment.name`·`assignment.due_at`, 퀴즈면 `quiz.title`·`quiz.due_at` | todo 항목에 제출 상태 필드가 따로 있는지는 미확인 |
| `LmsTodoItem.course_name` | `context_name` | |
| `LmsCalendarEvent.*` | `id`, `title`, `start_at`, `end_at`, `all_day`, `html_url`, `context_code`("course_123" → "123") | 11/19, Canvas 공식 문서의 CalendarEvent. `description`·`location_name`은 쓰지 않음 |
| `LmsAnnouncement.*` | `id`, `title`, `posted_at`(없으면 `delayed_post_at`), `html_url`, `context_code` | 11/19, Canvas 공식 문서의 DiscussionTopic(공지). `message`는 쓰지 않음 |

### 3.2 응답 처리 규칙 (`client.py`)

- **`while(1);` 제거**: 세션 쿠키로 부르면 응답 본문 앞에 `while(1);`이 붙습니다(JSON 하이재킹 방지). 떼고 파싱합니다. 토큰으로 부르면 안 붙는데, 둘 다 처리합니다.
- **페이지네이션**: `response.links["next"]["url"]`을 그대로 따라갑니다(쿼리를 다시 붙이지 않음).
- **인증 정보가 다른 호스트로 새지 않게**: API 호출과 Link `next`·`items_url`은 `CANVAS_BASE_URL`과 같은 호스트만 허용합니다(다르면 `LmsError`). 서버가 Link를 `http://`로 주면 같은 호스트에 한해 `https://`로 올려서 씁니다(eClass가 그러는지는 미확인, 방어 코드).
- **파일 다운로드**: 리다이렉트를 직접 따라가며 Canvas 호스트에는 인증을 붙이고, 다른 호스트(파일 저장소)에는 붙이지 않습니다. 외부 호스트는 https만 허용, 파일 하나 최대 100MB. 리다이렉트 주소에 `login`이 들어 있으면(세션 만료 → `/login` → 학교 SSO 화면) 따라가지 않고 `LmsAuthError`를 던집니다. 따라가면 로그인 HTML이 파일 내용으로 저장되기 때문입니다.
- **리다이렉트**: JSON API 호출은 리다이렉트를 따라가지 않습니다. `login`이 들어간 주소로 보내면 세션 만료로 보고 `LmsAuthError`.

---

## 4. Canvas로 가져올 수 없는 것과 제품 결정

| 무엇 | 결과(인수인계 4.3) | 어댑터 처리 |
|---|---|---|
| 강의자료 파일 목록 `GET /api/v1/courses/:id/files` | **401** "사용자에게 이 동작을 수행할 권한이 없음" (학생 권한 차단) | `capabilities`에서 `COURSE_FILES` 제외. `list_course_files()`는 실제로 호출해 401이면 `LmsPermissionError`를 그대로 올림(빈 목록으로 숨기지 않음) |
| LearningX API `GET /learningx/api/v1/...` | Canvas 토큰으로는 **401**. LTI 런치가 심는 `xn_api_token`을 Bearer로 보내면 열림(12/6) | 12/6부터 강의 자료 받기에만 씀(`canvas/learningx.py`, `eclass-materials.md`) |
| 모듈 항목의 실제 강의자료 | 항목 대부분이 `type: "ExternalTool"`이고 `external_url`이 LearningX(`/learningx/lti/lecture_attendance/items/view/...`)를 가리킴 | 동기화는 항목 제목·링크만. 실물은 `open_lecture_materials`(LECTURE_MATERIALS)로 PDF와 파일만 받음(12/6) |
| `GET /api/v1/courses/:id/folders` | "course files" 폴더 하나만 보임 | 사용하지 않음(파일 목록이 401이라 의미 없음) |

**제품 결정**: 교수가 올린 강의자료 실물은 Canvas API로 가져올 수 없으므로 **사용자가 직접 업로드**합니다(`files.origin = USER_UPLOAD`). 업로드한 파일은 자동 분류(M2)가 과목·주차를 제안하고, 주차 구조(모듈 이름 "week1"~"week14")는 Canvas에서 가져온 `LmsModule`을 씁니다. 크롤링·LearningX 우회는 하지 않습니다(인수인계 1절: 공식 API만 사용).

Canvas로 가져올 수 있는 것: 과목·학기 전체 이력, 과제·마감일, **내 제출물과 제출 파일**(1년 전 것까지 확인됨), 주차 구조, 할 일. 시연 A안("1학년 때 낸 과제와 제출 파일이 그대로 있다")은 이 범위로 동작합니다.

---

## 5. 인증 방식과 정책 제약

| 방식 | 클래스 | 보내는 헤더 | 쓸 수 있는 범위 |
|---|---|---|---|
| 개인 액세스 토큰 | `BearerTokenAuth` | `Authorization: Bearer ...` | **프로토타입 한정**, 팀원 본인 계정 |
| 브라우저 세션 쿠키 | `SessionCookieAuth` | `Cookie: ...` | **프로토타입 한정**, 팀원 본인 계정. 만료되면 다시 복사 |
| OAuth2 + Developer Key | `OAuth2Auth` | `Authorization: Bearer <access_token>` | **정식 서비스 경로**. 지금은 클래스 골격과 docstring만(호출 시 `LmsNotSupportedError`) |

**정책 제약(인수인계 4.5)**: 서비스 사용자에게 개인 액세스 토큰을 직접 만들어 입력하라고 요구하는 방식은 Instructure API 정책 위반이며 앱이 차단될 수 있습니다. 정식 경로는 학교(중앙대) Canvas 관리자가 우리 앱용 Developer Key를 발급하고 OAuth2로 사용자가 승인하는 것입니다. 그래서 토큰·쿠키 방식은 **팀원이 본인 계정으로 프로토타입을 만들 때만** 씁니다. 발표에서도 "정식 서비스 시 OAuth2(Developer Key)로 전환"이라고 설명합니다.

설정(`backend/.env`, 커밋 금지):

- `CANVAS_BASE_URL=https://eclass3.cau.ac.kr` (`canvas.cau.ac.kr`은 안내 포털이라 API 없음)
- **12/6부터 학교를 고를 수 있습니다**(`backend/app/domain/services/schools.py`). 목록은 중앙대(`https://eclass3.cau.ac.kr`)와 성균관대(`https://canvas.skku.edu`) 두 곳입니다. `CANVAS_BASE_URL`은 처음 연결할 때의 기본 학교입니다.
  - 주소를 직접 넣게 하지 않습니다. 서버가 사용자의 토큰을 목록 밖 주소로 보내지 않게 하려는 것입니다.
  - 성균관대는 12/6 로그인 없이 확인했습니다. `/api/v1/courses`가 중앙대와 같은 Canvas 401 JSON으로, `/api/v1/users/self`가 같은 404 JSON으로 응답했습니다. 실제 토큰으로 과목·과제·강의 자료(LearningX)를 받는지는 아직 확인하지 않았습니다.
  - 학교는 설정 화면에서 바꿉니다(`PUT /api/lms/school`). eClass 토큰과 eClass에서 가져온 학기·과목·파일·일정이 없을 때만 바꿀 수 있습니다. 과목 등은 `(user_id, source, external_id)`로 찾아서 두 학교의 eClass 번호가 겹칠 수 있기 때문입니다(data-model.md 미결 1). 바꾸면 이전 연동 행을 지우고 새 학교로 하나 만듭니다.
  - 자동 동기화는 목록의 모든 학교 연동을 돌립니다. 내 PC 개발용 예비 토큰(`CANVAS_ACCESS_TOKEN`)은 기본 학교 연동에만 씁니다.
- `CANVAS_ACCESS_TOKEN` 또는 `CANVAS_SESSION_COOKIE` 중 하나. **둘 다 있으면 토큰을 씁니다.** 둘 다 없으면 `LmsAuthError`.
- 토큰 발급: eClass > 계정 > 설정(`/profile/settings`) > 새 액세스 토큰. 만료일을 짧게 두고, 학기가 끝나면 같은 화면에서 삭제합니다.
- 세션 쿠키: 로그인한 브라우저의 개발자 도구 → Network 탭 → `api/v1/...` 요청 → Request Headers의 `Cookie` 값 **전체**를 넣는 것이 가장 확실합니다(`이름=값; 이름2=값2`). 값 하나만 넣으면 Canvas 오픈소스 기본 이름 `_normandy_session`으로 보냅니다 — eClass의 실제 세션 쿠키 이름은 미확인입니다.

코드 규칙: 토큰·쿠키는 로그·예외 메시지·`repr`에 나오지 않습니다(테스트로 확인). 줄바꿈이 섞인 값은 거부합니다(헤더 주입 방지).

OAuth2 흐름(Canvas 공개 문서 기준, eClass 미검증): `/login/oauth2/auth`로 사용자 승인 → `POST /login/oauth2/token`으로 code를 access_token(약 1시간)·refresh_token으로 교환 → 만료 시 `grant_type=refresh_token`. 구현할 때는 refresh_token을 암호화해 저장해야 합니다(지금 `lms_connections`는 토큰을 저장하지 않음).

---

## 6. Moodle 어댑터 추가 방법 (미검증)

현재 `MoodleAdapter`는 `capabilities`가 비어 있고 모든 메서드가 `LmsNotSupportedError`를 던집니다. 각 메서드 docstring에 대응 함수 이름이 있습니다.

| 인터페이스 메서드 | Moodle Web Service 함수 (미검증) | 메모 |
|---|---|---|
| `get_current_user` | `core_webservice_get_site_info` | userid, fullname |
| `list_courses` | `core_enrol_get_users_courses` | Moodle에는 Canvas의 term이 없음 → 과목 category(`core_course_get_categories`), startdate/enddate, 과목명으로 학기 추정(학교마다 다름) |
| `list_assignments` | `mod_assign_get_assignments` + `mod_assign_get_submission_status` | 제출 상태(new/draft/submitted/reopened)와 채점 상태(graded/notgraded)를 `SubmissionState`로 매핑해야 함 |
| `list_modules` | `core_course_get_contents` | 섹션 = 주차, 섹션 안의 modules = 항목. modname(resource/page/assign/quiz/forum/url/lti/label) → `ModuleItemKind`. 주별 형식(weeks) 과목은 섹션 이름이 날짜 범위라 이름으로 주차를 알 수 없으므로 섹션 번호(`section`, 0은 일반 섹션)를 `LmsModule.week_no`에 넣는다 |
| `list_todo` | `core_calendar_get_action_events_by_timesort` | |
| `download_attachment` | (WS 함수 없음) `.../webservice/pluginfile.php/...` + token | 파일 URL은 저장 금지(Canvas와 같음) |
| `list_course_files` | `core_course_get_contents`의 resource 모듈 contents | 학교 설정에 따라 학생 조회 가능 여부가 다름 |
| `list_calendar_events` | `core_calendar_get_calendar_events` | 11/19 자리만. `events[courseids]`, `options[timestart/timeend]` |
| `list_announcements` | `mod_forum_get_forums_by_courses` + `mod_forum_get_forum_discussions` | 11/19 자리만. 공지 포럼(type `news`)의 글 |

순서:

1. `moodle/client.py`: `POST {base}/webservice/rest/server.php`에 `wstoken`, `wsfunction`, `moodlewsrestformat=json`. Moodle은 오류를 HTTP 200 + `{"exception", "errorcode", "message"}`로 주므로 `errorcode`(예: invalidtoken → `LmsAuthError`, nopermissions → `LmsPermissionError`)로 매핑.
2. `moodle/mapper.py`: Moodle JSON → 같은 DTO(순수 함수). id는 문자열로, Unix 타임스탬프는 UTC `datetime`으로.
3. `moodle/adapter.py`: 메서드를 하나씩 구현하고, 구현한 것만 `capabilities`에 추가.
4. `registry.py`: `MOODLE_BASE_URL`·토큰 설정을 읽어 어댑터 생성(설정 항목 추가는 `app/config.py` 소유자에게 요청).
5. 테스트: `tests/fixtures/moodle/*.json` 합성 데이터 + `httpx.MockTransport`.
6. 인증: 학교가 모바일 앱 서비스를 열어 두었으면 `/login/token.php`로 토큰 발급이 가능하지만, Canvas와 마찬가지로 사용자에게 토큰을 받는 방식이 학교 정책상 허용되는지 먼저 확인합니다.

도메인 코드는 바꿀 필요가 없어야 합니다. 바꿔야 한다면 인터페이스 설계가 Canvas에 치우친 것이므로 `base.py`를 고칩니다.

---

## 7. 스모크 스크립트 (`scripts/canvas_smoke.py`) 안전하게 돌리기

팀원 본인 계정으로 실제 eClass에 붙어 **개수만** 출력합니다. 읽기(GET)만 하고 아무것도 저장하지 않습니다.

```powershell
# 저장소 루트에서 (PowerShell)
Copy-Item backend\.env.example backend\.env      # 처음 한 번
# backend\.env 에 CANVAS_ACCESS_TOKEN= 또는 CANVAS_SESSION_COOKIE= 를 본인 값으로 채움
backend\.venv\Scripts\python.exe scripts\canvas_smoke.py
backend\.venv\Scripts\python.exe scripts\canvas_smoke.py --term "2026년 2학기"
backend\.venv\Scripts\python.exe scripts\canvas_smoke.py --hide-names --skip-assignments
```

```bash
# Git Bash
backend/.venv/Scripts/python.exe scripts/canvas_smoke.py
```

출력: 인증 방식 이름, 전체 과목 수, 학기별 과목 수, 이번 학기(날짜로 추정 또는 `--term`)의 과목별 과제 수와 제출/미제출 수, 할 일 개수.
출력하지 않는 것: 토큰·쿠키 값, 사용자 이름·id, 다운로드 URL. (`--hide-names`를 주면 과목명도 숨김)

종료 코드: 0 성공, 1 설정 오류(토큰/쿠키 없음, 주소 형식 오류), 2 Canvas 오류(인증 실패·권한·시간 초과 등).

안전 수칙:

- 토큰·쿠키는 `backend/.env`에만 넣습니다(`.gitignore` 대상). 명령줄 인자나 코드에 넣지 않습니다. `git status`에 `.env`가 보이면 커밋하지 마세요.
- 출력은 개수 위주라 공유해도 되지만, 과목명까지 숨기려면 `--hide-names`.
- 다른 사람의 토큰을 받아 돌리지 않습니다(4.5 정책).
- 요청 수: 과목 목록 1~2회 + 이번 학기 과목당 1회 + 할 일 1회. 반복 실행해도 부담은 작지만 짧은 시간에 여러 번 돌리지는 마세요(요청 한도).
- 결과 숫자는 **연결이 되는지 빠르게 보는 용도**일 뿐 M1(동기화 정확도)의 기준값이 아닙니다. 스모크 스크립트도 동기화와 같은 Canvas API를 읽으므로, 그 숫자와 비교하면 API를 API와 비교하는 셈이라 항상 100%가 나옵니다. M1의 `sync_runs.verified_course_count`, `verified_assignment_count`에는 **사람이 eClass 화면에서 직접 센 값**만 넣습니다(API 출력 금지, docs/data-model.md 6절).

---

## 8. 미확인 사항 목록

eClass에서 실제로 확인하면 이 표를 갱신하고, 필요하면 `mapper.py`/`client.py`를 고칩니다.

| 항목 | 현재 처리 |
|---|---|
| eClass 세션 쿠키 이름 | Cookie 헤더 전체를 넣도록 안내. 값만 넣으면 `_normandy_session` |
| 학기 실측의 "기타(6)"가 `Default Term`인지, term이 없는 과목인지 | 둘 다 처리(`is_default=True` 또는 `term=None`) |
| 401 응답에 `status` 필드·`WWW-Authenticate` 헤더가 오는지 | 헤더·status·메시지·엔드포인트 순서로 판단(2.3) |
| 오래된 과목이 `access_restricted_by_date`로 오는지 | `access_restricted=True`, `name=""`로 처리 |
| 모듈 `items`가 빠지고 `items_url`만 오는 경우가 eClass에도 있는지 | items_url로 보충 호출 |
| 제출 파일 `url`의 리다이렉트 대상 호스트, 토큰 인증으로 다운로드되는지 | 같은 호스트만 인증 포함, 외부 호스트는 인증 없이 https만 |
| Link 헤더가 https 절대 주소인지 | 같은 호스트의 http는 https로 올림 |
| todo 항목에 제출 여부 필드가 따로 있는지 | `assignment`(있으면 `submission` 포함)를 그대로 매핑 |
| 요청 한도(Rate limit) 동작 | 403 + "Rate Limit Exceeded" 또는 `X-Rate-Limit-Remaining <= 0` → `LmsRateLimitError` |
| Moodle 함수 이름·권한 | 6절 표 전체 미검증 |
| eClass가 학생 토큰에 `calendar_events`·`announcements`를 주는지(11/19) | 주는 것으로 보고 `capabilities`에 넣음. 막히면 그 단계만 `errors`에 남고 동기화는 계속(3.0절). 최재원 토큰으로 확인 예정 |
| eClass 달력 일정의 `context_code`·`html_url` 형식, 하루 종일 일정의 `start_at` 시간대 | 공식 문서 형식(`course_123`, `…/calendar?event_id=…`)으로 처리. `+09:00`이든 `Z`든 UTC로 바꿈 |
| 공지 API의 `start_date`·`end_date`가 eClass에서 올린 시각 기준으로 거르는지 | 공식 문서 기준으로 그 기간을 넘김. 기간 밖 공지가 와도 저장은 하되, 홈 달력은 보이는 달만 그린다 |
