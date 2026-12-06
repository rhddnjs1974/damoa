"""로그인·가입과 내 eClass 토큰 API.

- POST   /api/auth/signup   가입(가입 코드 필요) 후 바로 로그인
- POST   /api/auth/login    로그인. 쿠키(damoa_session)를 심는다
- POST   /api/auth/logout   쿠키를 지우고 이 출처의 브라우저 캐시도 지운다(Clear-Site-Data, 11/20 재검토 2번)
- GET    /api/auth/me       로그인한 사용자와 eClass 연결 상태(활동 기록은 로그인한 요청마다 하루 한 번, deps.get_current_user)
- PUT    /api/auth/analytics 사용 통계(Amplitude) 보내기 동의·철회(11/16 결정: 기본 꺼짐)
- PUT    /api/lms/token     내 eClass 액세스 토큰 저장(eClass에 한 번 물어 확인한 뒤 암호문으로)
- DELETE /api/lms/token     저장한 토큰 지우기

11/20 6번 묶음: 가입은 개인정보 처리 안내 동의(privacy_agreed)가 있어야 받는다. SIGNUP_CODE면 팀원, PILOT_SIGNUP_CODE면
파일럿 참가자(cohort=pilot). 11/28 회의 결정으로 파일럿 참가자도 팀원처럼 eClass 토큰을 넣는다(처음 11/20 결정 13은 연결 없이 참여였음).
/api/auth/me는 privacy_required(지금 판 안내에 아직 동의하지 않음. 시연·시험 계정은 늘 false)를 준다. 비밀번호·탈퇴 등은
app/api/account.py.

토큰 원문은 응답·로그에 넣지 않는다. 쿠키는 HttpOnly, SameSite=Lax, 배포 서버에서는 Secure.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session, object_session

from app.api.deps import (
    SESSION_COOKIE,
    AdapterFactory,
    ai_tools_enabled,
    get_adapter_factory,
    get_current_user,
    get_lms,
    get_secret,
    note_active,
    lms_configured,
    session_lifetime,
)
from app.config import settings
from app.db import get_session
from app.domain.models import ConnectionStatus, LmsConnection, User, utcnow
from app.domain.models import UserCohort  # 11/20 6번 묶음: 사용자 구분
from app.domain.services.auth import (
    MIN_SIGNUP_CODE,
    AuthError,
    LoginThrottle,
    authenticate,
    make_session_token,
    min_signup_code_chars,
    normalize_email,
    signup,
)
from app.domain.services import schools
from app.domain.services.account import eclass_data_exists
from app.domain.services.lms_sync import connection_problem
from app.domain.services.metrics import log_event
from app.domain.services.privacy import PRIVACY_VERSION, privacy_contact
from app.domain.services.token_box import encrypt_token
from app.integrations.lms.base import LmsAuthError, LmsError

router = APIRouter(tags=["auth"])
throttle = LoginThrottle()  # 로그인: (IP, 이메일)마다 5번/분
ip_throttle = LoginThrottle(limit=20)  # 로그인·가입: IP마다 20번/분(여러 이메일을 돌려 가며 시도하는 경우)
# 배포 서버의 가입 코드 최소 길이 MIN_SIGNUP_CODE는 app/domain/services/auth.py에 둔다(파일럿 현황 카드와 같은 규칙을 쓰게)

MAX_TOKEN_CHARS = 500


class SignupIn(BaseModel):
    email: str = Field(max_length=255)
    password: str = Field(max_length=200)
    display_name: str = Field(max_length=100)
    signup_code: str = Field(max_length=200)
    privacy_agreed: bool = False  # 가입 화면의 개인정보 처리 안내 동의 체크(필수)


class LoginIn(BaseModel):
    email: str = Field(max_length=255)
    password: str = Field(max_length=200)


class SchoolOut(BaseModel):
    key: str
    name: str
    base_url: str


class LmsOut(BaseModel):
    base_url: str
    # 12/6: 학교마다 eClass 주소가 다르다. school은 지금 연결한 학교(목록에 없는 주소면 None, 내 PC·테스트용 주소)
    school: SchoolOut | None = None
    schools: list[SchoolOut] = []
    can_change_school: bool = False  # eClass 토큰과 가져온 데이터가 없을 때만 학교를 바꿀 수 있다
    configured: bool  # 동기화할 수 있는지
    token_saved: bool  # 내가 화면에서 넣은 토큰이 있는지
    token_set_at: datetime | None
    status: str
    last_synced_at: datetime | None
    problem: Literal["auth", "sync", "internal"] | None  # 'auth'면 토큰을 새로 넣어야 함(만료·삭제), 'sync'면 eClass 쪽 문제


class AnalyticsOut(BaseModel):
    consent: bool | None  # None = 아직 묻지 않음
    # 보낼 곳이 설정돼 있을 때만(Amplitude 브라우저 키는 공개 키). 없으면 화면은 아무것도 보내지 않는다
    api_key: str | None
    server_zone: str = "EU"  # 11/16 결정


class MeOut(BaseModel):
    id: uuid.UUID
    email: str | None
    display_name: str
    lms: LmsOut
    is_admin: bool  # 지표 화면(ADMIN_EMAILS)
    analytics: AnalyticsOut
    # 11/20 6번 묶음. cohort: team / pilot / demo / test(사용 통계 속성, 팀원 전용 입력, 파일럿 화면). privacy_required: 지금 판의
    # 개인정보 처리 안내에 아직 동의하지 않음(화면이 동의 화면으로 막는다). privacy_version: 지금 판 번호
    cohort: str = UserCohort.TEAM.value
    privacy_required: bool = False
    privacy_version: str = PRIVACY_VERSION
    # 11/26: AI 학습 도구를 켰는지(배포 설정 AI_TOOLS_ENABLED, 기본 꺼짐). 화면은 이 값으로 메뉴·버튼·주소를 숨긴다
    ai_tools: bool = False


class AnalyticsIn(BaseModel):
    consent: bool


class TokenIn(BaseModel):
    token: str = Field(min_length=1, max_length=MAX_TOKEN_CHARS)


def _bad(message: str, code: int = status.HTTP_400_BAD_REQUEST) -> HTTPException:
    return HTTPException(status_code=code, detail={"message": message})


def _client_ip(request: Request) -> str:
    # Vercel은 실제 접속 IP를 x-forwarded-for 첫 값으로 넘긴다. 내 PC에서는 연결 주소
    forwarded = request.headers.get("x-forwarded-for", "")
    return forwarded.split(",")[0].strip() or (request.client.host if request.client else "?")


def _set_cookie(response: Response, user: User, secret: str) -> None:
    lifetime = session_lifetime()
    response.set_cookie(
        SESSION_COOKIE,
        make_session_token(user.id, secret, lifetime, epoch=user.session_epoch or 0),
        max_age=int(lifetime.total_seconds()),
        httponly=True,
        samesite="lax",
        secure=settings.is_production,
        path="/",
    )


def _school_out(school: schools.School) -> SchoolOut:
    return SchoolOut(key=school.key, name=school.name, base_url=school.base_url)


def _lms_out(connection: LmsConnection) -> LmsOut:
    session = object_session(connection)
    current = schools.school_by_url(connection.base_url)
    return LmsOut(
        base_url=connection.base_url,
        school=_school_out(current) if current else None,
        schools=[_school_out(s) for s in schools.SCHOOLS],
        can_change_school=session is not None and not eclass_data_exists(session, connection.user_id),
        configured=lms_configured(connection),
        token_saved=bool(connection.token_ciphertext),
        token_set_at=connection.token_set_at,
        status=str(connection.status),
        last_synced_at=connection.last_synced_at,
        problem=connection_problem(connection) if lms_configured(connection) else None,
    )


def is_admin(user: User) -> bool:
    return bool(user.email) and user.email.strip().lower() in settings.admin_emails


def _me(user: User, connection: LmsConnection) -> MeOut:
    return MeOut(
        id=user.id, email=user.email, display_name=user.display_name, lms=_lms_out(connection),
        is_admin=is_admin(user),
        analytics=AnalyticsOut(consent=user.analytics_consent, api_key=analytics_key_for(user)),
        cohort=str(user.cohort or UserCohort.TEAM), privacy_required=privacy_required(user),
        ai_tools=ai_tools_enabled(),
    )


# 시연(demo)·시험(test) 계정의 사용 통계는 보내지 않는다(11/20 6번 묶음). 받을 곳(키)을 주지 않으면 화면이 SDK를 불러오지도 않고
# 동의 안내도 띄우지 않는다(시연 중에 안내가 뜨지 않게)
NO_ANALYTICS_COHORTS = frozenset({UserCohort.DEMO, UserCohort.TEST})
# 시연·시험 계정은 개인정보 동의 화면으로 막지 않는다(합성 데이터만 쓰는 계정. 시연 중에 동의 화면이 뜨지 않게)
NO_PRIVACY_GATE_COHORTS = frozenset({UserCohort.DEMO, UserCohort.TEST})


def privacy_required(user: User) -> bool:
    """지금 판의 개인정보 안내에 아직 동의하지 않아 화면이 동의 화면으로 막아야 하는지."""
    if user.cohort in NO_PRIVACY_GATE_COHORTS:
        return False
    return user.privacy_version != PRIVACY_VERSION


def analytics_key_for(user: User) -> str | None:
    if user.cohort in NO_ANALYTICS_COHORTS:
        return None
    return settings.AMPLITUDE_API_KEY


def _mark_active(session: Session, user: User) -> None:
    # 로그인한 요청과 같은 방식(하루 한 번, 실패해도 로그인·가입은 그대로 성공, 11/16 검토)
    note_active(session, user)


@router.post("/auth/signup", response_model=MeOut, status_code=status.HTTP_201_CREATED)
def signup_route(
    body: SignupIn,
    request: Request,
    response: Response,
    session: Session = Depends(get_session),
    secret: str = Depends(get_secret),
) -> MeOut:
    if not ip_throttle.take("signup:" + _client_ip(request)):
        raise _bad("시도가 너무 많습니다. 1분 뒤에 다시 해 주세요", status.HTTP_429_TOO_MANY_REQUESTS)
    if normalize_email(body.email) in settings.admin_emails:
        # 관리자 이메일은 가입으로 차지할 수 없다(이메일 확인이 없어 누가 먼저 가입하면 지표 화면을 보게 됨, 11/16 검토).
        # 관리자는 먼저 가입한 뒤 ADMIN_EMAILS에 넣는다
        raise _bad("이 이메일로는 가입할 수 없습니다")
    if not body.privacy_agreed:
        raise _bad("개인정보 처리 안내를 읽고 동의해야 가입할 수 있습니다")
    try:
        user = signup(
            session,
            email=body.email,
            password=body.password,
            display_name=body.display_name,
            code=body.signup_code,
            expected_code=settings.SIGNUP_CODE,
            min_code_chars=min_signup_code_chars(settings.is_production),
            pilot_code=settings.PILOT_SIGNUP_CODE,
            pilot_limit=settings.PILOT_SIGNUP_LIMIT,
            pilot_open=privacy_contact() is not None,
            privacy_version=PRIVACY_VERSION,
        )
        session.commit()
    except AuthError as exc:
        session.rollback()
        raise _bad(str(exc)) from None
    _set_cookie(response, user, secret)
    _mark_active(session, user)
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
    ip = _client_ip(request)
    key = f"{ip}|{normalize_email(body.email)}"
    # 확인하기 전에 먼저 센다(동시 요청이 모두 통과하지 않게)
    if not ip_throttle.take("login:" + ip) or not throttle.take(key):
        raise _bad("로그인 시도가 너무 많습니다. 1분 뒤에 다시 해 주세요", status.HTTP_429_TOO_MANY_REQUESTS)
    try:
        user = authenticate(session, body.email, body.password)
    except AuthError as exc:
        raise _bad(str(exc), status.HTTP_401_UNAUTHORIZED) from None
    throttle.succeeded(key)
    ip_throttle.refund("login:" + ip)  # 맞게 로그인한 것은 IP 상한에서 빼 준다(같은 와이파이의 여러 사람)
    _set_cookie(response, user, secret)
    _mark_active(session, user)
    _, connection = get_lms(user, session)
    return _me(user, connection)


@router.post("/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout_route(
    request: Request, response: Response, session: Session = Depends(get_session), secret: str = Depends(get_secret)
) -> Response:
    """쿠키를 지우고, 로그인돼 있었으면 세션 세대를 올려 이 사용자의 다른 쿠키(복사된 것 포함)도 무효로 한다.

    Clear-Site-Data: "cache"로 이 출처의 브라우저 HTTP 캐시도 지운다(11/20 재검토 2번). 원본 열기 응답은 no-cache라 일반
    이동에서는 매번 서버에 묻지만, 뒤로·앞으로 이동과 닫은 탭 다시 열기는 브라우저가 묻지 않고 캐시를 그대로 쓴다. 공용 PC에서
    로그아웃한 뒤 다음 사람이 닫은 탭을 다시 열어 앞사람의 원본을 보지 못하게 한다. 화면 번들도 같은 출처라 함께 지워져
    로그아웃 뒤 첫 화면은 번들을 다시 받는다(로그아웃 한 번에 한 번).
    """
    try:
        user = get_current_user(request, session, secret)
    except HTTPException:
        user = None
    if user is not None:
        user.session_epoch = (user.session_epoch or 0) + 1
        session.commit()
    response.delete_cookie(SESSION_COOKIE, path="/", httponly=True, samesite="lax", secure=settings.is_production)
    response.headers["Clear-Site-Data"] = '"cache"'
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


@router.get("/auth/me", response_model=MeOut)
def me_route(lms: tuple[User, LmsConnection] = Depends(get_lms)) -> MeOut:
    return _me(*lms)  # 활동 기록은 로그인한 요청마다(하루 한 번) deps.get_current_user가 남긴다


@router.put("/auth/analytics", response_model=MeOut)
def set_analytics_consent(
    body: AnalyticsIn, session: Session = Depends(get_session), lms: tuple[User, LmsConnection] = Depends(get_lms)
) -> MeOut:
    """사용 통계 보내기 동의·철회. 언제 바꿨는지 남긴다(동의 기록)."""
    user, connection = lms
    if user.analytics_consent != body.consent:
        user.analytics_consent = body.consent
        user.analytics_consent_at = utcnow()
        log_event(session, "privacy.analytics_consent", user_id=user.id, props={"consent": body.consent})
        session.commit()
    return _me(user, connection)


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
    # 11/28 팀 회의 결정: 파일럿 참가자도 eClass를 연결한다(11/20 결정 13을 바꿈. 파일럿 데이터는 토큰 포함 12/31에 지움)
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


class SchoolIn(BaseModel):
    school: str = Field(min_length=1, max_length=20)


@router.put("/lms/school", response_model=LmsOut)
def change_school(
    body: SchoolIn,
    session: Session = Depends(get_session),
    lms: tuple[User, LmsConnection] = Depends(get_lms),
) -> LmsOut:
    """eClass를 연결할 학교를 바꾼다(12/6). 목록에 있는 학교만, eClass 토큰과 가져온 데이터가 없을 때만.

    두 학교 데이터가 섞이면 eClass 번호가 겹칠 수 있어서다(app/domain/services/schools.py). 바꾸면 토큰이 없는
    이전 연동 행은 지우고 새 학교로 하나 만든다(동기화 기록은 연동이 비워진 채 남는다).
    """
    user, connection = lms
    school = schools.school_by_key(body.school.strip())
    if school is None:
        raise _bad("연결할 수 없는 학교입니다")
    if connection.base_url == school.base_url:
        return _lms_out(connection)
    if eclass_data_exists(session, user.id):
        raise _bad(
            "학교를 바꾸려면 먼저 아래 'eClass에서 가져온 데이터만 지우기'에서 eClass 연결과 가져온 데이터를 지워 주세요",
            status.HTTP_409_CONFLICT,
        )
    session.execute(sa.delete(LmsConnection).where(LmsConnection.user_id == user.id))
    connection = LmsConnection(
        user_id=user.id, provider=connection.provider, base_url=school.base_url, status=ConnectionStatus.ACTIVE
    )
    session.add(connection)
    log_event(session, "lms.school_changed", user_id=user.id, props={"school": school.key})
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


__all__ = ["MIN_SIGNUP_CODE", "router", "throttle", "get_current_user"]
