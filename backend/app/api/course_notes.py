"""과목 통합 노트 API(12/4, docs/course-notes.md).

GET    /api/courses/{course_id}/notes                     노트 범위들과 내용(없으면 빈 노트를 만들어 돌려줌)
PUT    /api/courses/{course_id}/notes/{scope}/range       {week_from, week_to} 시험 범위(주차) 고치기
POST   /api/courses/{course_id}/notes/{scope}/write       쓰기·다시 쓰기 시작(근거 모으기, AI 부르지 않음)
POST   /api/courses/{course_id}/notes/{scope}/step        묶음 하나 쓰기(화면이 다 될 때까지 다시 부름)
GET    /api/courses/{course_id}/notes/{scope}/earlier     단원마다 지난 학기 다른 과목의 비슷한 자료(12/5)
PATCH  /api/note-blocks/{block_id}                        {text} 문단 고치기
DELETE /api/note-blocks/{block_id}                        문단 지우기
POST   /api/note-sections/{section_id}/blocks             {text, origin: pasted|user} 바깥 AI 답 붙여넣기·직접 쓰기
남의 과목·노트는 404.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_session
from app.api.enrich import _limits, get_enrich_client
from app.domain.models import Course, CourseNote, NoteBlock, NoteSection, User
from app.domain.services import course_notes as svc
from app.domain.services.metrics import log_event
from app.integrations.llm.base import LlmClient

router = APIRouter(tags=["course-notes"])
logger = logging.getLogger(__name__)


class BlockOut(BaseModel):
    id: uuid.UUID
    text: str
    origin: str
    edited: bool
    sources: list[dict[str, Any]]
    badges: list[dict[str, Any]]
    refs: list[dict[str, Any]]


class SectionOut(BaseModel):
    id: uuid.UUID
    title: str
    week_from: int | None
    week_to: int | None
    blocks: list[BlockOut]


class NoteOut(BaseModel):
    scope: str
    label: str
    week_from: int | None
    week_to: int | None
    status: str
    error: str | None
    written_at: datetime | None
    steps_done: int
    steps_total: int
    files_in_range: int
    stale: int
    undated: int
    sections: list[SectionOut]


class NotesOut(BaseModel):
    can_write: bool
    notes: list[NoteOut]


class RangeIn(BaseModel):
    week_from: int = Field(ge=1, le=svc.MAX_WEEK)
    week_to: int = Field(ge=1, le=svc.MAX_WEEK)


class BlockIn(BaseModel):
    text: str = Field(min_length=1, max_length=20_000)


class NewBlockIn(BlockIn):
    origin: Literal["pasted", "user"] = "pasted"


def _course(session: Session, user: User, course_id: uuid.UUID) -> Course:
    course = session.get(Course, course_id)
    if course is None or course.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "과목이 없습니다"})
    return course


def _note(session: Session, user: User, course: Course, scope: str) -> CourseNote:
    try:
        return svc.get_or_create(session, user, course, scope)
    except svc.NoteError as exc:
        raise HTTPException(status_code=exc.status, detail={"message": exc.message}) from None


def _out(session: Session, user: User, course: Course, note: CourseNote) -> NoteOut:
    st = svc.state(session, user, course, note)
    return NoteOut(
        scope=note.scope, label=svc.SCOPE_LABEL[note.scope], week_from=note.week_from, week_to=note.week_to,
        status=note.status, error=note.error, written_at=note.written_at, steps_done=note.steps_done,
        steps_total=note.steps_total, files_in_range=st.files_in_range, stale=st.stale, undated=st.undated,
        sections=[SectionOut(id=s.id, title=s.title, week_from=s.week_from, week_to=s.week_to,
                             blocks=[BlockOut(id=b.id, text=b.text, origin=b.origin, edited=b.edited, sources=b.sources or [],
                                              badges=svc.shown_badges(b), refs=b.refs or []) for b in blocks])
                  for s, blocks in st.sections],
    )


def _raise(exc: svc.NoteError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail={"message": exc.message})


def _log(session: Session, user: User, name: str, props: dict[str, Any]) -> None:
    try:
        log_event(session, name, user_id=user.id, props=props)  # 개수·범위만(본문·이름은 남기지 않음)
        session.commit()
    except Exception:  # noqa: BLE001
        session.rollback()
        logger.warning("통합 노트 사용 기록을 남기지 못함")


@router.get("/courses/{course_id}/notes", response_model=NotesOut)
def list_notes(course_id: uuid.UUID, session: Session = Depends(get_session), user: User = Depends(get_current_user),
               client: LlmClient | None = Depends(get_enrich_client)) -> NotesOut:
    course = _course(session, user, course_id)
    notes = [_note(session, user, course, scope) for scope in svc.scopes_for(course)]
    session.commit()
    return NotesOut(can_write=client is not None, notes=[_out(session, user, course, n) for n in notes])


@router.put("/courses/{course_id}/notes/{scope}/range", response_model=NoteOut)
def set_range(course_id: uuid.UUID, scope: str, body: RangeIn, session: Session = Depends(get_session),
              user: User = Depends(get_current_user)) -> NoteOut:
    course = _course(session, user, course_id)
    note = _note(session, user, course, scope)
    try:
        svc.set_range(session, note, body.week_from, body.week_to)
    except svc.NoteError as exc:
        raise _raise(exc) from None
    return _out(session, user, course, note)


@router.post("/courses/{course_id}/notes/{scope}/write", response_model=NoteOut)
def start_write(course_id: uuid.UUID, scope: str, session: Session = Depends(get_session),
                user: User = Depends(get_current_user), client: LlmClient | None = Depends(get_enrich_client)) -> NoteOut:
    course = _course(session, user, course_id)
    note = _note(session, user, course, scope)
    rewrite = note.written_at is not None
    try:
        svc.start(session, user, course, note, can_call=client is not None)
    except svc.NoteError as exc:
        session.commit()
        raise _raise(exc) from None
    _log(session, user, "notes.write_started", {"scope": scope, "rewrite": rewrite, "steps": note.steps_total,
                                                "evidence": len((note.plan or {}).get("evidence") or [])})
    return _out(session, user, course, note)


@router.post("/courses/{course_id}/notes/{scope}/step", response_model=NoteOut)
def write_step(course_id: uuid.UUID, scope: str, session: Session = Depends(get_session),
               user: User = Depends(get_current_user), client: LlmClient | None = Depends(get_enrich_client)) -> NoteOut:
    course = _course(session, user, course_id)
    note = _note(session, user, course, scope)
    if client is None:
        raise HTTPException(status_code=503, detail={"message": "AI가 꺼져 있어 노트를 쓸 수 없습니다"})
    try:
        svc.step(session, user, course, note, client, limits=_limits(session, user))
    except svc.NoteError as exc:
        raise _raise(exc) from None
    if note.status == "done":
        _log(session, user, "notes.written", {"scope": scope, "steps": note.steps_total})
    return _out(session, user, course, note)


class EarlierOut(BaseModel):
    file_id: uuid.UUID
    filename: str
    course_name: str | None
    term_name: str
    shared: list[str]
    from_file_id: uuid.UUID


@router.get("/courses/{course_id}/notes/{scope}/earlier", response_model=dict[str, list[EarlierOut]])
def earlier(course_id: uuid.UUID, scope: str, session: Session = Depends(get_session),
            user: User = Depends(get_current_user)) -> dict[str, list[EarlierOut]]:
    """단원 id마다 지난 학기 다른 과목의 비슷한 자료(노트 글에는 넣지 않고 화면에서 단원 옆에 작게 보임)."""
    course = _course(session, user, course_id)
    note = _note(session, user, course, scope)
    st = svc.state(session, user, course, note)
    return {k: [EarlierOut(**x) for x in v] for k, v in svc.earlier_materials(session, user, course, st).items()}


def _own_block(session: Session, user: User, block_id: uuid.UUID) -> NoteBlock:
    block = session.get(NoteBlock, block_id)
    sec = session.get(NoteSection, block.section_id) if block else None
    note = session.get(CourseNote, sec.note_id) if sec else None
    if block is None or note is None or note.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "문단이 없습니다"})
    return block


@router.patch("/note-blocks/{block_id}", response_model=BlockOut)
def edit_block(block_id: uuid.UUID, body: BlockIn, session: Session = Depends(get_session),
               user: User = Depends(get_current_user)) -> BlockOut:
    block = _own_block(session, user, block_id)
    try:
        svc.edit_block(session, block, body.text)
    except svc.NoteError as exc:
        raise _raise(exc) from None
    _log(session, user, "notes.block_edited", {"origin": block.origin})
    return BlockOut(id=block.id, text=block.text, origin=block.origin, edited=block.edited, sources=block.sources or [],
                    badges=svc.shown_badges(block), refs=block.refs or [])


@router.delete("/note-blocks/{block_id}", status_code=204)
def delete_block(block_id: uuid.UUID, session: Session = Depends(get_session),
                 user: User = Depends(get_current_user)) -> Response:
    block = _own_block(session, user, block_id)
    svc.delete_block(session, block)
    return Response(status_code=204)


@router.post("/note-sections/{section_id}/blocks", response_model=BlockOut)
def add_block(section_id: uuid.UUID, body: NewBlockIn, session: Session = Depends(get_session),
              user: User = Depends(get_current_user)) -> BlockOut:
    sec = session.get(NoteSection, section_id)
    note = session.get(CourseNote, sec.note_id) if sec else None
    if sec is None or note is None or note.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "단원이 없습니다"})
    try:
        block = svc.add_block(session, sec, body.text, body.origin)
    except svc.NoteError as exc:
        raise _raise(exc) from None
    _log(session, user, "notes.block_added", {"origin": body.origin})
    return BlockOut(id=block.id, text=block.text, origin=block.origin, edited=block.edited, sources=block.sources or [],
                    badges=svc.shown_badges(block), refs=block.refs or [])
