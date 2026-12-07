"""과목 화면 '시험 대비' API(12/4 김민성 시안, 12/7 최재원 '이대로 만들어', docs/course-exam-prep.md).

GET    /api/courses/{course_id}/exams           시험 목록(처음이면 통합 노트 중간·기말 범위를 옮김)과 eClass·달력에서 찾은 시험
POST   /api/courses/{course_id}/exams           {name, kind, week_from, week_to, exam_date?} 시험 더하기
PATCH  /api/exams/{exam_id}                     이름·범위·날짜 고치기(중간·기말이면 통합 노트 범위도 고침)
DELETE /api/exams/{exam_id}
GET    /api/courses/{course_id}/cards           오른쪽 열에 내가 더한 칸
POST   /api/courses/{course_id}/cards           {kind, title, body?, items?} 칸 만들기
POST   /api/courses/{course_id}/cards/import    {kind, title, text, source} Quizlet·Anki·CSV에서 내보낸 글로 칸 만들기
PATCH  /api/cards/{card_id}                     {title?, body?, items?}
DELETE /api/cards/{card_id}
POST   /api/courses/{course_id}/links           {words} 낱말마다 이 과목이 아닌 내 자료에서 나오는 곳(이전 과목과 연결 보기)
GET    /api/courses/{course_id}/summaries       '내 요약'으로 올린 파일과 읽은 키워드(키워드마다 이전 과목 연결)
남의 과목·시험·칸은 404.
"""

from __future__ import annotations

import logging
import uuid
from datetime import date, datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_session
from app.domain.models import Course, CourseCard, CourseExam, User
from app.domain.services import exam_prep as svc
from app.domain.services.metrics import log_event

router = APIRouter(tags=["exam-prep"])
logger = logging.getLogger(__name__)

ExamKind = Literal["midterm", "final", "other"]
CardKind = Literal["vocab", "formula", "flashcard", "quiz", "link", "memo"]


class ExamOut(BaseModel):
    id: uuid.UUID
    kind: str
    name: str
    week_from: int
    week_to: int
    exam_date: date | None
    exam_week: int | None  # 시험 날짜의 주차(날짜가 없으면 None)
    range_start: date | None  # 범위 첫 주 월요일
    range_end: date | None  # 범위 끝 주 일요일


class HintOut(BaseModel):
    kind: str
    name: str
    title: str
    source: str  # calendar | eclass_event | eclass_notice
    exam_date: date | None
    week: int | None
    url: str | None


class ExamsOut(BaseModel):
    has_weeks: bool
    exams: list[ExamOut]
    hints: list[HintOut]


class ExamIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    kind: ExamKind = "other"
    week_from: int = Field(ge=1, le=svc.MAX_WEEK)
    week_to: int = Field(ge=1, le=svc.MAX_WEEK)
    exam_date: date | None = None


class ExamPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=40)
    kind: ExamKind | None = None
    week_from: int | None = Field(default=None, ge=1, le=svc.MAX_WEEK)
    week_to: int | None = Field(default=None, ge=1, le=svc.MAX_WEEK)
    exam_date: date | None = None


class CardItem(BaseModel):
    front: str = Field(default="", max_length=svc.ITEM_CHARS)
    back: str = Field(default="", max_length=svc.ITEM_CHARS)


class CardOut(BaseModel):
    id: uuid.UUID
    kind: str
    title: str
    body: str
    items: list[CardItem]
    source: str
    created_at: datetime


class CardIn(BaseModel):
    kind: CardKind
    title: str = Field(min_length=1, max_length=80)
    body: str = Field(default="", max_length=svc.BODY_CHARS)
    items: list[CardItem] = Field(default_factory=list, max_length=svc.MAX_ITEMS)


class CardImportIn(BaseModel):
    kind: CardKind
    title: str = Field(min_length=1, max_length=80)
    text: str = Field(min_length=1, max_length=200_000)
    source: Literal["quizlet", "anki", "csv"] = "quizlet"


class CardPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=80)
    body: str | None = Field(default=None, max_length=svc.BODY_CHARS)
    items: list[CardItem] | None = Field(default=None, max_length=svc.MAX_ITEMS)


class LinksIn(BaseModel):
    words: list[str] = Field(default_factory=list, max_length=200)


