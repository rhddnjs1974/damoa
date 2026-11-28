"""11/26 프로젝트를 과목과 동급으로(courses.kind=PROJECT, projects.course_id). 합성 데이터만.

- 마이그레이션 e6f7a8b9c0d1: 기존 프로젝트마다 과목 행을 만들고 잇는지, 과목 없는 프로젝트 파일만 옮기는지, 되돌리기
- 만들기: 제목만으로, 종류·학교 안팎, 이름 맞추기, 지우기
- 과목 목록·과목 화면·학기 타임라인·홈: 프로젝트 과목이 수업 과목 자리에 섞이지 않는지
- 분류: 후보에 들어가는지, 주차를 정하지 않는지, 수업 과목 점수가 바뀌지 않는지
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.deps import get_storage_dir
from app.domain.classify import CourseCandidate, ItemRef, classify, load_candidates
from app.domain.models import (
    Course,
    CourseKind,
    CourseModule,
    File,
    FileOrigin,
    ModuleItem,
    ModuleItemKind,
    Project,
    ProjectFile,
    ProjectKind,
    ProjectScope,
    ProjectStatus,
    Season,
    Source,
    Term,
    User,
)
from app.main import app as fastapi_app

BACKEND_DIR = Path(__file__).resolve().parent.parent
FALL_START = datetime(2026, 9, 1, tzinfo=UTC)


def ms(*args: int) -> int:
    return int(datetime(*args, tzinfo=UTC).timestamp() * 1000)


@pytest.fixture
def api(client: TestClient, tmp_path: Path) -> Iterator[TestClient]:
    fastapi_app.dependency_overrides[get_storage_dir] = lambda: tmp_path
    yield client


@pytest.fixture
def lecture(session: Session, user: User) -> Course:
    """이번 학기 eClass 수업 과목 하나(주차 항목 포함)."""
    term = Term(user_id=user.id, source=Source.CANVAS, external_id="t1", name="2026년 2학기", year=2026,
                season=Season.FALL, sort_key=20263, start_at=FALL_START, end_at=datetime(2026, 12, 20, tzinfo=UTC))
    session.add(term)
    session.flush()
    course = Course(user_id=user.id, term_id=term.id, source=Source.CANVAS, external_id="dm", name="이산수학 01분반",
                    course_code="이산수학 01분반", lms_state="available")
    session.add(course)
    session.flush()
    module = CourseModule(course_id=course.id, source=Source.CANVAS, external_id="m1", name="자료 명제 술어 증명", position=1)
    session.add(module)
    session.flush()
    for i, (title, week) in enumerate([("DM_강의01-명제논리", 1), ("DM_강의02-술어논리", 2), ("DM_강의03-증명", 3)]):
        session.add(ModuleItem(module_id=module.id, source=Source.CANVAS, external_id=f"i{i}", title=title,
                               kind=ModuleItemKind.EXTERNAL_TOOL, position=i, week_no=week))
    session.commit()
    return course


# ---------------------------------------------------------------------------
# 마이그레이션
# ---------------------------------------------------------------------------

_md = sa.MetaData()
_users = sa.Table("users", _md, sa.Column("id", sa.Uuid), sa.Column("display_name", sa.String), sa.Column("email", sa.String),
                  sa.Column("password_hash", sa.String), sa.Column("session_epoch", sa.Integer),
                  sa.Column("cohort", sa.String), sa.Column("created_at", sa.DateTime), sa.Column("updated_at", sa.DateTime))
_courses = sa.Table("courses", _md, sa.Column("id", sa.Uuid), sa.Column("user_id", sa.Uuid), sa.Column("source", sa.String),
                    sa.Column("external_id", sa.String), sa.Column("name", sa.String), sa.Column("kind", sa.String),
                    sa.Column("project_scope", sa.String), sa.Column("term_id", sa.Uuid),
                    sa.Column("created_at", sa.DateTime), sa.Column("updated_at", sa.DateTime))
_projects = sa.Table("projects", _md, sa.Column("id", sa.Uuid), sa.Column("user_id", sa.Uuid), sa.Column("kind", sa.String),
                     sa.Column("title", sa.String), sa.Column("template_key", sa.String), sa.Column("status", sa.String),
                     sa.Column("related_course_id", sa.Uuid), sa.Column("sections", sa.JSON), sa.Column("is_public", sa.Boolean),
                     sa.Column("course_id", sa.Uuid), sa.Column("created_at", sa.DateTime), sa.Column("updated_at", sa.DateTime))
_files = sa.Table("files", _md, sa.Column("id", sa.Uuid), sa.Column("user_id", sa.Uuid), sa.Column("origin", sa.String),
                  sa.Column("filename", sa.String), sa.Column("source", sa.String), sa.Column("course_id", sa.Uuid),
                  sa.Column("week_no", sa.Integer), sa.Column("project_id", sa.Uuid),
                  sa.Column("created_at", sa.DateTime), sa.Column("updated_at", sa.DateTime))
_project_files = sa.Table("project_files", _md, sa.Column("id", sa.Uuid), sa.Column("project_id", sa.Uuid),
                          sa.Column("file_id", sa.Uuid), sa.Column("position", sa.Integer), sa.Column("created_at", sa.DateTime))
_artifacts = sa.Table("artifacts", _md, sa.Column("id", sa.Uuid), sa.Column("user_id", sa.Uuid), sa.Column("kind", sa.String),
                      sa.Column("title", sa.String), sa.Column("course_id", sa.Uuid), sa.Column("project_id", sa.Uuid),
                      sa.Column("content", sa.JSON), sa.Column("is_public", sa.Boolean),
                      sa.Column("created_at", sa.DateTime), sa.Column("updated_at", sa.DateTime))


def _alembic(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[object, str]:
    from alembic.config import Config

    from app.config import settings

    db_url = f"sqlite:///{(tmp_path / 'projects-migration.db').as_posix()}"
    monkeypatch.setattr(settings, "DATABASE_URL", db_url)
    config = Config()
    config.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    return config, db_url


def test_migration_makes_a_course_per_project_moves_only_unplaced_files_and_downgrades(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from alembic import command

    config, db_url = _alembic(tmp_path, monkeypatch)
    command.upgrade(config, "d5e6f7a8b9c0")  # 바로 앞 리비전
    now = datetime(2026, 11, 20, 3, 0)
    uid, lecture_id = uuid.uuid4(), uuid.uuid4()
    team, personal, contest = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    f_own, f_output, f_submitted, f_shared, f_other = (uuid.uuid4() for _ in range(5))
    engine = sa.create_engine(db_url)
    with engine.begin() as conn:
        conn.execute(_users.insert().values(id=uid, display_name="학생", email="m@example.com", password_hash="x",
                                            session_epoch=0, cohort="test", created_at=now, updated_at=now))
        conn.execute(_courses.insert().values(id=lecture_id, user_id=uid, source="canvas", external_id="c1", name="캡스톤디자인",
                                              created_at=now, updated_at=now))
        for pid, kind, title, related, minute in (
            (team, "TEAM_PROJECT", "다모아", None, 1),
            (personal, "PERSONAL_PROJECT", "수업 연계 개인 작업", lecture_id, 2),
            (contest, "CONTEST", "공모전 출품", None, 3),
        ):
            conn.execute(_projects.insert().values(
                id=pid, user_id=uid, kind=kind, title=title, template_key="x", status="IN_PROGRESS",
                related_course_id=related, sections=[], is_public=False, created_at=now.replace(minute=minute), updated_at=now,
            ))
        for fid, name, course, project, origin in (
            (f_own, "회의록.pdf", None, team, "PROJECT"),            # files.project_id, 과목 없음 → 옮김
            (f_output, "발표.pptx", None, None, "USER_UPLOAD"),      # 산출물, 과목 없음 → 옮김
            (f_submitted, "제출.pdf", lecture_id, None, "LMS_SUBMISSION"),  # 산출물이지만 수업 과목에 있음 → 그대로
            (f_shared, "공용.png", None, None, "USER_UPLOAD"),       # 두 프로젝트의 산출물 → 먼저 만든 프로젝트로
            (f_other, "상관없음.txt", None, None, "USER_UPLOAD"),    # 어디에도 안 붙음 → 그대로
        ):
            conn.execute(_files.insert().values(id=fid, user_id=uid, origin=origin, filename=name, source="manual",
                                                course_id=course, week_no=4, project_id=project, created_at=now, updated_at=now))
        for i, (pid, fid) in enumerate(((team, f_output), (personal, f_submitted), (contest, f_shared), (team, f_shared))):
            conn.execute(_project_files.insert().values(id=uuid.uuid4(), project_id=pid, file_id=fid, position=i, created_at=now))

    command.upgrade(config, "head")
    with engine.begin() as conn:
        pc = {r.id: r for r in conn.execute(sa.select(_courses).where(_courses.c.kind == "PROJECT")).all()}
        assert len(pc) == 3
        link = {r.id: r.course_id for r in conn.execute(sa.select(_projects.c.id, _projects.c.course_id)).all()}
        assert len(set(link.values())) == 3 and set(link.values()) == set(pc)
        by_project = {pid: pc[cid] for pid, cid in link.items()}
        assert by_project[team].name == "다모아" and by_project[team].project_scope == "SCHOOL"
        assert by_project[personal].project_scope == "SCHOOL"  # 수업 과목을 연결함
        assert by_project[contest].project_scope == "EXTERNAL"
        assert all(c.source == "manual" and c.external_id is None and c.term_id is None for c in pc.values())
        lecture_kind = conn.execute(sa.select(_courses.c.kind, _courses.c.project_scope).where(_courses.c.id == lecture_id)).one()
        assert tuple(lecture_kind) == ("LECTURE", None)
        files = {r.id: r for r in conn.execute(sa.select(_files)).all()}
        assert (files[f_own].course_id, files[f_own].week_no) == (link[team], None)
        assert (files[f_output].course_id, files[f_output].week_no) == (link[team], None)
        assert (files[f_submitted].course_id, files[f_submitted].week_no) == (lecture_id, 4)  # 수업 과목에 그대로
        assert files[f_shared].course_id == link[team]  # 두 프로젝트의 산출물이면 먼저 만든 프로젝트로
        assert (files[f_other].course_id, files[f_other].week_no) == (None, 4)
        assert conn.execute(sa.select(sa.func.count()).select_from(_project_files)).scalar() == 4  # 산출물 연결은 그대로
        # 올린 뒤 프로젝트 과목에 만든 산출물(되돌리면 프로젝트에 귀속돼야 함)
        art = uuid.uuid4()
        conn.execute(_artifacts.insert().values(id=art, user_id=uid, kind="SUMMARY", title="요약", course_id=link[team],
                                                project_id=None, content={}, is_public=False, created_at=now, updated_at=now))

    command.downgrade(config, "d5e6f7a8b9c0")
    with engine.begin() as conn:
        cols = {c["name"] for c in sa.inspect(conn).get_columns("courses")}
        assert "kind" not in cols and "project_scope" not in cols
        assert "course_id" not in {c["name"] for c in sa.inspect(conn).get_columns("projects")}
        names = conn.execute(sa.select(sa.text("name")).select_from(sa.text("courses"))).scalars().all()
        assert names == ["캡스톤디자인"]
        assert conn.execute(sa.text("SELECT count(*) FROM projects")).scalar() == 3
        moved = conn.execute(sa.text("SELECT count(*) FROM files WHERE course_id IS NULL")).scalar()
        assert moved == 4  # 옮긴 세 파일 + 원래 없던 하나
        row = conn.execute(sa.text("SELECT course_id, project_id FROM artifacts")).one()
        assert row[0] is None and uuid.UUID(str(row[1])) == team
    engine.dispose()


# ---------------------------------------------------------------------------
# 만들기·고치기·지우기
# ---------------------------------------------------------------------------


def test_title_only_creates_a_project_course_with_default_scope(client: TestClient, session: Session, user: User) -> None:
    res = client.post("/api/projects", json={"title": "  다모아 캡스톤  "})
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["kind"] == "TEAM_PROJECT" and body["template_key"] == "team_project_v1"
    assert body["scope"] == "SCHOOL" and body["scope_label"] == "학교 프로젝트"
    course = session.get(Course, uuid.UUID(body["course_id"]))
    assert course is not None and course.kind == CourseKind.PROJECT and course.name == "다모아 캡스톤"
    assert course.source == Source.MANUAL and course.external_id is None and course.term_id is None

    outside = client.post("/api/projects", json={"title": "서포터즈", "kind": "EXTRACURRICULAR"}).json()
    assert outside["scope"] == "EXTERNAL" and outside["template_key"] == "extracurricular_v1"
    forced = client.post("/api/projects", json={"title": "학과 공모전", "kind": "CONTEST", "scope": "SCHOOL",
                                                "start_date": "2026-10-01"}).json()
    assert forced["scope"] == "SCHOOL" and forced["start_date"] == "2026-10-01"
    # 예전처럼 템플릿으로 만들기도 된다
    old = client.post("/api/projects", json={"template_key": "personal_project_v1", "title": "개인"})
    assert old.status_code == 201 and old.json()["scope"] == "EXTERNAL"
    assert client.post("/api/projects", json={"template_key": "contest_v1", "kind": "TEAM_PROJECT", "title": "x"}).status_code == 400
    assert client.post("/api/projects", json={"title": "x", "start_date": "2026-10-02", "end_date": "2026-10-01"}).status_code == 400


def test_rename_scope_and_delete_follow_the_course(api: TestClient, session: Session, user: User) -> None:
    p = api.post("/api/projects", json={"title": "처음 이름"}).json()
    cid = uuid.UUID(p["course_id"])
    renamed = api.patch(f"/api/projects/{p['id']}", json={"title": "바꾼 이름", "scope": "EXTERNAL"})
    assert renamed.status_code == 200 and renamed.json()["scope"] == "EXTERNAL"
    session.expire_all()
    course = session.get(Course, cid)
    assert course is not None and course.name == "바꾼 이름" and course.project_scope == ProjectScope.EXTERNAL

    # 프로젝트 과목에 직접 올림: 주차를 줘도 주차 없이 들어간다
    res = api.post("/api/files", files=[("files", ("3주차 회의록.txt", "회의".encode(), "text/plain"))],
                   data={"modified_at": [str(ms(2026, 10, 1))], "course_id": str(cid), "week_no": "3"})
    assert res.status_code == 201, res.text
    [r] = res.json()["results"]
    assert r["file"]["course_id"] == str(cid) and r["file"]["week_no"] is None
    fid = uuid.UUID(r["file"]["id"])
    # 옮기기도 주차를 받지 않는다
    moved = api.patch(f"/api/files/{fid}", json={"course_id": str(cid), "week_no": 5})
    assert moved.status_code == 200 and moved.json()["week_no"] is None

    detail = api.get(f"/api/courses/{cid}").json()
    assert detail["kind"] == "PROJECT" and detail["project_id"] == p["id"] and detail["project_scope"] == "EXTERNAL"
    assert detail["weeks"] == [] and [f["id"] for f in detail["unweeked_files"]] == [str(fid)]
    assert detail["restricted"] is False and detail["details_synced"] is True
    # 이 과목에 올린 자료가 산출물 후보에 나온다
    cands = api.get(f"/api/projects/{p['id']}/candidates").json()
    assert [c["file"]["id"] for c in cands] == [str(fid)]

    assert api.delete(f"/api/projects/{p['id']}").status_code == 204
    session.expire_all()
    assert session.get(Course, cid) is None
    f = session.get(File, fid)
    assert f is not None and f.course_id is None  # 파일은 남고 분류 안 된 파일로


def test_related_course_must_be_a_lecture(client: TestClient, session: Session, user: User, lecture: Course) -> None:
    a = client.post("/api/projects", json={"title": "A"}).json()
    res = client.post("/api/projects", json={"title": "B", "related_course_id": a["course_id"]})
    assert res.status_code == 400
    ok = client.post("/api/projects", json={"title": "B", "related_course_id": str(lecture.id)})
    assert ok.status_code == 201 and ok.json()["related_course"]["id"] == str(lecture.id)
    assert client.patch(f"/api/projects/{a['id']}", json={"related_course_id": a["course_id"]}).status_code == 400


def test_orm_project_without_course_gets_one(session: Session, user: User) -> None:
    """API 밖(시연 데이터·시험)에서 만든 프로젝트도 과목이 생긴다(before_flush)."""
    project = Project(user_id=user.id, kind=ProjectKind.CONTEST, title="ORM 프로젝트", template_key="contest_v1")
    session.add(project)
    session.commit()
    course = session.get(Course, project.course_id)
    assert course is not None and course.kind == CourseKind.PROJECT and course.project_scope == ProjectScope.EXTERNAL
    project.title = "새 이름"
    session.commit()
    assert session.get(Course, project.course_id).name == "새 이름"  # type: ignore[union-attr]
    with pytest.raises(sa.exc.IntegrityError):  # 수업 과목에 학교 안팎을 넣을 수 없다(CHECK)
        session.add(Course(user_id=user.id, source=Source.MANUAL, name="잘못", project_scope=ProjectScope.SCHOOL))
        session.commit()
    session.rollback()


# ---------------------------------------------------------------------------
# 과목을 전제로 한 화면
# ---------------------------------------------------------------------------


def test_lecture_screens_keep_projects_out(client: TestClient, session: Session, user: User, lecture: Course) -> None:
    p = client.post("/api/projects", json={"title": "다모아", "kind": "TEAM_PROJECT"}).json()
    x = client.post("/api/projects", json={"title": "서포터즈", "kind": "EXTRACURRICULAR"}).json()
    terms = client.get("/api/terms").json()
    assert terms["course_count"] == 1
    assert [c["id"] for t in terms["terms"] for c in t["courses"]] == [str(lecture.id)]
    assert [(r["name"], r["scope"], r["project_id"]) for r in terms["projects"]] == [
        ("다모아", "SCHOOL", p["id"]), ("서포터즈", "EXTERNAL", x["id"])
    ]
    tl = client.get("/api/timeline").json()
    assert tl["course_count"] == 1 and tl["undated"] == []  # '학기 없음' 칸에 프로젝트가 들어가지 않는다
    dash = client.get("/api/dashboard").json()
    assert all(c["id"] != p["course_id"] for c in dash["courses"])
    assert client.patch(f"/api/courses/{p['course_id']}/credit", json={"is_credit": True}).status_code == 400
    # 검색: 과목처럼 나오고 학기 대신 '프로젝트'
    hits = client.get("/api/search", params={"q": "다모아"}).json()
    course_hits = [h for h in hits["results"] if h["kind"] == "course"]
    assert [(h["course_id"], h["term_name"]) for h in course_hits] == [(p["course_id"], "프로젝트")]


def test_eclass_sync_does_not_touch_project_courses(client: TestClient, session: Session, user: User, lecture: Course) -> None:
    """동기화는 (source, external_id)로 과목을 찾는다. 프로젝트 과목은 manual·id 없음이라 고르지도, 홈에서 거르지도 않는다."""
    from app.domain.services.calendar import visible_course

    p = client.post("/api/projects", json={"title": "다모아"}).json()
    run_id = uuid.uuid4()
    shown = session.scalars(sa.select(Course.id).where(Course.user_id == user.id, visible_course(run_id))).all()
    assert uuid.UUID(p["course_id"]) in shown and lecture.id not in shown  # 그 실행에 안 나온 eClass 과목만 빠진다
    deleted = client.delete("/api/account/eclass-data")
    assert deleted.status_code == 200
    session.expire_all()
    assert session.get(Course, uuid.UUID(p["course_id"])) is not None


# ---------------------------------------------------------------------------
# 분류
# ---------------------------------------------------------------------------


def _project(session: Session, user: User, title: str, **kw: object) -> Project:
    project = Project(user_id=user.id, kind=ProjectKind.TEAM_PROJECT, title=title, template_key="team_project_v1", **kw)
    session.add(project)
    session.commit()
    return project


def test_candidates_include_projects_without_weeks_and_skip_archived(session: Session, user: User, lecture: Course) -> None:
    live = _project(session, user, "다모아 캡스톤", start_date=date(2026, 9, 1),
                    sections=[{"key": "overview", "body": "파일 자동 분류와 포트폴리오 웹 서비스"}])
    _project(session, user, "옛 프로젝트", status=ProjectStatus.ARCHIVED)
    candidates, tfidf = load_candidates(session, user.id, datetime(2026, 10, 1, tzinfo=UTC))
    by_name = {c.name: c for c in candidates}
    assert set(by_name) == {"이산수학 01분반", "다모아 캡스톤"}
    pc = by_name["다모아 캡스톤"]
    assert pc.id == live.course_id and pc.is_project and pc.term_start is not None and pc.term_end is None
    assert "포트폴리오" in pc.profile_text
    assert not by_name["이산수학 01분반"].is_project

    s = classify("다모아_3주차_회의록.txt", "", datetime(2026, 10, 5, tzinfo=UTC), candidates, tfidf)
    assert s.course_id == live.course_id and s.week_no is None and s.week_reason is None
    assert any("프로젝트 기간 안" in r for r in s.reasons)
    lec = classify("이산수학_3주차_필기.txt", "", datetime(2026, 10, 5, tzinfo=UTC), candidates, tfidf)
    assert lec.course_id == lecture.id and lec.week_no == 3


def test_upload_by_folder_name_goes_to_project(api: TestClient, session: Session, user: User, lecture: Course) -> None:
    p = api.post("/api/projects", json={"title": "ATAXX 게임"}).json()
    res = api.post(
        "/api/files",
        files=[("files", ("IMG_0001.jpg", b"\xff\xd8\xffjpeg", "image/jpeg"))],
        data={"modified_at": [str(ms(2026, 10, 3))], "relative_path": ["ATAXX 게임/screens/IMG_0001.jpg"]},
    )
    assert res.status_code == 201, res.text
    [r] = res.json()["results"]
    assert r["file"]["course_id"] == p["course_id"] and r["file"]["week_no"] is None


def _lecture_candidates() -> list[CourseCandidate]:
    term = datetime(2026, 9, 1, tzinfo=UTC), datetime(2026, 12, 20, tzinfo=UTC)
    old = datetime(2025, 3, 1, tzinfo=UTC), datetime(2025, 6, 20, tzinfo=UTC)
    return [
        CourseCandidate(uuid.uuid4(), "이산수학 01분반", "이산수학", "2026년 2학기", *term, is_current=True,
                        items=[ItemRef("DM_강의01-명제논리", 1)]),
        CourseCandidate(uuid.uuid4(), "머신러닝프로젝트 01분반", "머신러닝프로젝트", "2026년 2학기", *term, is_current=True),
        CourseCandidate(uuid.uuid4(), "알고리즘 03분반", "알고리즘", "2025년 1학기", *old),
    ]


@pytest.mark.parametrize(
    ("filename", "when"),
    [
        ("이산수학_필기.pdf", datetime(2026, 10, 1, tzinfo=UTC)),
        ("머신러닝프로젝트_발표.pptx", datetime(2026, 11, 1, tzinfo=UTC)),
        ("알고리즘_과제.pdf", datetime(2026, 10, 1, tzinfo=UTC)),  # 다른 학기 감점이 그대로인지
        ("알고리즘_과제.pdf", datetime(2026, 7, 15, tzinfo=UTC)),  # 방학(어느 학기에도 없음): 프로젝트 기간 안
    ],
)
def test_adding_projects_does_not_change_lecture_scores(filename: str, when: datetime) -> None:
    """프로젝트 과목(기간 있음·없음, 흔한 이름)을 더해도 수업 과목 점수와 고른 과목이 같다."""
    lectures = _lecture_candidates()
    projects = [
        CourseCandidate(uuid.uuid4(), "팀 프로젝트", "팀 프로젝트", "프로젝트", datetime(2026, 6, 1, tzinfo=UTC), None, is_project=True),
        CourseCandidate(uuid.uuid4(), "프로젝트", "프로젝트", "프로젝트", None, None, is_project=True),
        CourseCandidate(uuid.uuid4(), "다모아", "다모아", "프로젝트", None, None, is_project=True),
    ]
    alone = classify(filename, "", when, lectures)
    mixed = classify(filename, "", when, lectures + projects)
    assert mixed.course_id == alone.course_id and mixed.week_no == alone.week_no
    lecture_ids = {c.id for c in lectures}
    assert [(r.course_id, r.score) for r in alone.ranking] == [
        (r.course_id, r.score) for r in mixed.ranking if r.course_id in lecture_ids
    ][: len(alone.ranking)]
    # 흔한 이름의 프로젝트는 이름 근거를 받지 않는다
    assert all(r.score == 0 for r in mixed.ranking if r.course_id in {projects[0].id, projects[1].id})


def test_project_period_counts_only_for_projects() -> None:
    lectures = _lecture_candidates()
    inside = CourseCandidate(uuid.uuid4(), "다모아", "다모아", "프로젝트", datetime(2026, 9, 1, tzinfo=UTC),
                             datetime(2026, 12, 31, tzinfo=UTC), is_project=True)
    hit = classify("다모아 회의록.txt", "", datetime(2026, 10, 1, tzinfo=UTC), lectures + [inside])
    out = classify("다모아 회의록.txt", "", datetime(2024, 10, 1, tzinfo=UTC), lectures + [inside])
    assert hit.course_id == inside.id and hit.week_no is None
    assert hit.score > out.score  # 기간 밖이면 깎인다


def test_project_course_files_feed_the_profile(session: Session, user: User, lecture: Course) -> None:
    """프로젝트 과목에 넣어 둔 파일 본문이 그 과목 자료가 된다(수업 과목과 같은 방식)."""
    from app.domain.models import FileText

    project = _project(session, user, "다모아")
    f = File(user_id=user.id, origin=FileOrigin.USER_UPLOAD, filename="설계.txt", course_id=project.course_id)
    session.add(f)
    session.flush()
    session.add(FileText(file_id=f.id, method="text", text="벡터 검색 임베딩 색인 설계", char_count=12))
    session.commit()
    candidates, _ = load_candidates(session, user.id, datetime(2026, 10, 1, tzinfo=UTC))
    pc = next(c for c in candidates if c.is_project)
    assert "임베딩" in pc.profile_text
    assert session.scalar(sa.select(sa.func.count()).select_from(ProjectFile)) == 0


def test_file_shows_in_its_course_and_in_linked_project(api: TestClient, session: Session, user: User, lecture: Course) -> None:
    """11/28 최재원 결정 '여러 곳에 속하게': 수업 과목 파일을 프로젝트에 연결하면 두 화면에 모두 보인다(옮기지 않음)."""
    res = api.post("/api/files", files=[("files", ("명제논리_보고서.txt", "명제 술어 증명 보고서".encode(), "text/plain"))],
                   data={"course_id": str(lecture.id), "week_no": "2"})
    assert res.status_code == 201, res.text
    fid = res.json()["results"][0]["file"]["id"]
    p = api.post("/api/projects", json={"title": "논리 회로 팀 프로젝트"}).json()
    assert api.post(f"/api/projects/{p['id']}/files", json={"file_id": fid}).status_code == 200

    proj = api.get(f"/api/courses/{p['course_id']}").json()
    assert [f["id"] for f in proj["linked_files"]] == [fid] and proj["linked_files"][0]["course_name"] == "이산수학 01분반"
    assert proj["unweeked_files"] == []
    lec = api.get(f"/api/courses/{lecture.id}").json()
    assert lec["file_projects"][fid][0]["name"] == "논리 회로 팀 프로젝트"
    assert any(f["id"] == fid for w in lec["weeks"] for f in w["files"])  # 원래 과목·주차에 그대로

    assert api.delete(f"/api/projects/{p['id']}/files/{fid}").status_code == 200
    assert api.get(f"/api/courses/{p['course_id']}").json()["linked_files"] == []


def test_project_file_linked_to_another_project_shows_tag(api: TestClient, session: Session, user: User) -> None:
    a = api.post("/api/projects", json={"title": "가 프로젝트"}).json()
    b = api.post("/api/projects", json={"title": "나 프로젝트"}).json()
    res = api.post("/api/files", files=[("files", ("발표.txt", "발표 자료".encode(), "text/plain"))],
                   data={"course_id": a["course_id"]})
    fid = res.json()["results"][0]["file"]["id"]
    assert api.post(f"/api/projects/{b['id']}/files", json={"file_id": fid}).status_code == 200
    a_detail = api.get(f"/api/courses/{a['course_id']}").json()
    assert [r["name"] for r in a_detail["file_projects"][fid]] == ["나 프로젝트"]
    assert [f["id"] for f in api.get(f"/api/courses/{b['course_id']}").json()["linked_files"]] == [fid]
