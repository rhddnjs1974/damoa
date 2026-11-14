# backend — 다모아 API 서버 (FastAPI, Python)

`app/domain/`은 ★자체 구현★, `app/integrations/`는 ◆외부 제공 기능과 맞닿는 경계◆, `app/api/`는 HTTP 진입점입니다(각 폴더 README 참고).

- 실행: `.venv/Scripts/python.exe -m uvicorn app.main:app --reload --reload-dir app` → <http://127.0.0.1:8000/docs> (`--reload-dir app`이 없으면 `.venv`까지 감시해 CPU를 많이 씀)
- 테스트: `.venv/Scripts/python.exe -m pytest -q` (인메모리 SQLite, 합성 데이터만)
- 설정: `.env.example`을 `.env`로 복사. 마이그레이션: `.venv/Scripts/python.exe -m alembic upgrade head`
