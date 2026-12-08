"""포트폴리오(C안): app/api/portfolio.py, app/domain/services/portfolio.py. 합성 데이터만."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api import portfolio as portfolio_api
from app.api.deps import get_storage_dir
from app.domain.models import (
    Assignment,
    Course,
    EventLog,
    File,
    FileOrigin,
    ProfileItem,
    Project,
    Source,
    Submission,
    SubmissionFile,
    SubmissionState,
    Term,
    Season,
    User,
)
from app.domain.services.portfolio import SlugError, check_slug, random_slug
from app.main import app as fastapi_app

TODAY = date(2026, 11, 16)


@pytest.fixture
def api(client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    fastapi_app.dependency_overrides[get_storage_dir] = lambda: tmp_path
    monkeypatch.setattr(portfolio_api, "_today", lambda: TODAY)
    yield client


@pytest.fixture
def course(session: Session, user: User) -> dict[str, Any]:
    term = Term(user_id=user.id, source=Source.CANVAS, external_id="t", name="2026년 1학기", year=2026,
                season=Season.SPRING, sort_key=20261, start_at=datetime(2026, 3, 1, tzinfo=UTC))
    session.add(term)
    session.flush()
    c = Course(user_id=user.id, term_id=term.id, source=Source.CANVAS, external_id="cap", name="창의적설계 04분반",
               course_code="창의적설계 04분반", lms_state="available")
    session.add(c)
    session.flush()
    a = Assignment(course_id=c.id, source=Source.CANVAS, external_id="a1", title="최종 보고서")
    session.add(a)
    session.flush()
    s = Submission(assignment_id=a.id, user_id=user.id, source=Source.CANVAS, external_id="s1",
                   state=SubmissionState.SUBMITTED, submitted_at=datetime(2026, 6, 10, tzinfo=UTC))
    session.add(s)
    session.flush()
    sub_file = File(user_id=user.id, origin=FileOrigin.LMS_SUBMISSION, source=Source.CANVAS, external_id="att1",
                    filename="최종보고서.pdf", course_id=c.id, term_id=term.id)
    upload = File(user_id=user.id, origin=FileOrigin.USER_UPLOAD, source=Source.MANUAL, filename="발표자료.pptx",
                  course_id=c.id, term_id=term.id, storage_key="uploads/aa/x.pptx")
    session.add_all([sub_file, upload])
    session.flush()
    session.add(SubmissionFile(submission_id=s.id, file_id=sub_file.id))
    session.commit()
    return {"course": c, "sub_file": sub_file, "upload": upload}


def _photo_id(api: TestClient) -> str:
    """새 수상은 사진이 있어야 저장된다(11/19). 합성 JPEG 조각을 올린다(tests/test_profile_photos.py와 같은 꼴)."""
    jpeg = b"\xff\xd8" + b"\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00" \
        + b"\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00" + b"\x12\x34\x56" + b"\xff\xd9"
    res = api.post("/api/profile-photos", files={"file": ("상장.jpg", jpeg, "image/jpeg")})
    assert res.status_code == 201, res.text
    return str(res.json()["id"])


def test_slug_rules() -> None:
    assert check_slug("  Kim-Dev01 ") == "kim-dev01"
    for bad in ("ab", "-abc", "abc-", "a--b", "한글이름", "api", "x" * 31):
        with pytest.raises(SlugError):
            check_slug(bad)
    assert check_slug(random_slug())


def test_needs_login(anon_client: TestClient) -> None:
    for path in ("/api/projects", "/api/profile-items", "/api/public-profile", "/api/portfolio/templates"):
        assert anon_client.get(path).status_code == 401


def test_project_from_template_progress_links_and_outputs(api: TestClient, session: Session, course: dict[str, Any]) -> None:
    assert [t["name"] for t in api.get("/api/portfolio/templates").json()] == [
        "팀 프로젝트", "개인 프로젝트", "대외활동", "공모전", "개인 공부", "자격증·시험", "동아리", "취업 준비", "기타"]
    res = api.post("/api/projects", json={"template_key": "team_project_v1", "title": " 캡스톤 다모아 ", "related_course_id": str(course["course"].id)})
    assert res.status_code == 201
    p = res.json()
    pid = p["id"]
    assert (p["title"], p["progress_done"], p["progress_total"], p["is_public"]) == ("캡스톤 다모아", 0, 7, False)
    assert [s["title"] for s in p["sections"]] == ["개요", "내 역할", "기간", "사용 기술", "산출물", "링크", "회고"]
    assert p["related_course"]["term_label"] == "2026년 1학기"

    p = api.patch(f"/api/projects/{pid}", json={
        "role": "백엔드", "start_date": "2026-09-01", "sections": [{"key": "overview", "body": "강의 자료 관리"}, {"key": "nope", "body": "x"}],
    }).json()
    assert p["progress_done"] == 3 and {s["key"] for s in p["sections"] if s["filled"]} == {"overview", "role", "period"}
    assert api.patch(f"/api/projects/{pid}", json={"end_date": "2026-01-01"}).status_code == 400  # 시작보다 앞
    assert api.patch(f"/api/projects/{pid}", json={"title": "  "}).status_code == 400

    assert api.put(f"/api/projects/{pid}/links", json=[{"label": "", "url": "ftp://x"}]).status_code == 400
    p = api.put(f"/api/projects/{pid}/links", json=[{"label": "", "url": "https://github.com/team/damoa"}]).json()
    assert p["links"] == [{"label": "github.com", "url": "https://github.com/team/damoa"}]

    cands = api.get(f"/api/projects/{pid}/candidates").json()
    assert [(c["file"]["filename"], c["assignment_title"]) for c in cands] == [("최종보고서.pdf", "최종 보고서"), ("발표자료.pptx", None)]
    p = api.post(f"/api/projects/{pid}/files", json={"file_id": str(course["sub_file"].id)}).json()
    api.post(f"/api/projects/{pid}/files", json={"file_id": str(course["sub_file"].id)})  # 두 번 눌러도 하나
    assert [f["assignment_title"] for f in p["files"]] == ["최종 보고서"] and p["progress_done"] == 5
    assert api.get(f"/api/projects/{pid}/candidates").json()[0]["added"] is True
    p = api.delete(f"/api/projects/{pid}/files/{course['sub_file'].id}").json()
    assert p["files"] == [] and p["progress_done"] == 4

    assert api.post(f"/api/projects/{pid}/files", json={"file_id": str(uuid.uuid4())}).status_code == 404
    assert [x["title"] for x in api.get("/api/projects").json()] == ["캡스톤 다모아"]
    assert api.delete(f"/api/projects/{pid}").status_code == 204
    assert session.get(File, course["sub_file"].id) is not None  # 파일은 남는다
    # 과목 파일을 가져오면 재사용 기록(11/16)
    assert session.scalars(sa.select(EventLog.name).where(EventLog.name != "app.active")).all() == [
        "portfolio.project_created", "reuse.portfolio_import"]


def test_other_users_project_and_course_are_hidden(api: TestClient, session: Session, course: dict[str, Any]) -> None:
    other = User(display_name="남", email="other@example.com")
    session.add(other)
    session.flush()
    theirs = Project(user_id=other.id, kind="TEAM_PROJECT", title="남의 것", template_key="team_project_v1", sections=[])
    session.add(theirs)
    session.commit()
    assert api.get(f"/api/projects/{theirs.id}").status_code == 404
    assert api.post("/api/projects", json={"template_key": "contest_v1", "title": "x", "related_course_id": str(uuid.uuid4())}).status_code == 400
    assert api.post("/api/projects", json={"template_key": "nope", "title": "x"}).status_code == 400
    assert api.post("/api/projects", json={"template_key": "contest_v1", "title": "   "}).status_code == 400


def test_profile_items_expiry_dedupe_and_evidence(api: TestClient, session: Session) -> None:
    toeic = api.post("/api/profile-items", json={"kind": "LANGUAGE_SCORE", "title": "TOEIC", "acquired_on": "2025-03-09", "score": "900"}).json()
    assert toeic["expires_on"] == "2027-03-09" and toeic["notify"] is True and toeic["expiry_state"] == "soon"  # 180일 이하
    assert toeic["days_left"] == (date(2027, 3, 9) - TODAY).days and toeic["is_public"] is False
    soon = api.post("/api/profile-items", json={"kind": "CERTIFICATION", "title": "자격 A", "acquired_on": "2024-01-01", "expires_on": "2026-12-01"}).json()
    assert soon["expiry_state"] == "notify" and soon["days_left"] == 15
    gone = api.post("/api/profile-items", json={"kind": "CERTIFICATION", "title": "자격 B", "expires_on": "2026-11-01"}).json()
    assert gone["expiry_state"] == "expired"
    award = api.post("/api/profile-items", json={"kind": "AWARD", "title": "해커톤", "acquired_on": "2026-05-01", "score": "무시",
                                                 "photo_file_id": _photo_id(api)}).json()
    assert (award["expires_on"], award["expiry_state"], award["notify"], award["score"]) == (None, "none", False, None)
    # 같은 종류·이름·날짜·기관은 덮어쓰지 않고 409
    again = api.post("/api/profile-items", json={"kind": "LANGUAGE_SCORE", "title": "TOEIC", "acquired_on": "2025-03-09", "score": "950"})
    assert again.status_code == 409
    assert api.post("/api/profile-items", json={"kind": "AWARD", "title": "   "}).status_code == 400
    assert len(api.get("/api/profile-items").json()) == 4
    assert api.post("/api/profile-items", json={"kind": "AWARD", "title": "x", "acquired_on": "2026-05-01", "expires_on": "2026-01-01"}).status_code == 400

    item = session.get(ProfileItem, uuid.UUID(soon["id"]))
    item.expiry_notified_at = datetime(2026, 11, 2, tzinfo=UTC)
    session.commit()
    patched = api.patch(f"/api/profile-items/{soon['id']}", json={"expires_on": "2028-01-01"}).json()
    session.refresh(item)
    assert patched["expiry_state"] == "ok" and item.expiry_notified_at is None  # 만료일을 고치면 알림을 다시

    with_file = api.post(f"/api/profile-items/{soon['id']}/evidence", files={"file": ("합격증.pdf", b"%PDF-1.4 fake", "application/pdf")}).json()
    assert with_file["evidence"]["filename"] == "합격증.pdf"
    f = session.get(File, uuid.UUID(with_file["evidence"]["id"]))
    assert f is not None and str(f.origin) == "PROFILE_EVIDENCE" and f.course_id is None
    assert api.get(f"/api/files/{f.id}/content").content == b"%PDF-1.4 fake"
    assert api.get("/api/files?unclassified=true").json() == []  # 분류할 파일 목록에 섞이지 않음
    assert api.delete(f"/api/profile-items/{soon['id']}/evidence").json()["evidence"] is None
    assert api.delete(f"/api/profile-items/{soon['id']}").status_code == 204
    assert session.get(File, f.id) is not None  # 증빙 파일은 남는다


def test_public_profile_shows_only_marked_items_without_private_data(
    api: TestClient, anon_client: TestClient, session: Session, user: User, course: dict[str, Any]
) -> None:
    assert api.put("/api/public-profile", json={"slug": "api"}).status_code == 400
    settings = api.get("/api/public-profile").json()
    assert settings["slug"] is None and check_slug(settings["suggested_slug"]) and settings["default_name"] == user.display_name

    pid = api.post("/api/projects", json={"template_key": "personal_project_v1", "title": "공개 프로젝트", "related_course_id": str(course["course"].id)}).json()["id"]
    api.patch(f"/api/projects/{pid}", json={"is_public": True, "sections": [{"key": "overview", "body": "요약 글"}]})
    api.put(f"/api/projects/{pid}/links", json=[{"label": "GitHub", "url": "https://github.com/x/y"}])
    api.post(f"/api/projects/{pid}/files", json={"file_id": str(course["sub_file"].id)})
    api.post("/api/projects", json={"template_key": "team_project_v1", "title": "비공개 프로젝트"})
    api.post("/api/profile-items", json={"kind": "LANGUAGE_SCORE", "title": "TOEIC", "acquired_on": "2025-03-09", "score": "900", "is_public": True})
    api.post("/api/profile-items", json={"kind": "AWARD", "title": "비공개 상", "photo_file_id": _photo_id(api)})

    saved = api.put("/api/public-profile", json={"slug": "dev-kim", "is_enabled": False, "headline": "백엔드를 공부합니다", "affiliation": "소프트웨어학부"}).json()
    assert (saved["public_projects"], saved["public_items"], saved["hidden"]) == (1, 1, 2)
    assert anon_client.get("/api/public/dev-kim").status_code == 404  # 꺼져 있음

    api.put("/api/public-profile", json={"slug": "dev-kim", "is_enabled": True, "headline": "백엔드를 공부합니다",
                                          "public_name": "김개발", "affiliation": "소프트웨어학부"})
    res = anon_client.get("/api/public/DEV-KIM")
    assert res.status_code == 200 and res.headers["x-robots-tag"] == "noindex"
    body = res.json()
    assert (body["name"], body["affiliation"], body["headline"]) == ("김개발", "소프트웨어학부", "백엔드를 공부합니다")
    assert [p["title"] for p in body["projects"]] == ["공개 프로젝트"]
    assert body["projects"][0]["sections"] == [{"title": "개요", "body": "요약 글"}]
    assert body["projects"][0]["links"] == [{"label": "GitHub", "url": "https://github.com/x/y"}]
    assert [i["title"] for i in body["items"]] == ["TOEIC"]
    text = res.text
    for private in (user.email or "", "최종보고서", "창의적설계", "비공개", str(user.id)):
        assert private not in text

    from app.domain.services.auth import hash_password

    other = User(display_name="남", email="other@example.com", password_hash=hash_password("other-password-1"))
    session.add(other)
    session.commit()
    from tests.conftest import TEST_SECRET
    from app.api.deps import SESSION_COOKIE, session_lifetime
    from app.domain.services.auth import make_session_token

    other_cookie = make_session_token(other.id, TEST_SECRET, session_lifetime())
    anon_client.cookies.set(SESSION_COOKIE, other_cookie)
    res = anon_client.put("/api/public-profile", json={"slug": "dev-kim"})
    assert res.status_code == 409


# ---------- 11/16 검토에서 찾은 것 ----------


def test_turning_off_always_works_and_archived_is_not_counted_public(
    api: TestClient, anon_client: TestClient, session: Session
) -> None:
    pid = api.post("/api/projects", json={"template_key": "personal_project_v1", "title": "보관할 것"}).json()["id"]
    api.patch(f"/api/projects/{pid}", json={"is_public": True, "status": "ARCHIVED"})
    on = api.put("/api/public-profile", json={"slug": "keep-me", "is_enabled": True}).json()
    assert (on["public_projects"], on["hidden"]) == (0, 1)  # 보관 중이면 공개 화면에 없으니 비공개로 센다
    # 주소 칸에 틀린 값이 있어도 끄기는 된다(주소는 그대로)
    off = api.put("/api/public-profile", json={"slug": "ab", "is_enabled": False})
    assert off.status_code == 200 and off.json()["slug"] == "keep-me" and off.json()["is_enabled"] is False
    assert anon_client.get("/api/public/keep-me").status_code == 404


def test_public_view_is_not_logged_as_the_owners_activity(api: TestClient, anon_client: TestClient, session: Session) -> None:
    api.put("/api/public-profile", json={"slug": "viewed", "is_enabled": True})
    anon_client.cookies.clear()
    anon_client.get("/api/public/viewed")
    row = session.scalars(sa.select(EventLog).where(EventLog.name == "portfolio.public_view")).one()
    assert row.user_id is None and "profile_id" in row.props


def test_adding_an_output_moves_the_project_to_the_top(api: TestClient, course: dict[str, Any]) -> None:
    first = api.post("/api/projects", json={"template_key": "team_project_v1", "title": "A"}).json()["id"]
    api.post("/api/projects", json={"template_key": "team_project_v1", "title": "B"})
    api.post(f"/api/projects/{first}/files", json={"file_id": str(course["upload"].id)})
    assert [p["title"] for p in api.get("/api/projects").json()] == ["A", "B"]
