"""AI 결과 정확도 검증 1·2층(11/19, 팀원 피드백 5-1). 자체 구현, LLM을 새로 부르지 않는다. 설명은 docs/ai-tools.md.

1층 근거 확인(ground): 산출물을 만들 때 항목마다 핵심 글이 고른 자료 본문에 있는지 규칙으로 맞춰 본다.
2층 사용자 수정(align, edit_stats): 처음 고쳐 저장할 때 원래 생성 결과를 content.original에 한 번 보관하고,
    항목 단위로 그대로·바뀜·지움·더함을 센다. 항목마다 '틀림' 표시(content.flags)를 둘 수 있다.
집계(ai_quality): 도구별 산출물 수(지운 것 포함), 평균 근거율, 고친 산출물 비율, 항목 수정률, 틀림 표시 수.
    사람별 목록은 없다. 지운 산출물은 지울 때 남긴 품질 요약(quality_summary, 사람 칸 없음)으로 센다.
3층(사람이 직접 채점)은 6번 묶음.

항목 키(item_keys): 도구 결과(content.data) 안의 목록 칸 이름과 순서 번호. 마인드맵만 노드 번호(id)를 쓴다
(화면에서 노드를 고쳐도 번호가 유지되므로). 근거 확인·틀림 표시의 키는 늘 '처음 만든 결과' 기준이다.
"""

from __future__ import annotations

import bisect
import difflib
import json
import re
import unicodedata
import uuid
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.domain.models import Artifact, EventLog, UserCohort
from app.domain.services.metric_scope import in_scope, scope_cohorts

__all__ = [
    "DELETED_EVENT",
    "GROUNDING_RULE",
    "Alignment",
    "ai_quality",
    "align",
    "edit_stats",
    "ground",
    "item_keys",
    "legacy_edited",
    "original_data",
    "quality_summary",
]

# 규칙을 바꾸면 올린다. 집계(ai_quality)는 지금 규칙 번호로 확인한 근거율만 평균낸다(예전 결과와 섞지 않게).
# 2(11/19 검토): 영문·숫자는 낱말 단위, 짧은 말의 한 글자 낱말도 맞춤, 공백을 넘는 부분 일치는 한글 낱말 경계에서만
GROUNDING_RULE = 2
TOOL_KEYS = ("vocab", "flowchart", "mindmap", "summary", "quiz", "compare")
DELETED_EVENT = "artifact.deleted"  # 지운 산출물의 품질 요약(사람 칸 없음). quality_summary 참고

# ---------------------------------------------------------------------------
# 글 정규화
# ---------------------------------------------------------------------------

# 낱말 끝에서 떼는 조사·어미(긴 것부터 하나만, 떼고 남는 글자가 2자 이상일 때만)
_ENDING_SET = frozenset({
    "으로써", "으로서", "에서는", "에서도", "에게서", "이라는", "이라고", "이므로", "하므로",
    "에서", "으로", "에게", "까지", "부터", "보다", "처럼", "마다", "이며", "이고", "이다", "이나",
    "하는", "하고", "하여", "해서", "한다", "된다", "되는", "되어", "라는", "라고", "에는", "에도",
    "와는", "과는", "들은", "들이", "들을", "들의", "하다", "되다",
    "은", "는", "이", "가", "을", "를", "의", "에", "로", "와", "과", "도", "만", "다", "인", "한", "된", "며", "고", "들",
})
_ENDINGS = tuple(sorted(_ENDING_SET, key=len, reverse=True))
# 핵심어로 치지 않는 말(떼고 난 뒤 기준)
_STOPWORDS = frozenset({
    "것", "수", "등", "및", "때", "중", "더", "또는", "그리고", "하지만", "그러나", "있는", "있다", "없다", "없는",
    "같은", "같다", "위해", "대한", "통해", "경우", "따라", "모든", "각각", "어떤", "이것", "그것", "여기",
    "시작", "끝", "종료", "the", "an", "of", "to", "and", "or", "is", "are", "in", "on", "for", "by", "with",
    "start", "end",
})
# 낱말 덩어리: 영문·숫자, 한글, 그 밖의 글자를 서로 나눈다('3개' → '3'·'개', 'LIFO는' → 'lifo'·'는')
_CHUNK = re.compile(r"[a-z0-9]+|[가-힣]+|[^\W_a-z0-9가-힣]+")
_HANGUL_WORD = re.compile(r"[가-힣]+")
SHORT_TOKENS = 3  # 핵심어(2자 이상)가 이 수 이하면 '짧은 말', 넘으면 '긴 글'
LONG_OVERLAP = 0.5  # 긴 글은 핵심어 중 이 비율 이상이 자료에 있으면 찾음


