"""AI 결과 정확도 검증 1·2층(11/19, 팀원 피드백 5-1). 자체 구현, LLM을 새로 부르지 않는다. 설명은 docs/ai-tools.md.

1층 근거 확인(ground): 산출물을 만들 때 항목마다 핵심 글이 고른 자료 본문에 있는지 규칙으로 맞춰 본다.
2층 사용자 수정(align, edit_stats): 처음 고쳐 저장할 때 원래 생성 결과를 content.original에 한 번 보관하고,
    항목 단위로 그대로·바뀜·지움·더함을 센다. 항목마다 '틀림' 표시(content.flags)를 둘 수 있다.
집계(ai_quality): 도구별 산출물 수, 평균 근거율, 고친 산출물 비율, 항목 수정률, 틀림 표시 수. 사람별 목록은 없다.
3층(사람이 직접 채점)은 6번 묶음.

항목 키(item_keys): 도구 결과(content.data) 안의 목록 칸 이름과 순서 번호. 마인드맵만 노드 번호(id)를 쓴다
(화면에서 노드를 고쳐도 번호가 유지되므로). 근거 확인·틀림 표시의 키는 늘 '처음 만든 결과' 기준이다.
"""

from __future__ import annotations

import difflib
import json
import re
import unicodedata
import uuid
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.domain.models import Artifact

__all__ = [
    "GROUNDING_RULE",
    "Alignment",
    "ai_quality",
    "align",
    "edit_stats",
    "ground",
    "item_keys",
    "original_data",
]

GROUNDING_RULE = 1  # 규칙을 바꾸면 올린다(예전 결과와 섞어 평균내지 않게)
TOOL_KEYS = ("vocab", "flowchart", "mindmap", "summary", "quiz", "compare")

# ---------------------------------------------------------------------------
# 글 정규화
# ---------------------------------------------------------------------------

# 낱말 끝에서 떼는 조사·어미(긴 것부터 하나만, 떼고 남는 글자가 2자 이상일 때만)
_ENDINGS = tuple(sorted({
    "으로써", "으로서", "에서는", "에서도", "에게서", "이라는", "이라고", "이므로", "하므로",
    "에서", "으로", "에게", "까지", "부터", "보다", "처럼", "마다", "이며", "이고", "이다", "이나",
    "하는", "하고", "하여", "해서", "한다", "된다", "되는", "되어", "라는", "라고", "에는", "에도",
    "와는", "과는", "들은", "들이", "들을", "들의",
    "은", "는", "이", "가", "을", "를", "의", "에", "로", "와", "과", "도", "만", "다", "인", "한", "된", "며", "고", "들",
}, key=len, reverse=True))
# 핵심어로 치지 않는 말(떼고 난 뒤 기준)
_STOPWORDS = frozenset({
    "것", "수", "등", "및", "때", "중", "더", "또는", "그리고", "하지만", "그러나", "있는", "있다", "없다", "없는",
    "같은", "같다", "위해", "대한", "통해", "경우", "따라", "모든", "각각", "어떤", "이것", "그것", "여기",
    "시작", "끝", "종료", "the", "an", "of", "to", "and", "or", "is", "are", "in", "on", "for", "by", "with",
    "start", "end",
})
_WORD = re.compile(r"\w+")
_HANGUL = re.compile(r"[가-힣]")
SHORT_TOKENS = 3  # 핵심어가 이 수 이하면 '짧은 말', 넘으면 '긴 글'
LONG_OVERLAP = 0.5  # 긴 글은 핵심어 중 이 비율 이상이 자료에 있으면 찾음


def _nfkc(text: str) -> str:
    return unicodedata.normalize("NFKC", text or "").lower()


def squash(text: str) -> str:
    """공백·문장부호·밑줄을 모두 지우고 소문자로(NFKC). '시간 복잡도'와 '시간복잡도'를 같게 본다."""
    return re.sub(r"[\W_]+", "", _nfkc(text))


