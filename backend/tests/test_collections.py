"""11/29 모음(courses.kind=COLLECTION, collection_type). 합성 데이터만.

- 만들기·이름 겹침·종류 바꾸기·지우기(파일은 '분류 안 됨'으로 돌아감), 남의 모음은 404
- 과목 목록(/api/terms collections), 과목 화면(주차 없이 자료 목록), 학기 타임라인·학점 표시에 섞이지 않는지
- 분류: 후보에 들어가는지, 주차를 정하지 않는지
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

from app.api.collections import MAX_COLLECTIONS
from app.api.deps import get_storage_dir
from app.domain.classify import load_candidates
from app.domain.models import CollectionType, Course, CourseKind, File, Source, User
from app.main import app as fastapi_app


@pytest.fixture
def api(client: TestClient, tmp_path: Path) -> Iterator[TestClient]:
    fastapi_app.dependency_overrides[get_storage_dir] = lambda: tmp_path
    yield client


def _upload(api: TestClient, name: str, text: str, **data: str) -> dict:
    res = api.post("/api/files", files=[("files", (name, text.encode(), "text/plain"))], data=data)
    assert res.status_code == 201, res.text
    return res.json()["results"][0]["file"]


def test_create_list_rename_and_type(api: TestClient, session: Session, user: User) -> None:
    a = api.post("/api/collections", json={"name": "  정보처리기사  ", "type": "EXAM"})
    assert a.status_code == 201, a.text
    assert a.json()["name"] == "정보처리기사" and a.json()["type_label"] == "자격증·시험"
    b = api.post("/api/collections", json={"name": "읽을거리"})  # 종류를 고르지 않으면 기타(자유 모음)
    assert b.json()["type"] == "OTHER" and b.json()["type_label"] == "기타"
    api.post("/api/collections", json={"name": "알고리즘 스터디", "type": "STUDY"})

    dup = api.post("/api/collections", json={"name": "정보처리기사", "type": "STUDY"})
    assert dup.status_code == 400 and "같은 이름" in dup.json()["detail"]["message"]

    terms = api.get("/api/terms").json()
    # 종류 순(개인 공부 → 자격증·시험 → … → 기타), 수업 과목·프로젝트에는 섞이지 않음
    assert [c["name"] for c in terms["collections"]] == ["알고리즘 스터디", "정보처리기사", "읽을거리"]
    assert terms["course_count"] == 0 and terms["projects"] == []

    renamed = api.patch(f"/api/collections/{b.json()['id']}", json={"name": "동아리 자료", "type": "CLUB"})
    assert renamed.status_code == 200 and renamed.json()["type"] == "CLUB"
    same = api.patch(f"/api/collections/{b.json()['id']}", json={"name": "알고리즘 스터디"})
    assert same.status_code == 400
    course = session.get(Course, uuid.UUID(b.json()["id"]))
    assert course is not None and course.kind == CourseKind.COLLECTION and course.collection_type == CollectionType.CLUB
    assert course.source == Source.MANUAL and course.term_id is None and course.project_scope is None


def test_files_in_collection_have_no_week_and_show_on_its_page(api: TestClient, session: Session, user: User) -> None:
    cid = api.post("/api/collections", json={"name": "토익", "type": "EXAM"}).json()["id"]
    f = _upload(api, "3주차 단어.txt", "vocabulary list", course_id=cid, week_no="3")
    assert f["course_id"] == cid and f["week_no"] is None
    moved = api.patch(f"/api/files/{f['id']}", json={"course_id": cid, "week_no": 5})
    assert moved.status_code == 200 and moved.json()["week_no"] is None

    detail = api.get(f"/api/courses/{cid}").json()
    assert detail["kind"] == "COLLECTION" and detail["collection_type"] == "EXAM"
    assert detail["collection_type_label"] == "자격증·시험" and detail["project_id"] is None
    assert detail["weeks"] == [] and [x["id"] for x in detail["unweeked_files"]] == [f["id"]]
    assert detail["restricted"] is False and detail["details_synced"] is True
    assert api.get("/api/terms").json()["collections"][0]["file_count"] == 1

    # 학기 타임라인과 학점 표시에는 들어가지 않는다
    assert api.get("/api/timeline").json()["course_count"] == 0
    credit = api.patch(f"/api/courses/{cid}/credit", json={"is_credit": True})
    assert credit.status_code == 400 and "모음" in credit.json()["detail"]["message"]


def test_delete_keeps_files_as_unclassified(api: TestClient, session: Session, user: User) -> None:
    cid = api.post("/api/collections", json={"name": "취업 서류", "type": "CAREER"}).json()["id"]
    f = _upload(api, "자기소개서.txt", "지원 동기", course_id=cid)
    assert api.delete(f"/api/collections/{cid}").status_code == 204
    session.expire_all()
    assert session.get(Course, uuid.UUID(cid)) is None
    row = session.get(File, uuid.UUID(f["id"]))
    assert row is not None and row.course_id is None
    assert api.delete(f"/api/collections/{cid}").status_code == 404


def test_other_users_collection_is_not_found(api: TestClient, session: Session, user: User) -> None:
    other = User(display_name="다른 사람", email="other@example.com")
    session.add(other)
    session.flush()
    theirs = Course(user_id=other.id, source=Source.MANUAL, kind=CourseKind.COLLECTION,
                    collection_type=CollectionType.STUDY, name="남의 모음")
    session.add(theirs)
    session.commit()
    assert api.patch(f"/api/collections/{theirs.id}", json={"name": "가로채기"}).status_code == 404
    assert api.delete(f"/api/collections/{theirs.id}").status_code == 404
    assert api.get("/api/terms").json()["collections"] == []
    # 프로젝트 과목이나 수업 과목 id로 모음 API를 부르면 404
    p = api.post("/api/projects", json={"title": "팀 프로젝트"}).json()
    assert api.delete(f"/api/collections/{p['course_id']}").status_code == 404


def test_collection_limit(api: TestClient, session: Session, user: User) -> None:
    for i in range(MAX_COLLECTIONS):
        session.add(Course(user_id=user.id, source=Source.MANUAL, kind=CourseKind.COLLECTION,
                           collection_type=CollectionType.OTHER, name=f"모음 {i}"))
    session.commit()
    res = api.post("/api/collections", json={"name": "하나 더"})
    assert res.status_code == 400 and str(MAX_COLLECTIONS) in res.json()["detail"]["message"]


def test_collection_is_a_classification_candidate(api: TestClient, session: Session, user: User) -> None:
    cid = api.post("/api/collections", json={"name": "정보처리기사", "type": "EXAM"}).json()["id"]
    _upload(api, "기출 정리.txt", "정보처리기사 필기 기출 소프트웨어 설계 데이터베이스 구축", course_id=cid)
    candidates, _ = load_candidates(session, user.id, datetime(2026, 10, 1, tzinfo=UTC))
    [c] = [c for c in candidates if str(c.id) == cid]
    assert c.term_name == "모음" and c.is_project and c.term_start is None
    assert "데이터베이스" in c.profile_text

    # 이름이 같은 파일을 놓으면 모음으로 제안되고 주차는 정하지 않는다
    f = _upload(api, "정보처리기사 실기 요약.txt", "정보처리기사 실기 데이터베이스 설계 정리")
    assert f["course_id"] == cid and f["week_no"] is None
    count = session.scalar(sa.select(sa.func.count()).select_from(File).where(File.course_id == uuid.UUID(cid)))
    assert count == 2


def test_collection_text_export(api: TestClient, session: Session, user: User) -> None:
    """11/29 외부 AI용 내보내기를 모음에서도: 주차 없이 늘어놓고 머리에 모음 종류를 적는다."""
    cid = api.post("/api/collections", json={"name": "정보처리기사", "type": "EXAM"}).json()["id"]
    _upload(api, "3주차 요약.txt", "데이터베이스 정규화 요약", course_id=cid, week_no="3")
    res = api.post(f"/api/courses/{cid}/text-export", json={})
    assert res.status_code == 200, res.text
    md = res.json()["markdown"]
    assert "모음, 자격증·시험" in md and "없음(모음)" in md and "데이터베이스 정규화 요약" in md
    assert "주차 없음" not in md and "3주차 (" not in md
