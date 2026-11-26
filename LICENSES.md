# 라이선스 기록

인수인계 10절의 요청 5 "사용하는 모든 의존성의 라이선스와 상업적 이용 가능 여부"에 대한 기록입니다.

교수님 기준(인수인계 3절 7항, 8절)은 두 가지입니다. 아파치·MIT 외 제한적 라이선스는 가차 없이 감점하고, 뒷받침 없는 주장은 부정적 신호로 봅니다. 그래서 이 문서의 라이선스 표기에는 모두 근거가 있습니다.

- 설치된 패키지의 메타데이터를 도구로 뽑은 원자료 (`docs/licenses/*.json`)
- npm 레지스트리 조회 결과 (`npm view <패키지> license`)
- 공식 문서 (표마다 URL 기재)

확인하지 못한 항목은 **출처 확인 필요**로 표시했습니다.

**확인일: 2026-10-29.** 의존성을 바꾸면 `scripts/check_licenses.py`를 다시 실행하고 이 문서를 고칩니다(6절).

---

## 0. 한눈에 보기

- **직접 의존성 30개가 전부 MIT·BSD·Apache-2.0입니다(cryptography는 Apache-2.0 OR BSD-3-Clause 중 선택).** 백엔드 런타임 12, 백엔드 개발 2, 프론트 런타임 8, 프론트 개발 8입니다(11/14 pypdf, 11/15 cryptography·vercel-blob·@vercel/blob·@playwright/test, 11/16 anthropic·@amplitude/analytics-browser·pdfjs-dist·fflate 추가).
- 간접 의존성까지 합치면 Python 54개(런타임 45, 개발 전용 9), npm 런타임 42개입니다(11/15 기준). npm 개발용까지 합친 수는 `docs/licenses/npm-all.json`에 있습니다. npm은 package-lock 기준이며 다른 OS용 바이너리를 포함합니다.
  - 허용 목록 밖은 **MPL-2.0 두 종류**뿐입니다. 하나는 `certifi`(백엔드 런타임, 간접)이고 다른 하나는 `lightningcss`(프론트 빌드 도구, 간접)입니다. 검토 사유는 3.1, 3.2절에 있습니다.
- 사용자 브라우저로 배포될 수 있는 프론트 런타임 패키지 62개(이 PC 기준, 11/17)는 **MIT 51, Apache-2.0 7, ISC 3, 0BSD 1**입니다(2.4절). 이 중 `@napi-rs/canvas`처럼 Node에서만 쓰는 것은 화면 번들에 들어가지 않습니다. 번들에는 빌드 도구가 넣는 작은 코드 조각(vite의 modulepreload 폴리필, rolldown의 CommonJS 런타임 도우미)도 들어가며 이것도 MIT입니다(3.4절).
- 강한 카피레프트(GPL·AGPL 등)와 라이선스 미확인 패키지는 **0개**입니다.
- 도식 라이브러리는 아직 설치 전입니다.
  - `@xyflow/react`는 MIT입니다.
  - **`mermaid`는 EPL-2.0 의존성(`elkjs`)을 끌고 오므로 쓰지 않을 것을 권장합니다** (3.5절).
- LLM은 아직 정하지 않았습니다. 후보 표는 4.5절에 있습니다.
  - Llama와 Gemma 1~3은 커스텀 제한 라이선스라 제외했습니다.
  - Gemma 4는 Apache-2.0으로 바뀐 것을 확인했습니다.
- `scripts/check_licenses.py` 실행 결과: **통과(종료 코드 0)**.

---

## 1. 정책

### 1.1 허용 목록

| SPDX | 이름 |
|---|---|
| MIT, MIT-0 | MIT License, MIT No Attribution |
| Apache-2.0 | Apache License 2.0 |
| BSD-2-Clause, BSD-3-Clause, 0BSD | BSD 계열 |
| ISC | ISC License |
| PSF-2.0, Python-2.0 | Python Software Foundation License |
| Unlicense, CC0-1.0 | 퍼블릭 도메인 헌정 |
| BlueOak-1.0.0 | Blue Oak Model License |
| PostgreSQL | PostgreSQL License |

판단 기준: 교수님이 말한 "아파치, MIT"와 같은 계열인 허용형(permissive) 라이선스만 허용합니다. 허용형은 저작권·라이선스 고지를 남기는 것 말고는 소스 공개나 같은 라이선스를 유지할 의무가 없고, 상업적으로 이용할 수 있습니다.

### 1.2 분류와 처리

| 분류 | 예 | 런타임 의존성 | 개발·빌드 전용 |
|---|---|---|---|
| 허용 | 1.1 목록 | 사용 | 사용 |
| 약한 카피레프트 | MPL-2.0, LGPL-\*, EPL-\* | **직접 의존성으로는 채택하지 않음.**<br>간접으로 들어오면 검토한 뒤 3절에 사유를 적고 스크립트 `REVIEWED`에 등록. 등록이 없으면 검사 실패 | 검토 후 3절에 기록 |
| 강한 카피레프트 | GPL-\*, AGPL-\*, SSPL-\*, EUPL-\*, OSL-\* | **금지** (검사 실패) | 원칙적으로 쓰지 않음. 불가피하면 3절에 기록 |
| 데이터·폰트 | CC-BY-\*, ODbL-\*, OFL-\* | 검토 후 기록. 등록이 없으면 검사 실패 | 검토 후 기록 |
| 미확인 | 메타데이터가 없거나 모호함, 추측값(`MIT*`) | **금지.**<br>라이선스 파일을 직접 읽고 근거와 함께 스크립트 `CLARIFICATIONS`에 등록 | 확인 후 기록 |

### 1.3 용어

- **런타임 의존성**
  - Python: `backend/requirements.txt`에서 시작해 의존성을 따라간 전체입니다. 설치된 메타데이터의 `Requires-Dist`를 환경 마커(OS, Python 버전, extras)까지 평가해 계산했습니다. 결과는 `docs/licenses/python-scopes.json`의 `runtime`에 있습니다.
  - npm: `license-checker-rseidelsohn --production`의 결과입니다(`npm-production.json`).
- **개발 전용**: `requirements-dev.txt`에만 있는 패키지와 그 하위 의존성, 그리고 npm `devDependencies`와 그 하위 의존성입니다.
- **배포 여부**: 다모아는 웹 서비스입니다.
  - 백엔드 코드와 Python 패키지는 우리 서버에서만 실행되고 사용자에게 사본이 넘어가지 않습니다.
  - 프론트 번들(`frontend/dist/`)은 사용자 브라우저로 전송되므로 **배포에 해당합니다.** 그래서 MIT 등의 고지 조건을 지켜야 합니다(3.4절).

