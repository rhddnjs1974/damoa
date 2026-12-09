"""과목 화면 주차 중심과 올리기 자리(11/19 4번 묶음). 합성 데이터만, 네트워크 없음.

- 과목 화면 응답: 주차 기간·이번 주·시험 주(이름 규칙), 과제 마감 주차, 항목에 붙인 내 필기, 과제에 붙인 내 파일
- 올리기: 과목+주차 고정(분류 기록 없음), 날짜 칸(과목 자동, 주차는 날짜로, 기록 있음), Blob 등록 경로도 같게
- 권한: 남의 강의안 항목·과제·파일에는 붙이지 않는다
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api import courses as courses_api
from app.domain.models import (
    Assignment,
    AssignmentFile,
    ClassificationEvent,
    Course,
    CourseModule,
    File,
    FileOrigin,
    ModuleItem,
    ModuleItemKind,
    Source,
    Term,
    User,
)
from app.domain.services.course_weeks import FINAL, MIDTERM, exam_label, week_of_day, week_range
from tests.test_api_blob import blob  # noqa: F401  (픽스처 재사용)
from tests.test_api_files import api, courses, ms  # noqa: F401  (픽스처 재사용)


def _upload(api: TestClient, name: str, text: str, data: dict[str, str] | None = None, stamp: int | None = None):  # noqa: F811
    form = {"modified_at": [str(stamp or ms(2026, 9, 16))], **(data or {})}
    return api.post("/api/files", files=[("files", (name, text.encode(), "text/plain"))], data=form)


def _detail(api: TestClient, course: Course) -> dict:  # noqa: F811
    res = api.get(f"/api/courses/{course.id}")
    assert res.status_code == 200, res.text
    return res.json()


def _week(detail: dict, no: int) -> dict:
    return next(w for w in detail["weeks"] if w["week_no"] == no)


def _item_id(detail: dict, title: str) -> str:
    return next(i["id"] for w in detail["weeks"] for i in w["items"] if i["title"] == title)


def _events(session: Session) -> list[ClassificationEvent]:
    return list(session.scalars(sa.select(ClassificationEvent)).all())


@pytest.fixture
def stranger(session: Session) -> dict[str, uuid.UUID]:
    """다른 사용자의 과목·항목·과제·파일(합성)."""
    other = User(display_name="다른학생", email="other@example.com", password_hash="x")
    session.add(other)
    session.flush()
    course = Course(user_id=other.id, source=Source.CANVAS, external_id="o1", name="남의과목 01분반", lms_state="available")
    session.add(course)
    session.flush()
    module = CourseModule(course_id=course.id, source=Source.CANVAS, external_id="om", name="1주차", position=1, week_no=1)
    session.add(module)
    session.flush()
    item = ModuleItem(module_id=module.id, source=Source.CANVAS, external_id="oi", title="남의 강의안",
                      kind=ModuleItemKind.EXTERNAL_TOOL, position=0, week_no=1)
    assignment = Assignment(course_id=course.id, source=Source.CANVAS, external_id="oa", title="남의 과제")
    file = File(user_id=other.id, origin=FileOrigin.USER_UPLOAD, filename="남의필기.txt", course_id=course.id)
    session.add_all([item, assignment, file])
    session.commit()
    return {"item": item.id, "assignment": assignment.id, "file": file.id, "course": course.id}


# ---------------------------------------------------------------------------
# 이름 규칙·주차 계산
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "label"),
    [
        ("중간고사", MIDTERM),
        ("8주차 중간 시험", MIDTERM),
        ("Midterm Exam", MIDTERM),
        ("mid-term", MIDTERM),
        ("기말고사 안내", FINAL),
        ("Final Exam", FINAL),
        ("finals week", FINAL),
        ("Final Project", None),
        ("final report 제출", None),
        ("중간 보고서", None),
        ("쪽지시험 3", None),
        (None, None),
    ],
)
def test_exam_label_rule(text: str | None, label: str | None) -> None:
    assert exam_label(text) == label


def test_week_of_day_and_range_use_korean_monday() -> None:
    start = datetime(2026, 8, 30, 15, tzinfo=UTC)  # 2026-08-31(월) 0시 한국
    assert week_range(start, 1) is not None and week_range(start, 1).start == date(2026, 8, 31)  # type: ignore[union-attr]
    assert week_range(start, 3).end == date(2026, 9, 20)  # type: ignore[union-attr]
    assert week_of_day(start, date(2026, 8, 30)) is None
    assert week_of_day(start, date(2026, 8, 31)) == 1
    assert week_of_day(start, date(2026, 10, 7)) == 6
    assert week_of_day(None, date(2026, 10, 7)) is None


# ---------------------------------------------------------------------------
# 과목 화면 응답
# ---------------------------------------------------------------------------


def test_course_detail_weeks_have_dates_current_week_and_exam_weeks(
    api: TestClient, session: Session, courses: dict[str, Course], monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    dm = courses["dm"]
    monkeypatch.setattr(courses_api, "utcnow", lambda: datetime(2026, 9, 16, 3, tzinfo=UTC))
    module = CourseModule(course_id=dm.id, source=Source.CANVAS, external_id="m-final", name="16주차 기말고사", position=9, week_no=16)
    session.add(module)
    session.add_all([
        Assignment(course_id=dm.id, source=Source.CANVAS, external_id="a-mid", title="중간고사",
                   due_at=datetime(2026, 10, 21, 5, tzinfo=UTC)),
        Assignment(course_id=dm.id, source=Source.CANVAS, external_id="a-proj", title="Final Project",
                   due_at=datetime(2026, 12, 9, 5, tzinfo=UTC)),
        Assignment(course_id=dm.id, source=Source.CANVAS, external_id="a-none", title="마감 없는 과제"),
    ])
    session.commit()

    d = _detail(api, dm)
    numbers = [w["week_no"] for w in d["weeks"]]
    assert numbers == list(range(1, 17))  # 정규 학기는 자료가 없어도 16주를 그린다
    w1 = _week(d, 1)
    assert (w1["start_date"], w1["end_date"]) == ("2026-08-31", "2026-09-06")
    assert [w["week_no"] for w in d["weeks"] if w["is_current"]] == [3]
    assert d["today"] == "2026-09-16"
    assert (_week(d, 8)["exam"], _week(d, 8)["exam_reason"]) == (MIDTERM, "과제 '중간고사' 마감")
    assert _week(d, 16)["exam"] == FINAL and "기말고사" in _week(d, 16)["exam_reason"]
    assert _week(d, 15)["exam"] is None  # Final Project는 시험이 아니다
    by_title = {a["title"]: a for a in d["assignments"]}
    assert by_title["중간고사"]["week_no"] == 8 and by_title["Final Project"]["week_no"] == 15
    assert by_title["마감 없는 과제"]["week_no"] is None
    # 항목에는 id가 있어 내 필기를 붙일 수 있다
    assert all(i["id"] for w in d["weeks"] for i in w["items"])


def test_course_without_term_dates_shows_only_weeks_with_data(
    api: TestClient, session: Session, user: User  # noqa: F811
) -> None:
    course = Course(user_id=user.id, source=Source.CANVAS, external_id="x", name="학기 없는 과목", lms_state="available")
    session.add(course)
    session.flush()
    module = CourseModule(course_id=course.id, source=Source.CANVAS, external_id="xm", name="3주차", position=1, week_no=3)
    session.add(module)
    session.commit()
    d = _detail(api, course)
    assert [(w["week_no"], w["start_date"], w["is_current"]) for w in d["weeks"]] == [(3, None, False)]


def test_assignment_week_uses_the_same_cap_as_week_cells(
    api: TestClient, session: Session, courses: dict[str, Course], monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    """과제 마감 주차와 주차 칸은 같은 상한(20주차)을 쓴다. 넘는 마감은 주차 없음이라 카드에 'N주차'가 없고
    그 카드에 놓아도 칸 없는 주차로 올라가지 않는다(전에는 23주차로 내려가 파일 하나만 있는 23주차 줄이 생겼다)."""
    dm = courses["dm"]
    monkeypatch.setattr(courses_api, "utcnow", lambda: datetime(2026, 9, 16, 3, tzinfo=UTC))
    session.add_all([
        # 1주차가 2026-08-31(월)이므로 2027-01-13은 20주차, 2027-01-20은 21주차, 2027-02-03은 23주차
        Assignment(course_id=dm.id, source=Source.CANVAS, external_id="a-w20", title="겨울 과제",
                   due_at=datetime(2027, 1, 13, 5, tzinfo=UTC)),
        Assignment(course_id=dm.id, source=Source.CANVAS, external_id="a-w21", title="한참 뒤 과제",
                   due_at=datetime(2027, 1, 20, 5, tzinfo=UTC)),
        Assignment(course_id=dm.id, source=Source.CANVAS, external_id="a-w23", title="방학 끝 과제",
                   due_at=datetime(2027, 2, 3, 5, tzinfo=UTC)),
    ])
    session.commit()

    d = _detail(api, dm)
    by_title = {a["title"]: a for a in d["assignments"]}
    assert by_title["겨울 과제"]["week_no"] == courses_api.MAX_ASSIGNMENT_WEEK == 20
    assert by_title["한참 뒤 과제"]["week_no"] is None and by_title["방학 끝 과제"]["week_no"] is None
    numbers = [w["week_no"] for w in d["weeks"]]
    assert numbers == [*range(1, 17), 20]  # 마감으로 칸을 만드는 것은 20주차까지
    # 마감 주차가 있는 과제는 모두 그 주차 칸이 있다(주차 화면의 '이 주 마감 과제'에 보인다)
    assert all(a["week_no"] in numbers for a in d["assignments"] if a["week_no"] is not None)


# ---------------------------------------------------------------------------
# 올리기: 과목+주차 고정, 날짜 칸
# ---------------------------------------------------------------------------


def test_upload_fixed_course_and_week_skips_classification_record(
    api: TestClient, session: Session, courses: dict[str, Course]  # noqa: F811
) -> None:
    ml = courses["ml"]
    res = _upload(api, "이산수학_3주차_필기.txt", "귀납법", {"course_id": str(ml.id), "week_no": "4"})
    assert res.status_code == 201, res.text
    [r] = res.json()["results"]
    # 이름이 다른 과목·주차를 가리켜도 놓은 칸 그대로
    assert (r["file"]["course_id"], r["file"]["week_no"]) == (str(ml.id), 4)
    assert r["suggestion"]["reasons"][-1].endswith("직접 놓았습니다") and r["suggestion"]["ranking"] == []
    assert _events(session) == []  # 사용자가 정한 자리라 M2에 넣지 않는다
    assert r["file"]["filename"] in [f["filename"] for f in _week(_detail(api, ml), 4)["files"]]


def test_upload_place_arguments_are_checked(api: TestClient, courses: dict[str, Course], stranger: dict) -> None:  # noqa: F811
    dm = courses["dm"]
    assert _upload(api, "a.txt", "x", {"week_no": "3"}).status_code == 400  # 과목 없이 주차만
    assert _upload(api, "a.txt", "x", {"course_id": str(dm.id), "week_no": "99"}).status_code == 400
    assert _upload(api, "a.txt", "x", {"course_id": str(dm.id), "drop_date": "2026-10-07"}).status_code == 400
    assert _upload(api, "a.txt", "x", {"course_id": str(stranger["course"]), "week_no": "1"}).status_code == 400
    assert _upload(api, "a.txt", "x", {"drop_date": "1999-12-31"}).status_code == 400
    assert _upload(api, "a.txt", "x", {"drop_date": "어제"}).status_code == 422


def test_drop_date_classifies_course_and_takes_week_from_the_date(
    api: TestClient, session: Session, courses: dict[str, Course]  # noqa: F811
) -> None:
    res = _upload(api, "이산수학 정리.txt", "귀납법과 증명", {"drop_date": "2026-10-07"})
    assert res.status_code == 201, res.text
    [r] = res.json()["results"]
    assert (r["file"]["course_id"], r["file"]["week_no"]) == (str(courses["dm"].id), 6)
    assert r["suggestion"]["week_reason"] == "놓은 날짜(2026-10-07) 기준 학기 6주차"
    # 과목은 자동으로 정했으므로 M2 기록이 남는다(방식 drop_date, 제안 주차 = 날짜 주차)
    [event] = _events(session)
    assert (event.experiment_tag, event.suggested_course_id, event.suggested_week) == ("drop_date", courses["dm"].id, 6)
    assert event.accepted is None


def test_drop_date_outside_the_term_keeps_the_classifier_week(
    api: TestClient, courses: dict[str, Course]  # noqa: F811
) -> None:
    [r] = _upload(api, "이산수학 정리.txt", "귀납법", {"drop_date": "2027-05-03"}).json()["results"]
    assert r["file"]["course_id"] == str(courses["dm"].id)
    assert r["suggestion"]["week_reason"] is None or "놓은 날짜" not in r["suggestion"]["week_reason"]


def test_blob_register_takes_the_same_place_fields(
    api: TestClient, session: Session, user: User, courses: dict[str, Course], blob: dict[str, bytes]  # noqa: F811
) -> None:
    fixed, dated = f"u/{user.id}/fixed.txt", f"u/{user.id}/dated.txt"
    blob[fixed] = "아무 내용".encode()
    blob[dated] = "귀납법 증명".encode()
    res = api.post("/api/files/register", json={
        "items": [{"pathname": fixed, "filename": "fixed.txt", "modified_at": ms(2026, 9, 16)}],
        "course_id": str(courses["cg"].id), "week_no": 9,
    })
    assert res.status_code == 201, res.text
    assert (res.json()["results"][0]["file"]["course_id"], res.json()["results"][0]["file"]["week_no"]) == (str(courses["cg"].id), 9)
    assert _events(session) == []
    res = api.post("/api/files/register", json={
        "items": [{"pathname": dated, "filename": "이산수학 메모.txt", "modified_at": ms(2026, 9, 16)}],
        "drop_date": "2026-10-07",
    })
    assert res.status_code == 201, res.text
    assert res.json()["results"][0]["file"]["week_no"] == 6
    assert [e.experiment_tag for e in _events(session)] == ["drop_date"]
    bad = api.post("/api/files/register", json={
        "items": [{"pathname": dated, "filename": "x.txt"}], "week_no": 3,
    })
    assert bad.status_code == 400


# ---------------------------------------------------------------------------
# 강의안 항목에 내 필기 붙이기
# ---------------------------------------------------------------------------


def test_attach_note_to_item_moves_file_and_shows_it_under_the_item(
    api: TestClient, session: Session, courses: dict[str, Course]  # noqa: F811
) -> None:
    dm = courses["dm"]
    [r] = _upload(api, "이산수학_3주차_필기.txt", "귀납법").json()["results"]
    fid = r["file"]["id"]
    assert (r["file"]["course_id"], r["file"]["week_no"]) == (str(dm.id), 3)
    item = _item_id(_detail(api, dm), "DM_강의01-명제논리")

    res = api.put(f"/api/files/{fid}/module-item", json={"module_item_id": item})
    assert res.status_code == 200, res.text
    assert (res.json()["module_item_id"], res.json()["week_no"]) == (item, 1)
    # 자동 분류한 파일을 다른 주차 항목에 붙였으니 '고침'으로 남는다(M2)
    [event] = _events(session)
    assert (event.accepted, event.final_week) == (False, 1)

    d = _detail(api, dm)
    w1 = _week(d, 1)
    note_item = next(i for i in w1["items"] if i["id"] == item)
    assert [n["id"] for n in note_item["notes"]] == [fid]
    assert fid not in [f["id"] for w in d["weeks"] for f in w["files"]]  # 주차 칸에 두 번 나오지 않는다
    assert d["upload_count"] == 1

    # 떼면 연결만 풀리고 자리는 그대로
    res = api.put(f"/api/files/{fid}/module-item", json={"module_item_id": None})
    assert res.status_code == 200 and res.json()["module_item_id"] is None and res.json()["week_no"] == 1
    assert fid in [f["id"] for f in _week(_detail(api, dm), 1)["files"]]


def test_moving_note_to_another_course_releases_the_item(
    api: TestClient, session: Session, courses: dict[str, Course]  # noqa: F811
) -> None:
    dm, ml = courses["dm"], courses["ml"]
    [r] = _upload(api, "메모.txt", "x", {"course_id": str(dm.id), "week_no": "2"}).json()["results"]
    fid = r["file"]["id"]
    item = _item_id(_detail(api, dm), "DM_강의02-술어논리")
    assert api.put(f"/api/files/{fid}/module-item", json={"module_item_id": item}).status_code == 200
    # 같은 과목 안에서 주차만 바꾸면 연결을 둔다
    moved = api.patch(f"/api/files/{fid}", json={"course_id": str(dm.id), "week_no": 5}).json()
    assert moved["module_item_id"] == item
    # 다른 과목으로 옮기면 연결을 푼다
    moved = api.patch(f"/api/files/{fid}", json={"course_id": str(ml.id), "week_no": 5}).json()
    assert moved["module_item_id"] is None
    assert session.get(File, uuid.UUID(fid)).module_item_id is None  # type: ignore[union-attr]


def test_attach_note_refuses_other_users_items_files_and_submissions(
    api: TestClient, session: Session, user: User, courses: dict[str, Course], stranger: dict  # noqa: F811
) -> None:
    dm = courses["dm"]
    [r] = _upload(api, "메모.txt", "x", {"course_id": str(dm.id), "week_no": "1"}).json()["results"]
    mine = _item_id(_detail(api, dm), "DM_강의01-명제논리")
    assert api.put(f"/api/files/{r['file']['id']}/module-item", json={"module_item_id": str(stranger["item"])}).status_code == 404
    assert api.put(f"/api/files/{stranger['file']}/module-item", json={"module_item_id": mine}).status_code == 404
    assert api.put(f"/api/files/{stranger['file']}/module-item", json={"module_item_id": None}).status_code == 404
    assert api.put(f"/api/files/{uuid.uuid4()}/module-item", json={"module_item_id": mine}).status_code == 404
    sub = File(user_id=user.id, origin=FileOrigin.LMS_SUBMISSION, filename="낸보고서.pdf", course_id=dm.id)
    session.add(sub)
    session.commit()
    res = api.put(f"/api/files/{sub.id}/module-item", json={"module_item_id": mine})
    assert res.status_code == 400 and "내가 올린 파일만" in res.json()["detail"]["message"]
    # 남의 파일은 그대로
    assert session.get(File, stranger["file"]).module_item_id is None  # type: ignore[union-attr]


# ---------------------------------------------------------------------------
# 과제에 내 파일 붙이기
# ---------------------------------------------------------------------------


def test_attach_file_to_assignment_and_detach(
    api: TestClient, session: Session, courses: dict[str, Course]  # noqa: F811
) -> None:
    dm = courses["dm"]
    a = Assignment(course_id=dm.id, source=Source.CANVAS, external_id="a1", title="과제 1",
                   due_at=datetime(2026, 9, 18, 14, tzinfo=UTC))
    session.add(a)
    session.commit()
    [r] = _upload(api, "보고서 초안.txt", "x", {"course_id": str(dm.id), "week_no": "3"}).json()["results"]
    fid = r["file"]["id"]

    res = api.post(f"/api/assignments/{a.id}/files", json={"file_id": fid})
    assert res.status_code == 201, res.text
    assert api.post(f"/api/assignments/{a.id}/files", json={"file_id": fid}).status_code == 201  # 두 번 붙여도 하나
    assert session.scalar(sa.select(sa.func.count()).select_from(AssignmentFile)) == 1
    d = _detail(api, dm)
    card = next(x for x in d["assignments"] if x["id"] == str(a.id))
    assert [f["id"] for f in card["attached"]] == [fid] and card["files"] == []  # 제출물(eClass)과 따로
    assert card["week_no"] == 3
    # 파일 자리는 그대로(주차 칸에도 보인다)
    assert fid in [f["id"] for f in _week(d, 3)["files"]]

    assert api.delete(f"/api/assignments/{a.id}/files/{fid}").status_code == 204
    assert api.delete(f"/api/assignments/{a.id}/files/{fid}").status_code == 404
    assert next(x for x in _detail(api, dm)["assignments"] if x["id"] == str(a.id))["attached"] == []


def test_attach_to_assignment_refuses_other_users_and_old_versions(
    api: TestClient, session: Session, courses: dict[str, Course], stranger: dict  # noqa: F811
) -> None:
    dm = courses["dm"]
    a = Assignment(course_id=dm.id, source=Source.CANVAS, external_id="a1", title="과제 1")
    session.add(a)
    session.commit()
    ids = [r["file"]["id"] for r in _upload(api, "a.txt", "x", {"course_id": str(dm.id)}).json()["results"]]
    ids += [r["file"]["id"] for r in _upload(api, "b.txt", "y", {"course_id": str(dm.id)}).json()["results"]]
    assert api.post(f"/api/assignments/{stranger['assignment']}/files", json={"file_id": ids[0]}).status_code == 404
    assert api.post(f"/api/assignments/{a.id}/files", json={"file_id": str(stranger["file"])}).status_code == 404
    assert api.delete(f"/api/assignments/{stranger['assignment']}/files/{stranger['file']}").status_code == 404
    # 붙인 뒤 옛 판이 되면 화면에서만 빠진다(연결 행은 남음)
    assert api.post(f"/api/assignments/{a.id}/files", json={"file_id": ids[0]}).status_code == 201
    old = session.get(File, uuid.UUID(ids[0]))
    assert old is not None
    old.superseded_by_id = uuid.UUID(ids[1])
    session.commit()
    assert next(x for x in _detail(api, dm)["assignments"] if x["id"] == str(a.id))["attached"] == []
    assert session.scalar(sa.select(sa.func.count()).select_from(AssignmentFile)) == 1
    res = api.post(f"/api/assignments/{a.id}/files", json={"file_id": ids[0]})
    assert res.status_code == 400 and "이전 버전" in res.json()["detail"]["message"]


def test_deleting_item_or_assignment_keeps_the_file(
    api: TestClient, session: Session, courses: dict[str, Course]  # noqa: F811
) -> None:
    dm = courses["dm"]
    a = Assignment(course_id=dm.id, source=Source.CANVAS, external_id="a1", title="과제 1")
    session.add(a)
    session.commit()
    [r] = _upload(api, "메모.txt", "x", {"course_id": str(dm.id), "week_no": "1"}).json()["results"]
    fid = uuid.UUID(r["file"]["id"])
    item = _item_id(_detail(api, dm), "DM_강의01-명제논리")
    api.put(f"/api/files/{fid}/module-item", json={"module_item_id": item})
    api.post(f"/api/assignments/{a.id}/files", json={"file_id": str(fid)})
    session.execute(sa.delete(ModuleItem).where(ModuleItem.id == uuid.UUID(item)))
    session.execute(sa.delete(Assignment).where(Assignment.id == a.id))
    session.commit()
    session.expire_all()
    file = session.get(File, fid)
    assert file is not None and file.module_item_id is None
    assert session.scalar(sa.select(sa.func.count()).select_from(AssignmentFile)) == 0
    assert session.get(Term, dm.term_id) is not None
