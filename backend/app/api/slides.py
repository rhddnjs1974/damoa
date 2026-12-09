"""슬라이드별 해설 API. 과목 지도 → 강의안 계획 → 묶음마다 쪽 해설(app/domain/services/slides.py).

GET  /api/courses/{course_id}/slides         강의안 PDF 목록, 곁들일 내 필기·녹음, 과목 지도가 지금 강의안 목록으로 쓰였는지
POST /api/courses/{course_id}/slides/map     과목 지도 쓰기(이미 있으면 그대로)
GET  /api/files/{file_id}/slides             이 강의안 계획(흐름·절·쓰는 묶음)과 쓴 쪽 해설
POST /api/files/{file_id}/slides/plan        모든 쪽 글(그림 위주 쪽은 작은 그림)을 보내 계획 쓰기(이미 있으면 그대로)
POST /api/files/{file_id}/slides/write       묶음 하나의 쪽 글·그림을 보내 해설 쓰기(계획이 없으면 409)
POST /api/files/{file_id}/slides/emphasis    그 주 내 녹음의 교수님 강조를 쪽에 짝짓기(계획이 없으면 409)
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.course_notes import _course, _limits, _raise
from app.api.deps import get_current_user, get_session
from app.api.enrich import get_enrich_client, get_slide_write_client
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
    map_ready: bool  # 과목 지도가 지금 강의안 목록으로 쓰였는지(아니면 계획 전에 /map)
    decks: list[DeckOut]
    companions: list[CompanionOut]


class TermOut(BaseModel):
    name: str
    text: str


class ExplanationOut(BaseModel):
    page: int
    summary: str
    text: str  # 마크다운(### 소제목, - 목록, 1. 목록, **굵게**, `코드`)
    terms: list[TermOut]


class SectionOut(BaseModel):
    title: str
    start: int
    end: int
    goal: str = ""


class PlanOut(BaseModel):
    page_count: int
    title: str
    overview: str
    sections: list[SectionOut]
    chunks: list[list[int]]
    emphasis: dict[str, str] = {}  # 쪽 번호 → 내 녹음에서 교수님이 강조한 것
    needs_emphasis: bool = False  # 내 녹음이 있는데 아직 강조를 짝짓지 않았다(/emphasis)


class DeckGuideOut(BaseModel):
    plan: PlanOut | None
    explanations: list[ExplanationOut]


class PageIn(BaseModel):
    page: int = Field(ge=1, le=2000)
    text: str = Field(max_length=20_000)
    image: str | None = Field(default=None, max_length=900_000)  # 슬라이드 그림 JPEG(base64)


class PlanIn(BaseModel):
    pages: list[PageIn] = Field(max_length=2000)


class WriteIn(BaseModel):
    pages: list[PageIn] = Field(max_length=svc.CHUNK_PAGES)


def _ex(rows: list[SlideExplanation]) -> list[ExplanationOut]:
    return [ExplanationOut(page=r.page, summary=r.summary or "", text=r.text, terms=[TermOut(**t) for t in (r.terms or [])])
            for r in rows]


def _guide(session: Session, user: User, course: Course, file: File) -> DeckGuideOut:
    row = svc.get_plan(session, file)
    plan = svc.plan_out(row, svc.get_map(session, user, course), file,
                        svc.needs_emphasis(session, user, course, file, row))
    return DeckGuideOut(plan=PlanOut(**plan) if plan else None, explanations=_ex(svc.current(svc.explanations(session, file))))


def _need(client: LlmClient | None) -> LlmClient:
    if client is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail={"message": "지금은 해설을 쓸 수 없습니다"})
    return client


def _pages(body: PlanIn | WriteIn) -> list[svc.PageIn]:
    return [svc.PageIn(page=p.page, text=p.text, image=p.image) for p in body.pages]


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
    return SlidesOut(can_write=client is not None, map_ready=svc.map_ready(session, user, course),
                     decks=[DeckOut(**d) for d in svc.decks(session, user, course)],
                     companions=[CompanionOut(**c) for c in svc.companions(session, user, course)])


@router.post("/courses/{course_id}/slides/map", response_model=dict[str, bool])
def course_map(course_id: uuid.UUID, session: Session = Depends(get_session), user: User = Depends(get_current_user),
               client: LlmClient | None = Depends(get_enrich_client)) -> dict[str, bool]:
    course = _course(session, user, course_id)
    try:
        svc.build_map(session, user, course, _need(client), _limits(session, user))
    except notes.NoteError as exc:
        raise _raise(exc) from None
    return {"ready": True}


@router.get("/files/{file_id}/slides", response_model=DeckGuideOut)
def deck_guide(file_id: uuid.UUID, session: Session = Depends(get_session),
               user: User = Depends(get_current_user)) -> DeckGuideOut:
    file, course = _deck(session, user, file_id)
    return _guide(session, user, course, file)


@router.post("/files/{file_id}/slides/plan", response_model=DeckGuideOut)
def deck_plan(file_id: uuid.UUID, body: PlanIn, session: Session = Depends(get_session),
              user: User = Depends(get_current_user),
              client: LlmClient | None = Depends(get_enrich_client)) -> DeckGuideOut:
    file, course = _deck(session, user, file_id)
    try:
        svc.build_plan(session, user, course, file, _pages(body), _need(client), _limits(session, user))
    except notes.NoteError as exc:
        raise _raise(exc) from None
    return _guide(session, user, course, file)


@router.post("/files/{file_id}/slides/write", response_model=DeckGuideOut)
def deck_write(file_id: uuid.UUID, body: WriteIn, session: Session = Depends(get_session),
               user: User = Depends(get_current_user),
               client: LlmClient | None = Depends(get_slide_write_client)) -> DeckGuideOut:
    file, course = _deck(session, user, file_id)
    try:
        svc.write(session, user, course, file, _pages(body), _need(client), _limits(session, user))
    except notes.NoteError as exc:
        raise _raise(exc) from None
    return _guide(session, user, course, file)


@router.post("/files/{file_id}/slides/emphasis", response_model=DeckGuideOut)
def deck_emphasis(file_id: uuid.UUID, session: Session = Depends(get_session), user: User = Depends(get_current_user),
                  client: LlmClient | None = Depends(get_enrich_client)) -> DeckGuideOut:
    file, course = _deck(session, user, file_id)
    try:
        svc.build_emphasis(session, user, course, file, _need(client), _limits(session, user))
    except notes.NoteError as exc:
        raise _raise(exc) from None
    return _guide(session, user, course, file)
