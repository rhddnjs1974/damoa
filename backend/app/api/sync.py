"""LMS 동기화 API.

- POST /api/sync      동기화 시작. 바로 202와 실행 기록 id를 돌려주고, 실제 동기화는 응답 뒤 백그라운드에서 돈다.
- GET  /api/sync      연동 상태와 가장 최근 실행 기록(화면이 진행 상황을 볼 때 주기적으로 부른다).
- GET  /api/sync/runs/{id}  실행 기록 하나.

범위: current_term(기본, 수동 버튼) / all(전체 학기, 11/14 실측 약 70초).
한 사용자에게 동시에 두 개를 돌리지 않는다(409). 서버가 도중에 꺼져 RUNNING으로 남은 기록은
STALE_AFTER가 지나면 실패로 정리한다.
"""

from __future__ import annotations

import logging
import os
import threading
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal

import sqlalchemy as sa
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import (
    AdapterFactory,
    SessionFactory,
    get_adapter_factory,
    get_lms,
    get_session_factory,
    lms_configured,
)
from app.db import get_session
from app.config import settings
from app.integrations import blob_store
from app.domain.models import Course, CourseKind, LmsConnection, SyncRun, SyncStatus, Term, User, utcnow
from app.domain.services import lecture_materials
from app.domain.services.lms_sync import SyncScope, connection_problem, sync
from app.domain.services.reuse import current_term
from app.integrations.lms.base import LmsAdapter, LmsAuthError, LmsCapability

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/sync", tags=["sync"])

STALE_AFTER = timedelta(minutes=15)
# 배포 서버는 함수가 300초면 끊기므로(vercel.json maxDuration) 그보다 조금 넘으면 멈춘 것으로 본다
STALE_AFTER_INLINE = timedelta(minutes=6)
# 동기화 뒤 강의 자료 받기(12/6)는 SYNC_SECONDS 안에서 끝나므로, 이보다 오래 "받는 중"이면 함수가 끊긴 것으로 본다
LECTURE_STALE = timedelta(seconds=lecture_materials.SYNC_SECONDS + 60)
STALE_MESSAGE = "서버가 동기화 도중 멈춰 실패로 처리했습니다"
_start_lock = threading.Lock()  # "실행 중인지 확인 → 새 기록 생성"을 한 번에(같은 프로세스 안)


class SyncRequest(BaseModel):
    scope: SyncScope = SyncScope.CURRENT_TERM


class SyncRunOut(BaseModel):
    id: uuid.UUID
    status: SyncStatus
    scope: str | None
    trigger: str | None  # "auto"면 하루 1회 자동 동기화가 만든 기록, 없으면 사용자가 누름
    current_term: str | None
    started_at: datetime
    finished_at: datetime | None
    course_count: int
    detail_course_count: int | None
    assignment_count: int
    module_count: int
    error_count: int
    # 진행 중일 때만: 어느 단계인지('courses' 과목 목록 받는 중, 'details' 과목별 과제·주차)와 끝낸 과목 수/대상 과목 수
    # 'lectures'(12/6): 동기화는 끝났고 이번 학기 eClass 강의 자료를 받는 중. 그동안 status를 RUNNING으로 보여 화면이 계속 묻게 한다
    progress_stage: Literal["courses", "details", "lectures"] | None = None
    progress_done: int | None = None
    progress_total: int | None = None
    lecture_imported: int | None = None  # 이 동기화 뒤 받은 eClass 강의 자료 수(없으면 None)


class SyncStateOut(BaseModel):
    configured: bool  # 동기화할 수 있는지(내 eClass 토큰이 저장돼 있음)
    connection_status: str
    last_synced_at: datetime | None
    last_error: str | None
    problem: Literal["auth", "sync", "internal"] | None  # 'auth'면 토큰을 새로 넣어야 함, 'sync'면 eClass 쪽 문제(lms_sync.connection_problem)
    has_full_sync: bool  # 전체 학기 동기화를 한 번이라도 끝냈는지
    auto_sync: bool  # 하루 1회 자동 동기화가 켜져 있는지(배포 서버 + CRON_SECRET, app/api/cron.py)
    run: SyncRunOut | None


def _lectures_running(run: SyncRun, lectures: Any) -> bool:
    """동기화 뒤 강의 자료를 받는 중인지. 함수가 중간에 끊겨 표시가 남아도 LECTURE_STALE가 지나면 끝난 것으로 본다."""
    if run.status == SyncStatus.RUNNING or run.finished_at is None:
        return False
    if not isinstance(lectures, dict) or not lectures.get("running"):
        return False
    return utcnow() - run.finished_at < LECTURE_STALE


