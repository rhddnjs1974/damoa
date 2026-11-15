"""하루 1회 자동 동기화(app/api/cron.py). 합성 데이터와 tests/test_lms_sync.py의 FakeAdapter만 쓴다(네트워크 없음)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api import cron as cron_api
from app.config import settings
from app.domain.models import ConnectionStatus, LmsConnection, SyncRun, SyncStatus, User, utcnow
from app.domain.models.enums import LmsProvider
from app.domain.services.auth import hash_password
from app.integrations.lms.base import LmsAdapter, LmsAuthError
from tests.test_api_sync import adapter_factory, adapters, api, demo_user  # noqa: F401  (픽스처 재사용)
from tests.test_lms_sync import FakeAdapter

SECRET = "cron-secret-" + "y" * 20
AUTH = {"Authorization": f"Bearer {SECRET}"}


@pytest.fixture(autouse=True)
def cron_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "CRON_SECRET", SECRET)


def add_user(session: Session, email: str, *, token: bool = True, password: bool = True, last_synced_hours: float | None = None) -> LmsConnection:
    user = User(display_name="합성", email=email, password_hash=hash_password("pw-12345678") if password else None)
    session.add(user)
    session.flush()
    connection = LmsConnection(
        user_id=user.id,
        provider=LmsProvider.CANVAS,
        base_url=settings.CANVAS_BASE_URL.strip().rstrip("/"),
        status=ConnectionStatus.ACTIVE,
        token_ciphertext="암호문(가짜)" if token else None,
        last_synced_at=utcnow() - timedelta(hours=last_synced_hours) if last_synced_hours is not None else None,
    )
    session.add(connection)
    session.commit()
    return connection


def runs(session: Session) -> list[SyncRun]:
    return list(session.scalars(sa.select(SyncRun).order_by(SyncRun.started_at)).all())


def test_refuses_without_secret_or_with_wrong_one(api: TestClient, monkeypatch: pytest.MonkeyPatch, session: Session) -> None:  # noqa: F811
    add_user(session, "a@example.com")
    assert api.get("/api/cron/daily-sync").status_code == 401
    assert api.get("/api/cron/daily-sync", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert api.get("/api/cron/daily-sync", headers={"Authorization": f"bearer {SECRET}"}).status_code == 401
    assert api.get("/api/cron/daily-sync", headers={"Authorization": "Bearer 한글".encode()}).status_code == 401
    monkeypatch.setattr(settings, "CRON_SECRET", None)
    assert api.get("/api/cron/daily-sync", headers=AUTH).status_code == 503
    monkeypatch.setattr(settings, "CRON_SECRET", "short")
    assert api.get("/api/cron/daily-sync", headers={"Authorization": "Bearer short"}).status_code == 503
    assert runs(session) == []


def test_syncs_everyone_with_a_token_and_marks_runs_auto(api: TestClient, session: Session, adapters: list[FakeAdapter]) -> None:  # noqa: F811
    add_user(session, "a@example.com")
    add_user(session, "b@example.com", last_synced_hours=30)
    add_user(session, "no-token@example.com", token=False)
    add_user(session, "no-password@example.com", password=False)

    res = api.get("/api/cron/daily-sync", headers=AUTH)

    assert res.status_code == 200
    body = res.json()
    assert body["candidates"] == 2 and body["succeeded"] == 2 and body["failed"] == 0 and body["locked"] is False
    done = runs(session)
    assert len(done) == 2 and len(adapters) == 2
    assert all(r.status == SyncStatus.SUCCEEDED for r in done)
    assert all((r.details or {}).get("trigger") == "auto" and r.details["scope"] == "current_term" for r in done)
    synced = session.scalars(
        sa.select(LmsConnection).join(User).where(LmsConnection.token_ciphertext.is_not(None), User.password_hash.is_not(None))
    ).all()
    assert len(synced) == 2
    assert all(c.last_synced_at is not None and utcnow() - c.last_synced_at < timedelta(minutes=1) for c in synced)

    # 바로 다시 불러도(일정이 겹쳐 두 번 와도) 새로 돌리지 않는다
    again = api.get("/api/cron/daily-sync", headers=AUTH).json()
    assert again["skipped_recent"] == 2 and again["succeeded"] == 0
    assert len(runs(session)) == 2


def test_user_who_synced_last_evening_is_synced_again_in_the_morning(api: TestClient, session: Session) -> None:  # noqa: F811
    # 밤 10시에 직접 동기화 → 아침 5시 자동 동기화(7시간 뒤)는 건너뛰지 않는다(11/16 결정: 6시간 기준)
    add_user(session, "evening@example.com", last_synced_hours=7)
    add_user(session, "just-now@example.com", last_synced_hours=5)

    body = api.get("/api/cron/daily-sync", headers=AUTH).json()

    assert body["succeeded"] == 1 and body["skipped_recent"] == 1


def test_recently_synced_and_running_users_are_skipped(api: TestClient, session: Session) -> None:  # noqa: F811
    add_user(session, "recent@example.com", last_synced_hours=3)
    busy = add_user(session, "busy@example.com", last_synced_hours=40)
    session.add(SyncRun(user_id=busy.user_id, connection_id=busy.id, status=SyncStatus.RUNNING, started_at=utcnow()))
    session.commit()

    body = api.get("/api/cron/daily-sync", headers=AUTH).json()

    assert body["skipped_recent"] == 1 and body["skipped_running"] == 1 and body["succeeded"] == 0
    assert len(runs(session)) == 1  # 원래 있던 RUNNING 하나뿐


def test_stale_running_run_is_cleared_then_synced(api: TestClient, session: Session) -> None:  # noqa: F811
    stuck = add_user(session, "stuck@example.com", last_synced_hours=40)
    session.add(
        SyncRun(user_id=stuck.user_id, connection_id=stuck.id, status=SyncStatus.RUNNING, started_at=utcnow() - timedelta(hours=2))
    )
    session.commit()

    body = api.get("/api/cron/daily-sync", headers=AUTH).json()

    assert body["succeeded"] == 1
    statuses = sorted(str(r.status) for r in runs(session))
    assert statuses == ["FAILED", "SUCCEEDED"]


def test_out_of_time_users_are_deferred_oldest_first(api: TestClient, session: Session, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    newer = add_user(session, "newer@example.com", last_synced_hours=25)
    never = add_user(session, "never@example.com")
    older = add_user(session, "older@example.com", last_synced_hours=50)
    ticks = iter([0.0, 0.0, 10.0, cron_api.START_BUDGET_SECONDS + 1, cron_api.START_BUDGET_SECONDS + 2])
    monkeypatch.setattr(cron_api, "_clock", lambda: next(ticks))

    body = api.get("/api/cron/daily-sync", headers=AUTH).json()

    assert body["succeeded"] == 2 and body["deferred"] == 1
    synced_connections = {r.connection_id for r in runs(session)}
    assert synced_connections == {never.id, older.id}  # 한 번도 안 한 사용자, 오래된 사용자 먼저
    assert newer.id not in synced_connections


def test_token_that_cannot_be_opened_is_recorded_for_the_user(
    api: TestClient, session: Session, adapter_factory: list[Callable[[], LmsAdapter]]  # noqa: F811
) -> None:
    conn = add_user(session, "broken@example.com")

    def broken() -> LmsAdapter:
        raise LmsAuthError("저장된 eClass 토큰을 풀 수 없습니다. 설정에서 다시 넣어 주세요")

    adapter_factory[0] = broken
    body = api.get("/api/cron/daily-sync", headers=AUTH).json()

    assert body["failed"] == 1
    (run,) = runs(session)
    assert run.status == SyncStatus.FAILED and run.details == {"scope": "current_term", "trigger": "auto"}
    session.refresh(conn)
    assert conn.status == ConnectionStatus.ERROR and "다시 넣어" in (conn.last_error or "")


def test_sync_state_shows_whether_last_run_was_automatic(api: TestClient, session: Session) -> None:  # noqa: F811
    me = demo_user(session)
    conn = session.scalars(sa.select(LmsConnection).where(LmsConnection.user_id == me.id)).first()
    if conn is None:
        api.get("/api/sync")  # 연동 행을 만든다
        conn = session.scalars(sa.select(LmsConnection).where(LmsConnection.user_id == me.id)).one()
    conn.token_ciphertext = "암호문(가짜)"
    session.commit()

    api.get("/api/cron/daily-sync", headers=AUTH)
    assert api.get("/api/sync").json()["run"]["trigger"] == "auto"

    api.post("/api/sync", json={"scope": "current_term"})
    assert api.get("/api/sync").json()["run"]["trigger"] is None


def test_partial_and_mid_sync_auth_failure_keep_the_auto_label(
    api: TestClient, session: Session, adapter_factory: list[Callable[[], LmsAdapter]]  # noqa: F811
) -> None:
    from app.integrations.lms.base import LmsError
    from tests.test_lms_sync import make_dataset

    add_user(session, "partial@example.com")
    add_user(session, "expired@example.com")
    made: list[int] = []

    def factory() -> LmsAdapter:
        courses, assignments, modules = make_dataset()
        made.append(1)
        if len(made) == 1:  # 첫 사용자: 주차 단계만 실패 → 일부 실패
            return FakeAdapter(courses, assignments, {c.external_id: LmsError("합성 오류") for c in courses})
        # 둘째 사용자: 과목 목록에서 토큰 만료
        return FakeAdapter(LmsAuthError("토큰 만료", status_code=401, path="/api/v1/courses"))

    adapter_factory[0] = factory
    body = api.get("/api/cron/daily-sync", headers=AUTH).json()

    assert body["partial"] == 1 and body["failed"] == 1
    done = runs(session)
    assert sorted(str(r.status) for r in done) == ["FAILED", "PARTIAL"]
    assert all(r.details["trigger"] == "auto" for r in done)


def test_disconnected_and_other_school_connections_are_left_alone(api: TestClient, session: Session) -> None:  # noqa: F811
    gone = add_user(session, "gone@example.com")
    gone.status = ConnectionStatus.DISCONNECTED
    other = add_user(session, "other@example.com")
    other.base_url = "https://other-lms.example.com"
    session.commit()

    body = api.get("/api/cron/daily-sync", headers=AUTH).json()

    assert body["candidates"] == 0 and runs(session) == []


def test_auto_sync_is_on_only_on_the_deployed_server_with_a_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VERCEL", raising=False)
    assert cron_api.auto_sync_enabled() is False  # 내 PC에서는 일정이 돌지 않는다
    monkeypatch.setenv("VERCEL", "1")
    assert cron_api.auto_sync_enabled() is True
    monkeypatch.setattr(settings, "CRON_SECRET", None)
    assert cron_api.auto_sync_enabled() is False  # 비밀값이 없으면 일정이 와도 503
    monkeypatch.setattr(settings, "CRON_SECRET", "short")
    assert cron_api.auto_sync_enabled() is False


def test_sync_state_tells_the_screen_whether_auto_sync_is_on(api: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    from app.api import sync as sync_api

    monkeypatch.delenv("VERCEL", raising=False)
    monkeypatch.setattr(sync_api, "sync_inline", lambda: False)
    assert api.get("/api/sync").json()["auto_sync"] is False
    monkeypatch.setattr(cron_api, "auto_sync_enabled", lambda: True)
    assert api.get("/api/sync").json()["auto_sync"] is True


class FakeLockConnection:
    """PostgreSQL 잠금 연결 흉내: 잠금과 풀기가 같은 연결에서 일어나는지 본다."""

    def __init__(self, *, unlock_fails: bool = False, lock_free: bool = True) -> None:
        self.sql: list[str] = []
        self.unlock_fails = unlock_fails
        self.lock_free = lock_free
        self.closed = self.invalidated = False

    def execute(self, statement: object, params: object = None) -> FakeLockConnection:
        text = str(statement)
        self.sql.append(text)
        if "unlock" in text and self.unlock_fails:
            raise RuntimeError("연결 끊김(합성)")
        self._result = self.lock_free if "try_advisory_lock" in text else True
        return self

    def scalar(self) -> bool:
        return self._result

    def commit(self) -> None:
        pass

    def close(self) -> None:
        self.closed = True

    def invalidate(self) -> None:
        self.invalidated = True


def test_lock_is_taken_and_released_on_one_dedicated_connection(
    api: TestClient, session: Session, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    add_user(session, "a@example.com")
    conn = FakeLockConnection()
    monkeypatch.setattr(cron_api, "_lock_connection", lambda s: conn)

    body = api.get("/api/cron/daily-sync", headers=AUTH).json()

    assert body["succeeded"] == 1
    assert ["try_advisory_lock" in conn.sql[0], "advisory_unlock" in conn.sql[-1]] == [True, True]
    assert conn.closed and not conn.invalidated


def test_busy_lock_does_nothing_and_failed_unlock_discards_the_connection(
    api: TestClient, session: Session, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    add_user(session, "a@example.com")
    busy = FakeLockConnection(lock_free=False)
    monkeypatch.setattr(cron_api, "_lock_connection", lambda s: busy)
    body = api.get("/api/cron/daily-sync", headers=AUTH).json()
    assert body["locked"] is True and runs(session) == []
    assert busy.closed and not any("unlock" in q for q in busy.sql)

    broken = FakeLockConnection(unlock_fails=True)
    monkeypatch.setattr(cron_api, "_lock_connection", lambda s: broken)
    assert api.get("/api/cron/daily-sync", headers=AUTH).json()["succeeded"] == 1
    assert broken.invalidated and not broken.closed
