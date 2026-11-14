"""provider 이름 → 어댑터 객체.

도메인 코드는 구체 클래스(CanvasAdapter 등)를 직접 만들지 말고 여기서 받는다.

    from app.config import settings
    from app.integrations.lms.registry import get_adapter

    with get_adapter("canvas", settings) as adapter:
        courses = adapter.list_courses()
"""

from __future__ import annotations

from typing import Any, Protocol

import httpx

from app.integrations.lms.base import LmsAdapter, LmsAuthError, LmsNotSupportedError, LmsProvider
from app.integrations.lms.canvas.adapter import CanvasAdapter
from app.integrations.lms.canvas.auth import BearerTokenAuth, CanvasAuth, SessionCookieAuth
from app.integrations.lms.moodle.adapter import MoodleAdapter


class CanvasSettings(Protocol):
    """get_adapter가 읽는 설정 항목(app.config.Settings가 이 모양)."""

    CANVAS_BASE_URL: str
    CANVAS_ACCESS_TOKEN: str | None
    CANVAS_SESSION_COOKIE: str | None


def canvas_auth_from_settings(settings: CanvasSettings) -> CanvasAuth:
    """토큰이 있으면 토큰, 없으면 세션 쿠키. 둘 다 없으면 LmsAuthError."""
    token = (getattr(settings, "CANVAS_ACCESS_TOKEN", None) or "").strip()
    cookie = (getattr(settings, "CANVAS_SESSION_COOKIE", None) or "").strip()
    if token:
        return BearerTokenAuth(token)
    if cookie:
        return SessionCookieAuth(cookie)
    raise LmsAuthError(
        "Canvas 인증 정보가 없습니다: backend/.env에 CANVAS_ACCESS_TOKEN 또는 CANVAS_SESSION_COOKIE를 넣으세요"
    )


def get_adapter(
    provider: LmsProvider | str,
    settings: Any = None,
    *,
    transport: httpx.BaseTransport | None = None,
) -> LmsAdapter:
    """provider에 맞는 어댑터를 만든다. settings를 안 주면 app.config.settings를 쓴다.

    transport: 테스트용(httpx.MockTransport). 평소에는 넘기지 않는다.
    """
    try:
        kind = LmsProvider(str(provider).lower())
    except ValueError:
        raise LmsNotSupportedError(f"지원하지 않는 LMS입니다: {provider}") from None

    if settings is None:
        from app.config import settings as app_settings

        settings = app_settings

    if kind is LmsProvider.CANVAS:
        return CanvasAdapter(
            settings.CANVAS_BASE_URL,
            canvas_auth_from_settings(settings),
            transport=transport,
        )
    if kind is LmsProvider.MOODLE:
        return MoodleAdapter(getattr(settings, "MOODLE_BASE_URL", None))
    raise LmsNotSupportedError(f"지원하지 않는 LMS입니다: {provider}")  # pragma: no cover