def _stem(token: str) -> str:
    if _HANGUL.search(token):
        for end in _ENDINGS:
            if token.endswith(end) and len(token) - len(end) >= 2:
                return token[: -len(end)]
    return token


def core_tokens(text: str) -> list[str]:
    """핵심어: 낱말로 나누고 조사·어미를 하나 뗀 뒤, 2자 미만과 흔한 말을 뺀 것(순서 유지, 겹침 제거)."""
    out: list[str] = []
    for raw in _WORD.findall(_nfkc(text).replace("_", " ")):
        t = _stem(raw)
        if len(t) >= 2 and t not in _STOPWORDS and t not in out:
            out.append(t)
    return out


@dataclass
class _Source:
    squashed: str
    tokens: frozenset[str]

    @classmethod
    def of(cls, text: str) -> _Source:
        words = _WORD.findall(_nfkc(text).replace("_", " "))
        return cls(squash(text), frozenset(words) | frozenset(_stem(w) for w in words))


def found_in(text: str, src: _Source) -> bool | None:
    """text의 핵심 글이 자료에 있는가. 확인할 글이 없으면 None(근거율 계산에서 뺀다).

    - 흔한 말만 있으면('시작', '끝' 등) 확인하지 않는다(None).
    - 짧은 말(핵심어 3개 이하: 용어·정답·노드 이름 등): 공백·문장부호를 지운 글이 자료에 통째로 있거나,
      핵심어가 모두 자료에 있으면 찾음. 영문·숫자로만 된 2자 이하 한 낱말(예: 'I')은 자료의 낱말과 똑같아야 찾음.
    - 긴 글(핵심어 4개 이상: 뜻·단계·강조점 등): 핵심어의 절반 이상이 자료에 있으면 찾음.
    핵심어가 자료에 '있다'는 것은 조사를 뗀 핵심어가 공백을 지운 자료 글 안에 들어 있다는 뜻이다.
    """
    whole = squash(text)
    words = [_stem(w) for w in _WORD.findall(_nfkc(text).replace("_", " "))]
    if not whole or all(w in _STOPWORDS for w in words):
        return None  # 확인할 글이 없음(빈 글, '시작'·'끝' 같은 말만)
    tokens = core_tokens(text)
    if len(tokens) <= SHORT_TOKENS:
        if len(whole) <= 2 and whole.isascii() and len(words) == 1:  # 'O(1)'처럼 낱말이 여럿이면 통째로 찾기
            return whole in src.tokens
        if whole in src.squashed:
            return True
        return bool(tokens) and all(t in src.squashed for t in tokens)
    hits = sum(1 for t in tokens if t in src.squashed)
    return hits / len(tokens) >= LONG_OVERLAP


# ---------------------------------------------------------------------------
# 1층: 근거 확인
# ---------------------------------------------------------------------------


def _both(*results: bool | None) -> bool | None:
    """여러 칸을 함께 볼 때: 확인할 칸이 하나도 없으면 None, 하나라도 못 찾으면 False."""
    checked = [r for r in results if r is not None]
    if not checked:
        return None
    return all(checked)


