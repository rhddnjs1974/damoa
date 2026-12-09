"""파일 업로드·자동 분류 API.

- POST  /api/files                 여러 파일을 한 번에 올림 → 저장·본문 추출·자동 분류 결과(근거 포함)
- PATCH /api/files/{id}            과목·주차 고치기(→ classification_events 확정값, 수정률). 날짜 칸 파일은 drop_date로 주차를 채움
- POST  /api/files/{id}/confirm    지금 자리 그대로 확정("맞아요")
- GET   /api/files                 목록(과목별 / 분류 안 된 것)
- GET   /api/files/{id}/content    원본 열기(매번 로그인·소유 확인. 같은 판이면 304로 다시 받지 않음)
- DELETE /api/files/{id}           내 파일 지우기(옛 판도 함께, 11/19 결정 11)
- GET   /api/storage               내가 쓴 용량과 큰 파일 20개(설정 화면, 11/19 결정 11)
- GET   /api/metrics/classification  자동 분류 수정률
- POST  /api/files/folder-match     이미 정리된 폴더 올리기(11/28): 폴더 이름을 내 과목에 짝지어 돌려줌(저장 안 함).
                                    올릴 때 파일마다 assigned(과목·주차, 과목 없음 = 분류 안 됨)를 붙이면 분류하지 않고 그 자리에 넣는다
                                    (두 경로 모두, 내 과목인지 확인, 분류 기록 안 남김)

올릴 때 자리 정하기(11/19 4번 묶음): course_id(과목 카드), course_id + week_no(과목 화면 주차 칸),
drop_date(달력 날짜 칸: 과목은 자동, 주차는 날짜로). Blob 등록(/api/files/register)도 같은 칸을 받는다.

올리기 응답(두 경로 모두, 11/19 결정 5): 결과마다 similar(이 파일로 새로 생긴 유사 쌍의 상대 파일)와
duplicate_of.pair_id. 판단 창이 '비슷한 파일 있음' 한 줄과 정리함 링크를 보인다. 올리기는 묻지 않는다(9절).
1인 저장 상한(11/19 결정 11, STORAGE_LIMIT_BYTES 기본 200MB): 바로 올리기(/api/files)는 받은 크기로, Blob 경로는
업로드 토큰을 줄 때(남은 칸이 없으면 거절, 토큰의 최대 크기를 남은 칸으로 줄임) 미리 막고 등록 때 다시 확인한다.
등록 때 넘으면 이미 올라간 실물을 지우고 거절한다.

Blob 실물이 상한 밖에 쌓이지 않게(11/19 검토 2번): 등록을 거절하는 모든 경로(상한, 크기, 읽기 실패, 과목·날짜 오류)에서
이번에 받은 실물을 지운다. 다만 이미 어느 files 행이 쓰는 경로는 지우지 않는다(11/20 재검토 6번). 업로드 토큰은 사용자마다
한 시간에 BLOB_TOKENS_PER_HOUR개까지만 주고, 고유 경로 꼴로 받은 토큰은 아직 등록되지 않은 양을 1인 상한에 넣는다(11/20 재검토
4번, blob_upload_token 설명). 올리고 등록하지 않은 실물(탭 닫기, 요청 끊김)은 하루 1회 작업(app/api/cron.py)이
sweep_orphan_blobs로 지운다.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import uuid
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from urllib.parse import quote
from pathlib import Path
from typing import Annotated

import sqlalchemy as sa
from fastapi import APIRouter, Depends, Form, Header, HTTPException, UploadFile, status
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import AdapterFactory, get_adapter_factory, get_lms, get_storage_dir
from app.config import settings
from app.db import get_session
from app.domain.models import Course, EventLog, File, FileOrigin, LmsConnection, Term, User
from app.domain.services.material_kind import KindOut, kind_of
from app.domain.services.metrics import classification_summary, log_event
from app.domain.services.search_tasks import note_file_opened
from app.integrations.blob_store import (
    BLOB_KEY_PREFIX,
    CLIENT_TOKEN_SECONDS,
    BlobReadError,
    blob_enabled,
    blob_size,
    delete_blob,
    list_blobs,
    make_client_token,
    read_blob,
    server_uploader,
)
from app.domain.services import lecture_materials
from app.integrations.lms.base import LmsError
from app.domain.services.my_files import (
    ORPHAN_MIN_AGE,
    MyFileError,
    big_files,
    check_room,
    delete_my_file,
    file_uses,
    files_to_delete,
    full_message,
    mb_text,
    storage_used,
    unreferenced_keys,
)
from app.domain.services.local_folder import millis
from app.domain.services.folder_match import MAX_MATCH_FOLDERS, CourseRef, load_course_refs, match_folders
from app.domain.services.uploads import (
    MAX_FILES_PER_REQUEST,
    MAX_UPLOAD_BYTES,
    Assigned,
    Placement,
    UploadInput,
    UploadResult,
    confirm_file,
    correct_file,
    store_uploads,
)

router = APIRouter(tags=["files"])
logger = logging.getLogger(__name__)


def get_storage_limit() -> int:
    """1인 저장 상한(바이트). 시험은 바꿔 끼운다."""
    return int(settings.STORAGE_LIMIT_BYTES)


def _room_or_413(session: Session, user: User, incoming: int, limit: int) -> None:
    try:
        check_room(session, user.id, incoming, limit)
    except MyFileError as exc:
        raise HTTPException(status_code=exc.status, detail={"message": exc.message}) from None


class FileOut(BaseModel):
    id: uuid.UUID
    filename: str
    size_bytes: int | None
    content_type: str | None
    origin: str
    course_id: uuid.UUID | None
    course_name: str | None
    term_name: str | None
    week_no: int | None
    created_at: datetime
    has_content: bool  # 실물이 저장돼 있는지(eClass 제출물은 메타데이터만)
    version_count: int = 0  # 버전으로 묶인 이전 판 수(유사 파일 정리함 '합치기')
    module_item_id: uuid.UUID | None = None  # 이 파일을 내 필기로 붙인 강의안 항목(11/19 4번 묶음)
    # 12/2 자료 종류(LECTURE 강의 자료 / NOTE 필기 / ASSIGNMENT 과제 / OTHER 그 밖). auto: 사용자가 고르지 않아 추론한 것
    material_kind: str = "OTHER"
    material_kind_auto: bool = True
    material_kind_reason: str | None = None
    # 12/2 과목 화면 칸반 카드의 미리보기: 뽑아 둔 본문의 앞부분(표시 기호를 걷어 낸 글자, 과목 화면에서만 채움)
    preview_text: str | None = None
    # 12/8 '요약에 넣기'에서 직접 고른 값(None = 기본값: 과제물은 과목의 '과제 포함', 나머지는 넣음)
    note_include: bool | None = None


class RankedOut(BaseModel):
    course_id: uuid.UUID
    course_name: str
    score: float


class SuggestionOut(BaseModel):
    course_id: uuid.UUID | None
    course_name: str | None
    week_no: int | None
    week_reason: str | None
    confidence: float
    score: float
    reasons: list[str]
    ranking: list[RankedOut]
    # 과목 화면에 놓았는데 내용으로는 다른 과목으로 보이면 그 과목(score는 확신, 12/6)
    elsewhere: RankedOut | None = None
    elsewhere_week: int | None = None
    # 달력 날짜 칸에 놓았을 때 그 날짜. 과목을 못 찾은 파일에 판단 창이 과목만 골라 PATCH할 때 같이 보내면 그 날짜의 주차로 넣는다
    drop_date: date | None = None


class DuplicateOut(BaseModel):
    id: uuid.UUID
    filename: str
    # 이 파일과의 '같은 내용' 쌍(정리함에서 보기 링크, 11/19). 빈 파일이거나 쌍 찾기가 실패했으면 None
    pair_id: uuid.UUID | None = None


class SimilarHintOut(BaseModel):
    """이 파일로 새로 생긴 유사 쌍의 상대 파일(11/19, 결정 5). 판단 창에 고르지 않아도 되는 한 줄로 보인다."""

    pair_id: uuid.UUID
    file_id: uuid.UUID  # 상대 파일
    filename: str
    kind: str  # same 같은 내용 / similar 판만 다름 / name 이름이 같음


class UploadResultOut(BaseModel):
    file: FileOut
    suggestion: SuggestionOut
    text_method: str
    text_chars: int
    duplicate_of: DuplicateOut | None
    # duplicate_of와 같은 상대는 여기 넣지 않는다(겹쳐 알리지 않게). 점수 높은 순
    similar: list[SimilarHintOut] = []


class UploadResponse(BaseModel):
    results: list[UploadResultOut]


class FilePatch(BaseModel):
    course_id: uuid.UUID | None
    week_no: int | None = None
    # 날짜 칸으로 올린 파일: 주차를 비우고 이 날짜를 주면 고른 과목 학기에서 그 날짜의 주차로 넣는다(올리기 응답의 drop_date)
    drop_date: date | None = None


class ClassificationMetricOut(BaseModel):
    total: int
    auto_classified: int
    decided: int
    confirmed: int
    corrected: int
    correction_rate: float | None
    correction_rate_of_decided: float | None


PREVIEW_CHARS = 160  # 카드 미리보기 글자 수(정한 값)
_MARK_OPEN = re.compile(r"⟦[^:⟧]{1,12}:\s*")


def preview_of(text: str | None) -> str | None:
    """본문 앞부분을 카드에 보일 한 덩어리로. 필기 인식 표시(⟦손글씨: …⟧ 등)는 기호만 걷고 글은 남긴다."""
    if not text:
        return None
    text = text.replace("⟦빈칸⟧", "(빈칸)").replace("⟦판독 불가⟧", "…")
    flat = " ".join(_MARK_OPEN.sub("", text).replace("⟧", "").replace("⟦", "").split())
    if not flat:
        return None
    return flat if len(flat) <= PREVIEW_CHARS else flat[:PREVIEW_CHARS].rstrip() + "…"


def file_out(session: Session, file: File, kind: KindOut | None = None, preview: str | None = None) -> FileOut:
    course = session.get(Course, file.course_id) if file.course_id is not None else None
    term = session.get(Term, file.term_id) if file.term_id is not None else None
    kind = kind or kind_of(session, file)
    return FileOut(
        id=file.id,
        filename=file.filename,
        size_bytes=file.size_bytes,
        content_type=file.content_type,
        origin=str(file.origin),
        course_id=file.course_id,
        course_name=course.name if course is not None else None,
        term_name=term.name if term is not None else None,
        week_no=file.week_no,
        created_at=file.created_at,
        has_content=file.storage_key is not None,
        version_count=_version_count(session, file),
        module_item_id=file.module_item_id,
        material_kind=str(kind.kind),
        material_kind_auto=kind.auto,
        material_kind_reason=kind.reason,
        preview_text=preview,
        note_include=file.note_include,
    )


def _version_count(session: Session, file: File) -> int:
    from app.domain.services.similar_files import version_counts

    return version_counts(session, [file.id]).get(file.id, 0) if file.origin == FileOrigin.USER_UPLOAD else 0


def _own_file(session: Session, user: User, file_id: uuid.UUID) -> File:
    file = session.get(File, file_id)
    if file is None or file.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "파일이 없습니다"})
    return file


# 등록 요청 하나에 읽어 들이는 실물 크기 상한(함수 메모리 보호. 11/15 검토: 50MB x 30개를 한 번에 읽으면 넘침)
MAX_REGISTER_BYTES = 200 * 1024 * 1024


class ConfigOut(BaseModel):
    upload_mode: str  # direct: 이 서버에 바로 올림(내 PC) / blob: 브라우저가 Vercel Blob에 올린 뒤 등록(배포 서버)
    max_file_bytes: int
    max_files_per_request: int
    max_request_bytes: int  # blob 방식에서 등록 요청 하나에 담을 파일 크기 합


@router.get("/config", response_model=ConfigOut)
def client_config() -> ConfigOut:
    """화면이 올리기 방식을 고를 때 쓴다(로그인 없이도 됨, 비밀값 없음)."""
    return ConfigOut(
        upload_mode="blob" if blob_enabled() else "direct",
        max_file_bytes=MAX_UPLOAD_BYTES,
        max_files_per_request=MAX_FILES_PER_REQUEST,
        max_request_bytes=MAX_REGISTER_BYTES,
    )


class PlacementIn(BaseModel):
    """로컬 폴더 후보 화면에서 승인한 자리(11/16). 있으면 다시 분류하지 않고 이 자리에 넣는다."""

    course_id: uuid.UUID | None = None
    week_no: int | None = None
    suggested_course_id: uuid.UUID | None = None  # 후보 화면이 처음 보인 제안(자동 분류 수정률 M2에 씀)
    suggested_week: int | None = None
    confidence: float | None = Field(default=None, ge=0, le=1)

    def to_domain(self) -> Placement:
        return Placement(self.course_id, self.week_no, self.suggested_course_id, self.suggested_week, self.confidence)


class AssignedIn(BaseModel):
    """이미 정리된 폴더 올리기(11/28)에서 사용자가 확인한 자리. course_id가 없으면 '분류 안 됨으로 넣기'.

    과목은 서버가 내 과목인지 다시 본다(남의 과목이면 400). 분류 기록을 남기지 않는다(사용자가 정한 자리, M2에서 빠짐).
    """

    course_id: uuid.UUID | None = None
    week_no: int | None = None

    def to_domain(self) -> Assigned:
        return Assigned(self.course_id, self.week_no)


class BlobItemIn(BaseModel):
    pathname: str = Field(max_length=900)
    filename: str = Field(max_length=500)
    content_type: str | None = Field(default=None, max_length=255)
    modified_at: int | None = None  # 브라우저의 File.lastModified(밀리초)
    relative_path: str | None = Field(default=None, max_length=2000)
    placement: PlacementIn | None = None
    assigned: AssignedIn | None = None


class BlobRegisterIn(BaseModel):
    items: list[BlobItemIn]
    course_id: uuid.UUID | None = None
    week_no: int | None = None  # course_id와 함께: 과목 화면 주차 칸에 놓음(11/19)
    drop_date: date | None = None  # 달력 날짜 칸에 놓음: 과목은 자동, 주차는 이 날짜로(11/19)


def blob_prefix(user: User) -> str:
    """사용자마다 Blob 경로를 나눈다. 업로드 토큰(/api/blob-upload)과 등록(/api/files/register)이 같은 규칙을 쓴다."""
    return f"u/{user.id}/"


def _own_blob_path(user: User, pathname: str) -> bool:
    """u/<내 id>/파일이름 꼴인지. '..'은 경로 한 칸 전체일 때만 막는다(이름 속 'week3..final'은 괜찮음)."""
    prefix = blob_prefix(user)
    if not pathname.startswith(prefix) or "\\" in pathname or "://" in pathname:
        return False
    if any(ord(c) < 32 or ord(c) == 127 for c in pathname):  # 제어 문자
        return False
    parts = pathname[len(prefix):].split("/")
    return all(p not in ("", ".", "..") for p in parts)


# 업로드 토큰은 사용자마다 한 시간에 이만큼만 준다(11/19 검토 2번, 정한 값). 내 PC 폴더를 한 번에 올리는 경우(화면이 500개까지
# 고르고 30개·200MB씩 나눠 등록)를 생각해 넉넉히 잡았다. 개수만으로는 올린 양을 묶지 못하므로(11/20 재검토 4번) 아래 '아직
# 등록되지 않은 양'도 함께 본다
BLOB_TOKENS_PER_HOUR = 300
BLOB_TOKEN_EVENT = "blob.token_issued"
_TOKEN_LOCK = 72_017_118  # 같은 사용자의 토큰 발급(상한 확인과 기록)을 하나씩(PostgreSQL advisory lock 번호)


def _unique_blob_path(user: User, pathname: str) -> bool:
    """u/<내 id>/<32자리 16진수>/<이름> 꼴인지(11/20 재검토 4번). 브라우저가 파일마다 새로 만든 고유 경로라는 약속이다.

    이 꼴이면 무작위 꼬리 없이 그 경로 그대로 올리게 하고 덮어쓰기를 막아 토큰 하나에 실물 하나만 생긴다. 그래서 그 경로의
    files 행이 생겼는지로 '등록됐는지'를 정확히 알 수 있다. 토큰은 이 꼴에만 준다(화면 client.ts blobPath).
    """
    return re.fullmatch(rf"u/{re.escape(str(user.id))}/[0-9a-f]{{32}}/[^/]+", pathname) is not None


def _path_hash(pathname: str) -> str:
    """토큰 기록에 남기는 경로의 짧은 해시(경로·파일 이름은 남기지 않는다). 고유 경로는 무작위 부분이 있어 되돌릴 수 없다."""
    return hashlib.sha256(pathname.encode("utf-8")).hexdigest()[:16]


def _declared_size(client_payload: str | None) -> int | None:
    """토큰 요청의 clientPayload에 화면이 적은 파일 크기({"size": 바이트}). 없거나 꼴이 틀리면 None."""
    if not client_payload:
        return None
    try:
        value = json.loads(client_payload)
    except ValueError:
        return None
    size = value.get("size") if isinstance(value, dict) else None
    return size if isinstance(size, int) and not isinstance(size, bool) and size >= 0 else None


def _lock_token_issue(session: Session, user: User) -> None:
    """같은 사용자의 토큰 요청이 동시에 와도 상한 확인과 발급 기록을 하나씩 하게 잠근다(11/20 재검토 4번).

    PostgreSQL: 사용자별 advisory lock(트랜잭션이 끝나면 풀림, ai_tools._reserve와 같은 방식).
    SQLite(내 PC·시험): 쓰기 문장 하나로 쓰기 잠금을 잡는다(한 번에 한 연결만 씀).
    """
    dialect = session.get_bind().dialect.name
    if dialect == "postgresql":
        # 두 칸짜리(int4, int4) 꼴이라 번호를 integer로 맞춘다(pg8000은 파이썬 int를 bigint로 보낼 수 있음)
        session.execute(sa.text("SELECT pg_advisory_xact_lock(CAST(:k AS integer), hashtext(CAST(:u AS text)))"),
                        {"k": _TOKEN_LOCK, "u": str(user.id)})
    elif dialect == "sqlite":
        session.execute(sa.text("UPDATE event_logs SET id = id WHERE 1 = 0"))


def _aware(when: datetime) -> datetime:
    return when if when.tzinfo is not None else when.replace(tzinfo=UTC)


# 아직 등록되지 않은 양을 셀 때(11/20 재검토 4번, 검증에서 나온 두 경우까지 고침)
# 토큰 하나는 그 고유 경로에 실물 하나만 만들 수 있다(덮어쓰기 금지). 그래서 토큰마다 이렇게 본다.
# - 아직 유효함(받은 지 15분 안): 그 경로에 files 행이 없으면 최대 크기를 센다. 등록했다가 지웠거나 등록이 거절돼 실물을 지운 경우도
#   경로가 비었으니 같은 토큰으로 다시 올릴 수 있어 센다(검증 1: 등록, 지우기, 다시 올리기를 되풀이해 쌓던 것).
# - 끝남: 그 경로에 files 행이 있으면 그 실물은 쓴 양에 잡히므로 settled. 없으면 사용자 경로 목록(u/<내 id>/)을 한 번 읽어
#   실물이 없으면 settled(검증 2: 거절된 등록 뒤 2시간 넘게 막히던 것), 고아 최소 나이(2시간)가 지난 실물이면 지우고 settled,
#   그보다 어린 실물(다른 파일을 올리는 중인 묶음일 수 있음)은 계속 센다. 목록·지우기에 실패하면 계속 센다(상한 쪽으로).
# PENDING_LOOKBACK: 하루 1회 정리 주기에 여유를 더한 값(정한 값). 이보다 오래된 발급은 하루 1회 정리가 이미 지났다고 본다.
PENDING_LOOKBACK = timedelta(hours=26)
# 끝난 토큰의 경로에 실물이 없다고 빼는 것은 발급 뒤 이만큼 지나서부터다(정한 값: 유효 15분 + 여유 15분). Blob 서버가 토큰을 올리기
# 시작할 때만 확인한다면, 끝나기 직전에 시작한 느린 올리기가 목록을 읽은 뒤에 끝나 고아가 될 수 있다(확인하지 못한 동작이라 여유를 둠).
# 50MB를 어림 1Mbps 망에서 올리면 7분 남짓이다.
ABSENT_AFTER = timedelta(seconds=CLIENT_TOKEN_SECONDS) + timedelta(minutes=15)


def _token_events(session: Session, user: User, since: datetime) -> list[EventLog]:
    return list(session.scalars(
        sa.select(EventLog).where(EventLog.name == BLOB_TOKEN_EVENT, EventLog.user_id == user.id, EventLog.created_at >= since)
    ).all())


def _settle(event: EventLog) -> None:
    event.props = {**event.props, "settled": True}  # JSON 칸은 새 dict를 넣어야 바뀐 것으로 잡힌다


def _check_expired_tokens(session: Session, user: User, expired: list[EventLog], now: datetime) -> list[EventLog]:
    """끝난 토큰 중 아직 셀 것만 돌려준다. 실물이 없거나 고아로 지운 토큰은 settled를 단다."""
    try:
        listed = {_path_hash(path): (path, _aware(when)) for path, _size, when in list_blobs(f"u/{user.id}/")}
    except Exception as exc:  # noqa: BLE001  목록을 못 읽으면 모두 계속 센다
        logger.warning("사용자 경로 목록을 읽지 못함(%s)", type(exc).__name__)
        return expired
    keep: list[EventLog] = []
    old: dict[str, EventLog] = {}
    for event in expired:
        found = listed.get(event.props["path_hash"])
        if found is None:
            _settle(event)  # 올리지 않았거나, 올렸다가 지운 경로
        elif found[1] <= now - ORPHAN_MIN_AGE:
            old[found[0]] = event
        else:
            keep.append(event)
    if old:
        _hold_files_write_lock(session)  # 같은 경로를 막 등록하는 요청을 기다린다(remove_unused_blobs와 같은 이유)
        free = {k[len(BLOB_KEY_PREFIX):] for k in unreferenced_keys(session, [BLOB_KEY_PREFIX + p for p in old])}
        try:
            if free:
                delete_blob(sorted(free))
        except Exception as exc:  # noqa: BLE001  지우지 못하면 계속 센다. 하루 1회 정리가 다시 지운다
            logger.warning("고아 실물 %d개를 지우지 못함(%s)", len(free), type(exc).__name__)
            return keep + list(old.values())
        for path, event in old.items():
            if path in free:
                _settle(event)
            else:
                keep.append(event)
    return keep


def _recent_tokens(session: Session, user: User, now: datetime) -> tuple[int, int]:
    """(한 시간 안에 받은 토큰 수, 아직 등록되지 않은 양 바이트). 셈하는 규칙은 위 주석.

    토큰은 고유 경로 꼴에만 주므로 새 발급에는 모두 path_hash가 있다(이 판 전에 받은 토큰은 path_hash가 없어 세지 않는다).
    목록은 끝났지만 아직 정해지지 않은 토큰이 있을 때만 읽는다.
    """
    events = _token_events(session, user, now - PENDING_LOOKBACK)
    count = sum(1 for e in events if _aware(e.created_at) >= now - timedelta(hours=1))
    open_ = [e for e in events if (e.props or {}).get("path_hash") and not e.props.get("settled")]
    if not open_:
        return count, 0
    keys = session.scalars(
        sa.select(File.storage_key).where(File.user_id == user.id, File.storage_key.like(f"{BLOB_KEY_PREFIX}u/{user.id}/%"))
    ).all()
    in_rows = {_path_hash(k[len(BLOB_KEY_PREFIX):]) for k in keys if k}
    valid_since = now - timedelta(seconds=CLIENT_TOKEN_SECONDS)
    counted = [e for e in open_ if _aware(e.created_at) >= valid_since and e.props["path_hash"] not in in_rows]
    expired = []
    for event in open_:
        if _aware(event.created_at) >= valid_since:
            continue
        if event.props["path_hash"] in in_rows:
            _settle(event)  # 끝난 토큰의 등록된 실물은 쓴 양에 잡힌다. 나중에 지워도 이 토큰으로는 다시 올릴 수 없다
        elif _aware(event.created_at) >= now - ABSENT_AFTER:
            counted.append(event)  # 끝났지만 막 시작한 올리기가 아직 끝나지 않았을 수 있다
        else:
            expired.append(event)
    if expired:
        counted += _check_expired_tokens(session, user, expired, now)
    return count, sum(int(e.props.get("max_bytes") or 0) for e in counted)


def _pending_message(used: int, pending: int, limit: int) -> str:
    return (
        f"저장 공간 {mb_text(limit)}MB 중 {mb_text(used)} MB를 쓰고 있고, 올리는 중이거나 아직 등록되지 않은 파일 "
        f"{mb_text(pending)} MB가 있어 이 파일을 올릴 수 없습니다. 올리기가 끝나 등록되면 빠집니다. 올리다 멈췄거나 등록되지 "
        f"않은 파일은 늦어도 {int(ABSENT_AFTER.total_seconds() // 60)}분 뒤(올라간 실물이 있으면 "
        f"{int(ORPHAN_MIN_AGE.total_seconds() // 3600)}시간 뒤) 빠집니다. 그 뒤 다시 올리거나 설정에서 안 쓰는 파일을 지워 주세요"
    )


class BlobTokenPayload(BaseModel):
    pathname: str = Field(max_length=900)
    clientPayload: str | None = None
    multipart: bool | None = None


class BlobTokenIn(BaseModel):
    type: str
    payload: BlobTokenPayload


@router.post("/blob-upload")
def blob_upload_token(
    body: BlobTokenIn,
    lms: tuple[User, LmsConnection] = Depends(get_lms),
    session: Session = Depends(get_session),
    limit: int = Depends(get_storage_limit),
) -> dict[str, str]:
    """배포 서버: 브라우저가 Blob에 바로 올리기 전에 부르는 업로드 토큰 발급(handleUpload와 같은 요청·응답 형식).

    로그인한 사용자만, 자기 경로(u/<내 id>/) 아래 파일 하나만. 저장 칸이 다 찼으면 토큰을 주지 않는다(결정 11).
    한 시간에 BLOB_TOKENS_PER_HOUR개를 넘으면 429. 상한 확인과 발급 기록은 사용자별 잠금 안에서 한다(11/20 재검토 4번).

    경로는 고유 경로(u/<내 id>/<32자리 16진수>/<이름>)만 받는다(11/20 재검토 4번). 무작위 꼬리 없이 덮어쓰기 금지라 토큰 하나에
    실물 하나다. 아직 등록되지 않은 양(_recent_tokens)을 쓴 양에 더해 남은 칸을 셈한다. clientPayload에 {"size": 바이트}가 있으면
    토큰 최대 크기를 그 크기로 두고(Blob 서버가 넘는 올리기를 거절함) 남은 칸이 그만큼 없으면 413, 없으면 50MB와 남은 칸 중 작은
    크기. 옛 꼴(u/<내 id>/<이름>, 무작위 꼬리)은 토큰 하나로 실물을 여러 개 만들 수 있고 올라간 경로를 토큰과 이어 볼 수 없어
    상한을 지키지 못하므로 400으로 거절한다(옛 화면 번들이면 새로 고치라고 안내).
    발급마다 event_logs에 blob.token_issued를 남긴다. props는 max_bytes(바이트 수)와, 고유 경로면 경로의 짧은 해시뿐이다.
    """
    user, _ = lms
    if not blob_enabled():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"message": "지금은 파일을 올릴 수 없습니다. 새로 고친 뒤 다시 올려 주세요"})
    if body.type != "blob.generate-client-token":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"message": "지원하지 않는 요청입니다"})
    pathname = body.payload.pathname
    if not _own_blob_path(user, pathname):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail={"message": "내 폴더에만 올릴 수 있습니다"})
    _lock_token_issue(session, user)
    try:
        used = storage_used(session, user.id)
        if used >= limit:
            raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail={"message": full_message(used, limit)})
        count, pending = _recent_tokens(session, user, datetime.now(UTC))
        if count >= BLOB_TOKENS_PER_HOUR:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail={"message": f"한 시간에 파일 {BLOB_TOKENS_PER_HOUR}개까지 올릴 수 있는데 이번 한 시간에 다 써서 지금은 더 "
                                   "올릴 수 없습니다. 한 시간쯤 뒤에 다시 올려 주세요"},
            )
        if not _unique_blob_path(user, pathname):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"message": "새 버전이 있습니다. 새로 고친 뒤 다시 올려 주세요"},
            )
        room = limit - used - pending
        declared = _declared_size(body.payload.clientPayload)
        if declared is not None and declared > MAX_UPLOAD_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail={"message": f"파일 하나는 {MAX_UPLOAD_BYTES // (1024 * 1024)}MB까지 올릴 수 있습니다"},
            )
        if room < max(declared or 0, 1):
            message = _pending_message(used, pending, limit) if pending > 0 else full_message(used, limit)
            raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail={"message": message})
        max_bytes = max(declared, 1) if declared is not None else min(MAX_UPLOAD_BYTES, room)
        props: dict[str, object] = {"path_hash": _path_hash(pathname)}
        props["max_bytes"] = max_bytes
        token = make_client_token(pathname, max_bytes=max_bytes, random_suffix=False)
        log_event(session, BLOB_TOKEN_EVENT, user_id=user.id, props=props)  # 경로·파일 이름은 남기지 않는다
        session.commit()
    except HTTPException:
        session.rollback()  # 잠금을 바로 푼다
        raise
    return {"type": body.type, "clientToken": token}


@router.post("/files/register", status_code=status.HTTP_201_CREATED, response_model=UploadResponse)
def register_blob_files(
    body: BlobRegisterIn,
    session: Session = Depends(get_session),
    lms: tuple[User, LmsConnection] = Depends(get_lms),
    storage_dir: Path = Depends(get_storage_dir),
    limit: int = Depends(get_storage_limit),
) -> UploadResponse:
    """배포 서버: 브라우저가 Vercel Blob에 올린 파일을 등록한다(본문 추출·분류·저장은 /api/files와 같다).

    다른 사람 경로의 파일은 받지 않는다(경로가 u/<내 id>/로 시작해야 함).
    등록을 거절하면(저장 상한, 크기, 읽기 실패, 과목·날짜 오류, 개수) 이번에 받은 내 경로의 실물을 지운다(결정 11, 11/19 검토 2번).
    """
    user, _ = lms
    if not blob_enabled():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"message": "지금은 파일을 올릴 수 없습니다. 새로 고친 뒤 다시 올려 주세요"})
    if not body.items:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"message": "올린 파일이 없습니다"})
    for item in body.items:
        if not _own_blob_path(user, item.pathname):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail={"message": "내가 올린 파일이 아닙니다"})
    # 여기부터 거절하면 이번에 받은 실물은 등록되지 않으므로 지운다(남의 경로가 섞인 요청은 위에서 걸러 아무것도 지우지 않는다)
    with discard_blobs_on_reject(session, [item.pathname for item in body.items], reason="register_rejected"):
        if len(body.items) > MAX_FILES_PER_REQUEST:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"message": f"한 번에 {MAX_FILES_PER_REQUEST}개까지 올릴 수 있습니다"},
            )
        total = 0
        for item in body.items:
            try:
                total += blob_size(item.pathname) or 0
            except BlobReadError as exc:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"message": f"'{item.filename}': {exc}"}) from None
        if total > MAX_REGISTER_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail={"message": f"한 번에 {MAX_REGISTER_BYTES // (1024 * 1024)}MB까지 등록할 수 있습니다. 나눠서 올려 주세요"},
            )
        used = storage_used(session, user.id)
        if used + total > limit:
            # 토큰을 줄 때 막았어도 여러 파일을 동시에 올리면 넘을 수 있다
            raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail={"message": full_message(used, limit)})
        inputs: list[UploadInput] = []
        keys: list[str] = []
        for item in body.items:
            try:
                data = read_blob(item.pathname, MAX_UPLOAD_BYTES)
            except BlobReadError as exc:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"message": f"'{item.filename}': {exc}"}) from None
            when = millis(item.modified_at)  # 이상한 값(음수·아주 큰 값)이면 모름으로(11/16 검토: 500이 나던 것)
            inputs.append(UploadInput(item.filename, item.content_type, data, when, item.relative_path or None,
                                      item.placement.to_domain() if item.placement is not None else None,
                                      item.assigned.to_domain() if item.assigned is not None else None))
            keys.append(BLOB_KEY_PREFIX + item.pathname)
        try:
            results = store_uploads(session, user, inputs, storage_dir, course_id=body.course_id, stored_keys=keys,
                                    week_no=body.week_no, drop_date=body.drop_date)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"message": str(exc)}) from None
    return UploadResponse(results=[_result_out(session, r) for r in results])


@router.post("/files", status_code=status.HTTP_201_CREATED, response_model=UploadResponse)
def upload_files(
    files: list[UploadFile],
    modified_at: Annotated[list[int] | None, Form()] = None,
    relative_path: Annotated[list[str] | None, Form()] = None,
    course_id: Annotated[uuid.UUID | None, Form()] = None,
    placement: Annotated[list[str] | None, Form()] = None,
    week_no: Annotated[int | None, Form()] = None,
    drop_date: Annotated[date | None, Form()] = None,
    assigned: Annotated[list[str] | None, Form()] = None,
    session: Session = Depends(get_session),
    lms: tuple[User, LmsConnection] = Depends(get_lms),
    storage_dir: Path = Depends(get_storage_dir),
    limit: int = Depends(get_storage_limit),
) -> UploadResponse:
    """modified_at: 파일마다 브라우저의 File.lastModified(밀리초). files와 같은 순서.

    relative_path: 폴더를 끌어 놓았을 때 파일마다 상대 경로("proj01/report_images/a.png"), 아니면 빈 문자열.
    폴더 이름을 분류 근거로만 쓰고 저장하지 않는다.
    course_id: 홈의 과목 카드에 놓았을 때. 그 과목에 넣고 주차만 찾는다(자동 분류 기록 안 함).
    placement: 로컬 폴더 후보에서 승인한 자리(파일마다 JSON 한 줄, 없으면 빈 문자열). files와 같은 순서.
    week_no: course_id와 함께 주면 과목 화면 주차 칸에 놓은 것. 그 과목·주차로 고정(자동 분류 기록 안 함).
    drop_date: 달력 날짜 칸에 놓은 날짜(YYYY-MM-DD). 과목은 자동 분류, 주차는 그 날짜의 학기 주차(기록 남김, M2).
    assigned: 이미 정리된 폴더 올리기에서 확인한 자리(파일마다 JSON 한 줄 {"course_id", "week_no"}, 없으면 빈 문자열).
    files와 같은 순서. 분류하지 않고 그 자리에 넣는다(기록 안 함). Blob 등록의 items[].assigned와 같다.
    """
    user, _ = lms
    if os.environ.get("VERCEL"):
        # 배포 서버의 디스크는 요청이 끝나면 사라지므로 여기로 받은 파일은 남지 않는다(11/15 브라우저 자동 시험에서
        # 화면이 설정을 받기 전에 이리로 보내 500이 난 것을 찾음). 파일은 Blob 경로(/api/files/register)로만 받는다
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"message": "지금은 파일을 올릴 수 없습니다. 새로 고친 뒤 다시 올려 주세요"},
        )
    if not files:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"message": "올린 파일이 없습니다"})
    if len(files) > MAX_FILES_PER_REQUEST:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"message": f"한 번에 {MAX_FILES_PER_REQUEST}개까지 올릴 수 있습니다"},
        )
    stamps = modified_at or []
    paths = relative_path or []
    places = placement or []
    assigns = assigned or []
    inputs: list[UploadInput] = []
    for index, upload in enumerate(files):
        data = upload.file.read(MAX_UPLOAD_BYTES + 1)
        if len(data) > MAX_UPLOAD_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail={"message": f"'{upload.filename}'이(가) {MAX_UPLOAD_BYTES // (1024 * 1024)}MB를 넘습니다"},
            )
        stamp = stamps[index] if index < len(stamps) else None
        when = millis(stamp)
        path = paths[index] if index < len(paths) else None
        raw = places[index] if index < len(places) else ""
        try:
            place = PlacementIn.model_validate_json(raw).to_domain() if raw else None
        except ValueError:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"message": "올릴 위치가 올바르지 않습니다"}) from None
        raw_assigned = assigns[index] if index < len(assigns) else ""
        try:
            fixed = AssignedIn.model_validate_json(raw_assigned).to_domain() if raw_assigned else None
        except ValueError:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"message": "올릴 위치가 올바르지 않습니다"}) from None
        inputs.append(UploadInput(upload.filename or "", upload.content_type, data, when, path or None, place, fixed))
    _room_or_413(session, user, sum(len(item.data) for item in inputs), limit)

    try:
        results = store_uploads(session, user, inputs, storage_dir, course_id=course_id, week_no=week_no, drop_date=drop_date)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"message": str(exc)}) from None

    return UploadResponse(results=[_result_out(session, r) for r in results])


def _result_out(session: Session, r: UploadResult) -> UploadResultOut:
    s = r.suggestion
    return UploadResultOut(
        file=file_out(session, r.file),
        suggestion=SuggestionOut(
            course_id=s.course_id,
            course_name=s.course_name,
            week_no=s.week_no,
            week_reason=s.week_reason,
            confidence=s.confidence,
            score=s.score,
            reasons=s.reasons,
            ranking=[RankedOut(course_id=x.course_id, course_name=x.course_name, score=x.score) for x in s.ranking],
            elsewhere=(RankedOut(course_id=s.elsewhere.course_id, course_name=s.elsewhere.course_name, score=s.elsewhere.score)
                       if s.elsewhere is not None else None),
            elsewhere_week=s.elsewhere_week,
            drop_date=r.drop_date,
        ),
        text_method=r.text_method,
        text_chars=r.text_chars,
        duplicate_of=DuplicateOut(id=r.duplicate_of.id, filename=r.duplicate_of.filename, pair_id=r.duplicate_pair_id)
        if r.duplicate_of is not None
        else None,
        similar=[SimilarHintOut(pair_id=h.pair_id, file_id=h.file_id, filename=h.filename, kind=h.kind) for h in r.similar],
    )


class FolderMatchIn(BaseModel):
    """이미 정리된 폴더 올리기(11/28): 화면이 읽은 파일들의 폴더 경로(파일 이름 뺀 부분, 폴더에 들지 않은 파일은 "")."""

    folders: list[Annotated[str, Field(max_length=2000)]] = Field(max_length=MAX_MATCH_FOLDERS)


class MatchCourseOut(BaseModel):
    id: uuid.UUID
    name: str
    kind: str  # lecture 수업 과목 / project 직접 만든 프로젝트 과목
    term_name: str | None


class FolderGroupOut(BaseModel):
    key: str  # 과목 폴더 경로. 폴더에 들지 않은 파일은 ""
    status: str  # matched 짝지음 / ambiguous 같은 이름 과목이 여럿 / none 짝 없음
    course: MatchCourseOut | None
    reason: str
    candidates: list[MatchCourseOut]  # 짝 없음·여럿일 때 고를 만한 과목(자동으로 짝짓지 않음)
    term_hint: str | None  # 위에 있던 학기 폴더 이름


class FolderPlaceOut(BaseModel):
    path: str  # 받은 폴더 경로 그대로
    group: str  # FolderGroupOut.key
    week_no: int | None  # 주차 폴더에서 읽은 주차
    week_reason: str | None


class FolderMatchOut(BaseModel):
    groups: list[FolderGroupOut]
    folders: list[FolderPlaceOut]


def _course_ref_out(c: CourseRef) -> MatchCourseOut:
    return MatchCourseOut(id=c.id, name=c.name, kind="project" if c.is_project else "lecture", term_name=c.term_name)


@router.post("/files/folder-match", response_model=FolderMatchOut)
def folder_match(
    body: FolderMatchIn,
    session: Session = Depends(get_session),
    lms: tuple[User, LmsConnection] = Depends(get_lms),
) -> FolderMatchOut:
    """폴더 이름을 내 과목에 짝지어 돌려준다(저장하지 않음). 규칙은 services/folder_match.py, docs/classification.md.

    화면은 이 짝을 보이고 사용자가 확인·고친 뒤 파일마다 assigned를 붙여 /api/files 또는 /api/files/register로 올린다.
    폴더 이름은 짝을 찾는 데만 쓰고 남기지 않는다.
    """
    user, _ = lms
    plan = match_folders(body.folders, load_course_refs(session, user.id))
    return FolderMatchOut(
        groups=[
            FolderGroupOut(key=g.key, status=g.status, course=_course_ref_out(g.course) if g.course else None, reason=g.reason,
                           candidates=[_course_ref_out(c) for c in g.candidates], term_hint=g.term_hint)
            for g in plan.groups
        ],
        folders=[FolderPlaceOut(path=f.path, group=f.group, week_no=f.week_no, week_reason=f.week_reason) for f in plan.folders],
    )


@router.patch("/files/{file_id}", response_model=FileOut)
def patch_file(
    file_id: uuid.UUID,
    body: FilePatch,
    session: Session = Depends(get_session),
    lms: tuple[User, LmsConnection] = Depends(get_lms),
) -> FileOut:
    user, _ = lms
    file = _own_file(session, user, file_id)
    try:
        correct_file(session, user, file, body.course_id, body.week_no, drop_date=body.drop_date)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"message": str(exc)}) from None
    return file_out(session, file)


@router.post("/files/{file_id}/confirm", response_model=FileOut)
def confirm(
    file_id: uuid.UUID,
    session: Session = Depends(get_session),
    lms: tuple[User, LmsConnection] = Depends(get_lms),
) -> FileOut:
    user, _ = lms
    file = _own_file(session, user, file_id)
    confirm_file(session, user, file)
    return file_out(session, file)


@router.get("/files", response_model=list[FileOut])
def list_files(
    course_id: uuid.UUID | None = None,
    unclassified: bool = False,
    session: Session = Depends(get_session),
    lms: tuple[User, LmsConnection] = Depends(get_lms),
) -> list[FileOut]:
    user, _ = lms
    query = sa.select(File).where(
        File.user_id == user.id, File.origin == FileOrigin.USER_UPLOAD, File.superseded_by_id.is_(None)
    )
    if course_id is not None:
        query = query.where(File.course_id == course_id)
    if unclassified:
        query = query.where(File.course_id.is_(None))
    files = session.scalars(query.order_by(File.created_at.desc()).limit(500)).all()
    return [file_out(session, f) for f in files]


# 원본 열기 응답(11/19 검토 5번): 내 브라우저에만 두되(private: 공용 캐시·CDN에는 남기지 않음) 쓸 때마다 서버에 묻는다
# (no-cache). 그래서 주소 입력·링크 클릭 같은 일반 이동에서는 로그아웃했거나 지운 파일이 캐시에 남아 있어도 다시 열리지 않는다
# (서버가 401·404로 답함). 다만 뒤로·앞으로 이동과 닫은 탭 다시 열기는 브라우저가 묻지 않고 캐시를 그대로 쓴다(no-cache로는
# 못 막음). 그래서 로그아웃 응답이 Clear-Site-Data: "cache"로 이 출처의 HTTP 캐시를 지운다(app/api/auth.py, 11/20 재검토 2번).
# ETag는 파일 id에 이름·형식·내용 해시로 만든 짧은 해시를 붙인다(_content_etag). 브라우저가 If-None-Match로 물으면 로그인·소유만
# 확인하고 304로 답한다. 수상 사진 갤러리가 탭을 오갈 때 실물을 다시 받지 않는다
CONTENT_CACHE = "private, no-cache"


def _content_etag(file: File) -> str:
    """원본 열기의 ETag. 304에는 Content-Disposition이 없어 브라우저가 저장해 둔 옛 머리말(파일 이름)을 계속 쓰므로,
    같은 id라도 이름이 바뀌면(유사 파일 정리의 '둘 다 남기기') ETag가 달라져 200과 새 이름을 받게 한다(11/20 재검토 3번)."""
    version = "\0".join([file.filename or "", file.content_type or "", file.sha256 or ""])
    return f'"{file.id.hex}-{hashlib.sha256(version.encode("utf-8")).hexdigest()[:12]}"'


def _etag_matches(header: str | None, etag: str) -> bool:
    if not header:
        return False
    tags = [re.sub(r"^W/", "", t.strip()) for t in header.split(",")]
    return "*" in tags or etag in tags


@router.get("/files/{file_id}/content")
def file_content(
    file_id: uuid.UUID,
    session: Session = Depends(get_session),
    lms: tuple[User, LmsConnection] = Depends(get_lms),
    storage_dir: Path = Depends(get_storage_dir),
    adapter_factory: AdapterFactory = Depends(get_adapter_factory),
    if_none_match: Annotated[str | None, Header()] = None,
) -> Response:
    user, connection = lms
    file = _own_file(session, user, file_id)
    note_file_opened(session, user.id, file.id)  # 파일럿 탐색 실험: 찾던 파일이면 성공(services/search_tasks.py)
    etag = _content_etag(file)
    cache_headers = {"Cache-Control": CONTENT_CACHE, "ETag": etag}
    if file.storage_key and _etag_matches(if_none_match, etag):
        # 로그인·소유는 위에서 확인했다. 실물은 읽지 않고 브라우저에 있는 것을 쓰게 한다
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=cache_headers)
    disposition = f"inline; filename*=UTF-8''{quote(file.filename)}"
    media_type = file.content_type or "application/octet-stream"
    reason = "no_key"
    if file.storage_key and file.storage_key.startswith(BLOB_KEY_PREFIX):
        # 배포 서버: 비공개 Blob을 로그인 확인 뒤 서버가 읽어 돌려준다(저장소 주소를 화면에 주지 않음)
        try:
            data = read_blob(file.storage_key[len(BLOB_KEY_PREFIX):], MAX_UPLOAD_BYTES)
            return Response(data, media_type=media_type, headers={"Content-Disposition": disposition, **cache_headers})
        except BlobReadError as exc:
            reason = f"blob({exc})"  # 오류 종류 이름만 담긴다(경로·토큰 없음)
    elif file.storage_key:
        root = storage_dir.resolve()
        path = (root / file.storage_key).resolve()
        if root in path.parents and path.is_file():
            return FileResponse(
                path, media_type=file.content_type or None, filename=file.filename, content_disposition_type="inline",
                headers=cache_headers,  # FileResponse가 만드는 ETag(수정 시각 기준) 대신 위의 id 기준 ETag를 쓴다
            )
        reason = "local_missing"
    # 12/10 운영: eClass 강의안 내려받기가 모두 404였다. 왜 못 읽었는지 남기고, eClass 강의 자료면 그 자리에서 다시 받는다
    logger.warning("파일 실물을 읽지 못함(origin=%s, %s)", file.origin, reason)
    if file.origin == FileOrigin.LMS_MATERIAL:
        try:
            adapter = adapter_factory(connection)
            with adapter:
                data = lecture_materials.refetch(session, user, adapter, file, storage_dir, server_uploader())
        except (LmsError, OSError) as exc:
            session.rollback()
            logger.warning("eClass에서 다시 받지 못함(%s)", type(exc).__name__)
        else:
            logger.info("eClass 강의 자료를 다시 받아 저장함")
            return Response(data, media_type=media_type, headers={"Content-Disposition": disposition, **cache_headers})
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "파일을 찾을 수 없습니다"})


@router.get("/metrics/classification", response_model=ClassificationMetricOut)
def classification_metric(
    session: Session = Depends(get_session),
    lms: tuple[User, LmsConnection] = Depends(get_lms),
) -> ClassificationMetricOut:
    user, _ = lms
    return ClassificationMetricOut(**classification_summary(session, user.id))


# ---------------------------------------------------------------------------
# 1인 저장 상한과 내 파일 지우기(11/19 결정 11)
# ---------------------------------------------------------------------------


def _remove_blobs(pathnames: list[str], *, reason: str) -> bool:
    """Blob 실물을 지운다. 실패해도 멈추지 않고 기록만 남긴다(경로·비밀값은 로그에 넣지 않음)."""
    if not pathnames:
        return True
    try:
        delete_blob(pathnames)
    except Exception as exc:  # noqa: BLE001  저장소 오류 종류와 상관없이 DB 쪽 일은 끝낸다
        logger.warning("Blob 실물 %d개를 지우지 못함(%s, %s)", len(pathnames), reason, type(exc).__name__)
        return False
    return True


def remove_unused_blobs(session: Session, pathnames: list[str], *, reason: str, commit: bool = True) -> bool:
    """files 쓰기 잠금을 잡고, 어느 files 행도 쓰지 않는 Blob 실물만 지운다(11/20 재검토 4번 검증 3).

    잠금 없이 '쓰는 행 없음'을 보고 지우면, 같은 경로를 등록하던 다른 요청의 행(flush만 하고 commit 전)을 보지 못해 행은 있고 실물은
    없는 경로가 생긴다. 그 경로에 아직 유효한 토큰으로 다시 올린 실물은 행이 가리켜 고아도, 아직 등록되지 않은 양도 아니게 되어
    상한에서 영영 빠졌다. 잠금은 그 요청의 commit을 기다리게 한다(_hold_files_write_lock). commit=True면 끝에 commit해 잠금을 푼다.
    확인하지 못하면 지우지 않는다(하루 1회 정리에 맡김). 다 지웠거나 지울 것이 없으면 True.
    """
    if not pathnames:
        return True
    try:
        _hold_files_write_lock(session)
        free = unreferenced_keys(session, [BLOB_KEY_PREFIX + p for p in pathnames])
    except Exception:  # noqa: BLE001  확인 실패로 응답을 망치지 않는다
        logger.warning("Blob 실물의 쓰임을 확인하지 못함(%s)", reason)
        session.rollback()
        return False
    try:
        return _remove_blobs([k[len(BLOB_KEY_PREFIX):] for k in free], reason=reason)
    finally:
        if commit:
            session.commit()


@contextmanager
def discard_blobs_on_reject(session: Session, pathnames: list[str], *, reason: str) -> Iterator[None]:
    """이 안에서 등록을 거절하면(HTTPException) 이번에 받은 Blob 실물을 지우고 거절을 그대로 낸다(11/19 검토 2번).

    등록되지 않은 실물은 files 행이 없어 용량에도 안 잡히고 '내 파일 지우기'로도 지울 수 없기 때문이다.
    부르는 쪽은 경로가 u/<내 id>/ 아래인지 먼저 확인한 뒤에 쓴다(남의 실물을 지우지 않게). 그 경로를 이미 어느 files 행이 쓰면
    지우지 않는다(11/20 재검토 6번: 이미 등록한 내 경로를 다시 보내 거절되면 그 파일의 실물까지 지웠다). 확인하지 못하면 지우지
    않고 하루 1회 정리에 맡긴다.
    """
    try:
        yield
    except HTTPException:
        session.rollback()  # 거절 도중 남은 바뀐 내용은 버리고 DB를 새로 본다
        remove_unused_blobs(session, pathnames, reason=reason)
        raise


def _hold_files_write_lock(session: Session) -> None:
    """같은 키의 행을 막 만들고 있는 다른 요청이 끝날 때까지 기다리고, 끝날 때까지 새 행을 막는다(11/19 검토 6번).

    SQLite: 쓰기 문장 하나로 쓰기 잠금을 잡는다(먼저 행을 넣은 요청이 commit할 때까지 기다림).
    PostgreSQL: files 표를 SHARE로 잠근다(행을 넣고 commit하지 않은 요청을 기다리고, 그동안 새 행을 막음).
    잠금은 부르는 쪽이 commit 또는 rollback할 때 풀린다.
    """
    dialect = session.get_bind().dialect.name
    if dialect == "sqlite":
        session.execute(sa.text("UPDATE files SET id = id WHERE 1 = 0"))
    elif dialect == "postgresql":
        session.execute(sa.text("LOCK TABLE files IN SHARE MODE"))


def _remove_local(session: Session, storage_dir: Path, keys: list[str]) -> int:
    """내 PC 저장 실물을 지운다. 지우지 못한 개수를 돌려준다. 이미 지우는 쪽 DB는 저장한 뒤에 부른다.

    내 PC 저장은 같은 내용을 사용자 구분 없이 한 실물(uploads/<sha 앞 2자>/<sha>)로 둔다. 지우는 사이에 다른 요청이 같은
    내용을 올릴 수 있어, files 쓰기 잠금을 잡고 그 키를 쓰는 행이 생겼는지 다시 본 뒤 지운다. 올리는 쪽은 실물을 쓴 뒤 행을
    넣고(flush, 이때 이 잠금과 부딪혀 순서가 정해진다) uploads.ensure_local_blob으로 실물이 있는지 다시 보고 없으면 다시 쓴다.
    그래서 올리는 쪽이 행을 넣기 전에 여기서 지운 실물도 되살아난다(11/20 재검토 1번. 실물을 쓴 것만으로는 이 순서를 막지
    못했다: 쓴 뒤 행을 넣기 전에 이 잠금이 먼저 잡힐 수 있다).
    """
    if not keys:
        return 0
    root = storage_dir.resolve()
    failed = 0
    try:
        _hold_files_write_lock(session)
        free = set(unreferenced_keys(session, keys))
        for key in keys:
            if key not in free:
                continue  # 그사이 같은 내용을 올린 행이 이 실물을 쓴다
            path = (root / key).resolve()
            if root not in path.parents:
                failed += 1
                continue
            try:
                path.unlink(missing_ok=True)
            except OSError as exc:
                logger.warning("저장 실물을 지우지 못함(%s)", type(exc).__name__)
                failed += 1
    finally:
        session.commit()  # 잠금을 바로 푼다(바꾼 행은 없다)
    return failed


def sweep_orphan_blobs(
    session: Session,
    *,
    now: datetime | None = None,
    lister: Callable[[str], Iterable[tuple[str, int, datetime]]] | None = None,
    deleter: Callable[[list[str]], None] | None = None,
    prefix: str = "u/",
) -> dict[str, int]:
    """올리고 등록하지 않은 Blob 실물(고아)을 지운다(11/19 검토 2번). 하루 1회 작업(app/api/cron.py)이 부른다.

    사용자 경로(u/<id>/) 아래 실물 목록을 읽어, 올린 지 ORPHAN_MIN_AGE(2시간, 11/20 재검토 4번)가 지났고 어느 files 행도 storage_key로
    쓰지 않는 것만 지운다(막 올리고 등록하기 전인 실물은 건드리지 않음). 탈퇴한 사용자 경로에 남은 실물도 함께 걸린다.
    목록·지우기는 Vercel Blob을 부르므로 시험은 lister·deleter를 가짜로 넣는다. 돌려주는 값은 수만(경로·이름 없음).
    prefix: 읽을 경로 머리(기본 u/ 전체).
    """
    now = now or datetime.now(UTC)
    list_fn = lister or list_blobs
    delete_fn = deleter or delete_blob
    cutoff = now - ORPHAN_MIN_AGE
    old: list[str] = []
    seen = 0
    for pathname, _size, uploaded_at in list_fn(prefix):
        seen += 1
        if not _USER_BLOB_PATH.match(pathname):
            continue
        when = uploaded_at if uploaded_at.tzinfo is not None else uploaded_at.replace(tzinfo=UTC)
        if when <= cutoff:
            old.append(pathname)
    orphans = [k[len(BLOB_KEY_PREFIX):] for k in unreferenced_keys(session, [BLOB_KEY_PREFIX + p for p in old])]
    removed = 0
    if orphans:
        try:
            delete_fn(orphans)
            removed = len(orphans)
        except Exception as exc:  # noqa: BLE001  정리 실패는 다음 날 다시 한다
            logger.warning("고아 실물 %d개를 지우지 못함(%s)", len(orphans), type(exc).__name__)
    return {"listed": seen, "orphans": len(orphans), "removed": removed}


_USER_BLOB_PATH = re.compile(r"^u/[0-9a-fA-F-]{32,36}/[^/]")


class StorageUseOut(BaseModel):
    """설정 '큰 파일' 목록의 쓰임 표시(11/19 검토 1번). kind: award_photo(수상 사진) / evidence(증빙) /
    unused_photo(쓰지 않는 사진) / unused_evidence(연결 없는 증빙). title은 수상·항목 이름."""

    kind: str
    title: str | None = None


class StorageFileOut(BaseModel):
    id: uuid.UUID
    filename: str
    size_bytes: int
    origin: str
    course_id: uuid.UUID | None
    course_name: str | None
    created_at: datetime
    old_version: bool  # 옛 판·백업본(목록에서 빠진 파일)
    version_count: int  # 지우면 함께 지워지는 옛 판 수
    uses: list[StorageUseOut] = []  # 수상 사진·증빙 파일만. 내가 올린 자료는 빈 목록


class StorageOut(BaseModel):
    used_bytes: int
    limit_bytes: int
    files: list[StorageFileOut]  # 실물이 있는 내 파일 큰 순 20개


@router.get("/storage", response_model=StorageOut)
def my_storage(
    session: Session = Depends(get_session),
    lms: tuple[User, LmsConnection] = Depends(get_lms),
    limit: int = Depends(get_storage_limit),
) -> StorageOut:
    user, _ = lms
    files = big_files(session, user.id, 20)
    uses = file_uses(session, files)
    out: list[StorageFileOut] = []
    for f in files:
        course = session.get(Course, f.course_id) if f.course_id is not None else None
        out.append(StorageFileOut(
            id=f.id, filename=f.filename, size_bytes=int(f.size_bytes or 0), origin=str(f.origin), course_id=f.course_id,
            course_name=course.name if course is not None else None, created_at=f.created_at,
            old_version=f.superseded_by_id is not None,
            version_count=len(files_to_delete(session, f)) - 1,
            uses=[StorageUseOut(kind=u.kind, title=u.title) for u in uses.get(f.id, [])],
        ))
    return StorageOut(used_bytes=storage_used(session, user.id), limit_bytes=limit, files=out)


class DeleteOut(BaseModel):
    deleted: int  # 지운 파일 수(옛 판 포함)
    old_versions: int  # 함께 지운 옛 판 수
    freed_bytes: int
    used_bytes: int  # 지운 뒤 내가 쓴 용량


@router.delete("/files/{file_id}", response_model=DeleteOut)
def delete_file(
    file_id: uuid.UUID,
    session: Session = Depends(get_session),
    lms: tuple[User, LmsConnection] = Depends(get_lms),
    storage_dir: Path = Depends(get_storage_dir),
) -> DeleteOut:
    """내가 올린 파일을 지운다(eClass 제출 파일은 400). 대표 파일이면 그 옛 판도 함께 지운다.

    DB를 먼저 저장하고 실물을 지운다. 실물을 지우지 못해도 행은 지운 채로 두고 기록만 남긴다
    (실물만 남는 쪽이 행만 남아 열리지 않는 파일보다 낫다).
    """
    user, _ = lms
    file = _own_file(session, user, file_id)
    try:
        result = delete_my_file(session, user.id, file)
    except MyFileError as exc:
        session.rollback()
        raise HTTPException(status_code=exc.status, detail={"message": exc.message}) from None
    session.commit()
    blob_keys = [k[len(BLOB_KEY_PREFIX):] for k in result.storage_keys if k.startswith(BLOB_KEY_PREFIX)]
    local_keys = [k for k in result.storage_keys if not k.startswith(BLOB_KEY_PREFIX)]
    blob_ok = remove_unused_blobs(session, blob_keys, reason="user_delete")  # 같은 경로를 다시 등록하는 요청과 겹쳐도 안전하게
    local_failed = _remove_local(session, storage_dir, local_keys)
    try:
        log_event(session, "file.deleted", user_id=user.id, props={
            "files": len(result.deleted_ids), "old_versions": result.old_versions, "bytes": result.freed_bytes,
            "blob_failed": 0 if blob_ok else len(blob_keys), "local_failed": local_failed,
        })
        session.commit()
    except Exception:  # noqa: BLE001  기록 실패로 지우기 응답을 망치지 않는다
        session.rollback()
        logger.warning("파일 지우기 기록을 남기지 못함")
    return DeleteOut(deleted=len(result.deleted_ids), old_versions=result.old_versions, freed_bytes=result.freed_bytes,
                     used_bytes=storage_used(session, user.id))
