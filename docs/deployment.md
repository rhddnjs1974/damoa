# 배포 (Vercel)

11/15 결정(최재원): 팀원이 인터넷 주소로 쓰도록 Vercel에 배포한다. DB는 Neon(PostgreSQL), 올린 파일은 Vercel Blob(비공개). 팀원별 로그인(가입 코드), 각자 자기 eClass 토큰.

**주소: https://damoa-bice.vercel.app** (11/15 첫 배포, Vercel 프로젝트 `damoa`)

**서버 지역은 DB와 같은 곳(클리블랜드 `cle1`)에 둔다.** 11/15 첫 배포는 서버를 서울(`icn1`)에 두었는데 Neon DB가 미국 동부(`us-east-2`)라 쿼리 한 번 왕복이 약 170ms였고, 동기화가 쿼리 수천 번을 하느라 300초 제한을 넘겨 504로 끊겼다. 서버를 `cle1`로 옮긴 뒤 왕복 0.8~1.0ms(서버 시작 로그 실측). eClass 호출은 태평양을 건너지만 동기화 한 번에 수십 번뿐이다. 서버는 시작할 때 DB 지역과 왕복 시간을 로그에 남긴다(`vercel logs`, 계정·비밀번호는 남기지 않음). 한국 사용자 화면 속도를 더 줄이려면 Neon을 싱가포르에 새로 만들고 서버를 `sin1`로 옮기는 방법이 있다(아직 안 함).

## 구성

한 Vercel 프로젝트에 서비스 두 개를 올린다(`vercel.json`의 `services`).

| 주소 | 가는 곳 | 내용 |
| --- | --- | --- |
| `/api/...` | backend 서비스(FastAPI, `backend/app/main.py`) | API. 최대 300초. 브라우저가 Blob에 바로 올릴 업로드 토큰(`/api/blob-upload`)도 여기서 준다 |
| 그 밖 | frontend 서비스(Vite 빌드) | 화면 |

업로드 토큰은 처음에 frontend 서비스의 Node 함수로 만들었지만, Services 구성에서는 그 함수가 빌드되지 않는다는 것을 검토에서 찾아 백엔드로 옮겼다. 토큰 형식은 `@vercel/blob`(Apache-2.0)의 `handleUpload`와 같고, 같은 입력으로 SDK가 만든 토큰과 글자 하나까지 같은지 확인했다(`backend/app/integrations/blob_store.py`).

배포 서버에서 달라지는 것(코드는 `VERCEL` 환경변수로 안다)

- 운영 모드: `APP_ENV`를 빠뜨려도 production으로 본다. `SECRET_KEY`가 32자보다 짧으면 로그인 API가 500으로 멈춘다. 가입 코드는 12자 이상만 받는다. API 문서 화면(`/docs`)을 닫는다.
- DB: `DATABASE_URL`(Neon)로 붙는다. 주소의 `sslmode` 같은 옵션은 떼고, 인증서를 검사하는 TLS로 연결한다(`backend/app/db.py`). 서버가 뜰 때 마이그레이션을 올린다. 동시에 여러 개가 떠도 PostgreSQL advisory lock으로 한 번만 돈다(`backend/app/main.py`).
- 올리기: 파일은 브라우저가 Vercel Blob(비공개)에 올리고 서버에는 경로만 알린다(`POST /api/files/register`). Vercel 함수가 요청 하나에 4.5MB까지만 받기 때문이다. 업로드 토큰과 등록 모두 `u/<내 id>/` 아래 경로만 받는다. 서버가 Blob에서 읽어 본문을 뽑고 분류한다. 등록 요청 하나는 합쳐서 200MB까지(함수 메모리 보호, 화면이 알아서 나눔). 내려받기도 서버가 로그인을 확인한 뒤 Blob에서 읽어 준다.
- Python 의존성: Vercel의 Python 빌드가 `-c constraints.txt` 줄을 읽지 못해(`PYTHON_REQUIREMENTS_PARSE_ERROR`, 검토에서 찾음) `backend/requirements.txt`에 하위 의존성까지 모두 버전을 적었다. 내 PC에서는 그대로 `pip install -r requirements-dev.txt`.
- 동기화: 응답 뒤 백그라운드 대신 요청 안에서 끝까지 돈다(함수가 응답 뒤 멈출 수 있음). 그동안 화면은 진행 상태를 계속 읽는다.

## 처음 한 번 (최재원이 할 일)

