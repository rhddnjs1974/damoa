"""로컬 폴더 후보 API(11/16, 멘토 중간안).

- POST /api/local/preview  고른 폴더의 파일 정보로 후보(이미 있음·새 판·과목/주차 제안)를 돌려준다. 아무것도 저장하지 않는다

승인한 파일은 기존 올리기(/api/files, 배포 서버는 /api/files/register)에 파일마다 승인한 자리(placement)를 붙여 올린다.
설명: app/domain/services/local_folder.py, docs/local-folder.md
"""

from __future__ import annotations

import uuid
from typing import Literal

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_lms
from app.api.files import RankedOut, SuggestionOut
from app.db import get_session
from app.domain.models import Course, LmsConnection, User
from app.domain.services.local_folder import (
    MAX_PREVIEW_CHARS,
    MAX_PREVIEW_ITEMS,
    PreviewItem,
    course_ids,
    millis,
    preview,
)

router = APIRouter(tags=["local-folder"])


class PreviewItemIn(BaseModel):
    key: str = Field(min_length=1, max_length=100)
    filename: str = Field(min_length=1, max_length=500)
    path: str | None = Field(default=None, max_length=2000)
    size: int = Field(ge=0)
    modified_at: int | None = None  # 브라우저의 File.lastModified(밀리초)
    sha256: str = Field(min_length=64, max_length=64)
    # 브라우저가 뽑은 본문 앞부분. 여유를 두고 받되 앞 MAX_PREVIEW_CHARS자만 쓴다
    text: str = Field(default="", max_length=MAX_PREVIEW_CHARS * 2)


class PreviewIn(BaseModel):
    items: list[PreviewItemIn] = Field(max_length=MAX_PREVIEW_ITEMS)


class ExistingOut(BaseModel):
    file_id: uuid.UUID
    filename: str
    course_id: uuid.UUID | None
    course_name: str | None
    week_no: int | None


class PreviewOut(BaseModel):
    key: str
    status: Literal["same", "version", "new"]
    existing: ExistingOut | None
    suggestion: SuggestionOut | None


class PreviewResponse(BaseModel):
    items: list[PreviewOut]


@router.post("/local/preview", response_model=PreviewResponse)
def local_preview(
    body: PreviewIn,
    session: Session = Depends(get_session),
    lms: tuple[User, LmsConnection] = Depends(get_lms),
) -> PreviewResponse:
    user, _ = lms
    if len({i.key for i in body.items}) != len(body.items):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"message": "파일 번호가 겹칩니다"})
    try:
        results = preview(session, user, [
            PreviewItem(i.key, i.filename, i.path, i.size, millis(i.modified_at), i.sha256, i.text) for i in body.items
        ])
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"message": str(exc)}) from None
    names = {
        c.id: c.name
        for c in session.scalars(sa.select(Course).where(Course.id.in_(course_ids(results)))).all()
    } if results else {}
    out: list[PreviewOut] = []
    for r in results:
        existing = None
        if r.existing is not None:
            existing = ExistingOut(file_id=r.existing.id, filename=r.existing.filename, course_id=r.existing.course_id,
                                   course_name=names.get(r.existing.course_id) if r.existing.course_id else None,
                                   week_no=r.existing.week_no)
        suggestion = None
        if r.suggestion is not None:
            s = r.suggestion
            suggestion = SuggestionOut(
                course_id=s.course_id, course_name=s.course_name, week_no=s.week_no, week_reason=s.week_reason,
                confidence=s.confidence, score=s.score, reasons=s.reasons,
                ranking=[RankedOut(course_id=x.course_id, course_name=x.course_name, score=x.score) for x in s.ranking],
            )
        out.append(PreviewOut(key=r.key, status=r.status, existing=existing, suggestion=suggestion))
    session.rollback()  # 읽기만 했다(만에 하나 쌓인 변경이 있어도 남기지 않는다)
    return PreviewResponse(items=out)
