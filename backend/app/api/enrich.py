"""파일 처리 단계 API(11/26, docs/enrich.md): 필기 인식, 녹음 전사본과 출제 암시, 빈칸 추측, 연관 자료.

배포 서버 함수는 한 번에 300초까지라 필기 인식은 '한 걸음'(사진 한 장, PDF 쪽 묶음 하나)씩 부른다. 화면이 다 될 때까지 다시 부른다.
"""

from __future__ import annotations

import os
import uuid
from datetime import datetime
from pathlib import Path
from typing import Literal

import sqlalchemy as sa
from fastapi import APIRouter, Depends, File as UploadField, HTTPException, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_session, get_storage_dir
from app.config import settings
from app.domain.models import Course, File, FileText, LectureHighlight, User, utcnow
from app.domain.services import enrich as svc
from app.domain.services.metrics import log_event
from app.domain.services.reuse import REUSE_PROCESSED, REUSE_RELATED, kst_date
from app.domain.services.uploads import MAX_UPLOAD_BYTES
from app.integrations.llm.base import LlmClient

router = APIRouter(tags=["enrich"])


def get_enrich_client() -> LlmClient | None:
    """처리용 Claude 클라이언트(ENRICH_LLM_MODEL). 키가 없거나 LLM_PROVIDER가 anthropic이 아니면 None(규칙만 동작)."""
    provider = settings.LLM_PROVIDER.strip().lower()
    if provider == "fake" and not settings.is_production and not os.environ.get("VERCEL"):
        from app.integrations.llm.fake import ScriptedFakeLlmClient

        return ScriptedFakeLlmClient()
    if provider != "anthropic" or not settings.ANTHROPIC_API_KEY:
        return None
    return _anthropic(settings.ENRICH_LLM_MODEL)


def _anthropic(model: str) -> LlmClient:
    from app.integrations.llm.anthropic_client import AnthropicLlmClient

    # 서버 쪽 대체(fallbacks)가 없는 모델(Haiku)은 그 칸을 보내지 않는다(anthropic_client 설명)
    return AnthropicLlmClient(settings.ANTHROPIC_API_KEY, model, fallback=not model.startswith("claude-haiku"))


def get_slide_write_client(client: LlmClient | None = Depends(get_enrich_client)) -> LlmClient | None:
    """슬라이드 묶음 해설용. SLIDES_WRITE_LLM_MODEL이 비었거나 AI가 꺼졌으면 get_enrich_client와 같다
    (시험이 get_enrich_client를 바꿔 끼우면 이것도 따라간다)."""
    model = (settings.SLIDES_WRITE_LLM_MODEL or "").strip()
    if client is None or not model or settings.LLM_PROVIDER.strip().lower() != "anthropic":
        return client
    return _anthropic(model)


def _limits(session: Session, user: User) -> svc.EnrichLimits:
    from app.api.ai_tools import demo_reserve_for

    return svc.EnrichLimits(daily=settings.ENRICH_DAILY, monthly_budget_usd=settings.AI_MONTHLY_BUDGET_USD,
                            reserve_usd=demo_reserve_for(session, user), max_pages=settings.ENRICH_MAX_PAGES)


def _own_file(session: Session, user: User, file_id: uuid.UUID) -> File:
    file = session.get(File, file_id)
    if file is None or file.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "파일이 없습니다"})
    return file


def file_reader(storage_dir: Path = Depends(get_storage_dir)) -> svc.Reader:
    """실물을 읽는 함수(배포 서버는 비공개 Blob, 내 PC는 저장 폴더). 시험은 바꿔 끼운다."""
    from app.integrations.blob_store import BLOB_KEY_PREFIX, BlobReadError, read_blob

    def read(file: File, max_bytes: int) -> bytes:
        if not file.storage_key:
            raise svc.EnrichError("실물이 없는 파일입니다", 404)
        if file.storage_key.startswith(BLOB_KEY_PREFIX):
            try:
                return read_blob(file.storage_key[len(BLOB_KEY_PREFIX):], max_bytes)
            except BlobReadError:
                raise svc.EnrichError("파일을 읽지 못했습니다", 502) from None
        root = storage_dir.resolve()
        path = (root / file.storage_key).resolve()
        if root not in path.parents or not path.is_file():
            raise svc.EnrichError("파일을 찾을 수 없습니다", 404)
        return path.read_bytes()

    return read