아래 명령은 저장소 폴더(`damoa`)에서 PowerShell로 한다. 값이 비밀인 것(토큰·비밀값·가입 코드)은 직접 넣는다. PowerShell에서는 상대 경로 프로그램 앞에 `.\`를 붙이고, `vercel`이 실행 정책에 막히면 `vercel.cmd`로 부른다.

1. 프로젝트 만들기: `vercel link` → 새 프로젝트 `damoa` 만들기. GitHub 저장소를 연결하면 main에 올릴 때마다 자동 배포된다.
2. DB: neon.tech에 직접 가입해 프로젝트를 만들고, 연결 풀링을 끈 연결 주소를 `vercel.cmd env add DATABASE_URL production`으로 넣는다. 11/15에 Vercel Marketplace(`vercel integration add neon`)로 만들려 했더니 결제 단계가 나와 직접 가입으로 바꿨다. 풀링 주소를 쓰지 않는 이유: 서버가 뜰 때 마이그레이션이 잡는 PostgreSQL 세션 잠금(advisory lock)이 연결 풀러에서는 안전하지 않다
3. 파일 저장소: `vercel blob create-store damoa-files --access private` 후 프로젝트에 연결. 업로드 토큰을 만들려면 저장소의 읽기·쓰기 토큰(`vercel_blob_rw_`로 시작)이 `BLOB_READ_WRITE_TOKEN` 환경변수로 있어야 한다. 연결로 `BLOB_STORE_ID`만 들어왔으면 Vercel 대시보드의 저장소 화면에서 토큰을 복사해 `vercel env add BLOB_READ_WRITE_TOKEN production`으로 직접 넣는다. 없으면 서버는 Blob 방식을 끈다(그때는 4.5MB 넘는 파일을 올릴 수 없다)
4. 환경변수(Production)
   - `SECRET_KEY`: `.\backend\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(48), end='')" | vercel.cmd env add SECRET_KEY production`
   - `SIGNUP_CODE`: `vercel.cmd env add SIGNUP_CODE production` 후 12자 이상의 가입 코드를 직접 입력. 팀원에게만 알린다
   - 파일럿(11/20 6번 묶음, `docs/privacy.md`): `PILOT_SIGNUP_CODE`(12자 이상, 파일럿 참가자에게만 알림. 이 코드로 가입하면 `cohort=pilot`),
     `PRIVACY_CONTACT`(개인정보 안내의 문의 연락처. 비어 있으면 파일럿 가입을 받지 않음), `PILOT_SIGNUP_LIMIT`(기본 30). 파일럿을 끝내면 `PILOT_SIGNUP_CODE`를 지운다
   - `APP_ENV`: `vercel.cmd env add APP_ENV production` 후 `production`
   - `CRON_SECRET`(하루 1회 자동 동기화): `.\backend\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(32), end='')" | vercel.cmd env add CRON_SECRET production`. 넣은 뒤 한 번 더 배포해야 들어간다. 없으면 매일 일정이 와도 503으로 아무것도 하지 않고, 화면에도 자동 동기화 안내가 나오지 않는다
   - 운영 환경변수는 Vercel이 sensitive로 두어 `vercel env pull`로도 값을 받을 수 없다. 제대로 들어갔는지는 아래 "11/15 첫 배포 확인"처럼 서버 반응으로 본다
5. 배포: `vercel deploy --prod`
6. 접속해서 가입 → 설정에서 내 eClass 토큰 → 전체 학기 가져오기

## 지켜야 할 것

- 가입 코드는 팀원에게만. 인수인계 4.5: 사용자에게 토큰 발급을 요구하는 방식은 Instructure API 정책 위반이고 프로토타입은 팀원 본인 계정 한정이다. 팀 밖으로 가입을 열면 이 정책에 걸린다.
  11/19 결정 13은 외부 파일럿 참가자를 eClass 연결 없이 참여시키는 것이었다. 11/28 팀 회의에서 이를 바꿔 파일럿 참가자도 토큰을 넣고 연결한다(참가자는 모두 중앙대, 3명, 데이터는 12/31에 토큰까지 지움). 위 정책 문제를 알고 정한 것이므로 발표에서 '파일럿 기간 3명 한정, 정식 경로는 학교 developer key(OAuth2)'로 설명한다.
- 파일럿 데이터는 12/31에 `scripts/delete_pilot_data.py`로 지운다(순서는 `docs/privacy.md` 5절).
- `SECRET_KEY`를 바꾸면 모두 로그아웃되고, 저장된 eClass 토큰을 풀 수 없어 각자 다시 넣어야 한다.
- 내 PC에서 `vercel deploy`로 올릴 때는 `.vercelignore`가 `backend/.env`, `*.db`, `backend/storage/`를 뺀다. 새 비밀 파일을 만들면 여기에도 넣는다.
- 무료 요금제 한도(11/15 문서 기준, 실측 아님): Neon 저장 0.5GB, Blob 저장 1GB.

## 11/15 첫 배포 확인

- 빌드: 서비스 두 개 모두 성공(Python 3.12, uv로 `backend/requirements.txt` 설치, 15초)
- `GET /api/health`: `{"status":"ok","db":"ok"}`. 첫 요청은 24.2초(서버 시작 + 마이그레이션), 다음 요청부터 1초 안
- `GET /api/config`: `upload_mode: blob`(Blob 읽기·쓰기 토큰이 들어가 있음)
- 로그인 안 한 `GET /api/auth/me`: 401. API 문서(`/docs`)는 열리지 않고 화면으로 넘어감
- 없는 계정 로그인: 401 "이메일이나 비밀번호가 맞지 않습니다" → users 표가 있고 `SECRET_KEY`가 32자 이상(짧으면 500)
- 틀린 가입 코드: 400 "가입 코드가 맞지 않습니다" → `SIGNUP_CODE`가 12자 이상으로 들어가 있음(짧으면 "가입을 받지 않습니다")
- 화면: 로그인 화면이 뜨고, `/courses` 같은 주소로 바로 들어가도 200

- 가입 → 설정에서 eClass 토큰 → 이번 학기 동기화: **13.6초, 과목 67개(과제·주차 8개 과목), 오류 0**(11/15 21:58, 서버 `cle1`). 내 PC(2.6초)보다 느린 것은 eClass 호출이 미국을 오가기 때문. 같은 날 서버를 서울에 두었을 때는 300초에 끊겼다(위 지역 설명)
- 연결 재사용: 배포 서버에서는 연결을 3개(최대 8개)까지 다시 쓴다. 요청마다 새로 연결하면 TLS·인증에 1초 넘게 걸렸다

- 전체 학기 가져오기(처음 한 번은 제출물 본문도 받음)와 파일 올리기(Blob 경로): 최재원이 배포 사이트에서 해 보고 "잘 된다"고 확인(11/15). 걸린 시간은 재지 않았다

## 스테이징(damoa-staging)과 브라우저 자동 시험

11/15 결정(최재원): 테스트는 Claude가 맡고, 운영 사이트(damoa-bice)에는 Claude가 로그인하지 않는다. 그래서 운영과 똑같이 만든 시험용 배포를 따로 둔다.

**주소: https://damoa-staging.vercel.app** (Vercel 프로젝트 `damoa-staging`)

