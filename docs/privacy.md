# 개인정보 처리 안내와 계정 관리

11/20 6번 묶음(후보 5 개인정보 안내·비밀번호·탈퇴, 후보 2의 파일럿 가입). 확정 결정은 `docs/plan-2026-11-19.md` 3절:
운영 주체 '중앙대 캡스톤디자인 다모아 팀', 파일럿 데이터는 12/31에 지움, 문의 연락처는 아직 없음, 탈퇴는 계정·올린 파일·Blob 실물을 실제로 지우고 지표용 기록은 사람 번호만 비워 남김, 파일럿 외부 참가자는 eClass 연결 없이 씀.

## 1. 안내 화면과 판 번호

- 화면: `/privacy`(로그인 없이 열림, `frontend/src/pages/PrivacyPage.tsx`). 가입 화면의 동의 체크와 로그인 화면 아래에서 링크로 연다.
- 서버 값: `GET /api/privacy`가 판 번호, 운영 주체, 문의 연락처(`PRIVACY_CONTACT`, 비면 null), 파일럿 데이터를 지우는 날, 사용 통계 받을 곳이 있는지를 준다(`backend/app/domain/services/privacy.py`).
- 판 번호: `PRIVACY_VERSION = "2026-11-20"`. 화면에 보인다. **안내 본문(화면과 이 문서 2절)을 바꾸면 판 번호를 새 날짜로 올린다.** 올리면 모든 사용자가 다음 로그인 때 동의 화면을 다시 본다.
- 문의 연락처가 비어 있으면 화면에 '외부 참가자를 받기 전에 적습니다'라고 보이고, 파일럿 가입을 받지 않는다(3절).

## 2. 안내 본문(화면과 같은 내용)

안내 본문은 실제 코드가 하는 것만 적었다. 근거가 되는 코드를 괄호에 적는다.

**모으는 것**
- 계정: 이메일, 화면에 보일 이름, 비밀번호(scrypt 해시만), 가입 구분, 안내 동의 시각과 판(`users`).
- eClass에서 가져온 것(팀원만, 본인이 토큰을 넣었을 때): 학기·과목, 주차와 강의 자료 목록, 과제, 내 제출 상태와 점수, 제출물 첨부의 본문, eClass 일정·공지(제목·시각·링크). 토큰은 암호문으로만 저장(`lms_connections.token_ciphertext`). eClass에는 읽기만 한다. 파일럿 참가자는 토큰을 넣을 수 없다(`PUT /api/lms/token`이 403).
- 직접 올리거나 적은 것: 올린 파일과 뽑은 본문, 과목·주차 분류, 포트폴리오, 달력 일정, AI 결과물과 문제 풀이 기록.
- PC 로컬 폴더(쓸 때만): 이름·경로·크기·수정 시각·지문·본문 앞부분을 후보 계산에 보내고 서버는 저장하지 않는다. 승인한 파일만 올린다(`docs/local-folder.md`).
- 검색어와 결과 클릭(`search_events`).
- AI에 보낸 자료: 고른 자료의 본문을 Claude API로 보낸다. 프롬프트·응답 원문은 기록하지 않고 기능·토큰 수·비용만(`ai_usage_logs`).
- 의견 글, 요금 안내 반응(6번 묶음의 다른 갈래가 만드는 기능. 의견 글은 관리자가 읽음).
- 사용 기록(`event_logs`, `classification_events`, `sync_runs`)과 로그인 쿠키 하나(`damoa_session`).

**쓰는 곳**: 다모아 기능 제공, 캡스톤 평가 지표(관리자 화면에는 서비스 전체 합계만), 의견 글과 요금 반응은 다모아를 고치는 데.

**보내는 곳**: Anthropic(미국, Claude API), Vercel(미국, 서버 `cle1` 클리블랜드와 Blob 파일 저장), Neon(미국 동부, DB), Amplitude(미국 회사, EU 지역 서버, 사용 통계에 동의한 경우에만). 서버·DB 지역은 `docs/deployment.md`.

**보관과 지우기**
- 파일럿 참가자 데이터는 2026-12-31에 모두 지운다(5절).
- 팀원 계정은 탈퇴할 때까지 둔다.
- 탈퇴하면 계정, 올린 파일, 저장소 실물을 바로 지운다. 저장소 실물을 바로 못 지우면 하루 1회 고아 정리가 지운다.
- 지표용 기록은 사람 번호를 비워 남기고, 검색어는 함께 비운다.
- 지운 데이터도 Neon의 복구용 기록에는 Neon이 정한 기간 동안 남을 수 있다.
- 포트폴리오에서 공개로 켠 항목은 공개 주소를 아는 누구나 본다.

**할 수 있는 것**: 화면에서 보기·고치기, 파일 하나씩 지우기(설정의 저장 공간), eClass 데이터만 지우기, 탈퇴, 사용 통계 철회, 비밀번호 재설정(관리자에게 코드), 문의.

