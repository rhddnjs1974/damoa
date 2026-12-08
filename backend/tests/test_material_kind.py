"""12/2 자료 종류, 과목 화면 세 구역, 모음과 과목 연결(최재원 선택, docs/plan-2026-12-02.md). 합성 데이터만.

- 자료 종류 추론 규칙(이름·출처·처리 종류·항목)과 사용자가 고른 값, 고르면 기록(material_kind.set)
- 강의안 올리기: 항목에 붙이며 강의 자료로 고름
- 세 번째 구역: 필기의 ⟦강조⟧ 모음, 강의 자료와 내 필기에 함께 나온 개념
- 모음: 과목 파일을 모음에도 넣기·빼기, 관련 과목 지정, 관련 과목 자료, 모음 지우면 연결도 지움
"""

from __future__ import annotations

import uuid

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.domain.models import (
    CollectionFile,
    Course,
    ProjectFile,
    CourseRelation,
    EventLog,
    File,
    FileOrigin,
    FileText,
    MaterialKind,
    User,
)
from app.domain.services import course_focus as focus_svc
from app.domain.services.material_kind import infer
from tests.test_api_files import api, courses, ms  # noqa: F401  (픽스처 재사용)


def _upload(api: TestClient, name: str, text: str, course: Course | None = None, week: int | None = None) -> dict:  # noqa: F811
    data: dict[str, object] = {"modified_at": [str(ms(2026, 9, 16))]}
    if course is not None:
        data["course_id"] = str(course.id)
    if week is not None:
        data["week_no"] = str(week)
    res = api.post("/api/files", files=[("files", (name, text.encode(), "text/plain"))], data=data)
    assert res.status_code == 201, res.text
    return res.json()["results"][0]["file"]


def _detail(api: TestClient, course_id: object) -> dict:  # noqa: F811
    res = api.get(f"/api/courses/{course_id}")
    assert res.status_code == 200, res.text
    return res.json()


def _files_of(detail: dict) -> dict[str, dict]:
    out = {f["id"]: f for w in detail["weeks"] for f in w["files"]}
    out |= {n["id"]: n for w in detail["weeks"] for i in w["items"] for n in i["notes"]}
    out |= {f["id"]: f for f in detail["unweeked_files"]}
    return out


@pytest.mark.parametrize(
    ("name", "kwargs", "kind"),
    [
        ("제출본.pdf", {"origin": FileOrigin.LMS_SUBMISSION}, MaterialKind.ASSIGNMENT),
        ("아무거나.pdf", {"in_assignment": True}, MaterialKind.ASSIGNMENT),
        ("3주차 녹음.txt", {"enrich_kind": "transcript"}, MaterialKind.LECTURE),
        ("필기 사진.jpg", {"enrich_kind": "handwriting"}, MaterialKind.NOTE),
        ("자료구조_과제2.docx", {}, MaterialKind.ASSIGNMENT),
        ("HW3_solution.pdf", {}, MaterialKind.ASSIGNMENT),
        ("자료구조_강의안_05.pdf", {}, MaterialKind.LECTURE),
        ("Lec03-stack.pdf", {}, MaterialKind.LECTURE),
        ("chapter4.pdf", {}, MaterialKind.LECTURE),
        ("운영체제 정리.md", {}, MaterialKind.NOTE),
        ("notes_week2.txt", {}, MaterialKind.NOTE),
        ("notebook.ipynb", {}, MaterialKind.OTHER),  # 'note'가 'notebook'에 걸리지 않는다
        ("스캔.pdf", {"module_item": True}, MaterialKind.NOTE),
        ("week5.pptx", {}, MaterialKind.LECTURE),
        ("사진.png", {}, MaterialKind.OTHER),
    ],
)
def test_infer_rules(name: str, kwargs: dict, kind: MaterialKind) -> None:
    args = {"origin": FileOrigin.USER_UPLOAD, "enrich_kind": None, "in_assignment": False, "module_item": False} | kwargs
    got, reason = infer(name, **args)
    assert got == kind and reason