def _fail(exc: svc.EnrichError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail={"message": exc.message})


class HighlightOut(BaseModel):
    id: uuid.UUID
    file_id: uuid.UUID
    position: int
    start_sec: float | None
    importance: str
    quote: str
    corrected: str | None
    reason: str
    concept: str | None
    cues: list[str]
    method: str
    verdict: str | None


def _hl(h: LectureHighlight) -> HighlightOut:
    return HighlightOut(id=h.id, file_id=h.file_id, position=h.position, start_sec=h.start_sec, importance=h.importance,
                        quote=h.quote, corrected=h.corrected, reason=h.reason, concept=h.concept, cues=list(h.cues or []),
                        method=h.method, verdict=h.verdict)


class ProcessingOut(BaseModel):
    file_id: uuid.UUID
    filename: str
    kind: str | None  # handwriting | transcript | None
    status: str | None  # pending | running | done | failed | skipped | None
    error: str | None
    pages_done: int
    pages_total: int | None
    model: str | None
    enriched_at: datetime | None
    text: str
    original_text: str | None
    corrections: list[dict[str, object]]
    blank_guesses: list[dict[str, object]]
    blanks_found: int  # 비어 있는 빈칸 수(추측 버튼을 보일지)
    media_name: str | None
    media_seconds: float | None
    enabled: bool  # AI 처리가 켜져 있나
    note: str | None = None
    # 12/2 필기 인식 정리: 사진의 그림 자리와 주제별 정리본(enrich_layout). 12/2 전에 인식했거나 인식이 끝나지 않았으면 None
    layout: dict[str, object] | None = None
    has_content: bool = True  # 원본 실물이 있나(없으면 화면에 PDF·사진을 끼워 보이지 않는다, 12/6)


def _out(session: Session, file: File, ft: FileText | None, client: LlmClient | None, note: str | None = None) -> ProcessingOut:
    ft = ft or session.scalar(sa.select(FileText).where(FileText.file_id == file.id))
    text = (ft.text if ft else "") or ""
    return ProcessingOut(
        file_id=file.id, filename=file.filename, kind=ft.enrich_kind if ft else None, status=ft.enrich_status if ft else None,
        error=ft.enrich_error if ft else None, pages_done=(ft.enrich_pages_done or 0) if ft else 0,
        pages_total=ft.enrich_pages_total if ft else None, model=ft.enrich_model if ft else None,
        enriched_at=ft.enriched_at if ft else None, text=text, original_text=ft.original_text if ft else None,
        corrections=list(ft.corrections or []) if ft else [], blank_guesses=list(ft.blank_guesses or []) if ft else [],
        blanks_found=len(svc.blank_contexts(text)), media_name=ft.media_name if ft else None,
        media_seconds=ft.media_seconds if ft else None, enabled=client is not None, note=note,
        has_content=file.storage_key is not None,
        layout=ft.enrich_layout if ft and ft.enrich_kind == "handwriting" and ft.enrich_status == "done" else None,
    )


@router.get("/files/{file_id}/processing", response_model=ProcessingOut)
def get_processing(file_id: uuid.UUID, opened: bool = False, session: Session = Depends(get_session),
                   user: User = Depends(get_current_user), client: LlmClient | None = Depends(get_enrich_client)) -> ProcessingOut:
    """처리 상태와 본문. opened=true(사용자가 파일 화면을 연 것)이면 처리한 다음 날 이후 다시 연 것을 재사용으로 센다."""
    file = _own_file(session, user, file_id)
    ft = session.scalar(sa.select(FileText).where(FileText.file_id == file.id))
    if opened and ft is not None and ft.enrich_status == "done" and ft.enriched_at is not None:
        days = (kst_date(utcnow()) - kst_date(ft.enriched_at)).days
        if days >= 1:
            log_event(session, REUSE_PROCESSED, user_id=user.id,
                      props={"kind": "file", "ref_id": str(file.id), "what": ft.enrich_kind, "days_since": days})
            session.commit()
    return _out(session, file, ft, client)


