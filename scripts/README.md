# scripts/ — 자체 구현 (팀이 만든 보조 도구)

서비스 코드가 아니라 개발·점검용 스크립트입니다. 저장소 루트에서 `backend/.venv`의 python으로 실행합니다.

- `canvas_smoke.py`: **외부 Canvas REST API(eClass)를 직접 호출**합니다. 팀원 **본인** 토큰·쿠키(`backend/.env`)로만, 읽기(GET)만 하고 개수만 출력합니다(프로토타입 한정, 인수인계 4.5). 출력은 연결 확인용이며 M1 기준값이 아닙니다(`docs/lms-adapter.md` 7절).
- `check_licenses.py`: 의존성 라이선스 보고서를 만들고 허용 목록으로 검사합니다(`LICENSES.md` 6절). npm 보고서를 다시 만들 때만 `npx`로 외부 도구를 받습니다.