| | 운영 `damoa` | 스테이징 `damoa-staging` |
| --- | --- | --- |
| 코드·`vercel.json` | 같음 | 같음 |
| DB | Neon 운영 DB | Neon의 별도 DB(최재원이 만들어 `DATABASE_URL`로 넣음) |
| 파일 저장소 | Blob `damoa-files` | Blob `damoa-files-staging`(`cle1`) |
| `SECRET_KEY`·`SIGNUP_CODE` | 최재원만 앎 | 운영과 다른 값. 시험 계정과 함께 Claude 작업 폴더(저장소 밖)에만 있음 |
| 쓰는 사람 | 팀원 | 자동 시험 계정 하나. eClass 토큰은 넣지 않는다 |

스테이징에 올리기(저장소 폴더에서, 운영 연결을 건드리지 않게 프로젝트 ID를 지정):

```bash
VERCEL_ORG_ID=team_jatMGEBwbGEHKM7uzZHnQUF7 VERCEL_PROJECT_ID=prj_G00JGWPrPS0nlUFpe8ChNCdwvNkp vercel deploy --prod --yes
```

브라우저 자동 시험(`frontend/e2e/`, Playwright 1.64.1, Apache-2.0). 브라우저를 따로 내려받지 않고 PC의 Edge로 돈다. 시험 계정은 환경변수로만 받고, 주소에 `damoa-bice`가 들어 있으면 시작하지 않는다.

```bash
cd frontend
E2E_EMAIL=... E2E_PASSWORD=... E2E_SIGNUP_CODE=... npm run e2e
```

| 시험 | 확인하는 것 |
| --- | --- |
| 가입·로그인 → 올리기 → 내려받기 → 로그아웃 | 계정이 없으면 가입 코드로 가입, 있으면 로그인. 서버가 Blob 방식인지. 작은 텍스트 파일과 6MB 파일(Vercel 요청 한도 4.5MB보다 큼)을 화면의 "파일 고르기"로 올려 등록 응답 201, 크기 일치, 결과 카드 표시. 원본을 내려받아 바이트 비교. 로그아웃 뒤 로그인 화면이 나오고 원본 요청이 401 |
| 로그인 없이 API | `/api/auth/me`, `/api/files`, `/api/dashboard` 모두 401 |
| 화면 오류·연결 문제(11/19, `errors.spec.ts`) | 서버 응답을 브라우저에서 바꿔 끼워 만든다(서버 데이터는 그대로). 화면 하나가 예외를 내도 메뉴·검색창이 남고 '다시 시도'나 다른 화면으로 회복, 서버에 닿지 못함·5xx 평문·영어 기본 detail이 한국어 안내로, eClass가 토큰을 받지 않을 때 사이드바·설정 알림, 동기화 중 '과목 n/m'과 진행 막대 |

11/15 결과

- 첫 실행에서 실패: 화면이 서버 설정(`/api/config`)을 받기 전에 파일을 고르면 내 PC 방식(서버로 직접)으로 보내고, 배포 서버가 500을 냈다. 운영에서도 같은 일이 날 수 있었다. 고침: 올리기 전에 설정을 꼭 받아 두고 정한다(`frontend/src/upload/UploadContext.tsx`). 배포 서버는 직접 올리기를 500 대신 409 "새로고침한 뒤 다시"로 거절한다(`backend/app/api/files.py`, 테스트 추가)
- 고친 뒤 스테이징 재배포, 2개 모두 통과(15.5초)
- 같은 커밋(0de2d01)을 운영에도 배포. 운영 화면 번들 파일 이름(내용 해시)이 스테이징과 같고, 상태·설정·비로그인 401 응답 정상
- 시험 계정에는 eClass 과목이 없어 파일은 "분류 안 됨"으로 들어간다. 분류 자체는 내 PC 테스트(357개)와 `scripts/eval_folder_classification.py`로 본다
- 실행마다 시험 파일 약 6MB가 스테이징 Blob에 남는다(지우는 기능이 아직 없음)

## 하루 1회 자동 동기화

인수인계 9절 "하루 1회 이상". `vercel.json`의 `crons`가 매일 UTC 20시(한국 오전 5시)에 `GET /api/cron/daily-sync`를 부른다. 무료 요금제는 하루 한 번까지이고 그 1시간 안 아무 때나 온다(Vercel 문서 기준). 코드는 `backend/app/api/cron.py`.

같은 실행이 동기화를 마친 뒤 Blob 고아 실물 정리를 한 번 한다(11/19 검토 2번, `backend/app/api/files.py`의 `sweep_orphan_blobs`). `vercel` 라이브러리(이미 쓰는 의존성)의 `query_blobs`로 `u/` 아래 목록을 읽어, 올린 지 2시간이 지났고(11/20 재검토 4번에서 하루에서 줄임) 어느 `files.storage_key`도 가리키지 않는 실물을 `delete_blob`으로 지운다. Blob을 쓰는 서버에서만 돌고, 실패해도 동기화 응답은 그대로이며 다음 날 다시 한다. 지운 수는 응답의 `orphan_blobs_removed`와 서버 로그(수만, 경로·이름 없음)에 남는다. 내 PC 시험은 목록·지우기를 가짜로 바꿔 끼워 확인했고(`backend/tests/test_my_files.py`), 실제 Blob 목록으로는 아직 돌려 보지 않았다.

Vercel의 새 기능 Schedules(`schedules`, 시간대 지정 가능)로 먼저 만들었으나, 11/15 스테이징에서 등록됐는지 확인할 방법이 없었다(설치된 CLI 59.10에 명령이 없고 프로젝트 정보에도 안 나옴). 그래서 목록 확인(`vercel crons ls`)과 수동 실행(`vercel crons run`)이 되는 Cron Jobs로 바꿨다. Vercel 문서는 Cron Jobs를 나중에 Schedules로 옮긴다고 한다.

