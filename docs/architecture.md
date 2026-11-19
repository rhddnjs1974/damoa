# 다모아 아키텍처

이 문서는 (1) 팀에 제안하는 기술 스택과 각 선택의 라이선스, (2) "외부에서 제공되는 것"과 "우리가 직접 만든 것"의 경계, (3) 평가 지표(M1~M4) 로그를 남기는 위치를 설명합니다.
라이선스 전체 목록과 판단 근거는 [LICENSES.md](../LICENSES.md)가 기준입니다. 이 문서의 라이선스 표기는 설치된 패키지의 메타데이터(pip-licenses, package.json)로 확인한 값입니다.

---

## 1. 기술 스택 제안

### 1.1 선택 기준

| 기준 | 내용 | 스택에 미친 영향 |
|---|---|---|
| 팀 경험 | 소프트웨어학부 3학년 3명, 백엔드 실무 경험 없음 | 동기(sync) 코드만 사용, 타입 힌트로 요청 검증이 자동인 FastAPI, API 문서(`/docs`) 자동 생성 |
| 일정 | 11월 말 개발 완료, 12/11 최종 시연 | 설치 없이 SQLite로 바로 실행되는 경로 제공, 널리 쓰이는 라이브러리만 사용, 추가 도구(uv, Docker 필수 구성) 없음 |
| 이후 기능 | 자동 분류, 단어장 퀴즈 생성 등 텍스트·AI 기능 | 백엔드를 Python으로 두어 같은 언어로 구현 |
| 라이선스 | 교수님 기준: 아파치·MIT 외 제한적 라이선스 사용 시 감점 | MIT·BSD·Apache 계열만 직접 의존성으로 채택, LGPL·AGPL 대안은 제외 |

### 1.2 채택한 구성

버전은 2026-10-29 이 저장소에 실제 설치된 값입니다(`backend/requirements*.txt`, `frontend/package-lock.json`).

| 영역 | 선택 | 버전 | 이유 | 라이선스 | 상업적 이용 |
|---|---|---|---|---|---|
| 백엔드 언어 | Python | 3.13 (최소 3.11) | 팀 학습 부담이 적고, 이후 텍스트·AI 기능을 같은 언어로 구현 | PSF-2.0 | 가능 |
| 웹 프레임워크 | FastAPI | 0.162.0 | 함수 + 타입 힌트만으로 API 작성, 요청 검증·문서 자동 | MIT | 가능 |
| (FastAPI 기반) | Starlette / Pydantic | 1.10.0 / 2.14.1 | FastAPI가 내부적으로 사용 | BSD-3-Clause / MIT | 가능 |
| 실행 서버 | uvicorn (extras 없음) | 0.54.0 | FastAPI 표준 실행 서버 | BSD-3-Clause | 가능 |
| ORM | SQLAlchemy (동기, 2.0 스타일) | 2.1.6 | DB 중립 → 같은 코드로 테스트는 SQLite, 운영은 PostgreSQL | MIT | 가능 |
| 마이그레이션 | Alembic | 1.20.1 | SQLAlchemy 공식 마이그레이션 도구 | MIT | 가능 |
| 설정 | pydantic-settings | 2.16.2 | `.env`에서 설정을 읽어 비밀값을 코드와 분리 | MIT | 가능 |
| HTTP 클라이언트 | httpx (동기 `Client`) | 0.28.1 | Canvas REST API 호출 | BSD-3-Clause | 가능 |
| PostgreSQL 드라이버 | pg8000 | 1.31.6 | 순수 Python이라 설치가 쉽고, LGPL 드라이버를 피함 | BSD-3-Clause | 가능 |
| 파일 업로드 파싱 | python-multipart | 0.0.32 | FastAPI의 파일 업로드(`UploadFile`)에 필요 | Apache-2.0 | 가능 |
| 테스트 | pytest | 9.2.0 | Python 표준적인 테스트 도구 | MIT | 가능 (개발용) |
| 라이선스 점검 | pip-licenses | 5.5.5 | 설치된 패키지 라이선스 목록 추출 | MIT | 가능 (개발용) |
| DB (개발·시연) | PostgreSQL | 17 | 널리 쓰이는 오픈소스 RDB, JSON 타입 지원 | PostgreSQL License | 가능 |
| DB (빠른 실행·테스트) | SQLite | Python 내장 | 설치 없이 실행, 테스트는 인메모리 | Public Domain | 가능 |
| 프론트 UI | React / react-dom | 19.3.1 | 팀에서 거론된 선택, 자료가 많음 | MIT | 가능 |
| 빌드 도구 | Vite (+ @vitejs/plugin-react) | 8.3.5 (+ 6.1.2) | 설정이 적고 개발 서버가 빠름, `/api` 프록시 | MIT | 가능 |
| 언어 | TypeScript | 7.0.2 | 화면 코드의 타입 오류를 빌드 단계에서 발견 | Apache-2.0 | 가능 |
| 라우팅 | react-router-dom | 7.18.5 | 화면 이동(홈·과목·프로젝트·프로필) | MIT | 가능 |
| 서버 데이터 | @tanstack/react-query | 5.105.0 | API 호출 결과 캐시·로딩/오류 상태 관리 | MIT | 가능 |
| 린터 | oxlint | 1.90.0 | Vite 템플릿 기본 포함 | MIT | 가능 (개발용) |
| 스타일 | plain CSS | — | 추가 의존성 없음 | — | — |
| 도식 도구 | (예정, 미설치) | — | 순서도·마인드맵 도구 구현 시 결정 | 설치 시 확인, LICENSES.md 기록 | 확인 필요 |
| LLM | 미정 (`LLM_PROVIDER=none`) | — | 기본은 AI 호출 없음. 쓰게 되면 호출마다 토큰·비용 기록 | 제공사 이용약관·모델 라이선스 확인 필요, LICENSES.md 참조 | 확인 필요 |

