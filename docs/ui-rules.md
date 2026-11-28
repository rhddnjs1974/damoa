# 화면 약속(초안)

11/21 8번 묶음(팀 회의 준비물). 팀원 피드백(11/19) 결론부 '세부적인 부분에 대한 약속을 정해야 한다'에 대한 회의용 초안이다. 회의에서 항목마다 '약속(안)'을 고치거나 확정하고, 확정본은 9번 묶음에서 전 화면에 한 번에 적용한다(`docs/plan-2026-11-19.md` 2절 9번 묶음의 '화면 약속 전체 적용'). 문구 자체(설명 줄 줄이기 등)는 10번 묶음이다.

색·글자 크기·모서리·그림자 값과 카드 모양은 이미 `docs/design.md`가 정한다. 이 문서는 그 위에서 '무엇을 어떤 순서·모양으로 보이나'를 정한다. 겹치는 곳은 design.md를 가리킨다.

## 읽는 법

- 항목마다 '약속(안)', '지금 코드에서 지키는 곳/어기는 곳', '회의에서 정할 것'을 둔다.
- 숫자는 모두 11/21 `main`(66586c4)의 코드를 직접 센 값이다. 센 방법을 항목마다 짧게 적었다. '어긴다'는 이 초안 기준이고, 결함이라는 뜻은 아니다(대부분 초안이 없던 때 각 화면이 따로 정한 것).
- 파일 위치는 `frontend/src` 아래 상대 경로, 서버는 `backend/app` 아래 상대 경로다. 줄 번호는 66586c4 기준.

## 한눈에

| # | 약속(안) | 지키는 곳 | 어기는 곳(센 값) |
| --- | --- | --- | --- |
| 1 | 목록은 최신이 위 | 15곳 | 다른 순서 14곳(그중 예외 사유가 없는 곳 3) |
| 2 | 묶음 단위는 주차 | 과목 화면 주차 | 주차가 있는데 묶지 않은 목록 2곳 |
| 3 | 카드는 눌러서 들어가는 대상에만 | 5곳 | `card` 구역 상자 57곳(31파일) |
| 4 | 숫자 배지는 처리할 일에만 | 7곳 | 처리할 일이 아닌 숫자 8곳 |
| 5 | AI·자동 판단 근거는 접힘 | 3곳 | 겉에 보이는 곳 6곳 |
| 6 | 내보내기 형식 | 산출물 화면 한 메뉴 | 같은 동작 이름 2가지, 과목 ZIP 꼴 1곳 |
| 7 | 날짜 표기 한 가지 | 없음(한 가지가 아직 없음) | 날짜·시각 꼴 13가지 |
| 8 | 빈 화면 안내 형식 | 14곳 | 36곳 중 22곳 |
| 9 | 상태 색 세 가지 | `status-*`, 배지, D-day 칸 | 상태가 아닌 곳 8곳, 같은 상태에 다른 색 2가지 |
| 10 | 버튼 이름 통일 | '삭제·업로드·수정' 0곳 | 같은 동작에 다른 낱말 3묶음 |

---

## 1. 목록 정렬

**약속(안)**: 사람이 쌓는 목록(파일, 산출물, 프로젝트, 수상, 기록)은 최신이 위. 예외는 세 가지만 둔다. (가) 일정·마감은 가까운 날이 위, (나) 처리할 일 대기열은 먼저 처리해야 할 것이 위, (다) 검색 결과는 관련도순. 그 밖에 이름순이 필요하면(과목 목록) 회의에서 예외로 적는다.

**센 방법**: `backend/app`의 `order_by(`와 `frontend/src`의 `.sort(`·`.reverse()`를 모두 찾고(각 68줄, 21줄), 화면에 보이는 목록의 순서를 정하는 곳만 골라 하나씩 읽었다.

