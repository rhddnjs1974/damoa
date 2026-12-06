"""하루 1회 자동 동기화(인수인계 9절 "하루 1회 이상", 11/15).

- GET /api/cron/daily-sync   Vercel Cron Jobs가 매일 부른다(vercel.json "crons", UTC 20시 = 한국 오전 5시, 무료 요금제는 그 1시간 안
  아무 때나). 사람이 부르는 API가 아니다.

Vercel은 `CRON_SECRET` 환경변수가 있으면 `Authorization: Bearer <CRON_SECRET>`을 붙여 보낸다. 값이 없거나
맞지 않으면 아무것도 하지 않는다. 대상은 eClass 토큰을 저장한 사용자 모두. 이번 학기만 가져오고(수동 버튼과 같음),
직접 또는 자동으로 동기화한 지 AUTO_MIN_INTERVAL이 안 지났으면 건너뛴다. 오래 안 한 사용자부터 차례로 돌린다.

함수 한 번은 300초면 끊기므로(vercel.json maxDuration) START_BUDGET이 지나면 새 사용자를 시작하지 않고
"미룸"으로 센다. 미룬 사용자는 다음 날 맨 앞에 온다(마지막 동기화가 가장 오래돼서).

동기화가 끝나면 같은 실행에서 Blob 고아 실물 정리(app/api/files.py sweep_orphan_blobs, 11/19 검토 2번)를 한 번 한다.
배포 서버(Blob 사용)에서만 돌고, 실패해도 동기화 결과는 그대로 돌려준다. 다음 날 다시 한다.
"""

from __future__ import annotations

import hmac
import logging
import os
import time
import uuid
from datetime import timedelta
from typing import Annotated

import sqlalchemy as sa
from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api import sync as sync_api
from app.api.deps import AdapterFactory, SessionFactory, get_adapter_factory, get_session_factory
from app.api.files import sweep_orphan_blobs
from app.config import settings
from app.domain.models import ConnectionStatus, LmsConnection, SyncRun, SyncStatus, User, utcnow
from app.domain.services import schools
from app.domain.services.lms_sync import AUTH_FAILED_PREFIX, SyncScope
from app.integrations.blob_store import blob_enabled
from app.integrations.lms.base import LmsAuthError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/cron", tags=["cron"])

# 11/16 최재원 결정: 20시간 → 6시간. 20시간이면 전날 밤에 직접 동기화한 사람은 다음 날 아침 자동 동기화를 건너뛰어
# 자료가 하루 넘게 갱신되지 않을 수 있었다(11/16 운영 첫 실행에서 대상 1명이 이렇게 건너뜀). 같은 날 일정이 겹치는 것은
# advisory lock과 이 간격(같은 1시간 창 안)으로 막힌다
AUTO_MIN_INTERVAL = timedelta(hours=6)
START_BUDGET_SECONDS = 150.0  # 이 시간이 지나면 새 사용자를 시작하지 않는다(한 사람 이번 학기 동기화 실측 13.6초)
# 12/6 자동 동기화 한 사람이 eClass 강의 자료에 쓰는 시간(정한 값). 150초에 시작해도 150 + 13.6 + 30 < 300초(함수 한도)
AUTO_LECTURE_SECONDS = 30.0
MIN_CRON_SECRET = 16
TRIGGER_AUTO = "auto"
_CRON_LOCK = 72_017_116  # 같은 일정이 겹쳐 두 번 와도 한 번만 돈다(PostgreSQL advisory lock 번호)
_clock = time.monotonic  # 테스트가 바꿔 끼운다


class DailySyncOut(BaseModel):
    candidates: int  # 토큰을 저장한 사용자 수
    succeeded: int
    partial: int
    failed: int
    skipped_recent: int  # 최근에 동기화해서 건너뜀
    skipped_running: int  # 이미 진행 중이라 건너뜀
    deferred: int  # 시간이 모자라 다음 날로 미룸
    locked: bool  # 다른 실행이 이미 돌고 있어 아무것도 안 함
    seconds: float
    orphan_blobs_removed: int = 0  # 올리고 등록하지 않아 지운 Blob 실물 수(배포 서버만)


