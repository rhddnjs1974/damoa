"""라우터가 공통으로 쓰는 의존성. 테스트는 app.dependency_overrides로 바꿔 끼운다.

11/15부터 로그인한 사용자 기준으로 동작한다(예전 시연 사용자 1명 고정은 없앰).
- get_current_user: 로그인 쿠키를 확인한다. 없거나 틀리면 401
- get_lms: 그 사용자의 eClass 연동 행(없으면 만든다)
- get_adapter_factory: 연동 행에 저장된 토큰(암호문)을 풀어 어댑터를 만드는 함수
- require_ai_tools: AI 학습 도구가 꺼져 있으면(AI_TOOLS_ENABLED, 11/26 기본 꺼짐) 404
"""

from __future__ import annotations

import sqlalchemy as sa
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.db import SessionLocal, get_session
from app.domain.models import ConnectionStatus, LmsConnection, User
from app.domain.models import LmsProvider as DbLmsProvider
from app.domain.services import schools
from app.domain.services.auth import read_session_token
from app.domain.services.reuse import kst_date, mark_active
from app.domain.services.token_box import TokenBoxError, decrypt_token
from app.integrations.lms.base import LmsAdapter, LmsAuthError, LmsProvider
from app.integrations.lms.registry import get_adapter

# 요청이 끝난 뒤(백그라운드)에도 쓸 세션을 여는 함수. 요청용 세션은 응답과 함께 닫히므로 따로 연다.
SessionFactory = Callable[[], AbstractContextManager[Session]]
# 연동 행 → LMS 어댑터. 토큰이 없으면 LmsAuthError를 던진다.
AdapterFactory = Callable[[LmsConnection], LmsAdapter]

SESSION_COOKIE = "damoa_session"
# 내 PC 개발용 비밀값(APP_ENV=development이고 SECRET_KEY를 안 넣었을 때만). 배포 서버에서는 쓰지 않는다
_DEV_SECRET = "damoa-development-secret-do-not-use-in-production"
MIN_SECRET_CHARS = 32


def ai_tools_enabled() -> bool:
    """AI 학습 도구를 켰는지(11/26 기본 꺼짐). 화면은 /api/auth/me의 ai_tools로 같은 값을 받는다."""
    return bool(settings.AI_TOOLS_ENABLED)


def require_ai_tools() -> None:
    """꺼져 있으면 없는 주소처럼 404를 준다(만든 산출물은 지우지 않고 그대로 둔다)."""
    if not ai_tools_enabled():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "AI 학습 도구는 지금 쓰지 않습니다"})


def get_secret() -> str:
    """로그인 쿠키 서명·토큰 암호화에 쓰는 비밀값. 배포 서버에서 비어 있거나 짧으면 500."""
    secret = settings.SECRET_KEY
    if secret and len(secret) >= MIN_SECRET_CHARS:
        return secret
    if not settings.is_production:
        return secret or _DEV_SECRET
    raise HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail={"message": f"서버 설정 오류: SECRET_KEY를 {MIN_SECRET_CHARS}자 이상으로 넣어야 합니다"},
    )


def session_lifetime() -> timedelta:
    return timedelta(days=max(1, settings.SESSION_DAYS))


def get_session_factory() -> SessionFactory:
    return SessionLocal


def get_storage_dir() -> Path:
    """업로드 실물을 두는 폴더(config가 backend/ 기준 절대 경로로 바꿔 둠)."""
    return Path(settings.STORAGE_DIR)


def get_current_user(
    request: Request, session: Session = Depends(get_session), secret: str = Depends(get_secret)
) -> User:
    parsed = read_session_token(request.cookies.get(SESSION_COOKIE), secret)
    user = session.get(User, parsed[0]) if parsed is not None else None
    if user is None or not user.password_hash or parsed is None or parsed[1] != (user.session_epoch or 0):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail={"message": "로그인이 필요합니다"})
    note_active(session, user)
    return user


# 이 프로세스에서 오늘(한국 날짜) 활동 기록을 이미 확인한 사용자. 요청마다 DB를 묻지 않게(하루 한 번)
_active_seen: dict[object, object] = {}


