"""유사 파일 정리함(11/16, 인수인계 9절 중복·버전 처리).

- 올릴 때 묻지 않고 전부 저장한다(uploads.store_uploads). 저장 뒤 find_new_pairs가 새 파일을 내 다른 파일과
  비교해 유사한 쌍을 similar_pairs에 쌓는다. 예전에 올린 파일은 처음 정리함을 열 때 한 번에 훑는다.
- 사용자는 정리함에서 쌍마다 고른다.
  - 덮어쓰기: 고른 쪽만 남고, 다른 쪽은 백업본(목록에서 빠짐, 백업함에서 되살림)
  - 둘 다 남기기: 이름을 바꿀 수 있고, 둘 다 그대로
  - 합치기(11/16 최재원 결정: 버전으로 묶기): 고른 쪽이 대표(최신)로 남고 다른 쪽은 그 파일의 이전 버전
  - 비슷하지 않음(11/19, 팀원 피드백 4-1): 잘못 묶인 쌍. 파일은 그대로 두고 쌍만 빠지며 다시 제안하지 않는다.
    '다시 정리함에'(reopen)로 되돌린다. 이 표시를 모아 판별 기준의 오탐률을 잰다(similar_quality)
- 옛 판(11/19, 팀원 피드백 4-3): 버전으로 묶은 판과 덮어쓰기로 밀려난 백업본을 모두 대표 파일 아래 '옛 판'으로
  보여 준다(versions_of, old_versions_in_course). 백업함 탭은 그대로 둔다(결정 12 기본값).
- 판단 창 한 줄(11/19, 팀원 피드백 4-2·결정 5): 올리기 응답에 그 파일로 새로 생긴 쌍을 싣는다(find_new_pairs_safely가
  돌려준 새 쌍 → hints_for). 판단 창 카드는 고르지 않아도 되는 '비슷한 파일 있음' 한 줄만 보인다. 올리기는 여전히 묻지 않는다.
- 아무것도 지우지 않는다(9절 "삭제하지 않고 백업본으로 둠"). 실물·본문·분류 기록이 그대로 남는다.
- 대상은 내가 올린 파일(USER_UPLOAD)뿐. eClass 제출물은 실물이 없고 지울·바꿀 수 있는 것이 아니다.
"""

from __future__ import annotations

import difflib
import logging
import uuid
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session, aliased

from app.domain.models import (
    File,
    FileOrigin,
    FileText,
    SimilarKind,
    SimilarPair,
    SimilarResolution,
    SimilarStatus,
    SupersedeKind,
    utcnow,
)
from app.domain.services.metric_scope import in_scope
from app.domain.similar.detect import Candidate, compare, name_key, sketch

logger = logging.getLogger(__name__)

# 목록·과목 화면·분류 프로필 등에서 쓰는 조건: 백업본·이전 버전이 아닌 파일
VISIBLE = File.superseded_by_id.is_(None)


def _key(a: uuid.UUID, b: uuid.UUID) -> tuple[uuid.UUID, uuid.UUID]:
    return (a, b) if str(a) < str(b) else (b, a)


def _uploads(user_id: uuid.UUID) -> sa.ColumnElement[bool]:
    return sa.and_(File.user_id == user_id, File.origin == FileOrigin.USER_UPLOAD)


def _pending_ids(session: Session, user_id: uuid.UUID) -> list[uuid.UUID]:
    """아직 비교하지 않은 내 파일(스케치를 안 만든 파일)."""
    return list(
        session.scalars(
            sa.select(File.id)
            .join(FileText, FileText.file_id == File.id)
            .where(_uploads(user_id), FileText.sketch.is_(None))
            .order_by(File.created_at)
        ).all()
    )


@dataclass(frozen=True)
class NewPair:
    """이번에 새로 만든 쌍(commit 뒤에도 쓸 수 있게 값만 담는다)."""

    id: uuid.UUID
    file_a_id: uuid.UUID
    file_b_id: uuid.UUID
    kind: str  # same / similar / name
    score: float


@dataclass(frozen=True)
class PairHint:
    """올리기 응답의 '비슷한 파일 있음' 한 줄(11/19, 결정 5). 올린 파일 쪽에서 본 상대 파일."""

    pair_id: uuid.UUID
    file_id: uuid.UUID  # 상대 파일
    filename: str
    kind: str  # same 같은 내용 / similar 판만 다름 / name 이름이 같음
    score: float


