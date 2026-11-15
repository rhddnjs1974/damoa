"""파일 업로드·자동 분류 API.

- POST  /api/files                 여러 파일을 한 번에 올림 → 저장·본문 추출·자동 분류 결과(근거 포함)
- PATCH /api/files/{id}            과목·주차 고치기(→ classification_events 확정값, 수정률)
- POST  /api/files/{id}/confirm    지금 자리 그대로 확정("맞아요")
- GET   /api/files                 목록(과목별 / 분류 안 된 것)
- GET   /api/files/{id}/content    원본 열기
- GET   /api/metrics/classification  자동 분류 수정률
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

import sqlalchemy as sa
from fastapi import APIRouter, Depends, Form, HTTPException, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import get_lms, get_storage_dir
from app.db import get_session
from app.domain.models import Course, File, FileOrigin, LmsConnection, Term, User
from app.domain.services.metrics import classification_summary
from app.domain.services.uploads import (
    MAX_FILES_PER_REQUEST,
    MAX_UPLOAD_BYTES,
    UploadInput,
    confirm_file,
    correct_file,
    store_uploads,
)

router = APIRouter(tags=["files"])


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


class DuplicateOut(BaseModel):
    id: uuid.UUID
    filename: str


class UploadResultOut(BaseModel):
    file: FileOut
    suggestion: SuggestionOut
    text_method: str
    text_chars: int
    duplicate_of: DuplicateOut | None


class UploadResponse(BaseModel):
    results: list[UploadResultOut]


class FilePatch(BaseModel):
    course_id: uuid.UUID | None
    week_no: int | None = None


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
    )


def _own_file(session: Session, user: User, file_id: uuid.UUID) -> File:
    file = session.get(File, file_id)
    if file is None or file.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "파일이 없습니다"})
    return file


@router.post("/files", status_code=status.HTTP_201_CREATED, response_model=UploadResponse)
def upload_files(
    files: list[UploadFile],
    modified_at: Annotated[list[int] | None, Form()] = None,
    relative_path: Annotated[list[str] | None, Form()] = None,
    course_id: Annotated[uuid.UUID | None, Form()] = None,
    session: Session = Depends(get_session),
    lms: tuple[User, LmsConnection] = Depends(get_lms),
    storage_dir: Path = Depends(get_storage_dir),
) -> UploadResponse:
    """modified_at: 파일마다 브라우저의 File.lastModified(밀리초). files와 같은 순서.

    relative_path: 폴더를 끌어 놓았을 때 파일마다 상대 경로("proj01/report_images/a.png"), 아니면 빈 문자열.
    폴더 이름을 분류 근거로만 쓰고 저장하지 않는다.
    course_id: 홈의 과목 카드에 놓았을 때. 그 과목에 넣고 주차만 찾는다(자동 분류 기록 안 함).
    """
    user, _ = lms
    if not files:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"message": "올린 파일이 없습니다"})
    if len(files) > MAX_FILES_PER_REQUEST:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"message": f"한 번에 {MAX_FILES_PER_REQUEST}개까지 올릴 수 있습니다"},
        )
    stamps = modified_at or []
    paths = relative_path or []
    inputs: list[UploadInput] = []
    for index, upload in enumerate(files):
        data = upload.file.read(MAX_UPLOAD_BYTES + 1)
        if len(data) > MAX_UPLOAD_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail={"message": f"'{upload.filename}'이(가) {MAX_UPLOAD_BYTES // (1024 * 1024)}MB를 넘습니다"},
            )
        stamp = stamps[index] if index < len(stamps) else None
        when = datetime.fromtimestamp(stamp / 1000, tz=UTC) if stamp else None
        path = paths[index] if index < len(paths) else None
        inputs.append(UploadInput(upload.filename or "", upload.content_type, data, when, path or None))

    try:
        results = store_uploads(session, user, inputs, storage_dir, course_id=course_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"message": str(exc)}) from None

    out: list[UploadResultOut] = []
    for r in results:
        s = r.suggestion
        out.append(
            UploadResultOut(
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
                ),
                text_method=r.text_method,
                text_chars=r.text_chars,
                duplicate_of=DuplicateOut(id=r.duplicate_of.id, filename=r.duplicate_of.filename)
                if r.duplicate_of is not None
                else None,
            )
        )
    return UploadResponse(results=out)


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
        correct_file(session, user, file, body.course_id, body.week_no)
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
    query = sa.select(File).where(File.user_id == user.id, File.origin == FileOrigin.USER_UPLOAD)
    if course_id is not None:
        query = query.where(File.course_id == course_id)
    if unclassified:
        query = query.where(File.course_id.is_(None))
    files = session.scalars(query.order_by(File.created_at.desc()).limit(500)).all()
    return [file_out(session, f) for f in files]


@router.get("/files/{file_id}/content")
def file_content(
    file_id: uuid.UUID,
    session: Session = Depends(get_session),
    lms: tuple[User, LmsConnection] = Depends(get_lms),
    storage_dir: Path = Depends(get_storage_dir),
) -> FileResponse:
    user, _ = lms
    file = _own_file(session, user, file_id)
    if not file.storage_key:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "실물이 없는 파일입니다"})
    root = storage_dir.resolve()
    path = (root / file.storage_key).resolve()
    if root not in path.parents or not path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "파일을 찾을 수 없습니다"})
    return FileResponse(
        path, media_type=file.content_type or None, filename=file.filename, content_disposition_type="inline"
    )


@router.get("/metrics/classification", response_model=ClassificationMetricOut)
def classification_metric(
    session: Session = Depends(get_session),
    lms: tuple[User, LmsConnection] = Depends(get_lms),
) -> ClassificationMetricOut:
    user, _ = lms
    return ClassificationMetricOut(**classification_summary(session, user.id))
