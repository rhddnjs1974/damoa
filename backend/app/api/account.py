"""계정 관리 API(11/20 6번 묶음, 후보 5): 개인정보 안내·동의, 비밀번호 바꾸기·재설정, 탈퇴, eClass 데이터만 지우기.

- GET  /api/privacy                      개인정보 처리 안내의 판 번호와 운영 값(로그인 없이)
- PUT  /api/auth/privacy                 지금 판의 안내에 동의(동의 시각과 판을 남김)
- POST /api/auth/password                비밀번호 바꾸기(지금 비밀번호 확인). 다른 기기는 로그아웃, 지금 기기는 새 쿠키로 유지
- POST /api/auth/password-reset          비밀번호 잊음: 이메일 + 관리자가 준 재설정 코드 + 새 비밀번호(로그인 없이)
- POST /api/admin/password-reset-codes   관리자만: 사용자 이메일로 1시간짜리 한 번 쓰는 재설정 코드 발급(화면에 한 번만 보임)
- GET  /api/account/eclass-data          eClass에서 가져온 데이터 개수(지우기 전 확인)
- DELETE /api/account/eclass-data        eClass 연결과 가져온 데이터만 지우기(내가 올린 파일은 남고 과목 연결만 풀림.
                                         동기화 기록은 개수만 남김)
- POST /api/account/delete               탈퇴하고 내 데이터 지우기(비밀번호와 확인 문구, 의견 글 포함). 응답과 함께 로그아웃

메일 서비스는 붙이지 않는다. 재설정 코드는 관리자가 화면에서 발급해 본인에게 직접 전한다. 코드는 해시만 저장하고,
발급 기록(event_logs)에는 사람 번호도 이메일도 넣지 않는다. 비밀번호·코드는 응답·로그에 넣지 않는다(발급 응답의 코드만 예외).
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.auth import MeOut, _bad, _client_ip, _me, _set_cookie, is_admin
from app.api.deps import SESSION_COOKIE, get_current_user, get_lms, get_secret, get_storage_dir
from app.api.files import _remove_local
from app.api.metrics import require_admin
from app.api.sync import STALE_AFTER
from app.config import settings
from app.db import get_session
from app.domain.models import LmsConnection, SyncRun, SyncStatus, User, utcnow
from app.domain.services.account import EclassCounts, delete_account_rows, delete_eclass_rows, eclass_counts
from app.domain.services.auth import (
    RESET_CODE_LIFETIME,
    AuthError,
    LoginThrottle,
    change_password,
    issue_reset_code,
    normalize_email,
    reset_with_code,
    verify_password,
)
from app.domain.services.metrics import log_event
from app.domain.services.my_files import unreferenced_keys
from app.domain.services.privacy import OPERATOR, PILOT_DATA_DELETE_DATE, PRIVACY_VERSION, privacy_contact
from app.integrations.blob_store import BLOB_KEY_PREFIX, blob_enabled, delete_blob, list_blobs

router = APIRouter(tags=["account"])
logger = logging.getLogger(__name__)

# 탈퇴 확인 문구. 화면이 이 글자를 그대로 적게 한다
DELETE_CONFIRM_TEXT = "탈퇴"


class _HourThrottle(LoginThrottle):
    WINDOW = 3600.0


# 지금 비밀번호를 확인하는 요청(비밀번호 바꾸기, 탈퇴): 사용자마다 5번/분(쿠키를 훔친 사람이 비밀번호를 맞혀 보지 못하게)
password_throttle = LoginThrottle()
# 재설정 코드로 바꾸기: 이메일마다 5번/시간(정한 값), IP마다 20번/분. 코드 하나로 틀릴 수 있는 횟수는 DB에서 따로 센다
reset_email_throttle = _HourThrottle(limit=5)
reset_ip_throttle = LoginThrottle(limit=20)

_NO_STORE = {"Cache-Control": "no-store"}


# ---------------------------------------------------------------------------
# 개인정보 처리 안내와 동의
# ---------------------------------------------------------------------------


class PrivacyInfoOut(BaseModel):
    version: str  # 안내 판 번호(예: 2026-11-20)
    operator: str  # 운영 주체
    contact: str | None  # 문의 연락처. 비어 있으면 아직 정하지 않음(그동안 외부 참가자 가입을 받지 않음)
    pilot_delete_date: str  # 파일럿 데이터를 지우는 날
    analytics_enabled: bool  # 이 서버에 사용 통계(Amplitude) 받을 곳이 설정돼 있는지


@router.get("/privacy", response_model=PrivacyInfoOut)
def privacy_info() -> PrivacyInfoOut:
    return PrivacyInfoOut(
        version=PRIVACY_VERSION, operator=OPERATOR, contact=privacy_contact(),
        pilot_delete_date=PILOT_DATA_DELETE_DATE, analytics_enabled=bool(settings.AMPLITUDE_API_KEY),
    )


class PrivacyAgreeIn(BaseModel):
    version: str = Field(max_length=32)


@router.put("/auth/privacy", response_model=MeOut)
def agree_privacy(
    body: PrivacyAgreeIn, session: Session = Depends(get_session), lms: tuple[User, LmsConnection] = Depends(get_lms)
) -> MeOut:
    """화면이 보여 준 판(version)이 지금 판과 같을 때만 동의로 남긴다(옛 화면에서 누른 동의가 새 판 동의로 남지 않게)."""
    user, connection = lms
    if body.version != PRIVACY_VERSION:
        raise _bad("개인정보 처리 안내가 바뀌었습니다. 새로고침한 뒤 새 안내를 읽고 다시 동의해 주세요", status.HTTP_409_CONFLICT)
    if user.privacy_version != PRIVACY_VERSION:
        user.privacy_agreed_at = utcnow()
        user.privacy_version = PRIVACY_VERSION
        log_event(session, "privacy.agreed", user_id=user.id, props={"version": PRIVACY_VERSION})
        session.commit()
    return _me(user, connection)


# ---------------------------------------------------------------------------
# 비밀번호 바꾸기와 재설정
# ---------------------------------------------------------------------------


class PasswordChangeIn(BaseModel):
    current_password: str = Field(max_length=200)
    new_password: str = Field(max_length=200)


@router.post("/auth/password", status_code=status.HTTP_204_NO_CONTENT)
def change_password_route(
    body: PasswordChangeIn,
    response: Response,
    session: Session = Depends(get_session),
    user: User = Depends(get_current_user),
    secret: str = Depends(get_secret),
) -> Response:
    """바꾸면 세션 세대가 올라 다른 기기의 로그인이 모두 풀린다. 지금 기기는 새 세대로 쿠키를 다시 심어 그대로 쓴다."""
    if not password_throttle.take(f"pw:{user.id}"):
        raise _bad("시도가 너무 많습니다. 1분 뒤에 다시 해 주세요", status.HTTP_429_TOO_MANY_REQUESTS)
    try:
        change_password(user, body.current_password, body.new_password)
    except AuthError as exc:
        session.rollback()
        raise _bad(str(exc)) from None
    log_event(session, "auth.password_changed", user_id=user.id, props={})
    session.commit()
    password_throttle.succeeded(f"pw:{user.id}")
    _set_cookie(response, user, secret)
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


class PasswordResetIn(BaseModel):
    email: str = Field(max_length=255)
    code: str = Field(max_length=40)
    new_password: str = Field(max_length=200)


@router.post("/auth/password-reset", status_code=status.HTTP_204_NO_CONTENT)
def reset_password_route(body: PasswordResetIn, request: Request, session: Session = Depends(get_session)) -> Response:
    """로그인 없이 이메일 + 재설정 코드로 비밀번호를 바꾼다. 바꾼 뒤에는 새 비밀번호로 로그인한다(다른 기기 로그인은 모두 풀림)."""
    email = normalize_email(body.email)
    # 확인하기 전에 먼저 센다(동시 요청이 모두 통과하지 않게, auth.LoginThrottle 설명)
    if not reset_ip_throttle.take("reset:" + _client_ip(request)) or not reset_email_throttle.take("reset:" + email):
        raise _bad("시도가 너무 많습니다. 한 시간 뒤에 다시 해 주세요", status.HTTP_429_TOO_MANY_REQUESTS)
    try:
        user = reset_with_code(session, email, body.code, body.new_password)
    except AuthError as exc:
        session.commit()  # 틀린 횟수·만료로 버린 코드를 저장한다
        raise _bad(str(exc)) from None
    log_event(session, "auth.password_reset", user_id=user.id, props={})
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


class ResetCodeIn(BaseModel):
    email: str = Field(max_length=255)


class ResetCodeOut(BaseModel):
    code: str  # 이 응답에서 한 번만 보인다(서버에는 해시만 있음)
    expires_at: datetime


@router.post("/admin/password-reset-codes", response_model=ResetCodeOut)
def issue_reset_code_route(
    body: ResetCodeIn, response: Response, session: Session = Depends(get_session), _admin: User = Depends(require_admin)
) -> ResetCodeOut:
    """관리자만. 그 이메일의 사용자에게 새 재설정 코드를 만든다(전에 준 코드는 무효). 발급 기록에는 사람 번호도 이메일도 넣지 않는다."""
    user = session.scalars(sa.select(User).where(User.email == normalize_email(body.email))).first()
    if user is None or not user.password_hash:
        raise _bad("그 이메일로 가입한 계정이 없습니다", status.HTTP_404_NOT_FOUND)
    code = issue_reset_code(user)
    log_event(session, "auth.reset_code_issued", user_id=None, props={"hours": int(RESET_CODE_LIFETIME.total_seconds() // 3600)})
    session.commit()
    response.headers.update(_NO_STORE)
    return ResetCodeOut(code=code, expires_at=user.reset_code_expires_at or utcnow())


# ---------------------------------------------------------------------------
# eClass 데이터만 지우기
# ---------------------------------------------------------------------------


class EclassDataOut(BaseModel):
    connected: bool
    terms: int
    courses: int
    assignments: int
    files: int  # 제출물 첨부
    lecture_materials: int  # 12/6 eClass에서 받은 강의 자료(함께 지워짐)
    calendar_events: int
    artifacts: int  # 과목과 함께 지워지는 내 AI 결과물
    my_files_unlinked: int  # 남지만 과목 연결이 풀리는 내가 올린 파일
    assignment_links: int  # 풀리는 '과제에 붙인 내 파일' 연결(다시 동기화해도 돌아오지 않음)


def _eclass_out(c: EclassCounts) -> EclassDataOut:
    return EclassDataOut(
        connected=c.connected, terms=c.terms, courses=c.courses, assignments=c.assignments, files=c.files, lecture_materials=c.lecture_materials,
        calendar_events=c.calendar_events, artifacts=c.artifacts, my_files_unlinked=c.my_files_unlinked,
        assignment_links=c.assignment_links,
    )


@router.get("/account/eclass-data", response_model=EclassDataOut)
def eclass_data(session: Session = Depends(get_session), user: User = Depends(get_current_user)) -> EclassDataOut:
    return _eclass_out(eclass_counts(session, user.id))


@router.delete("/account/eclass-data", response_model=EclassDataOut)
def delete_eclass_data(
    session: Session = Depends(get_session),
    user: User = Depends(get_current_user),
    storage_dir: Path = Depends(get_storage_dir),
) -> EclassDataOut:
    """동기화가 도는 중이면 거절한다(지운 뒤에 동기화가 다시 넣지 않게). 돌려주는 값은 지운 개수."""
    running = session.scalars(
        sa.select(SyncRun.id).where(
            SyncRun.user_id == user.id, SyncRun.status == SyncStatus.RUNNING, SyncRun.started_at >= utcnow() - STALE_AFTER
        ).limit(1)
    ).first()
    if running is not None:
        raise _bad("동기화가 진행 중입니다. 끝난 뒤에 다시 해 주세요", status.HTTP_409_CONFLICT)
    user_id = user.id
    c = delete_eclass_rows(session, user_id)
    log_event(session, "account.eclass_data_deleted", user_id=user_id, props={"courses": c.courses, "files": c.files})
    session.commit()
    _remove_stored(session, storage_dir, c.storage_keys, user_id=None)
    return _eclass_out(c)


# ---------------------------------------------------------------------------
# 탈퇴
# ---------------------------------------------------------------------------


@dataclass
class PurgeResult:
    files: int  # 지운 파일 행 수
    blobs_removed: int  # 지운 Blob 실물 수
    blob_failed: bool  # Blob 실물을 지우지 못함(하루 1회 고아 정리가 다시 지움)
    local_failed: int  # 지우지 못한 내 PC 저장 실물 수


Lister = Callable[[str], Iterable[tuple[str, int, datetime]]]
Deleter = Callable[[list[str]], None]


def _remove_stored(
    session: Session,
    storage_dir: Path,
    storage_keys: list[str],
    *,
    user_id: uuid.UUID | None,
    lister: Lister | None = None,
    deleter: Deleter | None = None,
) -> tuple[int, bool, int]:
    """DB를 저장한 뒤 실물을 지운다. user_id를 주면 Blob의 u/<id>/ 아래 실물을 모두 지운다(등록하지 않은 실물까지).

    다른 행이 쓰는 실물은 지우지 않는다(내 PC 저장은 같은 내용을 여러 사용자가 한 실물로 씀). Blob을 지우지 못하면 기록만
    남긴다. 행이 없는 u/<id>/ 실물은 하루 1회 고아 정리(app/api/files.py sweep_orphan_blobs)가 2시간 지난 것부터 다시 지운다.
    """
    blob_keys = [k[len(BLOB_KEY_PREFIX):] for k in storage_keys if k.startswith(BLOB_KEY_PREFIX)]
    local_keys = [k for k in storage_keys if not k.startswith(BLOB_KEY_PREFIX)]
    removed, failed = 0, False
    if user_id is not None and (lister is not None or blob_enabled()):
        try:
            paths = {p for p, _size, _at in (lister or list_blobs)(f"u/{user_id}/")}
            blob_keys = sorted(paths | set(blob_keys))
        except Exception as exc:  # noqa: BLE001  목록을 못 읽어도 아는 실물은 지운다
            logger.warning("탈퇴한 사용자의 Blob 목록을 읽지 못함(%s)", type(exc).__name__)
            failed = True
    if blob_keys:
        free = [k[len(BLOB_KEY_PREFIX):] for k in unreferenced_keys(session, [BLOB_KEY_PREFIX + k for k in blob_keys])]
        session.commit()
        if free and (deleter is not None or blob_enabled()):
            try:
                (deleter or delete_blob)(free)
                removed = len(free)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Blob 실물 %d개를 지우지 못함(%s)", len(free), type(exc).__name__)
                failed = True
        elif free:
            logger.warning("Blob 설정이 없어 실물 %d개를 지우지 못함(하루 1회 정리에 맡김)", len(free))
            failed = True
    local_failed = _remove_local(session, storage_dir, local_keys)
    return removed, failed, local_failed


def purge_account(
    session: Session,
    user_id: uuid.UUID,
    storage_dir: Path,
    *,
    lister: Lister | None = None,
    deleter: Deleter | None = None,
) -> PurgeResult:
    """계정과 딸린 데이터를 지우고(commit까지) 실물을 지운다. 탈퇴 화면과 scripts/delete_pilot_data.py가 같이 쓴다.

    지표용 기록은 사람 번호만 비워 남고, 의견 글은 지운다(app/domain/services/account.py). 발급 기록처럼 사람 번호 없는
    'account.deleted'를 남긴다(구분과 지운 파일·의견 글 수만).
    """
    user = session.get(User, user_id)
    cohort = str(user.cohort) if user is not None else None
    rows = delete_account_rows(session, user_id)
    log_event(session, "account.deleted", user_id=None,
              props={"cohort": cohort, "files": rows.files, "feedback": rows.feedback})
    session.commit()
    removed, failed, local_failed = _remove_stored(
        session, storage_dir, rows.storage_keys, user_id=user_id, lister=lister, deleter=deleter
    )
    return PurgeResult(files=rows.files, blobs_removed=removed, blob_failed=failed, local_failed=local_failed)


class AccountDeleteIn(BaseModel):
    password: str = Field(max_length=200)
    confirm: str = Field(max_length=40)


class AccountDeleteOut(BaseModel):
    files: int
    blob_failed: bool  # 저장소 실물 일부를 바로 지우지 못함(하루 안에 자동 정리)
    local_failed: int


def get_blob_lister() -> Lister | None:
    """시험은 가짜로 바꿔 끼운다. None이면 Blob 설정이 있을 때 실제 저장소 목록을 읽는다."""
    return None


def get_blob_deleter() -> Deleter | None:
    return None


@router.post("/account/delete", response_model=AccountDeleteOut)
def delete_account(
    body: AccountDeleteIn,
    response: Response,
    session: Session = Depends(get_session),
    user: User = Depends(get_current_user),
    storage_dir: Path = Depends(get_storage_dir),
    lister: Lister | None = Depends(get_blob_lister),
    deleter: Deleter | None = Depends(get_blob_deleter),
) -> AccountDeleteOut:
    if not password_throttle.take(f"pw:{user.id}"):
        raise _bad("시도가 너무 많습니다. 1분 뒤에 다시 해 주세요", status.HTTP_429_TOO_MANY_REQUESTS)
    if not verify_password(body.password or "", user.password_hash):
        raise _bad("비밀번호가 맞지 않습니다")
    if body.confirm.strip() != DELETE_CONFIRM_TEXT:
        raise _bad(f"확인 칸에 '{DELETE_CONFIRM_TEXT}'라고 적어 주세요")
    password_throttle.succeeded(f"pw:{user.id}")
    result = purge_account(session, user.id, storage_dir, lister=lister, deleter=deleter)
    response.delete_cookie(SESSION_COOKIE, path="/", httponly=True, samesite="lax", secure=settings.is_production)
    response.headers["Clear-Site-Data"] = '"cache"'  # 로그아웃과 같이 이 출처의 브라우저 캐시도 지운다
    return AccountDeleteOut(files=result.files, blob_failed=result.blob_failed, local_failed=result.local_failed)


__all__ = ["router", "purge_account", "PurgeResult", "is_admin"]
