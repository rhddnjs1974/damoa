# integrations/ — ◆ 외부 제공 기능과 맞닿는 경계 ◆

외부가 제공하는 기능(Canvas REST API, LLM API 등)을 호출하고, 응답을 우리가 정의한 LMS 중립 DTO로 옮기는 데까지만 담당합니다. `lms/base.py`의 인터페이스·DTO는 우리가 정의한 것이고, `lms/canvas/`는 Canvas API 호출·변환, `lms/moodle/`은 인터페이스만 있는 확장 자리, `llm/`은 LLM 호출 인터페이스와 토큰 수·단가 계산입니다(DB 저장은 `app/domain/services/ai_usage.py`의 `call_llm`이 합니다).

- 규칙: DB·ORM(`app.db`, `app.domain.models`)을 import하지 않는다. 토큰·쿠키를 로그나 예외 메시지에 출력하지 않는다.
