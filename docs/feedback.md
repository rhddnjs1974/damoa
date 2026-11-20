# 앱 안 의견 보내기와 가격 반응

11/20 6번 묶음. 후보 19(앱 안 의견 보내기)와 후보 21(가격 제시 반응). 결정 1(데이터 모델 일괄 승인: 의견 표), 결정 11(파일럿 운영: 참가자 구분, 팀·시연 계정은 지표에서 뺌).
인수인계 7절 '가격을 제시했을 때의 반응이나 유료 전환 의향'과 설문 Q21(이용 방식)·Q22(월 지불 가능 금액)를 함께 보려는 장치다.

## 1. 의견 보내기

### 보이는 곳
- 위쪽 막대의 '의견 보내기' 버튼(모든 로그인 화면).
- 오류 화면(`frontend/src/components/ErrorBoundary.tsx`)의 '문제 알리기'. 종류를 '오류'로 미리 고른 같은 창이 열린다. 앱 전체 오류 화면(로그인 확인 전)과 새 버전 안내 화면에는 없다(로그인하지 않았을 수 있음).

### 보내는 것
- 사용자가 고른 종류(불편·오류·제안)와 직접 쓴 글(2000자까지, 앞뒤 공백은 지움).
- 자동으로 붙는 것: 창을 연 화면의 경로(`window.location.pathname`, 질의 문자열 없음)와 브라우저 이름·큰 판(예: `Chrome 131`). 전체 사용자 에이전트 문자열은 보내지 않는다.
- 넣지 않는 것: 파일 내용, 토큰, 검색어, 오류 내용. 서버도 경로에서 `?`·`#` 뒤를 자르고 `/`로 시작하지 않는 값은 버린다. 브라우저 값은 영문·숫자·공백·`._-`만 남긴다(`app/domain/services/feedback.py`).
- 하루 상한: 사용자당 한국 날짜 하루 20개(정한 값, `FEEDBACK_DAILY_LIMIT`). 넘으면 429와 한국어 안내.

### 저장(`feedback` 표, 마이그레이션 `d3e4f5a6b7c8`)

| 칸 | 뜻 |
|---|---|
| `user_id` | 보낸 사람. 관리자 화면에는 내보내지 않는다. 탈퇴하면 행을 지운다(4절). 외래키는 SET NULL로 남아 있어, 탈퇴 경로를 거치지 않고 `users` 행만 지우면 사람 번호만 빈다 |
| `cohort` | 보낸 때의 `users.cohort` 복사(team/pilot/demo/test). 범위를 가르고, 12/31 파일럿 삭제가 사람 번호 빈 파일럿 글을 찾을 때도 쓴다 |
| `kind` | `inconvenience`(불편) / `bug`(오류) / `suggestion`(제안) |
| `body` | 글(2000자까지) |
| `path`, `browser` | 화면 경로(300자까지), 브라우저 이름·판(64자까지) |
| `status`, `seen_at` | `new` / `seen`(관리자가 '확인함'을 누른 때) |
| `created_at` | 보낸 시각(UTC) |

인덱스 `(user_id, created_at)`(하루 상한), `created_at`(관리자 목록).

### API
- `POST /api/feedback` `{kind, body, path, browser}` → 201 `{id, created_at}`. 로그인 필요.
- `GET /api/metrics/feedback?days=7|30|90&scope=pilot|all` 관리자만. `received`(기간 안 받은 수), `by_kind`, `users`(보낸 사람 수, 사람 번호가 빈 글은 빠짐), `unseen`(기간과 상관없이 확인하지 않은 수), `recent`(기간과 상관없이 최근 50개: 글·종류·경로·브라우저·cohort·상태·날짜). 이름·이메일·사람 번호는 없다.
- `POST /api/metrics/feedback/{id}/seen` 관리자만. '확인함' 표시.

