# eClass 실측 기록

실제 eClass(eclass3.cau.ac.kr)를 호출해서 확인한 사실만 적습니다. 추정은 "추정"이라고 표시합니다. 측정 도구는 `scripts/eclass_probe.py`입니다.

## 2026-11-14 (최재원 계정, 개인 액세스 토큰)

인수인계(11/14) 6절의 "아직 확인하지 못한 것" 기준입니다.

| # | 항목 | 결과 |
| --- | --- | --- |
| 2 | 개인 토큰 방식 | **통과.** `/api/v1/users/self`가 토큰으로 열림 |
| 3 | 인증 실패 응답 | 잘못된 토큰: **401**, `{"errors":[{"message":"Invalid access token."}]}`, `WWW-Authenticate` 있음. 인증 없음: **404**, `The specified resource does not exist.`. 만료 판단은 401과 404를 모두 다뤄야 함 |
| 4 | 제출물 첨부 다운로드 | **성공.** 2,935,888바이트 jpg, 메타데이터 크기와 일치, 약 0.5~0.6초 |
| 5 | 전체 읽기 시간 | 과목 67개의 과제와 모듈을 한 번씩 읽는 데 **70.2초**, HTTP 호출 142번, 실패 8건, 호출당 평균 494ms |
| 1 | 강의 자료 경로를 HTTP 클라이언트로 | 아래 "강의 자료 경로" 참고. 3단계까지 됨, 4단계에서 막힘 |

### 과목 수가 다름 (미해결)

토큰으로 `/api/v1/courses?per_page=100`을 부르면 **67개**가 옵니다. 11/4 브라우저 세션 실측은 50개였습니다. 같은 계정인데 인증 방식이나 쿼리(`include[]=term` 등)에 따라 범위가 다른지 아직 확인하지 않았습니다. 확인 전까지 발표 자료에 어느 숫자도 쓰지 않습니다.

### 실패 8건 (미해결)

전체 읽기에서 8건이 실패했는데 프로브가 어느 과목인지 출력하지 않아 원인을 모릅니다.

### 동기화 설계에 주는 의미 (계산, 실측 아님)

전체 과목 읽기는 70초라 "수동 동기화 3~5초"를 맞출 수 없습니다. 호출당 평균 0.5초로 계산하면 이번 학기 3과목(과제와 모듈, 6~8번 호출)은 3~4초입니다. 수동 버튼은 이번 학기만, 지난 학기는 하루 1회 백그라운드로 나누는 안을 검토합니다.

## 강의 자료 경로 (11/14 실측으로 11/4 기록을 교정)

| 단계 | 11/4 기록 | 11/14 실측 |
| --- | --- | --- |
| 1. 모듈 항목 | ExternalTool, `item.url`이 sessionless_launch | 같음. 이산수학 ExternalTool 13개 |
| 2. sessionless_launch | `{ "url": 서명된 런치 주소 }` | 같음. 응답 키 `id, name, url`. 토큰으로 됨 |
| 3. 런치 | 런치 주소 GET 후 LTI 런치 | 런치 주소 GET은 Canvas 페이지(폼 1개, 필드 47개, LTI 1.1 HMAC-SHA1)를 줌. 그 폼을 POST해야 함. **`Origin`, `Referer`, 브라우저 User-Agent 없이 보내면 500**, 넣으면 200 |
| 4. content_id | 런치 페이지의 서버 렌더링 HTML 안에 있음 | **없음.** 200 응답은 1,973바이트짜리 JS 앱 껍데기(`item-learn.app.js`)이고 `data-item_id`, `data-course_id`만 들어 있음. content_id는 그 JS가 따로 받아 옴 |
| 5. original.pdf | 인증 없이 200 | 이번에는 content_id를 못 얻어 확인 못 함 |

3단계 응답은 `xn_api_token`, `XSRF-TOKEN`, `laravel_session` 쿠키를 심습니다. 뷰어 JS(`item-learn.app.js`, 공개 정적 파일)를 보면 LearningX API를 부를 때 `xn_api_token` 쿠키 값을 `Authorization: Bearer` 헤더로 보냅니다. 11/4에 `/learningx/api/v1/courses/{id}/sections`가 세 방식 모두 401이었던 것은 이 헤더가 없었기 때문으로 **추정**합니다(확인 안 함).

같은 JS에서 읽기용으로 보이는 경로: `GET /learningx/api/v1/courses/{course}/attendance_items`, `GET .../attendance_items/{item}`, `GET /learningx/api/v1/commons/contents?content_id=...`. 이 경로들은 호출하지 않았습니다. 런치 응답에서 뽑아낸 토큰으로 학교의 비공개 내부 API를 부르는 것이 되므로, 진행 여부는 팀 결정 사항입니다.

### 부수 효과

LTI 런치는 학교 서버에 "학생이 항목을 열었다"로 기록될 수 있습니다. 11/14에는 이미 열어 본 항목(이산수학 강의01)으로만 런치했고, 진도 보고(`progress`) 요청은 보내지 않았습니다.