## 3. 가입과 동의

- 가입 화면에 '개인정보 처리 안내를 읽었고 동의합니다(필수)' 체크. 서버는 `privacy_agreed`가 없으면 400. 가입하면 `users.privacy_agreed_at`, `users.privacy_version`을 남긴다.
- 기존 사용자(동의 기록 없음)와 판이 바뀐 사용자: `GET /api/auth/me`의 `privacy_required`가 true면 화면이 동의 화면(`PrivacyGate`)으로 막는다. '동의하고 계속'은 `PUT /api/auth/privacy {version}`(화면이 보여 준 판이 지금 판과 다르면 409), 아니면 '로그아웃'만 할 수 있다. 동의하면 `event_logs`에 `privacy.agreed`. 서버 API 자체는 동의 전에도 막지 않는다(화면만 막음).
- 가입 코드 두 개(같은 입력칸): `SIGNUP_CODE`면 팀원(`cohort=team`), `PILOT_SIGNUP_CODE`면 파일럿 참가자(`cohort=pilot`). 두 값이 같으면 팀원으로 본다. 배포 서버는 둘 다 12자 이상만 받는다.
- 파일럿 가입은 `PRIVACY_CONTACT`가 비어 있으면 거절하고("참가자 가입을 받지 않습니다"), 파일럿 참가자 수가 `PILOT_SIGNUP_LIMIT`(기본 30, 정한 값)에 닿으면 거절한다("참가자 자리가 다 찼습니다"). 상한 확인과 행 넣기는 잠금 안에서 한다(PostgreSQL advisory lock 72017161, SQLite는 쓰기 잠금). 탈퇴하면 자리가 다시 난다.

## 4. 비밀번호

- 바꾸기(설정 '비밀번호 바꾸기', `POST /api/auth/password`): 지금 비밀번호 확인, 8자 이상, 지금과 같은 비밀번호는 거절. 바꾸면 `session_epoch`를 올려 다른 기기의 로그인을 모두 풀고, 지금 기기에는 새 세대 쿠키를 다시 심는다. 지금 비밀번호 확인은 사용자마다 1분에 5번(정한 값).
- 잊음: 메일 서비스는 붙이지 않았다. 관리자(`ADMIN_EMAILS`)가 설정 화면 아래 '관리: 비밀번호 재설정 코드'에서 사용자 이메일을 넣어 코드를 만들고(`POST /api/admin/password-reset-codes`), 본인 확인 뒤 직접 전한다.
  - 코드: 8자리 영숫자(헷갈리는 0·O·1·I·L 뺌), 1시간, 한 번 쓰면 버림, 새로 만들면 전 코드는 무효. 서버에는 scrypt 해시만 둔다(`users.reset_code_hash`). 코드는 발급 응답에서 한 번만 보인다(`Cache-Control: no-store`).
  - 발급 기록: `event_logs`의 `auth.reset_code_issued`. 사람 번호도 이메일도 넣지 않는다.
  - 사용자는 로그인 화면 '비밀번호를 잊었어요'에서 이메일 + 코드 + 새 비밀번호(`POST /api/auth/password-reset`). 소문자·띄어쓰기·하이픈은 맞춰 읽는다. 바꾸면 모든 기기 로그인이 풀리고 새 비밀번호로 로그인한다.
  - 시도 상한(정한 값): 이메일마다 1시간에 5번, IP마다 1분에 20번(서버 인스턴스마다 따로 셈). 코드 하나로 틀린 횟수는 DB에서 세어 5번이면 코드를 버린다(인스턴스와 상관없음). 없는 이메일·코드 없음·만료·틀림은 같은 문장으로 답한다.

## 5. 탈퇴와 지우기

### 탈퇴(설정 '탈퇴하고 내 데이터 지우기')

`POST /api/account/delete {password, confirm}`. 비밀번호와 확인 문구 '탈퇴'가 맞아야 한다. 순서(`backend/app/api/account.py` `purge_account`, `backend/app/domain/services/account.py`):

1. 지표용 기록(`sync_runs`, `classification_events`, `search_events`, `ai_usage_logs`, `event_logs`)의 `user_id`를 비운다. 검색 기록은 `query`를 빈 글자, `filters`를 빈 값으로 바꾼다. 외래키도 SET NULL이라(마이그레이션 `d2e3f4a5b6c7`) 직접 비우지 않아도 남지만, 외래키 설정과 상관없이 남도록 먼저 비운다.
2. `users` 행을 지운다. 나머지 본인 데이터는 외래키 CASCADE로 함께 지워진다(`docs/data-model.md` 4.1).
3. `event_logs`에 `account.deleted`(사람 번호 없이, props `cohort`·`files`)를 남기고 저장한다.
4. Blob 실물: `u/<내 id>/` 아래 실물 목록을 읽어(`list_blobs`, 등록하지 않은 실물 포함) 지운다(`delete_blob`). 다른 행이 쓰는 경로는 지우지 않는다. 실패하면 기록만 남기고, 하루 1회 고아 정리(`sweep_orphan_blobs`, `app/api/cron.py`)가 행이 없는 `u/<id>/` 실물을 2시간 지난 것부터 지운다(탈퇴 경로도 걸린다는 것을 `tests/test_account.py`가 확인).
5. 내 PC 저장 실물: 같은 내용을 여러 사용자가 한 실물로 쓰므로, files 쓰기 잠금 안에서 다른 행이 쓰지 않는 것만 지운다(`app/api/files.py` `_remove_local`).
6. 응답에서 로그인 쿠키를 지우고 `Clear-Site-Data: "cache"`. 화면은 로그인 화면으로 돌아가 '탈퇴했습니다'를 보인다.