def test_picked_kind_wins_and_is_logged(api: TestClient, session: Session, courses: dict[str, Course]) -> None:  # noqa: F811
    dm = courses["dm"]
    f = _upload(api, "이산수학_강의안_3.txt", "명제 논리", dm, 3)
    assert (f["material_kind"], f["material_kind_auto"]) == ("LECTURE", True)

    res = api.put(f"/api/files/{f['id']}/material-kind", json={"kind": "NOTE"})
    assert res.status_code == 200, res.text
    assert (res.json()["material_kind"], res.json()["material_kind_auto"]) == ("NOTE", False)
    assert _files_of(_detail(api, dm.id))[f["id"]]["material_kind"] == "NOTE"
    # 자리(과목·주차)는 그대로
    assert (res.json()["course_id"], res.json()["week_no"]) == (str(dm.id), 3)

    back = api.put(f"/api/files/{f['id']}/material-kind", json={"kind": None})
    assert (back.json()["material_kind"], back.json()["material_kind_auto"]) == ("LECTURE", True)

    events = session.scalars(sa.select(EventLog).where(EventLog.name == "material_kind.set")).all()
    assert [(e.props["before"], e.props["after"], e.props["auto_before"]) for e in events] == [
        ("LECTURE", "NOTE", True), ("NOTE", "LECTURE", False),
    ]
    assert api.put(f"/api/files/{f['id']}/material-kind", json={"kind": "WRONG"}).status_code == 422
    assert api.put(f"/api/files/{uuid.uuid4()}/material-kind", json={"kind": "NOTE"}).status_code == 404


def test_lecture_upload_attaches_to_item_as_lecture(api: TestClient, session: Session, courses: dict[str, Course]) -> None:  # noqa: F811
    dm = courses["dm"]
    item = next(i["id"] for w in _detail(api, dm.id)["weeks"] for i in w["items"] if i["title"] == "DM_강의01-명제논리")
    f = _upload(api, "명제논리.pdf.txt", "명제", dm, 1)
    res = api.put(f"/api/files/{f['id']}/module-item", json={"module_item_id": item, "as_lecture": True})
    assert res.status_code == 200, res.text
    assert (res.json()["module_item_id"], res.json()["material_kind"], res.json()["material_kind_auto"]) == (item, "LECTURE", False)
    # 그냥 붙이면(as_lecture 없음) 지금처럼 내 필기로 추론
    g = _upload(api, "스캔본.txt", "메모", dm, 1)
    res = api.put(f"/api/files/{g['id']}/module-item", json={"module_item_id": item})
    assert (res.json()["material_kind"], res.json()["material_kind_auto"]) == ("NOTE", True)
    notes = next(i for w in _detail(api, dm.id)["weeks"] for i in w["items"] if i["id"] == item)["notes"]
    assert {n["id"]: n["material_kind"] for n in notes} == {f["id"]: "LECTURE", g["id"]: "NOTE"}


