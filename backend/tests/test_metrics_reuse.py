"""자료 재사용률(11/16 결정)과 그 바탕 기록, 지표 화면 API, 사용 통계 동의. 합성 데이터만."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import settings
from app.domain.models import (
    Artifact,
    ArtifactKind,
    Course,
    EventLog,
    File,
    FileOrigin,
    Season,
    Source,
    Term,
    User,
    utcnow,
)
from app.domain.services.auth import hash_password
from app.domain.services.reuse import ACTIVE_EVENT, kst_day_start, reuse_summary, reuse_window

from .conftest import TEST_EMAIL

# 11/26부터 AI 학습 도구는 기본 꺼짐. 이 파일의 시험은 켠 상태로 본다
pytestmark = pytest.mark.usefixtures("ai_tools_on")


def _term(user: User, key: str, year: int, season: Season, start: datetime) -> Term:
    order = {Season.SPRING: 1, Season.SUMMER: 2, Season.FALL: 3}[season]
    return Term(user_id=user.id, source=Source.CANVAS, external_id=key, name=key, year=year, season=season,
                sort_key=year * 10 + order, start_at=start)


def _world(session: Session, user: User, tag: str = "") -> dict[str, Any]:
    """지난 학기(2025-1) 과목과 파일 2개(하나는 옛 판), 이번 학기(2026-2) 과목과 파일 1개, 어제 만든 결과물 1개."""
    past = _term(user, f"25-1{tag}", 2025, Season.SPRING, datetime(2025, 3, 1, tzinfo=UTC))
    now_t = _term(user, f"26-2{tag}", 2026, Season.FALL, datetime(2026, 9, 1, tzinfo=UTC))
    session.add_all([past, now_t])
    session.flush()
    old = Course(user_id=user.id, term_id=past.id, source=Source.CANVAS, external_id=f"c-old{tag}", name="운영체제")
    cur = Course(user_id=user.id, term_id=now_t.id, source=Source.CANVAS, external_id=f"c-now{tag}", name="머신러닝")
    session.add_all([old, cur])
    session.flush()

    def file(name: str, course: Course, term: Term, origin: FileOrigin = FileOrigin.LMS_SUBMISSION) -> File:
        f = File(user_id=user.id, origin=origin, source=Source.CANVAS, external_id=f"{name}{tag}", filename=name,
                 size_bytes=10, course_id=course.id, term_id=term.id)
        session.add(f)
        session.flush()
        return f

    f_old = file("보고서.pdf", old, past)
    f_old2 = file("발표.pptx", old, past, FileOrigin.USER_UPLOAD)
    f_v1 = file("보고서_v1.pdf", old, past)
    f_v1.superseded_by_id = f_old.id  # 옛 판은 재사용할 수 있는 자료에서 뺀다
    f_now = file("과제.ipynb", cur, now_t)
    art = Artifact(user_id=user.id, kind=ArtifactKind.VOCAB, title="단어장", course_id=cur.id,
                   content={"tool": "vocab", "data": {"cards": []}})
    session.add(art)
    session.flush()
    art.created_at = utcnow() - timedelta(days=2)
    session.commit()
    return {"old": old, "cur": cur, "f_old": f_old, "f_old2": f_old2, "f_now": f_now, "art": art}


def _events(session: Session, name: str | None = None) -> list[EventLog]:
    q = sa.select(EventLog).order_by(EventLog.created_at)
    if name:
        q = q.where(EventLog.name == name)
    return list(session.scalars(q).all())


# ---------- 바탕 기록 ----------


def test_artifact_reopen_counts_only_from_the_next_day(client: TestClient, session: Session, user: User) -> None:
    w = _world(session, user)
    fresh = Artifact(user_id=user.id, kind=ArtifactKind.QUIZ, title="방금", course_id=w["cur"].id, content={"tool": "quiz"})
    session.add(fresh)
    session.commit()
    assert client.post("/api/reuse", json={"kind": "artifact", "id": str(fresh.id), "via": "tools"}).status_code == 204
    assert _events(session, "reuse.artifact_open") == []  # 만든 날 바로 열린 것은 재사용이 아니다
    assert client.post("/api/reuse", json={"kind": "artifact", "id": str(w["art"].id), "via": "tools"}).status_code == 204
    [e] = _events(session, "reuse.artifact_open")
    assert e.props == {"kind": "artifact", "via": "tools", "tool": "vocab", "days_since": 2, "ref_id": str(w["art"].id)}
    other = User(display_name="남", email="other@example.com", password_hash=hash_password("x" * 12))
    session.add(other)
    session.flush()
    theirs = Artifact(user_id=other.id, kind=ArtifactKind.VOCAB, title="남의 것", course_id=w["cur"].id, content={})
    session.add(theirs)
    session.commit()
    assert client.post("/api/reuse", json={"kind": "artifact", "id": str(theirs.id)}).status_code == 404


def test_past_file_open_keeps_the_material_id(client: TestClient, session: Session, user: User) -> None:
    w = _world(session, user)
    client.post("/api/reuse", json={"kind": "file", "id": str(w["f_old"].id), "via": "search"})
    client.post("/api/reuse", json={"kind": "file", "id": str(w["f_now"].id), "via": "search"})  # 이번 학기
    [e] = _events(session, "reuse.open")
    assert e.props["ref_id"] == str(w["f_old"].id) and e.props["semesters_ago"] == 3 and e.props["via"] == "search"


def test_quiz_retry_is_logged_from_the_second_attempt(client: TestClient, session: Session, user: User) -> None:
    w = _world(session, user)
    url = f"/api/artifacts/{w['art'].id}/attempts"
    for _ in range(3):
        assert client.post(url, json={"total": 4, "correct": 2, "details": []}).status_code == 204
    rows = _events(session, "reuse.quiz_retry")
    assert [r.props["nth"] for r in rows] == [2, 3] and rows[0].props["ref_id"] == str(w["art"].id)


def test_me_marks_activity_once_a_day_and_reports_admin_and_consent(
    client: TestClient, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    me = client.get("/api/auth/me").json()
    client.get("/api/auth/me")
    assert len(_events(session, ACTIVE_EVENT)) == 1
    assert me["is_admin"] is False and me["analytics"] == {"consent": None, "api_key": None, "server_zone": "EU"}
    monkeypatch.setattr(settings, "ADMIN_EMAILS", f" someone@x.com , {TEST_EMAIL.upper()} ")
    monkeypatch.setattr(settings, "AMPLITUDE_API_KEY", "public-browser-key")
    me = client.get("/api/auth/me").json()
    assert me["is_admin"] is True and me["analytics"]["api_key"] == "public-browser-key"

    assert client.put("/api/auth/analytics", json={"consent": True}).json()["analytics"]["consent"] is True
    client.put("/api/auth/analytics", json={"consent": True})  # 같은 값이면 기록하지 않음
    assert client.put("/api/auth/analytics", json={"consent": False}).json()["analytics"]["consent"] is False
    assert [e.props for e in _events(session, "privacy.analytics_consent")] == [{"consent": True}, {"consent": False}]


# ---------- 계산 ----------


def test_rates_by_user_and_by_material(session: Session, user: User) -> None:
    w = _world(session, user)
    idle = User(display_name="안 쓴 사람", email="idle@example.com", password_hash=hash_password("x" * 12))
    gone = User(display_name="기간 밖", email="gone@example.com", password_hash=hash_password("x" * 12))
    session.add_all([idle, gone])
    session.flush()
    now = utcnow()

    def ev(name: str, uid: uuid.UUID | None, props: dict | None = None, ago: timedelta = timedelta(0)) -> None:
        e = EventLog(name=name, user_id=uid, props=props or {})
        session.add(e)
        session.flush()
        e.created_at = now - ago

    ev(ACTIVE_EVENT, user.id)
    ev(ACTIVE_EVENT, idle.id)
    ev(ACTIVE_EVENT, gone.id, ago=timedelta(days=20))
    ev("portfolio.public_view", None)  # 남이 본 공개 프로필: 활동 사용자가 아니다
    ev("reuse.open", user.id, {"kind": "file", "ref_id": str(w["f_old"].id)})
    ev("reuse.open", user.id, {"kind": "file", "ref_id": str(w["f_old"].id)})  # 같은 자료 두 번 → 자료 하나
    ev("reuse.open", user.id, {"kind": "course", "ref_id": str(w["old"].id)})  # 과목은 자료 기준에서 뺀다
    ev("reuse.open", user.id, {"kind": "file"})  # 11/16 이전 기록(ref_id 없음): 사용자 기준에만
    ev("reuse.artifact_open", user.id, {"ref_id": str(w["art"].id)})
    ev("reuse.quiz_retry", user.id, {"ref_id": str(w["art"].id), "nth": 2})
    ev("reuse.portfolio_import", user.id, {"ref_id": str(w["f_now"].id), "past": False})  # 이번 학기 파일도 분모에 들어감
    session.commit()

    win = reuse_window(session, kst_day_start(now) - timedelta(days=6), kst_day_start(now) + timedelta(days=1))
    assert (win.active_users, win.reuse_users, win.user_rate) == (2, 1, 0.5)
    # 재사용할 수 있는 자료: 지난 학기 파일 2(옛 판 제외) + 어제 이전 결과물 1 + 가져온 이번 학기 파일 1
    assert (win.reused_materials, win.eligible_materials) == (3, 4) and win.material_rate == 0.75
    counts = {b.behavior: (b.events, b.users) for b in win.behaviors}
    assert counts == {"past_material": (4, 1), "artifact_reopen": (1, 1), "quiz_retry": (1, 1), "portfolio_import": (1, 1),
                      "processed_reopen": (0, 0), "related_open": (0, 0)}

    summary, weeks = reuse_summary(session, 30, now)
    assert summary.active_users == 3 and len(weeks) == 8  # 30일이면 기간 밖 사용자도 들어온다
    assert weeks[-1].reuse_users == 1 and weeks[-3].active_users == 1 and weeks[-1].eligible_materials == 0


def test_empty_window_has_no_rates(session: Session) -> None:
    now = utcnow()
    win = reuse_window(session, now - timedelta(days=7), now)
    assert win.user_rate is None and win.material_rate is None and win.active_users == 0


# ---------- 지표 화면 API ----------


def test_metrics_api_is_admin_only(
    client: TestClient, anon_client: TestClient, session: Session, user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert client.get("/api/metrics/reuse").status_code == 403
    monkeypatch.setattr(settings, "ADMIN_EMAILS", TEST_EMAIL)
    _world(session, user)
    client.get("/api/auth/me")  # 오늘 활동 한 줄
    body = client.get("/api/metrics/reuse?days=30&scope=all").json()
    assert body["days"] == 30 and body["summary"]["active_users"] == 1 and body["summary"]["user_rate"] == 0.0
    assert body["scope"] == "all" and body["excluded"] == {"demo": 0, "test": 0}
    # 기본 범위는 파일럿만: 팀원인 테스트 사용자는 빠진다(11/20 6번 묶음)
    pilot = client.get("/api/metrics/reuse?days=30").json()
    assert pilot["scope"] == "pilot" and pilot["summary"]["active_users"] == 0
    assert pilot["excluded"] == {"team": 1, "demo": 0, "test": 0}
    assert [b["behavior"] for b in body["summary"]["behaviors"]] == [
        "past_material", "artifact_reopen", "quiz_retry", "portfolio_import", "processed_reopen", "related_open"]
    assert len(body["weeks"]) == 8
    assert client.get("/api/metrics/reuse?days=5").status_code == 422
    assert client.get("/api/metrics/reuse?scope=team").status_code == 422
    anon_client.cookies.clear()
    assert anon_client.get("/api/metrics/reuse").status_code == 401


# ---------- 11/16 검토에서 찾은 것 ----------


def test_any_signed_in_request_marks_activity_once_a_day(client: TestClient, session: Session) -> None:
    """화면을 며칠 열어 두고 /me를 다시 부르지 않아도, 다른 API를 쓰면 그날 활동으로 센다."""
    assert client.get("/api/ai/status").status_code == 200
    assert len(_events(session, ACTIVE_EVENT)) == 1  # /me가 아닌 요청만으로도 센다
    client.get("/api/timeline")
    client.get("/api/auth/me")
    assert len(_events(session, ACTIVE_EVENT)) == 1


def test_mark_active_dedupes_in_the_db_too(session: Session, user: User) -> None:
    """서버 인스턴스가 여럿이면(기억이 따로) DB 확인으로 하루 한 줄을 지킨다."""
    from app.domain.services.reuse import mark_active

    assert mark_active(session, user) is True
    session.commit()
    assert mark_active(session, user) is False
    assert len(_events(session, ACTIVE_EVENT)) == 1


def test_admin_email_cannot_be_claimed_by_signup(anon_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ADMIN_EMAILS", "boss@example.com")
    monkeypatch.setattr(settings, "SIGNUP_CODE", "code-1234")
    res = anon_client.post("/api/auth/signup", json={"email": "Boss@Example.com", "password": "pw-123456789",
                                                     "display_name": "가짜", "signup_code": "code-1234",
                                                     "privacy_agreed": True})
    assert res.status_code == 400 and "가입할 수 없습니다" in res.json()["detail"]["message"]
    ok = anon_client.post("/api/auth/signup", json={"email": "member@example.com", "password": "pw-123456789",
                                                    "display_name": "팀원", "signup_code": "code-1234",
                                                    "privacy_agreed": True})
    assert ok.status_code == 201 and ok.json()["is_admin"] is False


def test_material_denominator_judges_past_terms_as_of_now(session: Session, user: User) -> None:
    """기간 끝(내일 0시)에 시작하는 학기가 있어도, 오늘 이번 학기인 파일을 '지난 학기'로 세지 않는다."""
    w = _world(session, user)
    now = utcnow()
    tomorrow = _term(user, "next", 2027, Season.SPRING, kst_day_start(now) + timedelta(days=1))
    session.add(tomorrow)
    e = EventLog(name=ACTIVE_EVENT, user_id=user.id, props={})
    session.add(e)
    session.commit()
    win = reuse_window(session, kst_day_start(now), kst_day_start(now) + timedelta(days=1))
    # 지난 학기 파일 2 + 어제 결과물 1. 이번 학기(26-2) 파일은 들어가지 않는다
    assert win.eligible_materials == 3 and w["f_now"] is not None