class LinkOut(BaseModel):
    file_id: uuid.UUID
    filename: str
    course_id: uuid.UUID
    course_name: str
    term_name: str | None
    same_term: bool
    kind: str
    snippet: str


class KeywordOut(BaseModel):
    word: str
    links: list[LinkOut]


class SummaryOut(BaseModel):
    file_id: uuid.UUID
    filename: str
    created_at: datetime
    has_text: bool
    keywords: list[KeywordOut]


def _course(session: Session, user: User, course_id: uuid.UUID) -> Course:
    course = session.get(Course, course_id)
    if course is None or course.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "과목이 없습니다"})
    return course


def _raise(exc: svc.PrepError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail={"message": exc.message})


def _log(session: Session, user: User, name: str, props: dict[str, Any]) -> None:
    try:
        log_event(session, name, user_id=user.id, props=props)  # 개수·종류만(글·이름은 남기지 않음)
        session.commit()
    except Exception:  # noqa: BLE001
        session.rollback()
        logger.warning("시험 대비 사용 기록을 남기지 못함")


def _exam_out(session: Session, user: User, course: Course, e: CourseExam, first: Any) -> ExamOut:
    from app.domain.services.course_weeks import week_of_day, week_range

    a = week_range(first, e.week_from)
    b = week_range(first, e.week_to)
    return ExamOut(id=e.id, kind=e.kind, name=e.name, week_from=e.week_from, week_to=e.week_to, exam_date=e.exam_date,
                   exam_week=week_of_day(first, e.exam_date) if e.exam_date else None,
                   range_start=a.start if a else None, range_end=b.end if b else None)


def _exams_out(session: Session, user: User, course: Course) -> ExamsOut:
    exams = svc.list_exams(session, user, course)
    session.commit()
    first = svc._week_start(session, user, course)
    return ExamsOut(has_weeks=not course.is_user_made, exams=[_exam_out(session, user, course, e, first) for e in exams],
                    hints=[HintOut(**h.__dict__) for h in svc.exam_hints(session, user, course)])


@router.get("/courses/{course_id}/exams", response_model=ExamsOut)
def get_exams(course_id: uuid.UUID, session: Session = Depends(get_session),
              user: User = Depends(get_current_user)) -> ExamsOut:
    return _exams_out(session, user, _course(session, user, course_id))


@router.post("/courses/{course_id}/exams", response_model=ExamsOut, status_code=status.HTTP_201_CREATED)
def add_exam(course_id: uuid.UUID, body: ExamIn, session: Session = Depends(get_session),
             user: User = Depends(get_current_user)) -> ExamsOut:
    course = _course(session, user, course_id)
    try:
        svc.create_exam(session, user, course, name=body.name, kind=body.kind, week_from=body.week_from,
                        week_to=body.week_to, exam_date=body.exam_date)
    except svc.PrepError as exc:
        session.rollback()
        raise _raise(exc) from None
    session.commit()
    _log(session, user, "exam.added", {"kind": body.kind, "weeks": body.week_to - body.week_from + 1,
                                       "dated": body.exam_date is not None})
    return _exams_out(session, user, course)


def _own_exam(session: Session, user: User, exam_id: uuid.UUID) -> tuple[CourseExam, Course]:
    exam = session.get(CourseExam, exam_id)
    if exam is None or exam.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "시험이 없습니다"})
    return exam, _course(session, user, exam.course_id)


@router.patch("/exams/{exam_id}", response_model=ExamsOut)
def edit_exam(exam_id: uuid.UUID, body: ExamPatch, session: Session = Depends(get_session),
              user: User = Depends(get_current_user)) -> ExamsOut:
    exam, course = _own_exam(session, user, exam_id)
    try:
        svc.update_exam(session, user, course, exam, body.model_dump(exclude_unset=True))
    except svc.PrepError as exc:
        session.rollback()
        raise _raise(exc) from None
    session.commit()
    _log(session, user, "exam.edited", {"fields": sorted(body.model_dump(exclude_unset=True))})
    return _exams_out(session, user, course)


@router.delete("/exams/{exam_id}", response_model=ExamsOut)
def remove_exam(exam_id: uuid.UUID, session: Session = Depends(get_session),
                user: User = Depends(get_current_user)) -> ExamsOut:
    exam, course = _own_exam(session, user, exam_id)
    svc.delete_exam(session, user, course, exam)
    session.commit()
    return _exams_out(session, user, course)