---

## 2. 요약 — 직접 의존성

### 2.1 백엔드 (Python 3.13.3, `backend/requirements*.txt`)

라이선스 값은 `docs/licenses/python.json`(pip-licenses 5.5.5, `--from=all`)에서 License-Expression, License 메타데이터, 분류자 순서로 골랐습니다.

| 패키지 | 버전 | 라이선스 | 상업적 이용 | 용도 | 구분 |
|---|---|---|---|---|---|
| fastapi | 0.162.0 | MIT | 가능 | 웹 API 프레임워크 | 런타임 |
| uvicorn | 0.54.0 | BSD-3-Clause | 가능 | ASGI 실행 서버 (extras 없음) | 런타임 |
| SQLAlchemy | 2.1.6 | MIT | 가능 | ORM (동기) | 런타임 |
| alembic | 1.20.1 | MIT | 가능 | DB 마이그레이션 | 런타임 |
| pydantic-settings | 2.16.2 | MIT | 가능 | `.env` 설정 읽기 | 런타임 |
| httpx | 0.28.1 | BSD-3-Clause | 가능 | Canvas REST API 호출 | 런타임 |
| pg8000 | 1.31.6 | BSD-3-Clause | 가능 | PostgreSQL 드라이버 (LGPL인 psycopg 대신) | 런타임 |
| python-multipart | 0.0.32 | Apache-2.0 | 가능 | 파일 업로드 파싱 | 런타임 |
| pypdf | 7.1.0 | BSD-3-Clause | 가능 | 업로드한 PDF의 본문 추출(자동 분류). 하위 의존성 없음 | 런타임 |
| cryptography | 50.0.2 | Apache-2.0 OR BSD-3-Clause | 가능 | 사용자별 eClass 토큰 암호화(Fernet, 11/15 추가). 하위 의존성 cffi, pycparser | 런타임 |
| vercel-blob | 0.6.0 | MIT | 가능 | 배포 서버에서 올린 파일(Vercel Blob) 읽기(11/15 추가). 묶음 패키지 `vercel`(하위 20개)이 아니라 Blob만 설치 | 런타임 |
| anthropic | 2.3.0 | Apache-2.0 | 가능 | AI 학습 도구의 Claude API 호출(11/16 추가, 2026-10-23 배포본. 2주 규칙으로 2.4.0 이후는 쓰지 않음). 하위 의존성 docstring_parser·jiter·sniffio(새로 추가), httpx2·opentelemetry-api(이미 있음) | 런타임 |
| pytest | 9.2.0 | MIT | 가능 | 테스트 | 개발 |
| pip-licenses | 5.5.5 | MIT | 가능 | 라이선스 보고서 생성 | 개발 |

### 2.2 프론트엔드 (`frontend/package.json`, 설치 버전은 `package-lock.json` 기준)

| 패키지 | 버전 | 라이선스 | 상업적 이용 | 용도 | 구분 |
|---|---|---|---|---|---|
| react | 19.3.1 | MIT | 가능 | UI | 런타임 (번들 포함) |
| react-dom | 19.3.1 | MIT | 가능 | UI 렌더링 | 런타임 (번들 포함) |
| react-router-dom | 7.18.5 | MIT | 가능 | 화면 이동 | 런타임 (번들 포함) |
| @tanstack/react-query | 5.105.0 | MIT | 가능 | 서버 데이터 캐시 | 런타임 (번들 포함) |
| @vercel/blob | 2.8.2 | Apache-2.0 | 가능 | 배포 서버에서 브라우저가 Vercel Blob에 파일을 바로 올림(`upload()`만 화면 번들에 들어감). 업로드 토큰은 백엔드가 같은 형식으로 만든다. 11/15 추가. 하위 의존성 `zod`는 메모리 고갈 취약점(GHSA-mrhx-c7xc-m3w5) 때문에 `package.json` overrides로 4.6.7에 고정 | 런타임 |
| @amplitude/analytics-browser | 2.49.0 | MIT | 가능 | 사용 통계(기능 사용량, 11/16 결정: Amplitude, EU 서버, 동의한 사용자만). lite 빌드(`@amplitude/analytics-browser/lite`)만 쓰고, 동의하기 전에는 불러오지도 않는 별도 조각으로 빌드됨. 2026-10-30 배포본(2주 규칙. 2.49.1은 11/02 23:19 UTC 배포라 한국 시각으로 14일이 안 돼 제외). 하위 의존성 15개 MIT·Apache-2.0(web-vitals)·0BSD(tslib). 범위로 적힌 `tslib`·`@amplitude/analytics-connector`는 `package.json` overrides로 2.9.1·1.7.0에 고정(둘 다 2주 규칙을 지키는 가장 새 판) | 런타임 |
| pdfjs-dist | 6.5.438 | Apache-2.0 | 가능 | PC 로컬 폴더 후보(11/16): 브라우저에서 PDF 본문 앞부분을 뽑음. 로컬 폴더 화면에서만 불러오는 별도 조각과 작업용 파일(pdf.worker)로 빌드됨. 2026-11-01 배포본(2주 규칙). 선택 의존성 `@napi-rs/canvas`(MIT, Node에서 그림을 그릴 때만 씀, 화면 번들에 들어가지 않음)는 최신 1.1.1이 11/12 배포라 `package.json` overrides로 1.1.0(10/30)에 고정. 운영체제별 바이너리 패키지(`@napi-rs/canvas-<OS>`, MIT)가 하나씩 설치됨 | 런타임 |
| fflate | 0.8.3 | MIT | 가능 | PC 로컬 폴더 후보(11/16): 브라우저에서 DOCX·PPTX·HWPX(압축된 XML)를 풀어 본문 앞부분을 뽑음. 11/19부터 구형 HWP 구역의 원시 deflate도 풂(HWP의 OLE 복합 파일 읽기는 서버·브라우저 모두 직접 구현, olefile·pyhwp 같은 라이브러리 안 씀). 11/19부터 AI 산출물 내보내기에서 DOCX·HWPX와 과목 ZIP을 묶음(`zipSync`, 결정 8). 의존성 없음. 2026-05-16 배포본(최신 안정판). JSZip은 'MIT 또는 GPLv3' 이중 라이선스라 쓰지 않음 | 런타임 |
| @huggingface/transformers | 4.3.2 | Apache-2.0 | 가능 | 강의 녹음 받아 적기(11/26 결정: 사용자 브라우저에서 Whisper, `docs/enrich.md`). 작업용 스레드(`whisper.worker`) 조각에만 들어가 다른 화면 번들에는 없음. 2026-10-27 배포본(2주 규칙). 브라우저용 빌드(`transformers.web.js`)는 `onnxruntime-web`만 불러온다. Node 전용 의존성 `sharp`(Apache-2.0이지만 OS별 바이너리 `@img/sharp-libvips-*`가 LGPL-3.0)와 `onnxruntime-node`(MIT, 설치 때 바이너리를 받음)는 `package.json` overrides로 저장소 안 빈 패키지 `frontend/vendor-stubs/empty`(MIT, 우리가 만든 것)로 바꿔 설치하지 않는다. 하위 `@huggingface/tokenizers`(Apache-2.0), `@huggingface/jinja`(MIT, 0.5.13이 11/12 배포라 overrides로 0.5.11에 고정) | 런타임 |
| onnxruntime-web | 1.31.0-dev.20260914-8d85527a0 | MIT | 가능 | Whisper 모델 실행기(WebGPU, 없으면 CPU). transformers가 고른 판을 그대로 직접 의존성으로 고정해 실행 파일(`ort-wasm-simd-threaded.asyncify.wasm`, 약 27MB)을 우리 사이트가 내준다(외부 CDN을 쓰지 않음). 2026-09-14 배포본. 하위 `onnxruntime-common`(MIT), `protobufjs`와 `@protobufjs/*`(BSD-3-Clause), `flatbuffers`·`long`(Apache-2.0), `platform`(MIT), `guid-typescript`(ISC: MIT와 같은 허용형 문구) | 런타임 |
| vite | 8.3.5 | MIT | 가능 | 개발 서버·빌드 | 개발 |
| @vitejs/plugin-react | 6.1.2 | MIT | 가능 | Vite React 플러그인 | 개발 |
| typescript | 7.0.2 | Apache-2.0 | 가능 | 타입 검사 | 개발 |
| oxlint | 1.90.0 | MIT | 가능 | 린터 | 개발 |
| @types/node | 24.19.2 | MIT | 가능 | 타입 정의 | 개발 |
| @types/react | 19.3.0 | MIT | 가능 | 타입 정의 | 개발 (\*) |
| @types/react-dom | 19.3.0 | MIT | 가능 | 타입 정의 | 개발 |
| @playwright/test | 1.64.1 | Apache-2.0 | 가능 | 브라우저 자동 시험(`frontend/e2e`, 스테이징 대상). 하위 `playwright`·`playwright-core`도 Apache-2.0. 브라우저는 내려받지 않고 PC의 Edge를 쓴다. 11/15 추가 | 개발 |

