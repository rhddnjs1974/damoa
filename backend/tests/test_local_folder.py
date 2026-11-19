"""로컬 폴더 후보(11/16, 멘토 중간안): 미리보기는 저장하지 않고, 승인한 자리로만 올린다. 합성 데이터만."""

from __future__ import annotations

import hashlib
import json
import uuid

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.domain.models import ClassificationEvent, Course, EventLog, File, FileOrigin, FileText, Source, User
from app.domain.services.local_folder import MAX_PREVIEW_ITEMS
from tests.test_api_blob import blob  # noqa: F401  (픽스처 재사용)
from tests.test_api_files import api, courses, ms, upload  # noqa: F401

pytestmark = pytest.mark.usefixtures("courses")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def item(key: str, filename: str, data: bytes, text: str = "", path: str | None = None) -> dict:
    return {"key": key, "filename": filename, "path": path, "size": len(data), "modified_at": ms(2026, 9, 16),
            "sha256": sha(data), "text": text}


def _counts(session: Session) -> tuple[int, int, int, int]:
    return (
        session.scalar(sa.select(sa.func.count()).select_from(File)) or 0,
        session.scalar(sa.select(sa.func.count()).select_from(FileText)) or 0,
        session.scalar(sa.select(sa.func.count()).select_from(ClassificationEvent)) or 0,
        session.scalar(sa.select(sa.func.count()).select_from(EventLog).where(EventLog.name != "app.active")) or 0,
    )


def test_preview_marks_same_version_and_new_without_storing_anything(
    api: TestClient, session: Session, courses: dict[str, Course]  # noqa: F811
) -> None:
    [first] = upload(api, [("이산수학_3주차_필기.txt", "귀납법 정리".encode())], [ms(2026, 9, 16)])
    before = _counts(session)
    res = api.post("/api/local/preview", json={"items": [
        item("a", "복사본.txt", "귀납법 정리".encode()),  # 같은 내용(이름은 달라도)
        item("b", "이산수학_3주차_필기.TXT", "귀납법 정리 고침".encode(), "귀납법 정리 고침"),  # 같은 이름, 다른 내용
        item("c", "그래픽스 과제.txt", "셰이더".encode(), "셰이더와 래스터화", path="그래픽스/5주차/그래픽스 과제.txt"),
    ]})
    assert res.status_code == 200, res.text
    out = {x["key"]: x for x in res.json()["items"]}
    assert out["a"]["status"] == "same" and out["a"]["existing"]["file_id"] == first["file"]["id"]
    assert out["a"]["existing"]["course_name"] == "이산수학 01분반" and out["a"]["suggestion"] is None
    assert out["b"]["status"] == "version" and out["b"]["existing"]["file_id"] == first["file"]["id"]
    assert out["b"]["suggestion"]["course_id"] == str(courses["dm"].id)
    assert out["c"]["status"] == "new" and out["c"]["suggestion"]["course_id"] == str(courses["cg"].id)
    assert _counts(session) == before  # 파일·본문·분류 기록·행동 기록 모두 그대로


def test_preview_uses_my_earlier_files_like_upload(
    api: TestClient, session: Session, courses: dict[str, Course]  # noqa: F811
) -> None:
    """11/19 후보 24: 후보 미리보기도 올리기와 같은 근거(이미 과목에 넣어 둔 내 파일)를 쓴다. 저장은 하지 않는다."""
    upload(api, [("이산수학_3주차_필기.txt", "귀납법 정리".encode()), ("이산수학_4주차_필기.txt", "집합 정리".encode())],
           [ms(2026, 9, 16)] * 2)
    before = _counts(session)
    [r] = api.post("/api/local/preview", json={"items": [item("p", "IMG_0001.jpg", b"\xff\xd8\xffphoto", path="폴더/IMG_0001.jpg")]}).json()["items"]
    assert r["status"] == "new" and r["suggestion"]["course_id"] == str(courses["dm"].id)
    [reason] = r["suggestion"]["reasons"]
    assert reason.startswith("수정 시각이 같은 내 파일 '이산수학_") and reason.endswith("등 2개이(가) 이산수학 01분반에 있어 함께 넣었습니다")
    assert _counts(session) == before

    # 이름 꼴이 같은 파일(번호만 다름)도 근거가 된다. 수정 시각이 멀어도. 과목 카드에 직접 놓은 파일(분류 기록 없음)도 쓴다
    res = api.post("/api/files", files=[("files", ("lab1_proof.jpg", b"\xff\xd8\xfflab1", "image/jpeg"))],
                   data={"modified_at": [str(ms(2026, 9, 2))], "course_id": str(courses["ml"].id)})
    assert res.status_code == 201, res.text
    far = item("q", "lab2_proof.jpg", b"\xff\xd8\xfflab2")
    far["modified_at"] = ms(2026, 11, 1)
    [s] = api.post("/api/local/preview", json={"items": [far]}).json()["items"]
    assert s["suggestion"]["course_id"] == str(courses["ml"].id)
    assert s["suggestion"]["reasons"] == ["이름 꼴이 같은 내 파일 'lab1_proof.jpg'이(가) 머신러닝프로젝트 01분반에 있어 함께 넣었습니다"]