- 인증: Vercel이 `Authorization: Bearer <CRON_SECRET>`을 붙여 보낸다. 값이 없으면 503, 다르면 401이고 아무것도 하지 않는다. 사람이 부르는 API가 아니다
- 대상: eClass 토큰을 저장한 사용자 모두(비밀번호 없는 옛 계정, 연동 해제, 다른 학교 주소 제외). 마지막 동기화가 오래된 순
- 범위: 이번 학기(수동 "이번 학기 동기화" 버튼과 같은 함수). 그 전 6시간 안에 직접이든 자동이든 동기화했으면 건너뛴다(처음 20시간이었으나 11/16 운영 첫 실행에서 전날 밤 직접 동기화한 사용자가 건너뛰어져, 최재원 결정으로 6시간으로 줄임). 이미 진행 중이면 건너뛴다
- 시간: 함수 한 번은 300초면 끊기므로 150초가 지나면 새 사용자를 시작하지 않고 다음 날로 미룬다(한 사람 이번 학기 동기화 실측 13.6초라 팀 규모에서는 모두 들어간다)
- 겹침: 같은 일정이 두 번 와도 PostgreSQL advisory lock으로 한 번만 돈다. 잠금은 전용 연결 하나에 걸고 같은 연결에서 푼다(세션에 걸면 commit 때 연결이 풀로 돌아가 다른 연결에서 풀려다 실패한다는 것을 11/15 검토에서 찾음)
- 기록: `sync_runs.details.trigger = "auto"`. 설정 화면에 "자동 이번 학기 동기화 완료"처럼 보이고, 자동 동기화가 켜진 서버에서만 "매일 오전 5~6시 사이에…" 안내가 나온다(`GET /api/sync`의 `auto_sync`)
- 토큰을 풀 수 없으면(예: `SECRET_KEY`를 바꿈) 실패 기록을 남기고 연결 상태를 오류로 바꿔, 화면에서 토큰을 다시 넣게 한다
- 로그: 사용자 수와 결과 수만 남긴다(이메일·이름 없음)

11/15 스테이징 확인: `vercel crons ls`에 `/api/cron/daily-sync  0 20 * * *` 등록. `vercel crons run /api/cron/daily-sync`로 Vercel이 직접 부르게 하자 서버 로그에 결과 요약(대상 0명)이 남음, 즉 Vercel이 `CRON_SECRET`을 붙여 보냈고 백엔드까지 닿음. 직접 부른 결과: `GET /api/cron/daily-sync`가 헤더 없음 401, 틀린 값 401, 맞는 값 200(시험 계정에는 eClass 토큰이 없어 대상 0명, 0.8초). 실제 eClass를 부르는 자동 동기화는 내 PC 테스트(가짜 eClass 어댑터 13개)로만 확인했다. 운영에서 처음 도는 것은 배포 다음 날 오전 5~6시다.

11/16 운영 배포: `CRON_SECRET`을 Claude가 무작위로 만들어 넣음(최재원 요청, 값은 아무 데도 출력하지 않음). 배포 뒤 `/api/cron/daily-sync`가 비밀값 없이 401(값이 없으면 503), `vercel crons ls`에 `0 20 * * *` 등록, 화면 번들이 스테이징과 같음.

11/16 운영에서 `vercel crons run`으로 한 번 실행(최재원 요청): 응답 200, 대상 1명(eClass 토큰을 저장한 사용자), 1명 모두 "20시간 안에 동기화함"으로 건너뜀, 0.2초. 그래서 실제 eClass 호출까지는 이 실행으로 확인되지 않았다. 운영 기록은 `vercel logs https://damoa-bice.vercel.app --since 1h --json`으로 보인다(주소 없이 `vercel logs`만 하면 "기록 없음"으로 나옴).

## 지표 화면과 사용 통계(11/16)

배포 설정(Vercel 환경 변수)에 넣는다. 둘 다 비워 두면 지표 화면은 아무도 볼 수 없고, 사용 통계는 보내지 않는다(`docs/metrics.md`).

- `ADMIN_EMAILS`: 지표 화면(`/metrics`)을 볼 사람의 이메일, 쉼표로 구분. 대소문자는 가리지 않는다
- `AMPLITUDE_API_KEY`: Amplitude 프로젝트(EU 데이터 센터)의 브라우저 키. 공개 키라 화면에 내려 주지만 저장소에는 적지 않는다. 운영 프로젝트에만 넣고 스테이징에는 넣지 않는다(시험 계정의 기록이 섞이지 않게)
- 새 마이그레이션 `f6a7b8c9d0e1`(사용자 표에 동의 칸 2개)은 배포 서버가 뜰 때 자동으로 올라간다

## 파일럿 운영 설정값(11/19 결정 11)

배포 설정(Vercel 환경 변수)에서 바꿀 수 있다. 넣지 않으면 아래 기본값을 쓴다. 마이그레이션은 없다.

- `STORAGE_LIMIT_BYTES`(기본 `209715200` = 200MB): 1인 저장 상한. 한 사용자의 실물 있는 파일(내가 올린 자료, 옛 판·백업본, 증빙
  파일) 크기 합. eClass 제출물은 본문만 받으므로 0으로 센다. 바로 올리기(`POST /api/files`)는 받은 크기로, Blob 경로는 업로드 토큰을
  줄 때(남은 칸이 없으면 거절하고, 토큰이 올릴 수 있는 최대 크기를 남은 칸으로 줄임) 미리 막고 등록(`/api/files/register`) 때 다시
  확인한다. 등록 때 넘으면 방금 올라간 실물을 Blob에서 지우고 거절한다. 사용자는 설정 화면 '내가 쓴 용량'에서 큰 파일을 지울 수 있다