def auto_sync_enabled() -> bool:
    """배포 서버이고 CRON_SECRET이 들어 있어 매일 일정이 실제로 돈다(화면 안내를 이것으로 켠다)."""
    return bool(os.environ.get("VERCEL")) and len((settings.CRON_SECRET or "").strip()) >= MIN_CRON_SECRET


def require_cron_secret(authorization: Annotated[str | None, Header()] = None) -> None:
    secret = (settings.CRON_SECRET or "").strip()
    if len(secret) < MIN_CRON_SECRET:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"message": f"자동 동기화가 꺼져 있습니다(CRON_SECRET을 {MIN_CRON_SECRET}자 이상으로 넣어야 함)"},
        )
    expected = f"Bearer {secret}".encode()
    if authorization is None or not hmac.compare_digest(authorization.encode("utf-8", "replace"), expected):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail={"message": "인증되지 않은 요청입니다"})


def _lock_connection(session: Session) -> sa.Connection | None:
    """PostgreSQL이면 잠금 전용 연결 하나를 따로 연다. 세션 수준 advisory lock은 그 연결(DB 백엔드)에 붙으므로,
    세션처럼 commit 때 연결을 풀에 돌려주면 다른 연결에서 풀려다 실패한다(11/15 검토에서 찾음). SQLite는 잠금 없음."""
    bind = session.get_bind()
    if bind.dialect.name != "postgresql":
        return None
    engine = bind.engine if isinstance(bind, sa.Connection) else bind
    return engine.connect()


def _try_lock(conn: sa.Connection | None) -> bool:
    if conn is None:
        return True
    got = bool(conn.execute(sa.text("SELECT pg_try_advisory_lock(:k)"), {"k": _CRON_LOCK}).scalar())
    conn.commit()  # 트랜잭션만 끝낸다. 연결을 쥐고 있으므로 잠금은 그대로 남는다
    return got


def _release(conn: sa.Connection | None) -> None:
    if conn is None:
        return
    try:
        released = conn.execute(sa.text("SELECT pg_advisory_unlock(:k)"), {"k": _CRON_LOCK}).scalar()
        conn.commit()
        if not released:
            logger.warning("자동 동기화 잠금이 이미 풀려 있었습니다")
        conn.close()
    except Exception:
        # 연결을 버리면 DB가 그 백엔드의 잠금을 함께 푼다(풀에 잠금을 쥔 연결을 돌려보내지 않는다)
        logger.exception("자동 동기화 잠금을 풀지 못해 연결을 버립니다")
        conn.invalidate()


def _candidates(session: Session) -> list[tuple[uuid.UUID, uuid.UUID]]:
    """(연동 id, 사용자 id). 마지막 동기화가 오래된 순(한 번도 안 한 사용자 먼저). 12/6부터 연결할 수 있는 학교 주소 전부."""
    base_urls = schools.allowed_base_urls(settings.CANVAS_BASE_URL)
    query = (
        sa.select(LmsConnection.id, LmsConnection.user_id)
        .join(User, User.id == LmsConnection.user_id)
        .where(
            LmsConnection.token_ciphertext.is_not(None),
            LmsConnection.status != ConnectionStatus.DISCONNECTED,
            LmsConnection.base_url.in_(base_urls),
            User.password_hash.is_not(None),
        )
        .order_by(LmsConnection.last_synced_at.asc().nulls_first(), LmsConnection.id)
    )
    return [(row[0], row[1]) for row in session.execute(query).all()]


def _record_auth_failure(session: Session, user: User, connection: LmsConnection, message: str) -> None:
    """토큰을 풀지 못함(SECRET_KEY를 바꾼 경우 등). 화면의 동기화 기록에 남겨 사용자가 토큰을 다시 넣게 한다."""
    now = utcnow()
    session.add(
        SyncRun(
            user_id=user.id,
            connection_id=connection.id,
            status=SyncStatus.FAILED,
            started_at=now,
            finished_at=now,
            errors=[{"stage": "auth", "error": "LmsAuthError", "message": message}],
            details={"scope": str(SyncScope.CURRENT_TERM), "trigger": TRIGGER_AUTO},
        )
    )
    connection.status = ConnectionStatus.ERROR
    # 화면이 '토큰을 다시 넣어 주세요'로 알리도록 인증 실패 머리말을 붙인다(lms_sync.connection_problem)
    connection.last_error = f"{AUTH_FAILED_PREFIX}: {message}"[:1000]
    session.commit()