(\*) `@types/react`와 `csstype`(MIT)은 `npm-production.json`에도 나옵니다.

- 이유: `@tanstack/react-query`가 `@types/react`를 선택적 peer 의존성으로 선언합니다. 그래서 package-lock.json에 `devOptional`로 기록됩니다.
- 두 패키지 모두 `.js` 파일이 0개이고 `.d.ts` 타입 정의만 있습니다(node_modules에서 확인). 따라서 빌드 결과물(`dist/`)에는 들어가지 않습니다.

### 2.3 한 번 실행한 도구 (프로젝트에 설치하지 않음)

| 도구 | 버전 | 라이선스 | 용도 | 근거 |
|---|---|---|---|---|
| license-checker-rseidelsohn | 5.0.1 | BSD-3-Clause | npm 라이선스 보고서 생성 (`npx`로 실행) | `npm view license-checker-rseidelsohn license`. 도구의 `--version` 출력은 4.4.2로 나오지만, npx 캐시에 받은 package.json의 버전은 5.0.1 |

### 2.4 전체 의존성(직접 포함) 요약

개수는 직접 의존성을 포함한 전체입니다. 괄호 안은 직접 + 간접입니다.

| 묶음 | 개수 | 라이선스 분포 |
|---|---|---|
| Python 런타임 | 45 (직접 12 + 간접 33) | MIT 21, BSD-3-Clause 13, Apache-2.0 4, Apache-2.0 AND BSD-3-Clause 1, Apache-2.0 OR BSD-3-Clause 1, MIT OR Apache-2.0 1, MIT-0 2, PSF-2.0 1, **MPL-2.0 1 (certifi)** |
| Python 개발 전용 | 9 (직접 2 + 간접 7) | MIT 5, BSD-3-Clause 2, BSD-2-Clause 1, Apache-2.0 OR BSD-2-Clause 1 |
| Python 기타 | 1 | pip 26.2.2 MIT (venv 설치 도구) |
| npm 런타임 | 62 (직접 8 + 간접 54) | MIT 51, Apache-2.0 7, ISC 3, 0BSD 1 (11/15 @vercel/blob, 11/16 @amplitude/analytics-browser·pdfjs-dist·fflate 추가. 이 PC(윈도우) 기준이고 `@napi-rs/canvas`의 운영체제별 패키지는 빌드하는 곳에 따라 하나가 바뀜) |
| npm 개발 | 88 (직접 8 + 간접 80) | MIT 49, Apache-2.0 25, ISC 1, BSD-3-Clause 1, **MPL-2.0 12 (lightningcss와 OS별 바이너리)** |

npm 개발 88개는 이 PC에 설치된 26개와 다른 OS용 선택 바이너리 62개를 합친 수입니다(11/15 @playwright/test와 하위 2개 추가). 62개는 package-lock.json의 license 필드로 확인했습니다.

Python 런타임 간접 의존성 (어디서 들어오는지는 `python-scopes.json` 기준):