@router.post("/files/{file_id}/handwriting", response_model=ProcessingOut)
def request_handwriting(file_id: uuid.UUID, session: Session = Depends(get_session), user: User = Depends(get_current_user),
                        reader: svc.Reader = Depends(file_reader),
                        client: LlmClient | None = Depends(get_enrich_client)) -> ProcessingOut:
    """'손글씨까지 읽기': 처음부터 다시 읽게 표시한다. 실제 인식은 /step을 부른다."""
    if client is None:
        raise HTTPException(status_code=503, detail={"message": "지금은 쓸 수 없는 기능입니다"})
    file = _own_file(session, user, file_id)
    try:
        ft = svc.request_handwriting(session, file, reader, max_pages=settings.ENRICH_MAX_PAGES,
                                     upload_limit=MAX_UPLOAD_BYTES)
    except svc.EnrichError as exc:
        raise _fail(exc) from None
    return _out(session, file, ft, client)


@router.post("/files/{file_id}/handwriting/step", response_model=ProcessingOut)
async def handwriting_step(file_id: uuid.UUID, image: UploadFile | None = UploadField(None),
                           session: Session = Depends(get_session), user: User = Depends(get_current_user),
                           reader: svc.Reader = Depends(file_reader),
                           client: LlmClient | None = Depends(get_enrich_client)) -> ProcessingOut:
    """필기 인식 한 걸음. image: 화면이 줄인 사진 사본(JPEG, 사진일 때만)."""
    if client is None:
        raise HTTPException(status_code=503, detail={"message": "지금은 쓸 수 없는 기능입니다"})
    file = _own_file(session, user, file_id)
    copy = None
    if image is not None:
        copy = await image.read(svc.MAX_IMAGE_BYTES + 1)
        if len(copy) > svc.MAX_IMAGE_BYTES:
            raise HTTPException(status_code=413, detail={"message": "줄인 사진도 너무 큽니다"})
    try:
        ft = svc.run_handwriting_step(session, user, file, client, reader, limits=_limits(session, user),
                                      upload_limit=MAX_UPLOAD_BYTES, image_copy=copy)
    except svc.EnrichError as exc:
        raise _fail(exc) from None
    return _out(session, file, ft, client)


@router.post("/files/{file_id}/processing/revert", response_model=ProcessingOut)
def revert_processing(file_id: uuid.UUID, session: Session = Depends(get_session), user: User = Depends(get_current_user),
                      client: LlmClient | None = Depends(get_enrich_client)) -> ProcessingOut:
    file = _own_file(session, user, file_id)
    try:
        ft = svc.revert(session, file)
    except svc.EnrichError as exc:
        raise _fail(exc) from None
    return _out(session, file, ft, client)


@router.post("/files/{file_id}/blanks", response_model=ProcessingOut)
def guess_blanks(file_id: uuid.UUID, session: Session = Depends(get_session), user: User = Depends(get_current_user),
                 client: LlmClient | None = Depends(get_enrich_client)) -> ProcessingOut:
    """비어 있는 빈칸 AI 추측(본문은 바꾸지 않음, 따로 표시)."""
    if client is None:
        raise HTTPException(status_code=503, detail={"message": "지금은 쓸 수 없는 기능입니다"})
    file = _own_file(session, user, file_id)
    try:
        svc.guess_blanks(session, user, file, client, limits=_limits(session, user))
    except svc.EnrichError as exc:
        raise _fail(exc) from None
    return _out(session, file, None, client)


class TranscriptIn(BaseModel):
    media_name: str | None = Field(default=None, max_length=255)  # 녹음 파일 이름(원본은 올리지 않음)
    media_seconds: float | None = Field(default=None, ge=0, le=24 * 3600)


class TranscriptOut(BaseModel):
    processing: ProcessingOut
    highlights: list[HighlightOut]


