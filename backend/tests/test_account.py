"""계정 관리 시험(11/20 6번 묶음): 개인정보 안내·동의, 파일럿 가입, 비밀번호 바꾸기·재설정, 탈퇴, eClass 데이터만 지우기.

app/api/account.py, app/api/auth.py, app/domain/services/account.py, scripts/delete_pilot_data.py. 합성 데이터만 쓴다.
"""

from __future__ import annotations

import importlib.util
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api import account as account_api
from app.api import auth as auth_api
from app.api.deps import SESSION_COOKIE, get_storage_dir
from app.api.files import sweep_orphan_blobs
from app.config import settings
from app.domain.models import (
    CourseKind,
    AiUsageLog,
    Artifact,
    ArtifactKind,
    Assignment,
    CalendarEvent,
    CalendarKind,
    ClassificationEvent,
    ClassificationMethod,
    Course,
    CourseModule,
    EventLog,
    File,
    FileOrigin,
    LmsConnection,
    LmsProvider,
    ModuleItem,
    ModuleItemKind,
    Project,
    ProjectKind,
    SearchEvent,
    SearchTask,
    SearchTaskStatus,
    Source,
    Submission,
    SubmissionFile,
    SyncRun,
    SyncStatus,
    Term,
    User,
    UserCohort,
    utcnow,
)
from app.domain.services.auth import RESET_CODE_ATTEMPTS, hash_password, make_session_token
from app.domain.services.privacy import PRIVACY_VERSION
from app.api.deps import session_lifetime
from app.main import app as fastapi_app
from tests.conftest import TEST_EMAIL, TEST_PASSWORD, TEST_SECRET