def note_active(session: Session, user: User) -> None:
    """로그인한 요청이면 하루 한 번 app.active(재사용률 분모). 탭을 며칠 열어 두고 둘러보기만 해도 세게(11/16 검토).
    기록 실패는 요청을 막지 않는다."""
    from app.domain.models import utcnow

    today = kst_date(utcnow())
    if _active_seen.get(user.id) == today:
        return
    try:
        if mark_active(session, user):
            session.commit()
        _active_seen[user.id] = today
    except Exception:  # noqa: BLE001  (지표 기록 때문에 화면이 실패하지 않게)
        session.rollback()


def current_connection(session: Session, user: User) -> LmsConnection | None:
    """사용자가 지금 쓰는 eClass 연동(연결할 수 있는 학교 주소 중 하나). 없으면 None."""
    query = (
        sa.select(LmsConnection)
        .where(
            LmsConnection.user_id == user.id,
            LmsConnection.provider == DbLmsProvider.CANVAS,
            LmsConnection.base_url.in_(schools.allowed_base_urls(settings.CANVAS_BASE_URL)),
        )
        .order_by(LmsConnection.token_ciphertext.is_(None), LmsConnection.created_at.desc(), LmsConnection.id)
    )
    return session.scalars(query).first()


def get_lms(user: User = Depends(get_current_user), session: Session = Depends(get_session)) -> tuple[User, LmsConnection]:
    """로그인한 사용자와 그 사용자의 eClass 연동. 처음이면 기본 학교(CANVAS_BASE_URL)로 연동 행을 만든다(토큰은 비어 있음).

    12/6: 학교마다 eClass 주소가 다르다(app/domain/services/schools.py). 사용자가 고른 학교의 연동 행 하나를 쓴다.
    여러 행이 남아 있으면 토큰이 있는 것, 그다음 최근에 만든 것.
    """
    connection = current_connection(session, user)
    if connection is None:
        base_url = schools.normalize_base_url(settings.CANVAS_BASE_URL)
        query = sa.select(LmsConnection).where(
            LmsConnection.user_id == user.id,
            LmsConnection.provider == DbLmsProvider.CANVAS,
            LmsConnection.base_url == base_url,
        )
        try:
            connection = LmsConnection(
                user_id=user.id, provider=DbLmsProvider.CANVAS, base_url=base_url, status=ConnectionStatus.ACTIVE
            )
            session.add(connection)
            session.commit()
        except IntegrityError:  # 같은 사용자의 요청 두 개가 동시에 만들려 한 경우
            session.rollback()
            connection = session.scalars(query).one()
    return user, connection


def _env_token_allowed(connection: LmsConnection) -> bool:
    """내 PC 개발용 예비 토큰(.env)을 이 연동에 써도 되는지. 그 토큰은 기본 학교 것이라 다른 학교 주소로는 보내지 않는다."""
    return (
        not settings.is_production
        and bool((settings.CANVAS_ACCESS_TOKEN or "").strip())
        and connection.base_url == schools.normalize_base_url(settings.CANVAS_BASE_URL)
    )


def lms_configured(connection: LmsConnection) -> bool:
    """이 연동으로 동기화할 수 있는지(토큰이 저장돼 있거나, 내 PC 개발용 예비 토큰이 있음)."""
    return bool(connection.token_ciphertext) or _env_token_allowed(connection)


def get_adapter_factory(secret: str = Depends(get_secret)) -> AdapterFactory:
    def build(connection: LmsConnection) -> LmsAdapter:
        if connection.token_ciphertext:
            try:
                token = decrypt_token(connection.token_ciphertext, secret)
            except TokenBoxError as exc:
                raise LmsAuthError(str(exc)) from None
        elif _env_token_allowed(connection):
            token = (settings.CANVAS_ACCESS_TOKEN or "").strip()
        else:
            raise LmsAuthError("eClass 토큰이 없습니다. 설정 화면에서 내 eClass 액세스 토큰을 넣어 주세요")
        config = SimpleNamespace(CANVAS_BASE_URL=connection.base_url, CANVAS_ACCESS_TOKEN=token, CANVAS_SESSION_COOKIE=None)
        return get_adapter(LmsProvider.CANVAS, config)

    return build
