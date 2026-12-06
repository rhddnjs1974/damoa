# 다모아 공통 데이터 모델

인수인계 10절 요청 3 "LMS에 종속되지 않는 공통 모델"의 설계 문서입니다. 학기, 과목, 과제, 제출물, 업로드 파일, 산출물(단어장 등), 프로젝트, 프로필 항목과 평가 지표(M1~M4) 로그 테이블을 다룹니다.

- 코드: `backend/app/domain/models/` (영역별 파일: `users.py`, `academic.py`, `files.py`, `artifacts.py`, `projects.py`, `profile.py`, `metrics.py`, 공통 조각 `base.py`, 열거형 `enums.py`)
- 정규화 함수: `backend/app/domain/normalize/term.py` (학기명, 분반, 주차)
- 마이그레이션: `backend/alembic/versions/73c283960847_initial_schema.py`(처음 23개 테이블), `5d60bc81a7b0_artifacts_is_public.py`(`artifacts.is_public` 추가), `94835059aa48_file_texts.py`(11/14, `file_texts` 추가 → 24개), `d4e8f1a2b3c5_similar_files.py`(11/16, 유사 파일 정리함: `files` 4개 컬럼, `file_texts.sketch`, `similar_pairs` 추가 → 25개)
- 테스트: `backend/tests/test_models.py`, `backend/tests/test_term_normalize.py`

이 문서의 테이블·컬럼 이름이 기준입니다. 다른 문서(`docs/architecture.md` 3절, 저장소 공통 스펙 4절)와 다르면 이 문서를 따릅니다.

---

## 1. 목적

1. **LMS가 바뀌어도 같은 모양으로 저장한다.** 이번 학기에는 Canvas(중앙대 eClass)만 구현하지만, Moodle 계열 학교(인수인계 4.4)를 붙일 때 이 모델은 바뀌지 않아야 합니다. LMS별 차이는 어댑터(`app/integrations/lms/`)가 LMS 중립 DTO로 바꿀 때 흡수합니다.
2. **LMS에 없는 것도 같은 자리에 둔다.** 사용자가 직접 올린 필기 자료, 직접 만든 단어장·순서도, 프로젝트, 자격증은 LMS와 무관하지만 과목·학기와 연결됩니다.
3. **지표를 나중에 계산할 수 있게 처음부터 기록한다.** 인수인계 7절 "측정에 필요한 로그를 처음부터 심어 달라"에 따라 M1~M4 로그 테이블을 첫 마이그레이션에 넣었습니다.

## 2. 설계 원칙

| 원칙 | 내용 | 이유 |
|---|---|---|
| LMS 중립 | 테이블·컬럼 이름에 Canvas 용어를 쓰지 않는다. LMS 원문 값이 꼭 필요하면 `lms_state`, `submission_types`처럼 "원문"임을 밝힌 컬럼에만 둔다 | Moodle 어댑터를 추가해도 모델이 바뀌지 않게 |
| `source` + `external_id` | 외부에서 온 행은 `source`(`canvas`/`moodle`/`manual`)와 `external_id`(LMS 쪽 id, 문자열)를 갖고 `(소유 범위, source, external_id)`가 유니크 | 동기화를 여러 번 돌려도 같은 과목·과제가 중복으로 생기지 않는다(있으면 갱신, 없으면 추가). 직접 입력한 행은 `source=manual`, `external_id=NULL`이라 여러 개 만들 수 있다 |
| 다운로드 URL 미저장 | `files`에는 LMS 첨부의 다운로드 URL을 저장하지 않는다. 실물을 받았으면 `storage_key`(저장소 안 상대 경로)만, 안 받았으면 `NULL` | Canvas 첨부 URL에는 서명(`verifier=...`)이 붙어 있어 그 자체가 접근 권한이고, 시간이 지나면 만료된다. 저장해 봐야 못 쓰고 유출되면 위험하다. 다시 받아야 하면 동기화 때 API로 새 URL을 받는다 |
| 토큰 암호문 저장(11/15 변경) | 처음에는 LMS 토큰을 DB에 두지 않고 `backend/.env`에서 읽었다. 11/15 배포 결정(팀원별 로그인, 각자 자기 eClass 데이터)으로 사용자가 화면에서 넣은 액세스 토큰을 `lms_connections.token_ciphertext`에 암호문으로만 둔다(Fernet, 키는 SECRET_KEY에서 HKDF). 원문은 응답·로그·`last_error`에 넣지 않는다. 비밀번호는 `users.password_hash`(scrypt) | 인수인계 4.5: 사용자에게 토큰 발급을 요구하는 방식은 Instructure API 정책 위반이고, 프로토타입은 팀원 본인 계정 한정. 그래서 가입은 가입 코드를 아는 팀원만 할 수 있게 했다. 팀원 밖으로 가입을 열면 이 정책에 걸린다. 정식 경로는 학교 관리자 developer key(OAuth2) |
| 기본키 UUID | 모든 테이블의 PK는 `id`(UUID), 파이썬에서 `uuid4`로 만든다 | 공개 프로필 링크 등 밖으로 나가는 id가 순번이면 개수·순서가 드러난다. 여러 테이블을 가리키는 로그(`search_events.clicked_id`)도 같은 형식으로 담을 수 있다 |
| 시각은 UTC | 모든 시각 컬럼은 `UTCDateTime` 타입(DB: `TIMESTAMP WITH TIME ZONE`). timezone 없는 값은 저장 시 오류, KST 값은 UTC로 바꿔 저장, 읽으면 항상 UTC | SQLite(테스트)와 PostgreSQL(운영)에서 똑같이 동작시키기 위해. 화면 표시는 프론트에서 KST로 바꾼다 |
| 날짜만 필요한 값은 DATE | 프로젝트 기간, 자격증 취득·만료일 | 시간대 개념이 없는 "날짜" |
| Enum은 문자열 | 파이썬 `StrEnum` + `sa.Enum(native_enum=False)` → DB에는 `VARCHAR(32)`, CHECK 없음 | PostgreSQL ENUM 타입을 만들지 않아 값 추가가 파이썬 코드 수정만으로 끝난다. 잘못된 문자열은 저장 전에 ORM이 거부한다 |
| DB 중립 타입 | `Uuid`, `JSON`, `DateTime(timezone=True)`, `Numeric`만 사용 | 같은 코드를 SQLite 인메모리(테스트)와 PostgreSQL 17(개발·시연)에서 실행 |
| 삭제 규칙 명시 | 모든 외래키에 `ON DELETE`를 적었다. "소속"이면 `CASCADE`, "참조"면 `SET NULL` | 과목을 지우면 과제·주차는 같이 지워지지만, 사용자 파일은 남고 분류만 풀린다. 지표 로그는 원본을 지워도 남는다 |
| 이름 규칙 | 제약·인덱스 이름은 `app/db.py`의 naming convention(`pk_`, `fk_`, `uq_`, `ck_`, `ix_`)으로 고정 | 마이그레이션이 이름으로 제약을 찾기 때문 |

열거형 값 표기: `source`·`provider`·`method`처럼 식별자 성격인 값은 소문자(`canvas`, `rule`), 상태·종류는 대문자(`GRADED`, `VOCAB`). 어댑터 DTO(`app/integrations/lms/base.py`)의 `LmsProvider`, `SubmissionState`, `ModuleItemKind` 값과 문자열이 같습니다.

## 3. ERD

공통 컬럼(`id`, `created_at`, `updated_at`)은 그림에서 생략했습니다.

### 3.1 학사·파일·산출물·프로젝트·프로필

```mermaid
erDiagram
  users ||--o{ lms_connections : "연동"
  users ||--o{ terms : "소유"
  users ||--o{ courses : "소유"
  terms |o--o{ courses : "학기"
  lms_connections |o--o{ courses : "가져옴"
  courses ||--o{ course_modules : "주차"
  course_modules ||--o{ module_items : "항목"
  courses ||--o{ assignments : "과제"
  assignments ||--o{ submissions : "제출"
  users ||--o{ submissions : "제출자"
  submissions ||--o{ submission_files : "첨부"
  files ||--o{ submission_files : "첨부"
  assignments ||--o{ assignment_files : "내가 붙인 파일"
  files ||--o{ assignment_files : "붙임"
  module_items |o--o{ files : "내 필기"
  users ||--o{ files : "소유"
  courses |o--o{ files : "분류"
  terms |o--o{ files : "분류"
  projects |o--o{ files : "자료"
  users ||--o{ artifacts : "소유"
  courses |o--o{ artifacts : "귀속"
  projects |o--o{ artifacts : "귀속"
  artifacts ||--o{ vocab_cards : "카드"
  artifacts ||--o{ quiz_attempts : "퀴즈"
  users ||--o{ projects : "소유"
  courses |o--o{ projects : "관련 과목"
  projects ||--o{ project_links : "링크"
  users ||--o{ profile_items : "소유"
  files |o--o{ profile_items : "증빙"
  files |o--o{ profile_items : "수상 사진"
  users ||--o| public_profiles : "공개 설정"
  courses ||--o{ course_relations : "from / to"
  users ||--o{ calendar_events : "일정"
  courses |o--o{ calendar_events : "과목 연결"

  terms {
    uuid user_id FK
    string source
    string external_id
    string name "원문"
    int year
    string season
    int sort_key
  }
  courses {
    uuid user_id FK
    uuid term_id FK
    uuid connection_id FK
    string source
    string external_id
    string name "원문"
    string section "01분반"
    bool is_credit
    uuid last_seen_run_id FK "11/19"
    uuid assignments_seen_run_id FK "11/19"
  }
  assignments {
    uuid course_id FK
    string external_id
    string title
    datetime due_at
    json submission_types
    uuid last_seen_run_id FK "11/19"
  }
  calendar_events {
    uuid user_id FK
    string kind "개인·팀플·시험·수업·eClass 일정·공지"
    string title
    datetime start_at
    string repeat_days "매주 반복 요일"
    date repeat_until
    uuid course_id FK
    string source
    string external_id "eClass만"
  }
  submissions {
    uuid assignment_id FK
    uuid user_id FK
    string state
    datetime submitted_at
    bool late
    bool missing
  }
  files {
    uuid user_id FK
    string origin
    string filename
    bigint size_bytes
    string storage_key "URL 아님"
    uuid course_id FK
    int week_no
    uuid project_id FK
    uuid module_item_id FK "내 필기인 강의안 항목"
  }
  artifacts {
    uuid user_id FK
    string kind
    uuid course_id FK "둘 중 하나 이상"
    uuid project_id FK "둘 중 하나 이상"
    json content
    bool is_public
  }
  projects {
    uuid user_id FK
    string kind
    string template_key
    json sections
    bool is_public
  }
  profile_items {
    uuid user_id FK
    string kind
    date expires_on
    int notify_days_before
    uuid evidence_file_id FK
    uuid photo_file_id FK
  }
```

### 3.2 지표 로그

```mermaid
erDiagram
  users |o--o{ sync_runs : "M1"
  lms_connections |o--o{ sync_runs : "M1"
  users |o--o{ classification_events : "M2"
  files |o--o{ classification_events : "M2"
  courses |o--o{ classification_events : "제안/확정 과목"
  users |o--o{ search_events : "M3"
  users |o--o{ ai_usage_logs : "M4"
  users |o--o{ event_logs : "일반"

  sync_runs {
    uuid connection_id FK
    string status
    int course_count
    int assignment_count
    json details
    int verified_course_count "사람이 센 값"
    int verified_assignment_count "사람이 센 값"
    json verified_details
  }
  classification_events {
    uuid file_id FK
    uuid suggested_course_id FK
    int suggested_week
    string method
    float confidence
    uuid final_course_id FK
    int final_week
    bool accepted
  }
  search_events {
    string query
    int result_count
    string clicked_kind
    uuid clicked_id
    int elapsed_ms
    bool success
    string experiment_tag
  }
  ai_usage_logs {
    string feature
    string provider
    string model
    int input_tokens
    int output_tokens
    decimal cost_usd
  }
```

## 4. 테이블별 설명

공통 컬럼 (모든 테이블):

| 컬럼 | 타입 | 의미 |
|---|---|---|
| `id` | UUID, PK | 파이썬 `uuid4`로 생성 |
| `created_at` | TIMESTAMPTZ (UTC) | 생성 시각 |
| `updated_at` | TIMESTAMPTZ (UTC) | 수정 시각. ORM으로 UPDATE할 때 자동 갱신. **로그 테이블(`submission_files`, `assignment_files`, `quiz_attempts`, `sync_runs`, `classification_events`, `search_events`, `ai_usage_logs`, `event_logs`)에는 없음** |

표기: `?` = NULL 허용, `→ 테이블` = 외래키(괄호 안은 ON DELETE), `enum` = VARCHAR(32)에 열거형 값 저장.

### 4.1 사용자·연동

**users**: 다모아 사용자. 11/15부터 이메일 + 비밀번호로 로그인한다(`app/domain/services/auth.py`).

| 컬럼 | 타입 | 의미 |
|---|---|---|
| `display_name` | VARCHAR(100) | 화면 표시 이름 |
| `email` | VARCHAR(255)?, 유니크 | 로그인 아이디(소문자로 맞춤) |
| `password_hash` | VARCHAR(255)? | scrypt 해시. 비면 로그인할 수 없음 |
| `session_epoch` | INTEGER (기본 0) | 세션 세대. 로그아웃·비밀번호 바꾸기·재설정 때 1 올려 그 전 로그인 쿠키를 모두 무효로 |
| `analytics_consent`, `analytics_consent_at` | BOOLEAN?, TIMESTAMPTZ? | 사용 통계(Amplitude) 동의. NULL = 아직 묻지 않음 |
| `cohort` | enum `UserCohort` (기본 `team`) | 사용자 구분 `team`/`pilot`/`demo`/`test`. 가입 코드로 정함(SIGNUP_CODE는 team, PILOT_SIGNUP_CODE는 pilot). 마이그레이션 `d1e2f3a4b5c6` |
| `privacy_agreed_at`, `privacy_version` | TIMESTAMPTZ?, VARCHAR(32)? | 개인정보 처리 안내에 동의한 시각과 그 판(11/20, 마이그레이션 `d2e3f4a5b6c7`). 판이 지금 판(`PRIVACY_VERSION`)과 다르면 로그인 뒤 동의 화면이 막는다 |
| `reset_code_hash`, `reset_code_expires_at`, `reset_attempts` | VARCHAR(255)?, TIMESTAMPTZ?, INTEGER (기본 0) | 관리자가 발급한 비밀번호 재설정 코드(scrypt 해시만, 1시간, 한 번 쓰면 비움). 틀린 횟수가 5에 닿으면 비움(11/20) |