**지키는 곳(15)**: 산출물 목록 `api/ai_tools.py:233`, 내 파일 목록 `api/files.py:716`, 과목 화면 내 파일 `api/courses.py:377`, 프로젝트 `api/portfolio.py:272`, 수상 `api/portfolio.py:553`, 공개 프로필 프로젝트·항목 `api/portfolio.py:1008`·`:1012`, 학기 타임라인 `pages/TimelinePage.tsx:95`(기본 최신순, '오래된순' 버튼), 타임라인 과목 안 과제 `api/timeline.py:303`, 옛 판 `domain/services/similar_files.py:378`, 백업함 `:412`, 처리한 쌍 `:326`, 받은 의견 `domain/services/feedback.py:136`, 판단 창 '방금 정리한 파일' `components/DecisionPanel.tsx:400`, 검증 화면 산출물 `domain/services/verification.py:402`.

**다른 순서(14)**

| 순서 | 곳 | 초안 기준 |
| --- | --- | --- |
| 마감·날짜 가까운 순 | 과목 화면 과제 `api/courses.py:327`, 홈 마감 `api/dashboard.py:241`, 홈 날짜 목록 시각순 `pages/HomePage.tsx:177`, 자격·어학 만료 가까운 순 `pages/PortfolioPage.tsx:213`(결정 12) | 예외 (가) |
| 처리할 것 먼저 | 정리함 열린 쌍 점수순 `domain/services/similar_files.py:224`, 판단 창 대기열 확신 낮은 순 `components/DecisionPanel.tsx:314` | 예외 (나) |
| 관련도 | 검색 `domain/services/search.py:207` | 예외 (다) |
| 크기 | 설정 저장 공간 큰 파일 `domain/services/my_files.py:130` | 목적이 큰 파일 찾기라 예외 후보 |
| 이름·경로 | 과목 `api/courses.py:140`, 정리함 과목 묶음 `similar/groups.ts:42`, 로컬 폴더 후보 경로순 `pages/LocalFolderPage.tsx:178` | 회의에서 예외로 둘지 |
| 이름 | 과제에 붙인 내 파일 `api/courses.py:355`, 과제 제출 파일 `api/courses.py:367` | 어김 |
| 오래된 것부터 | 과목 산출물 ZIP 안 파일 `export/course.ts:11`(같은 제목 번호를 만든 차례로 붙이려고) | 어김(파일 안 순서라 화면과 별개로 볼 수도 있음) |

**회의에서 정할 것**
- 과목 목록(사이드바·홈 과목 줄·타임라인 학기 안)은 이름순으로 둘까, 최근에 연 과목이 위로 올까?
- 과제에 붙인 파일·제출 파일 두 곳을 최신순으로 바꿀까?

## 2. 묶음 단위

**약속(안)**: 학기 안에서 자료를 묶을 때는 주차로 묶는다(주차를 모르는 것은 맨 아래 '주차 미정'). 학기 밖에서는 학기, 정리함은 과목(결정 5)으로 묶는다. 날짜 단위(일·월)는 달력에만 쓴다.

**센 방법**: 주차 번호(`week_no`)를 가진 목록을 그리는 곳을 `week_no`로 찾아 묶음 여부를 읽었다.

- 지키는 곳: 과목 화면 첫 화면이 주차 목록과 고른 주차의 항목·과제·내 파일·산출물(`pages/CourseDetailPage.tsx`, 4번 묶음 결정 6), '주차 미정'·'옛 판' 칸. 학기 타임라인은 연도·학기 묶음.
- 어기는 곳(2): 과목 화면 '산출물' 탭은 주차를 줄마다 글자로만 붙이고 만든 순 한 줄 목록이다(`pages/CourseDetailPage.tsx:866`, 함수 위 주석은 '주차별'). 과목 산출물 ZIP은 주차 폴더 없이 한 폴더다(`export/course.ts:11`).
- 도구 화면 '최근 만든 것'(`pages/ToolPage.tsx:273`)은 과목을 가로지르는 최근 10개라 주차 묶음 대상이 아니다.

**회의에서 정할 것**
- 과목 '산출물' 탭과 ZIP을 주차로 묶을까, 아니면 주차 화면에 이미 그 주 산출물이 보이니 탭은 지금처럼 둘까?

## 3. 카드

