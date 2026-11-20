"""사람 검증(11/20 6번 묶음, 결정 9: 유사 파일 정답 쌍과 AI 결과 채점 둘 다 팀원이 직접). 자체 구현, LLM을 부르지 않는다.

1. 유사 파일 정답 쌍(similar_labels)
   - 표본: 내 파일 중 시스템이 찾은 쌍(similar_pairs, 처리 여부와 상관없이)과 시스템이 찾지 않은 같은 과목 파일 쌍
     (내가 올린 파일, 백업본·이전 버전이 아님, 빈 파일 아님, 과목이 정해짐)을 한 묶음에 반반 섞는다(기본 20쌍,
     한쪽이 모자라면 다른 쪽으로 채움). 이미 표시한 쌍은 다시 뽑지 않는다. 어느 쪽인지는 화면에 내지 않는다.
   - 저장할 때 서버가 그 쌍을 시스템이 찾았는지 다시 보고, 그때의 두 모집단 크기를 함께 적는다.
2. AI 결과 채점(ai_item_grades)
   - 내 AI 산출물의 처음 결과(ai_quality.original_data) 항목마다, 항목 글과 넣은 자료에서 가장 많이 겹치는 발췌를 보이고
     '맞음/일부 맞음/틀림'을 받는다. 1층 근거 확인 결과는 채점 화면에 보이지 않고(채점이 끌려가지 않게) 행에만 적는다.
3. 집계(verification_metrics): 관리자 지표 화면용. 수와 비율만, 사람별 목록 없음. 정의는 docs/verification.md.
"""

from __future__ import annotations

import random
import re
import uuid
from collections import defaultdict
from dataclasses import dataclass
from itertools import combinations
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.domain.models import (
    AiItemGrade,
    Artifact,
    Assignment,
    Course,
    File,
    FileOrigin,
    FileText,
    ItemGrade,
    PairLabel,
    SimilarKind,
    SimilarLabel,
    SimilarPair,
)
from app.domain.services.ai_quality import (
    GROUNDING_RULE,
    TOOL_KEYS,
    core_tokens,
    item_keys,
    legacy_edited,
    original_data,
    squash,
)
from app.domain.services.search import clean_html

__all__ = [
    "DEFAULT_BATCH",
    "VerificationError",
    "gradable_artifacts",
    "grading_view",
    "item_views",
    "best_excerpt",
    "pair_cards",
    "pools",
    "sample_pairs",
    "save_grade",
    "save_label",
    "source_texts",
    "verification_metrics",
]

DEFAULT_BATCH = 20  # 한 번에 보이는 쌍 수(정한 값)
MAX_BATCH = 50
PREVIEW_CHARS = 600  # 쌍 카드의 본문 앞부분 글자 수(정한 값)
EXCERPT_CHARS = 360  # 채점 화면 발췌 한 덩어리의 목표 길이(정한 값)
ENUMERATE_LIMIT = 5000  # 시스템이 찾지 않은 쌍이 이보다 적으면 모두 늘어놓고 뽑는다(많으면 무작위로 두 파일을 고름)
POSITIVE = frozenset({PairLabel.SAME, PairLabel.VERSION})


