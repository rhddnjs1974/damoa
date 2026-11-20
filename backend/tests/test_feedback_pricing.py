"""앱 안 의견 보내기(후보 19)와 가격 제시 반응(후보 21). 11/20 6번 묶음. 합성 데이터만."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.account import purge_account
from app.config import settings
from app.domain.models import EventLog, Feedback, FeedbackStatus, User, UserCohort
from app.domain.services import feedback as feedback_service
from app.domain.services import pricing as pricing_service
from app.domain.services.feedback import clean_browser, clean_path, feedback_summary, submit_feedback
from app.domain.services.pricing import DEFAULT_PLANS, price_plans, pricing_summary, record_response, record_shown

from .conftest import TEST_EMAIL

# 한국 시각 11/20 12:00
NOW = datetime(2026, 11, 20, 3, 0, tzinfo=UTC)
START = NOW - timedelta(days=7)
END = NOW + timedelta(days=1)


def _person(session: Session, name: str, cohort: UserCohort = UserCohort.PILOT) -> User:
    u = User(display_name=name, email=f"{name}@example.com", password_hash="x", cohort=cohort)
    session.add(u)
    session.flush()
    return u


@pytest.fixture
def admin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ADMIN_EMAILS", TEST_EMAIL)


# ---------------------------------------------------------------------------
# 의견 보내기
# ---------------------------------------------------------------------------


def test_clean_path_drops_query_and_hash() -> None:
    assert clean_path("/search?q=비밀 검색어") == "/search"
    assert clean_path("/courses/abc#week-3") == "/courses/abc"
    assert clean_path("https://evil.example/x") is None
    assert clean_path("//evil.example/x") is None
    assert clean_path(None) is None
    assert len(clean_path("/" + "a" * 999) or "") == 300


def test_clean_browser_keeps_name_and_version_only() -> None:
    assert clean_browser("Chrome 131") == "Chrome 131"
    assert clean_browser("Firefox <script>132") == "Firefox script132"
    assert clean_browser("") is None


def test_send_feedback_saves_cohort_path_without_query(client: TestClient, session: Session, user: User) -> None:
    user.cohort = UserCohort.PILOT
    session.commit()
    res = client.post("/api/feedback", json={"kind": "bug", "body": "  업로드가 멈춥니다  ",
                                             "path": "/search?q=내 검색어", "browser": "Chrome 131"})
    assert res.status_code == 201, res.text
    row = session.scalars(sa.select(Feedback)).one()
    assert row.body == "업로드가 멈춥니다"
    assert row.path == "/search"
    assert row.browser == "Chrome 131"
    assert row.cohort == UserCohort.PILOT
    assert row.status == FeedbackStatus.NEW
    assert row.user_id == user.id


def test_send_feedback_rejects_bad_input(client: TestClient) -> None:
    assert client.post("/api/feedback", json={"kind": "bug", "body": "   "}).status_code == 422
    assert client.post("/api/feedback", json={"kind": "praise", "body": "좋아요"}).status_code == 422
    assert client.post("/api/feedback", json={"kind": "bug", "body": "가" * 2001}).status_code == 422
    assert client.post("/api/feedback", json={"kind": "bug", "body": "가" * 2000}).status_code == 201


def test_send_feedback_needs_login(anon_client: TestClient) -> None:
    assert anon_client.post("/api/feedback", json={"kind": "bug", "body": "x"}).status_code == 401


def test_daily_limit_per_user_resets_next_kst_day(session: Session) -> None:
    u = _person(session, "하루상한")
    for _ in range(feedback_service.FEEDBACK_DAILY_LIMIT):
        submit_feedback(session, u, kind="suggestion", body="제안", now=NOW)
    with pytest.raises(feedback_service.FeedbackLimitError):
        submit_feedback(session, u, kind="suggestion", body="한 번 더", now=NOW)
    # 다른 사람은 상관없다
    submit_feedback(session, _person(session, "다른사람"), kind="bug", body="오류", now=NOW)
    # 한국 날짜가 바뀌면(11/21 0시 KST = 11/20 15:00 UTC) 다시 보낼 수 있다
    submit_feedback(session, u, kind="suggestion", body="다음 날", now=datetime(2026, 11, 20, 15, 0, tzinfo=UTC))


def test_daily_limit_api_returns_429(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(feedback_service, "FEEDBACK_DAILY_LIMIT", 1)
    assert client.post("/api/feedback", json={"kind": "bug", "body": "첫째"}).status_code == 201
    res = client.post("/api/feedback", json={"kind": "bug", "body": "둘째"})
    assert res.status_code == 429
    assert "1개" in res.json()["detail"]["message"]


def test_summary_scopes_and_hides_identity(session: Session) -> None:
    pilot = _person(session, "파일럿")
    team = _person(session, "팀원", UserCohort.TEAM)
    submit_feedback(session, pilot, kind="bug", body="파일럿 오류", now=NOW)
    submit_feedback(session, pilot, kind="suggestion", body="파일럿 제안", now=NOW)
    submit_feedback(session, team, kind="inconvenience", body="팀 불편", now=NOW)
    submit_feedback(session, pilot, kind="bug", body="오래된 글", now=NOW - timedelta(days=30))

    s = feedback_summary(session, scope="pilot", start=START, end=END)
    assert s["received"] == 2
    assert s["by_kind"] == {"inconvenience": 0, "bug": 1, "suggestion": 1}
    assert s["users"] == 1
    assert s["unseen"] == 3  # 기간과 상관없이
    assert {r["body"] for r in s["recent"]} == {"파일럿 오류", "파일럿 제안", "오래된 글"}
    assert s["recent"][-1]["body"] == "오래된 글"  # 새것부터
    for item in s["recent"]:
        assert set(item) == {"id", "kind", "body", "path", "browser", "cohort", "status", "created_at"}

    a = feedback_summary(session, scope="all", start=START, end=END)
    assert a["received"] == 3
    assert a["users"] == 2


def test_feedback_deleted_with_the_account(session: Session, tmp_path: Path) -> None:
    """탈퇴(purge_account, 12/31 파일럿 삭제도 같은 함수)하면 그 사람의 의견 글을 지운다. 다른 사람 글은 남는다."""
    pilot = _person(session, "탈퇴할사람")
    other = _person(session, "남는사람")
    submit_feedback(session, pilot, kind="bug", body="지워질 글", path="/courses/x", browser="Chrome 131", now=NOW)
    submit_feedback(session, pilot, kind="suggestion", body="지워질 제안", now=NOW)
    submit_feedback(session, other, kind="bug", body="남는 글", now=NOW)
    session.commit()
    purge_account(session, pilot.id, tmp_path, lister=lambda prefix: [], deleter=lambda paths: None)
    session.expire_all()
    assert session.scalars(sa.select(Feedback.body)).all() == ["남는 글"]
    assert feedback_summary(session, scope="pilot", start=START, end=END)["received"] == 1
    deleted = session.scalars(sa.select(EventLog).where(EventLog.name == "account.deleted")).one()
    assert deleted.user_id is None and deleted.props["feedback"] == 2  # 지운 수만 남긴다(글·사람 번호 없음)


def test_admin_metric_and_seen(client: TestClient, session: Session, user: User, admin: None) -> None:
    pilot = _person(session, "파일럿")
    row = submit_feedback(session, pilot, kind="bug", body="확인할 글", path="/courses/x")
    session.commit()

    res = client.get("/api/metrics/feedback?days=7")  # 기본 범위는 파일럿만
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["scope"] == "pilot"
    assert data["received"] == 1
    assert data["unseen"] == 1
    assert "example.com" not in res.text and "user_id" not in res.text and "display_name" not in res.text

    res = client.post(f"/api/metrics/feedback/{row.id}/seen")
    assert res.status_code == 200
    assert res.json()["status"] == "seen"
    assert client.get("/api/metrics/feedback?days=7&scope=all").json()["unseen"] == 0
    assert client.get("/api/metrics/feedback?days=7&scope=team").status_code == 422
    assert client.post("/api/metrics/feedback/00000000-0000-0000-0000-000000000000/seen").status_code == 404


def test_admin_only(client: TestClient, session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ADMIN_EMAILS", "")
    row = submit_feedback(session, _person(session, "누군가"), kind="bug", body="x")
    session.commit()
    assert client.get("/api/metrics/feedback").status_code == 403
    assert client.post(f"/api/metrics/feedback/{row.id}/seen").status_code == 403
    assert client.get("/api/metrics/pricing").status_code == 403


# ---------------------------------------------------------------------------
# 가격 제시 반응
# ---------------------------------------------------------------------------


def test_default_plans_and_bad_setting_falls_back(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "PRICE_PLANS", "")
    assert price_plans() == DEFAULT_PLANS
    assert len(DEFAULT_PLANS) == 3
    monkeypatch.setattr(settings, "PRICE_PLANS", "[{\"key\": \"Bad Key\"}]")
    assert price_plans() == DEFAULT_PLANS
    monkeypatch.setattr(settings, "PRICE_PLANS", "[{\"key\": \"only\", \"name\": \"하나\", \"monthly_krw\": 1000, "
                                                 "\"features\": [\"기능\"]}]")
    plans = price_plans()
    assert [(p.key, p.name, p.monthly_krw, p.features) for p in plans] == [("only", "하나", 1000, ("기능",))]


def test_pricing_api_records_only_plan_answer_where(client: TestClient, session: Session, user: User) -> None:
    res = client.get("/api/pricing")
    assert res.status_code == 200
    assert res.json()["last"] is None
    assert [p["key"] for p in res.json()["plans"]] == [p.key for p in DEFAULT_PLANS]

    assert client.post("/api/pricing/shown", json={"where": "settings"}).status_code == 204
    assert client.post("/api/pricing/shown", json={"where": "settings"}).status_code == 204  # 오늘 두 번째는 남기지 않음
    assert client.post("/api/pricing/shown", json={"where": "ai_limit"}).status_code == 204
    assert client.post("/api/pricing/shown", json={"where": "home"}).status_code == 422

    res = client.post("/api/pricing/response", json={"plan": "basic", "answer": "yes", "where": "settings"})
    assert res.status_code == 200, res.text
    assert client.post("/api/pricing/response", json={"answer": "yes", "where": "settings"}).status_code == 422
    assert client.post("/api/pricing/response", json={"plan": "nope", "answer": "no", "where": "settings"}).status_code == 422
    assert client.post("/api/pricing/response", json={"answer": "no", "where": "ai_limit"}).status_code == 200

    shown = session.scalars(sa.select(EventLog).where(EventLog.name == "price.shown")).all()
    assert len(shown) == 2
    responses = session.scalars(sa.select(EventLog).where(EventLog.name == "price.response")).all()
    assert len(responses) == 2
    for e in [*shown, *responses]:
        assert set(e.props) <= {"plan", "answer", "where"}
    last = client.get("/api/pricing").json()["last"]
    assert last["answer"] == "no" and last["plan"] is None


def test_response_daily_cap(session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pricing_service, "RESPONSE_DAILY_LIMIT", 2)
    u = _person(session, "많이누름")
    record_response(session, u, plan="lite", answer="yes", where="settings", now=NOW)
    record_response(session, u, plan="lite", answer="no", where="settings", now=NOW)
    with pytest.raises(pricing_service.PriceLimitError):
        record_response(session, u, plan="lite", answer="yes", where="settings", now=NOW)


def test_summary_counts_last_answer_per_person_and_scope(session: Session) -> None:
    a = _person(session, "가")
    b = _person(session, "나")
    c = _person(session, "다", UserCohort.TEAM)
    d = _person(session, "라")
    for u in (a, b, c, d):
        record_shown(session, u, "settings", now=NOW - timedelta(hours=1))
    record_shown(session, a, "ai_limit", now=NOW - timedelta(hours=1))
    # 가: 쓰겠다(lite) → 안 쓰겠다(basic) 순서. 마지막 것만 센다
    record_response(session, a, plan="lite", answer="yes", where="settings", now=NOW - timedelta(minutes=30))
    record_response(session, a, plan="basic", answer="no", where="settings", now=NOW - timedelta(minutes=10))
    record_response(session, b, plan="basic", answer="yes", where="ai_limit", now=NOW)
    record_response(session, c, plan="plus", answer="yes", where="settings", now=NOW)  # 팀: 파일럿 범위에서 빠짐
    record_response(session, d, plan=None, answer="no", where="settings", now=NOW)
    # 기간 밖
    record_response(session, d, plan="plus", answer="yes", where="settings", now=NOW - timedelta(days=30))

    s = pricing_summary(session, scope="pilot", start=START, end=END)
    assert s["shown_users"] == 3
    assert s["shown_by_where"] == {"ai_limit": 1, "settings": 3}
    assert s["responded_users"] == 3
    assert s["yes_users"] == 1
    assert s["yes_rate"] == pytest.approx(1 / 3)
    by = {p["plan"]: (p["yes"], p["no"]) for p in s["by_plan"]}
    assert by == {"lite": (0, 0), "basic": (1, 1), "plus": (0, 0)}
    assert s["no_without_plan"] == 1

    everyone = pricing_summary(session, scope="all", start=START, end=END)
    assert everyone["shown_users"] == 4
    assert everyone["responded_users"] == 4
    assert {p["plan"]: p["yes"] for p in everyone["by_plan"]}["plus"] == 1


def test_summary_skips_deleted_people(session: Session) -> None:
    a = _person(session, "탈퇴")
    record_shown(session, a, "settings", now=NOW)
    record_response(session, a, plan="lite", answer="yes", where="settings", now=NOW)
    session.commit()
    session.execute(sa.delete(User).where(User.id == a.id))
    session.commit()
    session.expire_all()
    assert session.scalars(sa.select(EventLog)).all()  # 기록은 사람 번호만 비워 남는다
    s = pricing_summary(session, scope="all", start=START, end=END)
    assert s["shown_users"] == 0 and s["responded_users"] == 0


def test_admin_pricing_metric(client: TestClient, session: Session, user: User, admin: None) -> None:
    p = _person(session, "파일럿")
    record_shown(session, p, "ai_limit")
    record_response(session, p, plan="plus", answer="yes", where="ai_limit")
    session.commit()
    res = client.get("/api/metrics/pricing?days=30")
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["scope"] == "pilot"
    assert data["shown_users"] == 1 and data["responded_users"] == 1 and data["yes_rate"] == 1.0
    assert client.get("/api/metrics/pricing?days=5").status_code == 422
    assert client.get("/api/metrics/pricing?scope=demo").status_code == 422