**약속(안)**: 테두리·둥근 모서리 상자(카드)는 눌러서 들어가는 대상(과목, 프로젝트, 산출물, 수상, 학기)에만 쓴다. 화면 안 구역은 제목과 가는 구분선으로 나눈다. 큰 숫자 타일은 관리자 지표 화면에만. 카드 모양 자체(바탕·테두리·모서리, 카드 안에 카드 없음)는 `docs/design.md` 5절을 따른다.

**센 방법**: `.tsx`에서 `className`의 낱말이 정확히 `card`인 요소를 일회용 스크립트로 셌다(`card-head`처럼 이어 붙은 이름은 뺌). 눌러 들어가는 카드는 `index.css`에서 `--radius-lg`를 쓰는 규칙 26개를 읽어 골랐다.

- 어기는 곳: `card` 클래스 57곳, 31개 파일(`section` 51, `ul` 4, `form` 1, `li` 1). 모두 화면 구역 상자이고 눌러서 들어가는 대상이 아니다. 예: 설정의 계정 칸 5개 `components/AccountCards.tsx:23`, 지표 화면 구역 `pages/ServiceMetrics.tsx:49`, 과목 화면 탭 구역 `pages/CourseDetailPage.tsx:1043`, 도구 화면 `pages/ToolPage.tsx:169`. 7번 묶음은 그림자만 걷고 이 상자는 남겼다(`docs/design.md` 5절 '일반 카드').
- 지키는 곳(5): 홈 과목 줄 `pages/HomePage.tsx:1009`, 프로젝트 카드 `pages/PortfolioPage.tsx:128`, 수상 사진 카드 `components/AwardGallery.tsx:149`, 연관 과목 `components/RelatedCourses.tsx:24`, 학기 카드 `pages/TimelinePage.tsx:55`.
- 큰 숫자 타일(`metric-card`) 27곳은 모두 관리자 지표 화면(`pages/*Metrics*.tsx`, `MetricsTop.tsx`, `MetricsPage.tsx`)이라 지킨다.

**회의에서 정할 것**
- 구역 상자 57곳을 걷어 구분선으로 바꿀까(9번 묶음에서 가장 큰 일), 아니면 design.md 5절대로 두고 '카드 안에 카드 없음'만 지킬까?

## 4. 숫자 배지

**약속(안)**: 메뉴·탭·칸 제목 옆 숫자는 사용자가 처리할 일의 수(미제출 과제, 확인할 파일, 정리할 쌍)에만 쓰고, 0이면 숨긴다. 개수 정보가 필요하면 본문 글로 쓴다.

**센 방법**: `className`에 `count`·`badge`·`pill`이 든 요소, 탭 이름을 만드는 곳(`label:`), 제목 옆 `muted` 숫자를 찾아 읽었다.

- 지키는 곳(7): 사이드바 정리할 유사 쌍 `App.tsx:194`, 사이드바 과목별 이번 주 미제출(0이면 숨김, 결정 12) `App.tsx:229`, 판단 창 알약 '확인할 파일 N개' `components/DecisionPanel.tsx:431`, 홈 과목 줄 이번 주 미제출·정리할 유사 쌍 `pages/HomePage.tsx:1013`·`:1020`, 정리함 탭 '정리할 쌍 N' `pages/SimilarPage.tsx:400`, 주차 목록 미제출 점 `pages/CourseDetailPage.tsx:593`(숫자는 화면 읽기 프로그램에만).
- 처리할 일이 아닌 숫자(8): 과목 화면 탭 '주차 N'·'과제 N'·'산출물 N' `pages/CourseDetailPage.tsx:1004`~`1006`, 정리함 탭 '백업함 N' `pages/SimilarPage.tsx:403`, 주차 칸 '자료 N' 배지 `pages/CourseDetailPage.tsx:597`, 타임라인 과목 칩 '낸 과제 N' 배지 `pages/TimelinePage.tsx:41`, 홈 '이번 학기 과목 N' `pages/HomePage.tsx:1177`, 포트폴리오 칸 제목 옆 개수 `pages/PortfolioPage.tsx:556`.

**회의에서 정할 것**
- 탭 이름의 개수(과목 화면 세 탭, 백업함)를 뺄까? 빼면 '이 과목에 과제가 몇 개'는 탭을 눌러야 보인다.
- 배지 모양 두 곳('자료 N', '낸 과제 N')을 글자로 바꿀까?