def test_preview_checks_input(api: TestClient) -> None:  # noqa: F811
    bad = item("a", "a.txt", b"x")
    bad["sha256"] = "z" * 64
    assert api.post("/api/local/preview", json={"items": [bad]}).status_code == 400
    many = [item(str(i), f"{i}.txt", str(i).encode()) for i in range(MAX_PREVIEW_ITEMS + 1)]
    assert api.post("/api/local/preview", json={"items": many}).status_code == 422
    dup = [item("a", "a.txt", b"x"), item("a", "b.txt", b"y")]
    assert api.post("/api/local/preview", json={"items": dup}).status_code == 400


def test_preview_needs_login(anon_client: TestClient) -> None:
    assert anon_client.post("/api/local/preview", json={"items": []}).status_code == 401


def test_upload_with_approved_place_skips_classification_and_counts_corrections(
    api: TestClient, session: Session, courses: dict[str, Course]  # noqa: F811
) -> None:
    dm, ml = courses["dm"], courses["ml"]
    accepted = {"course_id": str(dm.id), "week_no": 3, "suggested_course_id": str(dm.id), "suggested_week": 3, "confidence": 0.8}
    changed = {"course_id": str(ml.id), "week_no": None, "suggested_course_id": str(dm.id), "suggested_week": 2, "confidence": 0.4}
    res = api.post(
        "/api/files",
        files=[("files", ("필기.txt", "귀납법".encode(), "text/plain")), ("files", ("메모.txt", "명제".encode(), "text/plain"))],
        data={"modified_at": [str(ms(2026, 9, 16))] * 2, "relative_path": ["", ""],
              "placement": [json.dumps(accepted), json.dumps(changed)]},
    )
    assert res.status_code == 201, res.text
    r1, r2 = res.json()["results"]
    assert (r1["file"]["course_id"], r1["file"]["week_no"]) == (str(dm.id), 3)
    # 내용으로는 이산수학이지만 사용자가 머신러닝·주차 미정으로 승인했으면 그대로
    assert (r2["file"]["course_id"], r2["file"]["week_no"]) == (str(ml.id), None)
    assert r2["suggestion"]["reasons"] == ["로컬 폴더 후보에서 승인한 자리"]
    events = {e.file_id: e for e in session.scalars(sa.select(ClassificationEvent)).all()}
    e1, e2 = events[uuid.UUID(r1["file"]["id"])], events[uuid.UUID(r2["file"]["id"])]
    assert e1.experiment_tag == "local_folder" and e1.accepted is True and e1.decided_at is not None
    assert (e2.suggested_course_id, e2.suggested_week, e2.final_course_id, e2.accepted) == (dm.id, 2, ml.id, False)


def test_approved_place_is_checked(api: TestClient, session: Session, user: User, courses: dict[str, Course]) -> None:  # noqa: F811
    other = Course(user_id=uuid.uuid4(), source=courses["dm"].source, external_id="x", name="남의 과목")
    session.add(User(id=other.user_id, display_name="남", email="other@example.com"))
    session.flush()
    session.add(other)
    session.commit()

    def send(place: dict | str, course_id: str | None = None) -> int:
        data: dict = {"modified_at": [str(ms(2026, 9, 16))], "placement": [place if isinstance(place, str) else json.dumps(place)]}
        if course_id:
            data["course_id"] = course_id
        return api.post("/api/files", files=[("files", ("a.txt", b"a", "text/plain"))], data=data).status_code

    assert send({"course_id": str(other.id)}) == 400  # 남의 과목
    assert send({"course_id": str(courses["dm"].id), "week_no": 99}) == 400  # 주차 범위 밖
    assert send("{not json") == 400
    assert send({"course_id": str(courses["dm"].id)}, course_id=str(courses["dm"].id)) == 400  # 과목 카드와 함께 못 씀