def test_focus_collects_emphasis_and_shared_concepts(
    api: TestClient, session: Session, user: User, courses: dict[str, Course], monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    dm = courses["dm"]
    lec = _upload(api, "DM_강의안_3주차.txt", "수학적 귀납법과 비둘기집 원리", dm, 3)
    note = _upload(api, "이산수학_필기_3주차.txt", "귀납법 정리", dm, 3)
    ft = session.scalar(sa.select(FileText).where(FileText.file_id == uuid.UUID(note["id"])))
    assert ft is not None
    ft.text = "귀납법 정리 ⟦강조: 기저 단계를 꼭 쓸 것⟧ 그리고 ⟦강조: 비둘기집⟧"
    session.commit()
    fixed = {uuid.UUID(lec["id"]): ["귀납법", "비둘기집", "원리"], uuid.UUID(note["id"]): ["귀납법", "비둘기집", "기저"]}
    monkeypatch.setattr(focus_svc, "ensure_concepts", lambda s, uid: (fixed, {"귀납법": 2, "비둘기집": 2}, {}))

    res = api.get(f"/api/courses/{dm.id}/focus")
    assert res.status_code == 200, res.text
    [w3] = [w for w in res.json() if w["week_no"] == 3]
    assert [s["concept"] for s in w3["shared"]] == ["귀납법", "비둘기집"]
    assert w3["shared"][0]["lecture_files"] == ["DM_강의안_3주차.txt"]
    assert w3["shared"][0]["my_files"] == ["이산수학_필기_3주차.txt"]
    assert [e["text"] for e in w3["emphasis"]] == ["기저 단계를 꼭 쓸 것", "비둘기집"]
    assert api.get(f"/api/courses/{uuid.uuid4()}/focus").status_code == 404


def test_collection_links_files_and_related_courses(
    api: TestClient, session: Session, user: User, courses: dict[str, Course], monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    dm = courses["dm"]
    col = api.post("/api/collections", json={"name": "SQLD", "type": "EXAM"}).json()
    f = _upload(api, "정규화_정리.txt", "정규화 함수 종속", dm, 3)

    # 과목 파일을 모음(12/8부터 프로젝트)에도 넣기: 파일은 과목에 그대로, 프로젝트 화면 linked_files와 과목 화면 file_projects에 보임
    assert api.post(f"/api/collections/{col['id']}/files", json={"file_id": f["id"]}).status_code == 204
    assert api.post(f"/api/collections/{col['id']}/files", json={"file_id": f["id"]}).status_code == 204  # 두 번 넣어도 하나
    assert session.scalar(sa.select(sa.func.count()).select_from(ProjectFile)) == 1
    assert session.get(File, uuid.UUID(f["id"])).course_id == dm.id
    cd = _detail(api, col["id"])
    assert [x["id"] for x in cd["linked_files"]] == [f["id"]]
    assert [r["course_id"] for r in _detail(api, dm.id)["file_projects"][f["id"]]] == [col["id"]]

    # 관련 과목 지정(수업 과목만, 프로젝트끼리는 안 됨)
    other = api.post("/api/collections", json={"name": "토익", "type": "EXAM"}).json()
    assert api.put(f"/api/collections/{col['id']}/related-courses", json={"course_ids": [other["id"]]}).status_code == 400
    res = api.put(f"/api/collections/{col['id']}/related-courses", json={"course_ids": [str(dm.id), str(dm.id)]})
    assert res.status_code == 200, res.text
    assert [r["id"] for r in res.json()] == [str(dm.id)]
    assert [r["name"] for r in _detail(api, col["id"])["related_courses"]] == [dm.name]

    # 관련 과목 자료: 모음 자료(넣은 파일 포함)와 개념이 겹치는 것만
    g = _upload(api, "이산수학_집합.txt", "집합", dm, 2)
    fixed = {uuid.UUID(f["id"]): ["정규화", "함수 종속"], uuid.UUID(g["id"]): ["집합"]}
    monkeypatch.setattr("app.api.collections.ensure_concepts", lambda s, uid: (fixed, {"정규화": 1}, {}))
    rel = api.get(f"/api/collections/{col['id']}/related").json()
    assert [(r["id"], r["in_collection"]) for r in rel] == [(f["id"], True)]
    assert rel[0]["shared"] == ["함수 종속", "정규화"]  # 이 사용자 자료에서 드문 개념 먼저

    # 빼기
    assert api.delete(f"/api/collections/{col['id']}/files/{f['id']}").status_code == 204
    assert _detail(api, col["id"])["linked_files"] == []

    # 모음을 지우면 연결도 사라지고 과목 파일은 그대로
    api.post(f"/api/collections/{col['id']}/files", json={"file_id": f["id"]})
    assert api.delete(f"/api/collections/{col['id']}").status_code == 204
    assert session.scalar(sa.select(sa.func.count()).select_from(ProjectFile)) == 0
    assert session.scalar(sa.select(sa.func.count()).select_from(CourseRelation)) == 0
    assert session.get(File, uuid.UUID(f["id"])).course_id == dm.id


def test_collection_links_refuse_other_users(
    api: TestClient, session: Session, user: User, courses: dict[str, Course]  # noqa: F811
) -> None:
    col = api.post("/api/collections", json={"name": "SQLD", "type": "EXAM"}).json()
    stranger = User(email="other@example.com", password_hash="x", display_name="남")
    session.add(stranger)
    session.flush()
    theirs = File(user_id=stranger.id, origin=FileOrigin.USER_UPLOAD, filename="남의.txt")
    their_course = Course(user_id=stranger.id, source=courses["dm"].source, name="남의 과목")
    session.add_all([theirs, their_course])
    session.commit()
    assert api.post(f"/api/collections/{col['id']}/files", json={"file_id": str(theirs.id)}).status_code == 404
    assert api.put(f"/api/collections/{col['id']}/related-courses",
                   json={"course_ids": [str(their_course.id)]}).status_code == 400
    assert api.post(f"/api/collections/{courses['dm'].id}/files", json={"file_id": str(theirs.id)}).status_code == 404


def test_preview_text_strips_marks_and_shows_on_course_page(
    api: TestClient, session: Session, courses: dict[str, Course]  # noqa: F811
) -> None:
    from app.api.files import PREVIEW_CHARS, preview_of

    got = preview_of("⟦손글씨: 크루스칼 ⟦강조: 사이클⟧⟧ 판별은\n\n 유니온 ⟦빈칸⟧ 파인드 ⟦판독 불가⟧")
    assert got == "크루스칼 사이클 판별은 유니온 (빈칸) 파인드 …"
    long = preview_of("가" * 500)
    assert long is not None and len(long) == PREVIEW_CHARS + 1 and long.endswith("…")
    assert preview_of("") is None and preview_of("⟦⟧ ") is None

    dm = courses["dm"]
    f = _upload(api, "미리보기.txt", "첫 줄 내용\n둘째 줄", dm, 3)
    assert _files_of(_detail(api, dm.id))[f["id"]]["preview_text"] == "첫 줄 내용 둘째 줄"