def _nfkc(text: str) -> str:
    return unicodedata.normalize("NFKC", text or "").lower().replace("_", " ")


def squash(text: str) -> str:
    """공백·문장부호·밑줄을 모두 지우고 소문자로(NFKC). '시간 복잡도'와 '시간복잡도'를 같게 본다."""
    return re.sub(r"[\W_]+", "", _nfkc(text))


def _chunks(text: str) -> list[str]:
    return _CHUNK.findall(_nfkc(text))


def _stem(token: str) -> str:
    if _HANGUL_WORD.fullmatch(token):
        for end in _ENDINGS:
            if token.endswith(end) and len(token) - len(end) >= 2:
                return token[: -len(end)]
    return token


def _heads(word: str) -> set[str]:
    """자료 낱말의 머리: 낱말 그대로와 끝의 조사·어미 하나를 뗀 것(한 글자만 남아도). '힙을' → {'힙을', '힙'}."""
    out = {word, _stem(word)}
    if _HANGUL_WORD.fullmatch(word):
        out |= {word[: -len(e)] for e in _ENDINGS if word.endswith(e) and len(word) > len(e)}
    return out


def _content_words(text: str) -> list[tuple[str, str]]:
    """낱말 덩어리 중 조사·어미만으로 된 것('는', '하는')과 흔한 말을 뺀 것. (조사를 뗀 꼴, 원래 꼴), 순서 유지."""
    out: list[tuple[str, str]] = []
    for raw in _chunks(text):
        if raw in _ENDING_SET or raw in _STOPWORDS:
            continue
        t = _stem(raw)
        if t not in _STOPWORDS:
            out.append((t, raw))
    return out


def _token_forms(text: str, *, short: bool = False) -> dict[str, set[str]]:
    """핵심어(조사를 뗀 꼴) → 그 핵심어의 원래 꼴들. short의 뜻은 core_tokens."""
    out: dict[str, set[str]] = {}
    for t, raw in _content_words(text):
        if short or len(t) >= 2:
            out.setdefault(t, set()).add(raw)
    return out


def core_tokens(text: str, *, short: bool = False) -> list[str]:
    """핵심어: 낱말로 나누고 조사·어미를 하나 뗀 뒤 흔한 말을 뺀 것(순서 유지, 겹침 제거).

    short=False(분류·긴 글)면 2자 미만을 버리고, short=True(짧은 말)면 한 글자 낱말('힙', 'B', '3')도 남긴다.
    """
    return list(_token_forms(text, short=short))


@dataclass
class _Source:
    """맞춰 볼 자료 본문을 한 번만 정리해 둔 것."""

    words: frozenset[str]  # 영문·숫자·기타 낱말과 한글 낱말의 머리(_heads). 낱말 단위 비교용
    hangul: str  # 한글 낱말을 '|'로 이은 것. 한 낱말 안의 부분 일치용('구조' ⊂ '자료구조')
    run: str  # 공백만 사이에 둔 한글 낱말을 붙여 이은 것(다른 글자가 끼면 '|'로 끊음). 낱말을 넘는 일치용
    starts: frozenset[int]  # run 안에서 낱말이 시작하는 자리
    ends: list[int]  # run 안에서 낱말이 끝나는 자리(오름차순)

    @classmethod
    def of(cls, text: str) -> _Source:
        norm = _nfkc(text)
        others: set[str] = set()
        hangul: dict[str, None] = {}
        run: list[str] = []
        starts: list[int] = []
        ends: list[int] = []
        pos = 0
        prev_end = None
        for m in _CHUNK.finditer(norm):
            w = m.group()
            if not ("가" <= w[0] <= "힣"):  # 덩어리는 한 종류 글자로만 되어 있다
                others.add(w)
                prev_end = None
                continue
            hangul[w] = None
            if prev_end is None or not norm[prev_end:m.start()].isspace():
                run.append("|")
                pos += 1
            starts.append(pos)
            run.append(w)
            pos += len(w)
            ends.append(pos)
            prev_end = m.end()
        words = set(others)
        for w in hangul:
            words |= _heads(w)
        return cls(frozenset(words), "|".join(hangul), "".join(run), frozenset(starts), ends)

    def has(self, token: str) -> bool:
        """핵심어 하나가 자료에 있는가.

        - 영문·숫자·기타 글자: 자료의 낱말과 똑같아야('ROM'은 'from'에 걸리지 않음). 자료의 '3개'는 '3'으로 본다.
        - 한글 한 글자: 자료 낱말의 머리와 똑같아야('힙'은 '힙을'에서 찾고 '힙스터'에서는 찾지 않음).
        - 한글 2자 이상: 자료의 한 낱말 안에 들어 있거나, 낱말 처음에서 시작해 공백을 넘어 이어지고
          낱말 끝(또는 조사·어미 바로 앞)에서 끝나야 한다('시간복잡도'는 '시간 복잡도는'에서 찾고,
          '이진'은 '이 진행'에서 찾지 않음).
        """
        if not _HANGUL_WORD.fullmatch(token):
            return token in self.words
        if len(token) == 1:
            return token in self.words
        if token in self.hangul:
            return True
        i = self.run.find(token)
        while i != -1:
            j = i + len(token)
            if i in self.starts:
                end = self.ends[bisect.bisect_left(self.ends, j)]  # 마지막 글자가 든 낱말의 끝
                if j == end or self.run[j:end] in _ENDING_SET:
                    return True
            i = self.run.find(token, i + 1)
        return False