def _run_out(run: SyncRun) -> SyncRunOut:
    details: dict[str, Any] = run.details or {}
    progress = details.get("progress") if run.status == SyncStatus.RUNNING else None
    if not isinstance(progress, dict) or progress.get("stage") not in ("courses", "details"):
        progress = None
    lectures = details.get("lecture_materials")
    lectures_running = _lectures_running(run, lectures)
    imported = lectures.get("imported") if isinstance(lectures, dict) else None
    return SyncRunOut(
        id=run.id,
        status=SyncStatus.RUNNING if lectures_running else run.status,
        lecture_imported=imported if isinstance(imported, int) else None,
        scope=details.get("scope"),
        trigger=details.get("trigger"),
        current_term=details.get("current_term"),
        started_at=run.started_at,
        finished_at=run.finished_at,
        course_count=run.course_count or 0,
        detail_course_count=details.get("detail_course_count"),
        assignment_count=run.assignment_count or 0,
        module_count=run.module_count or 0,
        error_count=len(run.errors or []),
        progress_stage="lectures" if lectures_running else progress["stage"] if progress else None,
        progress_done=int(progress.get("done") or 0) if progress else None,
        progress_total=int(progress.get("total") or 0) if progress else None,
    )


def _latest_run(session: Session, user: User) -> SyncRun | None:
    query = sa.select(SyncRun).where(SyncRun.user_id == user.id).order_by(SyncRun.started_at.desc()).limit(1)
    return session.scalars(query).first()


def _expire_stale(session: Session, user: User) -> None:
    cutoff = utcnow() - (STALE_AFTER_INLINE if sync_inline() else STALE_AFTER)
    stale = session.scalars(
        sa.select(SyncRun).where(
            SyncRun.user_id == user.id, SyncRun.status == SyncStatus.RUNNING, SyncRun.started_at < cutoff
        )
    ).all()
    for run in stale:
        run.status = SyncStatus.FAILED
        run.finished_at = utcnow()
        run.errors = [*(run.errors or []), {"stage": "internal", "error": "Stale", "message": STALE_MESSAGE}]
    if stale:
        session.commit()


def _has_full_sync(session: Session, user: User) -> bool:
    finished = session.scalars(
        sa.select(SyncRun.details).where(
            SyncRun.user_id == user.id, SyncRun.status.in_([SyncStatus.SUCCEEDED, SyncStatus.PARTIAL])
        )
    ).all()
    return any((details or {}).get("scope") == SyncScope.ALL for details in finished)


def run_sync_in_background(
    session_factory: SessionFactory,
    adapter: LmsAdapter,
    user_id: uuid.UUID,
    connection_id: uuid.UUID,
    run_id: uuid.UUID,
    scope: SyncScope,
    lecture_seconds: float = lecture_materials.SYNC_SECONDS,
) -> None:
    """응답을 보낸 뒤 실행된다. 결과는 sync_runs에 남으므로 여기서는 돌려주지 않는다.

    동기화가 끝나면(실패가 아니면) 이번 학기 과목의 eClass 강의 자료 중 새것을 lecture_seconds 안에서 받는다(12/6).
    받은 것이 적은 과목부터 받는다(12/8). 지난 학기 과목은 과목 화면을 열 때 받는다.
    결과는 run.details['lecture_materials']. 강의 자료가 안 받아져도 동기화 결과는 그대로 둔다.
    """
    with adapter, session_factory() as session:
        user = session.get(User, user_id)
        connection = session.get(LmsConnection, connection_id)
        run = session.get(SyncRun, run_id)
        if user is None or connection is None or run is None:
            logger.error("동기화 대상 행을 찾지 못했습니다(run=%s)", run_id)
            return
        try:
            sync(session, user, connection, adapter, scope=scope, run=run, submission_texts=True)
            _import_lectures(session, user, adapter, run_id, lecture_seconds)
        except Exception as exc:  # sync가 실패를 기록하지 못한 경우(입력 오류 등)도 RUNNING으로 남기지 않는다
            logger.exception("백그라운드 동기화 실패(run=%s)", run_id)
            session.rollback()
            run = session.get(SyncRun, run_id)
            if run is not None and run.status == SyncStatus.RUNNING:
                run.status = SyncStatus.FAILED
                run.finished_at = utcnow()
                run.errors = [*(run.errors or []), {"stage": "internal", "error": type(exc).__name__}]
                session.commit()


