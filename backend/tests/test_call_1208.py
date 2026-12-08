"""12/8 통화 결정 반영(docs/meeting-2026-12-08.md). 합성 데이터만.

- 노트에 넣을 자료: 파일마다 '요약에 넣기'(files.note_include), 과목마다 '과제 포함'(courses.note_assignments, 기본 꺼짐)
- 프로젝트: 포트폴리오 체크(in_portfolio), 다음 할 일 한 줄과 날짜(홈 달력에도), 종류 바꾸기
- 과목 화면: 강의 항목의 출석 상태·기간(module_items.attendance)
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.deps import get_storage_dir
from app.domain.models import (
    Course,
    CourseModule,
    File,
    FileOrigin,
    FileText,
    MaterialKind,
    ModuleItem,
    ModuleItemKind,
    Project,
    Source,
    User,
)
from app.domain.services import course_notes as svc
from app.main import app as fastapi_app


@pytest.fixture
def api(client: TestClient, tmp_path: Path) -> Iterator[TestClient]:
    fastapi_app.dependency_overrides[get_storage_dir] = lambda: tmp_path
    yield client


@pytest.fixture
def course(session: Session, user: User) -> Course:
    c = Course(user_id=user.id, source=Source.CANVAS, external_id="os", name="운영체제", lms_state="available")
    session.add(c)
    session.commit()
    return c


def _file(session: Session, user: User, course: Course, name: str, text: str, *, kind: MaterialKind | None = None,
          origin: FileOrigin = FileOrigin.USER_UPLOAD) -> File:
    f = File(user_id=user.id, origin=origin, filename=name, course_id=course.id, week_no=2, storage_key=f"k/{uuid.uuid4()}",
             size_bytes=10, material_kind=kind)
    session.add(f)
    session.flush()
    session.add(FileText(file_id=f.id, method="pdf", text=text, char_count=len(text), truncated=False))
    session.commit()
    return f


def _used(session: Session, user: User, course: Course) -> set[str]:
    session.expire_all()
    fresh = session.get(Course, course.id)
    assert fresh is not None
    evidence, _ = svc.collect_evidence(session, user, fresh)
    return {e.filename for e in evidence}


def test_note_takes_checked_files_and_assignments_only_when_asked(api: TestClient, session: Session, user: User,
                                                                   course: Course) -> None:
    lec = _file(session, user, course, "2주 강의안.pdf", "프로세스와 스레드의 차이", kind=MaterialKind.LECTURE)
    quiz = _file(session, user, course, "2주 퀴즈.pdf", "퀴즈 문제 1번", kind=MaterialKind.OTHER)
    hw = _file(session, user, course, "과제1 보고서.pdf", "과제 보고서 본문", kind=MaterialKind.ASSIGNMENT)
    # 기본값: 과제물만 빠진다
    assert _used(session, user, course) == {lec.filename, quiz.filename}

    # 퀴즈 체크를 끄면 빠지고, 다시 기본값(None)으로 돌리면 들어온다
    r = api.put(f"/api/files/{quiz.id}/note-include", json={"include": False})
    assert r.status_code == 200 and r.json()["note_include"] is False
    assert _used(session, user, course) == {lec.filename}
    assert api.put(f"/api/files/{quiz.id}/note-include", json={"include": None}).json()["note_include"] is None

    # 과목 '과제 포함'을 켜면 과제물도 들어온다. 파일에서 직접 끈 값이 그보다 먼저다
    r = api.put(f"/api/courses/{course.id}/note-assignments", json={"on": True})
    assert r.status_code == 200 and r.json() == {"on": True}
    assert _used(session, user, course) == {lec.filename, quiz.filename, hw.filename}
    api.put(f"/api/files/{hw.id}/note-include", json={"include": False})
    assert _used(session, user, course) == {lec.filename, quiz.filename}
    # 과제 포함이 꺼져 있어도 과제물을 직접 체크하면 들어온다
    api.put(f"/api/courses/{course.id}/note-assignments", json={"on": False})
    api.put(f"/api/files/{hw.id}/note-include", json={"include": True})
    assert _used(session, user, course) == {lec.filename, quiz.filename, hw.filename}

    detail = api.get(f"/api/courses/{course.id}").json()
    assert detail["note_assignments"] is False
    by_id = {f["id"]: f for w in detail["weeks"] for f in w["files"]}
    assert by_id[str(hw.id)]["note_include"] is True and by_id[str(lec.id)]["note_include"] is None


def test_note_settings_are_mine_only(api: TestClient, session: Session, user: User, course: Course) -> None:
    other = User(display_name="다른 사람", email="other@example.com")
    session.add(other)
    session.flush()
    theirs = Course(user_id=other.id, source=Source.MANUAL, name="남의 과목")
    session.add(theirs)
    session.commit()
    f = File(user_id=other.id, origin=FileOrigin.USER_UPLOAD, filename="남의 파일.pdf")
    session.add(f)
    session.commit()
    assert api.put(f"/api/files/{f.id}/note-include", json={"include": False}).status_code == 404
    assert api.put(f"/api/courses/{theirs.id}/note-assignments", json={"on": True}).status_code == 404


def test_project_portfolio_check_next_todo_and_calendar(api: TestClient, session: Session, user: User) -> None:
    team = api.post("/api/projects", json={"title": "다모아", "kind": "TEAM_PROJECT"}).json()
    study = api.post("/api/projects", json={"title": "알고리즘 공부", "kind": "STUDY"}).json()
    assert team["in_portfolio"] is True and study["in_portfolio"] is False  # 예전 모음 종류는 기본으로 넣지 않음

    due = (datetime.now(UTC) + timedelta(days=3)).date()
    r = api.patch(f"/api/projects/{study['id']}", json={"next_todo": "  3장 문제 풀기 ", "next_due": due.isoformat()})
    assert r.status_code == 200 and r.json()["next_todo"] == "3장 문제 풀기" and r.json()["next_due"] == due.isoformat()

    # 공개 프로필과 프로필 카드는 포트폴리오에 넣은 것만
    api.patch(f"/api/projects/{team['id']}", json={"is_public": True})
    api.patch(f"/api/projects/{study['id']}", json={"is_public": True})
    assert api.get("/api/profile-card").json()["counts"]["projects"] == 1
    api.patch(f"/api/projects/{study['id']}", json={"in_portfolio": True})
    assert api.get("/api/profile-card").json()["counts"]["projects"] == 2

    start, end = (due - timedelta(days=1)).isoformat(), (due + timedelta(days=1)).isoformat()
    events = api.get("/api/dashboard", params={"start": start, "end": end}).json()["events"]
    todo = [e for e in events if e["kind"] == "project_todo"]
    assert [(e["title"], e["course_name"], e["editable"]) for e in todo] == [("3장 문제 풀기", "알고리즘 공부", False)]
    assert todo[0]["course_id"] == study["course_id"]

    # 날짜를 지우면 달력에서 빠진다
    api.patch(f"/api/projects/{study['id']}", json={"next_due": None})
    events = api.get("/api/dashboard", params={"start": start, "end": end}).json()["events"]
    assert [e for e in events if e["kind"] == "project_todo"] == []


def test_project_kind_change_keeps_text_or_refuses(api: TestClient, session: Session, user: User) -> None:
    p = api.post("/api/projects", json={"title": "코딩 동아리", "kind": "OTHER"}).json()
    r = api.patch(f"/api/projects/{p['id']}", json={"kind": "CLUB", "sections": [{"key": "overview", "body": "매주 모임"}]})
    assert r.status_code == 200 and r.json()["kind"] == "CLUB" and r.json()["kind_label"] == "동아리"
    assert [s["body"] for s in r.json()["sections"] if s["key"] == "overview"] == ["매주 모임"]
    api.patch(f"/api/projects/{p['id']}", json={"sections": [{"key": "retro", "body": "배운 점"}]})
    # 동아리의 '회고' 글은 자격증·시험 틀에 없다: 글을 잃지 않게 바꾸지 않는다
    refused = api.patch(f"/api/projects/{p['id']}", json={"kind": "EXAM", "title": "바뀌면 안 됨"})
    assert refused.status_code == 400
    session.expire_all()
    row = session.get(Project, uuid.UUID(p["id"]))
    assert row is not None and str(row.kind) == "CLUB" and row.title == "코딩 동아리"


def test_course_page_shows_lecture_item_attendance(api: TestClient, session: Session, user: User, course: Course) -> None:
    module = CourseModule(course_id=course.id, source=Source.CANVAS, external_id="m1", name="1주차", position=1, week_no=1)
    session.add(module)
    session.flush()
    session.add(ModuleItem(module_id=module.id, source=Source.CANVAS, external_id="i1", title="1주차 강의 영상",
                           kind=ModuleItemKind.EXTERNAL_TOOL, position=1, week_no=1,
                           attendance={"type": "mp4", "status": "absent", "due_at": "2026-09-08T14:59:59Z",
                                       "duration": 1830.0}))
    session.add(ModuleItem(module_id=module.id, source=Source.CANVAS, external_id="i2", title="1주차 강의안",
                           kind=ModuleItemKind.EXTERNAL_TOOL, position=2, week_no=1))
    session.commit()
    detail = api.get(f"/api/courses/{course.id}").json()
    [week1] = [w for w in detail["weeks"] if w["week_no"] == 1]
    video, pdf = week1["items"]
    assert (video["content_type"], video["attendance"], video["due_at"], video["duration"]) == (
        "mp4", "absent", "2026-09-08T14:59:59Z", 1830.0)
    assert pdf["attendance"] is None and pdf["content_type"] is None


def test_attendance_items_from_learningx_are_saved_by_link_or_title(session: Session, user: User) -> None:
    from app.domain.services.lecture_materials import _save_attendance
    from app.integrations.lms.base import LectureMaterial

    course = Course(user_id=user.id, source=Source.CANVAS, external_id="9", name="컴퓨터구조")
    session.add(course)
    session.flush()
    module = CourseModule(course_id=course.id, source=Source.CANVAS, external_id="m", name="1주차", position=1, week_no=1)
    session.add(module)
    session.flush()
    by_link = ModuleItem(module_id=module.id, source=Source.CANVAS, external_id="a", title="1주차 영상",
                         kind=ModuleItemKind.EXTERNAL_TOOL, external_url="https://x/learningx/lti/c/items/view/501")
    by_title = ModuleItem(module_id=module.id, source=Source.CANVAS, external_id="b", title="1주차  강의안",
                          kind=ModuleItemKind.EXTERNAL_TOOL, external_url="https://x/learningx/lti/c/items/other")
    session.add_all([by_link, by_title])
    session.commit()

    class Lx:
        def attendance_statuses(self, course_external_id: str) -> dict[str, str]:
            return {"501": "late"}

    def mat(item: str, title: str, kind: str, **kw: object) -> LectureMaterial:
        return LectureMaterial(item_id=item, course_id="9", title=title, week_no=1, content_type=kind, content_id=None,
                               file_name=None, published=True, updated_at=None, **kw)  # type: ignore[arg-type]

    tools = [by_link, by_title]
    _save_attendance(Lx(), course, tools, {"501": by_link, None: by_title},
                     [mat("501", "1주차 영상", "mp4", due_at="2026-09-08T14:59:59Z", duration=600.0, use_attendance=True),
                      mat("502", "1주차 강의안", "pdf")])
    session.commit()
    session.expire_all()
    assert session.get(ModuleItem, by_link.id).attendance == {  # type: ignore[union-attr]
        "type": "mp4", "status": "late", "due_at": "2026-09-08T14:59:59Z", "duration": 600.0, "use_attendance": True}
    assert session.get(ModuleItem, by_title.id).attendance == {"type": "pdf"}  # type: ignore[union-attr]
