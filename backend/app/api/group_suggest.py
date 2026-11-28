"""분류 안 된 파일 묶음 제안 API(11/28 팀 회의 결정). 계산은 app/domain/services/group_suggest.py, 설명은 docs/classification.md.

GET  /api/group-suggestions            분류 안 된 파일 묶음 제안(이름 후보, 이유 한 줄, 파일 목록). 아무것도 만들지 않는다
POST /api/group-suggestions/project    고른 이름으로 프로젝트 과목을 만들고 고른 파일을 옮긴다(한 트랜잭션)

'이 제안 숨기기'는 서버에 저장하지 않는다(화면이 브라우저 localStorage에 묶음 열쇠를 둔다. 마이그레이션 없음).
"""

from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db import get_session
from app.domain.models import CollectionType, ProjectKind, ProjectScope, User
from app.domain.services.group_suggest import (
    create_group_collection,
    MAX_CREATE_FILES,
    MIN_GROUP_FILES,
    GroupProjectError,
    create_group_project,
    suggest_groups,
)

router = APIRouter(tags=["group-suggest"])


class GroupFileOut(BaseModel):
    id: uuid.UUID
    filename: str
    created_at: datetime
    modified_at: datetime | None
    why: str


class GroupSuggestionOut(BaseModel):
    key: str
    basis: str  # name / concepts / session
    reason: str
    names: list[str]
    files: list[GroupFileOut]


class GroupSuggestionsOut(BaseModel):
    groups: list[GroupSuggestionOut]
    pool: int  # 살펴본 분류 안 된 파일 수
    elapsed_ms: float  # 서버 계산 시간(개념을 새로 뽑은 경우 포함)
    min_files: int
    concepts: str  # ready / filled / skipped(본문이 많아 저장된 개념만 씀)


class GroupProjectIn(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    file_ids: list[uuid.UUID] = Field(min_length=1, max_length=MAX_CREATE_FILES)
    kind: ProjectKind | None = None  # 없으면 팀 프로젝트(POST /api/projects와 같은 기본값)
    scope: ProjectScope | None = None  # 없으면 기본 규칙(default_scope)
    removed_count: int | None = Field(default=None, ge=0, le=10_000)  # 제안에서 뺀 파일 수(사용 기록에만)


class GroupProjectOut(BaseModel):
    project_id: uuid.UUID
    course_id: uuid.UUID
    title: str
    moved: int


@router.get("/group-suggestions", response_model=GroupSuggestionsOut)
def group_suggestions(session: Session = Depends(get_session), user: User = Depends(get_current_user)) -> GroupSuggestionsOut:
    result = suggest_groups(session, user.id)
    return GroupSuggestionsOut(
        groups=[
            GroupSuggestionOut(
                key=g.key, basis=g.basis, reason=g.reason, names=g.names,
                files=[GroupFileOut(id=f.id, filename=f.filename, created_at=f.created_at, modified_at=f.modified_at, why=f.why)
                       for f in g.files],
            )
            for g in result.groups
        ],
        pool=result.pool, elapsed_ms=result.elapsed_ms, min_files=MIN_GROUP_FILES, concepts=result.concepts,
    )


@router.post("/group-suggestions/project", response_model=GroupProjectOut, status_code=status.HTTP_201_CREATED)
def create_from_group(
    body: GroupProjectIn, session: Session = Depends(get_session), user: User = Depends(get_current_user)
) -> GroupProjectOut:
    try:
        project, moved = create_group_project(session, user, body.title, body.file_ids, kind=body.kind, scope=body.scope,
                                              removed_count=body.removed_count)
    except GroupProjectError as exc:
        raise HTTPException(status_code=exc.status, detail={"message": str(exc)}) from None
    return GroupProjectOut(project_id=project.id, course_id=project.course_id, title=project.title, moved=moved)


class GroupCollectionIn(BaseModel):
    """11/29 묶음으로 모음 만들기(프로젝트로 만들지 않는 분류)."""

    title: str = Field(min_length=1, max_length=255)
    file_ids: list[uuid.UUID] = Field(min_length=1, max_length=MAX_CREATE_FILES)
    type: CollectionType = CollectionType.OTHER
    removed_count: int | None = Field(default=None, ge=0, le=10_000)


class GroupCollectionOut(BaseModel):
    course_id: uuid.UUID
    title: str
    moved: int


@router.post("/group-suggestions/collection", response_model=GroupCollectionOut, status_code=status.HTTP_201_CREATED)
def create_collection_from_group(
    body: GroupCollectionIn, session: Session = Depends(get_session), user: User = Depends(get_current_user)
) -> GroupCollectionOut:
    try:
        course, moved = create_group_collection(session, user, body.title, body.file_ids, collection_type=body.type,
                                                removed_count=body.removed_count)
    except GroupProjectError as exc:
        raise HTTPException(status_code=exc.status, detail={"message": str(exc)}) from None
    return GroupCollectionOut(course_id=course.id, title=course.name, moved=moved)