def _import_lectures(session: Session, user: User, adapter: LmsAdapter, run_id: uuid.UUID, seconds: float) -> None:
    run = session.get(SyncRun, run_id)
    if run is None or run.status == SyncStatus.FAILED or seconds <= 0 or not adapter.supports(LmsCapability.LECTURE_MATERIALS):
        return
    term = current_term(session.scalars(sa.select(Term).where(Term.user_id == user.id)).all())
    if term is None:
        return
    courses = session.scalars(
        sa.select(Course).where(Course.user_id == user.id, Course.term_id == term.id, Course.kind == CourseKind.LECTURE)
        .order_by(Course.name)
    ).all()
    run.details = {**(run.details or {}), "lecture_materials": {"running": True}}
    session.commit()
    try:
        report = lecture_materials.import_materials(
            session, user, adapter, lecture_materials.fewest_first(session, user, list(courses)), Path(settings.STORAGE_DIR),
            int(settings.STORAGE_LIMIT_BYTES),
            seconds=seconds, upload=blob_store.server_uploader(),
        )
        result: dict[str, Any] = report.as_dict()
    except LmsAuthError:
        session.rollback()
        result = {"error": "auth"}
    except Exception as exc:  # 강의 자료 실패로 동기화 기록을 잃지 않는다
        logger.exception("강의 자료 가져오기 실패(run=%s)", run_id)
        session.rollback()
        result = {"error": type(exc).__name__}
    run = session.get(SyncRun, run_id)
    if run is not None:
        run.details = {**(run.details or {}), "lecture_materials": result}
        session.commit()


@router.post("", status_code=status.HTTP_202_ACCEPTED, response_model=SyncRunOut)
def start_sync(
    background: BackgroundTasks,
    body: SyncRequest | None = None,
    session: Session = Depends(get_session),
    lms: tuple[User, LmsConnection] = Depends(get_lms),
    session_factory: SessionFactory = Depends(get_session_factory),
    adapter_factory: AdapterFactory = Depends(get_adapter_factory),
) -> SyncRunOut:
    user, connection = lms
    scope = (body or SyncRequest()).scope
    with _start_lock:
        _expire_stale(session, user)
        running = session.scalars(
            sa.select(SyncRun).where(SyncRun.user_id == user.id, SyncRun.status == SyncStatus.RUNNING).limit(1)
        ).first()
        if running is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"message": "이미 동기화가 진행 중입니다", "run_id": str(running.id)},
            )
        try:
            adapter = adapter_factory(connection)
        except LmsAuthError as exc:
            # 메시지는 "설정에서 토큰을 넣어 주세요" 같은 안내뿐이고 비밀값은 들어 있지 않다
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"message": str(exc)}) from None
        run = SyncRun(
            user_id=user.id,
            connection_id=connection.id,
            status=SyncStatus.RUNNING,
            started_at=utcnow(),
            details={"scope": str(scope)},
        )
        session.add(run)
        session.commit()
    if sync_inline():
        # 배포 서버(Vercel 함수)는 응답 뒤 작업이 끊길 수 있어 요청 안에서 끝까지 돌린다(최대 300초).
        # 그동안 화면은 GET /api/sync로 RUNNING 상태를 본다(기록은 위에서 먼저 commit함)
        run_sync_in_background(session_factory, adapter, user.id, connection.id, run.id, scope)
        session.refresh(run)
        return _run_out(run)
    background.add_task(run_sync_in_background, session_factory, adapter, user.id, connection.id, run.id, scope)
    return _run_out(run)


def sync_inline() -> bool:
    value = os.environ.get("SYNC_INLINE")
    if value is not None:
        return value.strip().lower() in ("1", "true", "yes")
    return bool(os.environ.get("VERCEL"))


@router.get("", response_model=SyncStateOut)
def sync_state(
    session: Session = Depends(get_session),
    lms: tuple[User, LmsConnection] = Depends(get_lms),
) -> SyncStateOut:
    from app.api.cron import auto_sync_enabled  # cron이 이 모듈을 불러오므로 순환을 피해 여기서

    user, connection = lms
    _expire_stale(session, user)
    session.refresh(connection)
    run = _latest_run(session, user)
    if run is not None:
        session.refresh(run)  # 백그라운드가 다른 세션에서 갱신한 값을 읽는다
    return SyncStateOut(
        configured=lms_configured(connection),
        connection_status=str(connection.status),
        last_synced_at=connection.last_synced_at,
        last_error=connection.last_error,
        problem=connection_problem(connection) if lms_configured(connection) else None,
        has_full_sync=_has_full_sync(session, user),
        auto_sync=auto_sync_enabled(),
        run=_run_out(run) if run is not None else None,
    )


@router.get("/runs/{run_id}", response_model=SyncRunOut)
def get_run(
    run_id: uuid.UUID,
    session: Session = Depends(get_session),
    lms: tuple[User, LmsConnection] = Depends(get_lms),
) -> SyncRunOut:
    user, _ = lms
    run = session.get(SyncRun, run_id)
    if run is None or run.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "실행 기록이 없습니다"})
    session.refresh(run)
    return _run_out(run)