**탈퇴와 지우기**(11/20 6번 묶음, `docs/privacy.md`): 탈퇴는 `users` 행을 지운다. 사용자에 딸린 표는 모두 `→ users (CASCADE)`라 함께
지워지고, 지표 로그(`sync_runs`, `classification_events`, `search_events`, `ai_usage_logs`, `event_logs`)는 `SET NULL`이라 사람 번호만 비고
남는다(앞의 셋은 11/20에 CASCADE에서 바꿈). 탈퇴 함수(`app/domain/services/account.py`)는 외래키와 상관없이 지우기 전에 사람 번호를 직접
비우고, 검색어(`search_events.query`)와 사용자가 고른 검색 조건(`filters`에서 실험 키가 아닌 것)도 비운다(`filters`는 아래 `search_events` 표).
사람 검증 기록(`similar_labels`, `ai_item_grades`)도 `SET NULL`이라 사람 번호와 파일·산출물 번호만 비고 남는다. 새 표에 `user_id`를 둘 때는 CASCADE(본인 데이터) 또는 SET NULL(지표 기록)을 꼭 붙인다
(외래키에 ON DELETE가 없으면 탈퇴가 실패한다, `tests/test_models.py`가 모든 외래키에 ON DELETE가 있는지 본다).

**시연 계정 판정**(11/19 검토 3번, 마이그레이션 없음): 시연 합성 데이터 계정(`scripts/seed_demo.py`가 만듦)은 AI 예산의 시연 몫을 쓰고
(`app/api/ai_tools.py`의 `demo_reserve_for`) 지표의 AI 결과 품질에서 빠진다(`app/api/metrics.py`의 `seed_demo_user_ids`). 전에는 표시 이름
'시연(합성 데이터)'만 봤는데, 가입은 표시 이름을 아무 값이나 받으므로 누구나 그 이름으로 가입해 시연 몫을 쓸 수 있었다. 이제 사용자가 정할 수
없는 두 값을 함께 본다(`is_seed_demo_user`).

- 표시 이름이 `SEED_DEMO_DISPLAY_NAME`('시연(합성 데이터)'). 가입(`app/domain/services/auth.py`의 `signup`)이 이 이름을 거절한다(띄어쓰기·전각
  문자·대소문자만 다른 이름도). 표시 이름을 바꾸는 API는 없다.
- 시드가 남기는 표시: 그 사용자의 `terms` 행 중 `source=CANVAS`이고 `external_id`가 `demo-`로 시작하는 것이 있다(시드의 `EXT` 머리말).
  학기 행은 eClass 동기화만 만들고 그 `external_id`는 eClass가 정하는 숫자 id이므로 사용자가 이 머리말의 학기를 만들 수 없다.
  새 컬럼(시연 표시 칸)을 두지 않은 것은 마이그레이션 없이 시드가 이미 남기는 값으로 충분하기 때문이다.
- 예전에 그 이름으로 가입한 계정이 있어도 시드 표시가 없으므로 시연 계정으로 보지 않는다. 두 문자열이 시드와 같은지는
  `tests/test_metrics_summary.py`가 확인한다.
- 11/20 6번 묶음부터 판정은 사용자 구분 `users.cohort=demo`로 바뀌었다(`app/api/metrics.py`의 `is_demo_user`·`demo_user_ids`, 옛 이름도 남김).
  마이그레이션 `d1e2f3a4b5c6`이 위 두 값이 모두 맞는 옛 계정을 `demo`로 바꿨고, 시드는 `demo`로 둔다. 가입은 늘 `team`(파일럿 가입은 `pilot`)이라
  가입으로 시연 구분을 얻을 수 없다. 가입에서 시연 표시 이름을 거절하는 것은 그대로 둔다. 지표의 범위는 `docs/metrics.md` '범위'.

**lms_connections** — 사용자 한 명과 LMS 한 곳의 연동. 유니크 `(user_id, provider, base_url)`. 토큰·쿠키 컬럼 없음.

| 컬럼 | 타입 | 의미 |
|---|---|---|
| `user_id` | → users (CASCADE) | |
| `provider` | enum `LmsProvider` | `canvas` / `moodle` |
| `base_url` | VARCHAR(255) | 예: `https://eclass3.cau.ac.kr` |
| `external_user_id` | VARCHAR(64)? | LMS 쪽 내 사용자 id (`/users/self`의 id) |
| `status` | enum `ConnectionStatus` | `ACTIVE` / `ERROR` / `DISCONNECTED` |
| `last_synced_at` | TIMESTAMPTZ? | 마지막 동기화 완료 시각 |
| `last_error` | VARCHAR(1000)? | 마지막 오류 요약. 토큰·쿠키·요청 헤더·서명 URL 금지 |

### 4.2 학사

**terms** — 학기. 유니크 `(user_id, source, external_id)`, 인덱스 `(user_id, sort_key)`.

| 컬럼 | 타입 | 의미 |
|---|---|---|
| `user_id` | → users (CASCADE) | 학기는 사용자별로 둔다(LMS 학기 id를 사용자마다 따로 저장) |
| `source`, `external_id` | enum, VARCHAR(64)? | 출처와 LMS 학기 id |
| `name` | VARCHAR(100) | LMS 원문. 예: "2025년 2학기", "기본 학기" |
| `year` | INTEGER? | `parse_term_name`으로 계산. 모르면 NULL |
| `season` | enum `Season` | `SPRING`(1학기) / `SUMMER`(여름·하계 계절) / `FALL`(2학기) / `WINTER`(겨울·동계 계절) / `OTHER` |
| `start_at`, `end_at` | TIMESTAMPTZ? | LMS가 주면 저장 |
| `sort_key` | INTEGER | `연도×10 + 학기 순서`(1학기 1, 여름 2, 2학기 3, 겨울 4, 기타 9). 연도를 모르면 99999 → **오름차순이면 오래된 학기부터, 해석 못 한 학기는 맨 뒤** |

**courses** — 과목(수강 단위). 비교과(예: 생활관 오리엔테이션)도 LMS에 있으면 과목으로 들어옵니다. 유니크 `(user_id, source, external_id)`.
11/26부터 사용자가 직접 만든 프로젝트도 이 표의 행입니다(`kind = PROJECT`, 아래 4.5 '프로젝트 = 과목'). CHECK `project_scope_only_project`: 프로젝트 과목만 `project_scope`가 있고, 프로젝트 과목에는 반드시 있다.

| 컬럼 | 타입 | 의미 |
|---|---|---|
| `user_id` | → users (CASCADE) | |
| `term_id` | → terms (SET NULL)? | |
| `connection_id` | → lms_connections (SET NULL)? | 어느 연동에서 왔는지 |
| `source`, `external_id` | enum, VARCHAR(64)? | 프로젝트 과목은 `manual`, id 없음 |
| `kind` | enum `CourseKind` | 11/26. `LECTURE`(수업 과목, 기존 행과 eClass 과목 전부, DB 기본값) / `PROJECT`(직접 만든 프로젝트 과목) |
| `project_scope` | enum `ProjectScope`? | 11/26. 프로젝트 과목만. `SCHOOL`(학교 프로젝트) / `EXTERNAL`(학교 밖 활동). 화면에서 나눠 보일 뿐 처리 방식은 같다 |
| `name` | VARCHAR(255) | LMS 원문. 예: "캡스톤디자인(1) 07분반". 프로젝트 과목은 프로젝트 제목(`projects.title`과 같게 맞춤) |
| `course_code` | VARCHAR(100)? | LMS 과목 코드 원문 |
| `section` | VARCHAR(20)? | 분반. `split_section(name)`으로 추출, 두 자리로 맞춤("07분반") |
| `is_credit` | BOOLEAN? | 학점 과목 여부를 **사용자가 고친 값**. NULL이면 화면이 규칙(과목 이름·코드의 "NN분반")으로 판단한다(11/16, `docs/timeline.md`) |
| `lms_state` | VARCHAR(32)? | LMS 원문 상태값(Canvas `workflow_state`: available, completed 등) |
| `start_at`, `end_at` | TIMESTAMPTZ? | |
| `html_url` | VARCHAR(2048)? | LMS 과목 화면 주소(서명 없는 일반 주소) |
| `last_seen_run_id` | → sync_runs (SET NULL)? | 11/19. 이 과목을 과목 목록에서 마지막으로 돌려준 동기화 실행. 홈은 과목 목록을 받은 가장 최근 실행에 나온 과목만 보인다(10.6 1번) |
| `assignments_seen_run_id` | → sync_runs (SET NULL)? | 11/19. 이 과목의 과제를 마지막으로 끝까지 받은 실행. 그 실행에서 표시가 남은 과제만 홈에 보인다. 비어 있으면 모두 보인다 |
| `events_seen_run_id`, `announcements_seen_run_id` | → sync_runs (SET NULL)? | 11/19. 이 과목의 eClass 일정·공지를 마지막으로 끝까지 받은 실행(과제와 같은 방식) |

**course_modules** — 과목의 주차 구조. 유니크 `(course_id, source, external_id)`.

| 컬럼 | 타입 | 의미 |
|---|---|---|
| `course_id` | → courses (CASCADE) | |
| `source`, `external_id` | enum, VARCHAR(64)? | |
| `name` | VARCHAR(255) | 예: "lecture notes", "3주차" |
| `position` | INTEGER? | LMS 표시 순서 |
| `week_no` | INTEGER? | 어댑터가 준 주차(DTO `week_no`, Moodle 주별 섹션 등)가 우선, 없으면 `parse_week_no(name)`. "lecture notes"처럼 주차가 없으면 NULL |

**module_items** — 모듈 안의 항목. 유니크 `(module_id, source, external_id)`. 동기화는 같은 과목 안에서 `(source, external_id)`로 찾고, 다른 모듈로 옮겨졌으면 `module_id`를 바꾼다(5절).

| 컬럼 | 타입 | 의미 |
|---|---|---|
| `module_id` | → course_modules (CASCADE) | |
| `source`, `external_id` | enum, VARCHAR(64)? | |
| `title` | VARCHAR(500) | 예: "week3" |
| `kind` | enum `ModuleItemKind` | `FILE`/`PAGE`/`ASSIGNMENT`/`QUIZ`/`DISCUSSION`/`EXTERNAL_TOOL`/`EXTERNAL_URL`/`SUBHEADER`/`OTHER` |
| `position` | INTEGER? | |
| `week_no` | INTEGER? | 어댑터가 준 주차 → `parse_week_no(title)`(예: "lecture notes" 안의 week1~week14) → 모듈의 `week_no` 순 |
| `content_external_id` | VARCHAR(64)? | 항목이 가리키는 과제·파일의 LMS id(나중에 과제와 연결할 때) |
| `external_url` | VARCHAR(2048)? | 외부 도구 주소(LearningX). 서명 없는 주소만 |
| `html_url` | VARCHAR(2048)? | LMS 화면 주소 |

**assignments** — 과제. 유니크 `(course_id, source, external_id)`, 인덱스 `due_at`.

| 컬럼 | 타입 | 의미 |
|---|---|---|
| `course_id` | → courses (CASCADE) | |
| `source`, `external_id` | enum, VARCHAR(64)? | |
| `title` | VARCHAR(500) | |
| `description` | TEXT? | LMS 원문(HTML일 수 있음 — 표시 전에 정화) |
| `due_at` | TIMESTAMPTZ? | 마감 |
| `points_possible` | FLOAT? | 배점 |
| `submission_types` | JSON (list) | LMS 원문 값 목록. 예: `["online_upload"]` |
| `html_url` | VARCHAR(2048)? | |
| `last_seen_run_id` | → sync_runs (SET NULL)? | 11/19. 이 과제를 마지막으로 돌려준 동기화 실행. 과목의 `assignments_seen_run_id`와 같아야 홈에 보인다 |

**submissions** — 내 제출물. 과제 하나에 사용자당 한 행(LMS가 주는 최신 상태). 유니크 `(assignment_id, user_id)`, `(user_id, source, external_id)`.

| 컬럼 | 타입 | 의미 |
|---|---|---|
| `assignment_id` | → assignments (CASCADE) | |
| `user_id` | → users (CASCADE) | |
| `source`, `external_id` | enum, VARCHAR(64)? | |
| `state` | enum `SubmissionState` | `UNSUBMITTED`/`SUBMITTED`/`GRADED`/`PENDING_REVIEW`/`OTHER` |
| `submitted_at`, `graded_at` | TIMESTAMPTZ? | |
| `score` | FLOAT? | |
| `grade` | VARCHAR(32)? | 원문 성적 표기 |
| `late`, `missing` | BOOLEAN | 기본 false |

**course_relations** — 과목 간 관계(테이블만 준비). 11/16 A안 연관 과목은 이 표를 쓰지 않고 저장소의 교육과정표(`backend/app/data/curriculum.json`)를 볼 때 맞춘다(`docs/timeline.md`). 이 표는 나중에 사용자가 직접 잇는 관계용. 유니크 `(from_course_id, to_course_id, relation_type)`, CHECK `from_course_id <> to_course_id`.

| 컬럼 | 타입 | 의미 |
|---|---|---|
| `from_course_id`, `to_course_id` | → courses (CASCADE) | 선수과목이면 from = 먼저 듣는 과목 |
| `relation_type` | enum `RelationType` | `PREREQUISITE` / `OVERLAP` / `RELATED` |
| `source` | enum `RelationSource` | `manual` / `catalog`(교육과정표) / `ai` |
| `score` | FLOAT? | 연관도(0~1) |

**calendar_events** (11/19 추가, 최재원 결정 4): 홈 달력 일정. 사용자가 직접 넣는 개인·팀플·시험·수업과, 동기화가 넣는 eClass 일정·공지(제목·시각·링크만, 본문 없음). 유니크 `(user_id, source, external_id)`(직접 넣은 일정은 `external_id`가 비어 겹치지 않음), 인덱스 `(user_id, start_at)`, `course_id`. 마이그레이션 `a7b8c9d0e1f2`. 로직은 `app/domain/services/calendar.py`, API는 `app/api/calendar.py`(`docs/home.md`).

