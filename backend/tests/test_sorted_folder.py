"""이미 정리된 폴더 올리기(11/28 팀 회의 결정). 합성 데이터만.

- 짝 맞추기 규칙(app/domain/services/folder_match.py): 이름 정규화, 학기 폴더 건너뛰기와 학기로 가르기, 담는 폴더, 주차 폴더, 짝 없음
- 올리기(assigned): 두 경로(/api/files, /api/files/register) 모두 그 자리에 넣고, 남의 과목이면 거절
- 지표: 사용자가 정한 자리라 classification_events를 만들지 않아 자동 분류 수정률(M2)에 섞이지 않는다
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api import files as files_api
from app.domain.models import (
    ClassificationEvent,
    Course,
    EventLog,
    File,
    Project,
    ProjectKind,
    ProjectStatus,
    Season,
    Source,
    User,
)
from app.domain.services.folder_match import (
    AMBIGUOUS,
    MATCHED,
    NONE,
    CourseRef,
    exact_key,
    load_course_refs,
    loose_key,
    match_folders,
    term_of_folder,
)
from app.domain.services.service_metrics import classification_metric
from app.domain.services.uploads import SORTED_FOLDER_EVENT
from tests.test_api_blob import blob  # noqa: F401  (픽스처 재사용)
from tests.test_api_files import api, courses, ms  # noqa: F401  (픽스처 재사용)

FALL_2026 = (2026, Season.FALL)


def ref(name: str, term: tuple[int, Season] | None = FALL_2026, project: bool = False) -> CourseRef:
    year, season = term if term else (None, None)
    term_name = f"{year}년 {'2' if season == Season.FALL else '1'}학기" if term else None
    return CourseRef(uuid.uuid4(), name, project, term_name, year, season)


def plan_of(folders: list[str], refs: list[CourseRef]) -> tuple[dict[str, object], dict[str, tuple[str, int | None]]]:
    plan = match_folders(folders, refs)
    groups = {g.key: g for g in plan.groups}
    places = {f.path: (f.group, f.week_no) for f in plan.folders}
    return groups, places  # type: ignore[return-value]


# ---------- 이름 정규화 ----------


def test_names_are_normalized_for_matching() -> None:
    # (가) 같은 이름: 분반·공백·괄호·기호·대소문자·전각
    assert exact_key("자료구조 01분반") == exact_key("자료 구조") == exact_key("자료구조(01분반)") == "자료구조"
    assert exact_key("Data Structures (02분반)") == exact_key("data_structures") == "datastructures"
    assert exact_key("ＯＳ　실습") == "os실습"
    # (가)는 괄호 안 글자를 남긴다: 캡스톤디자인(1)과 (2)는 다른 과목
    assert exact_key("캡스톤디자인(1)") != exact_key("캡스톤디자인(2)")
    # (나) 느슨한 이름: 괄호 안, 앞 순번, 학기·주차 표기까지 뺀다
    assert loose_key("01_운영체제[2026-2]") == loose_key("1. 운영체제") == loose_key("2026-2 운영체제") == "운영체제"
    assert loose_key("캡스톤디자인(1)") == "캡스톤디자인"
    assert loose_key("자료구조 3주차") == "자료구조"
    assert loose_key("3D프린팅") == "3d프린팅"  # 숫자로 시작하는 과목 이름은 순번으로 보지 않는다


@pytest.mark.parametrize(
    ("name", "year", "season"),
    [
        ("2026-2학기", 2026, Season.FALL),
        ("2026년 2학기", 2026, Season.FALL),
        ("[2026-1]", 2026, Season.SPRING),
        ("26-2", 2026, Season.FALL),
        ("2026_2", 2026, Season.FALL),
        ("2026 fall", 2026, Season.FALL),
        ("Spring 2025", 2025, Season.SPRING),
        ("2025 여름계절학기", 2025, Season.SUMMER),
        ("2026", 2026, None),
        ("3-2", None, None),
        ("3학년 2학기", None, None),
        ("2학기", None, Season.FALL),
    ],
)
def test_term_folders_are_recognized(name: str, year: int | None, season: Season | None) -> None:
    hint = term_of_folder(name)
    assert hint is not None, name
    assert (hint.year, hint.season) == (year, season)


@pytest.mark.parametrize("name", ["자료구조", "3주차", "week3", "301", "과제", "2026 캡스톤", "운영체제 2학기 정리"])
def test_other_folders_are_not_term_folders(name: str) -> None:
    assert term_of_folder(name) is None


# ---------- 짝 맞추기 ----------


def test_term_folder_is_skipped_and_course_below_matches_with_week() -> None:
    ds, os_ = ref("자료구조 01분반"), ref("운영체제 02분반")
    groups, places = plan_of(
        ["2026-2학기/자료구조/3주차", "2026-2학기/자료구조", "2026-2학기/운영체제/과제1", "2026-2학기/운영체제/week 05/실습"],
        [ds, os_],
    )
    g = groups["2026-2학기/자료구조"]
    assert g.status == MATCHED and g.course == ds and g.term_hint == "2026-2학기"  # type: ignore[attr-defined]
    assert "학기 폴더(2026-2학기)와 학기가 같음" in g.reason  # type: ignore[attr-defined]
    assert places["2026-2학기/자료구조/3주차"] == ("2026-2학기/자료구조", 3)
    assert places["2026-2학기/자료구조"] == ("2026-2학기/자료구조", None)
    assert places["2026-2학기/운영체제/과제1"] == ("2026-2학기/운영체제", None)
    assert places["2026-2학기/운영체제/week 05/실습"] == ("2026-2학기/운영체제", 5)  # 가까운 폴더부터 주차
    assert groups["2026-2학기/운영체제"].course == os_  # type: ignore[attr-defined]


def test_loose_names_and_week_in_folder_name() -> None:
    os_, cap = ref("운영체제"), ref("캡스톤디자인(1) 07분반")
    groups, places = plan_of(["01_운영체제[2026-2]", "캡스톤디자인", "운영체제 3주차"], [os_, cap])
    assert groups["01_운영체제[2026-2]"].course == os_  # type: ignore[attr-defined]
    assert "괄호·분반·순번·학기 표기를 빼면" in groups["01_운영체제[2026-2]"].reason  # type: ignore[attr-defined]
    assert groups["캡스톤디자인"].course == cap  # type: ignore[attr-defined]
    assert groups["운영체제 3주차"].course == os_ and places["운영체제 3주차"] == ("운영체제 3주차", 3)  # type: ignore[attr-defined]


def test_week_ranges_are_skipped_like_the_classifier() -> None:
    ds = ref("자료구조")
    _, places = plan_of(["자료구조/1~7주차/3주차", "자료구조/1~7주차", "자료구조/제2주", "자료구조/W04"], [ds])
    assert places["자료구조/1~7주차/3주차"][1] == 3
    assert places["자료구조/1~7주차"][1] is None
    assert places["자료구조/제2주"][1] == 2 and places["자료구조/W04"][1] == 4


def test_same_name_courses_are_split_by_term_folder_or_left_for_the_user() -> None:
    old, new = ref("자료구조", (2025, Season.FALL)), ref("자료구조", FALL_2026)
    groups, _ = plan_of(["2026-2학기/자료구조", "2025년 2학기/자료구조", "자료구조", "2024-1/자료구조"], [old, new])
    assert groups["2026-2학기/자료구조"].course == new  # type: ignore[attr-defined]
    assert groups["2025년 2학기/자료구조"].course == old  # type: ignore[attr-defined]
    plain = groups["자료구조"]
    assert plain.status == AMBIGUOUS and plain.course is None and set(plain.candidates) == {old, new}  # type: ignore[attr-defined]
    other = groups["2024-1/자료구조"]  # 학기 폴더와 과목 학기가 다르면 짝짓지 않고 후보로만
    assert other.status == NONE and other.course is None and set(other.candidates) == {old, new}  # type: ignore[attr-defined]
    assert "학기가 다릅니다" in other.reason  # type: ignore[attr-defined]


def test_two_courses_with_the_same_loose_name_are_ambiguous() -> None:
    one, two = ref("캡스톤디자인(1)"), ref("캡스톤디자인(2)")
    groups, _ = plan_of(["캡스톤디자인", "캡스톤디자인(2)"], [one, two])
    assert groups["캡스톤디자인"].status == AMBIGUOUS  # type: ignore[attr-defined]
    assert groups["캡스톤디자인(2)"].course == two  # (가)에서 하나만 맞으면 그 과목  # type: ignore[attr-defined]


def test_unmatched_folders_stay_unmatched_with_candidates() -> None:
    ds, eng = ref("자료구조"), ref("영어")
    groups, places = plan_of(["고급자료구조/1주차", "영어회화", "잡동사니"], [ds, eng])
    adv = groups["고급자료구조"]
    assert adv.status == NONE and adv.course is None and ds in adv.candidates  # type: ignore[attr-defined]
    assert places["고급자료구조/1주차"] == ("고급자료구조", 1)  # 짝이 없어도 주차는 읽어 둔다(사용자가 과목을 고르면 씀)
    assert groups["영어회화"].status == NONE and groups["영어회화"].course is None  # type: ignore[attr-defined]
    assert groups["잡동사니"].status == NONE and groups["잡동사니"].candidates == []  # type: ignore[attr-defined]


def test_container_folder_is_skipped_when_courses_are_below() -> None:
    ds, os_ = ref("자료구조"), ref("운영체제")
    groups, places = plan_of(["내 자료/자료구조/1주차", "내 자료/운영체제", "내 자료/잡동사니", "내 자료"], [ds, os_])
    assert set(groups) == {"내 자료/자료구조", "내 자료/운영체제", "내 자료/잡동사니", "내 자료"}
    assert groups["내 자료/자료구조"].course == ds and groups["내 자료/운영체제"].course == os_  # type: ignore[attr-defined]
    assert groups["내 자료/잡동사니"].status == NONE  # type: ignore[attr-defined]
    assert groups["내 자료"].status == NONE and places["내 자료"] == ("내 자료", None)  # type: ignore[attr-defined]
    assert places["내 자료/자료구조/1주차"] == ("내 자료/자료구조", 1)


def test_single_unknown_course_folder_is_one_group() -> None:
    # 이름이 과목과 다른 과목 폴더 하나를 놓음: 아래에 짝이 없으면 맨 위 폴더 하나가 과목 폴더
    groups, places = plan_of(["OS수업/1주차", "OS수업/과제", "OS수업"], [ref("운영체제")])
    assert list(groups) == ["OS수업"] and groups["OS수업"].status == NONE  # type: ignore[attr-defined]
    assert places["OS수업/1주차"] == ("OS수업", 1) and places["OS수업/과제"] == ("OS수업", None)


def test_loose_files_and_dropping_several_folders() -> None:
    ds = ref("자료구조")
    groups, places = plan_of(["", "자료구조/1주차", "기타"], [ds])
    assert groups[""].status == NONE and "들지 않은" in groups[""].reason  # type: ignore[attr-defined]
    assert groups["자료구조"].course == ds and groups["기타"].status == NONE  # type: ignore[attr-defined]
    assert places[""] == ("", None)


def test_project_courses_match_and_unsafe_names_are_cleaned() -> None:
    proj = ref("다모아 캡스톤", None, project=True)
    groups, places = plan_of(["2026-2학기/다모아 캡스톤/회의록", "../다모아 캡스톤/./x\x01"], [proj])
    assert groups["2026-2학기/다모아 캡스톤"].course == proj  # 프로젝트는 학기를 몰라도 짝지음  # type: ignore[attr-defined]
    assert places["../다모아 캡스톤/./x\x01"][0] == "다모아 캡스톤"  # 받은 경로는 그대로 돌려주고, 이름은 정리해서 본다


# ---------- 과목 목록과 API ----------


def _other_user_course(session: Session) -> Course:
    other = User(display_name="다른학생", email="other@example.com", password_hash="x")
    session.add(other)
    session.flush()
    c = Course(user_id=other.id, source=Source.CANVAS, external_id="o1", name="자료구조", course_code="x", lms_state="available")
    session.add(c)
    session.commit()
    return c


def test_course_refs_are_my_courses_and_live_projects(session: Session, user: User, courses: dict[str, Course]) -> None:  # noqa: F811
    _other_user_course(session)
    live = Project(user_id=user.id, kind=ProjectKind.TEAM_PROJECT, title="다모아 캡스톤", template_key="team_project_v1")
    old = Project(user_id=user.id, kind=ProjectKind.TEAM_PROJECT, title="옛 프로젝트", template_key="team_project_v1",
                  status=ProjectStatus.ARCHIVED)
    session.add_all([live, old])
    session.commit()
    refs = load_course_refs(session, user.id)
    names = {r.name: r for r in refs}
    assert set(names) == {"이산수학 01분반", "머신러닝프로젝트 01분반", "컴퓨터그래픽스 01분반", "다모아 캡스톤"}
    assert names["이산수학 01분반"].term_year == 2026 and names["이산수학 01분반"].term_season == Season.FALL
    assert names["다모아 캡스톤"].is_project and names["다모아 캡스톤"].id == live.course_id


def test_folder_match_api(api: TestClient, courses: dict[str, Course]) -> None:  # noqa: F811
    res = api.post("/api/files/folder-match", json={"folders": ["2026-2학기/이산수학/3주차", "2026-2학기/낯선과목", ""]})
    assert res.status_code == 200, res.text
    body = res.json()
    groups = {g["key"]: g for g in body["groups"]}
    dm = groups["2026-2학기/이산수학"]
    assert dm["status"] == "matched" and dm["course"]["id"] == str(courses["dm"].id) and dm["course"]["kind"] == "lecture"
    assert dm["course"]["term_name"] == "2026년 2학기" and dm["term_hint"] == "2026-2학기"
    assert groups["2026-2학기/낯선과목"]["status"] == "none" and groups["2026-2학기/낯선과목"]["course"] is None
    folders = {f["path"]: f for f in body["folders"]}
    assert folders["2026-2학기/이산수학/3주차"]["group"] == "2026-2학기/이산수학" and folders["2026-2학기/이산수학/3주차"]["week_no"] == 3
    assert folders[""]["group"] == ""
    too_many = api.post("/api/files/folder-match", json={"folders": ["a"] * 1001})
    assert too_many.status_code == 422


# ---------- 올리기(assigned)와 지표 ----------


def _direct(api: TestClient, files: list[tuple[str, bytes, str, dict | None]], **extra: str) -> object:
    data: dict[str, list[str] | str] = {
        "modified_at": [str(ms(2026, 9, 16))] * len(files),
        "relative_path": [p for _, _, p, _ in files],
        "assigned": [json.dumps(a) if a is not None else "" for _, _, _, a in files],
    }
    data.update(extra)
    return api.post("/api/files", files=[("files", (n, d, "text/plain")) for n, d, _, _ in files], data=data)


def test_direct_upload_puts_files_where_the_user_said_without_classification_records(
    api: TestClient, session: Session, user: User, courses: dict[str, Course]  # noqa: F811
) -> None:
    dm, cg = str(courses["dm"].id), str(courses["cg"].id)
    res = _direct(api, [
        # 내용은 머신러닝인데 사용자가 이산수학 3주차로 정했으면 그대로 넣는다(분류하지 않음)
        ("필기.txt", "신경망 손실함수 데이터셋".encode(), "정리/이산수학/3주차/필기.txt", {"course_id": dm, "week_no": 3}),
        ("과제.txt", "셰이더".encode(), "정리/그래픽스/과제.txt", {"course_id": cg, "week_no": None}),
        ("메모.txt", "아무거나".encode(), "정리/잡동사니/메모.txt", {"course_id": None}),
    ])
    assert res.status_code == 201, res.text  # type: ignore[attr-defined]
    r1, r2, r3 = res.json()["results"]  # type: ignore[attr-defined]
    assert (r1["file"]["course_id"], r1["file"]["week_no"]) == (dm, 3)
    assert r1["suggestion"]["reasons"][0].endswith("직접 놓았습니다") and r1["suggestion"]["ranking"] == []
    # 주차를 주지 않으면 과목 카드처럼 이름·날짜로 찾는다(9/16은 2026년 2학기 3주차)
    assert r2["file"]["course_id"] == cg and r2["file"]["week_no"] == 3
    assert r3["file"]["course_id"] is None and r3["file"]["week_no"] is None
    # 사용자가 정한 자리: 분류 기록이 없고, 자동 분류 수정률에 들어가지 않는다
    assert session.scalar(sa.select(sa.func.count()).select_from(ClassificationEvent)) == 0
    metric = api.get("/api/metrics/classification").json()
    assert metric["total"] == 0 and metric["correction_rate"] is None
    # 분류 안 됨으로 넣은 파일은 '분류 안 된 파일'에 보이고, 나중에 과목을 넣어도 수정으로 세지 않는다
    inbox = api.get("/api/files", params={"unclassified": True}).json()
    assert [f["id"] for f in inbox] == [r3["file"]["id"]]
    moved = api.patch(f"/api/files/{r3['file']['id']}", json={"course_id": dm, "week_no": 2})
    assert moved.status_code == 200 and moved.json()["week_no"] == 2
    assert api.get("/api/metrics/classification").json()["total"] == 0
    # 쓰임은 수만 남는다(이름 없음)
    log = session.scalars(sa.select(EventLog).where(EventLog.name == SORTED_FOLDER_EVENT)).one()
    assert log.user_id == user.id and log.props == {"files": 3, "courses": 2, "unsorted": 1, "with_week": 1}


def test_assigned_upload_rejects_other_users_course_and_mixed_requests(
    api: TestClient, session: Session, courses: dict[str, Course]  # noqa: F811
) -> None:
    theirs = _other_user_course(session)
    dm = str(courses["dm"].id)
    res = _direct(api, [("a.txt", b"x", "a.txt", {"course_id": str(theirs.id)})])
    assert res.status_code == 400 and "고른 과목이 없습니다" in res.json()["detail"]["message"]  # type: ignore[attr-defined]
    mixed = _direct(api, [("a.txt", b"x", "a.txt", {"course_id": dm}), ("b.txt", b"y", "b.txt", None)])
    assert mixed.status_code == 400 and "따로" in mixed.json()["detail"]["message"]  # type: ignore[attr-defined]
    with_card = _direct(api, [("a.txt", b"x", "a.txt", {"course_id": dm})], course_id=dm)
    assert with_card.status_code == 400  # type: ignore[attr-defined]
    week_only = _direct(api, [("a.txt", b"x", "a.txt", {"course_id": None, "week_no": 3})])
    assert week_only.status_code == 400  # type: ignore[attr-defined]
    bad_week = _direct(api, [("a.txt", b"x", "a.txt", {"course_id": dm, "week_no": 99})])
    assert bad_week.status_code == 400  # type: ignore[attr-defined]
    broken = api.post("/api/files", files=[("files", ("a.txt", b"x", "text/plain"))], data={"assigned": ["{"]})
    assert broken.status_code == 400
    assert session.scalar(sa.select(sa.func.count()).select_from(File)) == 0


def test_project_course_drops_week(api: TestClient, session: Session, user: User, courses: dict[str, Course]) -> None:  # noqa: F811
    project = Project(user_id=user.id, kind=ProjectKind.TEAM_PROJECT, title="다모아", template_key="team_project_v1")
    session.add(project)
    session.commit()
    res = _direct(api, [("회의록.txt", b"x", "dm/3주차/회의록.txt", {"course_id": str(project.course_id), "week_no": 3})])
    assert res.status_code == 201, res.text  # type: ignore[attr-defined]
    [r] = res.json()["results"]  # type: ignore[attr-defined]
    assert r["file"]["course_id"] == str(project.course_id) and r["file"]["week_no"] is None


def test_blob_register_with_assigned_checks_ownership_and_drops_rejected_blobs(
    api: TestClient, session: Session, user: User, courses: dict[str, Course], blob: dict[str, bytes],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deleted: list[str] = []
    monkeypatch.setattr(files_api, "delete_blob", lambda paths: deleted.extend(paths))
    mine = f"u/{user.id}/{uuid.uuid4().hex}/필기.txt"
    blob[mine] = "아무 내용".encode()
    item = {"pathname": mine, "filename": "필기.txt", "modified_at": ms(2026, 9, 16), "relative_path": "이산수학/2주차/필기.txt",
            "assigned": {"course_id": str(courses["dm"].id), "week_no": 2}}
    res = api.post("/api/files/register", json={"items": [item]})
    assert res.status_code == 201, res.text
    [r] = res.json()["results"]
    assert (r["file"]["course_id"], r["file"]["week_no"]) == (str(courses["dm"].id), 2)
    assert session.scalar(sa.select(sa.func.count()).select_from(ClassificationEvent)) == 0

    theirs = _other_user_course(session)
    other = f"u/{user.id}/{uuid.uuid4().hex}/b.txt"
    blob[other] = b"y"
    bad = {**item, "pathname": other, "filename": "b.txt", "assigned": {"course_id": str(theirs.id)}}
    res = api.post("/api/files/register", json={"items": [bad]})
    assert res.status_code == 400 and "고른 과목이 없습니다" in res.json()["detail"]["message"]
    assert deleted == [other]  # 거절한 등록의 실물은 지운다(이미 등록한 실물은 건드리지 않음)


def test_sorted_uploads_do_not_blur_the_service_classification_metric(
    api: TestClient, session: Session, courses: dict[str, Course]  # noqa: F811
) -> None:
    # 자동 분류 한 개(고침) + 정리된 폴더 두 개
    auto = api.post("/api/files", files=[("files", ("그래픽스 과제.txt", "셰이더와 래스터화".encode(), "text/plain"))],
                    data={"modified_at": [str(ms(2026, 10, 5))]})
    assert auto.status_code == 201
    auto_id = auto.json()["results"][0]["file"]["id"]
    api.patch(f"/api/files/{auto_id}", json={"course_id": str(courses["ml"].id), "week_no": 6})
    res = _direct(api, [
        ("a.txt", b"a", "dm/a.txt", {"course_id": str(courses["dm"].id)}),
        ("b.txt", b"b", "dm/b.txt", {"course_id": str(courses["dm"].id), "week_no": 4}),
    ])
    assert res.status_code == 201  # type: ignore[attr-defined]
    now = datetime.now(UTC)
    metric = classification_metric(session, now - timedelta(days=1), now + timedelta(days=1))
    assert (metric.total.files, metric.total.corrected, metric.total.correction_rate) == (1, 1, 1.0)
    assert metric.rows == 1
    assert [w.way for w in metric.ways] == ["upload", "local_folder"]  # 정리된 폴더는 따로 '방식'도 만들지 않는다
    assert api.get("/api/metrics/classification").json()["total"] == 1


def test_folder_matches_a_collection(api: TestClient, courses: dict[str, Course]) -> None:  # noqa: F811
    """11/29 모음도 짝 대상이다(학기가 없고 주차를 넣지 않음)."""
    cid = api.post("/api/collections", json={"name": "정보처리기사", "type": "EXAM"}).json()["id"]
    res = api.post("/api/files/folder-match", json={"folders": ["정리/정보처리기사/3주차"]})
    assert res.status_code == 200, res.text
    assert cid in res.text


def test_reason_particle_follows_final_consonant() -> None:
    """11/29 '과(와)' 대신 받침에 맞는 조사."""
    from app.domain.services.folder_match import _with

    assert _with("데이터베이스시스템") == "과" and _with("정보처리기사") == "와" and _with("Data") == "와" and _with("OS") == "과"