def find_new_pairs(session: Session, user_id: uuid.UUID) -> list[NewPair]:
    """아직 비교하지 않은 파일마다 스케치를 만들고, 보이는 내 파일과 비교해 새 쌍을 쌓는다. 새 쌍을 돌려준다(11/19부터,
    전에는 새 쌍 수). 올리기 응답이 판단 창에 '비슷한 파일 있음'을 싣는 데 쓴다.

    commit은 하지 않는다(부른 쪽이 한다). 같은 쌍은 한 번만 만든다(이미 처리한 쌍도 다시 만들지 않는다).
    11/16 검토에서 고친 것:
    - 빈 파일(0바이트)은 비교하지 않는다(서로 모두 '내용이 똑같음'이 됨).
    - 내용이 똑같은 파일 여럿은 가장 먼저 올린 하나와만 짝짓는다(n개면 n(n-1)/2쌍 대신 n-1쌍).
    - 본문 없는 파일의 '이름이 같음'은 그 이름이 보이는 파일 중 딱 둘일 때만(image001.png처럼 흔한 이름이
      폴더마다 있으면 정리함이 넘친다).
    """
    pending = _pending_ids(session, user_id)
    if not pending:
        return []
    pending_set = set(pending)
    for text_row in session.scalars(sa.select(FileText).where(FileText.file_id.in_(pending))).all():
        text_row.sketch = sketch(text_row.text) or []
    session.flush()

    rows = session.execute(
        sa.select(File.id, File.filename, File.sha256, FileText.sketch, FileText.char_count)
        .outerjoin(FileText, FileText.file_id == File.id)
        .where(_uploads(user_id), VISIBLE, sa.or_(File.size_bytes.is_(None), File.size_bytes > 0))
        .order_by(File.created_at, File.id)
    ).all()
    candidates = [(row[0], Candidate(row[1], row[2], row[3] or None, bool(row[4]))) for row in rows]
    first_by_sha: dict[str, uuid.UUID] = {}
    for file_id, cand in candidates:
        if cand.sha256:
            first_by_sha.setdefault(cand.sha256, file_id)
    textless_names = Counter(name_key(c.filename) for _, c in candidates if not c.has_text)
    seen = {
        _key(a, b)
        for a, b in session.execute(
            sa.select(SimilarPair.file_a_id, SimilarPair.file_b_id).where(SimilarPair.user_id == user_id)
        ).all()
    }
    added: list[SimilarPair] = []
    done: set[uuid.UUID] = set()
    for file_id, cand in candidates:
        if file_id not in pending_set:
            continue
        for other_id, other in candidates:
            if other_id == file_id or other_id in done:
                continue
            key = _key(file_id, other_id)
            if key in seen:
                continue
            result = compare(cand, other)
            if result is None:
                continue
            kind, score = result
            if kind == "same" and first_by_sha.get(cand.sha256 or "") not in (file_id, other_id):
                continue
            if kind == "name" and textless_names[name_key(cand.filename)] > 2:
                continue
            pair = SimilarPair(user_id=user_id, file_a_id=key[0], file_b_id=key[1], kind=SimilarKind(kind), score=round(score, 3))
            session.add(pair)
            seen.add(key)
            added.append(pair)
        done.add(file_id)
    session.flush()
    return [NewPair(p.id, p.file_a_id, p.file_b_id, str(p.kind), p.score) for p in added]


def _mark_for_recheck(session: Session, file_id: uuid.UUID) -> None:
    """다음 find_new_pairs에서 이 파일을 보이는 모든 파일과 다시 비교하게 한다(이미 있는 쌍은 다시 안 만듦)."""
    session.execute(sa.update(FileText).where(FileText.file_id == file_id).values(sketch=sa.null()))


def find_new_pairs_safely(session: Session, user_id: uuid.UUID) -> list[NewPair]:
    """올리기 뒤에 부른다. 유사 파일 찾기가 실패해도 올리기는 성공으로 둔다(다음에 정리함을 열 때 다시 훑음).

    새 쌍을 돌려준다. 실패하면 빈 목록(판단 창에 한 줄이 안 뜰 뿐, 쌍은 정리함을 열 때 생긴다).
    """
    try:
        pairs = find_new_pairs(session, user_id)
        session.commit()
        return pairs
    except Exception:
        logger.exception("유사 파일 찾기 실패(올리기는 저장됨)")
        session.rollback()
        return []