| 컬럼 | 타입 | 의미 |
|---|---|---|
| `user_id` | → users (CASCADE) | |
| `kind` | enum `CalendarKind` | `personal`(개인) / `team`(팀플) / `exam`(시험) / `class`(수업) / `lms_event`(eClass 일정) / `lms_announcement`(eClass 공지). 앞의 넷만 직접 넣을 수 있다 |
| `title` | VARCHAR(255) | 제목(직접 넣을 때 200자까지) |
| `start_at`, `end_at` | TIMESTAMPTZ, TIMESTAMPTZ? | UTC로 저장. 하루 종일이면 `start_at`은 첫날 0시(KST), `end_at`은 마지막 날 0시(KST, 그날 포함) 또는 NULL. 공지는 올린 시각만(`end_at` NULL) |
| `all_day` | BOOLEAN | 하루 종일 |
| `repeat_days` | VARCHAR(16)? | 매주 반복 요일(KST, 월=0 … 일=6)을 쉼표로 이은 값. 예: `"0,2"` = 월·수. NULL이면 반복 없음. 시작·끝 시각은 `start_at`·`end_at`의 KST 시각, `start_at`의 날짜부터 반복 |
| `repeat_until` | DATE? | 반복 마지막 날(KST, 그날 포함). 직접 넣을 때 비우면 이번 학기 마지막 날로 채운다(학기를 모르면 NULL = 끝 없음) |
| `course_id` | → courses (SET NULL)? | 과목 연결(선택). eClass 행은 그 과목 |
| `memo` | TEXT? | 직접 넣은 일정의 메모(2000자까지). eClass 본문은 넣지 않는다 |
| `source` | enum `Source` | `manual`(직접) / `canvas`(eClass) |
| `external_id` | VARCHAR(64)? | eClass 행만. `event:<Canvas id>` 또는 `announcement:<Canvas id>`(두 종류의 id가 겹칠 수 있어 앞에 붙임) |
| `html_url` | VARCHAR(2048)? | eClass 화면 주소(서명 없는 주소). 화면은 새 탭으로 연다 |
| `last_seen_run_id` | → sync_runs (SET NULL)? | eClass 행을 마지막으로 돌려준 동기화 실행. 과목의 `events_seen_run_id`(공지는 `announcements_seen_run_id`)와 같아야 홈에 보인다 |

매주 반복은 행 하나이고 홈 응답을 만들 때만 펼친다. 날짜 경계는 한국 시간이다(예: 10/31 23:30 KST는 10월, 11/1 00:30 KST = 10/31 15:30 UTC는 11월).

### 4.3 파일

**1인 저장 상한과 내 파일 지우기** (11/19 결정 11, 마이그레이션 없음, `backend/app/domain/services/my_files.py`):

- 내가 쓴 용량 = 내 `files` 행 중 `storage_key`가 있는 것의 `size_bytes` 합(내가 올린 자료, 옛 판·백업본, 증빙 파일). eClass 제출물은
  본문만 받아 `storage_key`가 비어 있으므로 0이다. 내 PC 저장은 같은 내용을 실물 하나로 두지만 행마다 센다. 상한은 `STORAGE_LIMIT_BYTES`
  (기본 200MB). 넘으면 올리기를 거절한다("저장 공간 200MB 중 N MB를 쓰고 있어 이 파일을 올릴 수 없습니다. 설정에서 안 쓰는 파일을 지워 주세요").
- `DELETE /api/files/{id}`: 내 파일만(남의 파일은 404), eClass 제출 파일(`origin=LMS_SUBMISSION`)은 400. 인수인계 9절 '삭제하지 않고
  백업본으로 둠'은 유사 파일 정리(덮어쓰기·버전 묶기)에 대한 결정이고, 사용자가 직접 지우는 것은 결정 11(내 파일 지우기)로 허용한다.
- 대표 파일을 지우면 `superseded_by_id`로 그 파일을 가리키는 옛 판(버전으로 묶은 판, 덮어써 밀려난 백업본)을 함께 지운다. 따로 묻지 않고
  확인 창이 "이전 판 N개도 함께 지웁니다"라고 알린다(대표 없이 옛 판만 남으면 목록에 다시 나타나기 때문). 옛 판 하나만 지우면 대표는 남는다.
- 연결 정리: `classification_events`는 `file_id`만 비우고 `user_id`와 제안·확정값을 남긴다(이 표의 설계 그대로, M2 기록 유지).
  `file_texts`·`similar_pairs`(그 파일이 낀 쌍)·`assignment_files`(과제 연결)·`project_files`(프로젝트 산출물)·`submission_files`는 지운다.
  `profile_items.evidence_file_id`는 비운다. 필기 연결(`files.module_item_id`)은 파일 행과 함께 사라진다. 산출물 `content`의
  `sources`·`note_sources`(넣은 자료)는 이름을 남기고 `key`를 `deleted:<무작위>`로 바꾸고 `deleted: true`를 붙인다(출처 끊기).
- 실물: DB를 저장한 뒤 지운다. 다른 행이 같은 `storage_key`를 쓰면(내 PC 저장의 같은 내용) 남긴다. Blob 실물은 `delete_blob`으로 지우고,
  실패해도 행은 지운 채로 두고 `event_logs`에 `file.deleted`(`files`, `old_versions`, `bytes`, `blob_failed`, `local_failed`)를 남긴다.
  내 PC 저장은 실물 키에 사용자 구분이 없어, 지우는 사이 다른 요청이 같은 내용을 올리면 그 요청은 실물이 있다고 보고 쓰지 않는다
  (11/19 검토 6번). 그래서 실물을 지우기 직전에 `files` 쓰기 잠금을 잡고(SQLite는 쓰기 문장, PostgreSQL은 `LOCK TABLE files IN SHARE MODE`)
  같은 키를 쓰는 행이 생겼는지 다시 본 뒤 지운다. 올리는 쪽은 실물을 쓴 뒤 행을 넣는데, 쓴 뒤 행을 넣기 전에 지우는 쪽이 잠금을 먼저
  잡으면 실물이 지워지고 행만 남았다(11/20 재검토 1번). 그래서 올리는 쪽(내 자료·증빙·수상 사진)은 행을 넣은 뒤(flush) 실물이 있는지
  다시 보고 없으면 다시 쓴다(`uploads.ensure_local_blob`). 행 INSERT는 지우는 쪽 잠금과 부딪히므로(SQLite는 RESERVED 잠금을 한 연결만
  가짐, PostgreSQL은 INSERT의 ROW EXCLUSIVE와 SHARE가 서로 막음) flush가 끝난 때는 지우는 쪽이 이미 끝났거나(그러면 다시 씀) 올리는 쪽이
  commit할 때까지 기다린 뒤 그 행을 보고 지우지 않는다. 운영(Blob)은 올릴 때마다 경로가 달라 실물을 나눠 쓰지 않으므로 해당 없다.
- `GET /api/storage`: 내가 쓴 용량, 상한, 실물 있는 내 파일 큰 순 20개(과목, 올린 날, 옛 판인지, 함께 지워질 옛 판 수, 쓰임). 설정 화면 '내가 쓴 용량'이 쓴다.
  쓰임(`uses`, 11/19 검토 1번)은 수상 사진·증빙 파일(`origin=PROFILE_EVIDENCE`)에만 붙는다: `award_photo`(그 파일을 `photo_file_id`로 가리키는
  수상의 이름), `evidence`(`evidence_file_id`로 가리키는 항목의 이름), 어디에도 붙지 않은 사진(사진 바꾸기로 밀려난 옛 사진 등)은
  `unused_photo`('쓰지 않는 사진'), 붙지 않은 증빙은 `unused_evidence`('연결 없는 증빙'). 화면은 목록에 쓰임을 보이고, 연결된 사진·증빙을
  지울 때 확인 창에 "'○○' 수상의 사진도 빠집니다"를 넣는다. 지우면 `photo_file_id`는 외래키(SET NULL)로, `evidence_file_id`는 위 연결
  정리로 비워진다(새 수상은 사진 필수라는 결정은 그대로이고, 사용자가 알고 지운 경우만 사진 없는 수상이 된다).
- Blob 고아 실물(11/19 검토 2번): 배포 서버는 브라우저가 Blob에 먼저 올리고 등록하므로, 등록하지 않은 실물은 `files` 행이 없어 용량에도
  안 잡히고 지울 길도 없다. 그래서 (1) 등록을 거절하는 모든 경로(`/api/files/register`, `/api/profile-photos/register`,
  `/api/profile-items/{id}/evidence/register`의 상한·크기·형식·촬영 정보·읽기 실패·과목/날짜 오류·없는 항목)가 받은 내 경로의 실물을 지운다.
  남의 경로(`u/<내 id>/` 밖)는 거절만 하고 지우지 않는다. 내 경로라도 이미 어느 `files.storage_key`가 쓰면 지우지 않는다(11/20 재검토 6번:
  등록한 수상 사진 경로를 없는 항목의 증빙으로 보내면 404와 함께 사진 실물이 사라졌다). (2) 업로드 토큰(`/api/blob-upload`)은 사용자마다
  한 시간에 300개까지(`BLOB_TOKENS_PER_HOUR`). 발급마다 `event_logs`에 `blob.token_issued`를 남겨 센다(여러 함수 인스턴스가 함께 보도록
  DB에 둠). 토큰은 15분만 유효하고 고유 경로 꼴(`u/<내 id>/<32자리 16진수>/<이름>`)에만 준다(토큰 하나에 실물 하나). 받았지만 아직
  등록되지 않은 양을 쓴 양에 더해 남은 칸을 셈한다. 끝난 토큰의 경로가 등록됐거나, 실물이 없거나, 2시간 지난 고아로 지웠으면 기록 props에
  `settled`를 단다(11/20 재검토 4번, 셈하는 규칙은 `docs/deployment.md` 설정 절). props에는 경로·이름이 없다(`max_bytes`, `path_hash`
  16자, `settled`).
  (3) 하루 1회 작업이 `u/` 아래 Blob 목록을 읽어, 올린 지 2시간이 지났고(11/20 재검토 4번에서 하루에서 줄임) 어느 `files.storage_key`(`blob:<경로>`)도 가리키지 않는 실물을 지운다
  (`app/api/files.py`의 `sweep_orphan_blobs`). 탈퇴한 사용자 경로에 남은 실물도 함께 걸린다.

**file_texts** (11/14 추가): 파일에서 뽑은 본문 글자. 파일당 한 행(`file_id` 유니크, 파일을 지우면 같이 지움). `method`(pdf, pptx, docx, hwpx, hwp, text, none. hwp는 11/19부터), `text`(최대 20만 자), `char_count`, `truncated`, `error`(예외 종류만). files 목록을 읽을 때 큰 본문이 함께 읽히지 않도록 files와 나눴다. 자동 분류의 내용 유사도가 쓰고, 나중에 검색(M3)과 산출물 도구가 쓴다. 11/15부터 eClass 제출물(`origin=LMS_SUBMISSION`) 중 글자를 뽑을 수 있는 파일도 동기화가 본문만 받아 여기에 둔다(실물은 저장하지 않으므로 `storage_key`는 비어 있다). 11/16 `sketch`(JSON, 정수 목록): 유사 파일 찾기용 bottom-k 스케치. NULL은 아직 비교하지 않음, 빈 목록은 본문이 짧아 쓰지 않음(`docs/similar-files.md`).

**files** — 업로드·동기화된 파일 한 개. 유니크 `(user_id, source, external_id)`, 인덱스 `(user_id, sha256)`, `course_id`, `term_id`, `project_id`.

| 컬럼 | 타입 | 의미 |
|---|---|---|
| `user_id` | → users (CASCADE) | |
| `origin` | enum `FileOrigin` | `LMS_SUBMISSION`(과제 제출 첨부) / `USER_UPLOAD`(필기 등 학습 자료) / `PROFILE_EVIDENCE`(자격증·수상 증빙, 11/19부터 수상 사진도) / `PROJECT` |
| `filename` | VARCHAR(255) | 표시용 이름 |
| `content_type` | VARCHAR(255)? | MIME 타입 |
| `size_bytes` | BIGINT? | 크기. **M4 저장 용량 계산에 사용** |
| `storage_key` | VARCHAR(512)? | `STORAGE_DIR` 안 상대 경로. 실물을 받지 않았으면 NULL. **다운로드 URL을 넣지 않는다** |
| `source`, `external_id` | enum(기본 `manual`), VARCHAR(64)? | LMS 첨부면 `canvas` + 첨부 id |
| `sha256` | VARCHAR(64)? | 내용 해시(hex). 같은 파일 중복 업로드 확인 |
| `course_id` | → courses (SET NULL)? | **현재(확정된) 분류 결과**. 제안·확정 이력은 `classification_events` |
| `term_id` | → terms (SET NULL)? | 학기. 과목이 있으면 그 과목의 학기와 같게 둔다(동기화가 만들 때, 분류 확정 `decide_classification`이 과목을 정할 때 함께 맞춤). 과목 없이 학기만 아는 경우에도 쓴다 |
| `week_no` | INTEGER? | 확정된 주차 |
| `project_id` | → projects (SET NULL)? | 프로젝트 자료 |
| `modified_at` | TIMESTAMPTZ? | 11/16. 브라우저가 알려 준 파일 수정 시각(유사 파일 정리함에서 어느 쪽이 최신인지). 그 전에 올린 파일은 비어 있다 |
| `superseded_by_id` | → files (SET NULL)? | 11/16. 덮어쓰기(백업본)나 버전 묶기로 목록에서 빠졌으면 대신 남은 파일. 유사 파일 정리는 지우지 않는다(사용자가 직접 지우는 것은 아래 '내 파일 지우기') |
| `supersede_kind` | enum `SupersedeKind`? | `backup`(백업함에서 되살림) / `version`(남은 파일의 이전 버전). 11/19부터 둘 다 남은 파일 아래 "옛 판"으로도 보인다 |
| `superseded_at` | TIMESTAMPTZ? | 빠진 시각 |
| `module_item_id` | → module_items (SET NULL)? | 11/19(4번 묶음, 팀원 피드백 6-3). 이 파일이 내 필기인 eClass 강의안 항목. 그 사용자 과목의 항목만 붙인다(`PUT /api/files/{id}/module-item`). 붙이면 파일을 그 항목의 과목·주차로 옮기고(`correct_file`, 자동 분류 기록이 있으면 확정·고침으로 M2에 남음), 다른 과목으로 옮기면 연결을 푼다(`release_item_if_moved`). 같은 과목 안에서 주차만 바꾸면 연결을 둔다. 항목이 지워지면 연결만 풀리고 파일은 남는다. 과목 화면은 이 파일을 주차 칸 대신 그 항목 바로 아래 '내 필기'로 보인다. 마이그레이션 `b8c9d0e1f2a3` |