def ground(tool_key: str, data: dict[str, Any], source_text: str, note_text: str = "") -> dict[str, Any]:
    """도구 결과(data)의 항목마다 핵심 글이 자료에 있는지. content.grounding에 그대로 저장한다.

    source_text: 고른 자료 본문을 이은 것(교차분석은 강의안 쪽), note_text: 교차분석의 '내 필기' 쪽.
    반환: {"rule": 1, "items": {항목 키: true/false}, "checked": 확인한 항목 수, "found": 찾은 수,
           "rate": found/checked(소수 셋째 자리, 확인한 항목이 없으면 None)}.
    확인할 핵심 글이 없는 항목(예: 순서도의 '시작')은 items에 넣지 않는다.
    """
    src = _Source.of(source_text)
    items: dict[str, bool] = {}

    def put(key: str, result: bool | None) -> None:
        if result is not None:
            items[key] = bool(result)

    if tool_key == "vocab":
        for i, c in enumerate(data.get("cards", [])):
            term = found_in(c.get("term", ""), src)
            definition = found_in(c.get("definition", ""), src)  # 뜻은 확인할 핵심어가 없으면(None) 용어만 본다
            put(f"cards.{i}", None if term is None else term and definition is not False)
    elif tool_key == "flowchart":
        for i, s in enumerate(data.get("steps", [])):
            put(f"steps.{i}", found_in(s.get("text", ""), src))
    elif tool_key == "mindmap":
        for n in data.get("nodes", []):
            put(f"nodes.{n.get('id')}", found_in(n.get("text", ""), src))
    elif tool_key == "summary":
        for i, t in enumerate(data.get("key_terms", [])):
            put(f"key_terms.{i}", found_in(t, src))
    elif tool_key == "quiz":
        for i, b in enumerate(data.get("blanks", [])):
            put(f"blanks.{i}", found_in(b.get("answer", ""), src))
        for i, q in enumerate(data.get("questions", [])):
            choices = q.get("choices", [])
            idx = q.get("answer_index", -1)
            put(f"questions.{i}", found_in(choices[idx], src) if 0 <= idx < len(choices) else False)
    elif tool_key == "compare":
        notes = _Source.of(note_text)
        for i, m in enumerate(data.get("missing", [])):
            put(f"missing.{i}", found_in(m.get("concept", ""), src))
        for i, m in enumerate(data.get("covered", [])):
            put(f"covered.{i}", found_in(m.get("concept", ""), notes))
        for i, m in enumerate(data.get("emphasis", [])):
            put(f"emphasis.{i}", found_in(m.get("point", ""), src))
        for i, m in enumerate(data.get("mismatches", [])):
            put(f"mismatches.{i}", _both(found_in(m.get("lecture", ""), src), found_in(m.get("notes", ""), notes)))
    found = sum(1 for v in items.values() if v)
    return {"rule": GROUNDING_RULE, "items": items, "checked": len(items), "found": found,
            "rate": round(found / len(items), 3) if items else None}


# ---------------------------------------------------------------------------
# 2층: 사용자 수정·틀림 표시
# ---------------------------------------------------------------------------

# 도구별 항목 목록 칸(순서대로). 요약본의 주제(sections)는 근거 확인 대상은 아니지만 수정·틀림 표시의 항목이다
_LISTS: dict[str, tuple[str, ...]] = {
    "vocab": ("cards",),
    "flowchart": ("steps",),
    "mindmap": ("nodes",),
    "summary": ("sections", "key_terms"),
    "quiz": ("blanks", "questions"),
    "compare": ("missing", "covered", "emphasis", "mismatches"),
}


def _list(data: dict[str, Any] | None, name: str) -> list[Any]:
    value = (data or {}).get(name)
    return value if isinstance(value, list) else []


def item_keys(tool_key: str, data: dict[str, Any] | None) -> list[str]:
    """그 결과의 항목 키 전부(화면 순서)."""
    keys: list[str] = []
    for name in _LISTS.get(tool_key, ()):
        if name == "nodes":
            keys += [f"nodes.{n.get('id')}" for n in _list(data, name) if isinstance(n, dict)]
        else:
            keys += [f"{name}.{i}" for i in range(len(_list(data, name)))]
    return keys


def original_data(content: dict[str, Any] | None) -> dict[str, Any]:
    """처음 만든 결과: 고친 적이 있으면 content.original.data, 아니면 지금 결과."""
    content = content or {}
    original = content.get("original")
    if isinstance(original, dict) and isinstance(original.get("data"), dict):
        return original["data"]
    data = content.get("data")
    return data if isinstance(data, dict) else {}


@dataclass
class Alignment:
    """처음 결과와 지금 결과를 항목 단위로 맞춘 것."""

    origin: dict[str, str] = field(default_factory=dict)  # 지금 항목 키 → 그대로인 처음 항목 키
    changed: list[str] = field(default_factory=list)  # 처음 항목 키(내용이 바뀜)
    removed: list[str] = field(default_factory=list)  # 처음 항목 키(지워짐)
    added: list[str] = field(default_factory=list)  # 지금 항목 키(새로 더함)
    total: int = 0  # 처음 결과의 항목 수


