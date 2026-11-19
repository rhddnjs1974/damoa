"""놓는 자리 검토에서 찾은 결함 고침 시험(합성 데이터, 임시 저장 폴더).

- 날짜 칸의 날짜는 파일 하나의 날짜 근거와 주차에만 쓰고, 묶음·이전 파일 근거는 실제 수정 시각으로 본다
- 자동 분류된 파일을 같은 자리의 강의안 항목에 붙이면 '확정'으로 남는다
- 날짜 칸에 놓아 과목을 못 찾은 파일은 과목만 골라도 놓은 날짜의 주차로 들어간다
- 기간이 지나 제한된 본인 과목에도 놓을 수 있다(주차 미정)
"""

from __future__ import annotations

import uuid

import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.domain.models import ClassificationEvent, Course, File, Source, User
from tests.test_api_files import api, courses, ms  # noqa: F401  (픽스처 재사용)

DROP = "2026-10-07"  # 2026년 2학기 6주차(1주차 월요일 2026-08-31). 이 날 한국 정오는 03:00 UTC


def _post(api: TestClient, files: list[tuple[str, bytes]], stamps: list[int], data: dict[str, str] | None = None):  # noqa: F811
    form: dict[str, list[str] | str] = {"modified_at": [str(s) for s in stamps], **(data or {})}
    return api.post(
        "/api/files", files=[("files", (name, body, "application/octet-stream")) for name, body in files], data=form
    )


def _event_of(session: Session, file_id: str) -> ClassificationEvent:
    return session.scalars(
        sa.select(ClassificationEvent).where(ClassificationEvent.file_id == uuid.UUID(file_id))
    ).one()


# ---------------------------------------------------------------------------
# 15: 날짜 칸의 날짜로 수정 시각 근거가 켜지지 않는다
# ---------------------------------------------------------------------------


def test_drop_date_does_not_make_batch_files_look_modified_together(
    api: TestClient, session: Session, courses: dict[str, Course]  # noqa: F811
) -> None:
    """확신 있는 파일 1개와 본문 없는 사진 3개를 날짜 칸에 놓음. 사진의 실제 수정 시각은 필기와 몇 주 떨어져 있다.
    전에는 모두 같은 정오로 보아 '수정 시각이 가까운 파일' 근거로 셋 다 이산수학에 들어갔다."""
    res = _post(
        api,
        [("이산수학 정리.txt", "귀납법과 증명".encode()), ("a1.png", b"\x89PNGa1"), ("a2.png", b"\x89PNGa2"), ("a3.png", b"\x89PNGa3")],
        [ms(2026, 10, 1, 3, 0), ms(2026, 9, 5, 3, 0), ms(2026, 9, 12, 3, 0), ms(2026, 10, 20, 3, 0)],
        {"drop_date": DROP},
    )
    assert res.status_code == 201, res.text
    results = res.json()["results"]
    assert results[0]["file"]["course_id"] == str(courses["dm"].id)
    assert results[0]["file"]["week_no"] == 6  # 주차는 그대로 놓은 날짜로
    for r in results[1:]:
        assert r["file"]["course_id"] is None, r["suggestion"]["reasons"]
        assert not any("수정 시각" in x for x in r["suggestion"]["reasons"])
    # 파일 수정 시각은 놓은 날짜로 바꾸지 않는다
    stored = session.get(File, uuid.UUID(results[1]["file"]["id"]))
    assert stored is not None and stored.modified_at is not None
    assert int(stored.modified_at.timestamp() * 1000) == ms(2026, 9, 5, 3, 0)


def test_drop_date_batch_still_uses_real_modified_times(
    api: TestClient, courses: dict[str, Course]  # noqa: F811
) -> None:
    """실제로 수정 시각이 가까운 사진은 날짜 칸에 놓아도 전처럼 같이 넣는다(근거 문장은 실제 시각 기준)."""
    res = _post(
        api,
        [("이산수학 정리.txt", "귀납법과 증명".encode()), ("b1.png", b"\x89PNGb1"), ("b2.png", b"\x89PNGb2"), ("b3.png", b"\x89PNGb3")],
        [ms(2026, 9, 5, 3, 0), ms(2026, 9, 5, 3, 20), ms(2026, 9, 25, 3, 0), ms(2026, 10, 20, 3, 0)],
        {"drop_date": DROP},
    )
    assert res.status_code == 201, res.text
    results = res.json()["results"]
    assert results[1]["file"]["course_id"] == str(courses["dm"].id)
    assert results[1]["suggestion"]["confidence"] == 0.4
    assert results[1]["file"]["week_no"] == 6  # 묶음 근거로 넣은 파일도 주차는 놓은 날짜로
    assert [r["file"]["course_id"] for r in results[2:]] == [None, None]