**similar_pairs** (11/16 추가): 유사 파일 정리함의 한 쌍. 유니크 `(file_a_id, file_b_id)`(a < b, 같은 쌍 한 번만), 인덱스 `(user_id, status)`. `kind`(same / similar / name), `score`(0~1), `status`(open / resolved), `resolution`(overwrite / keep_both / merge / not_similar, 11/19에 not_similar 추가. 값만 더해 마이그레이션 없음), `resolved_at`. not_similar는 파일을 건드리지 않고 쌍만 처리됨으로 두며, 되돌리면 status가 open, resolution·resolved_at이 비게 된다. 두 파일 중 하나라도 백업본·이전 버전이면 정리함에 보이지 않는다. 판별 기준과 실측은 `docs/similar-files.md`.

**submission_files** — 제출물과 첨부 파일의 연결(다대다). 유니크 `(submission_id, file_id)`. 보통은 `Submission.files` 관계로 다룹니다.

| 컬럼 | 타입 | 의미 |
|---|---|---|
| `submission_id` | → submissions (CASCADE) | |
| `file_id` | → files (CASCADE) | |

**assignment_files** (11/19 추가, 4번 묶음, 팀원 피드백 6-2): 과제에 내가 붙인 파일. eClass 제출물(`submission_files`, 동기화가 채움)과 따로 둔다. 유니크 `(assignment_id, file_id)`, 인덱스 `user_id`, `file_id`. 사용자 본인 과목의 과제와 본인이 올린 파일(`origin=USER_UPLOAD`, 옛 판 아님)만 잇는다(`POST /api/assignments/{id}/files`, 떼기 `DELETE /api/assignments/{id}/files/{file_id}`). 붙여도 파일의 과목·주차는 바꾸지 않는다. 붙인 뒤 파일이 옛 판이 되면 연결은 남기고 화면에서만 거른다. 마이그레이션 `b8c9d0e1f2a3`.

| 컬럼 | 타입 | 의미 |
|---|---|---|
| `user_id` | → users (CASCADE) | 붙인 사람(과제·파일의 주인과 같다) |
| `assignment_id` | → assignments (CASCADE) | 과제가 지워지면 연결만 지운다 |
| `file_id` | → files (CASCADE) | 파일이 지워지면 연결만 지운다 |
| `created_at` | TIMESTAMPTZ | 붙인 시각 |

### 4.4 산출물

**artifacts** — 단어장·순서도·마인드맵 등 산출물. **CHECK `ck_artifacts_course_or_project`: `course_id`와 `project_id` 중 하나 이상 필수**(인수인계 5.4 "도구들이 과목에 귀속된다").

| 컬럼 | 타입 | 의미 |
|---|---|---|
| `user_id` | → users (CASCADE) | 만든 사람 |
| `kind` | enum `ArtifactKind` | `VOCAB` / `FLOWCHART` / `MINDMAP` / `OTHER`. 도구를 추가하면 `enums.py`에 값만 더한다 |
| `title` | VARCHAR(255) | |
| `course_id` | → courses (CASCADE)? | 과목을 지우면 그 과목의 산출물도 지워진다 |
| `project_id` | → projects (CASCADE)? | |
| `week_no` | INTEGER? | 과목 안 주차 |
| `content` | JSON (dict) | 도구별 본문. 예: 순서도·마인드맵 `{"version": 1, "nodes": [...], "edges": [...]}`. 단어장은 카드를 여기 두지 않고 `vocab_cards`에 |
| `is_public` | BOOLEAN (DB 기본값 false) | 공개 프로필(포트폴리오)에 표시 여부. 인수인계 5.3 "쌓인 내용이 포트폴리오로", 6절 C안. 두 번째 마이그레이션 `5d60bc81a7b0`에서 추가 |

**vocab_cards** — 단어장 카드. 인덱스 `(artifact_id, position)`(순서 바꾸기 쉽게 유니크는 걸지 않음).

| 컬럼 | 타입 | 의미 |
|---|---|---|
| `artifact_id` | → artifacts (CASCADE) | |
| `term` | VARCHAR(500) | 단어·용어 |
| `definition` | TEXT | 뜻 |
| `example` | TEXT? | 예문 |
| `position` | INTEGER | 표시 순서(0부터) |

**quiz_attempts** — 단어장 퀴즈 1회 풀이. CHECK `0 <= correct <= total`.

| 컬럼 | 타입 | 의미 |
|---|---|---|
| `artifact_id` | → artifacts (CASCADE) | |
| `user_id` | → users (CASCADE) | |
| `method` | enum `QuizMethod` | `rule`(카드에서 규칙으로 생성, 비용 0) / `ai`(LLM 생성 — 비용은 `ai_usage_logs`) |
| `total`, `correct` | INTEGER | 문항 수, 맞힌 수 |
| `started_at` | TIMESTAMPTZ | |
| `finished_at` | TIMESTAMPTZ? | 중도 이탈이면 NULL |
| `details` | JSON (list) | 문항별 결과. 예: `[{"card_id": "...", "correct": true}]` |

### 4.5 프로젝트

**projects** — 프로젝트·대외활동·공모전. CHECK `start_date <= end_date`(둘 다 있을 때).

| 컬럼 | 타입 | 의미 |
|---|---|---|
| `user_id` | → users (CASCADE) | |
| `kind` | enum `ProjectKind` | `TEAM_PROJECT` / `PERSONAL_PROJECT` / `EXTRACURRICULAR`(대외활동) / `CONTEST`(공모전) |
| `title` | VARCHAR(255) | |
| `template_key` | VARCHAR(64) | 사용한 템플릿(예: `team_project_v1`). 템플릿이 `sections`의 키 목록을 정한다 |
| `summary` | TEXT? | 한 줄 소개 |
| `role` | VARCHAR(255)? | 내 역할 |
| `start_date`, `end_date` | DATE? | |
| `status` | enum `ProjectStatus` | `PLANNED` / `IN_PROGRESS`(기본) / `COMPLETED` / `ARCHIVED`(대시보드에서 숨김) |
| `course_id` | → courses (CASCADE), 유일 | 11/26. 이 프로젝트의 과목(`kind = PROJECT`). 1:1 |
| `related_course_id` | → courses (SET NULL)? | 수업 프로젝트면 그 수업 과목(산출물 후보로 그 과목 제출 파일을 보인다). 프로젝트 과목은 고를 수 없다(API 400) |
| `sections` | JSON (list) | 템플릿 본문. 예: `[{"key": "goal", "title": "목표", "body": "..."}]` |
| `is_public` | BOOLEAN | 공개 프로필에 표시 여부(기본 false) |

**프로젝트 = 과목** (11/26 최재원 결정, 마이그레이션 `e6f7a8b9c0d1_project_courses.py`)

프로젝트(팀플·개인 프로젝트·대외활동·공모전)를 포트폴리오 탭 안에서만 다루지 않고 과목처럼 다룬다. 저장 방식은 `courses`에 '직접 만든 과목'으로 합치고, 포트폴리오 내용(템플릿 칸 `sections`, 역할, 기간, 상태, 링크, 공개 여부)은 `projects`가 그 과목을 가리키는 확장으로 남긴다. 고르지 않은 안: 프로젝트 표를 유지하고 분류·화면만 과목처럼 맞추기.

| 정한 것 | 이유 |
| --- | --- |
| 과목 종류 칸 `courses.kind`(LECTURE / PROJECT) | 파일·분류 기록·검색·일정이 모두 `course_id`로 과목을 가리킨다. 같은 표에 두면 이 경로를 그대로 쓰고, 수업 과목만 봐야 하는 곳(학기 타임라인, 학기별 과목 목록, 학점 표시)만 `kind`로 거른다 |
| 학교 안·밖 `courses.project_scope` | 사이드바·모아 보기에서 나눠 보이는 값이라 과목 행에 둔다. 기본값은 수업 과목을 연결했거나 팀 프로젝트면 `SCHOOL`, 그 밖에는 `EXTERNAL`(`app/domain/models/projects.py` `default_scope`). 화면에서 바꾼다 |
| `projects.course_id`(유일, NOT NULL, CASCADE) | 프로젝트 하나에 과목 하나. 과목을 지우면 프로젝트도 지운다. 프로젝트를 지우는 API는 과목도 함께 지운다(파일은 남고 과목 칸만 빈다) |
| 제목은 두 곳(`courses.name`, `projects.title`)에 두고 맞춘다 | 과목 화면·분류·검색은 `courses.name`을, 공개 프로필·포트폴리오는 `projects.title`을 읽는다. 한쪽만 두면 기존 공개 프로필 코드와 되돌리기가 복잡해진다. `projects.title`을 고치면 `before_flush`가 과목 이름을 고친다 |
| 기간·상태는 `projects`에만 | 과목 행의 `start_at`·`end_at`은 eClass 값 칸이라 비워 둔다. 분류기는 `projects.start_date`·`end_date`를 읽는다 |
| 학기에 묶지 않는다(`term_id` 없음) | 프로젝트는 학기를 넘나든다. 기간이 있으면 분류의 날짜 근거로만 쓴다 |
| 주차를 두지 않는다 | 프로젝트 과목에 넣는 파일은 주차가 비고(올리기·옮기기·날짜 칸 모두), 과목 화면은 주차 칸 없이 자료 목록만 그린다 |
| 어디서 만들든 과목이 생긴다 | `Project`를 ORM으로 넣으면 과목이 없을 때 `before_flush`가 만든다(API, 시연 데이터 `scripts/seed_demo.py`, 시험) |
| 동기화와 섞이지 않음 | 동기화는 `(user_id, source, external_id)`로 과목을 찾으므로 `manual`·id 없는 프로젝트 과목을 고르지 않는다. 홈의 '사라진 과목 거르기'(`visible_course`)는 `manual` 과목을 늘 보이므로 대상이 아니다. 'eClass 데이터 지우기'는 `canvas` 과목만 지운다 |

마이그레이션 동작
- 올리기: `courses.kind`(기존 행 `LECTURE`), `project_scope`, CHECK를 더하고, 기존 프로젝트마다(만든 순서로) 과목 행을 하나 만들어 `projects.course_id`를 채운 뒤 NOT NULL·유일·외래키를 건다. 학교 안·밖은 위 기본값 규칙.
- 파일 옮기기: 그 프로젝트의 파일(`files.project_id`)과 산출물(`project_files`) 가운데 **아직 과목이 없는 파일만** 그 프로젝트 과목으로 옮기고 주차를 비운다. 이미 수업 과목에 있는 파일(eClass 제출 파일, 수업 과목에 올린 자료)은 옮기지 않는다. 옮기면 그 수업 과목 화면과 과제 아래에서 사라지고, 제출 파일은 과제 연결과 어긋나기 때문이다. 이런 파일은 `project_files` 연결이 그대로 있어 프로젝트 화면의 산출물 칸에 보인다. 파일 하나가 여러 프로젝트의 산출물이면 먼저 만든 프로젝트로 옮긴다. (`files.project_id`는 지금 앱이 쓰지 않는 칸이라 운영 데이터에서는 대개 비어 있다.)
- 되돌리기: 프로젝트 과목을 가리키던 파일·일정·분류 기록·탐색 과제·연결 과목 칸을 비우고, 프로젝트 과목에 귀속된 AI 산출물은 그 프로젝트(`artifacts.project_id`)에 귀속시킨 뒤 과목 칸을 비운다(CHECK `course_or_project`). 그다음 프로젝트 과목 행과 새 칸을 지운다. 프로젝트 행·글·링크·산출물 연결은 남는다. 올린 뒤 프로젝트 과목에 넣은 파일은 '분류 안 된 파일'이 된다.
- 확인: `backend/tests/test_project_courses.py`의 마이그레이션 시험(SQLite 파일, 바로 앞 리비전에 합성 프로젝트 3개·파일 5개를 넣고 올리기·되돌리기), `test_models.py`의 모델 일치 검사. 내 PC SQLite 사본 세 개에서 올리기·되돌리기·다시 올리기와 `alembic check`(모델과 일치): 실제 데이터 사본(11/19, 프로젝트 0개), 화면 시험용 합성 DB(프로젝트 6개, 산출물 0개), 시연 합성 DB(프로젝트 2개, 산출물 3개). 두 합성 DB 모두 프로젝트마다 과목 행이 생겼고(6개, 2개), 시연 DB의 산출물 3개는 수업 과목의 eClass 제출 파일이라 옮겨지지 않았다(프로젝트 과목에 든 파일 0개). PostgreSQL에서는 아직 돌리지 않았다.

**project_links** — 외부 링크(GitHub, 노션, 발표 영상). 주소만 저장하고 크롤링하지 않습니다(인수인계 1절, 5.2).

| 컬럼 | 타입 | 의미 |
|---|---|---|
| `project_id` | → projects (CASCADE) | |
| `label` | VARCHAR(255) | 표시 이름 |
| `url` | VARCHAR(2048) | |
| `position` | INTEGER | 표시 순서 |

### 4.6 프로필

**profile_items** — 수상·자격증·어학 점수. CHECK `acquired_on <= expires_on`, `notify_days_before >= 0`.