하위(간접) 의존성 중에는 MPL-2.0 패키지가 있습니다: Python의 `certifi`(httpx가 사용), 프론트 빌드 도구의 `lightningcss`(Vite가 사용). MPL-2.0은 파일 단위 카피레프트로, 수정 없이 의존성으로 쓰는 경우 상업적 이용이 가능합니다. 이 판단과 전체 목록은 LICENSES.md에서 관리합니다.

### 1.3 검토했지만 채택하지 않은 것

| 대안 | 용도 | 채택하지 않은 이유 |
|---|---|---|
| psycopg / psycopg2 | PostgreSQL 드라이버 | LGPL-3.0. 교수님 기준(아파치·MIT 외 제한적 라이선스 감점)에 걸릴 위험 → pg8000(BSD-3-Clause) 사용 |
| asyncpg | PostgreSQL 드라이버(비동기) | 라이선스(Apache-2.0)는 문제없지만 비동기 코드가 필요해 학습 부담 → 보류 |
| 비동기(async) FastAPI·SQLAlchemy 구성 | 백엔드 전반 | 백엔드 경험이 없는 팀에 디버깅 부담 → 동기 코드로 통일 |
| MinIO | 파일 저장소(S3 호환) | 서버가 AGPL-3.0. 파일 저장이 필요해지면 우선 로컬 디스크(`STORAGE_DIR`) 사용 |
| Llama (3.x, 4), Gemma 1~3 공개 가중치 모델 | LLM | 각 모델 고유의 커스텀 라이선스(이용 제한 조항 포함) → 제외. 같은 공개 가중치라도 Apache-2.0인 Qwen2.5, Mistral-7B, **Gemma 4**는 허용 후보(LICENSES.md 4.5절) |
| Docker 필수 구성 | 로컬 DB | 팀 PC 중 Docker가 없는 환경이 있음 → `docker-compose.yml`은 선택 사항으로 두고 네이티브 설치·SQLite 경로를 함께 제공 |
| uv, Poetry 등 | Python 패키지 관리 | 별도 도구 설치가 필요 → 표준 `venv + pip` + 버전 고정 `requirements.txt` |

---

## 2. 외부 제공 vs 자체 구현

교수님 피드백 "기존 코드에서 우리가 무엇을 했는지 보이게"에 맞춰, 외부에서 제공되는 것과 팀이 만든 것을 **디렉터리 단위로 분리**했습니다. 발표에서 이 표로 경계를 설명합니다.

### 2.1 외부 제공 (우리가 만들지 않음, 호출·사용만 함)