def test_drop_date_does_not_make_prior_files_look_modified_together(
    api: TestClient, courses: dict[str, Course]  # noqa: F811
) -> None:
    """이미 머신러닝에 넣어 둔 내 파일 2개가 놓은 날 정오에서 20·30분 떨어져 있어도, 사진의 실제 수정 시각이 멀면
    '수정 시각이 N분 차이인 내 파일' 근거로 넣지 않는다."""
    ml = courses["ml"]
    placed = _post(
        api,
        [("x1.txt", b"one"), ("x2.txt", b"two")],
        [ms(2026, 10, 7, 3, 20), ms(2026, 10, 7, 3, 30)],
        {"course_id": str(ml.id)},
    )
    assert placed.status_code == 201, placed.text

    res = _post(api, [("IMG_0100.jpg", b"\xff\xd8\xffjpeg100")], [ms(2026, 9, 20, 3, 0)], {"drop_date": DROP})
    assert res.status_code == 201, res.text
    [r] = res.json()["results"]
    assert r["file"]["course_id"] is None, r["suggestion"]["reasons"]

    # 사진의 실제 수정 시각이 가까우면 이전 파일 근거는 그대로 쓴다
    [near] = _post(api, [("IMG_0101.jpg", b"\xff\xd8\xffjpeg101")], [ms(2026, 10, 7, 3, 10)], {"drop_date": DROP}).json()["results"]
    assert near["file"]["course_id"] == str(ml.id)
    assert near["suggestion"]["reasons"] == [
        "수정 시각이 10분 차이인 내 파일 'x1.txt' 등 2개이(가) 머신러닝프로젝트 01분반에 있어 함께 넣었습니다"
    ]


# ---------------------------------------------------------------------------
# 16: 같은 자리의 강의안 항목에 붙이면 확정으로 남는다
# ---------------------------------------------------------------------------


def _item_id(api: TestClient, course: Course, title: str) -> str:  # noqa: F811
    detail = api.get(f"/api/courses/{course.id}").json()
    return next(i["id"] for w in detail["weeks"] for i in w["items"] if i["title"] == title)


def test_attach_to_item_in_the_same_place_records_a_confirmation(
    api: TestClient, session: Session, courses: dict[str, Course]  # noqa: F811
) -> None:
    dm = courses["dm"]
    [r] = _post(api, [("이산수학_1주차_필기.txt", "귀납법".encode())], [ms(2026, 9, 16)]).json()["results"]
    fid = r["file"]["id"]
    assert (r["file"]["course_id"], r["file"]["week_no"]) == (str(dm.id), 1)
    item = _item_id(api, dm, "DM_강의01-명제논리")

    res = api.put(f"/api/files/{fid}/module-item", json={"module_item_id": item})
    assert res.status_code == 200, res.text
    assert (res.json()["module_item_id"], res.json()["week_no"]) == (item, 1)
    event = _event_of(session, fid)
    assert (event.accepted, event.final_course_id, event.final_week) == (True, dm.id, 1)
    assert event.decided_at is not None
    decided = event.decided_at

    # 이미 판단한 기록은 다시 붙여도 건드리지 않는다
    assert api.put(f"/api/files/{fid}/module-item", json={"module_item_id": item}).status_code == 200
    session.expire_all()
    again = _event_of(session, fid)
    assert (again.accepted, again.decided_at) == (True, decided)


def test_attach_to_item_without_a_record_still_records_nothing(
    api: TestClient, session: Session, courses: dict[str, Course]  # noqa: F811
) -> None:
    dm = courses["dm"]
    [r] = _post(api, [("메모.txt", b"x")], [ms(2026, 9, 16)], {"course_id": str(dm.id), "week_no": "1"}).json()["results"]
    item = _item_id(api, dm, "DM_강의01-명제논리")
    assert api.put(f"/api/files/{r['file']['id']}/module-item", json={"module_item_id": item}).status_code == 200
    assert session.scalars(sa.select(ClassificationEvent)).all() == []


