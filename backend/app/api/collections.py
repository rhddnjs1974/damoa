"""모음 API(11/29). 11/28 팀 회의 '과목·프로젝트 말고도 여러 가지를 담기', 최재원 선택 '종류 몇 개 + 자유 모음 둘 다'.

모음은 과목 표(courses)의 한 행이다(kind=COLLECTION, source=MANUAL, 학기·주차·eClass id 없음). 프로젝트 과목과 달리
포트폴리오 내용(projects 행), 기간, 상태가 없고 종류(collection_type)만 있다. 과목 화면·파일 옮기기·자동 분류·검색은
과목과 같은 길을 쓴다(app/api/courses.py, app/domain/classify/loader.py collection_candidate).

POST   /api/collections        만들기(이름, 종류). 같은 이름의 모음이 이미 있으면 400
PATCH  /api/collections/{id}   이름·종류 바꾸기
DELETE /api/collections/{id}   지우기. 넣어 둔 파일은 지우지 않고 '분류 안 된 파일'로 돌아간다(프로젝트 지우기와 같음)
목록은 GET /api/terms의 collections에 함께 준다(과목 고르기가 한 번에 읽게).

12/2 최재원 선택 '모음과 과목 연결 둘 다'(12/1 회의: 자격증 SQLD 모음과 데이터베이스 과목):
POST   /api/collections/{id}/files             과목 파일을 모음에도 넣기(collection_files, 파일은 원래 과목에 그대로)
DELETE /api/collections/{id}/files/{file_id}   빼기
PUT    /api/collections/{id}/related-courses   관련 과목 지정(course_relations, relation_type=RELATED, source=manual)
GET    /api/collections/{id}/related           관련 과목 자료 가운데 이 모음 자료와 개념이 겹치는 것
"""

from __future__ import annotations

import uuid

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db import get_session
from app.domain.enrich.terms import GENERIC_CONCEPTS
from app.domain.models import (
    CollectionFile,
    CollectionType,
    Course,
    CourseKind,
    CourseRelation,
    File,
    Project,
    ProjectFile,
    RelationSource,
    RelationType,
    Term,
    User,
)
from app.domain.models.enums import COLLECTION_TYPE_LABEL
from app.domain.services.portfolio import (
    COLLECTION_TYPE_OF_KIND,
    PROJECT_KIND_OF_COLLECTION,
    TEMPLATES,
    collection_project,
)
from app.domain.services.enrich import ensure_concepts
from app.domain.services.metrics import log_event
from app.domain.services.timeline import term_label

router = APIRouter(tags=["collections"])

# 한 사람이 만들 수 있는 모음 수(정한 값). 사이드바와 과목 고르기가 길어지지 않게
MAX_COLLECTIONS = 50


