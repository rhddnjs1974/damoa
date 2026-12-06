"""1인 저장 상한과 내 파일 지우기(11/19 결정 11, 파일럿 운영). 자체 구현.

저장 상한
- 내가 쓴 용량 = 내 files 행 중 실물이 있는 것(storage_key 있음)의 size_bytes 합. 내가 올린 자료, 옛 판·백업본,
  증빙 파일을 모두 넣는다. eClass 제출물은 본문만 받고 실물이 없으므로(storage_key 없음) 0이다.
  같은 내용을 두 번 올리면 내 PC 저장은 실물을 하나만 두지만, 행마다 센다(사용자가 보는 목록과 같은 기준).
- 상한은 설정값(STORAGE_LIMIT_BYTES, 기본 200MB). 이 모듈은 설정을 읽지 않고 호출하는 쪽이 넘긴다.

내 파일 지우기
- 내가 올린 파일만(eClass 제출 파일은 지우지 않는다. 다음 동기화가 다시 만들기도 한다).
- 인수인계 9절 '삭제하지 않고 백업본으로 둠'은 유사 파일 정리(덮어쓰기·버전 묶기)에 대한 결정이다. 사용자가 직접
  지우는 것은 결정 11(내 파일 지우기)로 허용한다.
- 대표 파일을 지우면 그 파일의 옛 판(버전으로 묶은 판, 덮어써서 밀려난 백업본)도 함께 지운다. 묻지 않고, 화면이
  지우기 전에 '이전 판 N개도 함께 지웁니다'라고 알린다(옛 판만 남으면 대표 없이 목록에 다시 나타나기 때문).
- 연결된 것: 분류 기록(classification_events)은 file_id만 비우고 남긴다(M2 측정 기록, docs/data-model.md),
  본문(file_texts)·유사 파일 쌍·과제 연결(assignment_files)·프로젝트 산출물(project_files)·제출물 연결은 지운다,
  증빙 연결(profile_items.evidence_file_id)은 비운다, 산출물의 '넣은 자료' 목록은 이름만 남기고 파일 번호를 지운다.
  필기 연결(files.module_item_id)은 파일 행과 함께 사라진다.
- 실물은 여기서 지우지 않는다(domain은 저장소를 모른다). 지울 실물 키 목록을 돌려주고, API가 DB 저장 뒤 지운다.
  다른 행이 같은 키를 쓰면(내 PC 저장은 같은 내용을 한 실물로 둠) 그 키는 돌려주지 않는다.

쓰임 표시(11/19 검토 1번)
- 설정 '큰 파일' 목록은 수상 사진·증빙(origin=PROFILE_EVIDENCE)도 보인다. 지우면 수상 카드의 사진·증빙 연결이 빠지므로
  file_uses가 어디에 쓰이는지 알려 준다: 수상 사진(수상 이름), 증빙(항목 이름), 어디에도 붙지 않은 사진(사진 바꾸기로
  밀려난 옛 사진 등)은 '쓰지 않는 사진', 붙지 않은 증빙은 '연결 없는 증빙'. 내가 올린 자료는 쓰임 표시가 없다.

고아 실물(11/19 검토 2번)
- 배포 서버는 브라우저가 Blob에 먼저 올린 뒤 등록한다. 올리고 등록하지 않은 실물(탭 닫기, 등록 요청 끊김 등)은 files 행이
  없어 용량에도 안 잡히고 지울 길도 없다. unreferenced_keys는 저장소 목록에서 받은 키 가운데 어느 행도 쓰지 않는 키를 고른다.
  목록을 읽고 실물을 지우는 일은 API(app/api/files.py sweep_orphan_blobs)가 한다.
- 등록을 거절하며 실물을 지울 때도(11/20 재검토 6번) unreferenced_keys로 걸러, 이미 등록된 행이 쓰는 경로는 지우지 않는다.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app.domain.models import (
    Artifact,
    AssignmentFile,
    ClassificationEvent,
    File,
    FileOrigin,
    FileText,
    ProfileItem,
    ProjectFile,
    SimilarPair,
    SubmissionFile,
)

LECTURE_SKIP_EVENT = "lecture_material.skip"  # 다시 받지 않을 eClass 강의 자료(lecture_materials.py가 읽음)

__all__ = [
    "LECTURE_SKIP_EVENT",
    "ORPHAN_MIN_AGE",
    "PHOTO_TYPES",
    "DeleteResult",
    "FileUse",
    "MyFileError",
    "big_files",
    "check_room",
    "delete_my_file",
    "file_uses",
    "files_to_delete",
    "full_message",
    "mb_text",
    "storage_used",
    "unreferenced_keys",
]

MB = 1024 * 1024
PHOTO_TYPES = ("image/jpeg", "image/png", "image/webp")  # 수상 사진으로 받는 형식(app/api/portfolio.py _PHOTO_TYPES와 같음)
# 고아 실물은 올린 지 이만큼 지난 것만 지운다(올리고 등록하기 전인 실물을 지우지 않게). 11/20 재검토 4번: 하루 → 2시간(정한 값).
# 업로드 토큰이 15분만 유효하고(blob_store.CLIENT_TOKEN_SECONDS), 화면은 한 묶음(30개, 200MB까지)을 다 올린 뒤 등록하므로
# 느린 망에서도 묶음 하나가 이 안에 끝난다고 보았다(어림). 정리 작업 자체는 하루 1회라 고아는 길면 하루 남짓 남는다
ORPHAN_MIN_AGE = timedelta(hours=2)
DELETED_SOURCE_PREFIX = "deleted:"  # 산출물 '넣은 자료'에서 지운 파일의 key(화면 목록 key가 겹치지 않게 무작위 꼬리)


class MyFileError(Exception):
    """화면에 보일 한국어 메시지를 담는 오류."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


