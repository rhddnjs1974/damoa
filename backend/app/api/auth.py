"""로그인·가입과 내 eClass 토큰 API.

- POST   /api/auth/signup   가입(가입 코드 필요) 후 바로 로그인
- POST   /api/auth/login    로그인. 쿠키(damoa_session)를 심는다
- POST   /api/auth/logout   쿠키를 지운다
- GET    /api/auth/me       로그인한 사용자와 eClass 연결 상태
- PUT    /api/lms/token     내 eClass 액세스 토큰 저장(eClass에 한 번 물어 확인한 뒤 암호문으로)
- DELETE /api/lms/token     저장한 토큰 지우기

토큰 원문은 응답·로그에 넣지 않는다. 쿠키는 HttpOnly, SameSite=Lax, 배포 서버에서는 Secure.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import (
    SESSION_COOKIE,
    AdapterFactory,
    get_adapter_factory,
    get_current_user,
    get_lms,
    get_secret,
    lms_configured,
    session_lifetime,
)
from app.config import settings
from app.db import get_session
from app.domain.models import ConnectionStatus, LmsConnection, User, utcnow
from app.domain.services.auth import (
    AuthError,
    LoginThrottle,
    authenticate,
    make_session_token,
    normalize_email,
    signup,
)
from app.domain.services.token_box import encrypt_token
from app.integrations.lms.base import LmsAuthError, LmsError

router = APIRouter(tags=["auth"])
throttle = LoginThrottle()

MAX_TOKEN_CHARS = 500


class SignupIn(BaseModel):
    email: str = Field(max_length=255)
    password: str = Field(max_length=200)
    display_name: str = Field(max_length=100)
    signup_code: str = Field(max_length=200)


class LoginIn(BaseModel):
    email: str = Field(max_length=255)
    password: str = Field(max_length=200)


class LmsOut(BaseModel):
    base_url: str
    configured: bool  # 동기화할 수 있는지
    token_saved: bool  # 내가 화면에서 넣은 토큰이 있는지
    token_set_at: datetime | None
    status: str
    last_synced_at: datetime | None


class MeOut(BaseModel):
    id: uuid.UUID
    email: str | None
    display_name: str
    lms: LmsOut


class TokenIn(BaseModel):
    token: str = Field(min_length=1, max_length=MAX_TOKEN_CHARS)


def _bad(message: str, code: int = status.HTTP_400_BAD_REQUEST) -> HTTPException:
    return HTTPException(status_code=code, detail={"message": message})


def _set_cookie(response: Response, user: User, secret: str) -> None:
    lifetime = session_lifetime()
    response.set_cookie(
        SESSION_COOKIE,
        make_session_token(user.id, secret, lifetime),
        max_age=int(lifetime.total_seconds()),
        httponly=True,
        samesite="lax",
        secure=settings.is_production,
        path="/",
    )


def _lms_out(connection: LmsConnection) -> LmsOut:
    return LmsOut(
        base_url=connection.base_url,
        configured=lms_configured(connection),
        token_saved=bool(connection.token_ciphertext),
        token_set_at=connection.token_set_at,
        status=str(connection.status),
        last_synced_at=connection.last_synced_at,
    )


def _me(user: User, connection: LmsConnection) -> MeOut:
    return MeOut(id=user.id, email=user.email, display_name=user.display_name, lms=_lms_out(connection))


@router.post("/auth/signup", response_model=MeOut, status_code=status.HTTP_201_CREATED)
def signup_route(
    body: SignupIn,
    response: Response,
    session: Session = Depends(get_session),
    secret: str = Depends(get_secret),
) -> MeOut:
    try:
        user = signup(
            session,
            email=body.email,
            password=body.password,
            display_name=body.display_name,
            code=body.signup_code,
            expected_code=settings.SIGNUP_CODE,
        )
        session.commit()
    except AuthError as exc:
        session.rollback()
        raise _bad(str(exc)) from None
    _set_cookie(response, user, secret)
    _, connection = get_lms(user, session)
    return _me(user, connection)


@router.post("/auth/login", response_model=MeOut)
def login_route(
    body: LoginIn,
    request: Request,
    response: Response,
    session: Session = Depends(get_session),
    secret: str = Depends(get_secret),
) -> MeOut:
    key = normalize_email(body.email)
    if throttle.blocked(key):
        raise _bad("로그인 시도가 너무 많습니다. 1분 뒤에 다시 해 주세요", status.HTTP_429_TOO_MANY_REQUESTS)
    try:
        user = authenticate(session, body.email, body.password)
    except AuthError as exc:
        throttle.failed(key)
        raise _bad(str(exc), status.HTTP_401_UNAUTHORIZED) from None
    throttle.succeeded(key)
    _set_cookie(response, user, secret)
    _, connection = get_lms(user, session)
    return _me(user, connection)


@router.post("/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout_route(response: Response) -> Response:
    response.delete_cookie(SESSION_COOKIE, path="/", httponly=True, samesite="lax", secure=settings.is_production)
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


@router.get("/auth/me", response_model=MeOut)
def me_route(lms: tuple[User, LmsConnection] = Depends(get_lms)) -> MeOut:
    return _me(*lms)


@router.put("/lms/token", response_model=LmsOut)
def save_token(
    body: TokenIn,
    session: Session = Depends(get_session),
    lms: tuple[User, LmsConnection] = Depends(get_lms),
    secret: str = Depends(get_secret),
    adapter_factory: AdapterFactory = Depends(get_adapter_factory),
) -> LmsOut:
    """토큰이 실제로 되는지 eClass에 한 번 물어본 뒤 저장한다(틀린 토큰을 저장하지 않게)."""
    _, connection = lms
    token = body.token.strip()
    if not token or any(c.isspace() for c in token):
        raise _bad("토큰에 공백이 들어 있습니다. eClass에서 복사한 값을 그대로 넣어 주세요")
    probe = LmsConnection(
        user_id=connection.user_id,
        provider=connection.provider,
        base_url=connection.base_url,
        token_ciphertext=encrypt_token(token, secret),
    )
    try:
        with adapter_factory(probe) as adapter:
            adapter.get_current_user()
    except LmsAuthError:
        raise _bad("eClass가 이 토큰을 받지 않습니다(틀렸거나 만료됨). 새로 발급해 넣어 주세요") from None
    except LmsError:
        raise _bad("지금 eClass에 연결할 수 없어 토큰을 확인하지 못했습니다. 잠시 뒤 다시 해 주세요",
                   status.HTTP_502_BAD_GATEWAY) from None
    connection.token_ciphertext = probe.token_ciphertext
    connection.token_set_at = utcnow()
    connection.status = ConnectionStatus.ACTIVE
    connection.last_error = None
    session.commit()
    return _lms_out(connection)


@router.delete("/lms/token", response_model=LmsOut)
def delete_token(
    session: Session = Depends(get_session),
    lms: tuple[User, LmsConnection] = Depends(get_lms),
) -> LmsOut:
    _, connection = lms
    connection.token_ciphertext = None
    connection.token_set_at = None
    session.commit()
    return _lms_out(connection)


__all__ = ["router", "throttle", "get_current_user"]