- Blob 실물이 상한 밖에 쌓이지 않게(11/19 검토 2번, 설정값 아님): 등록을 거절하는 모든 경로(내 자료·수상 사진·증빙)가 받은 실물을 지운다.
  다만 그 경로를 이미 어느 `files` 행이 쓰면(이미 등록한 내 파일의 경로를 다시 보낸 경우) 지우지 않는다(11/20 재검토 6번).
  업로드 토큰은 사용자마다 한 시간에 300개까지(`backend/app/api/files.py`의 `BLOB_TOKENS_PER_HOUR`, 넘으면 429). 올리고 등록하지 않은
  실물은 아래 하루 1회 작업이 지운다. 화면은 수상 사진·증빙을 Blob에 올리기 전에도 남은 칸을 확인하고, 올리기가 실패하면 용량을 다시 읽어
  넘쳤으면 "저장 공간 … 설정에서 안 쓰는 파일을 지워 주세요"를 보인다(11/19 검토 4번)
- 업로드 토큰과 아직 등록되지 않은 양(11/20 재검토 4번, 설정값 아님). 토큰은 15분만 유효하다(`blob_store.CLIENT_TOKEN_SECONDS`, 1시간에서
  줄임, 정한 값: 50MB를 느린 망(어림 1Mbps)에서 올려도 7분 남짓). 발급마다 `event_logs`의 `blob.token_issued`에 `max_bytes`(바이트 수)를
  남기고, 상한 확인과 기록은 사용자별 잠금(PostgreSQL advisory lock) 안에서 한다.
  - 경로는 고유 경로 `u/<내 id>/<32자리 16진수>/<이름>`만 받는다. 화면(`frontend/src/api/client.ts`의 `blobPath`)이 파일마다 새 16진수를
    만든다. 무작위 꼬리 없이, 덮어쓰기 금지로 토큰을 만들어 토큰 하나에 실물 하나만 생긴다. `clientPayload`의 `{"size": 바이트}`를 토큰
    최대 크기로 쓰고, 아직 등록되지 않은 양을 쓴 양에 더해 남은 칸을 셈한다. 넘으면 413 "…아직 등록되지 않은 파일 N MB가 있어…".
    토큰마다 이렇게 센다(`files._recent_tokens`). 아직 유효한 토큰(15분 안)은 그 경로에 `files` 행이 없으면 센다. 등록했다가 지웠거나
    등록이 거절돼 실물을 지운 경로도 같은 토큰으로 다시 올릴 수 있으므로 센다. 끝난 토큰은 그 경로에 행이 있으면 빼고(쓴 양에 잡힘),
    없으면 발급 뒤 30분(`files.ABSENT_AFTER`, 유효 15분 + 여유 15분, 정한 값)부터 그 사용자 경로(`u/<내 id>/`) 목록을 한 번 읽어 실물이
    없으면 빼고, 2시간(`ORPHAN_MIN_AGE`)이 지난 실물이면 지운 뒤 뺀다. 여유는 끝나기 직전에 시작한 느린 올리기가 목록을 읽은 뒤에 끝날
    수 있어서 둔다(Blob 서버가 토큰을 언제 확인하는지는 확인하지 못함). 2시간보다 어린 실물은 다른 파일을 올리는 중인 묶음일 수 있어
    계속 센다. 목록·지우기에 실패하면 계속 센다. 뺀 토큰은 발급 기록에 `settled`를 단다. 그래서 한 사용자가 등록 없이 쌓아 둘 수 있는
    양은 언제나 남은 칸 안이다(하루 1회 정리를 기다리지 않음). 거절·지우기 뒤 다시 올릴 때 막히는 시간은 길어야 30분이고, 남은 칸이
    넉넉하면 막히지 않는다.
  - 등록 거절·내 파일 지우기·끝난 토큰 정리가 실물을 지울 때는 files 쓰기 잠금을 잡고 '쓰는 행 없음'을 확인한다
    (`files.remove_unused_blobs`). 같은 경로를 등록하던 다른 요청의 행(commit 전)을 보지 못하고 지우면, 행은 있고 실물은 없는 경로에
    유효한 토큰으로 다시 올린 실물이 상한에서 영영 빠졌기 때문이다(11/20 검증). 하루 1회 정리는 2시간 넘은 실물만 보므로 잠그지 않는다.
  - 한계: 묶음 하나(최대 200MB)를 2시간 넘게 올리는 아주 느린 망(어림 200kbps 이하)이면, 묶음 뒤쪽 파일의 토큰을 받을 때 앞쪽의
    2시간 넘은 실물을 고아로 지워 그 묶음 등록이 읽기 실패로 거절될 수 있다. 배포 직후 이미 열려 있던 탭은 옛 화면이라 올리기가
    "로그인 상태를 확인하고…"로 실패할 수 있다. 배포 뒤에는 열린 탭을 새로 고친다.
  - 옛 꼴 `u/<내 id>/<이름>`(무작위 꼬리)은 400으로 거절한다. 토큰 하나로 실물을 여러 개 만들 수 있고 올라간 경로를 토큰과 이어 볼 수
    없어 상한을 지키지 못하기 때문이다. 배포 직후 옛 화면 번들을 쓰는 사람은 "화면이 옛 판입니다. 새로 고친 뒤 다시 올려 주세요"를 본다.
  - 토큰 단계의 거절(429 한 시간 상한, 413 저장 공간, 401)은 화면이 서버 문구를 그대로 보인다. 화면이 라이브러리의 `upload()` 대신
    토큰을 직접 받고 `put()`으로 올리기 때문이다(`upload()`는 토큰 요청이 실패하면 상태를 버리고 영어 오류만 던짐, 11/20 재검토 5번).
    묶음 도중 한 파일이 실패하면 앞서 올라간 실물은 등록되지 않은 채 남고 아래 고아 정리가 지운다.
  - 고아 실물 정리의 최소 나이는 하루에서 2시간으로 줄였다(`my_files.ORPHAN_MIN_AGE`, 정한 값). 정리 작업이 하루 1회라 고아는 길면 하루
    남짓 남는다