def mb_text(size: int) -> str:
    """바이트를 'N' MB 숫자로(소수 한 자리, .0은 뺌)."""
    value = round(size / MB, 1)
    return f"{value:.0f}" if value == int(value) else f"{value:.1f}"


def full_message(used: int, limit: int) -> str:
    return (
        f"저장 공간 {mb_text(limit)}MB 중 {mb_text(used)} MB를 쓰고 있어 이 파일을 올릴 수 없습니다. "
        "설정에서 안 쓰는 파일을 지워 주세요"
    )


def storage_used(session: Session, user_id: uuid.UUID) -> int:
    """내가 쓴 용량(바이트). 실물이 있는 내 파일 행의 size_bytes 합."""
    total = session.scalar(
        sa.select(sa.func.coalesce(sa.func.sum(File.size_bytes), 0)).where(
            File.user_id == user_id, File.storage_key.is_not(None)
        )
    )
    return int(total or 0)


def check_room(session: Session, user_id: uuid.UUID, incoming: int, limit: int) -> None:
    """incoming 바이트를 더 올리면 상한을 넘는지. 넘으면 MyFileError(413)."""
    used = storage_used(session, user_id)
    if used + max(0, incoming) > limit:
        raise MyFileError(full_message(used, limit), 413)


def big_files(session: Session, user_id: uuid.UUID, limit: int = 20) -> list[File]:
    """실물이 있는 내 파일을 크기순으로(같으면 최근 것 먼저)."""
    return list(
        session.scalars(
            sa.select(File)
            .where(File.user_id == user_id, File.storage_key.is_not(None))
            .order_by(sa.func.coalesce(File.size_bytes, 0).desc(), File.created_at.desc(), File.id)
            .limit(limit)
        ).all()
    )


@dataclass(frozen=True)
class FileUse:
    """파일이 어디에 쓰이는지. kind: award_photo(수상 사진) / evidence(증빙) / unused_photo / unused_evidence."""

    kind: str
    title: str | None = None  # award_photo·evidence일 때 수상·항목 이름


def file_uses(session: Session, files: Iterable[File]) -> dict[uuid.UUID, list[FileUse]]:
    """수상 사진·증빙 파일(PROFILE_EVIDENCE)의 쓰임. 내가 올린 자료 등 다른 파일은 빈 목록."""
    profile_files = [f for f in files if f.origin == FileOrigin.PROFILE_EVIDENCE]
    out: dict[uuid.UUID, list[FileUse]] = {f.id: [] for f in files}
    if not profile_files:
        return out
    ids = [f.id for f in profile_files]
    items = session.scalars(
        sa.select(ProfileItem)
        .where(sa.or_(ProfileItem.photo_file_id.in_(ids), ProfileItem.evidence_file_id.in_(ids)))
        .order_by(ProfileItem.title, ProfileItem.id)
    ).all()
    for item in items:
        if item.photo_file_id in out:
            out[item.photo_file_id].append(FileUse("award_photo", item.title))
        if item.evidence_file_id in out:
            out[item.evidence_file_id].append(FileUse("evidence", item.title))
    for f in profile_files:
        if not out[f.id]:
            out[f.id].append(FileUse("unused_photo" if f.content_type in PHOTO_TYPES else "unused_evidence"))
    return out


def unreferenced_keys(session: Session, keys: Iterable[str]) -> list[str]:
    """keys 가운데 어느 files 행도 storage_key로 쓰지 않는 것(누구의 행이든). 넣은 순서를 지킨다."""
    wanted = list(dict.fromkeys(k for k in keys if k))
    used: set[str] = set()
    for start in range(0, len(wanted), 500):
        chunk = wanted[start:start + 500]
        used.update(session.scalars(sa.select(File.storage_key).where(File.storage_key.in_(chunk))).all())
    return [k for k in wanted if k not in used]


