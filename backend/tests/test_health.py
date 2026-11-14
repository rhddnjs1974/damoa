from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session


def test_health_returns_ok(client: TestClient) -> None:
    response = client.get("/api/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "db": "ok"}


def test_sqlite_foreign_keys_enabled(session: Session) -> None:
    # make_engine이 SQLite 외래키 검사를 켰는지 확인
    assert session.execute(text("PRAGMA foreign_keys")).scalar() == 1