| 컬럼 | 타입 | 의미 |
|---|---|---|
| `user_id` | → users (CASCADE) | |
| `kind` | enum `ProfileItemKind` | `AWARD` / `CERTIFICATION` / `LANGUAGE_SCORE` |
| `title` | VARCHAR(255) | 예: "정보처리기사", "TOEIC" |
| `issuer` | VARCHAR(255)? | 발급·주최 기관 |
| `acquired_on` | DATE? | 취득일 |
| `expires_on` | DATE? (인덱스) | 만료일. 없으면 NULL |
| `score` | VARCHAR(50)? | 점수·등급. "900", "IH"처럼 숫자가 아닐 수 있어 문자열 |
| `evidence_file_id` | → files (SET NULL)? | 증빙 파일(`origin=PROFILE_EVIDENCE`) |
| `photo_file_id` | → files (SET NULL)? | 11/19(5번 묶음, 결정 7). 수상 사진. 증빙과 같은 `origin=PROFILE_EVIDENCE`, 과목 없음이라 내 자료 목록·과목·검색·유사 파일 정리함·자동 분류에 나오지 않는다. 수상(`AWARD`)에만 붙고, 새로 등록하는 수상은 필수(`POST /api/profile-items`가 확인), 그 전부터 있던 수상은 비어 있어도 된다. 내 화면 갤러리에서만 보이고 공개 화면에는 나오지 않는다. 사진을 바꿔도 옛 사진 파일 행은 남는다. 마이그레이션 `c9d0e1f2a3b4` |
| `notify_days_before` | INTEGER? | 만료 며칠 전에 알릴지. NULL이면 알림 없음 |
| `expiry_notified_at` | TIMESTAMPTZ? | 만료 알림을 보낸 시각(중복 알림 방지). 만료일을 고치면 NULL로 되돌린다 |
| `is_public` | BOOLEAN | 공개 프로필 표시 여부 |

만료 알림 대상: `expires_on - notify_days_before일 <= 오늘` 이고 `expiry_notified_at IS NULL`. 날짜 빼기 문법이 DB마다 달라서, 후보(`expires_on`, `notify_days_before`가 있고 아직 알리지 않은 행)만 DB에서 고르고 마지막 비교는 파이썬에서 합니다(`test_profile_expiry_notification_rule` 참고).

**public_profiles** — 공개 프로필 링크(사용자당 하나). 무엇을 보일지는 각 항목의 `is_public`이 정합니다: `profile_items`(수상·자격증·어학), `projects`, `artifacts`(산출물). 과목·제출 파일은 아직 공개 대상이 아닙니다(9절 13번). 11/16 결정: 공개는 '공개'로 표시한 항목만(과목 이름·제출 파일은 공개하지 않음). 11/16 `public_name`(공개 이름, 비우면 가입 이름)·`affiliation`(학교·학과) 추가. 11/19 프로필 카드용 `desired_role`·`skill_tags` 추가. 카드를 처음 저장할 때 이 행이 없으면 꺼진 상태(`is_enabled=false`, 무작위 추천 주소)로 만든다.

**project_files** (11/16 추가) — 프로젝트의 '산출물'로 고른 파일. 유니크 `(project_id, file_id)`, 프로젝트·파일을 지우면 같이 지움. 공개 화면에는 나오지 않는다(`docs/portfolio.md`).

| 컬럼 | 타입 | 의미 |
|---|---|---|
| `user_id` | → users (CASCADE), 유니크 | |
| `slug` | VARCHAR(64), 유니크 | 공개 주소의 일부. 예: `/p/{slug}` |
| `is_enabled` | BOOLEAN | 공개 여부(기본 false) |
| `headline` | VARCHAR(255)? | 한 줄 소개. 공개 프로필 탭과 프로필 카드(11/19)가 같은 칸을 고친다 |
| `desired_role` | VARCHAR(100)? | 11/19(5번 묶음, 후보 22). 프로필 카드의 희망 직무. 공개 링크가 켜져 있으면 공개 화면 머리에도 보인다. 마이그레이션 `c9d0e1f2a3b4` |
| `skill_tags` | JSON 문자열 목록 (DB 기본값 `[]`) | 11/19(후보 22). 프로필 카드의 기술 태그. 20개까지, 하나에 30자까지, 대소문자를 무시하고 겹치지 않게 저장한다. 직접 넣거나 프로젝트 '사용 기술'(`projects.sections`의 `tech`)에서 모은 제안을 눌러 넣는다. 공개 링크가 켜져 있으면 공개 화면 머리에도 보인다. 마이그레이션 `c9d0e1f2a3b4` |

### 4.7 지표 로그

계산 방법은 6절에 있습니다. 로그 행에는 토큰·쿠키·비밀번호·LLM 프롬프트와 응답 원문을 넣지 않습니다.

**sync_runs (M1)** — LMS 동기화 1회 = 한 행. 인덱스 `(connection_id, started_at)`, `user_id`.

| 컬럼 | 타입 | 의미 |
|---|---|---|
| `user_id` | → users (SET NULL)? | 탈퇴해도 측정 기록은 사람 번호만 비워 남김(11/20, 전에는 CASCADE) |
| `connection_id` | → lms_connections (SET NULL)? | 연동을 지워도 측정 기록은 남김 |
| `started_at` | TIMESTAMPTZ | 시작(기본 현재) |
| `finished_at` | TIMESTAMPTZ? | 종료 |
| `status` | enum `SyncStatus` | `RUNNING` / `SUCCEEDED` / `PARTIAL`(일부 과목 실패) / `FAILED` |
| `term_count`, `course_count`, `assignment_count`, `submission_count`, `module_count`, `file_count` | INTEGER (기본 0) | 이번 동기화에서 LMS로부터 받아 저장한 개수. `file_count`는 제출 첨부 메타데이터 수 |
| `errors` | JSON (list) | 예: `[{"stage": "assignments", "course_external_id": "123", "error": "LmsPermissionError"}]` |
| `details` | JSON (dict) | 과목별 개수(시스템). 형식: `{"courses": [{"external_id": "123", "name": "...", "assignment_count": 5}]}` |
| `verified_course_count`, `verified_assignment_count` | INTEGER? | **사람이 eClass 화면에서 직접 센 값** |
| `verified_details` | JSON? | 과목별로 사람이 센 값. 형식: `{"courses": [{"external_id": "123", "assignment_count": 5}]}` |
| `verified_at` | TIMESTAMPTZ? | 센 시각 |
| `verification_note` | VARCHAR(500)? | 누가·어떻게 셌는지(실명 대신 역할로) |

**classification_events (M2)** — 파일 하나에 대한 분류 제안 1회 = 한 행. CHECK `0 <= confidence <= 1`.
11/20 6번 묶음: 판단 창의 'AI로 과목 찾기' 제안은 같은 파일에 `method=ai` 행을 하나 더 남긴다(확신 없음). 그 제안을 정하면 AI 행과 그 앞의 규칙 행을 같은 확정값으로 함께 확정하고, M2(규칙 분류 수정률)는 `method=ai` 행을 빼고 센다(`docs/classification.md` "AI 단계"). 값 추가뿐이라 마이그레이션은 없다(VARCHAR).

| 컬럼 | 타입 | 의미 |
|---|---|---|
| `user_id` | → users (SET NULL)? | 탈퇴해도 측정 기록은 사람 번호만 비워 남김(11/20, 전에는 CASCADE) |
| `file_id` | → files (SET NULL)? | 파일을 지워도 측정 기록은 남김 |
| `suggested_course_id` | → courses (SET NULL)? | 시스템이 제안한 과목 |
| `suggested_week` | INTEGER? | 제안한 주차(시점) |
| `method` | enum `ClassificationMethod` | `rule`(파일명·날짜 규칙) / `ai` |
| `confidence` | FLOAT? | 0~1 |
| `final_course_id` | → courses (SET NULL)? | 사용자가 최종 확정한 과목 = 정답 |
| `final_week` | INTEGER? | 확정한 주차 |
| `accepted` | BOOLEAN? | 제안을 고치지 않고 수락했는가 |
| `experiment_tag` | VARCHAR(64)? (인덱스) | 측정 실험 구분. 예: `m2-2026-11` |
| `decided_at` | TIMESTAMPTZ? | 확정 시각. NULL이면 아직 미확정 |

**search_events (M3)** — 검색 1회 = 한 행. 인덱스 `(user_id, started_at)`, `session_key`, `experiment_tag`.

| 컬럼 | 타입 | 의미 |
|---|---|---|
| `user_id` | → users (SET NULL)? | 탈퇴하면 사람 번호를 비워 남김(11/20, 전에는 CASCADE로 행째 지움). 검색어는 개인 정보라 탈퇴 함수(`account.py` `_strip_search_events`)가 `query`를 빈 글자로 바꾸고, `filters`는 실험 키(`EXPERIMENT_FILTER_KEYS`: `task`·`position`·`cohort`·`outcome`·`observed`·`batch`)만 남긴다. 실험 태그가 있는 행에만 `cohort`가 없으면 지금 `users.cohort`를 적고, `m3-task` 행에는 사람 수를 세는 익명 키 `anon`(탈퇴마다 새로 뽑는 무작위 16진수 16자리)을 적는다. 평소 검색(태그 없음) 행은 고른 조건이 지워져 보통 빈 값이 된다(`docs/privacy.md` 5절) |
| `session_key` | VARCHAR(64)? | 같은 과제(찾기 시도) 안에서 검색어를 여러 번 바꾼 경우 묶는 키(프론트가 생성) |
| `query` | VARCHAR(500) | 검색어 |
| `filters` | JSON (dict) | 학기·과목 필터 등. 탐색 실험 행에는 실험 키(`task`·`position`·`cohort`·`outcome`·`observed`·`batch`, 탈퇴 뒤 `anon`) |
| `result_count` | INTEGER | 결과 개수 |
| `clicked_kind`, `clicked_id` | enum `SearchResultKind`?, UUID? | 클릭한 결과(여러 테이블을 가리키므로 FK 없음) |
| `clicked_rank` | INTEGER? | 결과 목록에서 몇 번째였는지(1부터) |
| `target_kind`, `target_id` | enum?, UUID? | 실험 과제에서 "찾아야 하는 자료". 클릭과 같으면 성공 |
| `started_at` | TIMESTAMPTZ | 검색 시작 |
| `ended_at` | TIMESTAMPTZ? | 클릭 또는 포기 시각 |
| `elapsed_ms` | INTEGER? | 소요 시간(밀리초) |
| `success` | BOOLEAN? | 성공 여부 |
| `experiment_tag` | VARCHAR(64)? | 예: `m3-task`(다모아 실험 과제, 11/20), `m3-gdrive`(구글 드라이브 비교값, 관찰자가 직접 입력) |

**search_tasks** (11/20 추가, 6번 묶음 후보 4): 파일럿 '자료 찾기 실험'의 참가자 과제. 과제 하나 = 한 행(`user_id` CASCADE, `batch_id`, `position`, 찾을 파일 `file_id` SET NULL, 힌트로 보인 `course_id` SET NULL·`week_no`, 본문 속 구절 `hint` VARCHAR(200), 상태 `status` enum `SearchTaskStatus` waiting/active/found/gave_up/timeout/cancelled, `session_key`, 지표 시작 행 `search_event_id` → search_events SET NULL, `started_at`·`deadline_at`·`ended_at`). 인덱스 `(user_id, status)`, `batch_id`. 마이그레이션 `d4e5f6a7b8c9`. 지표는 이 표가 아니라 `search_events`(`m3-task`)에 남는다(`docs/search.md` '자료 찾기 실험').

**ai_usage_logs (M4)** — LLM 호출마다(실패 포함) 한 행. CHECK 토큰·비용 0 이상. 인덱스 `(user_id, created_at)`, `feature`.

| 컬럼 | 타입 | 의미 |
|---|---|---|
| `user_id` | → users (SET NULL)? | 탈퇴해도 전체 비용 합계는 남김 |
| `feature` | VARCHAR(64) | 어떤 기능이 불렀는지. 예: `vocab_quiz`, `classify_file` |
| `provider`, `model` | VARCHAR(32), VARCHAR(128) | 제공사·모델 이름 |
| `input_tokens`, `output_tokens` | INTEGER | 토큰 수 |
| `cost_usd` | NUMERIC(12,6) | **호출 시점 단가로 계산한 비용**(나중에 단가가 바뀌어도 기록은 그대로) |
| `latency_ms` | INTEGER? | 응답 시간 |
| `success` | BOOLEAN | 성공 여부 |
| `error` | VARCHAR(500)? | 오류 종류만(키·프롬프트 금지) |
| `request_id` | VARCHAR(128)? | 제공사 요청 id(청구 내역 대조용) |

**event_logs** — 일반 사용 로그(화면·기능 사용). 인덱스 `(name, created_at)`, `user_id`.

| 컬럼 | 타입 | 의미 |
|---|---|---|
| `user_id` | → users (SET NULL)? | |
| `name` | VARCHAR(100) | 예: `artifact.created`, `course.opened` |
| `props` | JSON (dict) | 부가 정보. 개인정보·비밀값 금지 |

11/20부터 쓰는 이름(계정 관리, `docs/privacy.md`): `privacy.agreed`(개인정보 안내 동의, props `version`), `auth.password_changed`,
`auth.password_reset`(재설정 코드로 바꿈), `auth.reset_code_issued`(관리자가 코드를 발급. `user_id`도 이메일도 넣지 않음, props `hours`),
`account.eclass_data_deleted`(eClass 데이터만 지움, props `courses`·`files`), `account.deleted`(탈퇴. `user_id` NULL, props `cohort`·`files`).

11/19부터 쓰는 이름: `blob.token_issued`(Blob 업로드 토큰 발급 한 번. 사용자별 시간당 발급 상한을 센다, 4.3절. 11/20부터 props `max_bytes`(토큰이 올릴 수 있는
최대 바이트 수)와, 고유 경로 꼴이면 `path_hash`(경로 SHA-256 앞 16자. 경로·파일 이름은 남기지 않음, 경로에 무작위 부분이 있어 되돌릴 수 없음).
아직 등록되지 않은 양을 셀 때 쓴다).

11/20부터 쓰는 이름(6번 묶음, 후보 21, `docs/feedback.md`): `price.shown`(요금 안내 시안을 봄, props `where`, 같은 자리는 하루 한 번), `price.response`(props `plan`·`answer`·`where`만). 결제는 없다.

**feedback** (11/20 추가, 6번 묶음 후보 19): 앱 안 의견. `user_id`(→ users, SET NULL), 보낸 때 복사한 `cohort`, `kind`(inconvenience/bug/suggestion), `body`(2000자), `path`(질의 문자열 없는 화면 경로), `browser`(이름·판), `status`(new/seen), `seen_at`, `created_at`. 인덱스 `(user_id, created_at)`, `created_at`. 마이그레이션 `d3e4f5a6b7c8`. 자세한 것은 `docs/feedback.md`.