의견 글은 원래 관리자에게 보내는 것이라 관리자 화면에 글 그대로 보인다(관리자 화면 개인정보 규칙의 예외). 글 안에 사용자가 스스로 쓴 내용은 걸러 내지 않는다.

## 2. 요금 안내 시안과 가격 반응

### 결제 없음
요금안 시안을 보여 주고 '이 가격이면 쓰겠다/안 쓰겠다'만 기록한다. 결제 화면·카드 입력·구독은 없다. 화면에 '결제는 없습니다'와 '시안 가격, 설문 Q21·Q22 결과로 바꿈'을 적는다.

### 요금안(시안)
설정 `PRICE_PLANS`(JSON 목록)로 바꾼다. 비우면 `app/domain/services/pricing.py`의 `DEFAULT_PLANS` 시안 3개(정한 값, 시안)를 쓴다.

| key | 이름 | 월 가격(시안) | 포함 기능(시안) |
|---|---|---|---|
| `lite` | 가벼운 | 2,900원 | eClass 과목·과제 모아 보기, 파일 정리·검색, AI 학습 도구 지금 하루 상한 그대로 |
| `basic` | 기본 | 4,900원 | 가벼운 요금안의 모든 기능, AI 학습 도구 하루 상한 늘림, 저장 공간 늘림 |
| `plus` | 넉넉한 | 9,900원 | 기본 요금안의 모든 기능, AI 학습 도구 하루 상한 더 늘림, 저장 공간 더 늘림 |

가격 숫자는 근거가 없는 시안이다. 설문 Q21·Q22와 1인당 실제 AI 비용(M4)을 보고 바꾼다.

`PRICE_PLANS` 형식(1~6개):
```json
[{"key": "basic", "name": "기본", "monthly_krw": 4900, "features": ["기능 설명"]}]
```
- `key`는 소문자·숫자·`_`·`-` 32자까지, 겹치면 안 된다. `name` 30자까지, `monthly_krw` 0~1,000,000 정수, `features`는 80자 이하 8개까지.
- 형식이 틀리면 서버 로그에 오류 종류만 남기고 기본 시안을 쓴다.
- 기록에는 가격이 아니라 `key`만 남는다. 가격을 바꾸면 `key`도 새로 붙여 옛 응답과 섞이지 않게 한다(설정에서 빠진 옛 `key`의 응답은 관리자 화면에 '지금 설정에 없음'으로 따로 보인다).

### 보이는 곳
- AI 학습 도구 화면: 오늘 AI 호출을 하루 상한까지 다 썼을 때(`used_today >= daily_limit`, AI가 연결돼 있을 때만) 상한 안내 아래(`where=ai_limit`).
- 설정 화면 맨 아래 카드(`where=settings`).

### 기록(`event_logs`)
- `price.shown` props `{where}`: 안내를 봄. 같은 사람·같은 자리는 한국 날짜 하루 한 번만 남긴다.
- `price.response` props `{plan, answer, where}`: `answer`는 `yes`/`no`. 쓰겠다는 요금안을 꼭 고른다. 안 쓰겠다는 요금안 없이도 된다(`plan`이 null = 어느 요금안도 안 쓰겠다). 사용자당 하루 30번까지(정한 값, 넘으면 429).
- props에는 이 셋 말고 아무것도 넣지 않는다.

### API
- `GET /api/pricing` → `{plans, last}`(`last`는 내 마지막 답, 화면에 '남긴 답'으로 보인다).
- `POST /api/pricing/shown` `{where}` → 204.
- `POST /api/pricing/response` `{plan, answer, where}` → `{plan, answer, at}`.
- `GET /api/metrics/pricing?days=7|30|90&scope=pilot|all` 관리자만, 수만:
  - `shown_users`: 기간 안에 안내를 본 사람 수(`shown_by_where`는 자리별).
  - `responded_users`: 기간 안에 답한 사람 수. 같은 사람이 여러 번 답하면 **기간 안 마지막 답 하나만** 센다.
  - `yes_users`, `yes_rate` = 마지막 답이 쓰겠다인 사람 / 답한 사람.
  - `by_plan`: 요금안별 마지막 답의 쓰겠다·안 쓰겠다 사람 수. `no_without_plan`: 요금안 없이 안 쓰겠다.

