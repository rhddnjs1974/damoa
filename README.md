# 다모아 (Damoa)

대학 생활에서 생기는 과제·학습 자료·산출물을 **과목 단위**로 모아 관리하고, 프로젝트·대외활동·수상/자격증을 쌓아 프로필로 이어 주는 서비스입니다.
학교 LMS(중앙대 eClass = Canvas)는 공식 REST API로만 연동하며(크롤링 없음), 그 위의 정규화·분류·검색·산출물 도구를 팀이 직접 구현합니다.

중앙대학교 캡스톤디자인(1) 07분반 · 팀 다모아

---

## 빠른 시작

필요한 것: Python 3.11 이상(팀 PC는 3.13), Node.js 20.19+ 또는 22.12+(팀 PC는 24), Git.
DB는 설치 없이 SQLite로 바로 시작할 수 있습니다(아래 "DB 선택" 참고).

### 0) 저장소 받기

```powershell
git clone <원격 저장소 주소> damoa
cd damoa
```

아래 명령은 모두 이 `damoa` 폴더 기준입니다. 백엔드와 프론트엔드는 터미널을 하나씩 따로 엽니다.

### 1) 백엔드 (FastAPI)

**PowerShell**

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
Copy-Item .env.example .env            # 필요한 값만 채운다(비워 두면 SQLite로 동작)
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --reload-dir app
```

가상환경을 활성화해서 쓰고 싶으면 `.\.venv\Scripts\Activate.ps1` (실행 정책 오류가 나면 위처럼 `.venv\Scripts\python.exe`를 직접 부르는 방식을 쓰면 됩니다).

**Git Bash**

```bash
cd backend
python -m venv .venv
source .venv/Scripts/activate
python -m pip install -r requirements-dev.txt
cp .env.example .env
python -m alembic upgrade head
python -m uvicorn app.main:app --reload --reload-dir app
```

`--reload-dir app`은 코드가 바뀌면 서버를 다시 띄울 때 `app/` 폴더만 지켜보게 합니다. 빼면 `.venv` 안의 파이썬 파일 수천 개까지 계속 검사해서 CPU를 많이 씁니다.

확인: 브라우저에서 <http://127.0.0.1:8000/api/health> → `{"status":"ok","db":"ok"}`, API 문서는 <http://127.0.0.1:8000/docs>.

테스트(backend 폴더에서):

```bash
.venv/Scripts/python.exe -m pytest -q
```

### 2) 프론트엔드 (Vite + React)

새 터미널에서:

```bash
cd frontend
npm ci
npm run dev
```

`npm ci`는 `package-lock.json`에 적힌 버전 그대로 설치합니다(라이선스를 검사한 버전과 같게). 의존성을 새로 추가할 때만 `npm install <패키지>`를 씁니다.

PowerShell에서 `npm`이 "이 시스템에서 스크립트를 실행할 수 없으므로" 오류로 막히면 실행 정책 때문입니다. 정책을 바꾸지 말고 `npm.cmd ci`, `npm.cmd run dev`처럼 `npm.cmd`로 부르면 됩니다.

<http://localhost:5173> 접속 → 홈 화면에 "서버: ok · DB: ok"가 보이면 프론트·백엔드·DB가 모두 연결된 것입니다.

**배포된 사이트(11/15)**: https://damoa-bice.vercel.app (가입 코드는 다모아 팀에게 받는다. 팀원 코드와 파일럿 참가자 코드가 따로 있다. 배포 방법은 `docs/deployment.md`, 개인정보 안내·탈퇴는 `docs/privacy.md`)

**로그인(11/15)**: 팀원별 계정으로 로그인합니다. `backend/.env`의 `SIGNUP_CODE`에 가입 코드를 정해 두면 그 코드를 아는 사람만 가입할 수 있습니다. 11/15 이전에 쓰던 내 PC의 데이터(예전 "시연 사용자")는 `backend\.venv\Scripts\python.exe scripts\adopt_demo_user.py --email 내메일 --name 내이름`으로 내 계정에 넘깁니다(비밀번호는 직접 입력).

**eClass 과목 가져오기**: 로그인 뒤 "설정"에서 내 eClass 액세스 토큰을 넣습니다(암호화해 저장, 내 PC에서는 `backend/.env`의 `CANVAS_ACCESS_TOKEN`을 예비로 씀). 그다음 "설정"의 "전체 학기 가져오기"를 한 번 누릅니다(11/14 실측 약 22초. 11/15부터 처음 한 번은 제출물 본문까지 받아 약 49초). 그다음부터는 "이번 학기 동기화"(약 3초)를 씁니다. 홈 화면은 팀원 목업(11/15)을 따라 월 달력(과제 마감), 이번 주 할 일, 이번 학기 과목 카드로 되어 있습니다. 화면 어디에나 파일 여러 개나 폴더를 놓으면 과목·주차를 찾아 넣고 근거를 보여 줍니다(폴더 이름도 근거로 쓰고 저장하지는 않음)(`docs/classification.md`). 올린 파일은 `backend/storage/`에 저장됩니다(.gitignore 대상). 과목 카드 위에 놓으면 그 과목으로 바로 들어갑니다. API는 `POST /api/auth/login`, `POST /api/sync`, `GET /api/dashboard`, `POST /api/files` 등이고 자세한 내용은 <http://127.0.0.1:8000/docs>에 있습니다.
개발 서버는 `/api` 요청을 `http://127.0.0.1:8000`으로 넘깁니다(`frontend/vite.config.ts`).
빌드 확인: `npm run build`.

