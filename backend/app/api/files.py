"""파일 업로드·자동 분류 API.

- POST  /api/files                 여러 파일을 한 번에 올림 → 저장·본문 추출·자동 분류 결과(근거 포함)
- PATCH /api/files/{id}            과목·주차 고치기(→ classification_events 확정값, 수정률). 날짜 칸 파일은 drop_date로 주차를 채움
- POST  /api/files/{id}/confirm    지금 자리 그대로 확정("맞아요")
- GET   /api/files                 목록(과목별 / 분류 안 된 것)
- GET   /api/files/{id}/content    원본 열기(매번 로그인·소유 확인. 같은 판이면 304로 다시 받지 않음)
- DELETE /api/files/{id}           내 파일 지우기(옛 판도 함께, 11/19 결정 11)
- GET   /api/storage               내가 쓴 용량과 큰 파일 20개(설정 화면, 11/19 결정 11)
- GET   /api/metrics/classification  자동 분류 수정률

올릴 때 자리 정하기(11/19 4번 묶음): course_id(과목 카드), course_id + week_no(과목 화면 주차 칸),
drop_date(달력 날짜 칸: 과목은 자동, 주차는 날짜로). Blob 등록(/api/files/register)도 같은 칸을 받는다.

올리기 응답(두 경로 모두, 11/19 결정 5): 결과마다 similar(이 파일로 새로 생긴 유사 쌍의 상대 파일)와
duplicate_of.pair_id. 판단 창이 '비슷한 파일 있음' 한 줄과 정리함 링크를 보인다. 올리기는 묻지 않는다(9절).
1인 저장 상한(11/19 결정 11, STORAGE_LIMIT_BYTES 기본 200MB): 바로 올리기(/api/files)는 받은 크기로, Blob 경로는
업로드 토큰을 줄 때(남은 칸이 없으면 거절, 토큰의 최대 크기를 남은 칸으로 줄임) 미리 막고 등록 때 다시 확인한다.
등록 때 넘으면 이미 올라간 실물을 지우고 거절한다.

Blob 실물이 상한 밖에 쌓이지 않게(11/19 검토 2번): 등록을 거절하는 모든 경로(상한, 크기, 읽기 실패, 과목·날짜 오류)에서
이번에 받은 실물을 지운다. 업로드 토큰은 사용자마다 한 시간에 BLOB_TOKENS_PER_HOUR개까지만 준다. 올리고 등록하지 않은
실물(탭 닫기, 요청 끊김)은 하루 1회 작업(app/api/cron.py)이 sweep_orphan_blobs로 지운다.
"""

from __future__ import annotations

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