@router.post("/files/{file_id}/transcript", response_model=TranscriptOut)
def mark_transcript(file_id: uuid.UUID, body: TranscriptIn, session: Session = Depends(get_session),
                    user: User = Depends(get_current_user),
                    client: LlmClient | None = Depends(get_enrich_client)) -> TranscriptOut:
    """올린 글자 파일을 강의 녹음 전사본으로 표시하고 사전 교정·출제 암시 카드를 만든다(브라우저 전사 뒤, 또는 사용자가 직접)."""
    file = _own_file(session, user, file_id)
    try:
        ft, cards, note = svc.mark_transcript(session, user, file, media_name=body.media_name,
                                              media_seconds=body.media_seconds, client=client,
                                              limits=_limits(session, user))
    except svc.EnrichError as exc:
        raise _fail(exc) from None
    return TranscriptOut(processing=_out(session, file, ft, client, note), highlights=[_hl(c) for c in cards])


@router.post("/files/{file_id}/transcript/step", response_model=TranscriptOut)
def transcript_step(file_id: uuid.UUID, session: Session = Depends(get_session), user: User = Depends(get_current_user),
                    client: LlmClient | None = Depends(get_enrich_client)) -> TranscriptOut:
    """전사본 본문 AI 교정 한 걸음(11/28 최재원 결정). 다 고치면 출제 암시 카드를 다시 만든다."""
    if client is None:
        raise HTTPException(status_code=503, detail={"message": "지금은 쓸 수 없는 기능입니다"})
    file = _own_file(session, user, file_id)
    try:
        ft, cards, note = svc.run_transcript_step(session, user, file, client, limits=_limits(session, user))
    except svc.EnrichError as exc:
        raise _fail(exc) from None
    if not cards and ft.enrich_status == "done":
        cards = list(session.scalars(sa.select(LectureHighlight).where(LectureHighlight.file_id == file.id)
                                     .order_by(LectureHighlight.position)).all())
    return TranscriptOut(processing=_out(session, file, ft, client, note), highlights=[_hl(c) for c in cards])


@router.post("/files/{file_id}/highlights/rebuild", response_model=TranscriptOut)
def rebuild_highlights(file_id: uuid.UUID, session: Session = Depends(get_session), user: User = Depends(get_current_user),
                       client: LlmClient | None = Depends(get_enrich_client)) -> TranscriptOut:
    file = _own_file(session, user, file_id)
    ft = session.scalar(sa.select(FileText).where(FileText.file_id == file.id))
    if ft is None or ft.enrich_kind != "transcript":
        raise HTTPException(status_code=409, detail={"message": "녹음 전사본만 출제 암시를 만들 수 있습니다"})
    cards, note = svc.build_highlights(session, user, file, client, limits=_limits(session, user))
    return TranscriptOut(processing=_out(session, file, None, client, note), highlights=[_hl(c) for c in cards])


@router.get("/files/{file_id}/highlights", response_model=list[HighlightOut])
def list_highlights(file_id: uuid.UUID, session: Session = Depends(get_session),
                    user: User = Depends(get_current_user)) -> list[HighlightOut]:
    file = _own_file(session, user, file_id)
    rows = session.scalars(sa.select(LectureHighlight).where(LectureHighlight.file_id == file.id)
                           .order_by(LectureHighlight.position)).all()
    return [_hl(h) for h in rows]


class CourseHighlightOut(HighlightOut):
    filename: str
    week_no: int | None


@router.get("/courses/{course_id}/highlights", response_model=list[CourseHighlightOut])
def course_highlights(course_id: uuid.UUID, session: Session = Depends(get_session),
                      user: User = Depends(get_current_user)) -> list[CourseHighlightOut]:
    """과목의 출제 암시 카드 모아 보기(높음 → 중간 → 낮음, 주차 순)."""
    course = session.get(Course, course_id)
    if course is None or course.user_id != user.id:
        raise HTTPException(status_code=404, detail={"message": "과목이 없습니다"})
    rows = session.execute(
        sa.select(LectureHighlight, File).join(File, File.id == LectureHighlight.file_id)
        .where(File.user_id == user.id, File.course_id == course_id, File.superseded_by_id.is_(None))
    ).all()
    rank = {"high": 0, "mid": 1, "low": 2}
    rows = sorted(rows, key=lambda r: (rank.get(r[0].importance, 3), r[1].week_no or 99, r[1].filename, r[0].position))
    return [CourseHighlightOut(**_hl(h).model_dump(), filename=f.filename, week_no=f.week_no) for h, f in rows]


