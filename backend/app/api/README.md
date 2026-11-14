# api/ — 자체 구현 (HTTP 진입점)

프론트엔드가 호출하는 FastAPI 라우터입니다. 모든 경로는 `/api` 아래에 있습니다(`app/main.py`).

- 규칙: 라우터는 요청 검증과 응답 변환만 하고, 실제 로직은 `app/domain/services/`에 둔다. 새 라우터는 `api/__init__.py`에 등록한다.