# 같은 점수면 같은 내용 → 판만 다름 → 이름이 같음 순으로 앞에 둔다
_KIND_ORDER = {str(SimilarKind.SAME): 0, str(SimilarKind.SIMILAR): 1, str(SimilarKind.NAME): 2}


def hints_for(
    session: Session, pairs: Sequence[NewPair], file_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, list[PairHint]]:
    """새 쌍을 file_ids의 파일마다 상대 파일 목록으로 바꾼다(점수 높은 순). 쌍이 없는 파일은 넣지 않는다.

    같은 묶음에서 함께 올린 두 파일이 쌍이면 두 파일 모두에 서로가 들어간다.
    """
    wanted = set(file_ids)
    by_file: dict[uuid.UUID, list[tuple[NewPair, uuid.UUID]]] = {}
    for pair in pairs:
        for mine, other in ((pair.file_a_id, pair.file_b_id), (pair.file_b_id, pair.file_a_id)):
            if mine in wanted:
                by_file.setdefault(mine, []).append((pair, other))
    if not by_file:
        return {}
    others = {o for items in by_file.values() for _, o in items}
    names = dict(session.execute(sa.select(File.id, File.filename).where(File.id.in_(others))).all())
    out: dict[uuid.UUID, list[PairHint]] = {}
    for mine, items in by_file.items():
        hints = [PairHint(p.id, other, names.get(other, ""), p.kind, p.score) for p, other in items]
        hints.sort(key=lambda h: (-h.score, _KIND_ORDER.get(h.kind, 9), h.filename))
        out[mine] = hints
    return out


def open_pairs(session: Session, user_id: uuid.UUID) -> list[SimilarPair]:
    """정리함에 보일 쌍: 아직 처리하지 않았고, 두 파일 모두 백업본·이전 버전이 아닌 것."""
    file_a = aliased(File)
    file_b = aliased(File)
    return list(
        session.scalars(
            sa.select(SimilarPair)
            .join(file_a, file_a.id == SimilarPair.file_a_id)
            .join(file_b, file_b.id == SimilarPair.file_b_id)
            .where(
                SimilarPair.user_id == user_id,
                SimilarPair.status == SimilarStatus.OPEN,
                file_a.superseded_by_id.is_(None),
                file_b.superseded_by_id.is_(None),
            )
            .order_by(SimilarPair.score.desc(), SimilarPair.created_at)
        ).all()
    )


class ResolveError(ValueError):
    pass


def _supersede(session: Session, loser: File, keeper: File, kind: SupersedeKind) -> None:
    # 진 쪽에 매달려 있던 이전 버전·백업본은 남는 쪽으로 옮긴다(안 옮기면 목록에서 찾을 길이 없어진다)
    session.execute(sa.update(File).where(File.superseded_by_id == loser.id).values(superseded_by_id=keeper.id))
    loser.superseded_by_id = keeper.id
    loser.supersede_kind = kind
    loser.superseded_at = utcnow()
    # 진 쪽과 짝이던 다른 파일이 이제 남는 쪽과 짝이 될 수 있다(예: 같은 파일 3개 중 대표가 바뀜)
    _mark_for_recheck(session, keeper.id)