## 5. AI·자동 판단 근거

**약속(안)**: 자동 분류·AI 제안·유사 판별의 근거(이유 문장, 확신 %, 겹침 %)는 기본으로 접어 두고 '왜 이렇게 판단했나요?'로 펼친다. 겉에는 사용자가 결정하는 데 바로 필요한 표시('분류 못 함', '확인 필요', '본문을 못 읽음', '같은 내용 파일이 이미 있음')만 둔다. 팀원 피드백 홈 '판단 근거는 보일 필요가 없다'와 2번 묶음 판단 창에서 이미 정한 방식이다.

**센 방법**: `.tsx`에서 `<details`(11곳), '근거'·`evidence`·`grounding`·`confidence`·'확신'·`score`가 화면 글자로 나오는 곳을 찾아 읽었다.

- 지키는 곳(3): 판단 창 '왜 여기로 넣었나요?' `components/DecisionPanel.tsx:234`, 산출물 근거율 요약 `pages/ArtifactPage.tsx:687`, 산출물에 넣은 자료 `pages/ArtifactPage.tsx:677`.
- 겉에 보이는 곳(6): AI 과목 찾기 제안의 근거 구절과 '본문에서 찾음/근거 없음' `components/AiClassifySuggest.tsx:80`, 로컬 폴더 후보 '확신 N%' `pages/LocalFolderPage.tsx:581`와 '근거 N개' `:584`, 산출물 항목마다 '자료에서 찾음/못 찾음' `pages/ArtifactPage.tsx:74`(피드백 5-1에서 일부러 넣은 표시), 유사 쌍 카드 '본문 N% 겹침' `pages/SimilarPage.tsx:157`, 처리한 쌍 목록 `pages/SimilarPage.tsx:258`.

**회의에서 정할 것**
- AI 과목 제안과 산출물 항목의 '자료에서 찾음/못 찾음'은 사용자가 받아들일지 고르는 재료라 예외로 겉에 둘까?
- 로컬 폴더 후보의 확신 %를 판단 창처럼 접을까?

## 6. 내보내기 형식

**약속(안)**: 산출물 내보내기는 산출물 화면의 '내려받기' 메뉴 한 곳에서, 모든 도구 공통 네 가지(인쇄·PDF, Markdown, Word, 한글)와 도구별 형식(단어장 CSV·Anki, 그림 SVG·PNG, 문제는 문제지·정답 인쇄 둘)을 같은 이름·같은 순서로 보인다. 과목 전체는 ZIP 하나. 결정 8(새 의존성 없는 형식 전부 + HWPX, PPTX 제외)을 그대로 따르고, 형식을 더하거나 빼는 것은 이 약속이 아니라 결정 8을 다시 여는 일이다.

**센 방법**: `components/ExportMenu.tsx`의 형식 목록과 '인쇄'·'내려받기'·'ZIP'이 든 버튼을 읽었다.

- 지키는 곳: 형식 이름과 순서는 한 곳(`components/ExportMenu.tsx:19`~`35`)에서 나온다.
- 어기는 곳: 같은 인쇄 동작이 메뉴에서는 '인쇄(PDF로 저장)'(`components/ExportMenu.tsx:20`), 요약본 화면 버튼에서는 '인쇄·PDF로 저장'(`pages/ArtifactPage.tsx:423`)으로 이름이 둘이다. 과목 ZIP은 Markdown만 묶고 주차 폴더가 없다(`export/course.ts:11`, 위 2절).

**회의에서 정할 것**
- 과목 ZIP에 Word·한글도 넣을까(파일 수가 세 배), 지금처럼 Markdown만 둘까?

## 7. 날짜 표기

**약속(안)**: 날짜는 `11/21(토)` 한 꼴, 올해가 아니면 `2025/11/21`. 시각이 필요하면 뒤에 24시간 `15:04`. 모두 한국 시간으로 계산한다(`Asia/Seoul`). 남은 날은 `D-3`. 예외 후보는 개인정보 안내의 법적 날짜(`2026년 12월 31일`)와 내보낸 파일 안 날짜(`2026-11-21`).