### 3) DB 선택

`backend/.env`의 `DATABASE_URL` 하나로 바꿉니다. PostgreSQL 드라이버는 **pg8000만** 씁니다(`postgresql+pg8000://...`).

| 방법 | 언제 | 설정 |
|---|---|---|
| **SQLite (가장 빠름)** | 처음 실행, 화면 개발 | 아무것도 안 해도 됨. 기본값 `sqlite:///./damoa-dev.db` (backend 폴더에 파일 생성) |
| **PostgreSQL 17 네이티브 설치** | 이 PC처럼 Docker가 없을 때, 시연용 | 아래 참고 |
| **docker compose** | Docker가 있는 PC | 저장소 루트에서 `docker compose up -d` |

PostgreSQL 17 네이티브 설치(Windows):

1. <https://www.postgresql.org/download/windows/> 에서 설치 프로그램으로 PostgreSQL 17 설치(포트 5432). 설치 중 정한 `postgres` 관리자 비밀번호는 저장소에 적지 않습니다.
2. 개발용 계정과 DB 생성 (`psql`이 PATH에 없으면 `C:\Program Files\PostgreSQL\17\bin\psql.exe`로 실행):
   ```bash
   psql -U postgres -c "CREATE ROLE damoa LOGIN PASSWORD 'damoa';"
   psql -U postgres -c "CREATE DATABASE damoa OWNER damoa;"
   ```
3. `backend/.env`에 `DATABASE_URL=postgresql+pg8000://damoa:damoa@localhost:5432/damoa`를 적고, backend 폴더에서 venv의 alembic으로 테이블을 만듭니다(그냥 `alembic`이라고 치면 PATH에 있는 다른 alembic이 실행될 수 있음):
   ```powershell
   .\.venv\Scripts\python.exe -m alembic upgrade head     # PowerShell
   ```
   ```bash
   source .venv/Scripts/activate && python -m alembic upgrade head   # Git Bash
   ```

`damoa/damoa/damoa`는 로컬 개발 전용 값입니다. 외부에 노출되는 서버에서는 다른 비밀번호를 쓰고 `.env`로만 넘깁니다.
테스트는 DB 설정과 상관없이 항상 인메모리 SQLite로 돕니다.

---

## 저장소 구조