def found_in(text: str, src: _Source) -> bool | None:
    """text의 핵심 글이 자료에 있는가. 확인할 글이 없으면 None(근거율 계산에서 뺀다). 규칙 번호 GROUNDING_RULE.

    - 흔한 말이나 조사만 있으면('시작', '끝' 등) 확인하지 않는다(None).
    - 짧은 말(2자 이상 핵심어가 3개 이하: 용어·정답·노드 이름 등): 한 글자 낱말까지 포함한 핵심어가
      모두 자료에 있어야 찾음('B-트리'는 'b'와 '트리'가 모두 있어야, '2-3 트리'는 '2'·'3'·'트리').
    - 긴 글(2자 이상 핵심어 4개 이상: 뜻·단계·강조점 등): 그 핵심어의 절반 이상이 자료에 있으면 찾음.
    핵심어가 자료에 '있다'의 뜻은 _Source.has.
    """
    if not _content_words(text):
        return None  # 확인할 글이 없음(빈 글, '시작'·'끝' 같은 말만)

    def has(t: str, raws: set[str]) -> bool:  # 조사를 뗀 꼴이나 원래 꼴('시간복잡도'는 '도'를 떼면 '시간복잡')
        return src.has(t) or any(src.has(r) for r in raws if r != t)

    tokens = _token_forms(text)
    if len(tokens) <= SHORT_TOKENS:
        return all(has(t, raws) for t, raws in _token_forms(text, short=True).items())
    hits = sum(1 for t, raws in tokens.items() if has(t, raws))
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
    반환: {"rule": GROUNDING_RULE, "items": {항목 키: true/false}, "checked": 확인한 항목 수, "found": 찾은 수,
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
    moved: list[str] = field(default_factory=list)  # 처음 항목 키(마인드맵: 글은 그대로, 위 노드만 바뀜. origin에도 있음)
    total: int = 0  # 처음 결과의 항목 수


def _sig(item: Any) -> str:
    return json.dumps(item, ensure_ascii=False, sort_keys=True)


def align(tool_key: str, original: dict[str, Any] | None, current: dict[str, Any] | None) -> Alignment:
    """항목 맞추기. 목록은 순서를 지키는 가장 긴 일치(difflib)로 맞추고, 같은 자리에서 바뀐 것은 '바뀜',
    짝이 없는 처음 항목은 '지움', 짝이 없는 지금 항목은 '더함'. 마인드맵은 노드 번호로 맞춘다
    (번호가 같고 글이 같으면 그대로, 글이 다르면 바뀜). 마인드맵에서 글은 같고 위 노드만 바뀐 것
    (예: 화면의 '빼기'가 뺀 노드의 아이를 가운데로 옮김)은 그대로로 보고 moved에 따로 적는다.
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
                elif m.get("text") == n.get("text"):
                    out.origin[f"nodes.{nid}"] = f"nodes.{nid}"
                    if m.get("parent") != n.get("parent"):
                        out.moved.append(f"nodes.{nid}")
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


def legacy_edited(content: dict[str, Any] | None) -> bool:
    """11/19 이전에 고친 산출물: 고친 표시는 있는데 처음 결과(original)가 보관되지 않아 AI가 만든 항목을 모름."""
    content = content or {}
    return bool(content.get("edited")) and not isinstance(content.get("original"), dict)


def edit_stats(tool_key: str, content: dict[str, Any] | None) -> dict[str, Any]:
    """산출물 하나의 수정 정도. 반환: {"items": 처음 항목 수, "changed", "removed", "added",
    "moved": 마인드맵에서 글은 그대로이고 위 노드만 바뀐 수(수정률에 넣지 않음),
    "edit_rate": (changed + removed) / items(항목이 없으면 None), "known": 처음 결과가 보관돼 비교할 수 있는지}.

    고친 적이 없으면 모두 0(known=True). 11/19 이전에 고친 산출물(legacy_edited)은 처음 결과가 없어
    known=False이고 0으로 센다. 이런 산출물은 다시 고쳐 저장해도 처음 결과를 새로 만들지 않는다(산출물 API).
    """
    content = content or {}
    has_original = isinstance(content.get("original"), dict)
    current = content.get("data") if isinstance(content.get("data"), dict) else {}
    al = align(tool_key, original_data(content), current)
    if not has_original:
        al = Alignment(total=al.total)
    known = not legacy_edited(content)
    rate = round((len(al.changed) + len(al.removed)) / al.total, 3) if al.total else None
    return {"items": al.total, "changed": len(al.changed), "removed": len(al.removed), "added": len(al.added),
            "moved": len(al.moved), "edit_rate": rate, "known": known}


# ---------------------------------------------------------------------------
# 집계
# ---------------------------------------------------------------------------


def quality_summary(content: dict[str, Any] | None, created_at: datetime) -> dict[str, Any] | None:
    """산출물 하나의 품질 요약(사람 정보·글 없음). 집계에 쓰고, 산출물을 지울 때 event_logs(DELETED_EVENT,
    user_id 없음)의 props로 그대로 남긴다. AI 도구 결과가 아니거나 시연 합성(content.synthetic)이면 None.

    {"tool", "created_at": 만든 시각(UTC, 시 단위로 자름: 만든 기록과 짝짓기 어렵게),
     "grounding": {"rule", "checked", "found", "rate"} 또는 None, "edited": 내용을 고쳐 저장했는지,
     "edit": {"items", "changed", "removed", "added", "known"}, "flags": 틀림 표시 수}
    """
    content = content if isinstance(content, dict) else {}
    tool = content.get("tool")
    if tool not in TOOL_KEYS or content.get("synthetic"):
        return None
    g = content.get("grounding")
    grounding = None
    if isinstance(g, dict) and g.get("rate") is not None:
        grounding = {"rule": g.get("rule"), "checked": int(g.get("checked") or 0), "found": int(g.get("found") or 0),
                     "rate": float(g["rate"])}
    stats = edit_stats(tool, content)
    flags = content.get("flags")
    hour = created_at.replace(minute=0, second=0, microsecond=0)
    return {"tool": tool, "created_at": hour.isoformat(), "grounding": grounding, "edited": bool(content.get("edited")),
            "edit": {k: stats[k] for k in ("items", "changed", "removed", "added", "known")},
            "flags": len(flags) if isinstance(flags, dict) else 0}


def _blank_row() -> dict[str, Any]:
    return {"artifacts": 0, "deleted_artifacts": 0, "grounded_artifacts": 0, "avg_grounding_rate": None,
            "grounding_checked": 0, "grounding_found": 0, "edited_artifacts": 0, "edited_ratio": None, "items": 0,
            "changed_items": 0, "removed_items": 0, "added_items": 0, "item_edit_rate": None, "flagged_items": 0,
            "flagged_artifacts": 0, "_rates": []}


def _add(row: dict[str, Any], s: dict[str, Any]) -> None:
    row["artifacts"] += 1
    g = s.get("grounding")
    if isinstance(g, dict) and g.get("rule") == GROUNDING_RULE and g.get("rate") is not None:
        row["grounded_artifacts"] += 1
        row["_rates"].append(float(g["rate"]))
        row["grounding_checked"] += int(g.get("checked") or 0)
        row["grounding_found"] += int(g.get("found") or 0)
    if s.get("edited"):
        row["edited_artifacts"] += 1
    e = s.get("edit") or {}
    if e.get("known"):
        row["items"] += int(e.get("items") or 0)
        row["changed_items"] += int(e.get("changed") or 0)
        row["removed_items"] += int(e.get("removed") or 0)
        row["added_items"] += int(e.get("added") or 0)
    flags = int(s.get("flags") or 0)
    if flags:
        row["flagged_items"] += flags
        row["flagged_artifacts"] += 1


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def ai_quality(session: Session, *, since: datetime, until: datetime | None = None,
               exclude_user_ids: Collection[uuid.UUID] = (), scope: str | None = None) -> dict[str, Any]:
    """AI 산출물 품질 집계(서비스 전체, 사람별 목록 없음). LLM을 부르지 않는다.
    관리자 지표 API(GET /api/metrics/quality의 "ai")가 그대로 내보낸다.

    대상: since 이후(until이 있으면 그 전까지) 만든 산출물 중 AI 도구 결과(content.tool이 있는 것).
    - 지운 산출물도 센다: 지울 때 남긴 품질 요약(event_logs의 DELETED_EVENT, quality_summary 꼴)을
      만든 시각(시 단위) 기준으로 더한다. 그 기록에는 사람 칸이 없어 exclude_user_ids로 뺄 수 없다.
      이 기록을 남기기 전(11/19 검토 반영 전)에 지운 것과, 과목·계정을 지울 때 함께 지워진 것은 빠진다.
    - 시연 합성 산출물(content.synthetic, scripts/seed_demo.py)은 뺀다.
    - 근거율은 지금 규칙 번호(GROUNDING_RULE)로 확인한 것만 평균낸다(예전 규칙의 결과는 근거율 없음으로 본다).
    exclude_user_ids: 팀 계정 등 셈에서 뺄 사용자(남아 있는 산출물에만 적용).
    scope(11/20 6번 묶음, metric_scope): 남아 있는 산출물은 범위 안 사용자의 것만. 지운 산출물 기록은 사람 칸 대신
      지운 사람의 구분(props.cohort)으로 거른다. 구분이 없는 기록(11/20 이전)은 그때 사용자가 모두 팀원이었으므로 team으로 본다.

    반환 형식:
        {
          "since": ISO 시각, "until": ISO 시각 또는 None,
          "tools": {도구 키(vocab·flowchart·mindmap·summary·quiz·compare, 6개 모두): 줄},
          "total": 줄(6개 도구를 합친 것),
        }
        줄 = {
          "artifacts": 산출물 수(지운 것 포함),
          "deleted_artifacts": 그중 지운 산출물 수(화면 QualityMetrics에 '지운 것 N개'로 함께 보일 필드),
          "grounded_artifacts": 근거율이 있는 산출물 수(지금 규칙으로 확인한 것 중 확인할 항목이 있던 것),
          "avg_grounding_rate": 산출물별 근거율의 평균(소수 셋째 자리, 없으면 None),
          "grounding_checked": 근거를 확인한 항목 수 합, "grounding_found": 그중 자료에서 찾은 수,
          "edited_artifacts": 내용을 고쳐 저장한 산출물 수(제목만 바꾼 것, 내용이 같은 저장은 아님),
          "edited_ratio": edited_artifacts / artifacts(없으면 None),
          "items": 처음 결과의 항목 수 합(비교할 수 있는 산출물만: 안 고친 것 + 처음 결과가 보관된 것),
          "changed_items": 바뀐 항목 수, "removed_items": 지운 항목 수, "added_items": 더한 항목 수,
          "item_edit_rate": (changed_items + removed_items) / items(없으면 None),
          "flagged_items": '틀림' 표시된 항목 수, "flagged_artifacts": 틀림 표시가 하나라도 있는 산출물 수,
        }
    """
    q = sa.select(Artifact.content, Artifact.created_at).where(Artifact.created_at >= since)
    if until is not None:
        q = q.where(Artifact.created_at < until)
    if exclude_user_ids:
        q = q.where(Artifact.user_id.not_in(list(exclude_user_ids)))
    q = q.where(in_scope(Artifact.user_id, scope))
    cohorts = {str(c) for c in scope_cohorts(scope)} if scope is not None else None
    rows = {t: _blank_row() for t in TOOL_KEYS}
    for content, created_at in session.execute(q):
        s = quality_summary(content, created_at)
        if s is not None:
            _add(rows[s["tool"]], s)
    # 지운 산출물: 지운 시각은 만든 시각보다 늦으므로 since 이후에 남은 기록만 읽고, 만든 시각으로 다시 거른다
    lo, hi = _aware(since), _aware(until) if until is not None else None
    deleted = sa.select(EventLog.props).where(EventLog.name == DELETED_EVENT, EventLog.created_at >= since)
    for props in session.scalars(deleted):
        if not isinstance(props, dict) or props.get("tool") not in rows:
            continue
        if cohorts is not None and str(props.get("cohort") or UserCohort.TEAM) not in cohorts:
            continue
        try:
            made = _aware(datetime.fromisoformat(str(props.get("created_at"))))
        except ValueError:
            continue
        if made < lo or (hi is not None and made >= hi):
            continue
        row = rows[props["tool"]]
        _add(row, props)
        row["deleted_artifacts"] += 1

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