**센 방법**: `toLocale*`·`Intl` 호출, 날짜를 글자로 만드는 함수(`shortDate`, `monthDay`, `dateRange`, `dateText`, `kstTime`, `ymd` 등)를 모두 찾아 꼴별로 묶었다. 브라우저 표기 꼴은 Node 24로 같은 옵션을 실행해 확인했다(Node는 '오후' 대신 'PM'을 찍어, 아래 표의 '오후'는 한국어 브라우저 기준 꼴). 입력칸(`type="date"`)은 브라우저가 그리므로 뺐다.

| # | 꼴(2026-11-21 15:04 예) | 쓰는 곳(수) | 예 |
| --- | --- | --- | --- |
| 1 | `2026. 11. 21.` | 7 | `components/StorageCard.tsx:54`, `pages/ToolPage.tsx:285`, `pages/SearchPage.tsx:58`, `pages/CourseDetailPage.tsx:874`, `pages/ProjectPage.tsx:166`, `pages/PublicProfilePage.tsx:130`, `pages/SettingsPage.tsx:60` |
| 2 | `11. 21.` | 4 | 관리자 지표 기간 `pages/MetricsPage.tsx:30`, `MetricsTop.tsx:17`, `QualityMetrics.tsx:22`, `ServiceMetrics.tsx:35` |
| 3 | `2026. 11. 21. 오후 3:04:05` | 2 | 산출물 머리 `pages/ArtifactPage.tsx:673`, `pages/SearchExperimentMetrics.tsx:181` |
| 4 | `11. 21. 오후 03:04` | 5 | 사이드바 동기화 `App.tsx:148`, `components/SyncPanel.tsx:23`, `components/SyncVerifyCard.tsx:10`, `pages/CourseDetailPage.tsx:76`, `pages/FeedbackMetrics.tsx:24` |
| 5 | `2026. 11. 21. 오후 03:04` | 2 | 과제 마감 `pages/CourseDetailPage.tsx:55`, 유사 파일 `pages/SimilarPage.tsx:35` |
| 6 | `2026. 11. 21. 오후 3:04` | 1 | 미리보기 `components/FilePreview.tsx:18` |
| 7 | `오후 03:04` | 1 | 재설정 코드 끝 `components/AccountCards.tsx:284` |
| 8 | `11/21(토)` | 1 함수 | `ui/format.ts:39`, 홈 달력·마감(`pages/HomePage.tsx:100`, `:575`) |
| 9 | `11/21` | 1 | 주차 기간 `pages/CourseDetailPage.tsx:59` |
| 10 | `2026.11.21` | 2 | 프로젝트 기간 `pages/PortfolioPage.tsx:39`, 만료 알림 `components/ExpiryAlerts.tsx:18` |
| 11 | `2026년 11월 21일`, `2026년 11월` | 2 | 개인정보 안내 `pages/PrivacyPage.tsx:14`, 홈 달력 달 제목 `pages/HomePage.tsx:497` |
| 12 | `2026-11-21` | 1 | 내보낸 파일 '만든 날' `export/blocks.ts:38` |
| 13 | `15:04`(24시간) | 1 함수 | 홈 일정·마감 시각 `pages/HomePage.tsx:73` |

- 날짜·시각 꼴 13가지, 남은 날 꼴 2곳(`ui/format.ts:46`, `pages/PortfolioPage.tsx:224`).
- 꼴 1, 3~7의 18곳 중 16곳은 시간대를 적지 않아 보는 사람 브라우저의 시간대를 따른다. 한국 밖에서 보면 날짜가 하루 어긋날 수 있다. 꼴 2와 `FeedbackMetrics`·`SearchExperimentMetrics`는 `Asia/Seoul`을 적었고, 꼴 8·13은 9시간을 직접 더한다.
- 시각 꼴만 셋이다: `오후 3:04`, `오후 03:04`, `15:04`.

**회의에서 정할 것**
- 기본 꼴을 `11/21(토)`(지금 홈)로 할까, `2026.11.21`(지금 포트폴리오)로 할까?
- 시각은 24시간 `15:04`와 `오후 3:04` 중 무엇으로 할까?