11/16부터 쓰는 이름: `reuse.open`(지난 학기 과목·파일을 엶. 자료 재사용률의 바탕, `docs/timeline.md`), `portfolio.project_created`·`portfolio.profile_item_created`·`portfolio.public_enabled`·`portfolio.public_view`(`docs/portfolio.md`). `portfolio.public_view`는 방문자가 연 것이라 `user_id`가 NULL이다(M4 활동 사용자에 세지 않음).

11/16 자료 재사용률(`docs/metrics.md`): `reuse.open`에 자료 번호 `ref_id`를 더하고, `reuse.artifact_open`(AI 결과물을 만든 다음 날 이후 다시 엶), `reuse.quiz_retry`(같은 결과물 두 번째 이상 채점), `reuse.portfolio_import`(과목 파일을 프로젝트에 넣음), `app.active`(로그인한 사용자의 그날 첫 요청, 하루 한 번), `privacy.analytics_consent`(사용 통계 동의·철회)를 쓴다. `users`에는 `analytics_consent`(NULL = 아직 묻지 않음)와 `analytics_consent_at`이 있다(마이그레이션 `f6a7b8c9d0e1`).

### 4.8 사람 검증(11/20, 마이그레이션 `d5e6f7a8b9c0`)

팀원이 '검증' 화면에서 표시·채점한 기록(`docs/verification.md`). 지표용이라 사람·파일·산출물이 지워져도 번호만 비우고(SET NULL) 행은 남긴다. 열거형은 `app/domain/models/verification.py`.

| 테이블 | 컬럼 | 의미 |
|---|---|---|
| `similar_labels` | `user_id`(→ users, SET NULL), `file_a_id`·`file_b_id`(→ files, SET NULL, 문자열 순서로 작은 쪽이 a) | 표시한 팀원과 두 파일. (user_id, file_a_id, file_b_id) 유니크 |
| | `label` | same(같은 내용) / version(판만 다름) / different(다름) |
| | `system`, `system_kind`, `system_score`, `same_course` | 표시한 때 시스템이 찾은 쌍인지와 종류·점수, 같은 과목인지 |
| | `system_pool`, `other_pool` | 표시한 때 그 사람의 시스템 쌍 수, 시스템이 찾지 않은 같은 과목 쌍 수(어림 재현율용) |
| `ai_item_grades` | `user_id`(→ users, SET NULL), `artifact_id`(→ artifacts, SET NULL), `tool`, `item_key` | 채점한 팀원, 산출물, 도구, 처음 결과의 항목 키. (artifact_id, item_key) 유니크 |
| | `grade`, `grounded` | correct / partial / wrong, 그때의 1층 근거 확인 결과(지금 규칙으로 확인한 것만) |
| | `judge_grade`, `judge_model`, `judged_at` | `scripts/judge_ai_quality.py`의 Claude 채점 |

## 5. Canvas 응답 → 공통 모델

인수인계 4.2에서 실제로 응답을 확인한 엔드포인트 기준입니다. 가운데 열은 어댑터가 돌려주는 LMS 중립 DTO(`app/integrations/lms/base.py`)이고, 동기화 서비스(`app/domain/services/`)가 DTO를 이 표대로 공통 모델에 넣습니다. "(문서 기준)"은 인수인계에 적히지 않았고 Canvas API 문서만 보고 적은 필드라 실측 확인이 필요합니다.

| Canvas 응답 필드 | DTO | 공통 모델 | 비고 |
|---|---|---|---|
| `GET /api/v1/users/self` → `id` | `LmsUser.external_id` | `lms_connections.external_user_id` | |
| `/users/self` → `name` | `LmsUser.name` | (저장 안 함) | 실명은 저장하지 않는다. `users.display_name`은 사용자가 정한다 |
| `GET /api/v1/courses?include[]=term` → `term.id` | `LmsTerm.external_id` | `terms.external_id` (`source=canvas`) | |
| `term.name` ("2025년 2학기") | `LmsTerm.name` | `terms.name` + `parse_term_name` → `year`, `season`, `sort_key` | "기본 학기"·"Default Term"은 `OTHER`, 맨 뒤 정렬 |
| `term.start_at`, `term.end_at` (문서 기준) | `LmsTerm.start_at/end_at` | `terms.start_at/end_at` | |
| `courses[].id` | `LmsCourse.external_id` | `courses.external_id` | |
| `courses[].name` ("이산수학 01분반") | `LmsCourse.name` | `courses.name` + `split_section` → `courses.section` | 원문은 그대로 두고 분반만 따로 저장 |
| `courses[].course_code` | `LmsCourse.course_code` | `courses.course_code` | |
| `courses[].start_at`, `end_at` | `LmsCourse.start_at/end_at` | `courses.start_at/end_at` | |
| `courses[].workflow_state` | `LmsCourse.state` | `courses.lms_state` | 원문 그대로 |
| (과목 화면 주소) | `LmsCourse.html_url` | `courses.html_url` | |
| `GET /courses/:id/assignments?include[]=submission` → `id`, `name`, `description` | `LmsAssignment.external_id/title/description` | `assignments.external_id/title/description` | |
| `due_at` | `LmsAssignment.due_at` | `assignments.due_at` | UTC로 저장 |
| `points_possible` (문서 기준) | `LmsAssignment.points_possible` | `assignments.points_possible` | |
| `submission_types` | `LmsAssignment.submission_types` | `assignments.submission_types` | 원문 목록 |
| `html_url` (문서 기준) | `LmsAssignment.html_url` | `assignments.html_url` | |
| `unlock_at`, `lock_at`, `published` (문서 기준) | `LmsAssignment.*` | (저장 안 함) | 필요해지면 컬럼 추가 |
| `submission.id` | `LmsSubmission.external_id` | `submissions.external_id` | |
| `submission.workflow_state` (submitted/graded 등) | `LmsSubmission.state` (정규화) | `submissions.state` | unsubmitted→`UNSUBMITTED`, submitted→`SUBMITTED`, graded→`GRADED`, pending_review→`PENDING_REVIEW`, 그 밖→`OTHER` |
| `submission.submitted_at` | `LmsSubmission.submitted_at` | `submissions.submitted_at` | |
| `submission.graded_at`, `score`, `grade`, `late`, `missing` (문서 기준) | `LmsSubmission.*` | `submissions.*` 같은 이름 | `excused`, `attempt`는 저장 안 함 |
| `submission.attachments[].id` (문서 기준) | `LmsAttachment.external_id` | `files.external_id` (`source=canvas`, `origin=LMS_SUBMISSION`) | 과제의 과목·학기를 `files.course_id/term_id`에 함께 기록 |
| `attachments[].display_name` | `LmsAttachment.filename` | `files.filename` | |
| `attachments[].content-type` | `LmsAttachment.content_type` | `files.content_type` | Canvas 원문 키는 하이픈 표기(`content-type`)로 알려져 있음(문서 기준) |
| `attachments[].size` (문서 기준) | `LmsAttachment.size_bytes` | `files.size_bytes` | |
| `attachments[].url` (다운로드 URL, `verifier` 포함) | `LmsAttachment.download_url` | **저장 안 함** | 받으면 `storage_key`·`sha256`만 기록. 제출물과는 `submission_files`로 연결 |
| `GET /courses/:id/modules?include[]=items` → `id`, `name`, `position` | `LmsModule.*` | `course_modules.external_id/name/position` + `parse_week_no(name)` → `week_no` | 예: "lecture notes" → `week_no=NULL`. Canvas는 주차 힌트(`LmsModule.week_no`)를 주지 않는다 |
| `items[].id`, `title`, `position` | `LmsModuleItem.*` | `module_items.external_id/title/position` + `parse_week_no(title)` → `week_no` | 예: "week3" → 3 |
| `items[].type` (ExternalTool 등) | `LmsModuleItem.kind` (정규화) | `module_items.kind` | File→`FILE`, Page→`PAGE`, Assignment→`ASSIGNMENT`, Quiz→`QUIZ`, Discussion→`DISCUSSION`, ExternalTool→`EXTERNAL_TOOL`, ExternalUrl→`EXTERNAL_URL`, SubHeader→`SUBHEADER`, 그 밖→`OTHER` |
| `items[].external_url` (LearningX 주소) | `LmsModuleItem.external_url` | `module_items.external_url` | 서명 없는 주소. 실물(강의자료)은 401이라 받을 수 없음(인수인계 4.3) |
| `items[].html_url`, `content_id` (문서 기준) | `LmsModuleItem.html_url/content_external_id` | `module_items.html_url/content_external_id` | |
| `GET /courses/:id/folders` | (사용 안 함) | (저장 안 함) | "course files" 폴더 하나뿐이고 파일 목록은 401 |
| `GET /users/self/todo` | `LmsTodoItem` | (별도 저장 안 함) | "이번 주 마감"은 `assignments.due_at` + `submissions.state`로 계산. todo 응답은 동기화 결과 대조용 |
| `GET /courses/:id/files` | `list_course_files` → `LmsNotSupportedError` | — | 학생 권한 401(인수인계 4.3). 강의자료는 사용자 업로드(`files.origin=USER_UPLOAD`)로 대체 |
| `GET /calendar_events?type=event&context_codes[]=course_:id` → `id`, `title`, `start_at`, `end_at`, `all_day`, `html_url`, `context_code` (문서 기준, 11/19) | `LmsCalendarEvent` | `calendar_events` (`kind=lms_event`, `external_id="event:<id>"`) | 이번 학기 과목·이번 학기 기간만. `description`·장소는 저장 안 함. eClass가 학생 토큰에 주는지 미확인 |
| `GET /announcements?context_codes[]=course_:id` → `id`, `title`, `posted_at`, `html_url`, `context_code` (문서 기준, 11/19) | `LmsAnnouncement` | `calendar_events` (`kind=lms_announcement`, `external_id="announcement:<id>"`, `start_at=posted_at`) | 본문(`message`)은 저장 안 함. eClass 미확인 |

동기화 시 주의:
- 같은 행을 찾는 키: 학기·과목은 `(user_id, source, external_id)`, 주차·과제는 `(course_id, source, external_id)`, 제출물은 `(assignment_id, user_id)`, 첨부 파일은 `(user_id, source, external_id)`.
- 모듈 항목은 **과목 범위**에서 `(source, external_id)`로 찾는다(`course_modules`를 조인해 같은 과목 안에서). Canvas 모듈 항목 id는 과목 안에서 유일하고, 교수가 항목을 다른 모듈(주차)로 옮겨도 id가 그대로이기 때문이다. 찾으면 `module_id`를 새 모듈로 옮긴다(같은 항목이 두 주차에 생기지 않음). DB 유니크 제약은 그대로 `(module_id, source, external_id)`다.
- Canvas id는 숫자지만 `external_id`는 문자열로 저장한다(Moodle 등 다른 LMS의 id 형식과 맞추기 위해).
- DTO의 `raw`(원본 JSON)는 다운로드 URL·개인정보가 들어 있을 수 있어 DB·로그에 저장하지 않는다.

## 6. 지표별 기록 위치 (M1~M4)

목표 숫자는 아직 정하지 않았습니다(인수인계 7절). 아래는 "무엇을 언제 기록하고, 어떻게 계산하는가"입니다. 계산식은 `backend/tests/test_models.py`의 `test_m1_*`~`test_m4_*`에서 합성 데이터로 검증했습니다.

| 지표 | 기록 테이블·컬럼 | 언제 기록하나 | 계산 방법 |
|---|---|---|---|
| **M1 동기화 정확도** | `sync_runs`: `course_count`, `assignment_count`, `details` / `verified_course_count`, `verified_assignment_count`, `verified_details`, `verified_at`, `verification_note` | 동기화 시작 시 `status=RUNNING` 행 생성 → 끝나면 개수·`details`·`errors`·`status`·`finished_at` 기록(동기화 서비스). 측정할 때 사람이 eClass 화면에서 과목 수와 과목별 과제 수를 세어 `verified_*`에 입력 | (가) 개수 일치율 = `min(동기화 개수, 실제 개수) / max(동기화 개수, 실제 개수)`를 과목·과제 각각. (나) 과목별 일치율 = `verified_details`에 있는 과목 중 `details`의 과제 수가 정확히 같은 과목의 비율. (나)가 더 엄격하다 |
| **M2 자동 분류 정확도** | `classification_events`: `suggested_course_id`, `suggested_week`, `method`, `confidence` / `final_course_id`, `final_week`, `accepted`, `decided_at`, `experiment_tag` | 파일을 올려 분류를 제안할 때 행 생성 → 사용자가 확정(수락·수정)하면 `final_*`·`accepted`·`decided_at`을 채우고 `files.course_id/week_no`도 갱신(과목을 정하면 `files.term_id`도 그 과목의 학기로) | 분모 = `decided_at IS NOT NULL`인 행(실험이면 `experiment_tag`로 거름). 과목 정확도 = `final_course_id = suggested_course_id` 비율. **과목+시점 정확도** = 과목 일치 그리고 `final_week IS NOT DISTINCT FROM suggested_week`(주차가 둘 다 없음도 일치로 봄. SQLAlchemy `is_not_distinct_from` — PostgreSQL `IS NOT DISTINCT FROM`, SQLite `IS`) 비율 |
| **M3 검색 성공률·소요 시간** | `search_events`: `query`, `result_count`, `clicked_*`, `target_*`, `started_at`, `ended_at`, `elapsed_ms`, `success`, `session_key`, `experiment_tag` | 검색 실행 시 행 생성 → 결과를 클릭하면 `clicked_*`·`ended_at`·`elapsed_ms`·`success`, 포기하면 `success=false`. 실험 과제는 `target_*`를 미리 채워 `clicked`와 같을 때만 성공. 구글 드라이브 비교값은 관찰자가 잰 시간을 `experiment_tag='m3-gdrive'`로 직접 입력 | 성공률 = `experiment_tag`별, 찾기 시도(`session_key`) 단위로 그 안에 `success=true`인 행이 하나라도 있는 비율(묶음이 없으면 행 단위). 11/16 검색 검토: 행 단위로 세면 종류 탭을 바꾸거나 검색어를 고쳐 다시 찾을 때 생기는 중간 행이 실패로 쌓여 성공률이 낮게 나온다. 소요 시간 = 과제 단위(`session_key`별 `max(ended_at) - min(started_at)`, 묶음이 없으면 `elapsed_ms`)의 중앙값·평균. 중앙값은 SQLite에 함수가 없어 파이썬에서 계산 |
| **M4 사용자 1인당 월 비용** | `ai_usage_logs`: `user_id`, `feature`, `provider`, `model`, `input_tokens`, `output_tokens`, `cost_usd`, `created_at` / `files.size_bytes`, `files.storage_key` | **AI 호출마다**(실패 포함): `app/integrations/llm/`이 토큰·지연·성공 여부를 측정해 돌려주고 `app/domain/services/`가 `cost_usd`(= 입력 토큰 × 입력 단가 + 출력 토큰 × 출력 단가, 호출 시점 단가)와 함께 저장. 저장 용량은 파일을 저장할 때 `size_bytes` 기록 | 사용자 u의 월 m 비용 = `Σ cost_usd`(u, m) + (`Σ size_bytes` where `storage_key IS NOT NULL`) / 10⁹ × GB-월 단가. 실물이 없는 LMS 첨부 메타데이터는 용량에서 제외. 1인당 평균 = 그 달 총비용 / 그 달 활동 사용자 수(`event_logs` 또는 `ai_usage_logs`에 기록이 있는 사용자). 기능별 비용은 `feature`로 묶는다 |

