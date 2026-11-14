"""라우터가 공통으로 쓰는 의존성. 테스트는 app.dependency_overrides로 바꿔 끼운다."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from pathlib import Path

from fastapi import Depends
from sqlalchemy.orm import Session

from app.config import settings
from app.db import SessionLocal, get_session
from app.domain.models import LmsConnection, User
from app.domain.models import LmsProvider as DbLmsProvider
from app.domain.services.demo import get_or_create_demo
from app.integrations.lms.base import LmsAdapter, LmsProvider
from app.integrations.lms.registry import get_adapter

# 요청이 끝난 뒤(백그라운드)에도 쓸 세션을 여는 함수. 요청용 세션은 응답과 함께 닫히므로 따로 연다.
SessionFactory = Callable[[], AbstractContextManager[Session]]
# LMS 어댑터를 만드는 함수. 토큰·쿠키가 없으면 LmsAuthError를 던진다.
AdapterFactory = Callable[[], LmsAdapter]


def get_session_factory() -> SessionFactory:
    return SessionLocal


def get_adapter_factory() -> AdapterFactory:
    return lambda: get_adapter(LmsProvider.CANVAS, settings)


def get_storage_dir() -> Path:
    """업로드 실물을 두는 폴더(config가 backend/ 기준 절대 경로로 바꿔 둠)."""
    return Path(settings.STORAGE_DIR)


def get_lms_configured() -> bool:
    """backend/.env에 토큰이나 쿠키가 들어 있는지(값은 보지 않고 있는지만)."""
    return bool((settings.CANVAS_ACCESS_TOKEN or "").strip() or (settings.CANVAS_SESSION_COOKIE or "").strip())


def get_demo(session: Session = Depends(get_session)) -> tuple[User, LmsConnection]:
    """시연용 고정 사용자와 그 Canvas 연동(인수인계 12절 2순위: 로그인은 사용자 1명 고정)."""
    return get_or_create_demo(session, DbLmsProvider.CANVAS, settings.CANVAS_BASE_URL)