- 원본 열기(`GET /api/files/{id}/content`)는 `Cache-Control: private, no-cache`와 `ETag`를 준다(11/19 검토 5번). ETag는 파일 id에 이름·형식·
  내용 해시로 만든 짧은 해시를 붙인다(11/20 재검토 3번: 304에는 파일 이름 머리말이 없어, id만 쓰면 '둘 다 남기기'로 이름을 바꾼 뒤에도
  옛 이름으로 저장됐다). 주소 입력·링크 클릭 같은 일반 이동에서는 브라우저가 열 때마다 서버에 묻고, 서버는 로그인·소유를 확인한 뒤 같은
  판이면 304로 답한다. 그래서 로그아웃했거나 지운 파일은 캐시가 남아 있어도 이 이동으로는 다시 열리지 않는다(401·404). 뒤로·앞으로
  이동과 닫은 탭 다시 열기는 브라우저가 묻지 않고 캐시를 쓰므로(no-cache로 못 막음), 로그아웃 응답(`POST /api/auth/logout`)이
  `Clear-Site-Data: "cache"`로 이 출처의 HTTP 캐시를 지운다(11/20 재검토 2번). 화면 번들도 같은 출처라 함께 지워져 로그아웃 뒤 첫 화면은
  번들을 다시 받는다. 실제 브라우저로 닫은 탭 다시 열기를 해 보지는 않았다
- `AI_DEMO_RESERVE_USD`(기본 `5`): 한 달 AI 예산 중 시연 몫. 관리자(`ADMIN_EMAILS`)와 시연 계정만 쓴다(`docs/ai-tools.md`)
- `PRICE_PLANS`(기본 비움): 요금 안내 시안(결제 없음)의 요금안 JSON 목록. 비우거나 형식이 틀리면 기본 시안 3개를 쓴다. 형식은 `docs/feedback.md` 2절
- 내 파일 지우기(`DELETE /api/files/{id}`)는 Blob 실물을 `vercel` 라이브러리(이미 쓰는 의존성)의 `delete_blob`으로 지운다.
  `BLOB_READ_WRITE_TOKEN`이 지우기 권한도 가진다. 실물을 지우지 못해도 DB 행은 지우고 `event_logs`에 `file.deleted`(`blob_failed`)를 남긴다.
  운영에서 실제로 지워지는지는 아직 확인하지 않았다(스테이징 자동 시험 `frontend/e2e/storage.spec.ts`로 볼 수 있음)

## 11/21 운영 배포(1~8번 묶음)

최재원이 '운영에 배포'라고 한 뒤 저장소 폴더에서 `vercel deploy --prod`로 올렸다(커밋 4a043da, 배포 `damoa-ob32iz5ox`). 바로 전 운영 배포는 `damoa-dqiluq4dw`(되돌릴 때 `vercel rollback`이나 대시보드에서 그 배포를 다시 운영으로).
- 확인(로그인하지 않고): 화면 번들 파일 이름이 스테이징과 같음(`index-Bp0oqjzv.js`), `/api/auth/me` 401, `/api/privacy` 응답(새 API, 문의 연락처 null, 사용 통계 켜짐), 없는 계정으로 로그인 시도 401(사용자 표의 새 칸까지 읽으므로 마이그레이션이 끝났다는 뜻. 마이그레이션이 실패하면 서버가 뜨지 않아 모든 요청이 500), 없는 공개 주소 404, 비로그인 Blob 토큰 401, 비밀값 없는 cron 401. 서버 로그에 오류 없음.
- 마이그레이션: 운영 DB가 `b8c9d0e1f2a3`에서 `d5e6f7a8b9c0`까지 올라감(시작 줄을 로그에서 확인, 끝까지 간 것은 위 응답으로 확인).
- 배포 뒤 할 일과 알아 둘 것:
  - 배포 전에 열려 있던 탭은 새로 고쳐야 올리기가 된다(Blob 경로 규칙이 바뀜, 옛 화면은 400).
  - 기존 팀원은 다음 로그인 때 개인정보 처리 안내 동의 화면을 한 번 지난다.
  - 문의 연락처(`PRIVACY_CONTACT`)가 비어 있어 파일럿 가입 코드는 아직 받지 않는다. 외부 참가자를 받으려면 `PILOT_SIGNUP_CODE`(12자 이상)와 `PRIVACY_CONTACT`를 운영에 넣고 다시 배포한다.
  - 회의 시안은 팀원 계정에서 '회의 시안' 화면으로 켜야 보인다(파일럿·시연에는 보이지 않음).

## 11/26 스테이징 배포(11/25 회의 기능)

최재원이 '스테이징에'라고 한 뒤 커밋 a48052f를 스테이징에 올리고, 확인하며 고친 0219625를 다시 올렸다. 운영에는 올리지 않았다.
- 마이그레이션: 스테이징 DB(PostgreSQL)가 `d5e6f7a8b9c0`에서 `e6f7a8b9c0d1`(프로젝트 = 과목), `e7f8a9b0c1d2`(파일 처리 단계), `f8a9b0c1d2e3`(합치기)까지 올라감(서버 로그). 오류 로그 없음.
- 로그인 없이: 상태 정상, 새 API(처리 상태·출제 암시·프로젝트) 401, AI 학습 도구 `/api/ai/status` 404, Whisper 실행 파일(`ort-wasm-simd-threaded.asyncify-*.wasm`, 26.9MB)이 우리 도메인에서 `application/wasm`으로 나감.
- 시험 계정: 예전 계정 정보가 작업 폴더에서 사라져, 최재원 승인으로 스테이징 `SIGNUP_CODE`를 새 무작위 값으로 바꾸고 다시 배포한 뒤 새 시험 계정을 만들었다. 값은 Claude 작업 폴더(저장소 밖)에만 있다.
- 로그인해서 본 것(같은 PC의 내장 브라우저, WebGPU):
  - 프로젝트를 제목만으로 만들면 과목으로 생기고 사이드바 '프로젝트' 묶음에 보임. AI 학습 도구 메뉴는 없음
  - 83초 시험 녹음을 '파일 고르기'로 넣음 → 모델 393MB 받기 포함 100초 만에 받아 적어 `전사본.txt`만 올라감(녹음은 안 올라감) → 내가 만든 프로젝트 과목으로 자동 분류 → 규칙 카드 5개(스테이징은 AI 키가 없어 AI 판단 없음) → 프로젝트 화면 '출제 암시' 탭에 카드가 보임
  - 찾아 고친 것: 프로젝트 화면에 '출제 암시' 탭이 없었음, 모델 받기 크기 안내가 실측(393MB)과 달랐음
