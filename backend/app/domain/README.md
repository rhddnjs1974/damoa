# domain/ — ★ 자체 구현 ★

다모아 팀이 직접 설계·구현하는 핵심 로직입니다. LMS에 종속되지 않는 공통 데이터 모델(`models/`), 학기명 등 정규화(`normalize/`), 동기화·분류·검색·지표 기록 같은 서비스(`services/`)가 들어갑니다.

- 규칙: 외부 HTTP 라이브러리(httpx)를 import하지 않는다. LMS는 `app/integrations/lms/base.py`의 인터페이스로만 받는다. LLM은 `services/ai_usage.py`의 `call_llm`으로만 부른다(`tests/test_boundaries.py`가 검사).