class CollectionIn(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    type: CollectionType = CollectionType.OTHER


class CollectionPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    type: CollectionType | None = None


class CollectionOut(BaseModel):
    id: uuid.UUID  # 과목 id(과목 화면 /courses/:id, 파일 옮기기에 쓴다)
    name: str
    type: str
    type_label: str
    file_count: int = 0


def _bad(message: str, code: int = status.HTTP_400_BAD_REQUEST) -> HTTPException:
    return HTTPException(status_code=code, detail={"message": message})


def collection_out(course: Course, file_count: int = 0) -> CollectionOut:
    kind = course.collection_type or CollectionType.OTHER
    return CollectionOut(id=course.id, name=course.name, type=str(kind), type_label=COLLECTION_TYPE_LABEL[kind],
                         file_count=file_count)


def list_collections(session: Session, user: User) -> list[CollectionOut]:
    """내 모음. 종류 순(위 표의 순서), 같은 종류 안에서는 이름 순. 파일 수는 지금 판(옛 판 제외)만 센다."""
    rows = session.scalars(
        sa.select(Course).where(Course.user_id == user.id, Course.kind == CourseKind.COLLECTION)
    ).all()
    counts = dict(session.execute(
        sa.select(File.course_id, sa.func.count())
        .where(File.user_id == user.id, File.course_id.in_([c.id for c in rows]), File.superseded_by_id.is_(None))
        .group_by(File.course_id)
    ).all()) if rows else {}
    order = list(COLLECTION_TYPE_LABEL)
    rows = sorted(rows, key=lambda c: (order.index(c.collection_type or CollectionType.OTHER), c.name))
    return [collection_out(c, int(counts.get(c.id, 0))) for c in rows]


def _own_collection(session: Session, user: User, course_id: uuid.UUID) -> Course:
    """12/8부터 모음은 프로젝트다(마이그레이션 b7c8d9e0f1a2). 직접 만든 과목(프로젝트, 옮기기 전 모음)을 받는다."""
    course = session.get(Course, course_id)
    if course is None or course.user_id != user.id or course.kind not in (CourseKind.COLLECTION, CourseKind.PROJECT):
        raise _bad("프로젝트가 없습니다", status.HTTP_404_NOT_FOUND)
    return course


def _project_of(session: Session, course: Course) -> Project | None:
    return session.scalar(sa.select(Project).where(Project.course_id == course.id))


def _check_name(name: str) -> str:
    name = " ".join(name.split())
    if not name:
        raise _bad("이름을 넣어 주세요")
    return name


def _out(course: Course, project: Project | None, file_count: int = 0) -> CollectionOut:
    ctype = COLLECTION_TYPE_OF_KIND.get(project.kind, CollectionType.OTHER) if project is not None else (
        course.collection_type or CollectionType.OTHER)
    return CollectionOut(id=course.id, name=course.name, type=str(ctype), type_label=COLLECTION_TYPE_LABEL[ctype],
                         file_count=file_count)


@router.post("/collections", response_model=CollectionOut, status_code=status.HTTP_201_CREATED)
def create_collection(
    body: CollectionIn, session: Session = Depends(get_session), user: User = Depends(get_current_user)
) -> CollectionOut:
    """12/8: 모음 만들기는 포트폴리오에 넣지 않는 프로젝트를 만든다(종류는 모음 종류를 옮긴 것)."""
    have = session.scalar(
        sa.select(sa.func.count()).select_from(Project).where(Project.user_id == user.id, Project.in_portfolio.is_(False))
    ) or 0
    if have >= MAX_COLLECTIONS:
        raise _bad(f"포트폴리오에 넣지 않는 프로젝트는 {MAX_COLLECTIONS}개까지 만들 수 있습니다")
    project = collection_project(user.id, _check_name(body.name), body.type)
    session.add(project)
    session.commit()
    return _out(project.course, project)


@router.patch("/collections/{course_id}", response_model=CollectionOut)
def patch_collection(
    course_id: uuid.UUID, body: CollectionPatch, session: Session = Depends(get_session),
    user: User = Depends(get_current_user),
) -> CollectionOut:
    course = _own_collection(session, user, course_id)
    project = _project_of(session, course)
    if body.name is not None:
        name = _check_name(body.name)
        if project is not None:
            project.title = name  # 과목 이름은 flush 때 함께 바뀐다
        course.name = name
    if body.type is not None:
        if project is not None:
            project.kind = PROJECT_KIND_OF_COLLECTION[body.type]
            project.template_key = next(t for t in TEMPLATES.values() if t.kind == project.kind).key
        else:
            course.collection_type = body.type
    session.commit()
    count = session.scalar(
        sa.select(sa.func.count()).select_from(File).where(File.course_id == course.id, File.superseded_by_id.is_(None))
    ) or 0
    return _out(course, project, int(count))


@router.delete("/collections/{course_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_collection(
    course_id: uuid.UUID, session: Session = Depends(get_session), user: User = Depends(get_current_user)
) -> Response:
    """모음을 지운다. 넣어 둔 파일은 그대로 두고 과목 칸만 비운다('분류 안 된 파일'). 모음에 만든 AI 산출물은 함께 지워진다
    (artifacts.course_id CASCADE, 프로젝트 지우기와 같음)."""
    course = _own_collection(session, user, course_id)
    session.execute(sa.update(File).where(File.course_id == course.id).values(course_id=None, week_no=None))
    # 모음에도 넣은 연결과 관련 과목 연결은 지운다(DB에도 CASCADE가 있지만 SQLite 시험은 외래 키를 강제하지 않는다)
    session.execute(sa.delete(CollectionFile).where(CollectionFile.collection_id == course.id))
    session.execute(sa.delete(CourseRelation).where(sa.or_(CourseRelation.from_course_id == course.id,
                                                           CourseRelation.to_course_id == course.id)))
    project = _project_of(session, course)
    if project is not None:
        session.execute(sa.delete(ProjectFile).where(ProjectFile.project_id == project.id))
        session.delete(project)
    session.delete(course)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---------------------------------------------------------------------------
# 12/2 모음과 과목 연결(최재원 선택 '둘 다')
# ---------------------------------------------------------------------------

MAX_RELATED_COURSES = 10  # 모음 하나에 지정할 수 있는 관련 과목 수(정한 값)
MAX_RELATED_FILES = 30  # 관련 과목 자료로 보이는 파일 수(정한 값)


class CollectionFileIn(BaseModel):
    file_id: uuid.UUID


@router.post("/collections/{course_id}/files", status_code=status.HTTP_204_NO_CONTENT)
def add_collection_file(
    course_id: uuid.UUID, body: CollectionFileIn, session: Session = Depends(get_session),
    user: User = Depends(get_current_user),
) -> Response:
    """과목 파일을 모음에도 넣는다. 파일 자리(과목·주차)는 그대로. 이미 넣었으면 그대로."""
    course = _own_collection(session, user, course_id)
    file = session.get(File, body.file_id)
    if file is None or file.user_id != user.id:
        raise _bad("파일이 없습니다", status.HTTP_404_NOT_FOUND)
    if file.course_id == course.id:
        raise _bad("이 프로젝트에 있는 파일입니다")
    project = _project_of(session, course)
    if project is not None:
        # 12/8부터 프로젝트에도 넣기는 프로젝트 연결(project_files) 하나로 센다
        have = session.scalar(sa.select(ProjectFile.id).where(ProjectFile.project_id == project.id,
                                                              ProjectFile.file_id == file.id))
        if have is None:
            last = session.scalar(sa.select(sa.func.max(ProjectFile.position)).where(ProjectFile.project_id == project.id))
            session.add(ProjectFile(project_id=project.id, file_id=file.id, position=(last or 0) + 1))
            log_event(session, "collection.file_added", user_id=user.id, props={"type": str(project.kind)})
            session.commit()
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    exists = session.scalar(sa.select(CollectionFile.id).where(
        CollectionFile.collection_id == course.id, CollectionFile.file_id == file.id))
    if exists is None:
        session.add(CollectionFile(user_id=user.id, collection_id=course.id, file_id=file.id))
        log_event(session, "collection.file_added", user_id=user.id, props={"type": str(course.collection_type)})
        session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/collections/{course_id}/files/{file_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_collection_file(
    course_id: uuid.UUID, file_id: uuid.UUID, session: Session = Depends(get_session),
    user: User = Depends(get_current_user),
) -> Response:
    course = _own_collection(session, user, course_id)
    session.execute(sa.delete(CollectionFile).where(
        CollectionFile.collection_id == course.id, CollectionFile.file_id == file_id, CollectionFile.user_id == user.id))
    project = _project_of(session, course)
    if project is not None:
        session.execute(sa.delete(ProjectFile).where(ProjectFile.project_id == project.id, ProjectFile.file_id == file_id))
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


class RelatedCoursesIn(BaseModel):
    course_ids: list[uuid.UUID] = Field(max_length=MAX_RELATED_COURSES)


class RelatedCourseOut(BaseModel):
    id: uuid.UUID
    name: str
    term_label: str


def related_courses(session: Session, user: User, collection: Course) -> list[RelatedCourseOut]:
    rows = session.execute(
        sa.select(Course, Term).join(CourseRelation, CourseRelation.to_course_id == Course.id)
        .outerjoin(Term, Term.id == Course.term_id)
        .where(CourseRelation.from_course_id == collection.id, CourseRelation.relation_type == RelationType.RELATED,
               Course.user_id == user.id)
        .order_by(Course.name)
    ).all()
    return [RelatedCourseOut(id=c.id, name=c.name, term_label=term_label(t)) for c, t in rows]


@router.put("/collections/{course_id}/related-courses", response_model=list[RelatedCourseOut])
def set_related_courses(
    course_id: uuid.UUID, body: RelatedCoursesIn, session: Session = Depends(get_session),
    user: User = Depends(get_current_user),
) -> list[RelatedCourseOut]:
    """관련 과목을 통째로 바꾼다(고른 것만 남김). 내 수업 과목만(12/8 모음이 프로젝트가 되어 프로젝트끼리는 잇지 않는다)."""
    course = _own_collection(session, user, course_id)
    wanted = list(dict.fromkeys(body.course_ids))
    if wanted:
        ok = set(session.scalars(sa.select(Course.id).where(
            Course.id.in_(wanted), Course.user_id == user.id, Course.kind == CourseKind.LECTURE)).all())
        if len(ok) != len(wanted):
            raise _bad("고를 수 없는 과목이 있습니다")
    session.execute(sa.delete(CourseRelation).where(
        CourseRelation.from_course_id == course.id, CourseRelation.relation_type == RelationType.RELATED))
    for cid in wanted:
        session.add(CourseRelation(from_course_id=course.id, to_course_id=cid, relation_type=RelationType.RELATED,
                                   source=RelationSource.MANUAL))
    log_event(session, "collection.related_set", user_id=user.id, props={"count": len(wanted)})
    session.commit()
    return related_courses(session, user, course)


class RelatedFileOut(BaseModel):
    id: uuid.UUID
    filename: str
    course_id: uuid.UUID
    course_name: str
    week_no: int | None
    shared: list[str]  # 이 모음 자료와 겹친 개념(드문 것 먼저). 모음에 자료가 없으면 비어 있음
    in_collection: bool  # 이미 이 모음에도 넣었는지


@router.get("/collections/{course_id}/related", response_model=list[RelatedFileOut])
def collection_related_files(
    course_id: uuid.UUID, session: Session = Depends(get_session), user: User = Depends(get_current_user)
) -> list[RelatedFileOut]:
    """관련 과목 자료 가운데 이 모음 자료와 핵심 개념이 겹치는 것(겹친 개념 수와 드문 정도 순).

    모음에 글이 있는 자료가 아직 없으면 견줄 것이 없으므로, 관련 과목의 자료를 과목·주차 순으로 보여 준다.
    """
    course = _own_collection(session, user, course_id)
    related = related_courses(session, user, course)
    if not related:
        return []
    names = {r.id: r.name for r in related}
    candidates = session.scalars(
        sa.select(File).where(File.user_id == user.id, File.course_id.in_(list(names)), File.superseded_by_id.is_(None))
    ).all()
    if not candidates:
        return []
    added = set(session.scalars(sa.select(CollectionFile.file_id).where(CollectionFile.collection_id == course.id)).all())
    project = _project_of(session, course)
    if project is not None:
        added |= set(session.scalars(sa.select(ProjectFile.file_id).where(ProjectFile.project_id == project.id)).all())
    concepts, concept_df, _ = ensure_concepts(session, user.id)
    own = session.scalars(sa.select(File.id).where(
        File.user_id == user.id, File.course_id == course.id, File.superseded_by_id.is_(None))).all()
    mine = {c for fid in [*own, *added] for c in concepts.get(fid, []) if c not in GENERIC_CONCEPTS}
    scored: list[tuple[float, RelatedFileOut]] = []
    for f in candidates:
        shared = sorted(mine & set(concepts.get(f.id, [])), key=lambda c: concept_df.get(c, 0)) if mine else []
        if mine and not shared and f.id not in added:
            continue
        score = len(shared) + sum(1.0 / (1 + concept_df.get(c, 0)) for c in shared)
        course_id_of = f.course_id
        if course_id_of is None:
            continue
        scored.append((score, RelatedFileOut(id=f.id, filename=f.filename, course_id=course_id_of,
                                             course_name=names[course_id_of], week_no=f.week_no, shared=shared[:5],
                                             in_collection=f.id in added)))
    if mine:
        scored.sort(key=lambda x: (-x[0], x[1].filename))
    else:
        scored.sort(key=lambda x: (x[1].course_name, x[1].week_no or 99, x[1].filename))
    return [r for _, r in scored[:MAX_RELATED_FILES]]