def _lock_fresh(session: Session, pair_id: uuid.UUID) -> tuple[SimilarPair, File, File]:
    """쌍과 두 파일을 잠그고 DB의 최신 값으로 다시 읽는다(PostgreSQL FOR UPDATE, SQLite는 잠금 없음).

    11/16 검토에서 찾음: 같은 파일을 품은 두 쌍을 거의 동시에 처리하면(x1-x2를 x2로, x2-x3을 x3으로 묶기)
    둘 다 '아직 보임'을 확인한 뒤 써서 x1 → x2 → x3 사슬이 생겼고, x1은 어느 화면에서도 찾을 수 없었다.
    잠근 뒤 다시 확인하면 늦게 온 쪽은 앞의 결과를 보고 거절된다. 파일은 id 순으로 잠가 교착을 피한다.
    """
    pair = session.scalars(
        sa.select(SimilarPair).where(SimilarPair.id == pair_id).with_for_update().execution_options(populate_existing=True)
    ).one()
    files = {
        f.id: f
        for f in session.scalars(
            sa.select(File)
            .where(File.id.in_([pair.file_a_id, pair.file_b_id]))
            .order_by(File.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).all()
    }
    return pair, files[pair.file_a_id], files[pair.file_b_id]


def resolve(
    session: Session,
    user_id: uuid.UUID,
    pair: SimilarPair,
    action: SimilarResolution,
    keep: str | None = None,
    names: dict[str, str] | None = None,
) -> None:
    """쌍 하나를 처리하고 commit한다. keep: 덮어쓰기·합치기에서 남길 쪽("a" 또는 "b")."""
    if pair.user_id != user_id:
        raise ResolveError("처리할 수 없는 항목입니다")
    try:
        pair, a, b = _lock_fresh(session, pair.id)
        if pair.status != SimilarStatus.OPEN:
            raise ResolveError("이미 정리한 파일입니다")
        if a.superseded_by_id is not None or b.superseded_by_id is not None:
            raise ResolveError("한쪽이 이미 백업본이나 이전 버전이 됐습니다. 정리함을 새로 고쳐 주세요")
        if action in (SimilarResolution.OVERWRITE, SimilarResolution.MERGE):
            if keep not in ("a", "b"):
                raise ResolveError("남길 파일을 골라 주세요")
            keeper, loser = (a, b) if keep == "a" else (b, a)
            kind = SupersedeKind.BACKUP if action == SimilarResolution.OVERWRITE else SupersedeKind.VERSION
            _supersede(session, loser, keeper, kind)
        elif action == SimilarResolution.NOT_SIMILAR:
            pass  # 파일은 건드리지 않는다. 쌍이 처리됨으로 남아 find_new_pairs가 같은 쌍을 다시 만들지 않는다
        elif action == SimilarResolution.KEEP_BOTH:
            from app.domain.services.uploads import clean_filename

            for side, file in (("a", a), ("b", b)):
                new_name = (names or {}).get(side)
                if new_name is not None and new_name.strip():
                    file.filename = clean_filename(new_name)
        else:  # pragma: no cover - enum이 막음
            raise ResolveError("알 수 없는 처리입니다")
        pair.status = SimilarStatus.RESOLVED
        pair.resolution = action
        pair.resolved_at = utcnow()
        find_new_pairs(session, user_id)  # 남는 쪽을 다시 비교(_supersede가 표시해 둠)
        session.commit()
    except BaseException:
        session.rollback()  # 잠금을 바로 푼다
        raise


def dismissed_pairs(session: Session, user_id: uuid.UUID) -> list[SimilarPair]:
    """'비슷하지 않음'으로 처리한 쌍(최근 처리순). 두 파일 모두 보이는 쌍만(한쪽이 숨으면 되돌려도 정리함에 안 보임)."""
    file_a = aliased(File)
    file_b = aliased(File)
    return list(
        session.scalars(
            sa.select(SimilarPair)
            .join(file_a, file_a.id == SimilarPair.file_a_id)
            .join(file_b, file_b.id == SimilarPair.file_b_id)
            .where(
                SimilarPair.user_id == user_id,
                SimilarPair.status == SimilarStatus.RESOLVED,
                SimilarPair.resolution == SimilarResolution.NOT_SIMILAR,
                file_a.superseded_by_id.is_(None),
                file_b.superseded_by_id.is_(None),
            )
            .order_by(SimilarPair.resolved_at.desc())
        ).all()
    )


def reopen(session: Session, user_id: uuid.UUID, pair: SimilarPair) -> None:
    """'비슷하지 않음'을 되돌려 쌍을 다시 정리함에 올리고 commit한다.

    다른 처리(덮어쓰기·합치기·둘 다 남기기)는 여기서 되돌리지 않는다. 덮어쓰기·합치기는 파일 되살리기로 되돌린다.
    """
    if pair.user_id != user_id:
        raise ResolveError("처리할 수 없는 항목입니다")
    try:
        pair, _a, _b = _lock_fresh(session, pair.id)
        if pair.status != SimilarStatus.RESOLVED or pair.resolution != SimilarResolution.NOT_SIMILAR:
            raise ResolveError("'비슷하지 않음'으로 처리한 쌍만 다시 정리함에 올릴 수 있습니다")
        pair.status = SimilarStatus.OPEN
        pair.resolution = None
        pair.resolved_at = None
        session.commit()
    except BaseException:
        session.rollback()
        raise


def restore(session: Session, user_id: uuid.UUID, file: File) -> None:
    """백업본·이전 버전을 다시 목록에 보이게 한다.

    처리한 쌍은 다시 만들지 않는다. 처리하지 않은 채 숨어 있던 쌍은 다시 보인다. 숨어 있는 동안 올린 파일과는
    비교한 적이 없으므로 다시 비교하게 한다(11/16 검토에서 찾음).
    """
    if file.user_id != user_id:
        raise ResolveError("다른 사용자의 파일입니다")
    if file.superseded_by_id is None:
        raise ResolveError("이미 목록에 있는 파일입니다")
    file.superseded_by_id = None
    file.supersede_kind = None
    file.superseded_at = None
    _mark_for_recheck(session, file.id)
    find_new_pairs(session, user_id)
    session.commit()


def versions_of(session: Session, file: File) -> list[File]:
    """이 파일 아래의 옛 판(최신순). 버전으로 묶은 판(version)과 덮어쓰기로 밀려난 백업본(backup)을 모두 담는다.

    11/19(팀원 피드백 4-3) 전에는 묶은 판만 돌려주었다. 종류는 각 파일의 supersede_kind로 가른다.
    """
    return list(
        session.scalars(
            sa.select(File)
            .where(File.superseded_by_id == file.id)
            .order_by(sa.func.coalesce(File.modified_at, File.created_at).desc(), File.id)
        ).all()
    )


def version_counts(session: Session, file_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, int]:
    """파일마다 옛 판 수(묶은 판 + 덮어쓴 판, versions_of와 같은 기준)."""
    ids = list(file_ids)
    if not ids:
        return {}
    return dict(
        session.execute(
            sa.select(File.superseded_by_id, sa.func.count())
            .where(File.superseded_by_id.in_(ids))
            .group_by(File.superseded_by_id)
        ).all()
    )


def old_versions_in_course(session: Session, user_id: uuid.UUID, course_id: uuid.UUID) -> list[tuple[File, File]]:
    """과목 화면 '내 자료' 맨 아래 옛 판 칸: [(옛 판, 대표 파일)], 숨은 시각 최신순.

    대표 파일이 이 과목에 있거나, 옛 판 자신이 이 과목에 넣어져 있던 것. 대표가 다른 과목으로 옮겨졌어도
    옛 판이 원래 이 과목 자료였으면 여기서 찾을 수 있다.
    """
    keeper = aliased(File)
    rows = session.execute(
        sa.select(File, keeper)
        .join(keeper, keeper.id == File.superseded_by_id)
        .where(
            File.user_id == user_id,
            File.superseded_by_id.is_not(None),
            sa.or_(keeper.course_id == course_id, File.course_id == course_id),
        )
        .order_by(File.superseded_at.desc(), File.id)
    ).all()
    return [(old, kept) for old, kept in rows]


def backups(session: Session, user_id: uuid.UUID) -> list[File]:
    return list(
        session.scalars(
            sa.select(File)
            .where(_uploads(user_id), File.supersede_kind == SupersedeKind.BACKUP, File.superseded_by_id.is_not(None))
            .order_by(File.superseded_at.desc())
        ).all()
    )


# ---------------------------------------------------------------------------
# 좌우 비교(git diff처럼). 본문은 이미 뽑아 둔 file_texts를 쓴다
# ---------------------------------------------------------------------------

MAX_DIFF_LINES = 4000  # 한쪽에서 비교할 줄 수 상한(긴 강의 자료도 앞부분이면 판을 가르기에 충분)
CONTEXT_LINES = 2  # 바뀐 곳 앞뒤로 보여 줄 같은 줄 수


@dataclass(frozen=True)
class DiffRow:
    kind: str  # same / changed / left / right / skip
    left: str | None
    right: str | None
    skipped: int = 0  # kind=skip: 접어 둔 같은 줄 수


def _lines(text: str | None) -> list[str]:
    lines = [line.rstrip() for line in (text or "").splitlines()]
    return [line for line in lines if line.strip()][:MAX_DIFF_LINES]


def side_by_side(left_text: str | None, right_text: str | None) -> tuple[list[DiffRow], float]:
    """(줄 단위 좌우 비교, 같은 줄 비율). 같은 줄이 길게 이어지면 앞뒤 CONTEXT_LINES줄만 남기고 접는다."""
    left, right = _lines(left_text), _lines(right_text)
    matcher = difflib.SequenceMatcher(a=left, b=right, autojunk=False)
    rows: list[DiffRow] = []
    opcodes = matcher.get_opcodes()
    for index, (tag, i1, i2, j1, j2) in enumerate(opcodes):
        if tag == "equal":
            block = [DiffRow("same", left[i], right[j]) for i, j in zip(range(i1, i2), range(j1, j2), strict=True)]
            if len(block) > 2 * CONTEXT_LINES + 1:
                # 맨 앞 덩어리는 뒤쪽 문맥만, 맨 끝 덩어리는 앞쪽 문맥만 남긴다
                head = block[:CONTEXT_LINES] if index > 0 else []
                tail = block[-CONTEXT_LINES:] if index < len(opcodes) - 1 else []
                hidden = len(block) - len(head) - len(tail)
                rows.extend([*head, DiffRow("skip", None, None, hidden), *tail])
            else:
                rows.extend(block)
        elif tag == "replace":
            span = max(i2 - i1, j2 - j1)
            for k in range(span):
                lt = left[i1 + k] if i1 + k < i2 else None
                rt = right[j1 + k] if j1 + k < j2 else None
                rows.append(DiffRow("changed" if lt is not None and rt is not None else ("left" if lt is not None else "right"), lt, rt))
        elif tag == "delete":
            rows.extend(DiffRow("left", left[i], None) for i in range(i1, i2))
        elif tag == "insert":
            rows.extend(DiffRow("right", None, right[j]) for j in range(j1, j2))
    same =sum(1 for r in rows if r.kind == "same") + sum(r.skipped for r in rows)
    total = max(len(left), len(right)) or 1
    return rows, same / total


def texts_for(session: Session, file_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, FileText]:
    return {t.file_id: t for t in session.scalars(sa.select(FileText).where(FileText.file_id.in_(file_ids))).all()}


# ---------------------------------------------------------------------------
# 판별 품질(11/19, 팀원 피드백 4-1). 사람이 처리한 쌍으로 판별 기준을 검증한다
# ---------------------------------------------------------------------------

# 겹침 점수 구간(아래 끝 포함, 위 끝 미포함, 마지막 구간만 1.0 포함). 판별 기준 0.25(이름 조건)·0.45 주변을 가른다
SCORE_BANDS: tuple[tuple[float, float], ...] = ((0.25, 0.4), (0.4, 0.6), (0.6, 1.0))


def _band_label(low: float, high: float) -> str:
    return f"{low:g}~{high:g}" if high < 1.0 else f"{low:g} 이상"


def _rate(part: int, whole: int) -> float | None:
    return round(part / whole, 3) if whole else None


def similar_quality(session: Session, *, since: datetime, until: datetime | None = None,
                    scope: str | None = None) -> dict[str, Any]:
    """since 이후(until이 있으면 그 전까지) 사람이 처리한 쌍으로 본 유사 파일 판별 품질(모든 사용자 합계, 사람별 목록 없음).

    scope(11/20 6번 묶음, app/domain/services/metric_scope.py)가 있으면 그 범위 사용자의 쌍만(처리한 쌍과 open 모두).

    '비슷하지 않음'으로 처리한 비율을 오탐률로 본다(정리할 필요가 없는 쌍을 정리함에 올렸다는 뜻).
    아직 열려 있는 쌍은 판단이 없어 오탐률에 넣지 않고 open으로만 센다. 관리자 지표 화면은 /api/metrics/quality.

    처리한 쌍(resolved)은 지금 상태가 '처리함'이고 resolved_at이 기간 안인 쌍이다. '다시 정리함에'(reopen)로 되돌린
    쌍은 처리 기록이 지워지므로(resolved_at 없음) 처리한 쌍에서 빠지고 open에 들어간다. 되돌린 뒤 다시 처리하면
    그 시각으로 다시 센다.
    open은 기간과 상관없이 지금 정리함에 보이는 쌍 전체다(open_pairs와 같은 조건: 열려 있고 두 파일 모두
    백업본·이전 버전이 아님, 모든 사용자 합계). 한쪽 파일이 숨어 판단할 수 없는 쌍은 넣지 않는다.

    반환 형식(dict):
        {
          "since": "2026-11-19T00:00:00+00:00",   # 받은 since(ISO 문자열)
          "until": None,                           # 받은 until(ISO 문자열, 없으면 None)
          "resolved": 12,                          # 기간 안에 처리한 쌍 수(resolved_at 기준)
          "open": 3,                               # 지금 정리함에 보이는 쌍 수(기간과 상관없음)
          "by_resolution": {"overwrite": 4, "keep_both": 2, "merge": 3, "not_similar": 3},
                                                   # 처리 종류별 수. 모든 종류가 늘 들어 있고 없으면 0
          "not_similar_rate": 0.25,                # 오탐률 = not_similar / resolved. 처리한 쌍이 없으면 None
          "by_kind": {                             # 쌍 종류별. same 내용이 똑같음, similar 본문 겹침(판만 다름),
                                                   # name 이름이 같음(글자 비교 불가). 모든 종류가 늘 들어 있다
            "same": {"resolved": 5, "not_similar": 0, "not_similar_rate": 0.0},
            "similar": {...}, "name": {...}
          },
          "by_score": [                            # 본문 겹침(kind=similar) 쌍만 점수 구간별. same·name은 점수가
                                                   # 늘 1.0이라 넣지 않는다. 구간은 SCORE_BANDS
            {"band": "0.25~0.4", "low": 0.25, "high": 0.4, "resolved": 2, "not_similar": 1, "not_similar_rate": 0.5},
            {"band": "0.4~0.6", ...},
            {"band": "0.6 이상", "low": 0.6, "high": 1.0, ...}
          ]
        }
    """
    q = sa.select(SimilarPair.kind, SimilarPair.score, SimilarPair.resolution).where(
        SimilarPair.status == SimilarStatus.RESOLVED, SimilarPair.resolved_at >= since,
        in_scope(SimilarPair.user_id, scope),
    )
    if until is not None:
        q = q.where(SimilarPair.resolved_at < until)
    rows = session.execute(q).all()
    file_a = aliased(File)
    file_b = aliased(File)
    open_count = session.scalar(
        sa.select(sa.func.count())
        .select_from(SimilarPair)
        .join(file_a, file_a.id == SimilarPair.file_a_id)
        .join(file_b, file_b.id == SimilarPair.file_b_id)
        .where(
            SimilarPair.status == SimilarStatus.OPEN,
            file_a.superseded_by_id.is_(None),
            file_b.superseded_by_id.is_(None),
            in_scope(SimilarPair.user_id, scope),
        )
    )

    by_resolution = {str(r): 0 for r in SimilarResolution}
    by_kind: dict[str, dict[str, Any]] = {str(k): {"resolved": 0, "not_similar": 0} for k in SimilarKind}
    bands: list[dict[str, Any]] = [
        {"band": _band_label(lo, hi), "low": lo, "high": hi, "resolved": 0, "not_similar": 0} for lo, hi in SCORE_BANDS
    ]
    for kind, score, resolution in rows:
        rejected = int(resolution == SimilarResolution.NOT_SIMILAR)
        if resolution is not None:
            by_resolution[str(resolution)] += 1
        bucket = by_kind[str(kind)]
        bucket["resolved"] += 1
        bucket["not_similar"] += rejected
        if kind == SimilarKind.SIMILAR:
            # 위 끝 미포함으로 첫 구간을 고른다. 1.0은 마지막 구간, 0.25 아래(규칙상 생기지 않음)는 첫 구간
            band = next((b for b in bands if score < b["high"]), bands[-1])
            band["resolved"] += 1
            band["not_similar"] += rejected

    for bucket in [*by_kind.values(), *bands]:
        bucket["not_similar_rate"] = _rate(bucket["not_similar"], bucket["resolved"])
    return {
        "since": since.isoformat(),
        "until": until.isoformat() if until is not None else None,
        "resolved": len(rows),
        "open": int(open_count or 0),
        "by_resolution": by_resolution,
        "not_similar_rate": _rate(by_resolution[str(SimilarResolution.NOT_SIMILAR)], len(rows)),
        "by_kind": by_kind,
        "by_score": bands,
    }
