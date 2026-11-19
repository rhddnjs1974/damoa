"""유사 파일 정리함 API(11/16, 인수인계 9절 중복·버전 처리). 로직은 app/domain/services/similar_files.py.

- GET  /api/similar                  정리함: 아직 처리하지 않은 유사 파일 쌍(열 때 새로 올린 파일도 훑는다)
- GET  /api/similar/{id}/compare     좌우 비교(뽑아 둔 본문을 줄 단위로)
- POST /api/similar/{id}/resolve     덮어쓰기 / 둘 다 남기기 / 합치기(버전으로 묶기) / 비슷하지 않음(11/19)
- GET  /api/similar/dismissed        '비슷하지 않음'으로 처리한 쌍(11/19)
- POST /api/similar/{id}/reopen      '비슷하지 않음'을 되돌려 다시 정리함에(11/19)
- GET  /api/similar/backups          백업함(덮어쓰기로 밀려난 파일)
- GET  /api/files/{id}/versions      이 파일의 옛 판(묶은 판과 덮어쓴 판, 11/19부터 둘 다)
- GET  /api/courses/{id}/old-versions  과목의 옛 판 모음(과목 화면 '내 자료' 맨 아래, 11/19)
- POST /api/files/{id}/restore       백업본·이전 버전을 다시 목록으로
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.files import FileOut, file_out
from app.db import get_session
from app.api.deps import get_lms
from app.domain.models import File, LmsConnection, SimilarPair, SimilarResolution, User
from app.domain.services import similar_files as svc

router = APIRouter(tags=["similar"])


class SimilarFileOut(FileOut):
    modified_at: datetime | None  # 파일 수정 시각(브라우저가 알려 준 값). 없으면 올린 시각만
    text_chars: int  # 뽑아 둔 본문 글자 수(0이면 좌우 글자 비교 불가)
    is_image: bool
    superseded_at: datetime | None = None
    supersede_kind: str | None = None  # 옛 판이면 version(묶은 판) / backup(덮어쓴 판), 보이는 파일이면 None


class OldVersionOut(SimilarFileOut):
    kept_id: uuid.UUID  # 대신 남은 대표 파일
    kept_filename: str


class PairOut(BaseModel):
    id: uuid.UUID
    kind: str  # same / similar / name
    score: float
    a: SimilarFileOut
    b: SimilarFileOut
    newer: Literal["a", "b"] | None  # 수정 시각이 더 늦은 쪽. 한쪽이라도 수정 시각을 모르거나 같으면 None


class SimilarListOut(BaseModel):
    pairs: list[PairOut]
    backup_count: int


class DiffRowOut(BaseModel):
    kind: str  # same / changed / left / right / skip
    left: str | None
    right: str | None
    skipped: int


class CompareOut(BaseModel):
    rows: list[DiffRowOut]
    same_ratio: float
    left_chars: int
    right_chars: int


class ResolveIn(BaseModel):
    action: SimilarResolution
    keep: Literal["a", "b"] | None = None
    names: dict[Literal["a", "b"], str] | None = Field(default=None)


def _file_out(session: Session, file: File, chars: int) -> SimilarFileOut:
    base = file_out(session, file)
    return SimilarFileOut(
        **base.model_dump(),
        modified_at=file.modified_at,
        text_chars=chars,
        is_image=(file.content_type or "").startswith("image/"),
        superseded_at=file.superseded_at,
        supersede_kind=str(file.supersede_kind) if file.supersede_kind is not None else None,
    )


def _pair_out(session: Session, pair: SimilarPair, chars: dict[uuid.UUID, int]) -> PairOut:
    a, b = pair.file_a, pair.file_b
    # '최신'은 두 파일 모두 수정 시각을 알 때만 정한다. 11/16 전에 올린 파일은 수정 시각이 없어 올린 시각과
    # 섞어 비교하면 오래된 초안이 최신으로 보일 수 있다(11/16 검토에서 찾음)
    newer: Literal["a", "b"] | None = None
    if a.modified_at and b.modified_at and a.modified_at != b.modified_at:
        newer = "a" if a.modified_at > b.modified_at else "b"
    return PairOut(
        id=pair.id,
        kind=str(pair.kind),
        score=pair.score,
        a=_file_out(session, a, chars.get(a.id, 0)),
        b=_file_out(session, b, chars.get(b.id, 0)),
        newer=newer,
    )


def _own_pair(session: Session, user: User, pair_id: uuid.UUID) -> SimilarPair:
    pair = session.get(SimilarPair, pair_id)
    if pair is None or pair.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "유사 파일 쌍이 없습니다"})
    return pair


def _own_file(session: Session, user: User, file_id: uuid.UUID) -> File:
    file = session.get(File, file_id)
    if file is None or file.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "파일이 없습니다"})
    return file


@router.get("/similar", response_model=SimilarListOut)
def list_similar(
    session: Session = Depends(get_session),
    lms: tuple[User, LmsConnection] = Depends(get_lms),
) -> SimilarListOut:
    user, _ = lms
    # 예전에 올린 파일(정리함이 생기기 전)과 찾기에 실패했던 파일을 여기서 훑는다
    svc.find_new_pairs(session, user.id)
    session.commit()
    pairs = svc.open_pairs(session, user.id)
    ids = {p.file_a_id for p in pairs} | {p.file_b_id for p in pairs}
    texts = svc.texts_for(session, list(ids))
    chars = {fid: t.char_count for fid, t in texts.items()}
    return SimilarListOut(
        pairs=[_pair_out(session, p, chars) for p in pairs],
        backup_count=len(svc.backups(session, user.id)),
    )


@router.get("/similar/dismissed", response_model=list[PairOut])
def list_dismissed(
    session: Session = Depends(get_session),
    lms: tuple[User, LmsConnection] = Depends(get_lms),
) -> list[PairOut]:
    user, _ = lms
    pairs = svc.dismissed_pairs(session, user.id)
    texts = svc.texts_for(session, list({p.file_a_id for p in pairs} | {p.file_b_id for p in pairs}))
    chars = {fid: t.char_count for fid, t in texts.items()}
    return [_pair_out(session, p, chars) for p in pairs]


@router.post("/similar/{pair_id}/reopen", status_code=status.HTTP_204_NO_CONTENT)
def reopen_pair(
    pair_id: uuid.UUID,
    session: Session = Depends(get_session),
    lms: tuple[User, LmsConnection] = Depends(get_lms),
) -> None:
    user, _ = lms
    pair = _own_pair(session, user, pair_id)
    try:
        svc.reopen(session, user.id, pair)
    except svc.ResolveError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={"message": str(exc)}) from None


@router.get("/similar/backups", response_model=list[SimilarFileOut])
def list_backups(
    session: Session = Depends(get_session),
    lms: tuple[User, LmsConnection] = Depends(get_lms),
) -> list[SimilarFileOut]:
    user, _ = lms
    files = svc.backups(session, user.id)
    texts = svc.texts_for(session, [f.id for f in files])
    return [_file_out(session, f, texts[f.id].char_count if f.id in texts else 0) for f in files]


@router.get("/similar/{pair_id}/compare", response_model=CompareOut)
def compare_pair(
    pair_id: uuid.UUID,
    session: Session = Depends(get_session),
    lms: tuple[User, LmsConnection] = Depends(get_lms),
) -> CompareOut:
    user, _ = lms
    pair = _own_pair(session, user, pair_id)
    texts = svc.texts_for(session, [pair.file_a_id, pair.file_b_id])
    left, right = texts.get(pair.file_a_id), texts.get(pair.file_b_id)
    rows, ratio = svc.side_by_side(left.text if left else None, right.text if right else None)
    return CompareOut(
        rows=[DiffRowOut(kind=r.kind, left=r.left, right=r.right, skipped=r.skipped) for r in rows],
        same_ratio=round(ratio, 3),
        left_chars=left.char_count if left else 0,
        right_chars=right.char_count if right else 0,
    )


@router.post("/similar/{pair_id}/resolve", status_code=status.HTTP_204_NO_CONTENT)
def resolve_pair(
    pair_id: uuid.UUID,
    body: ResolveIn,
    session: Session = Depends(get_session),
    lms: tuple[User, LmsConnection] = Depends(get_lms),
) -> None:
    user, _ = lms
    pair = _own_pair(session, user, pair_id)
    try:
        svc.resolve(session, user.id, pair, body.action, body.keep, dict(body.names or {}))
    except svc.ResolveError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={"message": str(exc)}) from None


@router.get("/files/{file_id}/versions", response_model=list[SimilarFileOut])
def file_versions(
    file_id: uuid.UUID,
    session: Session = Depends(get_session),
    lms: tuple[User, LmsConnection] = Depends(get_lms),
) -> list[SimilarFileOut]:
    user, _ = lms
    file = _own_file(session, user, file_id)
    versions = svc.versions_of(session, file)
    texts = svc.texts_for(session, [f.id for f in versions])
    return [_file_out(session, f, texts[f.id].char_count if f.id in texts else 0) for f in versions]


@router.get("/courses/{course_id}/old-versions", response_model=list[OldVersionOut])
def course_old_versions(
    course_id: uuid.UUID,
    session: Session = Depends(get_session),
    lms: tuple[User, LmsConnection] = Depends(get_lms),
) -> list[OldVersionOut]:
    user, _ = lms
    rows = svc.old_versions_in_course(session, user.id, course_id)
    texts = svc.texts_for(session, [old.id for old, _ in rows])
    return [
        OldVersionOut(
            **_file_out(session, old, texts[old.id].char_count if old.id in texts else 0).model_dump(),
            kept_id=kept.id,
            kept_filename=kept.filename,
        )
        for old, kept in rows
    ]


@router.post("/files/{file_id}/restore", response_model=FileOut)
def restore_file(
    file_id: uuid.UUID,
    session: Session = Depends(get_session),
    lms: tuple[User, LmsConnection] = Depends(get_lms),
) -> FileOut:
    user, _ = lms
    file = _own_file(session, user, file_id)
    try:
        svc.restore(session, user.id, file)
    except svc.ResolveError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={"message": str(exc)}) from None
    return file_out(session, file)