| 패키지 | 버전 | 라이선스 | 요구하는 상위 패키지 |
|---|---|---|---|
| annotated-doc | 0.0.5 | MIT | fastapi |
| annotated-types | 0.8.0 | MIT | pydantic |
| anyio | 4.15.1 | MIT | httpx, starlette |
| asn1crypto | 1.5.1 | MIT | scramp |
| cffi | 2.1.1 | MIT-0 | cryptography (11/15) |
| httpcore2 | 2.16.0 | BSD-3-Clause | httpx2 (11/15) |
| httpx2 | 2.16.0 | BSD-3-Clause | vercel-blob (11/15), anthropic (11/16) |
| **certifi** | 2026.10.23 | **MPL-2.0** | httpx, httpcore (3.1절) |
| click | 8.5.0 | BSD-3-Clause | uvicorn |
| docstring_parser | 0.18.0 | MIT | anthropic (11/16) |
| h11 | 0.16.0 | MIT | httpcore, uvicorn |
| httpcore | 1.0.9 | BSD-3-Clause | httpx |
| idna | 3.20 | BSD-3-Clause | anyio, httpx |
| jiter | 0.18.0 | MIT | anthropic (11/16. 0.19.0은 11/06 배포라 2주 규칙으로 0.18.0) |
| Mako | 1.4.3 | MIT | alembic |
| MarkupSafe | 3.0.4 | BSD-3-Clause | Mako |
| opentelemetry-api | 1.45.1 | Apache-2.0 | fastapi (메타데이터에 extras 조건 없이 `opentelemetry-api>=1.44.0`), anthropic (11/16) |
| pydantic | 2.14.1 | MIT | fastapi, pydantic-settings |
| pycparser | 3.12 | BSD-3-Clause | cffi (11/15) |
| pydantic_core | 2.50.1 | MIT | pydantic |
| python-dateutil | 3.0.0 | Apache-2.0 AND BSD-3-Clause | pg8000 (3.3절) |
| python-dotenv | 1.2.4 | BSD-3-Clause | pydantic-settings |
| scramp | 1.5.0 | MIT-0 | pg8000 |
| six | 1.17.0 | MIT | python-dateutil |
| sniffio | 1.3.1 | MIT OR Apache-2.0 | anthropic (11/16) |
| starlette | 1.10.0 | BSD-3-Clause | fastapi |
| typing-inspection | 0.4.4 | MIT | fastapi, pydantic, pydantic-settings |
| typing_extensions | 4.16.0 | PSF-2.0 | alembic, anyio, fastapi, pydantic 등 9개 |
| truststore | 0.10.5 | MIT | httpx2 (11/15) |
| tzdata | 2026.6 | Apache-2.0 | python-dateutil |
| vercel-headers | 0.8.0 | MIT | vercel-oidc (11/15) |
| vercel-internal-core | 0.3.0 | MIT | vercel-blob (11/15) |
| vercel-oidc | 0.12.0 | MIT | vercel-blob (11/15) |

npm 런타임 간접 의존성은 11/14까지 `@tanstack/query-core`, `react-router`, `scheduler`, `cookie`, `set-cookie-parser`, `csstype`(모두 MIT)였고, 11/15 `@vercel/blob`이 30개를 더했습니다(MIT·Apache-2.0·ISC, 목록은 `docs/licenses/npm-production.json`).

---

## 3. 주의 항목

### 3.1 certifi 2026.10.23 — MPL-2.0 (백엔드 런타임, 간접)

- **경로**: httpx가 `Requires-Dist: certifi`로 직접 요구합니다(httpx 메타데이터). httpcore를 거쳐서도 들어옵니다.
- **정체**: Mozilla의 루트 인증서 목록에서 뽑은 CA 인증서 묶음입니다(certifi의 LICENSE 파일). httpx가 HTTPS 인증서를 검증할 때 씁니다(Canvas API 호출).
- **배포 여부**: 서버에서만 실행합니다. 사용자에게 배포하지 않습니다.
- **판단**: 사용 가능하고 상업적 이용도 가능합니다. 근거는 Mozilla MPL 2.0 FAQ입니다.
  - MPL-2.0은 **파일 단위** 카피레프트입니다. MPL 파일을 수정해서 배포할 때만 그 파일을 MPL로 공개할 의무가 생깁니다.
  - MPL 코드는 다른 라이선스(독점 포함)의 코드와 묶어 더 큰 저작물로 배포할 수 있습니다(FAQ Q11).
  - 의무는 조직 밖으로 배포할 때 생깁니다.
  - 다모아는 **certifi를 수정하지 않고 서버에서만 씁니다.** 그래서 우리 코드에는 공개 의무가 생기지 않습니다.
- **대안**: httpx의 필수 의존성이라 httpx를 쓰는 한 빠지지 않습니다. 교수님이 문제 삼으면 위 근거로 설명합니다.
- 출처: <https://www.mozilla.org/en-US/MPL/2.0/FAQ/>

### 3.2 lightningcss 1.33.0과 OS별 바이너리 11종 — MPL-2.0 (프론트 빌드 전용, 간접)

- **경로**: `node_modules/vite/package.json`의 `dependencies`에 `lightningcss ^1.33.0`이 있습니다. lightningcss는 다시 `detect-libc`(Apache-2.0)를 씁니다.
- 이 PC에는 `lightningcss`와 `lightningcss-win32-x64-msvc`만 설치됩니다. 나머지 10종은 다른 OS용 선택 설치 바이너리이며 package-lock.json의 license 필드로 확인했습니다.
- **배포 여부**: 빌드할 때 CSS를 변환하는 도구로만 실행됩니다.
  - `npm run build` 결과 `frontend/dist/assets/*`에서 "lightningcss"와 "Mozilla Public"을 검색했고 결과가 없었습니다(2026-10-29).
  - 즉 사용자에게 가는 산출물에 lightningcss 코드는 포함되지 않습니다.
- **판단**: 사용 가능하고 상업적 이용도 가능합니다.
  - 수정하지 않습니다.
  - 빌드 도구로만 씁니다.
  - 배포물에 포함되지 않습니다.
  - 따라서 MPL 의무가 생기지 않습니다(3.1절의 FAQ 근거와 같음).
- **대안**: Vite 8의 필수 의존성이라 Vite를 쓰는 한 빠지지 않습니다.

### 3.3 메타데이터가 모호해 라이선스 파일을 직접 읽고 확정한 것

스크립트에는 `(이름, 버전)`으로 고정해 두었습니다. 버전이 바뀌면 "미확인"으로 돌아가 다시 확인하게 됩니다.

| 패키지 | 버전 | 구분 | 메타데이터 | 라이선스 파일 확인 결과 |
|---|---|---|---|---|
| python-dateutil | 3.0.0 | 런타임 (pg8000 경유) | `License: Dual License`, 분류자 BSD + Apache | `LICENSE`: 2017-12-01 이후 기여분은 Apache-2.0, 그 이전 코드는 BSD-3-Clause. **둘 다 적용(AND), 둘 다 허용 목록** |
| colorama | 0.4.6 | 개발 (pytest 경유, Windows 전용) | 분류자 `BSD License`만 있음 | `LICENSE.txt`가 3조항 BSD 원문 → BSD-3-Clause |

참고:

- pg8000은 메타데이터가 `BSD 3-Clause License`라서 그대로 BSD-3-Clause로 읽었습니다.
- packaging 26.3(개발)은 `Apache-2.0 OR BSD-2-Clause`이므로 둘 중 하나를 고르면 됩니다.
- wcwidth 0.9.4(개발)는 분류자가 `MIT License`이고 LICENSE 파일도 MIT입니다.

