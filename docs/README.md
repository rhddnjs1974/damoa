# docs/ 자체 작성 문서

팀이 쓴 설계 문서입니다(코드 없음). 외부 제공 vs 자체 구현의 경계는 `architecture.md` 2절에 있습니다.

- `architecture.md`: 스택 제안(라이선스 포함), 외부 제공 vs 자체 구현 경계와 구현 상태, 지표 로그 위치
- `data-model.md`: 공통 데이터 모델·ERD·Canvas 매핑·지표(M1~M4) 계산
- `classification.md`: 업로드 자동 분류 방식과 수정률 지표
- `demo.md`: 12/11 시연용 합성 데이터 계정(넣는 것, 돌리는 법, 운영에 넣을 때, 되돌리기)
- `eclass-measurements.md`: eClass 실측 기록(과목 수, 동기화 시간, 강의 자료 경로)
- `privacy.md`: 개인정보 처리 안내(판 번호, 안내 본문의 근거), 가입 동의, 팀원·파일럿 가입 코드, 비밀번호 바꾸기·재설정 코드, 탈퇴, eClass 데이터만 지우기, 12/31 파일럿 데이터 지우기 순서
- `feedback.md`: 앱 안 의견 보내기와 요금 안내 시안·가격 반응(결제 없음), 관리자 화면 집계
- `home.md`: 홈 화면(달력 일정·월/주 보기, 과목 줄, eClass에서 사라진 과목·과제 거르기, eClass 일정·공지)
- `lms-adapter.md`: LMS 어댑터 인터페이스, Canvas 매핑, Moodle 확장 계획
- `verification.md`: 사람 검증(유사 파일 정답 쌍, AI 결과 채점, Claude 채점 $5, 팀원 분담)
- `licenses/`: 라이선스 원자료(도구가 만든 JSON 보고서, 프론트 제3자 고지). `scripts/check_licenses.py`가 갱신하며 손으로 고치지 않습니다
- `handoff/`: 인수인계 문서와 진행 보고서. 날짜순입니다. 대체로 뒤 문서가 앞 문서를 교정하지만, 11/14 인수인계 6절의 "과목 수 50"은 첫 페이지만 센 값이라 틀렸습니다(실제 67, `eclass-measurements.md`)
- `mockups/`: 시연 흐름 목업 3종 원본. 숫자는 대부분 지어낸 값이니 옮기지 않습니다
