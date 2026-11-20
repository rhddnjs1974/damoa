"""지표 범위(파일럿만·전체), 파일럿 현황 카드, M1 동기화 정확도와 팀원 입력(11/20 6번 묶음). 합성 데이터만."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import settings
from app.domain.models import (
    AiUsageLog,
    Feedback,
    FeedbackKind,
    FeedbackStatus,
    File,
    FileOrigin,
    LmsConnection,
    LmsProvider,
    SimilarKind,
    SimilarPair,
    SimilarResolution,
    SimilarStatus,
    Source,
    SyncRun,
    SyncStatus,
    User,
    UserCohort,
    utcnow,
)
from app.domain.services.metric_scope import cohort_counts, excluded_counts, scope_user_ids
from app.domain.services.metrics import log_event
from app.domain.services.pilot_status import signup_state
from app.domain.services.reuse import reuse_summary
from app.domain.services.similar_files import similar_quality
from app.domain.services.sync_accuracy import count_agreement, course_agreement

from .conftest import TEST_EMAIL


def _person(session: Session, name: str, cohort: UserCohort) -> User:
    u = User(display_name=name, email=f"{name}-{uuid.uuid4().hex[:6]}@example.com", password_hash="x", cohort=cohort)
    session.add(u)
    session.flush()
    return u


@pytest.fixture
def admin(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(settings, "ADMIN_EMAILS", TEST_EMAIL)
    return client


# ---------- 범위 ----------


def test_cohort_counts_and_excluded(session: Session, user: User) -> None:
    _person(session, "p1", UserCohort.PILOT)
    _person(session, "p2", UserCohort.PILOT)
    _person(session, "d", UserCohort.DEMO)
    _person(session, "t", UserCohort.TEST)
    session.commit()
    assert cohort_counts(session) == {"team": 1, "pilot": 2, "demo": 1, "test": 1}
    assert excluded_counts(session, "pilot") == {"team": 1, "demo": 1, "test": 1}
    assert excluded_counts(session, "all") == {"demo": 1, "test": 1}
    assert len(scope_user_ids(session, "pilot")) == 2 and len(scope_user_ids(session, "all")) == 3
    with pytest.raises(ValueError):
        excluded_counts(session, "demo")


def test_reuse_active_users_follow_the_scope(session: Session, user: User) -> None:
    pilot, demo = _person(session, "p", UserCohort.PILOT), _person(session, "d", UserCohort.DEMO)
    for u in (user, pilot, demo):
        log_event(session, "app.active", user_id=u.id)
    log_event(session, "reuse.quiz_retry", user_id=pilot.id, props={"ref_id": str(uuid.uuid4())})
    session.commit()
    s_pilot, _ = reuse_summary(session, 7, scope="pilot")
    s_all, _ = reuse_summary(session, 7, scope="all")
    s_none, _ = reuse_summary(session, 7)
    assert (s_pilot.active_users, s_pilot.reuse_users) == (1, 1)
    assert (s_all.active_users, s_all.reuse_users) == (2, 1)  # 시연 계정은 '전체'에서도 빠진다
    assert s_none.active_users == 3  # 범위 없이 부르면 거르지 않는다(지표 밖 호출)


def test_similar_quality_follows_the_scope(session: Session, user: User) -> None:
    pilot = _person(session, "p", UserCohort.PILOT)

    def pair(owner: User, resolution: SimilarResolution) -> None:
        a, b = (File(user_id=owner.id, origin=FileOrigin.USER_UPLOAD, source=Source.MANUAL, filename=f"{i}.txt",
                     size_bytes=1) for i in range(2))
        session.add_all([a, b])
        session.flush()
        session.add(SimilarPair(user_id=owner.id, file_a_id=a.id, file_b_id=b.id, kind=SimilarKind.SIMILAR, score=0.5,
                                status=SimilarStatus.RESOLVED, resolution=resolution, resolved_at=utcnow()))

    pair(user, SimilarResolution.NOT_SIMILAR)
    pair(pilot, SimilarResolution.MERGE)
    session.commit()
    since = utcnow() - timedelta(days=1)
    assert similar_quality(session, since=since, scope="pilot")["resolved"] == 1
    assert similar_quality(session, since=since, scope="pilot")["not_similar_rate"] == 0.0
    assert similar_quality(session, since=since, scope="all")["not_similar_rate"] == 0.5


def test_scope_param_on_every_metric_api(admin: TestClient) -> None:
    for path in ("/api/metrics/reuse", "/api/metrics/summary", "/api/metrics/quality", "/api/metrics/sync"):
        body = admin.get(path).json()
        assert body["scope"] == "pilot" and body["excluded"] == {"team": 1, "demo": 0, "test": 0}, path
        assert admin.get(path, params={"scope": "all"}).json()["scope"] == "all", path
        assert admin.get(path, params={"scope": "everyone"}).status_code == 422, path


# ---------- 파일럿 현황 ----------


def test_signup_state_needs_code_contact_and_room() -> None:
    assert signup_state(None, "메일", 30, 0) == (False, "파일럿 가입 코드(PILOT_SIGNUP_CODE)가 없습니다")
    assert signup_state("code", "  ", 30, 0)[0] is False
    assert signup_state("code", "메일", 30, 30) == (False, "가입 상한에 닿았습니다")
    assert signup_state("code", "메일", 30, 29) == (True, None)


def test_signup_state_uses_the_signup_code_rules() -> None:
    """배포 서버 최소 길이(12자)보다 짧은 코드, 팀원 코드와 같은 코드는 '받는 중'이 아니다(가입 API와 같은 규칙)."""
    open_, reason = signup_state("pilot2026", "메일", 30, 0, min_code_chars=12)
    assert open_ is False and reason is not None and "12자" in reason
    same = signup_state("same-code-123456", "메일", 30, 0, team_code=" same-code-123456 ", min_code_chars=12)
    assert same[0] is False and same[1] is not None and "팀원" in same[1]
    assert signup_state("pilot-code-2026", "메일", 30, 0, team_code="team-code-2026", min_code_chars=12) == (True, None)


@pytest.mark.parametrize(
    ("pilot_code", "team_code", "min_chars"),
    [("pilot2026", None, 12), ("pilot2026", "team-code-long-1", 12), ("same-code-123456", "same-code-123456", 12),
     ("pilot-code-2026", "team-code-2026", 12), ("pilot2026", None, 1), (None, "team-code-2026", 1)],
)
def test_signup_state_matches_what_signup_does(
    session: Session, pilot_code: str | None, team_code: str | None, min_chars: int
) -> None:
    """카드가 '받는 중'이면 그 코드로 가입한 사람이 파일럿이 되고, 아니면 파일럿으로 가입되지 않는다."""
    from app.domain.services.auth import AuthError, signup

    open_, _ = signup_state(pilot_code, "메일", 30, 0, team_code=team_code, min_code_chars=min_chars)
    try:
        made = signup(session, email=f"{uuid.uuid4().hex[:8]}@example.com", password="password-1234",
                      display_name="참가자", code=pilot_code or "", expected_code=team_code, min_code_chars=min_chars,
                      pilot_code=pilot_code, pilot_limit=30, pilot_open=True)
        became_pilot = made.cohort == UserCohort.PILOT
    except AuthError:
        became_pilot = False
    session.rollback()
    assert became_pilot is open_


def test_pilot_status_card_reads_the_team_code(session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.domain.services.pilot_status import pilot_status

    monkeypatch.setattr(settings, "SIGNUP_CODE", "same-code-123456")
    s = pilot_status(session, limit=30, code="same-code-123456", contact="메일")
    assert s.signup_open is False and s.signup_closed_reason is not None and "팀원" in s.signup_closed_reason
    short = pilot_status(session, limit=30, code="pilot2026", contact="메일", team_code=None, min_code_chars=12)
    assert short.signup_open is False


def test_pilot_status_is_counts_only(
    admin: TestClient, anon_client: TestClient, session: Session, user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "PILOT_SIGNUP_LIMIT", 30)
    monkeypatch.setattr(settings, "PILOT_SIGNUP_CODE", "pilot-code-xyz")
    monkeypatch.setattr(settings, "PRIVACY_CONTACT", "")
    p1, p2 = _person(session, "비밀참가자", UserCohort.PILOT), _person(session, "p2", UserCohort.PILOT)
    p3 = _person(session, "p3", UserCohort.PILOT)
    _person(session, "d", UserCohort.DEMO)
    log_event(session, "app.active", user_id=p1.id)
    old = log_event(session, "app.active", user_id=p3.id)
    old.created_at = utcnow() - timedelta(days=10)  # 7일 밖: 최근 7일 활동자가 아니다
    session.add(LmsConnection(user_id=p2.id, provider=LmsProvider.CANVAS, base_url="https://lms.example.com",
                              token_ciphertext="암호문"))
    session.add(LmsConnection(user_id=p1.id, provider=LmsProvider.CANVAS, base_url="https://lms.example.com"))
    for i, (owner, origin) in enumerate([(p1, FileOrigin.USER_UPLOAD), (p1, FileOrigin.PROJECT),
                                         (p2, FileOrigin.LMS_SUBMISSION), (user, FileOrigin.USER_UPLOAD)]):
        session.add(File(user_id=owner.id, origin=origin, source=Source.MANUAL, filename=f"비밀파일{i}.txt", size_bytes=1))

    def ai(owner: User | None, cost: str | None, error: str | None = None) -> None:
        session.add(AiUsageLog(user_id=owner.id if owner else None, feature="tool.vocab", provider="t", model="m",
                               cost_usd=Decimal(cost) if cost is not None else None, success=error is None, error=error,
                               created_at=utcnow()))

    ai(p1, "0.25")
    ai(p2, None)
    ai(p1, "0", error="reserved")
    ai(user, "1.0")  # 팀원: 파일럿 몫이 아니다
    ai(None, "2.0")  # 탈퇴해 사람 번호가 비워진 호출
    session.commit()

    res = admin.get("/api/metrics/pilot")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["cohorts"] == {"team": 1, "pilot": 3, "demo": 1, "test": 0}
    assert (body["pilot_users"], body["signup_limit"], body["signup_open"]) == (3, 30, False)
    assert "PRIVACY_CONTACT" in body["signup_closed_reason"]
    # 활동자: p1(화면 열기·AI), p2(AI). p3은 10일 전에만 써서 빠진다
    assert (body["active_7d"], body["eclass_connected"], body["files"], body["file_users"]) == (2, 1, 2, 1)
    assert body["ai_cost_month_usd"] == pytest.approx(0.25)
    assert (body["ai_calls_month"], body["ai_unknown_cost_calls_month"]) == (2, 1)
    for secret in ("비밀참가자", "비밀파일", str(p1.id), p1.email):
        assert secret not in res.text
    monkeypatch.setattr(settings, "ADMIN_EMAILS", "")
    assert admin.get("/api/metrics/pilot").status_code == 403
    anon_client.cookies.clear()
    assert anon_client.get("/api/metrics/pilot").status_code == 401


def test_pilot_status_counts_pilot_feedback_only(admin: TestClient, session: Session, user: User) -> None:
    """11/20 2차 검토: 파일럿 현황 카드에 받은 의견 수(최근 7일)와 확인하지 않은 수. 보낸 때의 구분 사본으로 가르고 수만 준다."""
    p = _person(session, "의견참가자", UserCohort.PILOT)
    d = _person(session, "시연", UserCohort.DEMO)

    def fb(owner: User | None, cohort: UserCohort, *, days_ago: int = 0, seen: bool = False) -> None:
        session.add(Feedback(user_id=owner.id if owner else None, cohort=cohort, kind=FeedbackKind.BUG,
                             body="비밀의견글", status=FeedbackStatus.SEEN if seen else FeedbackStatus.NEW,
                             created_at=utcnow() - timedelta(days=days_ago)))

    fb(p, UserCohort.PILOT)
    fb(p, UserCohort.PILOT, seen=True)
    fb(None, UserCohort.PILOT)  # 탈퇴해 사람 번호가 빈 파일럿 의견도 사본으로 센다
    fb(p, UserCohort.PILOT, days_ago=10)  # 7일 밖: 기간 수에는 없고, 확인하지 않은 수에는 있다
    fb(user, UserCohort.TEAM)  # 팀원 의견은 파일럿 카드에 없다
    fb(d, UserCohort.DEMO)
    session.commit()
    res = admin.get("/api/metrics/pilot")
    assert res.status_code == 200, res.text
    body = res.json()
    assert (body["feedback_7d"], body["feedback_unseen"]) == (3, 3)
    assert "비밀의견글" not in res.text and "의견참가자" not in res.text and str(p.id) not in res.text


# ---------- M1 ----------


def test_agreement_helpers() -> None:
    assert count_agreement(67, 67) == 1.0 and count_agreement(0, 0) == 1.0
    assert count_agreement(120, 124) == pytest.approx(120 / 124) and count_agreement(5, 0) == 0.0
    details = {"courses": [{"external_id": "1", "assignment_count": 5}, {"external_id": "2", "assignment_count": 3},
                           {"external_id": "3", "assignment_count": None}]}
    verified = {"courses": [{"external_id": "1", "assignment_count": 5}, {"external_id": "2", "assignment_count": 4},
                            {"external_id": "3", "assignment_count": 1}, {"external_id": "9", "assignment_count": 1}]}
    assert course_agreement(details, verified) == (1, 2)  # 못 받은 과목(null)과 없는 과목은 뺀다
    assert course_agreement(details, None) == (0, 0)


def _run(session: Session, owner: User, *, status: SyncStatus = SyncStatus.SUCCEEDED, seconds: float = 60,
         courses: int = 10, assignments: int = 20, scope: str = "current_term", ago: timedelta = timedelta(hours=1)) -> SyncRun:
    start = utcnow() - ago
    run = SyncRun(user_id=owner.id, status=status, started_at=start,
                  finished_at=None if status == SyncStatus.RUNNING else start + timedelta(seconds=seconds),
                  course_count=courses, assignment_count=assignments, details={"scope": scope})
    session.add(run)
    session.flush()
    return run


def test_sync_metric_runs_and_agreement(admin: TestClient, session: Session, user: User) -> None:
    pilot = _person(session, "p", UserCohort.PILOT)
    _run(session, user, seconds=30, courses=10, assignments=20)
    _run(session, user, seconds=90, courses=12, assignments=24, status=SyncStatus.PARTIAL)
    _run(session, user, seconds=600, courses=60, assignments=300, scope="all")
    _run(session, user, status=SyncStatus.FAILED, seconds=5)
    _run(session, user, status=SyncStatus.RUNNING)
    _run(session, user, ago=timedelta(days=40))  # 기간 밖
    checked = _run(session, user, courses=10, assignments=20, ago=timedelta(days=40))  # 기간 밖이어도 일치율에는 든다
    checked.verified_course_count, checked.verified_assignment_count = 10, 25
    checked.verified_at = utcnow()
    other = _run(session, user, courses=8, assignments=0)
    other.verified_course_count, other.verified_assignment_count = 10, 0
    other.verified_at = utcnow()
    _run(session, pilot, seconds=10)
    session.commit()

    body = admin.get("/api/metrics/sync", params={"days": 7, "scope": "all"}).json()
    r = body["runs"]
    assert (r["runs"], r["users"], r["succeeded"], r["failed"]) == (7, 2, 5, 1)
    assert r["by_status"] == {"RUNNING": 1, "SUCCEEDED": 4, "PARTIAL": 1, "FAILED": 1}
    cur = next(g for g in r["groups"] if g["sync_scope"] == "current_term")
    assert [g["sync_scope"] for g in r["groups"]] == ["current_term", "all"]
    # 이번 학기 끝난 실행: 30·90·60(other)·10(파일럿)초
    assert (cur["runs"], cur["timed_runs"], cur["median_seconds"]) == (4, 4, 45.0)
    assert cur["mean_seconds"] == pytest.approx(47.5) and cur["mean_courses"] == pytest.approx((10 + 12 + 8 + 10) / 4)
    a = body["agreement"]
    assert (a["verified_runs"], a["course_runs"], a["assignment_runs"]) == (2, 2, 2)
    assert a["course_rate"] == pytest.approx((1.0 + 0.8) / 2) and a["course_exact"] == 1
    assert a["assignment_rate"] == pytest.approx((20 / 25 + 1.0) / 2) and a["assignment_exact"] == 1
    assert a["detail_rate"] is None

    pilot_only = admin.get("/api/metrics/sync", params={"days": 7}).json()
    assert pilot_only["runs"]["runs"] == 1 and pilot_only["agreement"]["verified_runs"] == 0


def test_team_member_enters_counts_for_the_latest_finished_run(client: TestClient, session: Session, user: User) -> None:
    assert client.get("/api/sync/verification").json() == {"allowed": True, "run": None}
    assert client.put("/api/sync/verification", json={"run_id": str(uuid.uuid4()), "course_count": 1,
                                                      "assignment_count": 1}).status_code == 404
    old = _run(session, user, ago=timedelta(hours=3))
    latest = _run(session, user, ago=timedelta(hours=2), courses=67, assignments=120)
    _run(session, user, status=SyncStatus.FAILED, ago=timedelta(hours=1))  # 실패한 실행은 넣을 대상이 아니다
    session.commit()
    got = client.get("/api/sync/verification").json()
    assert got["allowed"] and got["run"]["id"] == str(latest.id) and got["run"]["course_count"] == 67

    stale = client.put("/api/sync/verification", json={"run_id": str(old.id), "course_count": 67, "assignment_count": 124})
    assert stale.status_code == 409
    res = client.put("/api/sync/verification", json={"run_id": str(latest.id), "course_count": 67, "assignment_count": 124})
    assert res.status_code == 200, res.text
    assert (res.json()["run"]["verified_course_count"], res.json()["run"]["verified_assignment_count"]) == (67, 124)
    session.refresh(latest)
    assert latest.verified_at is not None and latest.verification_note
    assert client.put("/api/sync/verification", json={"run_id": str(latest.id), "course_count": -1,
                                                      "assignment_count": 1}).status_code == 422

    assert client.delete("/api/sync/verification").status_code == 204
    session.refresh(latest)
    assert latest.verified_course_count is None and latest.verified_at is None


@pytest.mark.parametrize("cohort", [UserCohort.PILOT, UserCohort.DEMO, UserCohort.TEST])
def test_only_team_members_enter_counts(client: TestClient, session: Session, user: User, cohort: UserCohort) -> None:
    run = _run(session, user)
    user.cohort = cohort
    session.commit()
    assert client.get("/api/sync/verification").json() == {"allowed": False, "run": None}
    res = client.put("/api/sync/verification", json={"run_id": str(run.id), "course_count": 1, "assignment_count": 1})
    assert res.status_code == 403
    assert client.delete("/api/sync/verification").status_code == 403


# ---------- 사용 통계(Amplitude) ----------


@pytest.mark.parametrize(("cohort", "sends"), [(UserCohort.TEAM, True), (UserCohort.PILOT, True),
                                               (UserCohort.DEMO, False), (UserCohort.TEST, False)])
def test_me_carries_the_cohort_and_hides_the_analytics_key_for_demo_and_test(
    client: TestClient, session: Session, user: User, monkeypatch: pytest.MonkeyPatch, cohort: UserCohort, sends: bool
) -> None:
    monkeypatch.setattr(settings, "AMPLITUDE_API_KEY", "public-browser-key")
    user.cohort = cohort
    session.commit()
    me = client.get("/api/auth/me").json()
    assert me["cohort"] == str(cohort)
    assert me["analytics"]["api_key"] == ("public-browser-key" if sends else None)


def test_month_cost_of_deleted_people_stays_in_the_total(admin: TestClient, session: Session) -> None:
    """탈퇴해 사람 번호가 비워진 호출: 이번 달 총비용(실제 지출)에는 들고 1인당(범위)에는 들지 않는다."""
    session.add(AiUsageLog(user_id=None, feature="tool.vocab", provider="t", model="m", cost_usd=Decimal("0.3"),
                           success=True, created_at=datetime.now(UTC)))
    session.commit()
    m = admin.get("/api/metrics/summary", params={"scope": "all"}).json()["cost_month"]
    assert m["cost_usd"] == pytest.approx(0.3) and m["scope_cost_usd"] == 0 and m["scope_calls"] == 0