### 3.4 프론트 번들의 저작권 고지 (MIT 조건)

- MIT는 소프트웨어의 사본에 저작권 고지와 허락 문구를 포함하라고 요구합니다. 프론트 번들은 사용자 브라우저로 배포되므로 이 조건이 적용됩니다.
- 그런데 `npm run build` 결과 `dist/assets/*.js`에는 `@license` 주석이 **0건**이었습니다. 번들러가 고지를 지웁니다.
- 번들에는 런타임 패키지 말고도 **빌드 도구(devDependencies)가 직접 넣는 코드**가 있습니다(2026-10-29 `npm run build` 결과에서 확인).
  - vite 8.3.5 (MIT): modulepreload 폴리필(`link[rel="modulepreload"]`를 처리하는 코드).
  - rolldown 1.2.15 (MIT): CommonJS 모듈을 감싸는 런타임 도우미(`__commonJS`, `__toESM` 형태). esbuild·rollup에서 유래한 코드라 rolldown의 `THIRD-PARTY-LICENSE`(둘 다 MIT)도 함께 고지합니다.
- **대응**: `scripts/check_licenses.py`가 `docs/licenses/frontend-third-party-notices.txt`를 생성합니다. 이 파일에는 런타임 npm 패키지 전부의 라이선스 원문과, 위 vite·rolldown의 라이선스 원문(vite는 번들과 관계없는 "bundled dependencies" 부분을 뺀 core license)이 들어 있습니다.
- 서비스를 공개 배포할 때는 이 파일을 함께 제공해야 합니다. 예를 들면 `frontend/public/`에 복사하고 화면 하단에 링크를 답니다. `frontend/`는 스캐폴드(S) 담당이라 요청으로 남겼습니다.

### 3.5 ⚠ 예정 라이브러리 경고: mermaid는 EPL-2.0 의존성을 끌고 옴

- **`mermaid` 12.2.0 자체는 MIT입니다. 하지만 직접 의존성인 `elkjs ^0.9.3`이 EPL-2.0입니다.**
  - `npm view mermaid@12.2.0 dependencies.elkjs`의 결과는 `^0.9.3`입니다.
  - `npm view elkjs@0.9.3 license`의 결과는 `EPL-2.0`입니다.
  - elkjs 최신 0.12.1은 `EPL-2.0 OR GPL-3.0-or-later`입니다.
- elkjs는 브라우저 번들에 들어가 사용자에게 배포됩니다.
  - EPL-2.0 §3.1에 따르면 소스 코드가 아닌 형태로 배포할 때 소스 코드도 제공해야 합니다(elkjs 저장소의 LICENSE.md).
  - 결국 **약한 카피레프트가 런타임 배포물에 들어가는 셈**이라 교수님 기준에 걸릴 위험이 큽니다. 검사 스크립트도 실패합니다.
- mermaid의 다른 의존성:
  - `dompurify`는 `(MPL-2.0 OR Apache-2.0)`이므로 Apache-2.0을 고르면 됩니다.
  - `khroma`는 npm에 license 필드가 없습니다. GitHub 저장소의 license 파일은 MIT이지만, 도구가 추측값(`MIT*`)으로 표시하면 스크립트가 "미확인"으로 잡습니다.
- **권장**: 순서도와 마인드맵은 **`@xyflow/react`(MIT)로 구현**하고 mermaid는 쓰지 않습니다(4.4절). 꼭 필요하면 설치 전에 팀이 합의하고 이 절에 사유를 적습니다.

### 3.7 Whisper 모델 가중치와 ISC 라이선스 (11/26 추가)

- 모델 가중치는 npm 패키지가 아니라 사용자 브라우저가 처음 한 번 Hugging Face에서 받아 캐시에 둔다(`onnx-community/whisper-small`, 고르면 `onnx-community/whisper-large-v3-turbo`).
- 원본은 OpenAI가 공개한 Whisper이고, Hugging Face의 원본 모델 카드는 Apache-2.0이다. `onnx-community/whisper-base`는 Apache-2.0 표시가 있고, `whisper-small`과 `whisper-large-v3-turbo` 변환본은 라이선스 표시가 비어 있어 원본(Apache-2.0)을 따른다고 본다. 교수님 면담 때 확인할 것.
- `guid-typescript`의 ISC 라이선스는 MIT와 사실상 같은 허용형 문구다(저작권 고지만 남기면 됨). 1.1 허용 목록의 BSD와 함께 교수님께 해석을 여쭤볼 항목에 넣는다.
- `scripts/check_licenses.py`: package-lock.json의 링크 항목(빈 대체 패키지)은 가리키는 패키지의 라이선스로 확인하게 고쳤다(예: `sharp → damoa-empty-stub`, MIT).

### 3.6 Canvas LMS 소스 코드는 AGPL-3.0이지만 우리는 그 코드를 쓰지 않음