def files_to_delete(session: Session, file: File) -> list[File]:
    """이 파일을 지우면 함께 지워지는 파일(자기 자신 먼저, 그다음 옛 판). 옛 판의 옛 판까지 따라간다."""
    out = [file]
    seen = {file.id}
    frontier = [file.id]
    while frontier:
        rows = session.scalars(
            sa.select(File).where(File.superseded_by_id.in_(frontier), File.user_id == file.user_id).order_by(File.created_at)
        ).all()
        frontier = []
        for row in rows:
            if row.id not in seen:
                seen.add(row.id)
                out.append(row)
                frontier.append(row.id)
    return out


@dataclass
class DeleteResult:
    deleted_ids: list[uuid.UUID]
    freed_bytes: int
    old_versions: int  # 함께 지운 옛 판 수
    storage_keys: list[str] = field(default_factory=list)  # 이제 아무 행도 쓰지 않아 지워야 할 실물 키


def _cut_artifact_sources(session: Session, user_id: uuid.UUID, ids: set[uuid.UUID]) -> None:
    """산출물 content의 sources·note_sources에서 지운 파일을 가리키는 key를 끊는다(이름은 남김)."""
    keys = {f"file:{i}" for i in ids}
    for artifact in session.scalars(sa.select(Artifact).where(Artifact.user_id == user_id)).all():
        content: dict[str, Any] = artifact.content or {}
        changed = False
        for name in ("sources", "note_sources"):
            items = content.get(name)
            if not isinstance(items, list):
                continue
            for item in items:
                if isinstance(item, dict) and item.get("key") in keys:
                    item["key"] = f"{DELETED_SOURCE_PREFIX}{uuid.uuid4().hex}"
                    item["deleted"] = True
                    changed = True
        if changed:
            artifact.content = dict(content)
            flag_modified(artifact, "content")


def delete_my_file(session: Session, user_id: uuid.UUID, file: File) -> DeleteResult:
    """내 파일 하나(와 그 옛 판)를 지운다. commit은 호출하는 쪽이 한다."""
    if file.user_id != user_id:
        raise MyFileError("파일이 없습니다", 404)
    if file.origin == FileOrigin.LMS_SUBMISSION:
        raise MyFileError("eClass 제출 파일은 지울 수 없습니다. 내가 올린 파일만 지울 수 있습니다")
    targets = files_to_delete(session, file)
    ids = [f.id for f in targets]
    id_set = set(ids)
    freed = sum(int(f.size_bytes or 0) for f in targets if f.storage_key is not None)
    keys = {f.storage_key for f in targets if f.storage_key}

    # 분류 기록은 남기고 파일 연결만 비운다(파일을 지워도 M2 측정 기록은 남김)
    session.execute(sa.update(ClassificationEvent).where(ClassificationEvent.file_id.in_(ids)).values(file_id=None))
    session.execute(sa.update(ProfileItem).where(ProfileItem.evidence_file_id.in_(ids)).values(evidence_file_id=None))
    # 지울 파일 밖에서 이 파일들을 대표로 가리키는 행은 없어야 하지만(옛 판은 위에서 모두 모음), 남으면 풀어 둔다
    session.execute(
        sa.update(File).where(File.superseded_by_id.in_(ids), File.id.not_in(ids)).values(superseded_by_id=None)
    )
    session.execute(sa.delete(SimilarPair).where(sa.or_(SimilarPair.file_a_id.in_(ids), SimilarPair.file_b_id.in_(ids))))
    session.execute(sa.delete(FileText).where(FileText.file_id.in_(ids)))
    session.execute(sa.delete(AssignmentFile).where(AssignmentFile.file_id.in_(ids)))
    session.execute(sa.delete(ProjectFile).where(ProjectFile.file_id.in_(ids)))
    session.execute(sa.delete(SubmissionFile).where(SubmissionFile.file_id.in_(ids)))
    _cut_artifact_sources(session, user_id, id_set)
    # 12/6 eClass 강의 자료를 지우면 다음 동기화에서 다시 받지 않게 남긴다(services/lecture_materials.py)
    from app.domain.services.metrics import log_event

    for target in targets:
        if target.origin == FileOrigin.LMS_MATERIAL and target.external_id:
            log_event(session, LECTURE_SKIP_EVENT, user_id=user_id, props={"key": target.external_id, "reason": "deleted"})
    # 옛 판이 대표를 가리키는 외래키 때문에 옛 판부터 지운다(뒤에서부터)
    for target in reversed(targets):
        target.superseded_by_id = None
    session.flush()
    for target in reversed(targets):
        session.delete(target)
    session.flush()

    still_used = set(
        session.scalars(sa.select(File.storage_key).where(File.storage_key.in_(keys))).all()
    ) if keys else set()
    return DeleteResult(
        deleted_ids=ids,
        freed_bytes=freed,
        old_versions=len(targets) - 1,
        storage_keys=sorted(k for k in keys if k not in still_used),
    )