### eClass에서 가져온 데이터만 지우기(설정)

`GET /api/account/eclass-data`로 개수를 보이고 확인을 받은 뒤 `DELETE /api/account/eclass-data`. 동기화가 도는 중이면 409.

- 지우는 것: eClass 연결 행(저장한 토큰 포함), `source=canvas`인 학기·과목(과목에 딸린 주차·항목·과제·제출물·제출물 연결·과목 관계는 CASCADE), `source=canvas`인 파일(제출물 첨부), `source=canvas`인 달력 일정.
- 남는 것: 내가 올린 파일. 지운 과목에 있던 파일은 `course_id`·`week_no`·`module_item_id`를, 지운 학기에 있던 파일은 `term_id`를 비운다(과목 없는 파일이 됨). 내가 넣은 달력 일정과 프로젝트는 과목 연결만 풀린다(외래키 SET NULL). 지표용 기록도 남는다.
- AI 결과물은 과목 또는 프로젝트 중 하나에 속해야 해서, 과목에만 속한 결과물은 과목과 함께 지워진다(확인 화면에 개수를 보임). 프로젝트에도 속한 결과물은 과목 연결만 풀어 남긴다.
- 다시 쓰려면 토큰을 새로 넣고 동기화한다(eClass 쪽 데이터는 그대로).

### 파일럿 데이터 지우기(12/31)

`scripts/delete_pilot_data.py`가 `cohort=pilot`인 계정을 탈퇴와 같은 함수(`purge_account`)로 하나씩 지운다.

12/31 실행 순서(최재원):
1. 운영 DB 주소(`DATABASE_URL`)와 Blob 읽기·쓰기 토큰(`BLOB_READ_WRITE_TOKEN`)을 이 PC의 환경변수로 넣는다(값은 출력하지 않는다). 토큰이 없으면 DB만 지우고 남은 Blob 실물은 배포 서버의 하루 1회 정리가 지운다.
2. 미리보기: `backend\.venv\Scripts\python.exe scripts\delete_pilot_data.py` → "파일럿 참가자 N명, 그 사람들의 파일 M개"(이메일·이름은 출력하지 않음).
3. 수가 맞으면 지우기: `backend\.venv\Scripts\python.exe scripts\delete_pilot_data.py --yes`.
4. 다시 미리보기를 돌려 0명인지 본다. 지표 화면의 '파일럿만' 범위 수치는 사람 번호가 빈 기록이라 이후 cohort로 가를 수 없게 된다(필요한 수치는 지우기 전에 기록해 둔다).
5. 새 파일럿을 받지 않으려면 배포 설정의 `PILOT_SIGNUP_CODE`를 지운다.

## 6. 설정 값

| 이름 | 기본 | 뜻 |
|---|---|---|
| `SIGNUP_CODE` | 없음 | 팀원 가입 코드 |
| `PILOT_SIGNUP_CODE` | 없음 | 파일럿 참가자 가입 코드 |
| `PILOT_SIGNUP_LIMIT` | 30(정한 값) | 파일럿 참가자 상한 |
| `PRIVACY_CONTACT` | 빈 값 | 안내의 문의 연락처. 비면 파일럿 가입을 받지 않음 |
| `ADMIN_EMAILS` | 빈 값 | 지표 화면과 재설정 코드 발급을 할 수 있는 사람 |

## 7. 한계

- 동의 화면은 화면에서만 막는다. API를 직접 부르면 동의 전에도 쓸 수 있다(기존 시험과 다른 갈래의 시험이 동의 없는 사용자로 API를 부르기 때문).
- 시도 상한 중 시간·분 단위 상한은 서버 인스턴스마다 따로 센다(`LoginThrottle`과 같은 한계). 코드 하나당 5번 상한은 DB에서 센다.
- Blob 실물 지우기가 실패하면 하루 1회 정리까지 실물이 남는다. 정리는 2시간 지난 실물만 지운다.
- 탈퇴해도 `sync_runs.details`·`errors`에는 동기화한 과목의 이름·LMS 번호가 사람 번호 없이 남는다(M1 측정 기록).
