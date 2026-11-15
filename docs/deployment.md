# 배포 (Vercel)

11/15 결정(최재원): 팀원이 인터넷 주소로 쓰도록 Vercel에 배포한다. DB는 Neon(PostgreSQL), 올린 파일은 Vercel Blob(비공개). 팀원별 로그인(가입 코드), 각자 자기 eClass 토큰.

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

아래 명령은 저장소 폴더(`damoa`)에서 PowerShell로 한다. 값이 비밀인 것(토큰·비밀값·가입 코드)은 직접 넣는다.

1. 프로젝트 만들기: `vercel link` → 새 프로젝트 `damoa` 만들기. GitHub 저장소를 연결하면 main에 올릴 때마다 자동 배포된다.
2. DB: `vercel integration add neon` (Vercel Marketplace의 Neon 무료 요금제. `DATABASE_URL` 등이 프로젝트 환경변수로 들어간다)
3. 파일 저장소: `vercel blob create-store damoa-files --access private` 후 프로젝트에 연결. 업로드 토큰을 만들려면 저장소의 읽기·쓰기 토큰(`vercel_blob_rw_`로 시작)이 `BLOB_READ_WRITE_TOKEN` 환경변수로 있어야 한다. 연결로 `BLOB_STORE_ID`만 들어왔으면 Vercel 대시보드의 저장소 화면에서 토큰을 복사해 `vercel env add BLOB_READ_WRITE_TOKEN production`으로 직접 넣는다. 없으면 서버는 Blob 방식을 끈다(그때는 4.5MB 넘는 파일을 올릴 수 없다)
4. 환경변수(Production)
   - `SECRET_KEY`: `backend\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(48))" | vercel env add SECRET_KEY production`
   - `SIGNUP_CODE`: `vercel env add SIGNUP_CODE production` 후 12자 이상의 가입 코드를 직접 입력. 팀원에게만 알린다
   - `APP_ENV`: `vercel env add APP_ENV production` 후 `production`
5. 배포: `vercel deploy --prod`
6. 접속해서 가입 → 설정에서 내 eClass 토큰 → 전체 학기 가져오기

## 지켜야 할 것

- 가입 코드는 팀원에게만. 인수인계 4.5: 사용자에게 토큰 발급을 요구하는 방식은 Instructure API 정책 위반이고 프로토타입은 팀원 본인 계정 한정이다. 팀 밖으로 가입을 열면 이 정책에 걸린다.
- `SECRET_KEY`를 바꾸면 모두 로그아웃되고, 저장된 eClass 토큰을 풀 수 없어 각자 다시 넣어야 한다.
- 내 PC에서 `vercel deploy`로 올릴 때는 `.vercelignore`가 `backend/.env`, `*.db`, `backend/storage/`를 뺀다. 새 비밀 파일을 만들면 여기에도 넣는다.
- 무료 요금제 한도(11/15 문서 기준, 실측 아님): Neon 저장 0.5GB, Blob 저장 1GB.

## 아직 확인하지 못한 것

- 실제 Vercel에서 서비스 두 개 구성이 그대로 빌드되는지(내 PC에서는 테스트와 빌드, Vercel CLI에 든 Python 분석기로 requirements.txt 읽기만 확인)
- Blob 올리기 전체 흐름(내 PC에서는 Blob을 쓰지 않아 가짜로 시험하고, 토큰 형식만 SDK와 대조)
- 전체 학기 동기화가 300초 안에 끝나는지(내 PC 실측 49초)