def _sig(item: Any) -> str:
    return json.dumps(item, ensure_ascii=False, sort_keys=True)


def align(tool_key: str, original: dict[str, Any] | None, current: dict[str, Any] | None) -> Alignment:
    """항목 맞추기. 목록은 순서를 지키는 가장 긴 일치(difflib)로 맞추고, 같은 자리에서 바뀐 것은 '바뀜',
    짝이 없는 처음 항목은 '지움', 짝이 없는 지금 항목은 '더함'. 마인드맵은 노드 번호로 맞춘다
    (번호가 같고 글·위 노드가 같으면 그대로, 다르면 바뀜).
    """
    out = Alignment()
    for name in _LISTS.get(tool_key, ()):
        a, b = _list(original, name), _list(current, name)
        out.total += len(a)
        if name == "nodes":
            before = {n.get("id"): n for n in a if isinstance(n, dict)}
            after = {n.get("id"): n for n in b if isinstance(n, dict)}
            for nid, n in before.items():
                m = after.get(nid)
                if m is None:
                    out.removed.append(f"nodes.{nid}")
                elif (m.get("text"), m.get("parent")) == (n.get("text"), n.get("parent")):
                    out.origin[f"nodes.{nid}"] = f"nodes.{nid}"
                else:
                    out.changed.append(f"nodes.{nid}")
            out.added += [f"nodes.{nid}" for nid in after if nid not in before]
            continue
        matcher = difflib.SequenceMatcher(None, [_sig(x) for x in a], [_sig(x) for x in b], autojunk=False)
        for op, i1, i2, j1, j2 in matcher.get_opcodes():
            if op == "equal":
                for k in range(i2 - i1):
                    out.origin[f"{name}.{j1 + k}"] = f"{name}.{i1 + k}"
                continue
            pairs = min(i2 - i1, j2 - j1)
            out.changed += [f"{name}.{i1 + k}" for k in range(pairs)]
            out.removed += [f"{name}.{i}" for i in range(i1 + pairs, i2)]
            out.added += [f"{name}.{j}" for j in range(j1 + pairs, j2)]
    return out


def edit_stats(tool_key: str, content: dict[str, Any] | None) -> dict[str, Any]:
    """산출물 하나의 수정 정도. 반환: {"items": 처음 항목 수, "changed", "removed", "added",
    "edit_rate": (changed + removed) / items(항목이 없으면 None), "known": 처음 결과가 보관돼 비교할 수 있는지}.

    고친 적이 없으면 모두 0(known=True). 11/19 이전에 고친 산출물은 처음 결과가 없어 known=False이고 0으로 센다.
    """
    content = content or {}
    has_original = isinstance(content.get("original"), dict)
    current = content.get("data") if isinstance(content.get("data"), dict) else {}
    al = align(tool_key, original_data(content), current)
    if not has_original:
        al = Alignment(total=al.total)
    known = has_original or not content.get("edited")
    rate = round((len(al.changed) + len(al.removed)) / al.total, 3) if al.total else None
    return {"items": al.total, "changed": len(al.changed), "removed": len(al.removed), "added": len(al.added),
            "edit_rate": rate, "known": known}


# ---------------------------------------------------------------------------
# 집계
# ---------------------------------------------------------------------------


def _blank_row() -> dict[str, Any]:
    return {"artifacts": 0, "grounded_artifacts": 0, "avg_grounding_rate": None, "grounding_checked": 0,
            "grounding_found": 0, "edited_artifacts": 0, "edited_ratio": None, "items": 0, "changed_items": 0,
            "removed_items": 0, "added_items": 0, "item_edit_rate": None, "flagged_items": 0, "flagged_artifacts": 0,
            "_rates": []}


