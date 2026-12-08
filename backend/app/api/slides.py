"""슬라이드별 보기 API(12/8 최재원 '이해 과목은 슬라이드를 한 장씩 넘기며 밑에 필기·녹음·AI 요약').

GET  /api/courses/{course_id}/slides            강의안 PDF 목록과 슬라이드 밑에 붙일 내 필기·녹음 문단
GET  /api/files/{file_id}/slides                이 강의안의 쪽별 AI 설명(쓴 것만)
POST /api/files/{file_id}/slides/explain        보는 쪽 근처의 쪽 글을 보내면 아직 없는 쪽의 설명을 쓴다
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.course_notes import _course, _limits, _raise
from app.api.deps import get_current_user, get_session
from app.api.enrich import get_enrich_client
from app.domain.models import Course, File, SlideExplanation, User
from app.domain.services import course_notes as notes
from app.domain.services import slides as svc
from app.integrations.llm.base import LlmClient

router = APIRouter(tags=["slides"])


class DeckOut(BaseModel):
    file_id: uuid.UUID
    filename: str
    week_no: int | None


class CompanionOut(BaseModel):
    kind: str  # note | transcript | highlight
    file_id: str
    filename: str
    week: int | None
    text: str
    time: str | None
    importance: str | None
    page: int | None
    emphasis: bool


class SlidesOut(BaseModel):
    can_write: bool
    decks: list[DeckOut]
    companions: list[CompanionOut]


class TermOut(BaseModel):
    name: str
    text: str


class ExplanationOut(BaseModel):
    page: int
    summary: str
    text: str  # 마크다운(### 소제목, - 목록, **굵게**, `코드`)
    terms: list[TermOut]


class PageIn(BaseModel):
    page: int = Field(ge=1, le=2000)
    text: str = Field(max_length=20_000)
    hints: list[str] = Field(default_factory=list, max_length=10)
    image: str | None = Field(default=None, max_length=900_000)  # 슬라이드 그림 JPEG(base64)
    before: str = Field(default="", max_length=2_000)
    after: str = Field(default="", max_length=2_000)


class ExplainIn(BaseModel):
    pages: list[PageIn] = Field(max_length=5)


def _ex(rows: list[SlideExplanation]) -> list[ExplanationOut]:
    return [ExplanationOut(page=r.page, summary=r.summary or "", text=r.text, terms=[TermOut(**t) for t in (r.terms or [])])
            for r in rows]


def _deck(session: Session, user: User, file_id: uuid.UUID) -> tuple[File, Course]:
    file = session.get(File, file_id)
    if file is None or file.user_id != user.id or file.course_id is None or not svc.is_pdf(file):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "강의안 PDF가 없습니다"})
    course = session.get(Course, file.course_id)
    if course is None or course.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "과목이 없습니다"})
    return file, course


@router.get("/courses/{course_id}/slides", response_model=SlidesOut)
def course_slides(course_id: uuid.UUID, session: Session = Depends(get_session), user: User = Depends(get_current_user),
                  client: LlmClient | None = Depends(get_enrich_client)) -> SlidesOut:
    course = _course(session, user, course_id)
    return SlidesOut(can_write=client is not None,
                     decks=[DeckOut(**d) for d in svc.decks(session, user, course)],
                     companions=[CompanionOut(**c) for c in svc.companions(session, user, course)])


@router.get("/files/{file_id}/slides", response_model=list[ExplanationOut])
def deck_explanations(file_id: uuid.UUID, session: Session = Depends(get_session),
                      user: User = Depends(get_current_user)) -> list[ExplanationOut]:
    file, _ = _deck(session, user, file_id)
    return _ex(svc.current(svc.explanations(session, file)))


@router.post("/files/{file_id}/slides/explain", response_model=list[ExplanationOut])
def explain_slides(file_id: uuid.UUID, body: ExplainIn, session: Session = Depends(get_session),
                   user: User = Depends(get_current_user),
                   client: LlmClient | None = Depends(get_enrich_client)) -> list[ExplanationOut]:
    file, course = _deck(session, user, file_id)
    if client is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail={"message": "AI 설명을 쓸 수 없는 서버입니다"})
    pages = [svc.PageIn(page=p.page, text=p.text, hints=p.hints, image=p.image, before=p.before, after=p.after)
             for p in body.pages]
    try:
        rows = svc.explain(session, user, course, file, pages, client, _limits(session, user))
    except notes.NoteError as exc:
        raise _raise(exc) from None
    return _ex(rows)
