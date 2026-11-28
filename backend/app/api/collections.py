"""모음 API(11/29). 11/28 팀 회의 '과목·프로젝트 말고도 여러 가지를 담기', 최재원 선택 '종류 몇 개 + 자유 모음 둘 다'.

모음은 과목 표(courses)의 한 행이다(kind=COLLECTION, source=MANUAL, 학기·주차·eClass id 없음). 프로젝트 과목과 달리
포트폴리오 내용(projects 행), 기간, 상태가 없고 종류(collection_type)만 있다. 과목 화면·파일 옮기기·자동 분류·검색은
과목과 같은 길을 쓴다(app/api/courses.py, app/domain/classify/loader.py collection_candidate).

POST   /api/collections        만들기(이름, 종류). 같은 이름의 모음이 이미 있으면 400
PATCH  /api/collections/{id}   이름·종류 바꾸기
DELETE /api/collections/{id}   지우기. 넣어 둔 파일은 지우지 않고 '분류 안 된 파일'로 돌아간다(프로젝트 지우기와 같음)
목록은 GET /api/terms의 collections에 함께 준다(과목 고르기가 한 번에 읽게).
"""

from __future__ import annotations

import uuid

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db import get_session
from app.domain.models import CollectionType, Course, CourseKind, File, Source, User

router = APIRouter(tags=["collections"])

# 한 사람이 만들 수 있는 모음 수(정한 값). 사이드바와 과목 고르기가 길어지지 않게
MAX_COLLECTIONS = 50

COLLECTION_TYPE_LABEL: dict[CollectionType, str] = {
    CollectionType.STUDY: "개인 공부",
    CollectionType.EXAM: "자격증·시험",
    CollectionType.CLUB: "동아리",
    CollectionType.ACTIVITY: "대외활동",
    CollectionType.CAREER: "취업 준비",
    CollectionType.OTHER: "기타",
}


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
    course = session.get(Course, course_id)
    if course is None or course.user_id != user.id or course.kind != CourseKind.COLLECTION:
        raise _bad("모음이 없습니다", status.HTTP_404_NOT_FOUND)
    return course


def _check_name(session: Session, user: User, name: str, except_id: uuid.UUID | None = None) -> str:
    name = " ".join(name.split())
    if not name:
        raise _bad("이름을 넣어 주세요")
    same = session.scalar(
        sa.select(Course.id).where(
            Course.user_id == user.id, Course.kind == CourseKind.COLLECTION, sa.func.lower(Course.name) == name.lower(),
            *([Course.id != except_id] if except_id is not None else []),
        ).limit(1)
    )
    if same is not None:
        raise _bad("같은 이름의 모음이 이미 있습니다")
    return name


@router.post("/collections", response_model=CollectionOut, status_code=status.HTTP_201_CREATED)
def create_collection(
    body: CollectionIn, session: Session = Depends(get_session), user: User = Depends(get_current_user)
) -> CollectionOut:
    have = session.scalar(
        sa.select(sa.func.count()).select_from(Course).where(Course.user_id == user.id, Course.kind == CourseKind.COLLECTION)
    ) or 0
    if have >= MAX_COLLECTIONS:
        raise _bad(f"모음은 {MAX_COLLECTIONS}개까지 만들 수 있습니다")
    course = Course(
        user_id=user.id, source=Source.MANUAL, kind=CourseKind.COLLECTION, collection_type=body.type,
        name=_check_name(session, user, body.name),
    )
    session.add(course)
    session.commit()
    return collection_out(course)


@router.patch("/collections/{course_id}", response_model=CollectionOut)
def patch_collection(
    course_id: uuid.UUID, body: CollectionPatch, session: Session = Depends(get_session),
    user: User = Depends(get_current_user),
) -> CollectionOut:
    course = _own_collection(session, user, course_id)
    if body.name is not None:
        course.name = _check_name(session, user, body.name, except_id=course.id)
    if body.type is not None:
        course.collection_type = body.type
    session.commit()
    count = session.scalar(
        sa.select(sa.func.count()).select_from(File).where(File.course_id == course.id, File.superseded_by_id.is_(None))
    ) or 0
    return collection_out(course, int(count))


@router.delete("/collections/{course_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_collection(
    course_id: uuid.UUID, session: Session = Depends(get_session), user: User = Depends(get_current_user)
) -> Response:
    """모음을 지운다. 넣어 둔 파일은 그대로 두고 과목 칸만 비운다('분류 안 된 파일'). 모음에 만든 AI 산출물은 함께 지워진다
    (artifacts.course_id CASCADE, 프로젝트 지우기와 같음)."""
    course = _own_collection(session, user, course_id)
    session.execute(sa.update(File).where(File.course_id == course.id).values(course_id=None, week_no=None))
    session.delete(course)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
