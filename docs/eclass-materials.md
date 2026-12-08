# eClass 강의 자료 직접 가져오기 (12/6)

> 12/8: 가져올 때 영상 항목의 출석 상태·기한·길이도 저장한다(`module_items.attendance`). [call-1208-screens.md](call-1208-screens.md).

김민성 12/6 피드백 10번("강의안을 eClass에서 직접 가져올 수 있나")에 대한 답입니다. 최재원이 학교 라이선스 문제가 없음을 확인했고,
11/14 결정(내부 API를 쓰지 않음, `eclass-measurements.md`)을 바꿔 강의안을 eClass에서 직접 받습니다.

## 1. 정한 것 (12/6 최재원)

| 질문 | 고른 것 |
| --- | --- |
| 어디에 저장하나 | 파일 출처 종류 하나 더함: `files.origin = LMS_MATERIAL`, 원본 번호는 기존 `external_id` 칸에 `lx:<원본 번호>`. 새 칸·마이그레이션 없음(종류 값은 VARCHAR) |
| 언제 받나 | 동기화가 끝난 뒤 이번 학기 과목은 저절로, 과목 화면의 'eClass 강의 자료 가져오기' 버튼(지난 학기 과목도) |
| 무엇을 받나 | PDF와 파일(PPT·한글 등). 영상은 받지 않음 |
| 묶음 파일(ZIP 등)을 받나 (12/7) | 받지 않음. 본문을 읽지 못해 노트·검색에 쓰이지 않고 저장 상한을 많이 씀(6절 실측). 주차 항목의 'eClass에서 열기'로 받을 수 있음 |

## 2. 받는 길 (12/6 최재원 계정 실측)

1. Canvas 공식 API `GET /api/v1/courses/{과목}/external_tools/sessionless_launch?id=<주차 항목의 도구 id>&url=<항목 주소>` → 서명된 런치 주소
2. 런치 주소 GET → LTI 1.1 자동 제출 폼 → 그 폼 POST. 브라우저 User-Agent·Origin·Referer가 없으면 500. 응답이 `xn_api_token` 쿠키를 심음
3. `GET /learningx/api/v1/courses/{과목}/attendance_items?include_detail=true`, `Authorization: Bearer <xn_api_token>`.
   `include_detail`이 없으면 500. 항목마다 주차(`week_position`), 제목, 종류(`pdf`·`file`·`mp4`), 원본 번호(`content_id`), 파일 이름.
   같은 토큰으로 다른 과목 목록도 열림
4. `GET /learningx/api/v1/commons/contents?content_id=` → `result.download_url`(학교 콘텐츠 서버) → GET. eClass 뷰어 주소를 Referer로
   보내지 않으면 500. 307로 한 번 넘긴 뒤 200

코드: `backend/app/integrations/lms/canvas/learningx.py`(HTTP), `backend/app/domain/services/lecture_materials.py`(저장·건너뛰기),
`LmsAdapter.open_lecture_materials`·`LmsCapability.LECTURE_MATERIALS`(`lms/base.py`).

## 3. 하지 않는 것과 부수 효과

- 진도·출석 보고(뷰어가 보내는 progress 요청)는 보내지 않습니다. 런치 POST 한 번 말고는 GET만 합니다.
- 런치는 학교 서버에 "그 항목을 열었다"로 남을 수 있습니다. 과목마다 첫 강의 항목 하나로 런치합니다(앞 과목 접속이 통하면 다시 런치하지 않음).
- 토큰·쿠키·서명된 주소·내려받기 주소는 저장하거나 기록하지 않습니다.
- eClass 호스트와 그 상위 도메인(학교 콘텐츠 서버) 밖, `https`가 아닌 주소로는 가지 않습니다.

## 4. 다시 받지 않기와 상한

- 같은 원본 번호의 파일이 있으면 받지 않습니다.
- 사용자가 지운 강의 자료, 이미 올린 파일과 내용(sha256)이 똑같아 받지 않은 원본은 `event_logs`에 `lecture_material.skip`(원본 번호, 이유)으로 남겨
  다음에도 받지 않습니다. 새 칸을 만들지 않으려고 고른 방법입니다.
- 묶음 파일(zip, 7z, rar, tar, gz, tgz, bz2, xz, alz, egg, jar)은 목록의 파일 이름으로 내려받기 전에 거릅니다. 목록에 이름이 없어
  받아 보고서야 알게 되면 버리고 `lecture_material.skip`(이유 `archive`)으로 남겨 다음에는 내려받지 않습니다.
- 한 번에 30개(`MAX_FILES_PER_RUN`), 시간 예산 안에서만: 동기화 뒤 120초, 버튼 150초, 하루 1회 자동 동기화는 사람마다 30초.
  남은 것은 다음 동기화나 버튼으로 이어 받습니다. 버튼은 남은 것이 있으면 최대 5번까지 이어 부릅니다.
- 파일 하나 50MB(직접 올리기와 같음), 1인 저장 상한에 듭니다. 저장 공간이 모자라면 멈추고 화면에 알립니다.

## 5. 화면

- 과목 화면(이번 학기·지난 학기, eClass 강의 항목이 있는 과목): 'eClass 강의 자료 가져오기' 버튼과 결과 한 줄(받지 않은 영상·압축 파일 수 포함).
- 과목 머리: 'eClass 강의 자료 N개'. '내가 올린 파일 N개'에는 들지 않습니다.
- 파일은 그 주차 칸에 eClass 표시로 들어가고, 종류는 강의 자료, 미리보기의 가져온 곳은 'eClass 강의 자료'.
- 동기화 상태: 강의 자료를 받는 동안 'eClass 강의 자료 받는 중', 끝나면 'eClass 강의 자료 N개 받음'.
- 본문을 뽑아 분류·검색·통합 노트·비슷한 파일이 내가 올린 파일과 같이 씁니다.

## 6. 실측 (12/6, 최재원 계정, 내 PC)

| 항목 | 값 |
| --- | --- |
| 런치(1~2단계) | 0.74초 |
| PDF 하나 받기 | 154,492바이트, 0.42초 |
| PPTX 하나 받기 | 2,348,176바이트, 0.62초 |
| 이산수학 항목 | 17개(PDF 16, 파일 1) 모두 주차 있음 |
| 이번 학기 다른 과목 | 영상만 있는 과목, 파일 1개인 과목 등 |
| 이번 학기 전체로 30개씩 두 번 가져오기(메모리 DB) | 60개, 156,707,420바이트. PDF 48, PPTX 2, DOCX 1, ZIP 9. 60개 모두 주차 항목에 붙음 |
| 그중 ZIP | 9개, 96,719,603바이트(약 62%). 실습 코드 묶음이라 본문 없음. 가장 큰 것 40,321,197바이트. 12/7부터 받지 않음 |

두 번 모두 상한 30개에 닿았으므로 이번 학기 전체 개수는 60개보다 많습니다(세지 않음).

## 7. 남은 것

- 받지 않은 묶음 파일을 필요한 사람만 다모아로 받는 길은 만들지 않았습니다(지금은 eClass에서 받음).
- 배포 서버(Blob 저장)에서는 아직 실제 eClass로 돌려 보지 않았습니다.
- 토큰 대신 세션 쿠키로 연결한 경우 `sessionless_launch`가 되는지 확인하지 않았습니다.
