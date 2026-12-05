"""과목 통합 노트 API(12/4 단권화, 12/5 자동 정리, docs/course-notes.md).

GET    /api/courses/{course_id}/notes            학기 노트(없으면 만들고, 12/4 중간·기말 노트는 옮김)와 자동 정리 까닭
PUT    /api/courses/{course_id}/notes/ranges     {midterm: [from, to] | null, final: …} 시험 범위(보기 필터)
POST   /api/courses/{course_id}/notes/auto       새 자료가 있으면 버튼 없이 정리 시작(없으면 그대로 돌려줌).
                                                 ?force=true는 사용자가 누른 '새 자료 더하기'(지난 학기 과목도)
POST   /api/courses/{course_id}/notes/write      처음 쓰기·전체 다시 정리 시작(근거 모으기, AI 부르지 않음)
POST   /api/courses/{course_id}/notes/step       한 걸음 쓰기(화면이 다 될 때까지 다시 부름. 다른 곳이 쓰는 중이면 그대로)
GET    /api/courses/{course_id}/notes/earlier    단원마다 지난 학기 다른 과목의 비슷한 자료(12/5)
GET    /api/notes/pending                        버튼 없이 정리할 과목 목록(화면이 돌면서 정리)
PATCH  /api/note-blocks/{block_id}               {text, via: hand|chat} 문단 고치기
POST   /api/note-blocks/{block_id}/chat          {selection, message, history} 고른 부분을 AI와 고치기(고친 안은 반영 전)
DELETE /api/note-blocks/{block_id}               문단 지우기
POST   /api/note-sections/{section_id}/blocks    {text, origin: pasted|user} 바깥 AI 답 붙여넣기·직접 쓰기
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
from app.api.enrich import get_enrich_client
from app.config import settings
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
    edit_via: str | None
    sources: list[dict[str, Any]]
    badges: list[dict[str, Any]]
    refs: list[dict[str, Any]]


class SectionOut(BaseModel):
    id: uuid.UUID
    title: str
    week_from: int | None
    week_to: int | None
    terms: list[dict[str, Any]]
    formulas: list[dict[str, Any]]
    blocks: list[BlockOut]


class NoteOut(BaseModel):
    ranges: dict[str, list[int]] | None
    status: str
    error: str | None
    written_at: datetime | None
    steps_done: int
    steps_total: int
    mode: str | None  # 쓰는 중이면 full(처음·전체) | add(자료 더하기)
    busy: bool  # 다른 요청이 지금 쓰는 중
    files: int
    stale: int
    auto: str | None  # 버튼 없이 정리할 까닭: first | add | resume
    past: bool  # 지난 학기 과목(자동으로 쓰지 않음)
    last_change: dict[str, Any] | None
    sections: list[SectionOut]


class NotesOut(BaseModel):
    can_write: bool
    note: NoteOut


class RangesIn(BaseModel):
    midterm: list[int] | None = Field(default=None, min_length=2, max_length=2)
    final: list[int] | None = Field(default=None, min_length=2, max_length=2)


class BlockIn(BaseModel):
    text: str = Field(min_length=1, max_length=20_000)
    via: Literal["hand", "chat"] = "hand"


class NewBlockIn(BaseModel):
    text: str = Field(min_length=1, max_length=20_000)
    origin: Literal["pasted", "user"] = "pasted"


class ChatTurn(BaseModel):
    role: Literal["user", "ai"]
    text: str = Field(max_length=4_000)


class ChatIn(BaseModel):
    selection: str = Field(default="", max_length=4_000)
    message: str = Field(min_length=1, max_length=2_000)
    history: list[ChatTurn] = Field(default_factory=list, max_length=40)


class ChatOut(BaseModel):
    reply: str
    proposal: str | None


class PendingOut(BaseModel):
    course_id: uuid.UUID
    course_name: str
    reason: str


def _limits(session: Session, user: User) -> svc.NoteLimits:
    from app.api.ai_tools import demo_reserve_for

    return svc.NoteLimits(daily=settings.NOTES_DAILY, monthly_budget_usd=settings.AI_MONTHLY_BUDGET_USD,
                          reserve_usd=demo_reserve_for(session, user))


def _course(session: Session, user: User, course_id: uuid.UUID) -> Course:
    course = session.get(Course, course_id)
    if course is None or course.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "과목이 없습니다"})
    return course


def _note(session: Session, user: User, course: Course) -> CourseNote:
    note = svc.get_or_create(session, user, course)
    session.commit()
    return note


def _block_out(b: NoteBlock) -> BlockOut:
    return BlockOut(id=b.id, text=b.text, origin=b.origin, edited=b.edited, edit_via=b.edit_via, sources=b.sources or [],
                    badges=svc.shown_badges(b), refs=b.refs or [])


def _out(session: Session, user: User, course: Course, note: CourseNote) -> NoteOut:
    st = svc.state(session, user, course, note)
    return NoteOut(
        ranges=note.ranges, status=note.status, error=note.error, written_at=note.written_at, steps_done=note.steps_done,
        steps_total=note.steps_total, mode=(note.plan or {}).get("mode") if note.status == "writing" else None,
        busy=svc.is_busy(note), files=st.files, stale=st.stale, auto=svc.auto_reason(session, user, course, note, st),
        past=svc.is_past_course(session, user, course), last_change=note.last_change,
        sections=[SectionOut(id=s.id, title=s.title, week_from=s.week_from, week_to=s.week_to, terms=s.terms or [],
                             formulas=s.formulas or [], blocks=[_block_out(b) for b in blocks])
                  for s, blocks in st.sections],
    )


def _raise(exc: svc.NoteError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail={"message": exc.message})


def _log(session: Session, user: User, name: str, props: dict[str, Any]) -> None:
    try:
        log_event(session, name, user_id=user.id, props=props)  # 개수·까닭만(본문·이름은 남기지 않음)
        session.commit()
    except Exception:  # noqa: BLE001
        session.rollback()
        logger.warning("통합 노트 사용 기록을 남기지 못함")


@router.get("/courses/{course_id}/notes", response_model=NotesOut)
def get_note(course_id: uuid.UUID, session: Session = Depends(get_session), user: User = Depends(get_current_user),
             client: LlmClient | None = Depends(get_enrich_client)) -> NotesOut:
    course = _course(session, user, course_id)
    note = _note(session, user, course)
    return NotesOut(can_write=client is not None, note=_out(session, user, course, note))


@router.put("/courses/{course_id}/notes/ranges", response_model=NoteOut)
def set_ranges(course_id: uuid.UUID, body: RangesIn, session: Session = Depends(get_session),
               user: User = Depends(get_current_user)) -> NoteOut:
    course = _course(session, user, course_id)
    note = _note(session, user, course)
    try:
        svc.set_ranges(session, note, {"midterm": body.midterm, "final": body.final})
    except svc.NoteError as exc:
        raise _raise(exc) from None
    return _out(session, user, course, note)


@router.post("/courses/{course_id}/notes/auto", response_model=NoteOut)
def start_auto(course_id: uuid.UUID, force: bool = False, session: Session = Depends(get_session),
               user: User = Depends(get_current_user), client: LlmClient | None = Depends(get_enrich_client)) -> NoteOut:
    course = _course(session, user, course_id)
    note = _note(session, user, course)
    if force and client is None:
        raise HTTPException(status_code=503, detail={"message": "AI가 꺼져 있어 노트를 쓸 수 없습니다"})
    try:
        started = svc.start_auto(session, user, course, note, can_call=client is not None, force=force)
    except svc.NoteError as exc:
        session.commit()
        raise _raise(exc) from None
    if started is not None and started.status == "writing" and started.steps_done == 0:
        _log(session, user, "notes.auto_started", {"mode": (started.plan or {}).get("mode"), "force": force,
                                                   "new": len((started.plan or {}).get("new") or [])})
    return _out(session, user, course, note)


@router.post("/courses/{course_id}/notes/write", response_model=NoteOut)
def start_write(course_id: uuid.UUID, session: Session = Depends(get_session),
                user: User = Depends(get_current_user), client: LlmClient | None = Depends(get_enrich_client)) -> NoteOut:
    course = _course(session, user, course_id)
    note = _note(session, user, course)
    rewrite = note.written_at is not None
    try:
        svc.start(session, user, course, note, can_call=client is not None)
    except svc.NoteError as exc:
        session.commit()
        raise _raise(exc) from None
    _log(session, user, "notes.write_started", {"rewrite": rewrite, "steps": note.steps_total,
                                                "evidence": len((note.plan or {}).get("evidence") or [])})
    return _out(session, user, course, note)


@router.post("/courses/{course_id}/notes/step", response_model=NoteOut)
def write_step(course_id: uuid.UUID, session: Session = Depends(get_session),
               user: User = Depends(get_current_user), client: LlmClient | None = Depends(get_enrich_client)) -> NoteOut:
    course = _course(session, user, course_id)
    note = _note(session, user, course)
    if client is None:
        raise HTTPException(status_code=503, detail={"message": "AI가 꺼져 있어 노트를 쓸 수 없습니다"})
    mode = (note.plan or {}).get("mode")
    try:
        note = svc.step(session, user, course, note, client, limits=_limits(session, user))
    except svc.NoteError as exc:
        raise _raise(exc) from None
    if note.status == "done" and note.last_change and note.steps_done >= note.steps_total:
        _log(session, user, "notes.written", {"mode": mode, "steps": note.steps_total,
                                              "files": (note.last_change or {}).get("file_count")})
    return _out(session, user, course, note)


class EarlierOut(BaseModel):
    file_id: uuid.UUID
    filename: str
    course_name: str | None
    term_name: str
    shared: list[str]
    from_file_id: uuid.UUID


@router.get("/courses/{course_id}/notes/earlier", response_model=dict[str, list[EarlierOut]])
def earlier(course_id: uuid.UUID, session: Session = Depends(get_session),
            user: User = Depends(get_current_user)) -> dict[str, list[EarlierOut]]:
    """단원 id마다 지난 학기 다른 과목의 비슷한 자료(노트 글에는 넣지 않고 화면에서 단원 옆에 작게 보임)."""
    course = _course(session, user, course_id)
    note = _note(session, user, course)
    st = svc.state(session, user, course, note)
    return {k: [EarlierOut(**x) for x in v] for k, v in svc.earlier_materials(session, user, course, st).items()}


@router.get("/notes/pending", response_model=list[PendingOut])
def pending(session: Session = Depends(get_session), user: User = Depends(get_current_user),
            client: LlmClient | None = Depends(get_enrich_client)) -> list[PendingOut]:
    if client is None:
        return []
    return [PendingOut(course_id=c.id, course_name=c.name, reason=r) for c, r in svc.pending_courses(session, user)]


def _own_block(session: Session, user: User, block_id: uuid.UUID) -> tuple[NoteBlock, CourseNote]:
    block = session.get(NoteBlock, block_id)
    sec = session.get(NoteSection, block.section_id) if block else None
    note = session.get(CourseNote, sec.note_id) if sec else None
    if block is None or note is None or note.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "문단이 없습니다"})
    return block, note


@router.patch("/note-blocks/{block_id}", response_model=BlockOut)
def edit_block(block_id: uuid.UUID, body: BlockIn, session: Session = Depends(get_session),
               user: User = Depends(get_current_user)) -> BlockOut:
    block, _ = _own_block(session, user, block_id)
    try:
        svc.edit_block(session, block, body.text, body.via)
    except svc.NoteError as exc:
        raise _raise(exc) from None
    _log(session, user, "notes.chat_applied" if body.via == "chat" else "notes.block_edited", {"origin": block.origin})
    return _block_out(block)


@router.post("/note-blocks/{block_id}/chat", response_model=ChatOut)
def chat(block_id: uuid.UUID, body: ChatIn, session: Session = Depends(get_session), user: User = Depends(get_current_user),
         client: LlmClient | None = Depends(get_enrich_client)) -> ChatOut:
    block, note = _own_block(session, user, block_id)
    if client is None:
        raise HTTPException(status_code=503, detail={"message": "AI가 꺼져 있어 대화할 수 없습니다"})
    course = _course(session, user, note.course_id)
    try:
        ans = svc.chat(session, user, course, block, client, selection=body.selection, message=body.message,
                       history=[h.model_dump() for h in body.history], limits=_limits(session, user))
    except svc.NoteError as exc:
        raise _raise(exc) from None
    _log(session, user, "notes.chat_asked", {"turn": len(body.history) // 2 + 1, "proposal": ans.proposal is not None,
                                             "selected": bool(body.selection.strip())})
    return ChatOut(reply=ans.reply, proposal=ans.proposal)


@router.delete("/note-blocks/{block_id}", status_code=204)
def delete_block(block_id: uuid.UUID, session: Session = Depends(get_session),
                 user: User = Depends(get_current_user)) -> Response:
    block, _ = _own_block(session, user, block_id)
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
    return _block_out(block)