## 3. 범위(파일럿만 / 전체)
- 기본은 파일럿만, '전체'는 팀원과 파일럿(시연·시험 계정은 두 범위 모두에서 뺀다, `metric_scope.cohort_in_scope`). 관리자 지표 화면의 '의견과 가격 반응' 칸에서 '전체'로 바꾼다(지표 화면 전체 범위를 내려 주면 그 값을 따른다, `frontend/src/pages/FeedbackMetrics.tsx`의 `scope`).
- 의견: 보낸 때 복사한 `feedback.cohort`로 가른다.
- 가격 반응: 지금의 `users.cohort`로 가른다(`event_logs`를 `users`와 이어 본다). 탈퇴해 사람 번호가 빈 기록은 사람을 가를 수 없어 두 범위 모두에서 빠진다.
- 기간은 다른 지표와 같다(`period_bounds`: 최근 N일, 오늘 포함, 한국 날짜, 끝은 내일 0시(한국)).

## 4. 탈퇴와 파일럿 데이터 지우기
- 의견: 11/19 결정 '탈퇴는 실제로 지운다'에 따라 그 사람의 의견 글 행을 지운다(`app/domain/services/account.py` `delete_account_rows`, 탈퇴 화면과 `scripts/delete_pilot_data.py`가 같이 쓰는 `purge_account`). 지운 수만 사람 번호 없는 `account.deleted` 기록의 props `feedback`에 남긴다(글·경로·브라우저는 남기지 않음).
- 12/31 파일럿 삭제는 그다음 먼저 탈퇴해 사람 번호가 이미 빈 파일럿 글(`cohort=pilot`, `user_id` 없음)도 지운다.
- 그래서 지운 뒤에는 관리자 화면의 받은 수·최근 목록에서도 그 글이 빠진다(지난 기간의 받은 수가 줄어듦). 필요한 수치는 지우기 전에 기록해 둔다.
- 개인정보 안내(`frontend/src/pages/PrivacyPage.tsx` 1번·4번, `docs/privacy.md` 2절)에 적었다.
- 가격 반응: `event_logs` 규칙대로 `user_id`만 비운다. 집계에서는 빠진다.

## 5. 확인
- 백엔드 시험 `backend/tests/test_feedback_pricing.py`: 경로 자르기, 브라우저 값 거르기, 하루 상한(한국 날짜 경계), 범위, 관리자만, 이름·이메일 미노출, 탈퇴하면 그 사람의 글을 지움(다른 사람 글은 남음, 지운 수만 기록), 사람당 마지막 답, 요금안 설정 형식 오류 시 기본 시안. 12/31 파일럿 삭제가 사람 번호 빈 파일럿 글을 지우는 것은 `backend/tests/test_account.py`.
- 브라우저 시험 `frontend/e2e/feedback.spec.ts`(보내는 요청을 가로채 서버에 행을 남기지 않음). 합친 뒤 돌린다.
- 마이그레이션은 이 갈래에서 바로 앞 판(`d1e2f3a4b5c6`)에 잠시 이어 모델과 같은지 확인했다(`test_alembic_migration_matches_models`). 정해진 앞 판은 `d2e3f4a5b6c7`.

## 6. 한계
- 가격 숫자는 시안이다. 이 장치의 결과는 '이 화면을 본 파일럿 참가자의 반응'이고 실제 결제 의향과 다를 수 있다.
- AI 하루 상한 안내는 그 화면을 연 사람만 본다. 상한에 닿는 사람이 적으면 `ai_limit` 자리의 표본이 작다.
- 의견 글은 사람이 읽고 처리한다. 자동 분류·답장 기능은 없다.