- `instructure/canvas-lms` 저장소의 LICENSE는 GNU AGPL v3입니다(<https://github.com/instructure/canvas-lms/blob/master/LICENSE>).
- 다모아는 Canvas 소스를 복사·수정·호스팅하지 않습니다. 학교가 운영하는 eClass의 **REST API를 HTTP로 호출하는 클라이언트**일 뿐입니다.
- AGPL-3.0 §13의 소스 제공 의무는 프로그램을 **수정해서** 네트워크 서비스로 제공하는 쪽에 적용됩니다.
- **판단**: 다모아 코드에는 AGPL 의무가 없습니다. API 이용은 소프트웨어 라이선스가 아니라 Instructure API Policy(4.2절)가 규율합니다.

---

## 4. 서비스·런타임·폰트·LLM 후보 (확인일 2026-10-29)

### 4.1 언어 런타임·DB·인프라

| 항목 | 버전·형태 | 라이선스·약관 | 상업적 이용 | 우리 사용 방식 | 출처 |
|---|---|---|---|---|---|
| Python | 3.13.3 | PSF License Version 2 | 가능. 사용·수정·배포를 로열티 없이 허락하며, 조건은 고지 유지, 수정본 배포 시 변경 요약, 상표 미사용 | 백엔드 실행 | <https://docs.python.org/3/license.html> |
| Node.js | 24.14.1 | MIT. 번들된 제3자 구성요소는 각자의 라이선스를 따름(예: OpenSSL Apache-2.0, ICU Unicode-3.0) | 가능 | 개발 서버와 빌드에만 사용, 서비스 배포물에는 미포함 | <https://github.com/nodejs/node/blob/main/LICENSE> |
| PostgreSQL | 17 | PostgreSQL License. 공식 페이지 표현으로 "BSD나 MIT와 비슷한 자유 라이선스" | 가능. 목적 제한 없이 무료로 사용·복사·수정·배포할 수 있고, 조건은 고지 유지 | 개발·시연 DB | <https://www.postgresql.org/about/licence/> |
| SQLite | Python 내장 | Public Domain | 가능. 상업·비상업 목적 모두 허용 | 바로 실행하는 개발 경로, 테스트 | <https://www.sqlite.org/copyright.html> |
| Docker Engine (Moby) | 선택 사항 | Apache-2.0 | 가능 | `docker-compose.yml`로 PostgreSQL 실행(선택) | <https://github.com/moby/moby/blob/master/LICENSE> |
| Docker Desktop | 선택 사항 (이 PC에는 미설치, 필수 아님) | Docker Subscription Service Agreement.<br>무료: 직원 250명 미만이면서 연매출 1천만 달러 미만인 소규모 사업, 개인 사용, 교육, 비상업 오픈소스.<br>유료: 대규모 조직의 업무용 사용, 정부 기관 | 학생 팀 프로젝트(교육)는 무료 범위. 회사로 운영해도 위 기준 미만이면 무료 | 팀원 PC에서 선택적으로 사용 | <https://docs.docker.com/subscription/desktop-license/> |
| `postgres` Docker 이미지 | `postgres:17` | PostgreSQL License. 이미지에 든 기본 배포판 소프트웨어(Bash 등)는 각자의 라이선스를 따르고, 준수 책임은 이미지 사용자에게 있다고 명시 | 가능 (PostgreSQL 부분) | 로컬 개발용(선택), 재배포하지 않음 | <https://github.com/docker-library/docs/blob/master/postgres/README.md#license> |

### 4.2 외부 API·서비스

#### Canvas LMS REST API (중앙대 eClass `eclass3.cau.ac.kr`)

- **형태**: 소프트웨어 라이선스가 아니라 **이용 정책**의 적용을 받습니다.
- **상업적 이용**: 정책에 직접 언급이 없습니다.
  - 지금은 학교(정책상 Customer)가 계약한 서비스를 학교가 허락한 사용자로서 호출하는 것입니다.
  - 상용 서비스로 넓히려면 학교와 developer key를 협의해야 합니다(확인 필요).
- **Instructure API Policy** (시행 2025-08-12), 출처 <https://www.instructure.com/policies/api-policy>
  - 원칙: 남을 사칭하지 않기, 사용자를 놀라게 하지 않기, 투명하게 운영하고 가져온 정보의 프라이버시 존중하기, 과부하 주지 않기, rate limit 준수.
  - 금지: 제3자를 대신한 API 사용, 경쟁 목적의 사용, Instructure가 승인하지 않은 MCP 서버 등으로 연결하는 것.
  - **§2E 생성형 AI**: 앱이 생성형 AI를 쓴다는 사실과, 사용자 데이터가 모델 학습에 쓰이지 않는다는 사실을 사용자에게 알려야 합니다.
  - Instructure는 토큰을 회수할 수 있고, 접근을 중단해도 책임지지 않습니다.
- **Canvas OAuth2 문서**, 출처 <https://canvas.instructure.com/doc/api/file.oauth.html>
  - 테스트 단계에서는 자기 프로필에서 토큰을 만들어 써도 됩니다.
  - **다른 사용자에게 토큰을 직접 만들어 입력하게 하는 것은 Canvas API Policy 위반입니다.**
  - **여러 사용자가 쓰는 앱은 반드시 OAuth로 토큰을 받아야 합니다.**
  - Canvas Cloud의 developer key는 기관 관리자가 발급합니다.
- **다모아의 대응**
  - 프로토타입은 팀원 본인 계정의 토큰이나 세션만 씁니다. 값은 `backend/.env`에 두고 커밋하지 않습니다.
  - 정식 서비스로 가려면 중앙대 관리자의 developer key와 OAuth2가 필요합니다(인수인계 4.5).
  - LLM이 Canvas 데이터를 다루게 되면 §2E에 따라 사용자에게 고지해야 합니다.

#### Amplitude (사용 통계, 11/16 결정)

- **형태**: 외부 분석 서비스. 화면에 넣는 SDK `@amplitude/analytics-browser`는 MIT(2.2절), 서비스 자체는 Amplitude 이용 약관을 따릅니다.
- **요금**: 무료 요금제 월 200만 이벤트, EU 데이터 센터를 무료 요금제에서도 고를 수 있음(<https://amplitude.com/pricing>, 2026-11-16 확인).
- **다모아의 사용 방식**
  - 동의한 사용자만 보냅니다(기본 꺼짐). 보내는 것: 화면 이름(주소의 번호·검색어를 지운 것), 쓴 기능 종류, 다모아 사용자 번호, 브라우저 종류.
  - IP 주소를 보내지 않게(`trackingOptions.ipAddress: false`), 입력 칸·클릭 자동 수집과 Amplitude 쪽 원격 설정을 끔.
  - 브라우저 키는 공개 키입니다(Amplitude 문서: 받아들이는 데만 쓰는 범위). 배포 설정 `AMPLITUDE_API_KEY`에 넣고, 비우면 아무것도 보내지 않습니다.
  - 자료 재사용률은 Amplitude가 아니라 다모아 DB에서 계산합니다(`docs/metrics.md`).

#### LearningX API (Xinics)

- 사용하지 않습니다. 별도 인증이 필요해 401이 돌아옵니다(인수인계 4.3). 강의자료는 사용자가 직접 업로드합니다.

### 4.3 폰트 (검토 중, 현재 사용 안 함)

현재 `frontend/src/index.css`는 시스템 글꼴 목록(`system-ui, 'Segoe UI', 'Malgun Gothic', 'Apple SD Gothic Neo', sans-serif`)을 씁니다. 사용자 OS에 이미 있는 글꼴을 이름으로 부를 뿐 **폰트 파일을 배포하지 않으므로** 폰트 라이선스 문제가 없습니다.

| 후보 | 라이선스 | 상업적 이용 | npm 레지스트리 | 출처 |
|---|---|---|---|---|
| IBM Plex Sans KR | SIL Open Font License 1.1 (OFL-1.1), Reserved Font Name "Plex" | 가능. 어떤 소프트웨어와도 함께 번들·임베드·판매할 수 있음. 단 폰트만 따로 판매할 수 없고, 수정본은 예약된 이름을 쓸 수 없음 | `@ibm/plex-sans-kr` 1.1.0 → OFL-1.1<br>`@fontsource/ibm-plex-sans-kr` 5.3.0 → OFL-1.1 | <https://github.com/IBM/plex/blob/master/packages/plex-sans-kr/LICENSE.txt> |
| Pretendard | OFL-1.1, Reserved Font Name "Pretendard", "Source", "Inter", "M PLUS 1" | 위와 같음 | `pretendard` 1.3.9 → OFL-1.1<br>`@fontsource/pretendard` 5.3.0 → OFL-1.1 | <https://github.com/orioncactus/pretendard/blob/main/LICENSE> |

판단:

- OFL-1.1은 폰트 전용 라이선스로, 상업적 이용은 가능하지만 1.1절 허용 목록에는 없습니다. 스크립트는 "데이터·폰트"로 분류하므로 설치하기 전에 `REVIEWED`에 등록해야 합니다.
- **시연까지는 시스템 글꼴을 유지할 것을 권장합니다.** 브랜드 글꼴이 꼭 필요하면 수정 없이 웹폰트로만 쓰고 이 절에 기록합니다.

### 4.4 예정 프론트 라이브러리 (아직 설치하지 않음)

| 패키지 | 최신 버전 | 라이선스 | 직접 의존성의 라이선스 (`npm view`) | 판단 |
|---|---|---|---|---|
| @xyflow/react | 12.12.0 | MIT | zustand MIT, classcat MIT, @xyflow/system MIT. @xyflow/system 아래로 d3-drag·d3-zoom·d3-selection·d3-interpolate ISC, @types/d3-\* MIT | **권장** (순서도·마인드맵) |
| mermaid | 12.2.0 | MIT | **elkjs ^0.9.3 → EPL-2.0**<br>dompurify → MPL-2.0 OR Apache-2.0<br>khroma → license 필드 없음 (GitHub에서 MIT)<br>d3 → ISC, chevrotain → Apache-2.0, d3-sankey → BSD-3-Clause<br>나머지 → MIT | **비권장** (3.5절) |

여기서는 직접 의존성까지만 확인했습니다(@xyflow/system은 그 아래 한 단계 더). 설치한 뒤에는 `scripts/check_licenses.py`로 전체를 확인합니다.

### 4.5 LLM 후보 (미정, 현재 `LLM_PROVIDER=none`)

| 후보 | 형태 | 라이선스·약관 (확인한 내용) | 상업적 이용 | 교수님 기준 판단 | 출처 |
|---|---|---|---|---|---|
| Claude API (Anthropic) | 상용 API, 가중치 배포 없음 | Anthropic Commercial Terms of Service (시행 2025-06-17).<br>소비자용이 아닌 사업자·개발자용.<br>고객은 Input 권리를 유지하고 **Output을 소유**.<br>Anthropic은 서비스의 고객 콘텐츠로 모델을 학습할 수 없음.<br>경쟁 제품·서비스를 만들려는 목적의 접근 금지, Usage Policy 준수 | 가능 (약관 준수, 사용량 과금) | 사용 가능. 오픈소스 라이선스가 아니라 상용 서비스 약관이고 코드·가중치를 받지 않으므로 카피레프트 문제가 없음. 비용은 `ai_usage_logs`(M4)에 기록 | <https://www.anthropic.com/legal/commercial-terms> |
| OpenAI API | 상용 API, 가중치 배포 없음 | **출처 확인 필요.** 공식 약관 페이지를 직접 열지 못함(HTTP 403). 검색 결과 요약으로는 Services Agreement가 API 등 사업자·개발자 서비스에 적용되고 고객이 Output을 소유한다고 되어 있으나 원문은 확인하지 못함 | 출처 확인 필요 | 채택하려면 브라우저로 원문을 확인한 뒤 이 행을 고칠 것 | <https://openai.com/policies/services-agreement/> |
| Qwen2.5-7B-Instruct (Alibaba Qwen) | 공개 가중치 | **Apache-2.0**. Hugging Face 모델 카드의 license 필드가 `apache-2.0`이고 license_link는 저장소의 LICENSE. 접근 신청(gated) 없음 | 가능 | 허용 | <https://huggingface.co/Qwen/Qwen2.5-7B-Instruct> |
| Mistral-7B-Instruct-v0.3 | 공개 가중치 | **Apache-2.0**. HF license 필드 `apache-2.0`, 접근 신청 없음 | 가능 | 허용 | <https://huggingface.co/mistralai/Mistral-7B-Instruct-v0.3> |
| Gemma 4 (E2B, E4B, 12B, 26B-A4B, 31B) | 공개 가중치 | **Apache-2.0**.<br>HF 모델 카드 license가 `apache-2.0`.<br>Google의 Gemma 4 license 페이지는 Apache License 2.0 원문.<br>Gemma Terms of Use 페이지도 Gemma 4는 Gemma 4 license를 보라고 안내 | 가능 | 허용. 다만 Google 문서 메뉴에 있는 Prohibited use policy가 Gemma 4에도 적용되는지는 확인하지 못했으므로 채택할 때 확인 | <https://huggingface.co/google/gemma-4-E4B-it><br><https://ai.google.dev/gemma/apache_2> |
| Gemma 1~3 (예: gemma-3-4b-it) | 공개 가중치 | Gemma Terms of Use (최종 수정 2026-04-01). 커스텀 약관.<br>§3.1 모델을 다시 배포할 때 사용 제한을 계약에 강제 조항으로 넣어야 함.<br>§3.2 Prohibited Use Policy를 지켜야 하고, Google이 위반이라고 보면 원격 등으로 사용을 제한할 수 있음.<br>HF license 필드 `gemma`, 접근 신청 필요 | 조건부 가능 | **제외.** Apache·MIT가 아닌 커스텀 제한 라이선스 | <https://ai.google.dev/gemma/terms><br><https://huggingface.co/google/gemma-3-4b-it> |
| Llama 3.1 (예: Llama-3.1-8B-Instruct) | 공개 가중치 | Llama 3.1 Community License.<br>월간 활성 사용자가 7억 명을 넘으면 Meta에 별도 라이선스를 요청해야 함.<br>배포할 때 "Built with Llama"를 눈에 띄게 표시.<br>Acceptable Use Policy 준수.<br>파생 모델은 이름 앞에 "Llama"를 붙여야 함.<br>HF license 필드 `llama3.1`, 접근 신청 필요 | 조건부 가능 | **제외.** 커스텀 제한 라이선스 | <https://www.llama.com/llama3_1/license/> (현재 dev.meta.ai로 이동)<br><https://huggingface.co/meta-llama/Llama-3.1-8B-Instruct> |
| Llama 4 (Scout, Maverick) | 공개 가중치 | HF license 필드가 `other`(커스텀). 약관 원문은 확인하지 못함 | 출처 확인 필요 | **제외.** license 필드부터 허용 목록 밖 | <https://huggingface.co/meta-llama/Llama-4-Scout-17B-16E-Instruct> |

공통 주의:

- 공개 가중치 모델을 직접 돌리면 추론 서버(서빙 도구)와 GPU 비용이 추가됩니다. 서빙 도구의 라이선스는 고를 때 확인해서 이 표에 추가합니다.
- Canvas에서 가져온 데이터를 LLM에 넣는 기능이라면 Instructure API Policy §2E에 따라 사용자에게 고지해야 합니다(4.2절).
- 어떤 후보를 고르든 호출마다 토큰과 비용을 `ai_usage_logs`에 기록합니다(인수인계 7절 M4).

---

## 5. 전체 목록 위치 (원자료)

| 파일 | 내용 | 만든 방법 |
|---|---|---|
| `docs/licenses/python.json` | 백엔드 venv에 설치된 Python 패키지 40개 전부. pip와 pip-licenses 자신도 포함하며 **제외한 패키지는 없음**. 이름, 버전, License-Expression, License-Metadata, License-Classifier, URL | `python -m piplicenses --from=all --with-system --with-urls --format=json` |
| `docs/licenses/python-scopes.json` | 위 40개를 런타임 30 / 개발 전용 9 / 기타 1로 나눈 것과, 각 패키지를 요구한 상위 패키지 | `check_licenses.py`. 설치 메타데이터의 Requires-Dist를 환경 마커까지 평가(Python 3.13.3, win32 기준) |
| `docs/licenses/npm-production.json` | 프론트 런타임 패키지 전부(11/17 62개) | `npx license-checker-rseidelsohn@5.0.1 --json --production --excludePrivatePackages --relativeLicensePath --relativeModulePath --limitAttributes licenses,repository,publisher,path,licenseFile` |
| `docs/licenses/npm-all.json` | 이 PC에 설치된 npm 패키지 34개(개발 포함) | 위와 같은 명령에서 `--production`만 뺌 |
| `frontend/package-lock.json` | 다른 OS용 선택 바이너리를 포함한 96개의 license 필드 | npm이 생성. 스크립트가 보조 자료로 읽음 |
| `docs/licenses/frontend-third-party-notices.txt` | 프론트 런타임 패키지 전부와 번들러 삽입 코드(vite, rolldown)의 라이선스 원문 (3.4절) | `check_licenses.py` (npm 도구가 실패해도 `node_modules`로 다시 만듦) |

보고서에는 상대 경로만 남깁니다. 절대 경로에는 PC 사용자 폴더 이름이 들어가기 때문입니다. 스크립트는 npm 보고서에 절대 경로가 섞여 있으면 저장하지 않습니다.

---

## 6. 갱신 방법

저장소 루트에서 실행합니다.

```powershell
# PowerShell
backend\.venv\Scripts\python.exe scripts\check_licenses.py
```

```bash
# Git Bash
backend/.venv/Scripts/python.exe scripts/check_licenses.py
```

- 시스템 `python`으로 실행해도 됩니다. 스크립트가 `backend/.venv`를 찾아서 그 python으로 다시 실행합니다.
- **기본 동작**: 보고서를 다시 만들고 검사합니다.
  - npm 보고서는 `npx`로 도구를 받아 실행하므로 네트워크가 필요합니다. 실패하면 경고를 출력하고 기존 JSON으로 검사합니다.
  - `frontend/node_modules`가 없으면 npm 보고서 재생성을 건너뜁니다.
- **`--offline`**: 보고서를 다시 만들지 않고 기존 JSON만 검사합니다.
- **종료 코드**: `0` 통과, `1` 정책 위반, `2` 보고서 생성·읽기 실패.

**버전 고정(재현)**:

- Python은 `backend/constraints.txt`가 **하위 의존성까지** 이 문서가 검사한 버전으로 고정합니다(`requirements.txt`가 `-c constraints.txt`로 읽음). 그래서 팀원이 새로 `pip install -r requirements-dev.txt`를 해도 같은 버전이 깔리고, 상위 패키지가 새 하위 버전을 내도 3.3절 `CLARIFICATIONS`가 갑자기 "미확인"이 되지 않습니다.
- 의존성을 일부러 바꿀 때만 `constraints.txt`를 다시 만듭니다(backend 폴더에서 `.venv/Scripts/python.exe -m pip freeze`의 결과로 교체, 맨 위 주석은 유지). 그다음 이 스크립트를 실행합니다.
- npm은 `frontend/package-lock.json`이 같은 역할을 합니다(`npm ci`는 lock 파일 버전 그대로 설치).

**언제 실행하나**:

- `pip install`이나 `npm install`로 의존성을 바꾼 뒤(Python이면 `constraints.txt`도 다시 만든 뒤)
- 커밋하기 전
- 발표 자료를 만들기 전

**실패하면**:

1. **미확인**: 패키지의 라이선스 파일을 직접 읽습니다. 스크립트 `CLARIFICATIONS`에 `(이름, 버전): (SPDX, 근거)`를 추가하고 3.3절 표에 기록합니다.
2. **런타임에 약한 카피레프트, 데이터, 폰트 라이선스가 들어옴**: 먼저 대안을 찾습니다. 불가피하면 팀이 합의한 뒤 `REVIEWED`에 사유를 추가하고 3절에 기록합니다.
3. **런타임에 강한 카피레프트가 들어옴**: 그 의존성을 제거합니다.
4. 마지막으로 2절 표와 문서 맨 위의 확인일을 고칩니다.

2026-10-29 실행 결과 요약:

```
요약 (생태계/범위별 분류 개수)
  npm    dev      합계  85  (허용 73, 약한 카피레프트 12)
  npm    runtime  합계  11  (허용 11)
  python dev      합계   9  (허용 9)
  python runtime  합계  30  (허용 29, 약한 카피레프트 1)
  python tooling  합계   1  (허용 1)

허용 목록 밖 13건  (lightningcss 계열 12건: 개발 전용·검토됨, certifi 1건: 런타임·검토됨)

결과: 통과 - 런타임 의존성에 강한 카피레프트·미확인·미검토 라이선스 없음
```