class VerificationError(Exception):
    """화면에 보일 한국어 메시지와 HTTP 상태."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


def _key(a: uuid.UUID, b: uuid.UUID) -> tuple[uuid.UUID, uuid.UUID]:
    return (a, b) if str(a) < str(b) else (b, a)


# ---------------------------------------------------------------------------
# 1. 유사 파일 정답 쌍
# ---------------------------------------------------------------------------


@dataclass
class Pools:
    """한 사람의 두 모집단. system: 시스템이 찾은 쌍 → (종류, 점수). by_course: 과목 → 비교 대상 파일 번호."""

    system: dict[tuple[uuid.UUID, uuid.UUID], tuple[SimilarKind, float]]
    by_course: dict[uuid.UUID, list[uuid.UUID]]
    system_pool: int
    other_pool: int


def pools(session: Session, user_id: uuid.UUID) -> Pools:
    system = {
        _key(a, b): (kind, float(score))
        for a, b, kind, score in session.execute(
            sa.select(SimilarPair.file_a_id, SimilarPair.file_b_id, SimilarPair.kind, SimilarPair.score)
            .where(SimilarPair.user_id == user_id)
        ).all()
    }
    by_course: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
    for file_id, course_id in session.execute(
        sa.select(File.id, File.course_id)
        .where(File.user_id == user_id, File.origin == FileOrigin.USER_UPLOAD, File.superseded_by_id.is_(None),
               File.course_id.is_not(None), sa.or_(File.size_bytes.is_(None), File.size_bytes > 0))
        .order_by(File.created_at, File.id)
    ).all():
        by_course[course_id].append(file_id)
    course_of = {f: c for c, files in by_course.items() for f in files}
    same_course_system = sum(1 for a, b in system if a in course_of and course_of.get(b) == course_of[a])
    total = sum(len(files) * (len(files) - 1) // 2 for files in by_course.values())
    return Pools(system, dict(by_course), len(system), total - same_course_system)


def _labeled(session: Session, user_id: uuid.UUID) -> set[tuple[uuid.UUID, uuid.UUID]]:
    return {
        _key(a, b)
        for a, b in session.execute(
            sa.select(SimilarLabel.file_a_id, SimilarLabel.file_b_id).where(
                SimilarLabel.user_id == user_id, SimilarLabel.file_a_id.is_not(None), SimilarLabel.file_b_id.is_not(None)
            )
        ).all()
    }


def _other_pairs(p: Pools, skip: set[tuple[uuid.UUID, uuid.UUID]], want: int, rng: random.Random
                 ) -> list[tuple[uuid.UUID, uuid.UUID]]:
    """시스템이 찾지 않은 같은 과목 파일 쌍 want개(모자라면 있는 만큼). 모든 쌍이 같은 확률로 뽑히게 한다."""
    if want <= 0:
        return []
    if p.other_pool + p.system_pool <= ENUMERATE_LIMIT:
        every = [
            k for files in p.by_course.values() for a, b in combinations(files, 2)
            if (k := _key(a, b)) not in p.system and k not in skip
        ]
        return rng.sample(every, min(want, len(every)))
    courses = [(c, files) for c, files in p.by_course.items() if len(files) >= 2]
    weights = [len(files) * (len(files) - 1) // 2 for _, files in courses]
    chosen: list[tuple[uuid.UUID, uuid.UUID]] = []
    taken: set[tuple[uuid.UUID, uuid.UUID]] = set()
    for _ in range(want * 50):  # 과목은 쌍 수에 비례해 고르고, 그 안에서 두 파일을 고르면 모든 쌍이 같은 확률
        if len(chosen) >= want:
            break
        _, files = rng.choices(courses, weights=weights)[0]
        a, b = rng.sample(files, 2)
        k = _key(a, b)
        if k in p.system or k in skip or k in taken:
            continue
        taken.add(k)
        chosen.append(k)
    return chosen


def sample_pairs(session: Session, user_id: uuid.UUID, size: int = DEFAULT_BATCH,
                 rng: random.Random | None = None) -> list[tuple[uuid.UUID, uuid.UUID]]:
    """한 묶음: 시스템 쌍과 그 밖의 같은 과목 쌍을 반반(한쪽이 모자라면 다른 쪽으로 채움), 섞어서."""
    rng = rng or random.Random()
    size = max(1, min(MAX_BATCH, size))
    p = pools(session, user_id)
    done = _labeled(session, user_id)
    system_left = [k for k in p.system if k not in done]
    system_left.sort(key=lambda k: (str(k[0]), str(k[1])))  # 같은 rng면 같은 결과(시험용)
    picked_system = rng.sample(system_left, min(size // 2, len(system_left)))
    others = _other_pairs(p, done, size - len(picked_system), rng)
    if len(picked_system) + len(others) < size:  # 그 밖의 쌍이 모자라면 시스템 쌍을 더
        rest = [k for k in system_left if k not in set(picked_system)]
        picked_system += rng.sample(rest, min(size - len(picked_system) - len(others), len(rest)))
    batch = picked_system + others
    rng.shuffle(batch)
    return batch


def pair_cards(session: Session, keys: list[tuple[uuid.UUID, uuid.UUID]]) -> list[dict[str, Any]]:
    """쌍마다 두 파일의 이름·크기·본문 앞부분. 어느 쪽 표본인지는 넣지 않는다."""
    ids = {f for k in keys for f in k}
    if not ids:
        return []
    files = {f.id: f for f in session.scalars(sa.select(File).where(File.id.in_(ids))).all()}
    texts = {
        file_id: (text or "", int(chars or 0))
        for file_id, text, chars in session.execute(
            sa.select(FileText.file_id, sa.func.substr(FileText.text, 1, PREVIEW_CHARS), FileText.char_count)
            .where(FileText.file_id.in_(ids))
        ).all()
    }

    def card(file_id: uuid.UUID) -> dict[str, Any]:
        f = files[file_id]
        text, chars = texts.get(file_id, ("", 0))
        return {"id": str(f.id), "filename": f.filename, "size_bytes": f.size_bytes, "chars": chars,
                "preview": text.strip() or None}

    return [{"a": card(a), "b": card(b)} for a, b in keys if a in files and b in files]


def save_label(session: Session, user_id: uuid.UUID, file_a: uuid.UUID, file_b: uuid.UUID, label: PairLabel
               ) -> SimilarLabel:
    """표시 저장(같은 쌍을 다시 고르면 고친다). 서버가 그 쌍을 시스템이 찾았는지와 모집단 크기를 다시 본다."""
    if file_a == file_b:
        raise VerificationError("서로 다른 두 파일이어야 합니다")
    rows = session.scalars(sa.select(File).where(File.id.in_([file_a, file_b]), File.user_id == user_id)).all()
    if len(rows) != 2:
        raise VerificationError("파일이 없습니다", 404)
    a, b = _key(file_a, file_b)
    by_id = {f.id: f for f in rows}
    p = pools(session, user_id)
    found = p.system.get((a, b))
    same_course = by_id[a].course_id is not None and by_id[a].course_id == by_id[b].course_id
    if found is None and not same_course:
        raise VerificationError("시스템이 찾지 않은 쌍은 같은 과목 파일끼리만 표시합니다")
    row = session.scalars(sa.select(SimilarLabel).where(
        SimilarLabel.user_id == user_id, SimilarLabel.file_a_id == a, SimilarLabel.file_b_id == b
    )).first()
    if row is None:
        row = SimilarLabel(user_id=user_id, file_a_id=a, file_b_id=b)
        session.add(row)
    row.label = label
    row.system = found is not None
    row.system_kind = found[0] if found else None
    row.system_score = found[1] if found else None
    row.same_course = same_course
    row.system_pool = p.system_pool
    row.other_pool = p.other_pool
    session.flush()
    return row


def label_progress(session: Session, user_id: uuid.UUID) -> dict[str, int]:
    """내가 표시한 쌍 수와 남은 쌍 수(어느 쪽인지 섞어 합친 수만)."""
    p = pools(session, user_id)
    labeled = session.scalar(sa.select(sa.func.count()).select_from(SimilarLabel).where(SimilarLabel.user_id == user_id)) or 0
    return {"labeled": int(labeled), "candidates": p.system_pool + p.other_pool}


# ---------------------------------------------------------------------------
# 2. AI 결과 채점
# ---------------------------------------------------------------------------


def _gradable(content: Any) -> bool:
    """채점할 수 있는 산출물: AI 도구 결과이고, 시연 합성이 아니고, 처음 결과를 알 수 있음(11/19 이전에 고친 것은 모름)."""
    return (isinstance(content, dict) and content.get("tool") in TOOL_KEYS and not content.get("synthetic")
            and not legacy_edited(content))


def _s(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _join(*parts: str) -> str:
    return "\n".join(p for p in parts if p)


def item_views(tool: str, data: dict[str, Any]) -> list[dict[str, Any]]:
    """처음 결과의 항목마다 {"key", "text": 사람이 읽을 글, "match": [(쪽, 발췌를 찾을 글)]}. 쪽은 lecture(넣은 자료,
    교차분석은 강의안) 또는 notes(교차분석의 내 필기). 키와 순서는 ai_quality.item_keys와 같다."""
    out: list[dict[str, Any]] = []
    nodes = {n.get("id"): n for n in data.get("nodes", []) if isinstance(n, dict)} if tool == "mindmap" else {}
    for key in item_keys(tool, data):
        name, _, idx = key.partition(".")
        if name == "nodes":
            node = next((n for n in nodes.values() if str(n.get("id")) == idx), {})
            parent = nodes.get(node.get("parent"))
            text = _join(_s(node.get("text")), f"(위: {_s(parent.get('text'))})" if parent else "")
            out.append({"key": key, "text": text, "match": [("lecture", _s(node.get("text")))]})
            continue
        items = data.get(name)
        item = items[int(idx)] if isinstance(items, list) and idx.isdigit() and int(idx) < len(items) else None
        d = item if isinstance(item, dict) else {}
        if name == "cards":
            text = _join(f"{_s(d.get('term'))}: {_s(d.get('definition'))}", f"예: {_s(d.get('example'))}" if _s(d.get("example")) else "")
            match = [("lecture", f"{_s(d.get('term'))} {_s(d.get('definition'))}")]
        elif name == "steps":
            text = _join(_s(d.get("text")), f"아니오: {_s(d.get('no'))}" if _s(d.get("no")) else "")
            match = [("lecture", _s(d.get("text")))]
        elif name == "sections":
            points = [_s(p) for p in d.get("points", []) if _s(p)]
            text = _join(_s(d.get("heading")), *[f"- {p}" for p in points])
            match = [("lecture", " ".join([_s(d.get("heading")), *points]))]
        elif name == "key_terms":
            text = _s(item)
            match = [("lecture", text)]
        elif name == "blanks":
            text = _join(_s(d.get("sentence")), f"정답: {_s(d.get('answer'))}")
            match = [("lecture", f"{_s(d.get('sentence')).replace('____', _s(d.get('answer')))}")]
        elif name == "questions":
            choices = [_s(c) for c in d.get("choices", [])]
            idx_ok = isinstance(d.get("answer_index"), int) and 0 <= d["answer_index"] < len(choices)
            answer = choices[d["answer_index"]] if idx_ok else "(정답 보기 없음)"
            text = _join(_s(d.get("question")), *[f"{i + 1}) {c}" for i, c in enumerate(choices)], f"정답: {answer}")
            match = [("lecture", f"{_s(d.get('question'))} {answer}")]
        elif name == "missing":
            text = _join(f"빠진 개념: {_s(d.get('concept'))}", _s(d.get("lecture_point")))
            match = [("lecture", f"{_s(d.get('concept'))} {_s(d.get('lecture_point'))}")]
        elif name == "covered":
            text = _join(f"잘 정리된 개념: {_s(d.get('concept'))}", _s(d.get("note")))
            match = [("notes", _s(d.get("concept")))]
        elif name == "emphasis":
            text = _join(f"강조점: {_s(d.get('point'))}", _s(d.get("evidence")))
            match = [("lecture", f"{_s(d.get('point'))} {_s(d.get('evidence'))}")]
        elif name == "mismatches":
            text = _join(f"강의안: {_s(d.get('lecture'))}", f"필기: {_s(d.get('notes'))}", _s(d.get("comment")))
            match = [("lecture", _s(d.get("lecture"))), ("notes", _s(d.get("notes")))]
        else:
            text, match = _s(item), [("lecture", _s(item))]
        out.append({"key": key, "text": text, "match": match})
    return out


def source_texts(session: Session, user_id: uuid.UUID, entries: Any) -> tuple[list[tuple[str, str]], int]:
    """산출물에 적힌 자료(content.sources 꼴 [{"key", "title"}])의 지금 본문. (제목, 본문) 목록과 찾지 못한 자료 수.
    그 사람의 파일·과제만 읽는다. 자료를 지웠거나 본문이 바뀌었으면 만들 때와 다를 수 있다."""
    out: list[tuple[str, str]] = []
    missing = 0
    for entry in entries if isinstance(entries, list) else []:
        key = _s(entry.get("key")) if isinstance(entry, dict) else ""
        title = _s(entry.get("title")) if isinstance(entry, dict) else ""
        kind, _, raw = key.partition(":")
        try:
            ref = uuid.UUID(raw)
        except ValueError:
            missing += 1
            continue
        text: str | None = None
        if kind == "file":
            text = session.scalar(
                sa.select(FileText.text).join(File, File.id == FileText.file_id).where(File.id == ref, File.user_id == user_id)
            )
        elif kind == "assignment":
            desc = session.scalar(
                sa.select(Assignment.description).join(Course, Course.id == Assignment.course_id)
                .where(Assignment.id == ref, Course.user_id == user_id)
            )
            text = clean_html(desc) if desc else None
        if text:
            out.append((title or "자료", text))
        else:
            missing += 1
    return out, missing


_PIECE_SPLIT = re.compile(r"\n+")


def _pieces(text: str, width: int) -> list[str]:
    """본문을 줄로 나누고, 긴 줄은 width 안팎에서 공백 기준으로 자른다."""
    out: list[str] = []
    for line in _PIECE_SPLIT.split(text):
        line = line.strip()
        while len(line) > width:
            cut = line.rfind(" ", width // 2, width)
            cut = cut if cut > 0 else width
            out.append(line[:cut].strip())
            line = line[cut:].strip()
        if line:
            out.append(line)
    return out


def best_excerpt(sources: list[tuple[str, str]], match: str, width: int = EXCERPT_CHARS) -> dict[str, str] | None:
    """match의 핵심어(ai_quality.core_tokens, 한 글자 낱말 포함)가 가장 많이 든 발췌 한 덩어리. 하나도 없으면 None.
    발췌는 이어진 줄 조각을 width 글자 안쪽으로 묶은 것이고, 비교는 공백·문장부호를 지운 글(ai_quality.squash)로 한다."""
    tokens = [t for t in {squash(t) for t in core_tokens(match, short=True)} if t]
    if not tokens:
        return None
    best: tuple[int, int, str, str] | None = None  # (맞은 핵심어 수, -길이, 제목, 발췌)
    for title, text in sources:
        pieces = _pieces(text, width)
        flat = [squash(p) for p in pieces]
        for i in range(len(pieces)):
            j, length = i, 0
            while j < len(pieces) and (j == i or length + len(pieces[j]) <= width):
                length += len(pieces[j]) + 1
                j += 1
            joined = "".join(flat[i:j])
            hits = sum(1 for t in tokens if t in joined)
            if hits and (best is None or (hits, -length) > best[:2]):
                best = (hits, -length, title, "\n".join(pieces[i:j]))
    if best is None:
        return None
    return {"title": best[2], "text": best[3]}


def gradable_artifacts(session: Session, user_id: uuid.UUID) -> list[dict[str, Any]]:
    """내 산출물 중 채점할 수 있는 것(최근 것부터)과 항목 수·채점한 수."""
    graded = dict(session.execute(
        sa.select(AiItemGrade.artifact_id, sa.func.count()).where(AiItemGrade.user_id == user_id)
        .group_by(AiItemGrade.artifact_id)
    ).all())
    out = []
    for a in session.scalars(sa.select(Artifact).where(Artifact.user_id == user_id).order_by(Artifact.created_at.desc())):
        if not _gradable(a.content):
            continue
        tool = a.content["tool"]
        out.append({"id": str(a.id), "title": a.title, "tool": tool, "created_at": a.created_at.isoformat(),
                    "items": len(item_keys(tool, original_data(a.content))), "graded": int(graded.get(a.id, 0))})
    return out


def _mine(session: Session, user_id: uuid.UUID, artifact_id: uuid.UUID) -> Artifact:
    artifact = session.get(Artifact, artifact_id)
    if artifact is None or artifact.user_id != user_id:
        raise VerificationError("산출물이 없습니다", 404)
    if not _gradable(artifact.content):
        raise VerificationError("채점할 수 없는 산출물입니다(AI 결과가 아니거나 처음 결과를 알 수 없음)")
    return artifact


def grading_view(session: Session, user_id: uuid.UUID, artifact_id: uuid.UUID) -> dict[str, Any]:
    """채점 화면: 항목마다 글, 넣은 자료의 발췌(쪽마다 하나), 내가 고른 채점. 1층 근거 확인 결과는 넣지 않는다."""
    artifact = _mine(session, user_id, artifact_id)
    content = artifact.content
    tool = content["tool"]
    lecture, miss1 = source_texts(session, user_id, content.get("sources"))
    notes, miss2 = source_texts(session, user_id, content.get("note_sources"))
    grades = dict(session.execute(
        sa.select(AiItemGrade.item_key, AiItemGrade.grade).where(AiItemGrade.artifact_id == artifact.id)
    ).all())
    items = []
    for view in item_views(tool, original_data(content)):
        excerpts = []
        for side, match in view["match"]:
            found = best_excerpt(notes if side == "notes" else lecture, match)
            if found:
                excerpts.append({**found, "side": side})
        items.append({"key": view["key"], "text": view["text"], "excerpts": excerpts,
                      "grade": str(grades[view["key"]]) if view["key"] in grades else None})
    return {"id": str(artifact.id), "title": artifact.title, "tool": tool,
            "sources": len(lecture) + len(notes), "missing_sources": miss1 + miss2, "items": items}


def save_grade(session: Session, user_id: uuid.UUID, artifact_id: uuid.UUID, key: str, grade: ItemGrade) -> AiItemGrade:
    """항목 채점 저장(다시 고르면 고친다). 그때의 1층 근거 확인 결과(지금 규칙으로 확인한 것만)를 함께 적는다."""
    artifact = _mine(session, user_id, artifact_id)
    content = artifact.content
    tool = content["tool"]
    if key not in item_keys(tool, original_data(content)):
        raise VerificationError("없는 항목입니다")
    g = content.get("grounding")
    grounded = None
    if isinstance(g, dict) and g.get("rule") == GROUNDING_RULE and isinstance(g.get("items"), dict):
        value = g["items"].get(key)
        grounded = value if isinstance(value, bool) else None
    row = session.scalars(sa.select(AiItemGrade).where(AiItemGrade.artifact_id == artifact.id,
                                                       AiItemGrade.item_key == key)).first()
    if row is None:
        row = AiItemGrade(artifact_id=artifact.id, item_key=key)
        session.add(row)
    row.user_id = user_id
    row.tool = tool
    row.grade = grade
    row.grounded = grounded
    session.flush()
    return row


# ---------------------------------------------------------------------------
# 3. 집계(관리자 지표 화면)
# ---------------------------------------------------------------------------


def _rate(part: float, whole: float) -> float | None:
    return round(part / whole, 3) if whole else None


def _label_counts(rows: list[SimilarLabel]) -> dict[str, int]:
    out = {"labeled": len(rows), **{str(v): 0 for v in PairLabel}}
    for r in rows:
        out[str(r.label)] += 1
    out["positive"] = out[PairLabel.SAME] + out[PairLabel.VERSION]
    return out


def similar_label_metrics(session: Session) -> dict[str, Any]:
    """정답 쌍으로 잰 유사 파일 판별(모든 표시 합계, 기간 없음).

    - precision: 시스템이 찾은 쌍 중 사람이 '같은 내용' 또는 '판만 다름'을 고른 비율(표시한 쌍 그대로)
    - missed_rate: 시스템이 찾지 않은 같은 과목 쌍 표본 중 같은 문서였던 비율
    - recall_labeled: 표시한 쌍만 보고 센 재현율(시스템 쌍의 같은 문서 / 모든 같은 문서). 두 표본의 뽑힌 비율이 달라
      실제보다 높게 나온다
    - recall: 어림 재현율. 표시한 사람마다 두 모집단 크기(가장 최근 표시 때 적은 값)에 표본의 같은 문서 비율을 곱해 늘려
      센다. 시스템이 찾지 않은 쌍을 하나 이상 표시했고, 시스템 쌍도 표시했거나 시스템 쌍이 없는 사람만 넣는다.
      탈퇴로 사람 번호가 빈 표시는 사람마다 묶을 수 없어 넣지 않는다(precision 같은 표시 그대로 세는 값에는 넣음).
      과목이 다른 두 파일이나 과목이 정해지지 않은 파일의 놓침은 재지 않는다
    """
    rows = list(session.scalars(sa.select(SimilarLabel).order_by(SimilarLabel.updated_at)))
    system = [r for r in rows if r.system]
    other = [r for r in rows if not r.system]
    s, o = _label_counts(system), _label_counts(other)
    by_kind = {}
    for kind in SimilarKind:
        part = [r for r in system if r.system_kind == kind]
        c = _label_counts(part)
        by_kind[str(kind)] = {"labeled": c["labeled"], "positive": c["positive"], "precision": _rate(c["positive"], c["labeled"])}
    groups: dict[uuid.UUID, list[SimilarLabel]] = defaultdict(list)
    for r in rows:
        if r.user_id is not None:  # 탈퇴한 여러 사람의 표시가 한 묶음으로 합쳐지지 않게 뺀다
            groups[r.user_id].append(r)
    est_tp = est_fn = 0.0
    included = 0
    for items in groups.values():
        latest = items[-1]  # updated_at 오름차순이라 마지막이 가장 최근
        gs = [r for r in items if r.system]
        go = [r for r in items if not r.system]
        if not go or (not gs and latest.system_pool > 0):
            continue
        included += 1
        if gs:
            est_tp += latest.system_pool * sum(r.label in POSITIVE for r in gs) / len(gs)
        est_fn += latest.other_pool * sum(r.label in POSITIVE for r in go) / len(go)
    return {
        "labeled": len(rows),
        "labelers": len({r.user_id for r in rows if r.user_id is not None}),
        "system": s,
        "other": o,
        "precision": _rate(s["positive"], s["labeled"]),
        "missed_rate": _rate(o["positive"], o["labeled"]),
        "recall_labeled": _rate(s["positive"], s["positive"] + o["positive"]),
        "recall": _rate(est_tp, est_tp + est_fn),
        "recall_groups": included,
        "by_kind": by_kind,
    }


def _grade_row() -> dict[str, Any]:
    return {"graded": 0, "artifacts": 0, "correct": 0, "partial": 0, "wrong": 0, "grounding_checked": 0,
            "grounding_found": 0, "found_correct": 0, "not_found_wrong": 0, "judged": 0, "judge_agree": 0, "_arts": set()}


def ai_grade_metrics(session: Session) -> dict[str, Any]:
    """사람 채점으로 잰 AI 결과 정확도(모든 채점 합계, 기간 없음). 도구별(6개 모두)과 합계.

    줄 = {"graded": 채점한 항목 수, "artifacts": 채점한 산출물 수, "correct"·"partial"·"wrong": 고른 수,
          "accuracy": correct / graded, "accuracy_with_partial": (correct + partial / 2) / graded,
          "grounding_checked": 채점한 항목 중 1층 근거 확인을 한 수, "grounding_found": 그중 자료에서 찾은 수,
          "grounding_rate": found / checked(같은 항목의 1층 근거율),
          "found_correct": 찾음인 항목 중 사람이 '맞음', "not_found_wrong": 못 찾음인 항목 중 사람이 '틀림',
          "judged": Claude도 채점한 수, "judge_agree": 사람과 같은 답, "agreement": judge_agree / judged}
    """
    rows = {t: _grade_row() for t in TOOL_KEYS}
    total = _grade_row()
    for r in session.scalars(sa.select(AiItemGrade)):
        for row in (rows.setdefault(r.tool, _grade_row()), total):
            row["graded"] += 1
            if r.artifact_id is not None:
                row["_arts"].add(r.artifact_id)
            row[str(r.grade)] += 1
            if r.grounded is not None:
                row["grounding_checked"] += 1
                row["grounding_found"] += int(r.grounded)
                row["found_correct"] += int(r.grounded and r.grade == ItemGrade.CORRECT)
                row["not_found_wrong"] += int(not r.grounded and r.grade == ItemGrade.WRONG)
            if r.judge_grade is not None:
                row["judged"] += 1
                row["judge_agree"] += int(r.judge_grade == r.grade)
    for row in [*rows.values(), total]:
        row["artifacts"] = len(row.pop("_arts"))
        row["accuracy"] = _rate(row["correct"], row["graded"])
        row["accuracy_with_partial"] = _rate(row["correct"] + row["partial"] / 2, row["graded"])
        row["grounding_rate"] = _rate(row["grounding_found"], row["grounding_checked"])
        row["agreement"] = _rate(row["judge_agree"], row["judged"])
    return {"tools": rows, "total": total}


def verification_metrics(session: Session) -> dict[str, Any]:
    return {"similar": similar_label_metrics(session), "ai": ai_grade_metrics(session)}