TEAM_CODE = "team-code-2026"
PILOT_CODE = "pilot-code-2026"
ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def settings_and_throttles(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(settings, "SIGNUP_CODE", TEAM_CODE)
    monkeypatch.setattr(settings, "PILOT_SIGNUP_CODE", PILOT_CODE)
    monkeypatch.setattr(settings, "PILOT_SIGNUP_LIMIT", 2)
    monkeypatch.setattr(settings, "PRIVACY_CONTACT", "damoa-team@example.com")
    monkeypatch.setattr(settings, "ADMIN_EMAILS", "")
    auth_api.throttle.__init__()
    auth_api.ip_throttle.__init__(limit=20)
    account_api.password_throttle.__init__()
    account_api.reset_email_throttle.__init__(limit=5)
    account_api.reset_ip_throttle.__init__(limit=20)
    yield


@pytest.fixture
def storage(tmp_path: Path) -> Iterator[Path]:
    fastapi_app.dependency_overrides[get_storage_dir] = lambda: tmp_path
    yield tmp_path


def _signup(client: TestClient, email: str, code: str, **over: object):  # noqa: ANN202
    body = {"email": email, "password": "password-1234", "display_name": "참가자", "signup_code": code,
            "privacy_agreed": True, **over}
    return client.post("/api/auth/signup", json=body)


def _cookie_for(user: User) -> str:
    return make_session_token(user.id, TEST_SECRET, session_lifetime(), epoch=user.session_epoch or 0)


# --- 개인정보 안내와 동의 ---------------------------------------------------------------


def test_privacy_info_is_public_and_shows_missing_contact(anon_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    info = anon_client.get("/api/privacy").json()
    assert info["version"] == PRIVACY_VERSION and info["operator"] == "중앙대 캡스톤디자인 다모아 팀"
    assert info["contact"] == "damoa-team@example.com" and info["pilot_delete_date"] == "2026-12-31"
    monkeypatch.setattr(settings, "PRIVACY_CONTACT", "  ")
    assert anon_client.get("/api/privacy").json()["contact"] is None


def test_signup_needs_privacy_consent_and_records_it(anon_client: TestClient, session: Session) -> None:
    res = _signup(anon_client, "a@example.com", TEAM_CODE, privacy_agreed=False)
    assert res.status_code == 400 and "개인정보" in res.json()["detail"]["message"]
    res = _signup(anon_client, "a@example.com", TEAM_CODE)
    assert res.status_code == 201
    me = res.json()
    assert me["privacy_required"] is False and me["cohort"] == "team" and me["privacy_version"] == PRIVACY_VERSION
    user = session.scalars(sa.select(User).where(User.email == "a@example.com")).one()
    assert user.privacy_version == PRIVACY_VERSION and user.privacy_agreed_at is not None


def test_existing_user_must_agree_after_login(client: TestClient, session: Session, user: User) -> None:
    assert client.get("/api/auth/me").json()["privacy_required"] is True
    stale = client.put("/api/auth/privacy", json={"version": "2026-01-01"})
    assert stale.status_code == 409
    ok = client.put("/api/auth/privacy", json={"version": PRIVACY_VERSION})
    assert ok.status_code == 200 and ok.json()["privacy_required"] is False
    session.refresh(user)
    assert user.privacy_version == PRIVACY_VERSION and user.privacy_agreed_at is not None
    events = session.scalars(sa.select(EventLog).where(EventLog.name == "privacy.agreed")).all()
    assert len(events) == 1 and events[0].props == {"version": PRIVACY_VERSION}


# --- 가입 코드와 파일럿 상한 ---------------------------------------------------------------


def test_pilot_code_makes_pilot_users_up_to_the_limit(anon_client: TestClient, session: Session) -> None:
    assert _signup(anon_client, "p1@example.com", PILOT_CODE).json()["cohort"] == "pilot"
    anon_client.cookies.clear()
    assert _signup(anon_client, "p2@example.com", PILOT_CODE).status_code == 201
    anon_client.cookies.clear()
    full = _signup(anon_client, "p3@example.com", PILOT_CODE)
    assert full.status_code == 400 and "자리가 다 찼습니다" in full.json()["detail"]["message"]
    # 팀원 코드는 상한과 상관없다
    assert _signup(anon_client, "t1@example.com", TEAM_CODE).json()["cohort"] == "team"
    cohorts = dict(session.execute(sa.select(User.email, User.cohort)).all())
    assert cohorts == {"p1@example.com": UserCohort.PILOT, "p2@example.com": UserCohort.PILOT, "t1@example.com": UserCohort.TEAM}


def test_pilot_signup_closed_without_privacy_contact(anon_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "PRIVACY_CONTACT", "")
    res = _signup(anon_client, "p1@example.com", PILOT_CODE)
    assert res.status_code == 400 and "참가자 가입을 받지 않습니다" in res.json()["detail"]["message"]
    assert _signup(anon_client, "t1@example.com", TEAM_CODE).status_code == 201


def test_only_pilot_code_set_still_accepts_pilots(anon_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "SIGNUP_CODE", None)
    assert _signup(anon_client, "x@example.com", "wrong").json()["detail"]["message"] == "가입 코드가 맞지 않습니다"
    assert _signup(anon_client, "p1@example.com", PILOT_CODE).status_code == 201


def test_pilot_cannot_save_an_eclass_token(client: TestClient, session: Session, user: User) -> None:
    user.cohort = UserCohort.PILOT
    session.commit()
    res = client.put("/api/lms/token", json={"token": "abc"})
    assert res.status_code == 403 and "파일럿" in res.json()["detail"]["message"]


# --- 비밀번호 바꾸기 ---------------------------------------------------------------------


def test_change_password_logs_out_other_devices_but_keeps_this_one(
    client: TestClient, anon_client: TestClient, session: Session, user: User
) -> None:
    other_device = _cookie_for(user)
    wrong = client.post("/api/auth/password", json={"current_password": "nope-nope", "new_password": "new-password-9"})
    assert wrong.status_code == 400 and "지금 비밀번호" in wrong.json()["detail"]["message"]
    short = client.post("/api/auth/password", json={"current_password": TEST_PASSWORD, "new_password": "short"})
    assert short.status_code == 400
    ok = client.post("/api/auth/password", json={"current_password": TEST_PASSWORD, "new_password": "new-password-9"})
    assert ok.status_code == 204 and SESSION_COOKIE in ok.cookies  # 지금 기기에는 새 세대 쿠키
    assert client.get("/api/auth/me").status_code == 200  # 지금 기기는 새 쿠키로 그대로
    client.cookies.clear()
    client.cookies.set(SESSION_COOKIE, other_device)
    assert client.get("/api/auth/me").status_code == 401  # 다른 기기의 쿠키는 풀림
    client.cookies.clear()
    assert client.post("/api/auth/login", json={"email": TEST_EMAIL, "password": TEST_PASSWORD}).status_code == 401
    assert client.post("/api/auth/login", json={"email": TEST_EMAIL, "password": "new-password-9"}).status_code == 200


# --- 비밀번호 재설정 코드 -----------------------------------------------------------------


@pytest.fixture
def admin_client(anon_client: TestClient, session: Session, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    admin = User(display_name="관리자", email="boss@example.com", password_hash=hash_password("boss-password-1"))
    session.add(admin)
    session.commit()
    monkeypatch.setattr(settings, "ADMIN_EMAILS", "boss@example.com")
    anon_client.cookies.set(SESSION_COOKIE, _cookie_for(admin))
    return anon_client


def _issue(client: TestClient, email: str = TEST_EMAIL) -> str:
    res = client.post("/api/admin/password-reset-codes", json={"email": email})
    assert res.status_code == 200, res.text
    assert res.headers["cache-control"] == "no-store"
    return res.json()["code"]


def _reset(client: TestClient, code: str, new: str = "reset-password-1", email: str = TEST_EMAIL):  # noqa: ANN202
    return client.post("/api/auth/password-reset", json={"email": email, "code": code, "new_password": new})


def test_only_admin_issues_reset_codes(client: TestClient) -> None:
    assert client.post("/api/admin/password-reset-codes", json={"email": TEST_EMAIL}).status_code == 403


def test_reset_code_is_hashed_one_time_and_logged_without_person(
    admin_client: TestClient, session: Session, user: User
) -> None:
    assert admin_client.post("/api/admin/password-reset-codes", json={"email": "nobody@example.com"}).status_code == 404
    old_cookie = _cookie_for(user)
    code = _issue(admin_client)
    assert len(code) == 8 and code.isalnum() and code.upper() == code
    session.refresh(user)
    assert user.reset_code_hash and code not in user.reset_code_hash
    issued = session.scalars(sa.select(EventLog).where(EventLog.name == "auth.reset_code_issued")).one()
    assert issued.user_id is None and TEST_EMAIL not in str(issued.props)

    admin_client.cookies.clear()
    res = _reset(admin_client, code.lower()[:4] + "-" + code.lower()[4:])  # 소문자·하이픈도 받는다
    assert res.status_code == 204
    assert _reset(admin_client, code).status_code == 400  # 한 번 쓰면 끝
    assert admin_client.post("/api/auth/login", json={"email": TEST_EMAIL, "password": "reset-password-1"}).status_code == 200
    admin_client.cookies.clear()
    admin_client.cookies.set(SESSION_COOKIE, old_cookie)
    assert admin_client.get("/api/auth/me").status_code == 401  # 잃어버린 기기의 로그인도 풀림


def test_reset_code_dies_after_wrong_attempts_and_expiry(admin_client: TestClient, session: Session, user: User) -> None:
    code = _issue(admin_client)
    for _ in range(RESET_CODE_ATTEMPTS):
        assert _reset(admin_client, "WRONG234").status_code == 400
    session.refresh(user)
    assert user.reset_code_hash is None
    assert _reset(admin_client, code).status_code in (400, 429)  # 맞는 코드도 이제 안 됨

    account_api.reset_email_throttle.__init__(limit=5)
    code = _issue(admin_client)
    user.reset_code_expires_at = utcnow() - timedelta(seconds=1)
    session.commit()
    res = _reset(admin_client, code)
    assert res.status_code == 400 and "만료" in res.json()["detail"]["message"]


def test_reset_is_throttled_per_email_per_hour(anon_client: TestClient, user: User) -> None:
    codes = [_reset(anon_client, "ABCDEFGH").status_code for _ in range(6)]
    assert codes[:5] == [400] * 5 and codes[5] == 429
    # 없는 이메일도 같은 문장(어느 이메일에 코드가 있는지 알 수 없게)
    a = _reset(anon_client, "ABCDEFGH", email="ghost@example.com").json()["detail"]["message"]
    assert "재설정 코드가 맞지 않거나" in a


# --- 탈퇴 -----------------------------------------------------------------------------


class FakeBlob:
    def __init__(self, paths: list[str], fail: bool = False) -> None:
        self.paths = paths
        self.fail = fail
        self.deleted: list[str] = []
        self.prefixes: list[str] = []

    def lister(self, prefix: str):  # noqa: ANN201
        self.prefixes.append(prefix)
        return [(p, 10, datetime(2026, 11, 1, tzinfo=UTC)) for p in self.paths if p.startswith(prefix)]

    def deleter(self, paths: list[str]) -> None:
        if self.fail:
            raise RuntimeError("blob down")
        self.deleted += paths


def _use_blob(fake: FakeBlob) -> None:
    fastapi_app.dependency_overrides[account_api.get_blob_lister] = lambda: fake.lister
    fastapi_app.dependency_overrides[account_api.get_blob_deleter] = lambda: fake.deleter


def _seed_user_data(session: Session, user: User, storage: Path) -> dict[str, object]:
    other = User(display_name="다른 학생", email="other@example.com", password_hash=hash_password("other-password"))
    session.add(other)
    session.flush()
    for key in ("uploads/aa/shared.pdf", "uploads/bb/mine-only.pdf"):
        (storage / key).parent.mkdir(parents=True, exist_ok=True)
        (storage / key).write_bytes(b"x")
    mine_blob = f"u/{user.id}/{uuid.uuid4().hex}/note.pdf"
    files = [
        File(user_id=user.id, origin=FileOrigin.USER_UPLOAD, filename="shared.pdf", storage_key="uploads/aa/shared.pdf", size_bytes=1),
        File(user_id=user.id, origin=FileOrigin.USER_UPLOAD, filename="mine.pdf", storage_key="uploads/bb/mine-only.pdf", size_bytes=1),
        File(user_id=user.id, origin=FileOrigin.USER_UPLOAD, filename="note.pdf", storage_key="blob:" + mine_blob, size_bytes=1),
        File(user_id=other.id, origin=FileOrigin.USER_UPLOAD, filename="shared.pdf", storage_key="uploads/aa/shared.pdf", size_bytes=1),
    ]
    session.add_all(files)
    session.flush()
    session.add_all([
        AiUsageLog(user_id=user.id, feature="vocab", provider="p", model="m", cost_usd=Decimal("0.01")),
        EventLog(user_id=user.id, name="app.active"),
        SearchEvent(user_id=user.id, query="내 개인 검색어", filters={"course": "x"}, success=True),
        SyncRun(user_id=user.id, status=SyncStatus.SUCCEEDED),
        ClassificationEvent(user_id=user.id, file_id=files[0].id, method=ClassificationMethod.RULE),
    ])
    session.commit()
    return {"other": other, "blob": mine_blob}


def test_delete_account_checks_password_and_confirm_text(client: TestClient, storage: Path) -> None:
    res = client.post("/api/account/delete", json={"password": "nope-nope", "confirm": "탈퇴"})
    assert res.status_code == 400 and "비밀번호" in res.json()["detail"]["message"]
    res = client.post("/api/account/delete", json={"password": TEST_PASSWORD, "confirm": "네"})
    assert res.status_code == 400 and "탈퇴" in res.json()["detail"]["message"]
    assert client.get("/api/auth/me").status_code == 200


def test_delete_account_removes_everything_but_anonymous_metrics(
    client: TestClient, session: Session, user: User, storage: Path
) -> None:
    seeded = _seed_user_data(session, user, storage)
    user_id = user.id
    unregistered = f"u/{user_id}/{uuid.uuid4().hex}/never-registered.pdf"
    fake = FakeBlob([str(seeded["blob"]), unregistered, f"u/{seeded['other'].id}/x/y.pdf"])  # type: ignore[union-attr]
    _use_blob(fake)

    res = client.post("/api/account/delete", json={"password": TEST_PASSWORD, "confirm": " 탈퇴 "})
    assert res.status_code == 200, res.text
    assert res.json() == {"files": 3, "blob_failed": False, "local_failed": 0}
    assert "clear-site-data" in res.headers
    assert client.get("/api/auth/me").status_code == 401  # 쿠키가 지워지고 계정도 없음

    session.expire_all()
    assert session.get(User, user_id) is None
    assert session.scalar(sa.select(sa.func.count()).select_from(File).where(File.user_id == user_id)) == 0
    # 내 Blob 경로 아래 실물(등록하지 않은 것 포함)만 지운다
    assert fake.prefixes == [f"u/{user_id}/"]
    assert sorted(fake.deleted) == sorted([str(seeded["blob"]), unregistered])
    # 내 PC 저장: 다른 사람이 같이 쓰는 실물은 남기고 나만 쓰던 것은 지운다
    assert (storage / "uploads/aa/shared.pdf").exists()
    assert not (storage / "uploads/bb/mine-only.pdf").exists()
    # 지표 기록은 사람 번호만 비워 남는다. 검색어는 비운다
    for model in (AiUsageLog, SearchEvent, SyncRun, ClassificationEvent):
        rows = session.scalars(sa.select(model)).all()
        assert len(rows) == 1 and rows[0].user_id is None, model.__tablename__
    search = session.scalars(sa.select(SearchEvent)).one()
    # 고른 검색 조건(course)은 지운다. 평소 검색(실험 태그 없음)에는 구분 사본도 적지 않는다(M3 요약 표와 같게 범위에서 빠짐)
    assert search.query == "" and search.filters == {} and search.success is True
    assert session.scalars(sa.select(EventLog).where(EventLog.name == "app.active")).one().user_id is None
    deleted = session.scalars(sa.select(EventLog).where(EventLog.name == "account.deleted")).one()
    assert deleted.user_id is None and deleted.props == {"cohort": "team", "files": 3, "feedback": 0}


def _no_blob() -> dict[str, object]:
    return {"lister": lambda prefix: [], "deleter": lambda paths: None}


def test_delete_account_keeps_experiment_records_and_their_scope(session: Session, user: User, tmp_path: Path) -> None:
    """탈퇴해도 탐색 실험 기록(m3-task·m3-gdrive)은 같은 범위로 세어진다(검색어·고른 조건만 지움). 평소 검색은 M3 요약
    표와 같게 실험 비교에서도 빠진다."""
    from app.domain.services.search_experiment import experiment_summary
    from app.domain.services.search_tasks import GDRIVE_TAG, TASK_TAG

    pilot = User(display_name="참가자", email="pilot@example.com", cohort=UserCohort.PILOT)
    observer = User(display_name="관찰자", email="observer@example.com", cohort=UserCohort.TEAM)
    session.add_all([pilot, observer])
    session.flush()
    start = utcnow() - timedelta(hours=1)
    session.add_all([
        # 과제 시작 행(search_tasks._begin·_finish가 남기는 꼴)과 과제 동안의 검색
        SearchEvent(user_id=pilot.id, query="", result_count=0, experiment_tag=TASK_TAG, session_key="m3-task-a",
                    filters={"task": "start", "position": 1, "cohort": "pilot", "outcome": "gave_up"},
                    started_at=start, ended_at=start + timedelta(seconds=40), elapsed_ms=40_000, success=False),
        SearchEvent(user_id=pilot.id, query="과제 중 검색어", result_count=3, experiment_tag=TASK_TAG,
                    session_key="m3-task-a", filters={"kind": "file"}, started_at=start + timedelta(seconds=5)),
        # 평소 검색(고른 조건이 있음)
        SearchEvent(user_id=pilot.id, query="평소 검색어", result_count=1,
                    filters={"kind": "file", "term_id": str(uuid.uuid4())}, started_at=start,
                    ended_at=start + timedelta(seconds=3), elapsed_ms=3000, success=True),
        # 관찰자(관리자)가 넣은 구글 드라이브 관찰값 한 묶음(파일럿 참가자를 관찰)
        *[SearchEvent(user_id=observer.id, query="", result_count=0, experiment_tag=GDRIVE_TAG,
                      filters={"observed": True, "cohort": "pilot", "batch": "b1", "position": i},
                      started_at=start, ended_at=start + timedelta(seconds=30), elapsed_ms=30_000, success=i == 1)
          for i in (1, 2)],
    ])
    session.commit()

    def counts(scope: str) -> dict[str, tuple[object, ...]]:
        s = experiment_summary(session, 7, scope=scope)
        return {g.group: (g.tasks, g.successes, g.entries, g.people, dict(g.outcomes)) for g in s.groups}

    before = {scope: counts(scope) for scope in ("pilot", "all")}
    assert before["pilot"]["m3-task"][:2] == (1, 0) and before["pilot"]["m3-gdrive"][:3] == (2, 1, 1)
    assert before["pilot"]["usual"][:2] == (1, 1)

    account_api.purge_account(session, pilot.id, tmp_path, **_no_blob())  # type: ignore[arg-type]
    account_api.purge_account(session, observer.id, tmp_path, **_no_blob())  # type: ignore[arg-type]
    session.expire_all()
    after = {scope: counts(scope) for scope in ("pilot", "all")}
    for scope in ("pilot", "all"):
        assert after[scope]["m3-task"] == before[scope]["m3-task"]  # 사람 수도 익명 키로 그대로
        assert after[scope]["m3-gdrive"] == before[scope]["m3-gdrive"]
        assert after[scope]["usual"][:2] == (0, 0)  # 평소 검색은 M3 요약 표처럼 빠진다

    rows = session.scalars(sa.select(SearchEvent)).all()
    assert all(r.user_id is None and r.query == "" for r in rows)
    assert not any(k in (r.filters or {}) for r in rows for k in ("kind", "term_id"))
    gdrive = [r.filters for r in rows if r.experiment_tag == GDRIVE_TAG]
    # 관찰 행의 구분은 관찰한 참가자 구분(pilot) 그대로다(넣은 관리자의 구분 team으로 덮지 않음). 익명 키는 적지 않는다
    assert all(f["cohort"] == "pilot" and f["batch"] == "b1" and f["observed"] is True for f in gdrive)
    assert not any("anon" in f for f in gdrive)
    usual = [r.filters for r in rows if r.experiment_tag is None]
    assert usual == [{}]


def _named_sync_run(owner: User) -> SyncRun:
    return SyncRun(
        user_id=owner.id, status=SyncStatus.PARTIAL, started_at=utcnow() - timedelta(hours=1), finished_at=utcnow(),
        course_count=2, assignment_count=8, term_count=1,
        errors=[{"stage": "assignments", "course_external_id": "2041", "error": "LmsPermissionError", "status_code": 403,
                 "path": "/api/v1/courses/2041/assignments", "message": "권한 없음"}],
        details={"scope": "current_term", "current_term": "2026년 2학기", "detail_course_count": 2, "trigger": "auto",
                 "courses": [{"external_id": "2040", "name": "이산수학", "term": "2026년 2학기", "assignment_count": 5,
                              "module_count": 3},
                             {"external_id": "2041", "name": "자료구조", "term": "2026년 2학기", "assignment_count": 3,
                              "access_restricted": True}]},
        verified_course_count=2, verified_assignment_count=8, verified_at=utcnow(),
        verified_details={"courses": [{"external_id": "2040", "assignment_count": 5},
                                      {"external_id": "2041", "assignment_count": 2}]},
    )


def _assert_counts_only(run: SyncRun, agreement_before: tuple[int, int]) -> None:
    import json

    from app.domain.services.sync_accuracy import course_agreement

    text = json.dumps([run.details, run.errors, run.verified_details], ensure_ascii=False)
    for secret in ("이산수학", "자료구조", "2026년 2학기", "2040", "2041", "/api/v1", "권한 없음"):
        assert secret not in text, secret
    assert run.errors == [{"stage": "assignments", "error": "LmsPermissionError", "status_code": 403}]
    assert run.details["scope"] == "current_term" and run.details["trigger"] == "auto"
    assert run.details["detail_course_count"] == 2 and "current_term" not in run.details
    assert [c["assignment_count"] for c in run.details["courses"]] == [5, 3]
    assert run.details["courses"][1]["access_restricted"] is True
    # M1 집계가 쓰는 개수 칸과 과목별 일치율은 그대로다
    assert (run.course_count, run.assignment_count, run.verified_course_count, run.verified_assignment_count) == (2, 8, 2, 8)
    assert course_agreement(run.details, run.verified_details) == agreement_before


def test_delete_account_keeps_only_counts_in_sync_runs(session: Session, user: User, tmp_path: Path) -> None:
    from app.domain.services.sync_accuracy import course_agreement

    run = _named_sync_run(user)
    session.add(run)
    session.commit()
    agreement = course_agreement(run.details, run.verified_details)
    assert agreement == (1, 2)
    account_api.purge_account(session, user.id, tmp_path, **_no_blob())  # type: ignore[arg-type]
    session.expire_all()
    kept = session.scalars(sa.select(SyncRun)).one()
    assert kept.user_id is None
    _assert_counts_only(kept, agreement)


def test_eclass_delete_keeps_only_counts_in_my_sync_runs(
    client: TestClient, session: Session, user: User, storage: Path
) -> None:
    from app.domain.services.sync_accuracy import course_agreement

    _seed_eclass(session, user)
    run = _named_sync_run(user)
    other_user = User(display_name="다른 학생", email="other-sync@example.com")
    session.add_all([run, other_user])
    session.flush()
    other = _named_sync_run(other_user)
    session.add(other)
    session.commit()
    agreement = course_agreement(run.details, run.verified_details)
    assert client.delete("/api/account/eclass-data").status_code == 200
    session.expire_all()
    mine = session.get(SyncRun, run.id)
    assert mine is not None and mine.user_id == user.id  # 행과 사람 번호는 남고 이름·번호만 지운다
    _assert_counts_only(mine, agreement)
    theirs = session.get(SyncRun, other.id)
    assert theirs is not None and theirs.details["courses"][0]["name"] == "이산수학"  # 다른 사람 기록은 그대로


def test_eclass_delete_clears_hints_taken_from_eclass_submissions(
    client: TestClient, session: Session, user: User, storage: Path
) -> None:
    ids = _seed_eclass(session, user)
    lms_file = session.scalars(sa.select(File).where(File.source == Source.CANVAS)).one()
    batch = uuid.uuid4()
    from_eclass = SearchTask(user_id=user.id, batch_id=batch, position=1, file_id=lms_file.id, course_id=ids["course"],
                             week_no=3, hint="제출물 본문에서 고른 구절입니다 다섯 낱말 이상", status=SearchTaskStatus.GAVE_UP,
                             session_key="m3-task-x", started_at=utcnow(), ended_at=utcnow())
    from_mine = SearchTask(user_id=user.id, batch_id=batch, position=2, file_id=ids["my_note"], course_id=ids["course"],
                           week_no=1, hint="내가 올린 필기 본문에서 고른 구절입니다 여러 낱말", status=SearchTaskStatus.GAVE_UP,
                           session_key="m3-task-y", started_at=utcnow(), ended_at=utcnow())
    session.add_all([from_eclass, from_mine])
    session.commit()
    assert client.delete("/api/account/eclass-data").status_code == 200
    session.expire_all()
    cleared = session.get(SearchTask, from_eclass.id)
    assert cleared is not None and cleared.hint == "" and cleared.week_no is None and cleared.file_id is None
    kept = session.get(SearchTask, from_mine.id)
    assert kept is not None and kept.hint.startswith("내가 올린 필기") and kept.file_id == ids["my_note"]
    hints = [t["hint"] for t in client.get("/api/search-tasks").json()["tasks"]]
    assert not any("제출물 본문" in h for h in hints)


@pytest.mark.parametrize(("cohort", "gated"), [(UserCohort.TEAM, True), (UserCohort.PILOT, True),
                                               (UserCohort.DEMO, False), (UserCohort.TEST, False)])
def test_demo_and_test_accounts_skip_the_privacy_gate(
    client: TestClient, session: Session, user: User, cohort: UserCohort, gated: bool
) -> None:
    user.cohort = cohort
    user.privacy_version = None
    session.commit()
    assert client.get("/api/auth/me").json()["privacy_required"] is gated


def test_blob_failure_is_left_to_the_daily_sweep(client: TestClient, session: Session, user: User, storage: Path) -> None:
    seeded = _seed_user_data(session, user, storage)
    fake = FakeBlob([str(seeded["blob"])], fail=True)
    _use_blob(fake)
    res = client.post("/api/account/delete", json={"password": TEST_PASSWORD, "confirm": "탈퇴"})
    assert res.status_code == 200 and res.json()["blob_failed"] is True
    # 하루 1회 고아 정리가 탈퇴한 사람의 u/<id>/ 경로도 지운다(행이 없고 2시간 지난 실물)
    swept: list[str] = []
    result = sweep_orphan_blobs(session, lister=FakeBlob([str(seeded["blob"])]).lister, deleter=swept.extend,
                                now=datetime(2026, 11, 20, tzinfo=UTC))
    assert result["removed"] == 1 and swept == [seeded["blob"]]


# --- eClass 데이터만 지우기 -----------------------------------------------------------------


def _seed_eclass(session: Session, user: User) -> dict[str, uuid.UUID]:
    conn = LmsConnection(user_id=user.id, provider=LmsProvider.CANVAS, base_url=settings.CANVAS_BASE_URL.strip().rstrip("/"),
                         token_ciphertext="encrypted", token_set_at=utcnow())
    term = Term(user_id=user.id, source=Source.CANVAS, external_id="t1", name="2026년 2학기", sort_key=1)
    session.add_all([conn, term])
    session.flush()
    course = Course(user_id=user.id, term_id=term.id, connection_id=conn.id, source=Source.CANVAS, external_id="c1", name="이산수학")
    manual = Course(user_id=user.id, source=Source.MANUAL, name="내가 만든 과목")
    session.add_all([course, manual])
    session.flush()
    module = CourseModule(course_id=course.id, source=Source.CANVAS, external_id="m1", name="1주차", week_no=1)
    assignment = Assignment(course_id=course.id, source=Source.CANVAS, external_id="a1", title="과제 1")
    session.add_all([module, assignment])
    session.flush()
    item = ModuleItem(module_id=module.id, source=Source.CANVAS, external_id="i1", title="강의안", kind=ModuleItemKind.FILE)
    submission = Submission(assignment_id=assignment.id, user_id=user.id, source=Source.CANVAS, external_id="s1")
    project = Project(user_id=user.id, kind=ProjectKind.TEAM_PROJECT, title="팀 프로젝트", template_key="team_project_v1")
    session.add_all([item, submission, project])
    session.flush()
    lms_file = File(user_id=user.id, origin=FileOrigin.LMS_SUBMISSION, filename="제출.pdf", source=Source.CANVAS, external_id="f1")
    my_note = File(user_id=user.id, origin=FileOrigin.USER_UPLOAD, filename="필기.pdf", course_id=course.id, term_id=term.id,
                   week_no=1, module_item_id=item.id, storage_key="uploads/cc/note.pdf", size_bytes=1)
    my_other = File(user_id=user.id, origin=FileOrigin.USER_UPLOAD, filename="다른 필기.pdf", course_id=manual.id, week_no=2)
    session.add_all([lms_file, my_note, my_other])
    session.flush()
    session.add(SubmissionFile(submission_id=submission.id, file_id=lms_file.id))
    lms_event = CalendarEvent(user_id=user.id, kind=CalendarKind.LMS_EVENT, title="eClass 일정", start_at=utcnow(),
                              source=Source.CANVAS, external_id="event:1", course_id=course.id)
    my_event = CalendarEvent(user_id=user.id, kind=CalendarKind.EXAM, title="중간고사", start_at=utcnow(), course_id=course.id)
    course_only = Artifact(user_id=user.id, kind=ArtifactKind.SUMMARY, title="요약", course_id=course.id)
    with_project = Artifact(user_id=user.id, kind=ArtifactKind.SUMMARY, title="프로젝트 요약", course_id=course.id,
                            project_id=project.id)
    session.add_all([lms_event, my_event, course_only, with_project])
    session.commit()
    return {"course": course.id, "manual": manual.id, "my_note": my_note.id, "my_other": my_other.id,
            "my_event": my_event.id, "with_project": with_project.id, "course_only": course_only.id}


def test_eclass_data_counts_then_delete_keeps_my_files(client: TestClient, session: Session, user: User, storage: Path) -> None:
    ids = _seed_eclass(session, user)
    counts = client.get("/api/account/eclass-data").json()
    assert counts == {"connected": True, "terms": 1, "courses": 1, "assignments": 1, "files": 1, "calendar_events": 1,
                      "artifacts": 1, "my_files_unlinked": 1, "assignment_links": 0}
    res = client.delete("/api/account/eclass-data")
    assert res.status_code == 200 and res.json()["courses"] == 1

    session.expire_all()
    def count(model: type, *where: object) -> int:
        return session.scalar(sa.select(sa.func.count()).select_from(model).where(*where)) or 0  # type: ignore[arg-type]

    for model in (Term, Assignment, Submission, SubmissionFile, CourseModule, ModuleItem):
        assert count(model) == 0, model.__tablename__
    # 11/26: 프로젝트의 과목(kind=PROJECT)도 직접 만든 과목이라 eClass 데이터 지우기에서 남는다
    assert count(Course, Course.kind == CourseKind.LECTURE) == 1 and session.get(Course, ids["manual"]) is not None
    assert count(Course, Course.kind == CourseKind.PROJECT) == 1
    assert count(File, File.source == Source.CANVAS) == 0
    note = session.get(File, ids["my_note"])
    assert note is not None and note.course_id is None and note.week_no is None and note.module_item_id is None
    assert note.term_id is None
    other = session.get(File, ids["my_other"])
    assert other is not None and other.course_id == ids["manual"] and other.week_no == 2  # 다른 과목 파일은 그대로
    event = session.get(CalendarEvent, ids["my_event"])
    assert event is not None and event.course_id is None
    assert count(CalendarEvent, CalendarEvent.source == Source.CANVAS) == 0
    assert session.get(Artifact, ids["course_only"]) is None
    kept = session.get(Artifact, ids["with_project"])
    assert kept is not None and kept.course_id is None
    assert count(LmsConnection, LmsConnection.token_ciphertext.is_not(None)) == 0
    # 연결 행은 다음 요청에서 빈 것으로 다시 생긴다
    me = client.get("/api/auth/me").json()
    assert me["lms"]["token_saved"] is False
    assert client.get("/api/account/eclass-data").json()["courses"] == 0


def test_eclass_delete_waits_for_running_sync(client: TestClient, session: Session, user: User, storage: Path) -> None:
    session.add(SyncRun(user_id=user.id, status=SyncStatus.RUNNING, started_at=utcnow()))
    session.commit()
    assert client.delete("/api/account/eclass-data").status_code == 409


# --- 파일럿 데이터 지우기 스크립트 -------------------------------------------------------------


def _load_script():  # noqa: ANN202
    spec = importlib.util.spec_from_file_location("delete_pilot_data", ROOT / "scripts" / "delete_pilot_data.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_delete_pilot_script_previews_then_deletes_only_pilots(
    session: Session, user: User, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    script = _load_script()
    pilots = [User(display_name=f"참가자{i}", email=f"p{i}@example.com", cohort=UserCohort.PILOT) for i in range(2)]
    session.add_all(pilots)
    session.flush()
    session.add(File(user_id=pilots[0].id, origin=FileOrigin.USER_UPLOAD, filename="a.pdf"))
    session.commit()

    assert script.run(session, tmp_path, yes=False) == 0
    out = capsys.readouterr().out
    assert "파일럿 참가자 2명" in out and "p0@example.com" not in out  # 개수만
    assert session.scalar(sa.select(sa.func.count()).select_from(User)) == 3

    assert script.run(session, tmp_path, yes=True, lister=lambda prefix: [], deleter=lambda paths: None) == 0
    session.expire_all()
    left = session.scalars(sa.select(User)).all()
    assert [u.id for u in left] == [user.id]
    assert session.scalar(sa.select(sa.func.count()).select_from(File)) == 0


def test_delete_pilot_script_also_deletes_pilot_feedback(
    session: Session, user: User, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """12/31 삭제: 지우는 참가자의 의견 글과, 먼저 탈퇴해 사람 번호가 빈 파일럿 의견 글을 지운다. 팀원 글은 남긴다."""
    from app.domain.models import Feedback, FeedbackKind

    script = _load_script()
    pilot = User(display_name="참가자", email="p@example.com", cohort=UserCohort.PILOT)
    session.add(pilot)
    session.flush()
    session.add_all([
        Feedback(user_id=pilot.id, cohort=UserCohort.PILOT, kind=FeedbackKind.BUG, body="참가자 글"),
        Feedback(user_id=None, cohort=UserCohort.PILOT, kind=FeedbackKind.BUG, body="먼저 탈퇴한 참가자 글"),
        Feedback(user_id=None, cohort=UserCohort.TEAM, kind=FeedbackKind.BUG, body="탈퇴한 팀원 글"),
        Feedback(user_id=user.id, cohort=UserCohort.TEAM, kind=FeedbackKind.SUGGESTION, body="팀원 글"),
    ])
    session.commit()

    assert script.run(session, tmp_path, yes=False) == 0
    out = capsys.readouterr().out
    assert "지울 의견 글 2개" in out and "참가자 글" not in out
    assert script.run(session, tmp_path, yes=True, lister=lambda prefix: [], deleter=lambda paths: None) == 0
    session.expire_all()
    assert sorted(session.scalars(sa.select(Feedback.body)).all()) == ["탈퇴한 팀원 글", "팀원 글"]
