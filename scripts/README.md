# scripts/ 자체 구현 (팀이 만든 보조 도구)

서비스 코드가 아니라 개발·점검용 스크립트입니다. 저장소 루트에서 `backend/.venv`의 python으로 실행합니다.

- `canvas_smoke.py`: **외부 Canvas REST API(eClass)를 직접 호출**합니다. 팀원 **본인** 토큰·쿠키(`backend/.env`)로만, 읽기(GET)만 하고 개수만 출력합니다(프로토타입 한정, 인수인계 4.5). 출력은 연결 확인용이며 M1 기준값이 아닙니다(`docs/lms-adapter.md` 7절).
- `eclass_probe.py`: 11/14 인수인계 6절의 미확인 항목(토큰 방식, 인증 실패 응답 형식, 첨부 다운로드, 강의 자료 LTI 경로 2~5단계, 전체 읽기 시간)을 한 번에 확인합니다. 본인 계정 전용이고 읽기만 하며, LTI 런치([4])는 `--lti`를 붙일 때만 하며, 학교 서버에 열람 기록으로 남을 수 있어 이미 열어 본 항목(이산수학 강의01)이 기본값입니다. 받은 파일은 저장하지 않고 토큰·서명 주소·쿼리는 출력하지 않습니다. `--time-sync`를 붙이면 전체 과목 읽기 시간도 잽니다.
- `check_licenses.py`: 의존성 라이선스 보고서를 만들고 허용 목록으로 검사합니다(`LICENSES.md` 6절). npm 보고서를 다시 만들 때만 `npx`로 외부 도구를 받습니다.
- `seed_demo.py`: 12/11 시연용 합성 데이터 계정을 만들거나 처음 상태로 되돌립니다(여러 번 돌려도 같은 결과, 다른 사용자 행은 건드리지 않음). 이메일·비밀번호는 `DEMO_EMAIL`·`DEMO_PASSWORD` 환경변수로 받고 출력하지 않습니다. 원격 DB에는 `--yes`가 있어야 씁니다. 설명은 `docs/demo.md`.
- `delete_pilot_data.py`: 파일럿 참가자(`cohort=pilot`) 계정을 탈퇴와 같은 함수로 지웁니다(계정·올린 파일·Blob 실물, 지표 기록은 사람 번호만 비움). 기본은 사람 수·파일 수만 보이는 미리보기이고 `--yes`일 때만 지웁니다. 이메일·이름은 출력하지 않습니다. 12/31 실행 순서는 `docs/privacy.md` 5절.
- `make_demo_files.py`: 시연 때 끌어 놓을 합성 필기 파일(`demo_files/`, txt·docx·pdf)을 표준 라이브러리만으로 만듭니다. `e2e_timeline_curriculum.json`은 화면 자동 시험용 교육과정(실제 학과 자료 아님)입니다.
- `eval_similar.py`: 유사 파일 판별 기준을 사람이 고른 정답 쌍(JSON)으로 잽니다. 폴더의 파일을 앱과 같은 방법으로 비교해 겹침 기준 0.25~0.6별 정밀도·재현율 표를 냅니다. DB에 쓰지 않고, 파일 이름은 `--show-names`일 때만 출력합니다. 정답 파일 형식은 `docs/similar-files.md`. 11/20부터 `--from-db`면 팀원이 '검증' 화면에서 표시한 정답 쌍(`similar_labels`)을 DB에서 읽어(쓰지 않음) 표본 그대로 센 값과 어림 값을 함께 냅니다(`docs/verification.md`).
- `judge_ai_quality.py`: 사람이 채점한 AI 결과 항목을 **Claude API로** 다시 채점해 일치율을 냅니다(결정 9, 이번만 $5). 기본은 미리보기(호출 수와 어림 비용만)이고 `--yes`일 때만 부르며, 누적 비용이 $5에 닿으면 멈춥니다. 비용은 `ai_usage_logs`에 남고, 출력에는 수와 비율만 나옵니다(`docs/verification.md`).
- `eval_folder_classification.py`: 폴더로 정리해 둔 내 파일(폴더가 정답)로 업로드 자동 분류 정확도를 잽니다(`docs/classification.md`). `--ai`(11/20)는 확신이 낮은 파일만 AI 제안을 써서 전후 수정률을 같은 표로 냅니다. 기본은 미리보기(부를 파일 수·어림 비용만)이고, `--yes`일 때만 실제로 Claude를 부릅니다(과금, 호출마다 `ai_usage_logs`에 `classify.eval`로 남음).
