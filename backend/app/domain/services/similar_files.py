"""유사 파일 정리함(11/16, 인수인계 9절 중복·버전 처리).

- 올릴 때 묻지 않고 전부 저장한다(uploads.store_uploads). 저장 뒤 find_new_pairs가 새 파일을 내 다른 파일과
  비교해 유사한 쌍을 similar_pairs에 쌓는다. 예전에 올린 파일은 처음 정리함을 열 때 한 번에 훑는다.
- 사용자는 정리함에서 쌍마다 고른다.
  - 덮어쓰기: 고른 쪽만 남고, 다른 쪽은 백업본(목록에서 빠짐, 백업함에서 되살림)
  - 둘 다 남기기: 이름을 바꿀 수 있고, 둘 다 그대로
  - 합치기(11/16 최재원 결정: 버전으로 묶기): 고른 쪽이 대표(최신)로 남고 다른 쪽은 그 파일의 이전 버전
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


def find_new_pairs(session: Session, user_id: uuid.UUID) -> int:
    """아직 비교하지 않은 파일마다 스케치를 만들고, 보이는 내 파일과 비교해 새 쌍을 쌓는다. 새 쌍 수를 돌려준다.

    commit은 하지 않는다(부른 쪽이 한다). 같은 쌍은 한 번만 만든다(이미 처리한 쌍도 다시 만들지 않는다).
    11/16 검토에서 고친 것:
    - 빈 파일(0바이트)은 비교하지 않는다(서로 모두 '내용이 똑같음'이 됨).
    - 내용이 똑같은 파일 여럿은 가장 먼저 올린 하나와만 짝짓는다(n개면 n(n-1)/2쌍 대신 n-1쌍).
    - 본문 없는 파일의 '이름이 같음'은 그 이름이 보이는 파일 중 딱 둘일 때만(image001.png처럼 흔한 이름이
      폴더마다 있으면 정리함이 넘친다).
    """
    pending = _pending_ids(session, user_id)
    if not pending:
        return 0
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
    added = 0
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
            session.add(
                SimilarPair(user_id=user_id, file_a_id=key[0], file_b_id=key[1], kind=SimilarKind(kind), score=round(score, 3))
            )
            seen.add(key)
            added += 1
        done.add(file_id)
    session.flush()
    return added


def _mark_for_recheck(session: Session, file_id: uuid.UUID) -> None:
    """다음 find_new_pairs에서 이 파일을 보이는 모든 파일과 다시 비교하게 한다(이미 있는 쌍은 다시 안 만듦)."""
    session.execute(sa.update(FileText).where(FileText.file_id == file_id).values(sketch=sa.null()))


def find_new_pairs_safely(session: Session, user_id: uuid.UUID) -> None:
    """올리기 뒤에 부른다. 유사 파일 찾기가 실패해도 올리기는 성공으로 둔다(다음에 정리함을 열 때 다시 훑음)."""
    try:
        find_new_pairs(session, user_id)
        session.commit()
    except Exception:
        logger.exception("유사 파일 찾기 실패(올리기는 저장됨)")
        session.rollback()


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
        raise ResolveError("다른 사용자의 쌍입니다")
    try:
        pair, a, b = _lock_fresh(session, pair.id)
        if pair.status != SimilarStatus.OPEN:
            raise ResolveError("이미 처리한 쌍입니다")
        if a.superseded_by_id is not None or b.superseded_by_id is not None:
            raise ResolveError("한쪽이 이미 백업본이나 이전 버전이 됐습니다. 정리함을 새로 고쳐 주세요")
        if action in (SimilarResolution.OVERWRITE, SimilarResolution.MERGE):
            if keep not in ("a", "b"):
                raise ResolveError("남길 파일을 골라 주세요")
            keeper, loser = (a, b) if keep == "a" else (b, a)
            kind = SupersedeKind.BACKUP if action == SimilarResolution.OVERWRITE else SupersedeKind.VERSION
            _supersede(session, loser, keeper, kind)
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
    return list(
        session.scalars(
            sa.select(File)
            .where(File.superseded_by_id == file.id, File.supersede_kind == SupersedeKind.VERSION)
            .order_by(sa.func.coalesce(File.modified_at, File.created_at).desc())
        ).all()
    )


def version_counts(session: Session, file_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, int]:
    ids = list(file_ids)
    if not ids:
        return {}
    return dict(
        session.execute(
            sa.select(File.superseded_by_id, sa.func.count())
            .where(File.superseded_by_id.in_(ids), File.supersede_kind == SupersedeKind.VERSION)
            .group_by(File.superseded_by_id)
        ).all()
    )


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