- 남긴 것: 시험 계정에 시험 녹음 파일(`lecture-test.wav`, 3.6MB)이 평범한 파일로 남아 있다. 화면이 같은 출처에서 녹음을 받게 하려고 올린 것이다(내장 브라우저가 https 화면에서 이 PC의 주소로 받는 것을 막음).
- 아직 못 본 것: 실제 Claude로 필기 인식·출제 암시 판단(스테이징에 API 키 없음), 일괄 내려받기(수업 과목이 없는 시험 계정), 휴대폰 화면.

## 11/29 스테이징 배포(파일럿 eClass, 모음)

커밋 00697a0(82eff3b 파일럿 eClass 연결 + 00697a0 모음). 서버가 뜨며 마이그레이션 `a9b0c1d2e3f4`(courses.collection_type)를 올렸다.
- 로그인 없이: `/api/health` ok(db ok, 0.69~0.82초), `POST /api/collections` 401, `/api/privacy`의 판 `2026-11-29`.
- 자동 시험(스테이징 시험 계정): `home.spec.ts`·`upload.spec.ts` 11개 통과(44.8초). 판이 바뀌어 로그인 뒤 다시 동의 화면이 나오고, 시험이 동의한 뒤 이어 감.

## 11/29 운영 배포(기능 동결)

11/28 회의 결정대로 최재원이 '운영에 배포 후 팀원이 운영에서 점검'을 골라, 커밋 9fa9416을 `vercel deploy --prod`로 올렸다(배포 `damoa-48dy464fq`, 빌드 26초). 바로 전 운영 배포는 11/21의 `damoa-ob32iz5ox`(되돌릴 때 그 배포를 다시 운영으로. 단 마이그레이션은 되돌려지지 않는다).
- 들어간 것: 11/21 뒤 커밋 전부(프로젝트 = 과목, 파일 처리, 여러 곳에 속하게, 일괄 내려받기, 거르기, 타임라인 시안), 11/29 파일럿 eClass 연결, 모음, 외부 AI용 글 내보내기, 이미 정리된 폴더 올리기, 새 프로젝트로 묶기 제안. 운영 DB 마이그레이션 4개(`e6f7a8b9c0d1`, `e7f8a9b0c1d2`, `f8a9b0c1d2e3`, `a9b0c1d2e3f4`).
- 확인(로그인하지 않고): `/api/health` ok(0.71~0.76초), 화면 번들 이름이 스테이징과 같음(`index-CGz1Kvv4.js`), `/api/terms`·`/api/group-suggestions`·`POST /api/collections` 401, 없는 계정 로그인 401, `/api/privacy` 판 `2026-11-29`(문의 연락처 null).
- 스테이징 자동 시험: `home`·`upload`·`download-bundle`·`decision` 19개 중 15개 통과, 1개 건너뜀, 3개 실패. 실패 3개는 스테이징 시험 계정에 수업 과목이 없고 시험이 만든 프로젝트만 있어 파일이 프로젝트(주차 없음)로 들어간 탓이다. 같은 시험이 합성 수업 과목이 있는 내 PC DB에서는 5개 모두 통과했다(같은 커밋).
- 문의 연락처: 최재원 결정으로 `PRIVACY_CONTACT`에 최재원 이메일을 넣고 다시 배포했다. `/api/privacy`의 contact에 나온다.
- 파일럿 가입 코드: 최재원 요청으로 Claude가 무작위 20자 코드를 만들어 `PILOT_SIGNUP_CODE`에 넣고 다시 배포했다(값은 Claude 작업 폴더에만, 저장소에 적지 않음). 계정을 만들지 않는 요청(코드는 맞고 이메일 형식이 틀린 가입)이 '이메일 주소 형식이 아닙니다'에서 멈춰, 코드 검사와 '파일럿 가입 받는 중' 검사를 통과함을 확인했다. 파일럿이 끝나면 지운다. 운영 `ANTHROPIC_API_KEY`는 11/17에 넣은 값이라 살아 있는지 로그인 없이는 볼 수 없다(팀원 점검에서 필기 인식이 되는지로 본다).

## 11/29 오전 운영 배포(화면 다듬기)

최재원 요청으로 팀원 점검 전에 11/29 새벽 화면 다듬기(커밋 ec16436~317daac, `docs/ux-2026-11-29.md`)를 운영에 올렸다(배포 `damoa-htxoq8rtx`, 10:57 시작, Ready). 바로 전 운영 배포는 `damoa-48dy464fq`. 새 마이그레이션은 없다.
- `vercel deploy --prod --yes`만으로는 'Not authorized'로 멈췄고, `--scope team_jatMGEBwbGEHKM7uzZHnQUF7`를 붙이니 올라갔다(로그인 계정은 그대로).
- 확인(로그인하지 않고): `/api/health` 200, `GET /api/group-suggestions`·`POST /api/group-suggestions/collection` 401(새 경로가 있음), 화면 번들 `index-DoMVTiRK.js`에 '새 모음으로'·'직접 만듦'·'주차 없이 넣습니다' 문구가 들어 있음. 배포 뒤 요청 기록에 오류 없음.
- 점검표 Claude 문서의 묶기 제안·모음·폴더 올리기·휴대폰 항목을 새 화면에 맞춰 고쳤다.

## 12/2 스테이징·운영 배포(12/1 회의 반영)