공통 주의:
- 실험 측정과 평소 사용을 섞지 않도록 `experiment_tag`를 쓴다(M2, M3).
- 시각은 모두 UTC로 저장되므로 "월" 경계를 KST로 자를지 UTC로 자를지 측정 전에 정한다(테스트는 UTC).
- M4 단가(LLM 토큰 단가, 저장소 GB-월 단가)는 DB에 없다. 측정 보고서에 그 시점의 단가와 출처를 함께 적는다.

## 7. 저장소 공통 스펙 4절 대비 바꾼 점

테이블 이름은 스펙 4절 그대로입니다. 컬럼은 아래만 다릅니다.

| 테이블 | 바꾼 점 | 이유 |
|---|---|---|
| `lms_connections` | `last_error` 추가, 유니크 `(user_id, provider, base_url)` | 연동 오류 표시, 같은 LMS 중복 연동 방지 |
| `courses` | `html_url` 추가 | "eClass에서 열기" 링크 |
| `course_modules`, `module_items` | `source`, `external_id` 추가. 항목에 `position`, `week_no`, `content_external_id` 추가 | 재동기화 시 중복 방지, "lecture notes" 안 week1~week14처럼 항목 제목에 주차가 있는 경우 |
| `submissions` | 유니크 `(assignment_id, user_id)` 추가 | 과제당 내 제출물 한 행 |
| `files` | `source`를 NULL 불가(기본 `manual`)로 | 모든 행의 출처가 분명해야 유니크 키가 동작 |
| `artifacts` | `user_id` 추가, `course_id`/`project_id`는 ON DELETE CASCADE, `is_public` 추가(두 번째 마이그레이션) | 소유자 조회·권한 확인. CHECK(둘 중 하나 이상) 때문에 SET NULL을 쓸 수 없음. 산출물을 공개 프로필(포트폴리오)에 보이기 위해(인수인계 5.3, C안) |
| `quiz_attempts` | `details`(문항별 결과) 추가 | 틀린 단어 다시 풀기 등 |
| `profile_items` | `user_id`(스펙에 빠져 있었음), `expiry_notified_at` 추가, `score`는 문자열 | 만료 알림 중복 방지, "IH" 같은 등급 |
| `course_relations` | 유니크·CHECK(자기 자신 금지) 추가 | |
| `sync_runs` | `user_id` 추가, 개수 컬럼 이름을 `*_count`로(`term_count`, `file_count` 추가), `details`·`verified_details`·`verified_at`·`verification_note` 추가, `connection_id`는 SET NULL | 과목별 M1 계산, 연동을 지워도 측정 기록 유지 |
| `classification_events` | `user_id`, `experiment_tag` 추가, `file_id`는 NULL 허용 + SET NULL | 파일을 지워도 M2 기록 유지 |
| `search_events` | `session_key`, `filters`, `clicked_rank`, `target_kind`, `target_id` 추가 | 과제 단위 소요 시간, 실험 과제의 성공 판정 |
| `ai_usage_logs` | `request_id` 추가, `user_id`는 SET NULL | 청구 내역 대조, 탈퇴 후에도 총비용 유지 |
| 열거형 값 | `QuizMethod`·`ClassificationMethod`·`RelationSource`는 소문자(`rule`, `ai`, `manual`) — 스펙 표기 그대로. `ProjectStatus` 값은 `PLANNED/IN_PROGRESS/COMPLETED/ARCHIVED`, `SyncStatus`는 `RUNNING/SUCCEEDED/PARTIAL/FAILED`로 정함 | 스펙에 값이 없던 것 |

## 8. 사용법

```python
from app.domain.models import Course, Term, Source, Season
from app.domain.normalize import parse_term_name, split_section, parse_week_no

parsed = parse_term_name("2026년 하계계절학기")  # year=2026, season=SUMMER, sort_key=20262
base, section = split_section("캡스톤디자인(1) 07분반")  # ("캡스톤디자인(1)", "07분반")
parse_week_no("Week 03")  # 3
```

- 시각은 `datetime.now(timezone.utc)` 또는 `app.domain.models.utcnow()`. `datetime.utcnow()`(timezone 없음)는 저장 시 오류.
- JSON 컬럼은 최상위 수정(`artifact.content["nodes"] = ...`, `assignment.submission_types.append(...)`)만 자동 감지한다. 안쪽 객체를 고쳤으면 새 dict/list를 다시 대입한다.
- 학기 목록: `select(Term).where(Term.user_id == uid).order_by(Term.sort_key, Term.name)` → 오래된 학기부터, 해석 못 한 학기는 맨 뒤. 최근 학기부터 보려면 `order_by(Term.year.is_(None), Term.sort_key.desc())`.

마이그레이션 (backend 폴더에서):

```bash
.venv/Scripts/python.exe -m alembic upgrade head      # 테이블 만들기
.venv/Scripts/python.exe -m alembic downgrade base    # 전부 지우기
# 모델을 고친 뒤
.venv/Scripts/python.exe -m alembic revision --autogenerate -m "무엇을 바꿨는지"
```

- 자동 생성된 파일은 반드시 읽고 고친다. 현재 `alembic/env.py`에는 `UTCDateTime`을 DB 타입으로 바꿔 적는 설정이 없어서, 시각 컬럼이 `app.domain.models.base.UTCDateTime(timezone=True)`로 찍힌다(import가 없어 실행 시 오류). `sa.DateTime(timezone=True)`로 바꿔 적을 것.
- `tests/test_models.py::test_alembic_migration_matches_models`가 "마이그레이션을 끝까지 적용한 DB = 현재 모델"인지 검사한다. 모델만 고치고 마이그레이션을 안 만들면 이 테스트가 실패한다.

## 9. 열린 질문

1. **여러 학교(LMS 인스턴스) 연동**: 유니크 키가 `(user_id, source, external_id)`라서, 한 사용자가 서로 다른 Canvas 두 곳을 연동하면 id가 겹칠 수 있다. 이번 학기는 중앙대 한 곳이라 문제없지만, 다른 학교를 붙일 때는 키에 `connection_id`를 넣거나 `source`를 학교 단위로 나눠야 한다. 12/6 성균관대를 붙이면서 키는 그대로 두고, 한 사용자는 한 학교만 연결하며 eClass 데이터가 없을 때만 학교를 바꾸게 했다(lms-adapter.md).
2. **"기본 학기"(기타 6과목)**: 학기명으로는 연도를 알 수 없어 맨 뒤로 보낸다. 과목의 `start_at`으로 학기를 추정할지는 동기화 서비스에서 정할 일이다. 어댑터 DTO의 `LmsTerm.is_default`는 지금 저장하지 않는다.
3. **`is_credit`(학점 과목 여부)**: Canvas 응답만으로 판단할 근거를 확인하지 못했다. 11/16 결정: 과목 이름·코드의 "NN분반" 규칙으로 화면이 판단하고(실제 데이터에서 46개와 16개로 나뉨), 사용자가 고친 값만 이 칸에 저장한다.
4. **M1 실제 값 입력 방법**: `verified_*`를 누가 어떤 화면(관리 API, 스크립트)으로 입력할지 정해지지 않았다. 또 개수 일치는 내용(마감일 등)의 정확도까지 보장하지 않는다. 필요하면 과제 몇 개의 마감일을 화면과 대조한 결과를 `verification_note`에 적는다.
5. **M2 정답 기준**: 지금은 "사용자가 확정한 값 = 정답"이다. 사용자가 확인 없이 수락만 누르면 정확도가 부풀려진다. 측정 실험에서는 파일별 정답표를 미리 만들어 `final_*`에 정답을 넣는 방식을 권한다.
6. **M4 단가**: LLM 제공사·모델이 미정이고(`LLM_PROVIDER=none`), 저장소도 로컬 디스크다. 단가표를 코드 어디에 둘지는 LLM 연동 담당이 정한다.
7. **같은 파일 중복**: 같은 파일을 여러 과제에 냈으면 Canvas 첨부 id가 달라 `files` 행이 여러 개 생긴다. 저장 용량을 `sha256` 기준으로 한 번만 셀지 정해야 한다.
8. **산출물 삭제 범위**: 과목과 프로젝트 둘 다에 연결된 산출물도 과목을 지우면 함께 지워진다(CASCADE). 과목 삭제 기능을 만들 때 경고를 띄울지 정한다.
9. **SQLite의 금액 정밀도**: `NUMERIC(12,6)`은 PostgreSQL에서는 정확하지만 SQLite에서는 실수로 저장돼 아주 작은 반올림 오차가 생길 수 있다. M4 보고는 PostgreSQL 기준으로 한다.
10. **한국어 검색**: 아직 전문 검색 인덱스가 없다(M3). 처음에는 `LIKE`로 시작하고, 느리면 PostgreSQL 확장(pg_trgm 등)을 검토한다. 확장을 쓰게 되면 라이선스를 LICENSES.md에 기록한다.
11. **사용자·로그인 모델**: 로그인 방식이 정해지면 `users`에 컬럼이 추가된다. 정식 LMS 연동(OAuth2)을 쓰게 되면 토큰 암호화 저장 테이블을 따로 설계해야 한다.
12. **산출물 도구 추가**: "그 외 1~2개 추가 검토 중"(인수인계 5.4)인 도구는 `ArtifactKind`에 값을 추가하면 된다(DB 변경 없음). 본문 형식은 `content`의 `version`으로 구분한다.
13. **공개 프로필에 과목·제출 파일도 보일지**: 지금 공개할 수 있는 것은 `profile_items`·`projects`·`artifacts`(`is_public`)뿐이다. 과목 목록이나 과제 제출 파일까지 포트폴리오에 넣을지는 C안을 고를 때 팀이 정한다. 넣는다면 `courses`(또는 고른 `files`)에 `is_public`(기본 false)을 마이그레이션으로 추가한다. 제출 파일에는 교수 자료·성적·다른 학생 이름이 섞일 수 있어 기본 비공개가 맞다.
14. **프로젝트 산출물 파일을 프로젝트 과목으로 옮길지(11/26)**: 마이그레이션은 과목이 없는 파일만 옮겼다(위 4.5). 다른 선택지는 (가) 산출물 파일을 모두 프로젝트 과목으로 옮기기(수업 과목 화면·과제 아래에서 빠짐), (나) 파일 하나가 여러 과목에 속하게 하는 연결 표를 새로 두기. 되돌리기 쉬운 지금 방식으로 두었고, 바꾸려면 최재원이 정한다.
15. **보관한 프로젝트를 자동 분류 후보에서 뺄지(11/26)**: 지금은 뺀다(과목 화면에 직접 놓기는 됨). 수업 과목은 지난 학기도 후보에 남는 것과 다르다.

## 10. 동기화와 지표 기록

동기화·지표 기록 담당이 덧붙인 절입니다. 위 1~9절의 모델을 실제로 채우는 코드를 설명합니다.

| 하는 일 | 코드 | 테스트 |
|---|---|---|
| LMS 동기화 + M1 기록(`sync_runs`) | `app/domain/services/lms_sync.py`의 `sync(session, user, connection, adapter)` | `tests/test_lms_sync.py` |
| M2 분류·M3 검색·일반 로그 기록 | `app/domain/services/metrics.py` | `tests/test_metrics_service.py` |
| M4 AI 호출 기록(`ai_usage_logs`) | `app/domain/services/ai_usage.py`의 `call_llm(...)` | `tests/test_ai_usage.py` |
| LLM 인터페이스·단가표·가짜 클라이언트 | `app/integrations/llm/base.py`, `usage.py`, `fake.py` (DB 없음) | 〃 |
| 경계 규칙(domain → httpx·구체 어댑터 금지, LLM은 `call_llm`으로만) | — | `tests/test_boundaries.py` |

### 10.1 동기화 흐름

1. `sync_runs`에 `RUNNING` 행을 만들고 바로 commit한다. 중간에 실패해도 "실패한 동기화"가 기록으로 남는다.
2. `get_current_user` → `lms_connections.external_user_id`. 실명은 저장하지 않는다.
3. `list_courses` → 학기·과목 upsert 후 commit. 학기는 `parse_term_name`으로 `year`·`season`·`sort_key`를 계산한다. 어댑터가 `is_default=True`로 표시한 학기(Default Term)는 이름과 상관없이 연도 없음·`OTHER`·맨 뒤.
4. 과목마다 과제(내 제출물·첨부 메타데이터 포함)와 주차(모듈·항목)를 upsert하고 **과목 단위로 commit**한다.
5. (11/19) 이번 학기 과목의 eClass 일정·공지를 **이번 학기 기간만** 받아 `calendar_events`에 upsert한다(제목·시각·링크만). 범위(전체/이번 학기)와 상관없이 이번 학기만 본다. 학기 기간은 `term_windows`(분류와 같은 계산), 학기 날짜를 모르면 오늘 앞뒤 20주.
6. 개수·`details`·`errors`·`status`·`finished_at`과 연동 상태를 기록하고 commit한다.

