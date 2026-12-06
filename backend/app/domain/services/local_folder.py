"""로컬 폴더 수집 중간안(멘토 제안, 11/16 채택): 사용자가 고른 폴더의 파일을 '후보'로만 보여 준다.

11/16 최재원 결정
- 승인 전에 서버로 보내는 것: 파일 이름·폴더 경로·크기·수정 시각·파일 지문(SHA-256)·본문 앞부분(브라우저가 뽑음).
  여기서는 분류만 하고 아무것도 저장하지 않는다(파일·본문·이름 모두). 사용자가 승인한 파일만 기존 올리기 경로로 올라간다.
- 같은 내용(지문이 같음)이 이미 다모아에 있으면 '이미 있음', 이름은 같은데 내용이 다르면 '새 판'으로 표시.

화면은 두 번 나눠 묻는다(11/16 검토: 이미 있는 파일·전에 넘긴 파일의 본문까지 매번 보내지 않게). 먼저 본문 없이 전체를 보내
'이미 있음'을 가리고, 그다음 새로 넣을 후보만 본문을 붙여 다시 보낸다. 분류는 올리기와 같은 분류기(classify_batch)로,
한 요청의 파일을 한 묶음으로 본다(화면이 같은 폴더 파일을 같은 요청에 모아 보냄).
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.domain.classify import BatchFile, Suggestion, classify_batch, load_candidates, load_prior_files
from app.domain.models import File, FileOrigin, User, utcnow
from app.domain.services.uploads import _file_date, clean_filename, folder_of

MAX_PREVIEW_ITEMS = 50  # 한 요청에 보낼 수 있는 파일 수(배포 서버 요청 크기 4.5MB 안에 들게)
MAX_PREVIEW_CHARS = 20_000  # 본문은 앞에서 이만큼만 쓴다(11/16 실측: 분류 정확도가 전체 본문과 같음, docs/local-folder.md)
# '이미 있음'·'새 판'을 견줄 내 파일: 직접 올린 자료(과목 자료). 포트폴리오 증빙·프로젝트 파일은 과목 자료가 아니라 빼고,
# eClass 제출물은 지문이 없어(메타데이터만) 이름이 같아도 내용이 다른지 알 수 없다(11/16 검토)
_COMPARABLE = (FileOrigin.USER_UPLOAD, FileOrigin.LMS_MATERIAL)  # 12/6 eClass에서 받은 강의 자료도 '이미 있음'
_SHA = re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True)
class PreviewItem:
    key: str  # 화면이 붙인 번호(응답을 맞춰 보는 데만 씀)
    filename: str
    path: str | None  # 고른 폴더 기준 상대 경로("과목/3주차/a.pdf")
    size: int
    modified_at: datetime | None
    sha256: str
    text: str


@dataclass(frozen=True)
class PreviewResult:
    key: str
    status: Literal["same", "version", "new"]
    existing: File | None  # same: 같은 내용의 파일(옛 판이면 지금 판), version: 같은 이름의 파일
    suggestion: Suggestion | None  # same이면 없음(올릴 일이 없으므로)


def check_sha(value: str) -> str:
    value = (value or "").strip().lower()
    if not _SHA.match(value):
        raise ValueError("파일 지문(SHA-256) 꼴이 아닙니다")
    return value


def _current(session: Session, file: File) -> File:
    """버전으로 묶이거나 덮어써진 옛 판이면 지금 판(superseded_by_id를 따라감)."""
    seen = {file.id}
    while file.superseded_by_id is not None:
        nxt = session.get(File, file.superseded_by_id)
        if nxt is None or nxt.id in seen:
            break
        seen.add(nxt.id)
        file = nxt
    return file


def preview(session: Session, user: User, items: Sequence[PreviewItem], now: datetime | None = None) -> list[PreviewResult]:
    """후보 계산. DB에 쓰지 않는다(읽기만)."""
    if len(items) > MAX_PREVIEW_ITEMS:
        raise ValueError(f"한 번에 {MAX_PREVIEW_ITEMS}개까지 볼 수 있습니다")
    now = now or utcnow()
    shas = {check_sha(i.sha256) for i in items}
    same: dict[str, File] = {}
    if shas:
        # 옛 판(정리함에서 합치거나 덮어쓴 것)도 '이미 있음'이다. 다시 후보로 올리지 않는다(11/16 검토)
        rows = session.scalars(
            sa.select(File)
            .where(File.user_id == user.id, File.sha256.in_(shas), File.origin.in_(_COMPARABLE))
            .order_by(File.superseded_by_id.is_not(None), File.created_at)
        ).all()
        for f in rows:
            same.setdefault(f.sha256 or "", _current(session, f))

    # 같은 이름(대소문자 무시)의 내 파일. 이름 비교는 파이썬에서 해 DB마다 다른 lower() 차이를 피한다
    by_name: dict[str, File] = {}
    for f in session.scalars(
        sa.select(File)
        .where(File.user_id == user.id, File.superseded_by_id.is_(None), File.origin.in_(_COMPARABLE),
               File.sha256.is_not(None))
        .order_by(File.created_at.desc())
    ).all():
        by_name.setdefault(f.filename.casefold(), f)

    # 한 요청의 파일을 한 묶음으로 분류한다(이미 있는 파일도 넣지만, 화면은 두 번째 요청에 이미 있는 파일을 보내지 않으므로
    # 그때는 근거가 되지 않는다). 결과는 새 파일 것만 쓴다
    candidates, tfidf = load_candidates(session, user.id, now)
    batch = [
        BatchFile(clean_filename(i.filename), (i.text or "")[:MAX_PREVIEW_CHARS], _file_date(i.modified_at, now),
                  folder_of(i.path), max(0, i.size))
        for i in items
    ]
    # 올리기와 같은 근거: 이미 과목에 넣어 둔 내 파일 중 수정 시각이 가깝거나 이름 꼴이 같은 것(11/19).
    # 고른 폴더에서 '이미 있음'으로 나온 파일도 다모아에 있는 파일이라 여기서 근거가 된다(폴더 경로는 저장하지 않으므로 시각·이름으로)
    prior = load_prior_files(session, user.id, batch)
    suggestions = classify_batch(batch, candidates, tfidf, prior) if items else []

    out: list[PreviewResult] = []
    for i, s in zip(items, suggestions, strict=True):
        hit = same.get(i.sha256.lower())
        if hit is not None:
            out.append(PreviewResult(i.key, "same", hit, None))
            continue
        older = by_name.get(clean_filename(i.filename).casefold())
        out.append(PreviewResult(i.key, "version" if older is not None else "new", older, s))
    return out


MAX_MILLIS = 4_102_444_800_000  # 2100-01-01. 이보다 크거나 음수면 수정 시각을 모르는 것으로 본다


def millis(value: int | None) -> datetime | None:
    if not value or value < 0 or value > MAX_MILLIS:
        return None
    try:
        return datetime.fromtimestamp(value / 1000, tz=UTC)
    except (ValueError, OverflowError, OSError):
        return None


def course_ids(results: Sequence[PreviewResult]) -> set[uuid.UUID]:
    return {r.existing.course_id for r in results if r.existing is not None and r.existing.course_id is not None}