def ai_quality(session: Session, *, since: datetime, until: datetime | None = None,
               exclude_user_ids: Collection[uuid.UUID] = ()) -> dict[str, Any]:
    """AI 산출물 품질 집계(서비스 전체, 사람별 목록 없음). LLM을 부르지 않는다. 관리자 API는 아직 없다.

    대상: since 이후(until이 있으면 그 전까지) 만든 산출물 중 AI 도구 결과(content.tool이 있는 것).
    exclude_user_ids: 팀 계정 등 셈에서 뺄 사용자(6번 묶음에서 파일럿 참가자 구분과 함께 쓸 자리).

    반환 형식:
        {
          "since": ISO 시각, "until": ISO 시각 또는 None,
          "tools": {도구 키(vocab·flowchart·mindmap·summary·quiz·compare, 6개 모두): 줄},
          "total": 줄(6개 도구를 합친 것),
        }
        줄 = {
          "artifacts": 산출물 수,
          "grounded_artifacts": 근거율이 있는 산출물 수(11/19 이후 만든 것 중 확인할 항목이 있던 것),
          "avg_grounding_rate": 산출물별 근거율의 평균(소수 셋째 자리, 없으면 None),
          "grounding_checked": 근거를 확인한 항목 수 합, "grounding_found": 그중 자료에서 찾은 수,
          "edited_artifacts": 내용을 고쳐 저장한 산출물 수(제목만 바꾼 것은 아님),
          "edited_ratio": edited_artifacts / artifacts(없으면 None),
          "items": 처음 결과의 항목 수 합(비교할 수 있는 산출물만: 안 고친 것 + 처음 결과가 보관된 것),
          "changed_items": 바뀐 항목 수, "removed_items": 지운 항목 수, "added_items": 더한 항목 수,
          "item_edit_rate": (changed_items + removed_items) / items(없으면 None),
          "flagged_items": '틀림' 표시된 항목 수, "flagged_artifacts": 틀림 표시가 하나라도 있는 산출물 수,
        }
    """
    q = sa.select(Artifact.content).where(Artifact.created_at >= since)
    if until is not None:
        q = q.where(Artifact.created_at < until)
    if exclude_user_ids:
        q = q.where(Artifact.user_id.not_in(list(exclude_user_ids)))
    rows = {t: _blank_row() for t in TOOL_KEYS}
    for content in session.scalars(q):
        content = content if isinstance(content, dict) else {}
        tool = content.get("tool")
        if tool not in rows:
            continue
        row = rows[tool]
        row["artifacts"] += 1
        g = content.get("grounding")
        if isinstance(g, dict) and g.get("rate") is not None:
            row["grounded_artifacts"] += 1
            row["_rates"].append(float(g["rate"]))
            row["grounding_checked"] += int(g.get("checked") or 0)
            row["grounding_found"] += int(g.get("found") or 0)
        if content.get("edited"):
            row["edited_artifacts"] += 1
        stats = edit_stats(tool, content)
        if stats["known"]:
            row["items"] += stats["items"]
            row["changed_items"] += stats["changed"]
            row["removed_items"] += stats["removed"]
            row["added_items"] += stats["added"]
        flags = content.get("flags")
        if isinstance(flags, dict) and flags:
            row["flagged_items"] += len(flags)
            row["flagged_artifacts"] += 1

    total = _blank_row()
    for row in rows.values():
        for k, v in row.items():
            if k == "_rates":
                total[k] += v
            elif isinstance(v, int):
                total[k] += v
    for row in [*rows.values(), total]:
        rates = row.pop("_rates")
        row["avg_grounding_rate"] = round(sum(rates) / len(rates), 3) if rates else None
        row["edited_ratio"] = round(row["edited_artifacts"] / row["artifacts"], 3) if row["artifacts"] else None
        row["item_edit_rate"] = (round((row["changed_items"] + row["removed_items"]) / row["items"], 3)
                                 if row["items"] else None)
    return {"since": since.isoformat(), "until": until.isoformat() if until else None, "tools": rows, "total": total}