| 무엇 | 제공자 | 우리 코드에서 닿는 곳 |
|---|---|---|
| Canvas REST API (중앙대 eClass `eclass3.cau.ac.kr`) | Instructure Canvas LMS (자이닉스 현지화) | `backend/app/integrations/lms/canvas/` — 호출하고 응답을 LMS 중립 DTO로 변환하는 데까지만 |
| LearningX API | 자이닉스 | **사용 안 함** (별도 인증이 필요해 401). 강의자료 실물은 사용자가 직접 업로드 |
| PostgreSQL | PostgreSQL Global Development Group | `docker-compose.yml`, `backend/app/db.py`(연결만) |
| FastAPI·SQLAlchemy·React 등 라이브러리 | 각 오픈소스 프로젝트 | `backend/requirements.txt`, `frontend/package.json`에 버전 고정 |
| LLM API | 미정 | `backend/app/integrations/llm/` — 호출 인터페이스와 토큰 수·단가 계산(저장은 `app/domain/services/ai_usage.py`). 실제 제공사 클라이언트는 아직 없고 테스트용 가짜 클라이언트만 있음 |

### 2.2 자체 구현 (팀이 설계·구현)

"상태"는 2026-10-29 저장소 기준입니다. **구현됨**은 코드와 테스트가 있는 것, **모델만**은 DB 테이블·ORM 모델만 있고 기능 코드는 없는 것, **예정**은 아직 코드가 없는 것입니다. 발표에서는 "구현됨"만 동작한다고 말합니다(인수인계 3절 5항: 검증되지 않은 클레임 자제).

| 무엇 | 설명 | 디렉터리 | 상태 |
|---|---|---|---|
| LMS 중립 공통 모델 | Canvas·Moodle 어느 쪽에서 와도 같은 형태로 저장하는 학기·과목·과제·제출물·파일·산출물·프로젝트·프로필 모델 | `backend/app/domain/models/` (+ 어댑터 인터페이스·DTO 정의 `backend/app/integrations/lms/base.py`) | 구현됨 (모델·마이그레이션·테스트) |
| 학기명 정규화 | "2025년 2학기", "2026년 하계계절학기" 같은 원문을 연도·학기 구분·정렬 키로 변환 | `backend/app/domain/normalize/` | 구현됨 |
| 동기화·중복 제거 | LMS에서 가져온 데이터를 `source + external_id` 기준으로 새로 넣거나 갱신 | `backend/app/domain/services/lms_sync.py`, `backend/app/api/sync.py` | 구현됨 (서비스·API·화면, 11/14) |
| 자동 분류 | 업로드한 파일을 과목·주차로 분류(규칙 + 내용 유사도, AI 없음). 근거를 화면에 보여 주고 사용자가 고치면 M2에 기록 | `backend/app/domain/classify/`, `backend/app/domain/services/uploads.py`, `backend/app/api/files.py` | 구현됨 (11/14). 설명은 `docs/classification.md` |
| 본문 추출 | 업로드 파일에서 글자 추출. PDF는 pypdf(외부, BSD-3-Clause), PPTX·DOCX·HWPX는 zip 안 XML을 직접 읽음, HWP 5.0은 OLE 복합 파일을 직접 읽음(11/19) | `backend/app/integrations/extract/` | 구현됨 (11/14) |
| 검색 | 지난 학기 자료 찾기 | `backend/app/domain/services/`, `backend/app/api/` | 예정. M3 기록 테이블과 기록 함수(`metrics.py`)만 있음 |
| 산출물 도구 | 과목에 귀속되는 단어장(퀴즈 포함), 순서도·마인드맵 | `backend/app/domain/`, `frontend/src/` | 모델만 (`artifacts`, `vocab_cards`, `quiz_attempts`) |
| 프로필 생성 | 수상·자격증·어학 점수와 프로젝트·산출물을 모은 공개 프로필 | `backend/app/domain/`, `frontend/src/` | 모델만 (`profile_items`, `projects`, `public_profiles`, 각 `is_public`) |
| 지표 로그 | M1~M4 측정을 위한 기록 (3절) | `backend/app/domain/models/`, `backend/app/domain/services/` | 구현됨 (테이블·기록 함수). M1은 동기화, M4는 `call_llm`에 연결. M2·M3는 분류·검색 기능이 생기면 호출 |
| HTTP API | 프론트엔드가 부르는 엔드포인트 | `backend/app/api/` | 일부: `/api/health`만 |
| 화면 | 홈·과목·프로젝트·프로필 | `frontend/src/` | 골격만: 메뉴·빈 페이지, 홈의 서버·DB 상태 표시 |