동기화 서비스는 어댑터 인터페이스(`integrations/lms/base.py`)만 import한다. `domain/` 전체가 httpx와 구체 어댑터(`canvas/`·`moodle/`·`registry`)를 import하지 않는지는 `tests/test_boundaries.py`가 검사한다. 어댑터는 호출하는 쪽(API 라우터 등)이 `registry.get_adapter(...)`로 만들어 넘긴다.

같은 행을 찾는 키는 5절 "동기화 시 주의"와 같다. 두 번 돌려도 행이 늘지 않고 바뀐 값만 갱신된다(값이 같으면 UPDATE도 없음). 그 밖의 규칙:

- **첨부 파일은 메타데이터만** 저장한다(`files.origin=LMS_SUBMISSION`, `storage_key=NULL`). 다운로드하지 않으며 다운로드 URL과 DTO `raw`는 저장하지 않는다. 주소 컬럼에 `verifier`·`token`·`signature` 같은 query가 붙어 오면 query를 버리고 저장한다.
- 첨부 파일의 `course_id`·`term_id`는 **처음 만들 때만** 채운다. 사용자가 다른 과목으로 옮긴 분류를 다음 동기화가 덮어쓰지 않는다.
- `courses.is_credit`은 건드리지 않는다(사용자가 정한 값 보존).
- 접근이 제한된 과목(`access_restricted`, Canvas는 기간이 지난 과목에 `id`만 준다)이나 이름이 비어 오는 과목은 **이미 아는 값을 지우지 않는다**: 이름·분반·학기(`term_id`)·`course_code`·`lms_state`·`start_at`·`end_at`은 처음 만들 때만 채우고, 다시 동기화할 때는 `connection_id`·`html_url`만 갱신한다. 그래야 지난 학기 과목이 학기 목록에서 빠지지 않는다(A안). 처음 보는 과목이면 `course_code` 또는 "과목 {id}"로 이름을 채운다. 이런 과목은 과제·주차를 요청하지 않는다(어차피 권한 오류).
- 주차 번호(`course_modules.week_no`, `module_items.week_no`)는 어댑터가 DTO에 `week_no`를 직접 주면 그 값을 쓴다(예: Moodle 주별 형식 과목의 섹션 번호 — 섹션 이름이 "9월 1일 - 9월 7일"처럼 날짜라 이름으로는 알 수 없다). 없으면 이름에서 추출한다. 항목은 항목 힌트 → 항목 제목("week3") → 모듈 주차("3주차" 모듈 안의 "강의자료") 순이다. Canvas 어댑터는 힌트를 주지 않는다.
- 모듈 항목이 다른 모듈로 옮겨지면 새 행을 만들지 않고 옮긴다(5절 "동기화 시 주의").
- LMS에서 사라진 과목·과제·주차는 지우지 않는다. 11/19부터 과목·과제·eClass 일정·공지에는 '이번 실행에서 받음' 표시를 남겨 홈에서만 거른다(10.6 1번).

### 10.2 오류 처리와 `status`

| 상황 | 처리 | `sync_runs.status` | `lms_connections` |
|---|---|---|---|
| 오류 없음 | | `SUCCEEDED` | `ACTIVE`, `last_synced_at` 갱신, `last_error` 비움 |
| 과목 하나의 과제·주차 단계에서 `LmsPermissionError`, `LmsNotSupportedError`, `LmsRateLimitError`, `LmsTimeoutError` 등 `LmsError` | `errors`에 기록하고 다음 단계·과목으로 진행 | `PARTIAL` | `ACTIVE`, `last_error`에 건수 |
| 어댑터에 기능이 없음(`supports()`가 False) | 그 단계를 건너뛰고 `details.skipped_stages`에 적음(오류 아님) | 영향 없음 | |
| `LmsAuthError`(토큰·쿠키 없음/만료), 어느 단계든 | 즉시 중단. 진행 중이던 과목만 되돌리고 앞서 commit한 과목은 남김 | `FAILED` | `ERROR`, "다시 연결 필요" |
| 과목 목록 자체를 못 받음(인증 외 `LmsError`) | 중단 | `FAILED` | `ERROR` |
| 예상하지 못한 예외(DB 오류, 버그) | 되돌린 뒤 run을 `FAILED`로 기록하고 **예외를 다시 던짐** | `FAILED` | `ERROR` |

`errors` 한 건의 형식:

```json
{"stage": "modules", "course_external_id": "202", "error": "LmsPermissionError",
 "status_code": 401, "path": "/api/v1/courses/202/modules", "message": "Canvas 권한 없음(401)"}
```

`stage`는 `current_user` / `courses` / `assignments` / `modules` / `attachments` / `calendar` / `announcements`(11/19) / `internal`. 달력 일정·공지 단계는 이번 학기 과목을 한꺼번에 부르므로 `course_external_id`가 없다. 이 두 단계의 401은 어댑터가 권한 부족(`LmsPermissionError`)으로 보아 동기화 전체를 멈추지 않는다(본문에 "Invalid access token"이 있으면 인증 실패). `message`·`path`는 어댑터가 비밀값·query 없이 만든 것만 쓴다. `internal`(LMS 오류가 아닌 예외)은 SQL 파라미터가 섞일 수 있어 `error`(예외 종류)만 남긴다.

### 10.3 `sync_runs.details` 형식 (4.7절 형식을 확장)

```json
{
  "courses": [
    {"external_id": "202", "name": "이산수학 01분반", "term": "2025년 2학기",
     "assignment_count": 3, "submission_count": 2, "file_count": 0,
     "module_count": null, "module_item_count": null},
    {"external_id": "606", "name": "과목 606", "term": null, "access_restricted": true,
     "assignment_count": null, "submission_count": null, "file_count": null,
     "module_count": null, "module_item_count": null}
  ],
  "module_item_count": 5,
  "created": {"courses": 6, "assignments": 4, "files": 2},
  "skipped_stages": []
}
```

- 과목별 개수가 `null`이면 그 단계를 **가져오지 못한 것**(오류·건너뜀)이고, `0`은 가져왔는데 0개라는 뜻이다. M1 (나) 과목별 일치율을 계산할 때 `null`인 과목은 분모에서 뺀다.
- `created`는 이번 실행에서 새로 만든 행 수(테이블 이름별)다. 같은 데이터로 다시 돌리면 `{}`라서 멱등성을 바로 확인할 수 있다.
- 실행 전체의 `*_count` 컬럼은 이번에 LMS에서 받아 저장(새로 만들기 + 갱신)한 개수다. `file_count`는 제출 첨부 메타데이터 수.
- 11/19 `calendar_event_count`, `announcement_count`: 이번 학기 eClass 일정·공지를 저장한 수. `null`이면 그 단계를 받지 못했거나(오류) 건너뛴 것(어댑터에 기능이 없으면 `skipped_stages`에 `calendar`·`announcements`).

### 10.4 지표 기록 도우미

| 지표 | 함수 | 하는 일 |
|---|---|---|
| M2 | `record_classification(session, user_id=, method=, file_id=, suggested_course_id=, suggested_week=, confidence=, experiment_tag=)` | 분류를 제안할 때 한 행 |
| M2 | `decide_classification(session, event, final_course_id=, final_week=)` | 사용자가 확정할 때. `accepted`(과목·주차가 제안 그대로인지), `decided_at`을 채우고 `files.course_id/week_no`도 갱신. 과목을 정하면 `files.term_id`도 그 과목의 학기로 맞춘다(다른 학기 과목으로 옮겨도 학기별 화면이 어긋나지 않게). 과목을 비우면 `term_id`는 그대로 |
| M3 | `start_search(session, user_id=, query=, result_count=, target_kind=, target_id=, session_key=, experiment_tag=)` | 검색 실행 때 한 행 |
| M3 | `finish_search(session, event, clicked_kind=, clicked_id=, clicked_rank=)` | 클릭 또는 포기 때. `elapsed_ms`와 `success`(target이 있으면 클릭이 target과 같을 때만) |
| 일반 | `log_event(session, name, user_id=, props=)` | `event_logs` 한 행. `token`·`cookie`·`password` 등이 들어간 키는 거부 |

이 함수들은 flush만 한다. commit은 호출하는 라우터·서비스가 한다.

### 10.5 M4: AI 호출 기록

- LLM을 쓰는 기능은 `client.complete()`를 직접 부르지 말고 **항상 `call_llm(session, client, feature=..., user_id=..., prompt=...)`** 을 거친다. 이 규칙은 테스트가 강제한다: `tests/test_boundaries.py`가 `app/` 전체에서 `.complete(` 호출을 찾아, `domain/services/ai_usage.py`와 `integrations/llm/` 밖에 있으면 실패시킨다. 성공·실패 모두 `ai_usage_logs`에 한 행(토큰, 지연 시간, 성공 여부, 예외 종류, 제공사 요청 id)을 남기고, 실패면 기록 후 원래 예외를 다시 던진다.
- 기본은 기록 직후 commit한다. 호출자가 오류 뒤에 rollback해도 실패 기록이 남게 하기 위해서다(세션에 있던 호출자의 다른 변경도 함께 commit된다). 한 트랜잭션으로 묶으려면 `commit=False`(flush만 함, commit은 호출자 책임).
- 비용 = 입력 토큰 × 입력 단가 + 출력 토큰 × 출력 단가(100만 토큰당 USD, 소수 6자리 반올림). 단가표는 `app/integrations/llm/usage.py`의 `MODEL_PRICES`다. 지금은 모델이 정해지지 않아 자리 표시 항목만 있다(`TODO: 공식 가격표에서 채울 것`). 값을 넣을 때는 출처 URL과 확인 날짜가 필수다(`ModelPrice`가 검사).
- **단가를 모르는 모델은 `cost_usd = NULL`** 로 저장하고 경고 로그를 남긴다. 0이나 추정값을 넣으면 M4 비용이 실제보다 적게 보이기 때문이다. 이를 위해 `ai_usage_logs.cost_usd`를 NULL 허용으로 바꿨다(모델·초기 마이그레이션 모두. 4.7절 표의 `NUMERIC(12,6)`은 이제 `NUMERIC(12,6)?`).
- M4를 보고할 때 `SUM(cost_usd)`는 NULL 행을 빼고 더한다. 그래서 `COUNT(*) WHERE cost_usd IS NULL`(단가 미확인 호출 수)을 함께 적는다. 0이 아니면 그 달 비용은 "최소값"이다.
- 실패한 호출의 토큰 수는 제공사가 오류에 적어 준 경우(`LlmError.input_tokens` 등)만 기록하고, 모르면 0이다.

### 10.6 아직 하지 않은 것

1. **LMS에서 사라진 행 정리**: 과목·과제·주차·항목이 LMS 목록에서 빠져도 DB에는 그대로 남는다. 과목도 마찬가지라, 수강 정정으로 뺀 과목은 `lms_state='available'`·`connection_id`가 남고 그 과목의 미제출 과제도 남는다. 과거 자료 보존(A안)에는 맞지만 **"이번 주 마감"(10.6 4번)을 계산할 때 뺀 과목의 과제가 미제출 마감으로 섞인다.**
   - **11/19 해결(후보 15, 마이그레이션 `a7b8c9d0e1f2`)**: 행은 지우지 않고 표시만 남겨 **홈에서만** 거른다. 과목 화면과 타임라인은 그대로 보인다('eClass에서 사라짐' 표시도 하지 않음).
     - 과목: 과목 목록을 받으면 그 실행 id를 받은 과목 전부의 `courses.last_seen_run_id`에 적는다(과목 목록은 범위와 상관없이 늘 전체). 홈은 **과목 목록을 받은 가장 최근 실행**(과목 행에 남은 실행 중 가장 늦게 시작한 것)에 나온 과목만 보인다. 그 실행이 뒤에서 실패(인증 만료 등)했어도 과목 목록 자체는 온전하므로 기준이 된다. 그런 실행이 아직 없으면(표시 칸이 생기기 전 데이터, 시연 합성 데이터) 모두 보인다. 직접 만든 과목(`source=manual`)은 늘 보인다.
     - 과제: 한 과목의 과제를 끝까지 받으면 받은 과제의 `assignments.last_seen_run_id`와 그 과목의 `courses.assignments_seen_run_id`에 같은 실행 id를 적고 과목 단위로 commit한다. 홈은 둘이 같은 과제만 보인다. 과목의 표시가 비어 있으면 모두 보인다. **이번 학기 범위 동기화는 이번 학기 과목의 과제만 받으므로 다른 학기 과목의 표시는 그대로**이고, 그 과목의 과제는 지난번 전체 동기화 기준으로 계속 보인다. 과제 단계가 오류면 표시를 바꾸지 않아 홈도 지난번 그대로다.
     - eClass 일정·공지: 과제와 같은 방식(`calendar_events.last_seen_run_id`, `courses.events_seen_run_id`·`announcements_seen_run_id`). 과목이 홈에서 빠지면 그 과목의 eClass 일정·공지도 빠진다. 직접 넣은 일정은 연결한 과목이 빠져도 보인다(사용자 데이터).
     - 표시는 실행마다 바뀌므로 "값이 같으면 UPDATE 없음"(10.1)의 예외다. 대신 `updated_at`은 바꾸지 않는다(내용이 바뀐 것이 아니므로, `UPDATE … SET updated_at = updated_at`).
     - 남은 경우: LMS가 과목을 하나도 주지 않으면 표시를 남긴 실행이 없어 옛 과목이 그대로 보인다. 과목의 과제가 0개가 된 경우는 과목 표시가 바뀌므로 거른다.
2. **제출 파일 실물 다운로드**: 지금은 메타데이터만 저장한다. 내려받으려면 동기화 직후 `adapter.download_attachment()`로 받아 `STORAGE_DIR`에 저장하고 `storage_key`·`sha256`·`size_bytes`를 채우는 단계를 따로 만든다(URL이 금방 만료되므로 과제 목록을 받은 직후에).
3. **기본 학기(기타) 과목의 학기 추정**: 과목 `start_at`으로 학기를 추정하지 않고 맨 뒤에 둔다(9절 2번).
4. **todo**: `list_todo`는 부르지 않는다. "이번 주 마감"은 `assignments.due_at` + `submissions.state`로 계산한다.
5. **동기화 API·화면**: `sync()`를 부르는 라우터와 M1 `verified_*` 입력 방법은 아직 없다(9절 4번).