12/2 최재원 선택 '되는 대로 운영에'(`docs/plan-2026-12-02.md`). 커밋 9800228까지를 스테이징(damoa-staging-crj3t8ii4)과 운영(damoa-qy1flsxdz, dpl_q4pWeYVxvy4QGWeGQhS1mpxLUZGP)에 올렸다. 바로 전 운영 배포는 11/29의 `damoa-htxoq8rtx`.
- 들어간 것: 과목 화면 종류 세 구역(자료 종류 칸, 강의안 붙이기, 출제 예상 구역), 비슷한 판 모아 보기, 모음 관련 과목·모음에도 넣기, 사이드바 접기, 홈 2주 일정표, 가로 학기 타임라인(기본 화면), 필기 인식 강조·그림 자르기·주제별 정리본, 글 내보내기 주차 단위 고르기.
- 운영 DB 마이그레이션 2개: `b0c1d2e3f4a5`(files.material_kind, collection_files), `b1c2d3e4f5a6`(file_texts.enrich_layout). 서버가 뜨며 올렸고 `/api/health` db ok.
- 시험: 백엔드 1067개 통과. 내 PC 합성 DB에서 화면 시험 28개 통과(4개 원래 건너뜀). 스테이징 시험 계정으로 11개 통과, 10개 건너뜀, 1개 실패(home:114, 시험 계정에 수업 과목이 없어 11/29에도 같음).
- 확인(로그인하지 않고): 운영 `/api/health` ok, 새 경로(`PUT /api/files/{id}/material-kind`, `GET /api/courses/{id}/focus`) 401, 화면 번들에 '출제 암시와 출제 예상'·'사이드바 접기'·'가로로'·'주제별 정리'·'주차 범위' 문구. 배포 뒤 요청 기록에 오류 없음.
- 인터뷰(팀원이 각자 한 명씩)는 아직 시작하지 않았다.

## 12/2 오후 운영 배포(과목 화면 칸반)

최재원 지적으로 과목 화면을 세 열 칸반으로 다시 짠 것(`docs/plan-2026-12-02.md` '과목 화면 다시 짜기', 커밋 d3cbf41)을 스테이징(damoa-staging-bn1h41whn)과 운영(damoa-6bfa0cvkj)에 올렸다. 새 마이그레이션 없음.
- 시험: 백엔드 1068개 통과. 내 PC에서 과목 화면 시험 10개를 새로 쓰고 판단 창·내려받기·타임라인·홈·모음 시험과 함께 통과. 스테이징은 home:114 하나 실패(시험 계정에 수업 과목이 없어 전부터 같음).
- 확인(로그인하지 않고): 운영 `/api/health` ok, 화면 번들에 '과목 자료 손보기'·'볼 열'·'강의안 항목에서 떼기' 문구.

## 12/4 스테이징 배포(과목 통합 노트)

12/4 교수님 면담의 단권화(`docs/course-notes.md`, 커밋 7be7bd5)를 스테이징(damoa-staging-4rppxnqpl, dpl_dkPb85NRHjPCib86y7AbWeMyLqwf)에 올렸다. 운영에는 올리지 않았다.
- 마이그레이션 `c2d3e4f5a6b7`(course_notes, note_sections, note_blocks). 서버가 뜨며 올렸고, 시험 계정으로 노트를 읽고 쓴 것으로 표가 생긴 것을 확인했다.
- 시험: 백엔드 1078개 통과. 내 PC(가짜 AI)에서 쓰기, 다시 쓰기, 고치기, 붙여넣기, 기말 노트의 중간 노트 참고 이동, 자료 탭, 휴대폰 폭을 화면으로 확인.
- 확인(로그인하지 않고): `/api/health` ok(0.68~0.80초), `GET /api/courses/{id}/notes`·`PATCH /api/note-blocks/{id}` 401, 화면 번들 `index-CVr4K90U.js`에 '통합 노트'·'AI 답 붙여넣기'·'필기로 더해짐'·'그 뒤 새 자료' 문구. 배포 뒤 요청 기록에 오류 없음.
- 시험 계정으로 실제 쓰기 한 번: 프로젝트 과목 '자료구조 스택과 큐 스터디'(범위 안 파일 30개). 시작 0.68초, 묶음 하나 10.9초, 단원 5개·문단 8개, 모든 문단에 출처, '녹음에서 강조' 3개와 '필기로 더해짐' 1개가 붙음.

## 12/4 밤 운영 배포(과목 통합 노트)

최재원 요청 '운영에 올려'로 스테이징과 같은 커밋(4901fba, 기능은 7be7bd5)을 운영에 올렸다(배포 `damoa-fvisip8y8`, dpl_9v8gHCcTtsPUmXVpgXY4oFrKguh4). 바로 전 운영 배포는 12/2 오후의 `damoa-6bfa0cvkj`(되돌릴 때 그 배포를 다시 운영으로. 단 마이그레이션은 되돌려지지 않는다).
- 운영 DB 마이그레이션 `c2d3e4f5a6b7`(course_notes, note_sections, note_blocks). 서버가 뜨며 올렸다. 마이그레이션이 실패하면 서버가 뜨지 않는데 `/api/health`가 db ok로 답했다. 새 표를 실제로 읽는 것은 로그인이 필요해 확인하지 않았다(팀원이 운영에서 노트를 한 번 열어 보면 확인된다).
- 확인(로그인하지 않고): `/api/health` ok(0.76~1.14초), `GET /api/courses/{id}/notes`·`PATCH /api/note-blocks/{id}`·`POST /api/note-sections/{id}/blocks` 401, 화면 번들 이름이 스테이징과 같음(`index-CVr4K90U.js`), 번들에 '통합 노트'·'AI 답 붙여넣기'·'필기로 더해짐'·'그 뒤 새 자료' 문구. 배포 뒤 요청 기록에 오류 없음.

## 아직 확인하지 못한 것

- GitHub 자동 배포: Vercel 계정에 GitHub 로그인 연결이 없어 연결하지 못함. 지금은 `vercel deploy --prod`로 올린다