## 8. 빈 화면 안내

**약속(안)**: 비어 있을 때는 한 문장으로 '무엇이 없는지'를 말하고, 채우는 방법이 있으면 바로 다음 행동 하나(링크나 버튼)를 붙인다. 꼴: `아직 OO이 없습니다. [다음 행동]`. 주어 없는 '아직 없습니다.'는 쓰지 않는다. 스타일은 `placeholder` 하나(지금 `placeholder`·`muted`·`status`가 섞임, 앞 둘은 같은 색).

**센 방법**: `.tsx`에서 '없습니다'·'없어요'·'아직'이 든 줄 41줄을 찾고, 빈 상태 안내가 아닌 5줄(설명 문장 2, 고르기 칸 선택지 1, 알림 1, 같은 요소의 둘째 줄 1)을 뺀 36곳을 읽었다.

- 지키는 곳(14, 무엇이 없는지 + 다음 행동): `components/ProfileCard.tsx:110`, `components/SyncVerifyCard.tsx:94`, `pages/CourseDetailPage.tsx:669`, `pages/HomePage.tsx:1194`, `pages/MetricsTop.tsx:100`, `pages/PortfolioPage.tsx:175`, `pages/SearchPage.tsx:180`, `pages/SimilarPage.tsx:361`, `pages/SyncMetrics.tsx:25`, `pages/TimelinePage.tsx:215`·`:219`, `pages/ToolPage.tsx:44`, `pages/VerifyPage.tsx:122`·`:283`.
- 어기는 곳(22): 모두 다음 행동이 없다(예: `pages/CourseDetailPage.tsx:867` '아직 쌓인 산출물이 없습니다.', `components/StorageCard.tsx:42`, `pages/HomePage.tsx:711`). 그중 주어 없이 '아직 없습니다.'만 쓴 곳 4(`pages/FeedbackMetrics.tsx:59`, `pages/PortfolioPage.tsx:752`·`:773`, `pages/ToolPage.tsx:278`). 홈 두 곳(`pages/HomePage.tsx:683`·`:711`)은 끝에 마침표가 없다.
- 다음 행동이 없어도 되는 곳 후보: 남이 보는 공개 프로필(`pages/PublicProfilePage.tsx:128`), 미리보기(`components/FilePreview.tsx:71`), 관리자 지표.

**회의에서 정할 것**
- 빈 화면에 그림(아이콘)을 둘까, 글 한 줄만 둘까?

## 9. 상태 색

**약속(안)**: 상태 색은 완료(`--ok`), 주의(`--warn`), 오류(`--error`) 세 가지만, 상태를 뜻할 때만 쓴다. 기한 지남·틀림처럼 같은 상태는 어느 화면에서나 같은 색. 토큰 값과 대비는 `docs/design.md` 2절.

**센 방법**: `index.css`에서 `var(--ok|--warn|--error)`(바탕·선 토큰 포함)를 쓰는 규칙 51곳(`:root` 하나 포함)의 선택자를 읽고, 그 클래스를 쓰는 `.tsx`를 찾았다. 토큰별 쓰임: `--ok` 12, `--ok-soft` 4, `--warn` 17, `--warn-soft` 9, `--warn-line` 1, `--error` 16, `--error-soft` 6, `--error-line` 1.

- 지키는 곳: 알림 글자 `.status-ok/-warn/-error`(`index.css:474`~`486`), 배지 `.badge-ok/-warn`, 홈 과제 상태 `.tag-done/-todo`, 자격 남은 날 `.dday-ok/-soon/-expired`(`index.css:2584`~`2594`), 저장 공간 막대 `.storage-bar.near/.full`.
- 상태가 아닌 곳에 상태 색(8): 달력 일요일 날짜 빨강 `index.css:615`, `:3817`, 일정 종류 '시험' 색이 오류 색 `index.css:41`(`--kind-exam`), 출처 배지 '내가 넣음' `index.css:1821`, 검색어 강조 `index.css:1756`, 유사 파일 좌우 비교 줄 3가지 `index.css:1635`~`1643`.
- 같은 상태에 다른 색(2가지): '기한 지남'이 홈에서는 오류 색(`.tag-missed`, `pages/HomePage.tsx:37`), 과목 화면에서는 주의 색(`.as-missed`, `pages/CourseDetailPage.tsx:316`). 틀린 답이 객관식 보기에서는 오류 바탕(`.quiz-choice.wrong`, `index.css:3155`), 빈칸 채점 줄에서는 주의 색(`.as-missed`, `pages/ArtifactPage.tsx:483`).
- 처리할 일 강조에 오류 색 1곳: 홈 과목 줄 이번 주 미제출(`.crow-todo.hot`, `index.css:3998`).