# ---------------------------------------------------------------------------
# 18: 과목을 못 찾아도 놓은 날짜는 남는다
# ---------------------------------------------------------------------------


def test_unclassified_drop_keeps_the_date_and_patch_fills_the_week(
    api: TestClient, session: Session, courses: dict[str, Course]  # noqa: F811
) -> None:
    dm = courses["dm"]
    [r] = _post(api, [("memo.txt", "아무 내용".encode())], [ms(2026, 9, 16)], {"drop_date": DROP}).json()["results"]
    assert r["file"]["course_id"] is None
    assert r["suggestion"]["drop_date"] == DROP
    fid = r["file"]["id"]

    # 판단 창에서 과목만 고르고 받은 날짜를 함께 보내면 그 과목 학기의 날짜 주차로 들어간다
    res = api.patch(f"/api/files/{fid}", json={"course_id": str(dm.id), "week_no": None, "drop_date": DROP})
    assert res.status_code == 200, res.text
    assert (res.json()["course_id"], res.json()["week_no"]) == (str(dm.id), 6)
    event = _event_of(session, fid)
    assert (event.experiment_tag, event.final_course_id, event.final_week, event.accepted) == ("drop_date", dm.id, 6, False)

    # 주차를 직접 고르면 그 주차가 앞선다
    res = api.patch(f"/api/files/{fid}", json={"course_id": str(dm.id), "week_no": 2, "drop_date": DROP})
    assert res.json()["week_no"] == 2


def test_drop_date_on_patch_is_used_only_for_drop_date_files_and_inside_the_term(
    api: TestClient, courses: dict[str, Course]  # noqa: F811
) -> None:
    dm = courses["dm"]
    # 날짜 칸이 아니라 화면에 놓은 파일: 날짜를 보내도 쓰지 않는다
    [plain] = _post(api, [("memo1.txt", "아무 내용".encode())], [ms(2026, 9, 16)]).json()["results"]
    assert plain["suggestion"]["drop_date"] is None
    res = api.patch(f"/api/files/{plain['file']['id']}", json={"course_id": str(dm.id), "week_no": None, "drop_date": DROP})
    assert res.status_code == 200 and res.json()["week_no"] is None
    # 학기 기간 밖의 날짜면 주차 미정
    [late] = _post(api, [("memo2.txt", "아무 내용".encode())], [ms(2026, 9, 16)], {"drop_date": "2027-05-03"}).json()["results"]
    res = api.patch(f"/api/files/{late['file']['id']}", json={"course_id": str(dm.id), "week_no": None, "drop_date": "2027-05-03"})
    assert res.status_code == 200 and res.json()["week_no"] is None
    # 받지 않는 날짜 범위는 400
    res = api.patch(f"/api/files/{late['file']['id']}", json={"course_id": str(dm.id), "week_no": None, "drop_date": "1999-12-31"})
    assert res.status_code == 400


# ---------------------------------------------------------------------------
# 20: 기간이 지나 제한된 본인 과목에도 놓을 수 있다
# ---------------------------------------------------------------------------


def test_restricted_own_course_accepts_drops_as_unweeked(
    api: TestClient, session: Session, user: User, courses: dict[str, Course]  # noqa: F811
) -> None:
    old = Course(user_id=user.id, source=Source.CANVAS, external_id="999", name="999")  # 학기·코드·상태 없음 = 제한된 과목
    session.add(old)
    session.commit()
    assert api.get(f"/api/courses/{old.id}").json()["restricted"] is True

    res = _post(api, [("old_3주차_notes.txt", b"x")], [ms(2026, 9, 16)], {"course_id": str(old.id)})
    assert res.status_code == 201, res.text
    [r] = res.json()["results"]
    assert (r["file"]["course_id"], r["file"]["week_no"]) == (str(old.id), None)
    assert r["suggestion"]["reasons"][-1].endswith("직접 놓았습니다")
    assert session.scalars(sa.select(ClassificationEvent)).all() == []  # 사용자가 정한 자리라 M2에 넣지 않는다
    assert r["file"]["id"] in [f["id"] for f in api.get(f"/api/courses/{old.id}").json()["unweeked_files"]]

    # 주차를 함께 주면 그 주차
    [w] = _post(api, [("y.txt", b"y")], [ms(2026, 9, 16)], {"course_id": str(old.id), "week_no": "2"}).json()["results"]
    assert (w["file"]["course_id"], w["file"]["week_no"]) == (str(old.id), 2)