from app.api.deps import get_lms, get_storage_dir
from app.config import settings
from app.db import get_session
from app.domain.models import Course, EventLog, File, FileOrigin, LmsConnection, Term, User
from app.domain.services.metrics import classification_summary, log_event
from app.integrations.blob_store import (
    BLOB_KEY_PREFIX,
    BlobReadError,
    blob_enabled,
    blob_size,
    delete_blob,
    list_blobs,
    make_client_token,
    read_blob,
)
from app.domain.services.my_files import (
    ORPHAN_MIN_AGE,
    MyFileError,
    big_files,
    check_room,
    delete_my_file,
    file_uses,
    files_to_delete,
    full_message,
    storage_used,
    unreferenced_keys,
)
from app.domain.services.local_folder import millis
from app.domain.services.uploads import (
    MAX_FILES_PER_REQUEST,
    MAX_UPLOAD_BYTES,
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


def file_out(session: Session, file: File) -> FileOut:
    course = session.get(Course, file.course_id) if file.course_id is not None else None
    term = session.get(Term, file.term_id) if file.term_id is not None else None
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


class BlobItemIn(BaseModel):
    pathname: str = Field(max_length=900)
    filename: str = Field(max_length=500)
    content_type: str | None = Field(default=None, max_length=255)
    modified_at: int | None = None  # 브라우저의 File.lastModified(밀리초)
    relative_path: str | None = Field(default=None, max_length=2000)
    placement: PlacementIn | None = None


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


# 업로드 토큰은 사용자마다 한 시간에 이만큼만 준다(11/19 검토 2번). 토큰 하나로 실물 하나를 올리고, 등록하지 않은 실물은
# 용량에 잡히지 않으므로 끝없이 받지 못하게 막는다. 내 PC 폴더를 한 번에 올리는 경우(200MB씩 나눠 등록)를 생각해 넉넉히 잡았다
BLOB_TOKENS_PER_HOUR = 300
BLOB_TOKEN_EVENT = "blob.token_issued"


def _tokens_last_hour(session: Session, user: User, now: datetime) -> int:
    return int(session.scalar(
        sa.select(sa.func.count(EventLog.id)).where(
            EventLog.name == BLOB_TOKEN_EVENT, EventLog.user_id == user.id, EventLog.created_at >= now - timedelta(hours=1)
        )
    ) or 0)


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
    """배포 서버: 브라우저의 @vercel/blob upload()가 부르는 업로드 토큰 발급(handleUpload와 같은 요청·응답 형식).

    로그인한 사용자만, 자기 경로(u/<내 id>/) 아래 파일 하나만, 50MB와 남은 저장 칸 중 작은 크기까지.
    저장 칸이 다 찼으면 토큰을 주지 않는다(결정 11). 한 시간에 BLOB_TOKENS_PER_HOUR개를 넘으면 429.
    """
    user, _ = lms
    if not blob_enabled():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"message": "이 서버는 Blob 올리기를 쓰지 않습니다"})
    if body.type != "blob.generate-client-token":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"message": "지원하지 않는 요청입니다"})
    if not _own_blob_path(user, body.payload.pathname):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail={"message": "내 폴더에만 올릴 수 있습니다"})
    used = storage_used(session, user.id)
    if used >= limit:
        raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail={"message": full_message(used, limit)})
    if _tokens_last_hour(session, user, datetime.now(UTC)) >= BLOB_TOKENS_PER_HOUR:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={"message": f"한 시간에 파일 {BLOB_TOKENS_PER_HOUR}개까지 올릴 수 있습니다. 잠시 뒤에 다시 올려 주세요"},
        )
    token = make_client_token(body.payload.pathname, max_bytes=min(MAX_UPLOAD_BYTES, limit - used))
    log_event(session, BLOB_TOKEN_EVENT, user_id=user.id)  # 경로·파일 이름은 남기지 않는다
    session.commit()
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
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"message": "이 서버는 Blob 올리기를 쓰지 않습니다"})
    if not body.items:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"message": "올린 파일이 없습니다"})
    for item in body.items:
        if not _own_blob_path(user, item.pathname):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail={"message": "내가 올린 파일이 아닙니다"})
    # 여기부터 거절하면 이번에 받은 실물은 등록되지 않으므로 지운다(남의 경로가 섞인 요청은 위에서 걸러 아무것도 지우지 않는다)
    with discard_blobs_on_reject([item.pathname for item in body.items], reason="register_rejected"):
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
                                      item.placement.to_domain() if item.placement is not None else None))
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
    """
    user, _ = lms
    if os.environ.get("VERCEL"):
        # 배포 서버의 디스크는 요청이 끝나면 사라지므로 여기로 받은 파일은 남지 않는다(11/15 브라우저 자동 시험에서
        # 화면이 설정을 받기 전에 이리로 보내 500이 난 것을 찾음). 파일은 Blob 경로(/api/files/register)로만 받는다
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"message": "배포 서버는 파일을 이 경로로 받지 않습니다. 화면을 새로고침한 뒤 다시 올려 주세요"},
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
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"message": "승인한 자리의 꼴이 맞지 않습니다"}) from None
        inputs.append(UploadInput(upload.filename or "", upload.content_type, data, when, path or None, place))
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
            drop_date=r.drop_date,
        ),
        text_method=r.text_method,
        text_chars=r.text_chars,
        duplicate_of=DuplicateOut(id=r.duplicate_of.id, filename=r.duplicate_of.filename, pair_id=r.duplicate_pair_id)
        if r.duplicate_of is not None
        else None,
        similar=[SimilarHintOut(pair_id=h.pair_id, file_id=h.file_id, filename=h.filename, kind=h.kind) for h in r.similar],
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
# (no-cache). 그래서 로그아웃했거나 지운 파일은 캐시에 남아 있어도 다시 열리지 않는다(서버가 401·404로 답함).
# 같은 id의 실물은 바뀌지 않으므로(새 판·새 사진은 새 id) ETag를 id로 주고, 브라우저가 If-None-Match로 물으면 로그인·소유만
# 확인하고 304로 답한다. 수상 사진 갤러리가 탭을 오갈 때 실물을 다시 받지 않는다
CONTENT_CACHE = "private, no-cache"


def _content_etag(file: File) -> str:
    return f'"{file.id.hex}"'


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
    if_none_match: Annotated[str | None, Header()] = None,
) -> Response:
    user, _ = lms
    file = _own_file(session, user, file_id)
    if not file.storage_key:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "실물이 없는 파일입니다"})
    etag = _content_etag(file)
    cache_headers = {"Cache-Control": CONTENT_CACHE, "ETag": etag}
    if _etag_matches(if_none_match, etag):
        # 로그인·소유는 위에서 확인했다. 실물은 읽지 않고 브라우저에 있는 것을 쓰게 한다
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=cache_headers)
    if file.storage_key.startswith(BLOB_KEY_PREFIX):
        # 배포 서버: 비공개 Blob을 로그인 확인 뒤 서버가 읽어 돌려준다(저장소 주소를 화면에 주지 않음)
        try:
            data = read_blob(file.storage_key[len(BLOB_KEY_PREFIX):], MAX_UPLOAD_BYTES)
        except BlobReadError:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "파일을 찾을 수 없습니다"}) from None
        disposition = f"inline; filename*=UTF-8''{quote(file.filename)}"
        return Response(data, media_type=file.content_type or "application/octet-stream",
                        headers={"Content-Disposition": disposition, **cache_headers})
    root = storage_dir.resolve()
    path = (root / file.storage_key).resolve()
    if root not in path.parents or not path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "파일을 찾을 수 없습니다"})
    return FileResponse(
        path, media_type=file.content_type or None, filename=file.filename, content_disposition_type="inline",
        headers=cache_headers,  # FileResponse가 만드는 ETag(수정 시각 기준) 대신 위의 id 기준 ETag를 쓴다
    )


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


@contextmanager
def discard_blobs_on_reject(pathnames: list[str], *, reason: str) -> Iterator[None]:
    """이 안에서 등록을 거절하면(HTTPException) 이번에 받은 Blob 실물을 지우고 거절을 그대로 낸다(11/19 검토 2번).

    등록되지 않은 실물은 files 행이 없어 용량에도 안 잡히고 '내 파일 지우기'로도 지울 수 없기 때문이다.
    부르는 쪽은 경로가 u/<내 id>/ 아래인지 먼저 확인한 뒤에 쓴다(남의 실물을 지우지 않게).
    """
    try:
        yield
    except HTTPException:
        _remove_blobs(pathnames, reason=reason)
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
    내용을 올릴 수 있어, 잠금을 잡고 그 키를 쓰는 행이 생겼는지 다시 본 뒤 지운다. 올리는 쪽(uploads._write_blob)도 실물이
    있어도 다시 쓰므로, 행을 넣기 전에 지워진 실물은 그 요청이 다시 만든다.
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
) -> dict[str, int]:
    """올리고 등록하지 않은 Blob 실물(고아)을 지운다(11/19 검토 2번). 하루 1회 작업(app/api/cron.py)이 부른다.

    사용자 경로(u/<id>/) 아래 실물 목록을 읽어, 올린 지 ORPHAN_MIN_AGE(하루)가 지났고 어느 files 행도 storage_key로
    쓰지 않는 것만 지운다(막 올리고 등록하기 전인 실물은 건드리지 않음). 탈퇴한 사용자 경로에 남은 실물도 함께 걸린다.
    목록·지우기는 Vercel Blob을 부르므로 시험은 lister·deleter를 가짜로 넣는다. 돌려주는 값은 수만(경로·이름 없음).
    """
    now = now or datetime.now(UTC)
    list_fn = lister or list_blobs
    delete_fn = deleter or delete_blob
    cutoff = now - ORPHAN_MIN_AGE
    old: list[str] = []
    seen = 0
    for pathname, _size, uploaded_at in list_fn("u/"):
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
    blob_ok = _remove_blobs(blob_keys, reason="user_delete")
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