**회의에서 정할 것**
- 일요일 빨강과 시험 일정 색은 달력 관습으로 남길까, 다른 색으로 바꿀까?
- '기한 지남'과 '미제출'을 각각 오류·주의 중 어느 색으로 맞출까?

## 10. 버튼 이름

**약속(안)**: 버튼은 고유어 동사형 '~하기' 없이 짧게(지우기, 올리기, 고치기, 저장, 닫기). 같은 동작은 한 낱말. 위험한 동작은 무엇을 하는지 붙인다('프로젝트 지우기', '토큰 지우기'). 진행 중 글자는 '~하는 중…'.

**센 방법**: 일회용 스크립트로 `.tsx`의 주석을 걷고 `<button>…</button>` 204개 안의 한글을 모두 뽑아(줄 번호 포함) 손으로 낱말별로 셌다. 아이콘만 있거나 이름을 변수로 받는 버튼 38개는 글자가 없어 빠진다(글자가 있는 버튼 166개). 버튼 밖 화면 문구는 같은 낱말을 `grep`으로 찾아 동작 이름으로 쓴 곳만 셌다.

| 동작 | 지금 쓰는 낱말(버튼 수) | 버튼 밖 화면 문구 | 예 |
| --- | --- | --- | --- |
| 없애기 | 지우기 13, 빼기 7, 떼기 2, 잊기 1, 삭제 0 | 삭제 0 | `components/DeleteFileButton.tsx:32` 지우기, `pages/ProjectPage.tsx:138` 빼기, `pages/CourseDetailPage.tsx:343` 떼기, `pages/LocalFolderPage.tsx:462` 잊기 |
| 올리기 | 올리기 1(선택한 N개 올리기), 파일 고르기·폴더 고르기 3, 업로드 0 | 업로드 1(브라우저 확인 창 문구 인용) | `pages/LocalFolderPage.tsx:619`, `components/UploadDrop.tsx:46` |
| 고치기 | 고치기 5(다시 고치기 포함), 고쳐서 넣기 1, 수정 0 | 수정 0(지표 '수정률'·'수정 시각'은 명사라 뺌) | `components/DecisionPanel.tsx:220`, `pages/HomePage.tsx:614` |
| 그만두기 | 취소 7, 닫기 6, 그만두기 2, 그만하기 1, 멈추기 1, 고치기 그만 1 | | 같은 '입력 창 닫기'가 `pages/HomePage.tsx:983` 취소, `components/FeedbackButton.tsx:85` 닫기, `components/AccountCards.tsx:167` 그만두기 |
| 더하기 | 추가 5, 넣기 3, 붙이기 3, 더하기 1, 등록 1, '+ 일정' 1 | 추가됨 1 | `pages/ArtifactPage.tsx:179` 카드 추가, `pages/HomePage.tsx:685` 일정 넣기, `pages/SearchExperimentMetrics.tsx:153` 과제 더하기, `pages/PortfolioPage.tsx:559` 등록 |
| 저장 | 저장 9, 카드 저장·링크 저장·확인하고 저장 3 | | `pages/ArtifactPage.tsx:180` |
| 되돌리기 | 되살리기 3, 다시 정리함에 1, 자동으로 되돌리기 1, 복원 0 | | `pages/SimilarPage.tsx:298` |
| 만들기 | 만들기 3, 새 프로젝트 1, 생성 0 | 생성 1(eClass 버튼 이름 인용, 지표 이름 '생성 품질'은 명사라 뺌) | `pages/ToolPage.tsx:248` |
| 내려받기 | 내려받기 1, 다운로드 0 | 다운로드 1(폴더 이름) | `pages/CourseDetailPage.tsx:859` |
| 바꾸기 | 비밀번호 바꾸기 2, 옮기기 2, 변경 0 | | `components/AccountCards.tsx:89` |
| 보내기 | 보내기 1, 동의하고 보내기 2, 제출 0 | '제출'은 eClass 상태 이름으로만 | `components/FeedbackButton.tsx:135` |

