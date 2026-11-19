"""동기화·학기별 과목 API 테스트(app/api/sync.py, app/api/courses.py).

TestClient는 백그라운드 작업을 응답을 돌려주기 전에 끝까지 실행한다. 그래서 POST 직후 GET으로 결과를 볼 수 있다.
어댑터는 tests/test_lms_sync.py의 FakeAdapter(합성 데이터)를 쓴다. 네트워크 없음.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from contextlib import nullcontext
from datetime import timedelta
from typing import Any

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api import sync as sync_api
from app.api.deps import get_adapter_factory, get_session_factory
from app.domain.models import LmsConnection, SyncRun, SyncStatus, User, utcnow
from app.domain.services.demo import DEMO_EMAIL
from app.integrations.lms.base import LmsAdapter, LmsAuthError
from app.main import app as fastapi_app
from tests.test_lms_sync import FakeAdapter, make_adapter


@pytest.fixture
def adapters() -> list[FakeAdapter]:
    """API가 만든 어댑터들(호출 기록 확인용)."""
    return []


@pytest.fixture
def adapter_factory(adapters: list[FakeAdapter]) -> list[Callable[[], LmsAdapter]]:
    """테스트가 factory[0]을 바꿔 끼울 수 있게 리스트로 둔다."""

    def default() -> LmsAdapter:
        adapter = make_adapter()
        adapters.append(adapter)
        return adapter

    return [default]


@pytest.fixture
def api(
    client: TestClient,
    session: Session,
    adapter_factory: list[Callable[[], LmsAdapter]],
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[TestClient]:
    fastapi_app.dependency_overrides[get_session_factory] = lambda: (lambda: nullcontext(session))
    fastapi_app.dependency_overrides[get_adapter_factory] = lambda: (lambda connection: adapter_factory[0]())
    monkeypatch.setattr(sync_api, "lms_configured", lambda connection: True)
    yield client


def demo_user(session: Session) -> User:
    """로그인한 테스트 사용자(예전 이름을 유지)."""
    from tests.conftest import TEST_EMAIL

    return session.scalars(sa.select(User).where(User.email == TEST_EMAIL)).one()


def test_state_before_any_sync_creates_the_users_connection(api: TestClient, session: Session) -> None:
    res = api.get("/api/sync")

    assert res.status_code == 200
    body = res.json()
    assert body["configured"] is True
    assert body["run"] is None
    assert body["has_full_sync"] is False
    assert body["connection_status"] == "ACTIVE"
    # 두 번 불러도 사용자와 연동은 하나
    api.get("/api/sync")
    assert session.scalar(sa.select(sa.func.count()).select_from(User)) == 1
    assert session.scalar(sa.select(sa.func.count()).select_from(LmsConnection)) == 1


def test_sync_api_needs_login(anon_client: TestClient) -> None:
    assert anon_client.get("/api/sync").status_code == 401
    assert anon_client.post("/api/sync").status_code == 401
    assert anon_client.get("/api/terms").status_code == 401
    assert anon_client.get("/api/files").status_code == 401


def test_full_sync_then_terms_are_grouped_newest_first(api: TestClient, adapters: list[FakeAdapter]) -> None:
    res = api.post("/api/sync", json={"scope": "all"})

    assert res.status_code == 202
    started = res.json()
    assert started["status"] == "RUNNING" and started["scope"] == "all"

    state = api.get("/api/sync").json()
    assert state["run"]["id"] == started["id"]
    assert state["run"]["status"] in ("SUCCEEDED", "PARTIAL")
    assert state["run"]["course_count"] == 6
    assert state["has_full_sync"] is True
    assert state["last_synced_at"] is not None

    terms = api.get("/api/terms").json()
    assert terms["course_count"] == 6
    assert [t["name"] for t in terms["terms"]] == [
        "2026년 하계계절학기",
        "2025년 2학기",
        "2021년 1학기",
        "Default Term",
        "학기 정보 없음",
    ]
    first_2021 = next(t for t in terms["terms"] if t["name"] == "2021년 1학기")["courses"][0]
    assert first_2021["assignment_count"] == 1 and first_2021["details_synced"] is True
    no_term = next(t for t in terms["terms"] if t["id"] is None)
    assert len(no_term["courses"]) == 2
    restricted = [c for c in no_term["courses"] if not c["details_synced"]]
    assert len(restricted) == 1  # 접근 제한 과목은 과제·주차를 읽지 않는다


def test_current_term_sync_marks_only_that_term_as_synced(api: TestClient, adapters: list[FakeAdapter]) -> None:
    res = api.post("/api/sync")  # 기본 범위 = 이번 학기

    assert res.status_code == 202
    state = api.get("/api/sync").json()
    assert state["run"]["scope"] == "current_term"
    # 합성 데이터에서 날짜가 있는 학기는 2021년 1학기뿐 → 지금 기준 '가장 최근에 시작한 학기'
    assert state["run"]["current_term"] == "2021년 1학기"
    assert state["run"]["detail_course_count"] == 1
    assert state["has_full_sync"] is False

    terms = api.get("/api/terms").json()["terms"]
    synced = [c["name"] for t in terms for c in t["courses"] if c["details_synced"]]
    assert synced == ["프로그래밍기초 03분반"]
    assert next(t for t in terms if t["name"] == "2021년 1학기")["is_current"] is True
    detail_calls = {c for c in adapters[0].calls if c[0] in ("assignments", "modules")}
    assert detail_calls == {("assignments", "101"), ("modules", "101")}


def test_second_start_while_running_is_rejected(api: TestClient, session: Session) -> None:
    api.get("/api/sync")  # 시연 사용자 생성
    user = demo_user(session)
    running = SyncRun(user_id=user.id, status=SyncStatus.RUNNING, started_at=utcnow())
    session.add(running)
    session.commit()

    res = api.post("/api/sync")

    assert res.status_code == 409
    assert res.json()["detail"]["run_id"] == str(running.id)


def test_stale_running_run_is_failed_and_new_sync_can_start(api: TestClient, session: Session) -> None:
    api.get("/api/sync")
    user = demo_user(session)
    stale = SyncRun(user_id=user.id, status=SyncStatus.RUNNING, started_at=utcnow() - timedelta(hours=1))
    session.add(stale)
    session.commit()

    res = api.post("/api/sync")

    assert res.status_code == 202
    session.refresh(stale)
    assert stale.status == SyncStatus.FAILED and stale.finished_at is not None


def test_missing_credentials_return_400_without_creating_a_run(
    api: TestClient, session: Session, adapter_factory: list[Callable[[], LmsAdapter]]
) -> None:
    def no_credentials() -> LmsAdapter:
        raise LmsAuthError("Canvas 인증 정보가 없습니다: backend/.env에 CANVAS_ACCESS_TOKEN 또는 CANVAS_SESSION_COOKIE를 넣으세요")

    adapter_factory[0] = no_credentials

    res = api.post("/api/sync")

    assert res.status_code == 400
    assert "backend/.env" in res.json()["detail"]["message"]
    assert session.scalar(sa.select(sa.func.count()).select_from(SyncRun)) == 0


def test_unexpected_error_in_background_leaves_failed_run(
    api: TestClient, session: Session, adapter_factory: list[Callable[[], LmsAdapter]]
) -> None:
    class Broken(FakeAdapter):
        def list_courses(self) -> Any:
            raise RuntimeError("예상하지 못한 오류")

    adapter_factory[0] = lambda: Broken([])

    res = api.post("/api/sync")

    assert res.status_code == 202
    run = api.get("/api/sync").json()["run"]
    assert run["status"] == "FAILED"
    assert run["error_count"] >= 1


def test_unknown_run_is_404(api: TestClient) -> None:
    assert api.get(f"/api/sync/runs/{uuid.uuid4()}").status_code == 404


def test_get_run_by_id(api: TestClient) -> None:
    run_id = api.post("/api/sync", json={"scope": "all"}).json()["id"]

    res = api.get(f"/api/sync/runs/{run_id}")

    assert res.status_code == 200
    assert res.json()["status"] in ("SUCCEEDED", "PARTIAL")


def test_invalid_scope_is_422(api: TestClient) -> None:
    assert api.post("/api/sync", json={"scope": "everything"}).status_code == 422


def test_courses_committed_before_auth_failure_count_as_synced(
    api: TestClient, adapter_factory: list[Callable[[], LmsAdapter]]
) -> None:
    from tests.test_lms_sync import make_dataset

    def expiring() -> LmsAdapter:
        courses, assignments, modules = make_dataset()
        assignments["303"] = LmsAuthError("토큰 만료", status_code=401, path="/api/v1/courses/303/assignments")
        return FakeAdapter(courses, assignments, modules)

    adapter_factory[0] = expiring

    api.post("/api/sync", json={"scope": "all"})

    assert api.get("/api/sync").json()["run"]["status"] == "FAILED"
    courses = {c["name"]: c for t in api.get("/api/terms").json()["terms"] for c in t["courses"]}
    # 303보다 앞에서 commit된 과목은 저장돼 있고, 화면에도 가져온 것으로 나온다
    assert courses["프로그래밍기초 03분반"]["details_synced"] is True
    assert courses["프로그래밍기초 03분반"]["assignment_count"] == 1
    assert courses["여름 특강"]["details_synced"] is False


def test_demo_creation_race_rereads_the_row_created_by_the_other_request(
    session: Session, engine: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy.orm import sessionmaker

    from app.domain.models import LmsProvider as DbLmsProvider
    from app.domain.services import demo

    # 다른 요청이 먼저 만들어 commit한 상황: 이쪽 세션의 첫 조회는 "없음"을 본다
    with sessionmaker(bind=engine)() as other:
        demo.get_or_create_demo(other, DbLmsProvider.CANVAS, "https://lms.test")
    real = demo.get_demo_user
    calls = {"n": 0}

    def first_miss(s: Session) -> User | None:
        calls["n"] += 1
        return None if calls["n"] == 1 else real(s)

    monkeypatch.setattr(demo, "get_demo_user", first_miss)

    user, connection = demo.get_or_create_demo(session, DbLmsProvider.CANVAS, "https://lms.test")

    assert user.email == DEMO_EMAIL and connection.user_id == user.id
    assert session.scalar(sa.select(sa.func.count()).select_from(User)) == 1


# ---------- 11/19 연결 문제 알림(토큰 만료와 eClass 쪽 문제를 가름) ----------


def test_problem_tells_token_expiry_apart_from_eclass_trouble(
    api: TestClient, adapter_factory: list[Callable[[], LmsAdapter]], monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.api import auth as auth_api

    monkeypatch.setattr(auth_api, "lms_configured", lambda connection: True)
    assert api.get("/api/sync").json()["problem"] is None

    # eClass가 토큰을 거절함 → 토큰을 새로 넣어야 함
    adapter_factory[0] = lambda: FakeAdapter(LmsAuthError("토큰 만료", status_code=401, path="/api/v1/courses"))
    api.post("/api/sync")
    state = api.get("/api/sync").json()
    assert (state["connection_status"], state["problem"]) == ("ERROR", "auth")
    assert api.get("/api/auth/me").json()["lms"]["problem"] == "auth"

    # 과목 목록을 못 받음(eClass 쪽 문제) → 토큰 문제가 아니다
    from app.integrations.lms.base import LmsError

    adapter_factory[0] = lambda: FakeAdapter(LmsError("eClass 점검", status_code=503, path="/api/v1/courses"))
    api.post("/api/sync")
    assert api.get("/api/sync").json()["problem"] == "sync"

    # 다시 되면 알림이 사라진다
    adapter_factory[0] = make_adapter
    api.post("/api/sync")
    assert api.get("/api/sync").json()["problem"] is None
    assert api.get("/api/auth/me").json()["lms"]["problem"] is None


def test_problem_is_hidden_when_no_token_is_saved(api: TestClient, session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.domain.models import ConnectionStatus
    from app.domain.services.lms_sync import AUTH_FAILED_MESSAGE

    api.get("/api/sync")
    conn = session.scalars(sa.select(LmsConnection)).one()
    conn.status, conn.last_error = ConnectionStatus.ERROR, AUTH_FAILED_MESSAGE
    session.commit()
    assert api.get("/api/sync").json()["problem"] == "auth"
    # 토큰을 지웠으면 '토큰을 넣으면 연결됩니다'가 이미 보이므로 따로 알리지 않는다
    monkeypatch.setattr(sync_api, "lms_configured", lambda connection: False)
    assert api.get("/api/sync").json()["problem"] is None


def test_running_run_shows_course_progress_and_finished_run_does_not(api: TestClient, session: Session) -> None:
    api.get("/api/sync")
    user = demo_user(session)
    running = SyncRun(user_id=user.id, status=SyncStatus.RUNNING, started_at=utcnow(),
                      details={"progress": {"stage": "details", "done": 3, "total": 7}})
    session.add(running)
    session.commit()
    run = api.get("/api/sync").json()["run"]
    assert (run["progress_stage"], run["progress_done"], run["progress_total"]) == ("details", 3, 7)

    running.details = {"progress": {"stage": "이상한 값", "done": 1, "total": 2}}
    session.commit()
    assert api.get("/api/sync").json()["run"]["progress_stage"] is None  # 모르는 단계는 보이지 않는다

    running.status, running.finished_at = SyncStatus.SUCCEEDED, utcnow()
    running.details = {"progress": {"stage": "details", "done": 7, "total": 7}}
    session.commit()
    run = api.get("/api/sync").json()["run"]
    assert (run["progress_stage"], run["progress_done"], run["progress_total"]) == (None, None, None)


def test_our_own_error_is_not_blamed_on_eclass(
    api: TestClient, adapter_factory: list[Callable[[], LmsAdapter]]
) -> None:
    class Broken(FakeAdapter):
        def list_courses(self) -> Any:
            raise RuntimeError("코드 버그")

    adapter_factory[0] = lambda: Broken([])
    api.post("/api/sync")
    assert api.get("/api/sync").json()["problem"] == "internal"