### 2.3 경계 규칙 (코드 리뷰 때 확인)

```mermaid
flowchart LR
  FE[frontend] -->|/api| API[app/api]
  API --> SVC[app/domain/services]
  SVC --> MODELS[app/domain/models]
  SVC --> NORM[app/domain/normalize]
  SVC -->|인터페이스로만| BASE[app/integrations/lms/base.py]
  CANVAS[app/integrations/lms/canvas] -.구현.-> BASE
  MOODLE[app/integrations/lms/moodle] -.구현 예정.-> BASE
  CANVAS -->|httpx| EXT[(Canvas REST API)]
  SVC --> LLM[app/integrations/llm]
  LLM --> LLMAPI[(LLM API)]
```

- `app/integrations/`는 DB·ORM(`app.db`, `app.domain.models`)을 import하지 않는다. 외부 응답을 DTO로 바꿔 돌려주는 데까지만 한다.
- `app/domain/`은 httpx 같은 외부 HTTP 라이브러리를 import하지 않는다. LMS는 `integrations/lms/base.py`의 인터페이스로만 받는다. 그래서 Moodle 어댑터를 추가해도 `domain/`은 바뀌지 않는다.
- 각 폴더의 `README.md`에 그 폴더가 어느 쪽인지 적혀 있다.
- 위 규칙은 테스트로 검사한다: `tests/integrations/test_lms_registry_and_moodle.py`(integrations/lms → DB·domain 금지), `tests/test_ai_usage.py`(integrations/llm → DB 금지), `tests/test_boundaries.py`(domain → httpx·구체 어댑터 금지, LLM `.complete()`는 `call_llm`만).

---

## 3. 지표 로그(M1~M4)를 어디서 남기는가

인수인계 7절의 지표 후보를 나중에 측정할 수 있도록 처음부터 로그 테이블을 둡니다. 목표 숫자는 아직 정하지 않았고, 프로토타입으로 한 번 측정한 뒤 정합니다. 테이블·컬럼 이름의 최종본은 [docs/data-model.md](data-model.md)를 따릅니다.

| 지표 | 무엇을 기록하나 | 저장 위치(테이블) | 기록하는 코드 |
|---|---|---|---|
| M1 동기화 정확도 | 동기화 1회마다 가져온 과목·과제·제출물·모듈 개수, 오류. 사람이 eClass 화면에서 직접 센 값을 함께 저장해 비교 | `sync_runs` | `app/domain/services/lms_sync.py` (구현됨) |
| M2 자동 분류 정확도 | 업로드 파일마다 시스템이 제안한 과목·주차, 방법·신뢰도, 사용자가 최종 확정한 과목·주차와 수락 여부 | `classification_events` | 업로드 때 제안 기록, 사용자가 고치거나 확정할 때 확정값 기록(`app/domain/services/uploads.py`). 수정률 계산 `classification_summary`, API `GET /api/metrics/classification` (11/14 구현). 서비스 전체 집계는 관리자 지표 화면 `GET /api/metrics/summary`(11/19, `service_metrics.py`, M3·M4 함께) |
| M3 검색 성공률·소요 시간 | 검색어, 결과 수, 클릭한 결과, 시작·종료 시각과 소요 시간, 성공 여부, 실험 구분 태그(예: 구글 드라이브 비교 실험) | `search_events` | `app/domain/services/metrics.py`의 기록 함수(구현됨). 검색 기능 자체는 예정 |
| M4 운영 비용 | AI 호출마다 기능 이름, 제공사·모델, 입력·출력 토큰, 비용, 지연 시간, 성공 여부. 저장 용량 비용은 업로드 파일 크기 합(`files.size_bytes`)으로 계산 | `ai_usage_logs`, `files` | `app/integrations/llm/`이 토큰 수를 돌려주고 단가로 비용을 계산하며, `app/domain/services/ai_usage.py`의 `call_llm`이 저장(integrations는 DB를 쓰지 않으므로). LLM 호출은 `call_llm`만 하도록 테스트가 강제 |
| (공통) 일반 사용 로그 | 화면·기능 사용 이벤트 | `event_logs` | `app/domain/services/` |