def _card_out(c: CourseCard) -> CardOut:
    return CardOut(id=c.id, kind=c.kind, title=c.title, body=c.body or "", items=[CardItem(**i) for i in c.items or []],
                   source=c.source, created_at=c.created_at)


@router.get("/courses/{course_id}/cards", response_model=list[CardOut])
def get_cards(course_id: uuid.UUID, session: Session = Depends(get_session),
              user: User = Depends(get_current_user)) -> list[CardOut]:
    course = _course(session, user, course_id)
    return [_card_out(c) for c in svc.list_cards(session, course)]


@router.post("/courses/{course_id}/cards", response_model=CardOut, status_code=status.HTTP_201_CREATED)
def add_card(course_id: uuid.UUID, body: CardIn, session: Session = Depends(get_session),
             user: User = Depends(get_current_user)) -> CardOut:
    course = _course(session, user, course_id)
    try:
        card = svc.create_card(session, user, course, kind=body.kind, title=body.title, body=body.body,
                               items=[i.model_dump() for i in body.items])
    except svc.PrepError as exc:
        session.rollback()
        raise _raise(exc) from None
    session.commit()
    _log(session, user, "card.added", {"kind": body.kind, "items": len(card.items or []), "source": "user"})
    return _card_out(card)


@router.post("/courses/{course_id}/cards/import", response_model=CardOut, status_code=status.HTTP_201_CREATED)
def import_card(course_id: uuid.UUID, body: CardImportIn, session: Session = Depends(get_session),
                user: User = Depends(get_current_user)) -> CardOut:
    course = _course(session, user, course_id)
    try:
        card = svc.import_card(session, user, course, kind=body.kind, title=body.title, text=body.text, source=body.source)
    except svc.PrepError as exc:
        session.rollback()
        raise _raise(exc) from None
    session.commit()
    _log(session, user, "card.added", {"kind": body.kind, "items": len(card.items or []), "source": body.source})
    return _card_out(card)


def _own_card(session: Session, user: User, card_id: uuid.UUID) -> CourseCard:
    card = session.get(CourseCard, card_id)
    if card is None or card.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "칸이 없습니다"})
    return card


@router.patch("/cards/{card_id}", response_model=CardOut)
def edit_card(card_id: uuid.UUID, body: CardPatch, session: Session = Depends(get_session),
              user: User = Depends(get_current_user)) -> CardOut:
    card = _own_card(session, user, card_id)
    changes = body.model_dump(exclude_unset=True)
    if "items" in changes and changes["items"] is not None:
        changes["items"] = [dict(i) for i in changes["items"]]
    try:
        svc.update_card(session, card, changes)
    except svc.PrepError as exc:
        session.rollback()
        raise _raise(exc) from None
    session.commit()
    return _card_out(card)


@router.delete("/cards/{card_id}", status_code=204)
def remove_card(card_id: uuid.UUID, session: Session = Depends(get_session),
                user: User = Depends(get_current_user)) -> Response:
    card = _own_card(session, user, card_id)
    session.delete(card)
    session.commit()
    return Response(status_code=204)


@router.post("/courses/{course_id}/links", response_model=dict[str, list[LinkOut]])
def links(course_id: uuid.UUID, body: LinksIn, session: Session = Depends(get_session),
          user: User = Depends(get_current_user)) -> dict[str, list[LinkOut]]:
    course = _course(session, user, course_id)
    found = svc.term_links(session, user, course, body.words)
    return {w: [LinkOut(**x) for x in xs] for w, xs in found.items()}


@router.get("/courses/{course_id}/summaries", response_model=list[SummaryOut])
def get_summaries(course_id: uuid.UUID, session: Session = Depends(get_session),
                  user: User = Depends(get_current_user)) -> list[SummaryOut]:
    course = _course(session, user, course_id)
    rows = svc.summaries(session, course)
    out: list[SummaryOut] = []
    for f, ft in rows:
        text = (ft.text if ft is not None else "") or ""
        words = svc.summary_keywords(session, user, course, f, text) if text.strip() else []
        found = svc.term_links(session, user, course, words) if words else {}
        out.append(SummaryOut(file_id=f.id, filename=f.filename, created_at=f.created_at, has_text=bool(text.strip()),
                              keywords=[KeywordOut(word=w, links=[LinkOut(**x) for x in found.get(w, [])]) for w in words]))
    session.commit()
    return out