def test_blob_register_carries_the_approved_place(
    api: TestClient, session: Session, user: User, courses: dict[str, Course], blob: dict[str, bytes]  # noqa: F811
) -> None:
    path = f"u/{user.id}/notes-AbC123.txt"
    blob[path] = "아무 내용".encode()
    place = {"course_id": str(courses["cg"].id), "week_no": 5, "suggested_course_id": None, "suggested_week": None}
    res = api.post("/api/files/register", json={"items": [{
        "pathname": path, "filename": "notes.txt", "content_type": "text/plain", "modified_at": ms(2026, 9, 16),
        "relative_path": "그래픽스/notes.txt", "placement": place}]})
    assert res.status_code == 201, res.text
    [r] = res.json()["results"]
    assert (r["file"]["course_id"], r["file"]["week_no"]) == (str(courses["cg"].id), 5)
    event = session.scalars(sa.select(ClassificationEvent)).one()
    # 후보 화면이 '분류 안 됨'이었던 것을 사용자가 과목을 정해 올림 = 수정으로 셈
    assert event.suggested_course_id is None and event.final_course_id == courses["cg"].id and event.accepted is False


# ---------- 11/16 검토에서 찾은 것 ----------


def test_merged_old_versions_count_as_already_there(api: TestClient, session: Session, courses: dict[str, Course]) -> None:  # noqa: F811
    """정리함에서 합친 옛 판(superseded)도 '이미 있음'이고, 지금 판을 가리킨다."""
    old, new = upload(api, [("v1.txt", "첫 판".encode()), ("v2.txt", "둘째 판".encode())], [ms(2026, 9, 16)] * 2)
    f_old = session.get(File, uuid.UUID(old["file"]["id"]))
    assert f_old is not None
    f_old.superseded_by_id = uuid.UUID(new["file"]["id"])
    session.commit()
    res = api.post("/api/local/preview", json={"items": [item("a", "v1 복사.txt", "첫 판".encode())]}).json()
    [r] = res["items"]
    assert r["status"] == "same" and r["existing"]["file_id"] == new["file"]["id"]


def test_odd_modified_time_is_ignored_not_500(api: TestClient) -> None:  # noqa: F811
    for when in (-1, 10**18):
        x = item("a", "a.txt", b"a")
        x["modified_at"] = when
        assert api.post("/api/local/preview", json={"items": [x]}).status_code == 200
    res = api.post("/api/files", files=[("files", ("a.txt", b"a", "text/plain"))], data={"modified_at": [str(10**18)]})
    assert res.status_code == 201


def test_same_name_as_an_eclass_submission_is_not_called_a_new_version(
    api: TestClient, session: Session, user: User  # noqa: F811
) -> None:
    session.add(File(user_id=user.id, origin=FileOrigin.LMS_SUBMISSION, source=Source.CANVAS, external_id="att-1",
                     filename="보고서.pdf", size_bytes=10))
    session.commit()
    [r] = api.post("/api/local/preview", json={"items": [item("a", "보고서.pdf", b"pdf")]}).json()["items"]
    assert r["status"] == "new" and r["existing"] is None


def test_current_copy_wins_over_old_versions_and_cycles_end(
    api: TestClient, session: Session, courses: dict[str, Course]  # noqa: F811
) -> None:
    a, b = upload(api, [("a.txt", "같은 글".encode()), ("b.txt", "같은 글".encode())], [ms(2026, 9, 16)] * 2)
    fa, fb = session.get(File, uuid.UUID(a["file"]["id"])), session.get(File, uuid.UUID(b["file"]["id"]))
    assert fa is not None and fb is not None
    fa.superseded_by_id = fb.id  # a는 옛 판, b가 지금 판(같은 지문)
    session.commit()
    [r] = api.post("/api/local/preview", json={"items": [item("x", "x.txt", "같은 글".encode())]}).json()["items"]
    assert r["status"] == "same" and r["existing"]["file_id"] == str(fb.id)
    fb.superseded_by_id = fa.id  # 잘못된 고리가 생겨도 멈추지 않는다
    session.commit()
    [r] = api.post("/api/local/preview", json={"items": [item("x", "x.txt", "같은 글".encode())]}).json()["items"]
    assert r["status"] == "same"


def test_blob_register_ignores_odd_modified_time(
    api: TestClient, user: User, courses: dict[str, Course], blob: dict[str, bytes]  # noqa: F811
) -> None:
    for i, when in enumerate((-1, 10**18)):
        path = f"u/{user.id}/odd{i}-AbC123.txt"
        blob[path] = f"내용 {i}".encode()
        res = api.post("/api/files/register", json={"items": [{"pathname": path, "filename": f"odd{i}.txt",
                                                                "modified_at": when, "relative_path": ""}]})
        assert res.status_code == 201, res.text
