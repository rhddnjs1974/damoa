"""모음. 11/29 courses.kind=COLLECTION으로 만들었고, 12/8부터는 포트폴리오에 넣지 않는 프로젝트다
(최재원 선택 '모음을 프로젝트로 옮김', 마이그레이션 b7c8d9e0f1a2). 합성 데이터만.

- 모음 API로 만들면 프로젝트(종류는 모음 종류를 옮긴 것, in_portfolio=false)가 생긴다. 이름·종류 바꾸기, 지우기(파일은 '분류 안 됨')
- 과목 목록에서는 프로젝트 묶음에 보이고, 과목 화면은 주차 없이 자료 목록. 학기 타임라인·학점 표시에 섞이지 않는다
- 분류 후보에 들어가고 주차를 정하지 않는다
- 마이그레이션: 예전 모음 행과 '모음에도 넣은 파일'이 프로젝트와 프로젝트 연결로 옮겨진다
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
from app.domain.models import CollectionType, Course, CourseKind, File, Project, ProjectFile, ProjectKind, Source, User
from app.domain.services.portfolio import collection_project
from app.main import app as fastapi_app

BACKEND_DIR = Path(__file__).resolve().parents[1]


@pytest.fixture
def api(client: TestClient, tmp_path: Path) -> Iterator[TestClient]:
    fastapi_app.dependency_overrides[get_storage_dir] = lambda: tmp_path
    yield client


def _upload(api: TestClient, name: str, text: str, **data: str) -> dict:
    res = api.post("/api/files", files=[("files", (name, text.encode(), "text/plain"))], data=data)
    assert res.status_code == 201, res.text
    return res.json()["results"][0]["file"]


def _project(session: Session, course_id: str) -> Project:
    project = session.scalar(sa.select(Project).where(Project.course_id == uuid.UUID(course_id)))
    assert project is not None
    return project


def test_create_makes_a_project_outside_the_portfolio(api: TestClient, session: Session, user: User) -> None:
    a = api.post("/api/collections", json={"name": "  정보처리기사  ", "type": "EXAM"})
    assert a.status_code == 201, a.text
    assert a.json()["name"] == "정보처리기사" and a.json()["type_label"] == "자격증·시험"
    b = api.post("/api/collections", json={"name": "읽을거리"})  # 종류를 고르지 않으면 기타
    assert b.json()["type"] == "OTHER" and b.json()["type_label"] == "기타"
    api.post("/api/collections", json={"name": "동아리 자료", "type": "ACTIVITY"})

    terms = api.get("/api/terms").json()
    assert terms["collections"] == [] and terms["course_count"] == 0
    by_name = {p["name"]: p for p in terms["projects"]}
    assert by_name["정보처리기사"]["kind"] == "EXAM" and by_name["정보처리기사"]["kind_label"] == "자격증·시험"
    assert by_name["동아리 자료"]["kind"] == "EXTRACURRICULAR"  # 대외활동 모음은 원래 있던 프로젝트 종류로
    assert all(p["in_portfolio"] is False and p["scope"] == "EXTERNAL" for p in terms["projects"])

    renamed = api.patch(f"/api/collections/{b.json()['id']}", json={"name": "공부 자료", "type": "STUDY"})
    assert renamed.status_code == 200 and renamed.json()["type"] == "STUDY", renamed.text
    session.expire_all()
    course = session.get(Course, uuid.UUID(b.json()["id"]))
    project = _project(session, b.json()["id"])
    assert course is not None and course.kind == CourseKind.PROJECT and course.name == "공부 자료"
    assert project.kind == ProjectKind.STUDY and project.title == "공부 자료" and project.template_key == "study_v1"
    assert course.source == Source.MANUAL and course.term_id is None

    # 포트폴리오 탭(체크한 것만)과 프로필 카드 개수에는 들어가지 않는다
    listed = api.get("/api/projects").json()
    assert len(listed) == 3 and all(p["in_portfolio"] is False for p in listed)
    assert api.get("/api/profile-card").json()["counts"]["projects"] == 0


def test_files_have_no_week_and_show_on_its_page(api: TestClient, session: Session, user: User) -> None:
    cid = api.post("/api/collections", json={"name": "토익", "type": "EXAM"}).json()["id"]
    f = _upload(api, "3주차 단어.txt", "vocabulary list", course_id=cid, week_no="3")
    assert f["course_id"] == cid and f["week_no"] is None
    moved = api.patch(f"/api/files/{f['id']}", json={"course_id": cid, "week_no": 5})
    assert moved.status_code == 200 and moved.json()["week_no"] is None

    detail = api.get(f"/api/courses/{cid}").json()
    assert detail["kind"] == "PROJECT" and detail["project_id"] == str(_project(session, cid).id)
    assert detail["weeks"] == [] and [x["id"] for x in detail["unweeked_files"]] == [f["id"]]

    assert api.get("/api/timeline").json()["course_count"] == 0
    credit = api.patch(f"/api/courses/{cid}/credit", json={"is_credit": True})
    assert credit.status_code == 400


def test_link_from_a_course_uses_project_links(api: TestClient, session: Session, user: User) -> None:
    cid = api.post("/api/collections", json={"name": "알고리즘 스터디", "type": "STUDY"}).json()["id"]
    f = _upload(api, "정렬.txt", "퀵 정렬 병합 정렬")
    assert api.post(f"/api/collections/{cid}/files", json={"file_id": f["id"]}).status_code == 204
    assert api.post(f"/api/collections/{cid}/files", json={"file_id": f["id"]}).status_code == 204  # 두 번 넣어도 하나
    project = _project(session, cid)
    links = session.scalars(sa.select(ProjectFile.file_id).where(ProjectFile.project_id == project.id)).all()
    assert [str(x) for x in links] == [f["id"]]
    assert api.delete(f"/api/collections/{cid}/files/{f['id']}").status_code == 204
    assert session.scalars(sa.select(ProjectFile).where(ProjectFile.project_id == project.id)).all() == []


def test_delete_keeps_files_as_unclassified(api: TestClient, session: Session, user: User) -> None:
    cid = api.post("/api/collections", json={"name": "취업 서류", "type": "CAREER"}).json()["id"]
    pid = _project(session, cid).id
    f = _upload(api, "자기소개서.txt", "지원 동기", course_id=cid)
    assert api.delete(f"/api/collections/{cid}").status_code == 204
    session.expire_all()
    assert session.get(Course, uuid.UUID(cid)) is None and session.get(Project, pid) is None
    row = session.get(File, uuid.UUID(f["id"]))
    assert row is not None and row.course_id is None
    assert api.delete(f"/api/collections/{cid}").status_code == 404


def test_other_users_collection_is_not_found(api: TestClient, session: Session, user: User) -> None:
    other = User(display_name="다른 사람", email="other@example.com")
    session.add(other)
    session.flush()
    theirs = collection_project(other.id, "남의 모음", CollectionType.STUDY)
    session.add(theirs)
    session.commit()
    assert api.patch(f"/api/collections/{theirs.course_id}", json={"name": "가로채기"}).status_code == 404
    assert api.delete(f"/api/collections/{theirs.course_id}").status_code == 404
    assert api.get("/api/terms").json()["projects"] == []


def test_collection_limit(api: TestClient, session: Session, user: User) -> None:
    for i in range(MAX_COLLECTIONS):
        session.add(collection_project(user.id, f"모음 {i}", CollectionType.OTHER))
    session.commit()
    res = api.post("/api/collections", json={"name": "하나 더"})
    assert res.status_code == 400 and str(MAX_COLLECTIONS) in res.json()["detail"]["message"]


def test_collection_is_a_classification_candidate(api: TestClient, session: Session, user: User) -> None:
    cid = api.post("/api/collections", json={"name": "정보처리기사", "type": "EXAM"}).json()["id"]
    _upload(api, "기출 정리.txt", "정보처리기사 필기 기출 소프트웨어 설계 데이터베이스 구축", course_id=cid)
    candidates, _ = load_candidates(session, user.id, datetime(2026, 10, 1, tzinfo=UTC))
    [c] = [c for c in candidates if str(c.id) == cid]
    assert c.is_project and c.term_start is None
    assert "데이터베이스" in c.profile_text

    f = _upload(api, "정보처리기사 실기 요약.txt", "정보처리기사 실기 데이터베이스 설계 정리")
    assert f["course_id"] == cid and f["week_no"] is None


# ---------------------------------------------------------------------------
# 마이그레이션 b7c8d9e0f1a2
# ---------------------------------------------------------------------------

_md = sa.MetaData()
_users = sa.Table("users", _md, sa.Column("id", sa.Uuid), sa.Column("display_name", sa.String), sa.Column("email", sa.String),
                  sa.Column("password_hash", sa.String), sa.Column("session_epoch", sa.Integer),
                  sa.Column("cohort", sa.String), sa.Column("created_at", sa.DateTime), sa.Column("updated_at", sa.DateTime))
_courses = sa.Table("courses", _md, sa.Column("id", sa.Uuid), sa.Column("user_id", sa.Uuid), sa.Column("source", sa.String),
                    sa.Column("name", sa.String), sa.Column("kind", sa.String), sa.Column("collection_type", sa.String),
                    sa.Column("project_scope", sa.String), sa.Column("created_at", sa.DateTime),
                    sa.Column("updated_at", sa.DateTime))
_projects = sa.Table("projects", _md, sa.Column("id", sa.Uuid), sa.Column("user_id", sa.Uuid), sa.Column("kind", sa.String),
                     sa.Column("title", sa.String), sa.Column("template_key", sa.String), sa.Column("status", sa.String),
                     sa.Column("sections", sa.JSON), sa.Column("is_public", sa.Boolean), sa.Column("course_id", sa.Uuid),
                     sa.Column("created_at", sa.DateTime), sa.Column("updated_at", sa.DateTime))
_files = sa.Table("files", _md, sa.Column("id", sa.Uuid), sa.Column("user_id", sa.Uuid), sa.Column("origin", sa.String),
                  sa.Column("filename", sa.String), sa.Column("source", sa.String), sa.Column("course_id", sa.Uuid),
                  sa.Column("created_at", sa.DateTime), sa.Column("updated_at", sa.DateTime))
_collection_files = sa.Table("collection_files", _md, sa.Column("id", sa.Uuid), sa.Column("user_id", sa.Uuid),
                             sa.Column("collection_id", sa.Uuid), sa.Column("file_id", sa.Uuid),
                             sa.Column("created_at", sa.DateTime))


def test_migration_moves_collections_into_projects(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from alembic import command
    from alembic.config import Config

    from app.config import settings

    db_url = f"sqlite:///{(tmp_path / 'collections-migration.db').as_posix()}"
    monkeypatch.setattr(settings, "DATABASE_URL", db_url)
    config = Config()
    config.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    command.upgrade(config, "e8c1a2b3d4f7")  # 바로 앞 리비전
    now = datetime(2026, 12, 1, 3, 0)
    uid, lecture, club, exam, team, team_course, f1 = (uuid.uuid4() for _ in range(7))
    engine = sa.create_engine(db_url)
    with engine.begin() as conn:
        conn.execute(_users.insert().values(id=uid, display_name="학생", email="m@example.com", password_hash="x",
                                            session_epoch=0, cohort="test", created_at=now, updated_at=now))
        for cid, name, kind, ctype, scope in (
            (lecture, "운영체제", "LECTURE", None, None), (club, "코딩 동아리", "COLLECTION", "ACTIVITY", None),
            (exam, "정보처리기사", "COLLECTION", "EXAM", None), (team_course, "다모아", "PROJECT", None, "SCHOOL"),
        ):
            conn.execute(_courses.insert().values(id=cid, user_id=uid, source="manual", name=name, kind=kind,
                                                  collection_type=ctype, project_scope=scope, created_at=now, updated_at=now))
        conn.execute(_projects.insert().values(id=team, user_id=uid, kind="TEAM_PROJECT", title="다모아", template_key="team_project_v1",
                                               status="IN_PROGRESS", sections=[], is_public=False, course_id=team_course,
                                               created_at=now, updated_at=now))
        conn.execute(_files.insert().values(id=f1, user_id=uid, origin="USER_UPLOAD", filename="기출.pdf", source="manual",
                                            course_id=lecture, created_at=now, updated_at=now))
        conn.execute(_collection_files.insert().values(id=uuid.uuid4(), user_id=uid, collection_id=exam, file_id=f1,
                                                       created_at=now))
    command.upgrade(config, "b7c8d9e0f1a2")
    with engine.connect() as conn:
        rows = {r.title: r for r in conn.execute(sa.text(
            "SELECT id, title, kind, template_key, in_portfolio, course_id FROM projects")).all()}
        kinds = dict(conn.execute(sa.text("SELECT name, kind FROM courses")).all())
        scopes = dict(conn.execute(sa.text("SELECT name, project_scope FROM courses")).all())
        links = conn.execute(sa.text("SELECT project_id, file_id FROM project_files")).all()
        left = conn.execute(sa.text("SELECT count(*) FROM collection_files")).scalar()
    assert kinds == {"운영체제": "LECTURE", "코딩 동아리": "PROJECT", "정보처리기사": "PROJECT", "다모아": "PROJECT"}
    assert scopes["코딩 동아리"] == "EXTERNAL" and scopes["정보처리기사"] == "EXTERNAL"
    assert rows["코딩 동아리"].kind == "EXTRACURRICULAR" and rows["정보처리기사"].kind == "EXAM"
    assert rows["정보처리기사"].template_key == "exam_v1"
    assert not rows["코딩 동아리"].in_portfolio and not rows["정보처리기사"].in_portfolio and rows["다모아"].in_portfolio
    assert [(str(uuid.UUID(str(p))), str(uuid.UUID(str(f)))) for p, f in links] == [
        (str(uuid.UUID(str(rows["정보처리기사"].id))), str(f1))]
    assert left == 0
    command.downgrade(config, "e8c1a2b3d4f7")