- 한자어 '삭제·업로드·수정·복원·변경'은 버튼에 0곳이다. 이미 고유어로 맞춰져 있다.
- 맞지 않는 것은 세 묶음: 없애기(지우기·빼기·떼기·잊기), 그만두기(취소·닫기·그만두기·그만하기·멈추기), 더하기(추가·넣기·붙이기·더하기·등록).
- 상태 이름도 하나 갈린다: 제출한 과제가 홈에서는 '제출'(`pages/HomePage.tsx:35`), 과목 화면에서는 '제출 완료'(`pages/CourseDetailPage.tsx:46`).
- 버튼 이름을 바꾸면 브라우저 시험의 접근성 이름도 바뀐다. `frontend/e2e/*.ts`에서 `name: '…낱말'` 꼴로 센 수: 저장 24, 만들기 18, 올리기 14, 지우기 9, 고치기 8, 넣기 7, 취소 4, 붙이기 4, 닫기 3, 떼기 2, 내려받기 2, 빼기·그만두기·추가·되살리기 각 1. 바꿀 때 시험을 같이 고친다.

**회의에서 정할 것**
- '빼기'(목록에서 빼기, 원본은 남음)와 '지우기'(되살릴 수 없음)를 구분해 둘까, '지우기' 하나로 합칠까?
- 입력 창을 닫는 버튼을 '취소'와 '닫기' 중 무엇으로 할까?
- 더하기는 '추가'와 '넣기' 중 무엇으로 할까('붙이기'는 파일을 과제·강의안에 잇는 뜻이라 따로 둘지)?

---

## 확정 뒤 적용 순서(9번 묶음)

1. 회의 결론을 이 문서에 적고 '(안)'을 뗀다.
2. 날짜 표기 함수 하나를 `ui/format.ts`에 두고 13가지 꼴을 바꾼다(시간대 `Asia/Seoul` 고정).
3. 정렬·묶음·배지·근거 접힘·빈 화면·상태 색을 어기는 곳 목록대로 고친다.
4. 버튼 이름은 e2e 접근성 이름과 함께 바꾼다.
5. 카드 구역 상자는 회의 결론에 따라 마지막에(가장 넓게 퍼짐).

## 스타일 파일의 닫히지 않은 블록 (11/28)

11/26 작업에서 `frontend/src/index.css`의 `}` 두 개가 빠졌다.
- `.en-cards` 블록이 닫히지 않아, 그 뒤 규칙(사이드바 프로젝트 묶음, 프로젝트 칸반·기간 타임라인)이 `.en-cards` 안의 중첩 규칙이 되어 듣지 않았다.
- `@media (max-width: 720px)`가 닫히지 않아, 그 뒤 규칙(건너뛴 파일 목록, 일괄 내려받기, '다른 과목에서 연결한 자료')이 폭 720px 이하 화면에서만 들었다.
- 중첩 CSS가 올바른 문법이라 빌드와 린트가 잡지 못했다. 11/28 학기 타임라인 시안을 확인하다 찾았다. 스테이징도 11/26부터 이 상태였다.
- 고친 뒤 `npm run lint`가 `frontend/scripts/check_css.mjs`도 돌린다. 블록 안인데 맨 앞 칸에서 시작하는 줄과 끝까지 닫히지 않은 블록을 잡는다. 고치기 전 파일로 돌리면 6470번째 줄을 가리킨다.
- 스타일이 듣게 되면서 칸반 카드(화면 1024px에서 열 하나가 140px쯤)의 이름표가 한 글자씩 꺾이는 것이 보여, 이름표를 줄째로 넘기고 고르기 단추 글자가 꺾이지 않게 했다.