class VerdictIn(BaseModel):
    verdict: Literal["agree", "disagree"] | None


@router.post("/highlights/{highlight_id}/verdict", response_model=HighlightOut)
def set_verdict(highlight_id: uuid.UUID, body: VerdictIn, session: Session = Depends(get_session),
                user: User = Depends(get_current_user)) -> HighlightOut:
    """카드에 '맞아요·아니에요'. 출제 암시가 맞는 비율을 보는 바탕(docs/enrich.md '지표')."""
    h = session.get(LectureHighlight, highlight_id)
    if h is None or h.user_id != user.id:
        raise HTTPException(status_code=404, detail={"message": "카드가 없습니다"})
    h.verdict = body.verdict
    h.verdict_at = utcnow() if body.verdict else None
    log_event(session, "highlight.verdict", user_id=user.id, props={"verdict": body.verdict, "method": h.method,
                                                                  "importance": h.importance})
    session.commit()
    return _hl(h)


class RelatedOut(BaseModel):
    file_id: uuid.UUID
    filename: str
    course_id: uuid.UUID | None
    course_name: str | None
    term_name: str | None
    week_no: int | None
    shared: list[str]
    earlier: bool


@router.get("/files/{file_id}/related", response_model=list[RelatedOut])
def related(file_id: uuid.UUID, session: Session = Depends(get_session),
            user: User = Depends(get_current_user)) -> list[RelatedOut]:
    """개념이 겹치는 다른 파일(다른 과목·지난 학기 자료를 앞에)."""
    file = _own_file(session, user, file_id)
    return [RelatedOut(file_id=r.file_id, filename=r.filename, course_id=r.course_id, course_name=r.course_name,
                       term_name=r.term_name, week_no=r.week_no, shared=r.shared, earlier=r.earlier)
            for r in svc.related_files(session, user, file)]


class RelatedOpenIn(BaseModel):
    from_file_id: uuid.UUID
    file_id: uuid.UUID


@router.post("/reuse/related", status_code=status.HTTP_204_NO_CONTENT)
def related_open(body: RelatedOpenIn, session: Session = Depends(get_session), user: User = Depends(get_current_user)) -> None:
    """연관 자료에서 다른 파일을 열었다(재사용 행동 reuse.related_open)."""
    _own_file(session, user, body.from_file_id)
    _own_file(session, user, body.file_id)
    log_event(session, REUSE_RELATED, user_id=user.id,
              props={"kind": "file", "ref_id": str(body.file_id), "from": str(body.from_file_id)})
    session.commit()


class PendingOut(BaseModel):
    file_id: uuid.UUID
    filename: str
    kind: str  # handwriting(필기 인식) | transcript(전사본 AI 교정, 11/28)
    status: str
    pages_done: int
    pages_total: int | None


@router.get("/processing/pending", response_model=list[PendingOut])
def pending(session: Session = Depends(get_session), user: User = Depends(get_current_user),
            client: LlmClient | None = Depends(get_enrich_client)) -> list[PendingOut]:
    """처리를 기다리는 내 파일(필기 인식, 전사본 AI 교정). 화면이 이어서 처리한다. AI가 꺼져 있으면 비어 있다."""
    if client is None:
        return []
    rows = session.execute(
        sa.select(File, FileText).join(FileText, FileText.file_id == File.id)
        .where(File.user_id == user.id, File.superseded_by_id.is_(None), FileText.enrich_kind.in_(["handwriting", "transcript"]),
               FileText.enrich_status.in_(["pending", "running"]))
        .order_by(File.created_at.desc()).limit(50)
    ).all()
    return [PendingOut(file_id=f.id, filename=f.filename, kind=ft.enrich_kind or "handwriting", status=ft.enrich_status or "pending",
                       pages_done=ft.enrich_pages_done or 0, pages_total=ft.enrich_pages_total) for f, ft in rows]