```
damoa/
  README.md  LICENSES.md  docker-compose.yml
  docs/
    architecture.md       스택 제안(라이선스 포함) + 외부 제공 vs 자체 구현 경계
    data-model.md         공통 데이터 모델·ERD·지표 로그 매핑
    lms-adapter.md        LMS 어댑터 인터페이스·Canvas 매핑·Moodle 확장 계획
    licenses/             라이선스 원자료
    handoff/              인수인계 문서·진행 보고서
    mockups/              시연 흐름 목업 원본
  scripts/                canvas_smoke.py(본인 토큰으로 연동 확인), check_licenses.py (자체 도구)
  backend/
    app/
      main.py config.py db.py   진입점·설정·DB 연결
      api/                      HTTP 라우터 (자체)
      domain/                   ★ 자체 구현 ★ 공통 모델, 정규화, 동기화·지표 기록 서비스 (분류·검색은 예정)
      integrations/             ◆ 외부 제공 기능과 맞닿는 경계 ◆ Canvas·Moodle 어댑터, LLM 호출
    alembic/                    DB 마이그레이션
    tests/                      pytest (합성 데이터만)
  frontend/
    src/api/  src/pages/        백엔드 호출, 화면
```

최상위 폴더(`docs/`, `scripts/`, `backend/`, `frontend/`)와 `backend/app/`의 `api/`, `domain/`, `integrations/`에 있는 `README.md`에 그 폴더가 "외부/자체" 중 어느 쪽인지 적혀 있습니다. 자세한 설명은 [docs/architecture.md](docs/architecture.md).

---

## 규칙

**비밀값**
- 토큰·쿠키·비밀번호는 `backend/.env`에만 둡니다. `.env`는 `.gitignore` 대상이고, 커밋하는 것은 `backend/.env.example`뿐입니다.
- Canvas 토큰/쿠키는 **프로토타입 한정, 팀원 본인 계정**만 씁니다. 사용자에게 개인 액세스 토큰을 만들어 넣게 하는 방식은 Instructure API 정책 위반입니다(정식 경로: 학교 관리자가 developer key 발급 → OAuth2).
- 토큰·쿠키를 로그, 예외 메시지, API 응답, 스크린샷에 남기지 않습니다.
- 테스트 픽스처는 합성 데이터만 씁니다(실제 응답 복사, 실명·학번 금지).

**경계 (외부 제공 vs 자체 구현)**
- `app/integrations/`: 외부 API 호출과 응답을 LMS 중립 DTO로 옮기는 데까지만. DB·ORM을 import하지 않습니다.
- `app/domain/`: httpx 같은 외부 HTTP 라이브러리를 import하지 않습니다. LMS는 `integrations/lms/base.py` 인터페이스로만 받습니다.
- 외부 플랫폼 크롤링 금지. 공식 API만 사용합니다.

**라이선스**
- MIT, Apache-2.0, BSD 같은 허용(permissive) 라이선스만 씁니다. LGPL·GPL·AGPL이나 사용 제한이 붙은 모델 라이선스는 쓰지 않습니다(예: psycopg/psycopg2는 LGPL이라 pg8000 사용).
- 의존성·모델·외부 서비스를 추가하면 [LICENSES.md](LICENSES.md)에 기록하고 `scripts/check_licenses.py`로 확인합니다.

**코드**
- 동기(sync) 코드, 단순하고 읽기 쉽게. 식별자는 영어, 주석·문서는 한국어로 짧게.
- 백엔드 의존성은 `backend/requirements.txt`에 버전을 고정하고, 하위 의존성까지 포함한 설치 버전은 `backend/constraints.txt`로 고정합니다(라이선스를 검사한 버전 그대로 설치되게, [LICENSES.md](LICENSES.md) 6절).

---

## 문서

- [docs/architecture.md](docs/architecture.md): 기술 스택 제안과 라이선스, 외부 제공 vs 자체 구현 경계, 지표 로그 위치
- [docs/data-model.md](docs/data-model.md): 공통 데이터 모델
- [docs/lms-adapter.md](docs/lms-adapter.md): LMS 어댑터
- [docs/classification.md](docs/classification.md): 업로드 자동 분류(근거·점수·주차·수정률 지표)
- [docs/eclass-measurements.md](docs/eclass-measurements.md): eClass 실측 기록
- [docs/handoff/](docs/handoff/): 인수인계 문서와 진행 보고서 (날짜순). 최신은 2026-11-14
- [docs/mockups/](docs/mockups/): 시연 흐름 목업 3종 원본
- [LICENSES.md](LICENSES.md): 의존성·모델·서비스 라이선스
- [backend/.env.example](backend/.env.example): 환경변수 목록
