"""업로드·자동 분류 API 끝까지(app/api/files.py, 과목 상세). 합성 데이터, 임시 저장 폴더.

인수인계 12절 3순위 완료 기준: "파일 3개를 한 번에 던지면 각각 다른 과목으로 들어간다. 고친 횟수가 로그에 쌓인다."
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.deps import get_storage_dir
from app.domain.models import (
    ClassificationEvent,
    Course,
    CourseModule,
    FileText,
    ModuleItem,
    ModuleItemKind,
    Season,
    Source,
    Term,
    User,
)
from app.main import app as fastapi_app

FALL_START = datetime(2026, 9, 1, tzinfo=UTC)


def ms(*args: int) -> int:
    return int(datetime(*args, tzinfo=UTC).timestamp() * 1000)


@pytest.fixture
def api(client: TestClient, tmp_path: Path) -> Iterator[TestClient]:
    fastapi_app.dependency_overrides[get_storage_dir] = lambda: tmp_path
    yield client


@pytest.fixture
def courses(session: Session, user: User) -> dict[str, Course]:
    term = Term(user_id=user.id, source=Source.CANVAS, external_id="t1", name="2026년 2학기", year=2026,
                season=Season.FALL, sort_key=20263, start_at=FALL_START, end_at=datetime(2026, 12, 20, tzinfo=UTC))
    session.add(term)
    session.flush()
    out: dict[str, Course] = {}
    for key, name, items, extra in [
        ("dm", "이산수학 01분반", [("DM_강의01-명제논리", 1), ("DM_강의02-술어논리", 2), ("DM_강의03-증명", 3)], "명제 술어 증명 귀납법"),
        ("ml", "머신러닝프로젝트 01분반", [("1주차 오리엔테이션", 1)], "신경망 손실함수 데이터셋 학습 정확도"),
        ("cg", "컴퓨터그래픽스 01분반", [("Lecture 05 Transformations", 5)], "렌더링 셰이더 투영 래스터화"),
    ]:
        c = Course(user_id=user.id, term_id=term.id, source=Source.CANVAS, external_id=key, name=name,
                   course_code=name, lms_state="available")
        session.add(c)
        session.flush()
        module = CourseModule(course_id=c.id, source=Source.CANVAS, external_id=f"m-{key}", name=f"{key} 자료 {extra}", position=1)
        session.add(module)
        session.flush()
        for i, (title, week) in enumerate(items):
            session.add(ModuleItem(module_id=module.id, source=Source.CANVAS, external_id=f"{key}-{i}", title=title,
                                   kind=ModuleItemKind.EXTERNAL_TOOL, position=i, week_no=week))
        out[key] = c
    session.commit()
    return out


def upload(api: TestClient, files: list[tuple[str, bytes]], stamps: list[int], paths: list[str] | None = None) -> list[dict]:
    data: dict[str, list[str]] = {"modified_at": [str(s) for s in stamps]}
    if paths is not None:
        data["relative_path"] = paths
    res = api.post(
        "/api/files",
        files=[("files", (name, data, "application/octet-stream")) for name, data in files],
        data=data,
    )
    assert res.status_code == 201, res.text
    return res.json()["results"]


def test_three_files_land_in_three_courses_and_corrections_are_counted(
    api: TestClient, session: Session, courses: dict[str, Course], tmp_path: Path
) -> None:
    results = upload(
        api,
        [
            ("이산수학_3주차_필기.txt", "귀납법 정리".encode()),
            ("scan_0012.txt", "신경망 학습에서 손실함수와 데이터셋 정확도를 비교".encode()),
            ("그래픽스 과제.txt", "셰이더와 래스터화".encode()),
        ],
        [ms(2026, 9, 16), ms(2026, 9, 20), ms(2026, 10, 5)],
    )

    placed = [r["file"]["course_id"] for r in results]
    assert placed == [str(courses["dm"].id), str(courses["ml"].id), str(courses["cg"].id)]
    assert results[0]["file"]["week_no"] == 3 and results[0]["suggestion"]["week_reason"] == "파일 이름의 3주차"
    assert results[1]["text_method"] == "text" and any("본문" in r for r in results[1]["suggestion"]["reasons"])
    assert all(r["suggestion"]["confidence"] > 0 for r in results)
    # 실물이 저장 폴더에 있고, 본문이 file_texts에 있다
    assert len(list(tmp_path.rglob("*.txt"))) == 3
    assert session.scalar(sa.select(sa.func.count()).select_from(FileText)) == 3

    metric = api.get("/api/metrics/classification").json()
    assert (metric["total"], metric["corrected"], metric["correction_rate"]) == (3, 0, 0.0)

    # 하나는 맞다고 확정, 하나는 다른 과목·주차로 고침
    ok = api.post(f"/api/files/{results[0]['file']['id']}/confirm")
    assert ok.status_code == 200
    fixed = api.patch(f"/api/files/{results[2]['file']['id']}", json={"course_id": str(courses["ml"].id), "week_no": 6})
    assert fixed.status_code == 200 and fixed.json()["course_name"] == "머신러닝프로젝트 01분반"

    metric = api.get("/api/metrics/classification").json()
    assert metric["decided"] == 2 and metric["confirmed"] == 1 and metric["corrected"] == 1
    assert metric["correction_rate"] == pytest.approx(1 / 3)
    events = session.scalars(sa.select(ClassificationEvent).where(ClassificationEvent.accepted.is_(False))).all()
    assert [(e.suggested_course_id, e.final_course_id, e.final_week) for e in events] == [
        (courses["cg"].id, courses["ml"].id, 6)
    ]


def test_unclassified_file_goes_to_inbox_and_assigning_it_counts_as_correction(
    api: TestClient, courses: dict[str, Course]
) -> None:
    [r] = upload(api, [("IMG_0001.jpg", b"\xff\xd8\xffjpeg")], [ms(2026, 9, 10)])

    assert r["file"]["course_id"] is None and r["suggestion"]["course_id"] is None
    inbox = api.get("/api/files", params={"unclassified": True}).json()
    assert [f["id"] for f in inbox] == [r["file"]["id"]]

    api.patch(f"/api/files/{r['file']['id']}", json={"course_id": str(courses["dm"].id), "week_no": 2})

    assert api.get("/api/files", params={"unclassified": True}).json() == []
    metric = api.get("/api/metrics/classification").json()
    assert metric["auto_classified"] == 0 and metric["corrected"] == 1



def test_files_dropped_together_share_context(api: TestClient, session: Session, courses: dict[str, Course]) -> None:
    """한 번에 올린 파일은 묶음으로 분류한다. 사진은 같이 올린 이산수학 자료를 따라간다."""
    results = upload(
        api,
        [("이산수학_3주차_필기.txt", "귀납법 정리".encode()), ("Q1.jpg", b"\xff\xd8\xffjpeg")],
        [ms(2026, 9, 16), ms(2026, 9, 16)],
    )
    photo = results[1]
    assert photo["file"]["course_id"] == str(courses["dm"].id)
    assert photo["suggestion"]["confidence"] == 0.4
    assert "같이 올린 파일" in photo["suggestion"]["reasons"][0]
    event = session.scalars(sa.select(ClassificationEvent).where(ClassificationEvent.file_id == uuid.UUID(photo["file"]["id"]))).one()
    assert (event.suggested_course_id, event.confidence) == (courses["dm"].id, 0.4)


def test_folder_drop_uses_folder_names_but_does_not_store_them(api: TestClient, session: Session, courses: dict[str, Course]) -> None:
    results = upload(
        api,
        [("IMG_0001.jpg", b"\xff\xd8\xffjpeg"), ("메모.txt", "아무 내용".encode())],
        [ms(2026, 9, 16), ms(2026, 9, 16)],
        ["그래픽스 자료/4주차/IMG_0001.jpg", ""],
    )
    photo, memo = results
    assert photo["file"]["course_id"] == str(courses["cg"].id)
    assert photo["file"]["week_no"] == 4 and photo["suggestion"]["week_reason"] == "폴더 이름(4주차)의 4주차"
    assert any(r.startswith("폴더 이름(그래픽스 자료)에 과목명 일부") for r in photo["suggestion"]["reasons"])
    assert photo["file"]["filename"] == "IMG_0001.jpg"  # 경로는 파일 이름에 붙지 않는다
    assert memo["file"]["course_id"] is None

def test_course_detail_shows_weeks_with_items_and_files(api: TestClient, courses: dict[str, Course]) -> None:
    upload(api, [("DM_강의02-술어논리.txt", "술어".encode())], [ms(2026, 9, 10)])

    detail = api.get(f"/api/courses/{courses['dm'].id}").json()

    week2 = next(w for w in detail["weeks"] if w["week_no"] == 2)
    assert [i["title"] for i in week2["items"]] == ["DM_강의02-술어논리"]
    assert [f["filename"] for f in week2["files"]] == ["DM_강의02-술어논리.txt"]
    assert detail["term_name"] == "2026년 2학기"


def test_duplicate_upload_is_saved_again_and_reported(api: TestClient, courses: dict[str, Course], tmp_path: Path) -> None:
    first = upload(api, [("이산수학 정리.txt", "같은 내용".encode())], [ms(2026, 9, 10)])[0]
    second = upload(api, [("이산수학 정리(1).txt", "같은 내용".encode())], [ms(2026, 9, 11)])[0]

    assert second["file"]["id"] != first["file"]["id"]  # 묻지 않고 전부 저장(9절)
    assert second["duplicate_of"]["id"] == first["file"]["id"]
    assert len(list(tmp_path.rglob("*.txt"))) == 1  # 실물은 하나


def test_content_download_and_path_safety(api: TestClient, courses: dict[str, Course], session: Session) -> None:
    [r] = upload(api, [("../../evil/이산수학.txt", "본문".encode())], [ms(2026, 9, 10)])

    assert r["file"]["filename"] == "이산수학.txt"  # 경로는 떼고 이름만
    res = api.get(f"/api/files/{r['file']['id']}/content")
    assert res.status_code == 200 and res.content == "본문".encode()

    from app.domain.models import File

    file = session.get(File, __import__("uuid").UUID(r["file"]["id"]))
    file.storage_key = "../../outside.txt"
    session.commit()
    assert api.get(f"/api/files/{r['file']['id']}/content").status_code == 404


def test_later_upload_follows_my_earlier_file_and_only_trusted_ones(
    api: TestClient, session: Session, courses: dict[str, Course]
) -> None:
    """11/19 후보 24: 다른 요청에서 이미 과목에 넣어 둔 내 파일도 근거가 된다. 확신 낮게 넣고 아직 손대지 않은
    파일(묶음·이전 파일 근거로만 들어간 것)은 근거로 쓰지 않는다."""
    first = upload(
        api,
        [("이산수학_3주차_필기.txt", "귀납법 정리".encode()), ("Q1.jpg", b"\xff\xd8\xffjpeg1")],
        [ms(2026, 9, 16, 10, 0), ms(2026, 9, 16, 10, 40)],
    )
    assert first[1]["suggestion"]["confidence"] == 0.4  # 묶음 근거로 넣은 사진

    # 필기(60분 차이)와 사진(20분 차이)이 가깝지만 사진은 확신 0.4로만 들어가 있어 근거는 필기 하나뿐 → 넣지 않는다
    [lone] = upload(api, [("IMG_0002.jpg", b"\xff\xd8\xffjpeg2")], [ms(2026, 9, 16, 11, 0)])
    assert lone["file"]["course_id"] is None

    # 사용자가 사진을 '맞아요'로 확정하면 근거가 된다(가까운 내 파일 2개가 모두 이산수학)
    assert api.post(f"/api/files/{first[1]['file']['id']}/confirm").status_code == 200
    [later] = upload(api, [("IMG_0003.jpg", b"\xff\xd8\xffjpeg3")], [ms(2026, 9, 16, 11, 0)])
    assert later["file"]["course_id"] == str(courses["dm"].id)
    assert later["suggestion"]["confidence"] == 0.4
    assert later["suggestion"]["reasons"] == [
        "수정 시각이 20분 차이인 내 파일 'Q1.jpg' 등 2개이(가) 이산수학 01분반에 있어 함께 넣었습니다"
    ]
    event = session.scalars(sa.select(ClassificationEvent).where(ClassificationEvent.file_id == uuid.UUID(later["file"]["id"]))).one()
    assert (event.suggested_course_id, event.confidence) == (courses["dm"].id, 0.4)


def test_rejects_bad_week_and_foreign_course(api: TestClient, courses: dict[str, Course]) -> None:
    [r] = upload(api, [("이산수학.txt", b"x")], [ms(2026, 9, 10)])
    fid = r["file"]["id"]
    assert api.patch(f"/api/files/{fid}", json={"course_id": str(courses["dm"].id), "week_no": 99}).status_code == 400
    import uuid

    assert api.patch(f"/api/files/{fid}", json={"course_id": str(uuid.uuid4()), "week_no": 1}).status_code == 400
    assert api.patch(f"/api/files/{uuid.uuid4()}", json={"course_id": None}).status_code == 404