@router.get("/daily-sync", response_model=DailySyncOut, dependencies=[Depends(require_cron_secret)])
def daily_sync(
    session_factory: SessionFactory = Depends(get_session_factory),
    adapter_factory: AdapterFactory = Depends(get_adapter_factory),
) -> DailySyncOut:
    started = _clock()
    counts = dict.fromkeys(
        ("succeeded", "partial", "failed", "skipped_recent", "skipped_running", "deferred"), 0
    )
    with session_factory() as session:
        lock_conn = _lock_connection(session)
        try:
            if not _try_lock(lock_conn):
                logger.warning("자동 동기화: 다른 실행이 돌고 있어 건너뜀")
                if lock_conn is not None:
                    lock_conn.close()  # 잠금을 못 잡았으니 풀 것도 없다
                return DailySyncOut(candidates=0, locked=True, seconds=0.0, **counts)
            targets = _candidates(session)
            session.commit()
        except BaseException:
            _release(lock_conn)
            raise
    try:
        for connection_id, user_id in targets:
            if _clock() - started > START_BUDGET_SECONDS:
                counts["deferred"] += 1
                continue
            counts[_sync_one(session_factory, adapter_factory, connection_id, user_id)] += 1
        removed = _sweep_orphans(session_factory)
    finally:
        _release(lock_conn)
    out = DailySyncOut(candidates=len(targets), locked=False, seconds=round(_clock() - started, 1),
                       orphan_blobs_removed=removed, **counts)
    # 개인정보(이메일·이름)는 남기지 않고 수만 남긴다
    logger.warning("자동 동기화: %s", out.model_dump_json())
    return out


def _sweep_orphans(session_factory: SessionFactory) -> int:
    """Blob 고아 실물 정리(하루 1회). 지운 수를 돌려준다. 실패는 기록만 하고 0."""
    if not blob_enabled():
        return 0
    try:
        with session_factory() as session:
            result = sweep_orphan_blobs(session)
    except Exception as exc:  # noqa: BLE001  정리 실패로 동기화 결과를 잃지 않는다
        logger.warning("고아 실물 정리 실패(%s)", type(exc).__name__)
        return 0
    logger.warning("고아 실물 정리: %s", result)  # 수만 남긴다(경로·이름 없음)
    return result["removed"]


def _sync_one(
    session_factory: SessionFactory,
    adapter_factory: AdapterFactory,
    connection_id: uuid.UUID,
    user_id: uuid.UUID,
) -> str:
    with session_factory() as session:
        user = session.get(User, user_id)
        connection = session.get(LmsConnection, connection_id)
        if user is None or connection is None:
            return "skipped_running"
        with sync_api._start_lock:
            sync_api._expire_stale(session, user)
            session.refresh(connection)
            last = connection.last_synced_at
            if last is not None and utcnow() - last < AUTO_MIN_INTERVAL:
                return "skipped_recent"
            running = session.scalars(
                sa.select(SyncRun.id).where(SyncRun.user_id == user.id, SyncRun.status == SyncStatus.RUNNING).limit(1)
            ).first()
            if running is not None:
                return "skipped_running"
            try:
                adapter = adapter_factory(connection)
            except LmsAuthError as exc:
                _record_auth_failure(session, user, connection, str(exc))
                return "failed"
            run = SyncRun(
                user_id=user.id,
                connection_id=connection.id,
                status=SyncStatus.RUNNING,
                started_at=utcnow(),
                details={"scope": str(SyncScope.CURRENT_TERM), "trigger": TRIGGER_AUTO},
            )
            session.add(run)
            session.commit()
            run_id = run.id
    # 수동 버튼과 같은 실행 함수. 실패도 sync_runs에 남기고 예외를 밖으로 내지 않는다
    sync_api.run_sync_in_background(
        session_factory, adapter, user_id, connection_id, run_id, SyncScope.CURRENT_TERM,
        lecture_seconds=AUTO_LECTURE_SECONDS,
    )
    with session_factory() as session:
        finished = session.get(SyncRun, run_id)
        if finished is not None:
            session.refresh(finished)
        result = finished.status if finished is not None else SyncStatus.FAILED
    return {SyncStatus.SUCCEEDED: "succeeded", SyncStatus.PARTIAL: "partial"}.get(result, "failed")
