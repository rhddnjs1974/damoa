"""강의 녹음 전사본 읽기와 출제 암시 후보 찾기(11/26, docs/enrich.md '출제 암시'). 자체 구현, DB 없음.

11/25 회의(박해용 제안): 강의 녹음을 올리면 교수님이 강조한 곳을 카드로 보여 준다. 강의 자료(글자)에는 "반드시 나온다" 같은
말이 없지만, 강의를 받아 적은 전사본에는 교수님 말이 그대로 있어서 강조 표현으로 후보를 찾을 수 있다.

1단계(여기, 비용 없음): 강조 표현 사전과 반복으로 후보 문장을 고른다. 근거는 늘 전사본에 있는 원래 문장이다.
2단계(services/enrich.py, Claude): 후보만 보내 중요도·이유·개념을 정하고 오타를 고친 문장을 받는다. 원래 문장은 바꾸지 않는다.

읽는 전사본 꼴
- 다모아 브라우저 전사(Whisper): 줄마다 "[mm:ss] 문장" 또는 "[h:mm:ss] 문장"
- 클로바노트 내보내기: "참석자 1 00:23" 같은 머리 줄 다음에 말한 내용
- 시각이 없는 글자: 시각 없이 문장만
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

__all__ = [
    "CUES",
    "Candidate",
    "Sentence",
    "find_candidates",
    "format_time",
    "looks_like_transcript",
    "parse_transcript",
]

MAX_CANDIDATES = 40  # Claude에 보내는 후보 수 상한(정한 값). 강의 1시간 반이면 보통 이보다 적다(실측 전, 어림)
CONTEXT_CHARS = 320  # 후보마다 앞뒤 문맥 상한(정한 값)

# (표현, 가중치). 가중치 3 이상이면 '높음', 2면 '중간'. 음수는 '낮음'(시험에 안 나온다고 한 곳)
CUES: tuple[tuple[str, int], ...] = (
    ("시험에 나", 3), ("시험 나", 3), ("시험에 꼭", 3), ("출제", 3), ("반드시", 3), ("무조건", 3), ("꼭 나", 3),
    ("외우", 3), ("외워", 3), ("암기", 3), ("중요합니다", 3), ("중요해요", 3), ("중요하다", 3), ("중요한 거", 3),
    ("기억해", 2), ("기억하", 2), ("핵심", 2), ("중요", 2), ("주의", 2), ("헷갈", 2), ("포인트", 2), ("강조", 2),
    ("다시 한 번", 2), ("다시 한번", 2), ("정리하면", 2), ("알아 두", 2), ("알아두", 2), ("체크", 2), ("놓치", 2),
    ("시험에 안 나", -3), ("시험에는 안", -3), ("안 나와", -3), ("참고만", -2), ("넘어가", -2), ("몰라도", -2),
    ("중요하지 않", -3), ("가볍게", -1),
)

_BRACKET = re.compile(r"^\s*\[(?:(\d{1,2}):)?(\d{1,2}):(\d{2})(?:\.\d+)?\]\s*(.*)$")
_CLOVA_HEAD = re.compile(r"^\s*\S.{0,30}?\s(?:(\d{1,2}):)?(\d{1,2}):(\d{2})\s*$")
_SPLIT = re.compile(r"(?<=[.?!])\s+|(?<=[다요죠까])\s+(?=[가-힣A-Za-z0-9\"'(])")


@dataclass(frozen=True)
class Sentence:
    index: int
    text: str
    start_sec: float | None


@dataclass
class Candidate:
    position: int  # 첫 문장 번호
    start_sec: float | None
    quote: str  # 강조 표현이 든 원래 문장(들)
    context: str  # 앞뒤 문장을 붙인 문맥(Claude에 보냄)
    score: int
    cues: list[str] = field(default_factory=list)
    repeated: list[str] = field(default_factory=list)  # 이 문장에 든, 강의 중 자주 반복된 낱말

    @property
    def importance(self) -> str:
        if self.score < 0:
            return "low"
        return "high" if self.score >= 3 else "mid"


def _secs(h: str | None, m: str, s: str) -> float:
    return int(h or 0) * 3600 + int(m) * 60 + int(s)


def format_time(seconds: float | None) -> str:
    if seconds is None:
        return ""
    total = int(seconds)
    h, rest = divmod(total, 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def looks_like_transcript(text: str) -> bool:
    """시각 표시가 붙은 줄이 10줄 이상이면 전사본으로 본다(정한 값)."""
    lines = text.splitlines()
    stamped = sum(1 for ln in lines if _BRACKET.match(ln) or _CLOVA_HEAD.match(ln))
    return stamped >= 10


def parse_transcript(text: str) -> list[Sentence]:
    """전사본을 문장 목록으로. 각 문장에 그 문장이 든 줄(구간)의 시각을 붙인다."""
    chunks: list[tuple[float | None, str]] = []
    current: float | None = None
    for line in text.splitlines():
        if not line.strip():
            continue
        m = _BRACKET.match(line)
        if m:
            chunks.append((_secs(m.group(1), m.group(2), m.group(3)), m.group(4)))
            continue
        h = _CLOVA_HEAD.match(line)
        if h and len(line.strip()) <= 40:
            current = _secs(h.group(1), h.group(2), h.group(3))
            continue
        chunks.append((current, line))
    out: list[Sentence] = []
    for start, body in chunks:
        for piece in _SPLIT.split(body.strip()):
            piece = piece.strip()
            if len(piece) >= 2:
                out.append(Sentence(len(out), piece, start))
    return out


def _cues_in(text: str) -> tuple[int, list[str]]:
    found: list[str] = []
    score = 0
    negative = 0
    for cue, weight in CUES:
        if cue in text and not any(cue in f for f in found):
            found.append(cue)
            if weight < 0:
                negative = min(negative, weight)
            else:
                score = max(score, weight)
    if negative < 0:
        return negative, found
    # 강조 표현이 둘 이상이면 한 단계 높인다(예: "중요" + "기억해")
    return (score + 1 if len(found) >= 2 and score == 2 else score), found


def find_candidates(sentences: list[Sentence], *, dictionary: Mapping[str, int] | None = None,
                    limit: int = MAX_CANDIDATES) -> list[Candidate]:
    """강조 표현이 든 문장과, 강의 중 많이 반복된 과목 낱말이 든 문장을 후보로. 점수 높은 순으로 limit개, 원래 순서로 돌려준다."""
    from app.domain.enrich.terms import tokenize as tok

    dictionary = dictionary or {}
    words_per: list[list[str]] = [tok(s.text) for s in sentences]
    freq: Counter[str] = Counter(w for ws in words_per for w in set(ws))
    # 과목 사전에 있으면서 강의 중 여러 문장에 나온 낱말(상위 10개)을 '반복된 개념'으로 본다
    # 사전이 없으면(과목을 모름) 반복으로는 고르지 않는다. 사전 없이 세면 '설명', '부분' 같은 말이 후보를 채운다(시험에서 찾음)
    repeated = {w for w, n in freq.most_common(60) if n >= 4 and w in dictionary} if dictionary else set()
    repeated = set(sorted(repeated, key=lambda w: -freq[w])[:10])
    picked: list[Candidate] = []
    used: set[int] = set()
    for s, ws in zip(sentences, words_per, strict=True):
        score, cues = _cues_in(s.text)
        rep = sorted({w for w in ws if w in repeated})
        if not cues and not rep:
            continue
        if not cues:
            if len(rep) < 2:
                continue  # 반복 낱말 하나만 든 평범한 문장은 너무 많아 뺀다
            score = 2
        if s.index in used:
            continue
        before = sentences[s.index - 1].text if s.index > 0 else ""
        after = sentences[s.index + 1].text if s.index + 1 < len(sentences) else ""
        context = f"{before} {s.text} {after}".strip()
        if len(context) > CONTEXT_CHARS:
            context = s.text[:CONTEXT_CHARS]
        picked.append(Candidate(s.index, s.start_sec, s.text, context, score, cues, rep))
        used.add(s.index)
    picked = _merge_adjacent(picked)
    picked.sort(key=lambda c: (-abs(c.score), c.position))
    kept = sorted(picked[:limit], key=lambda c: c.position)
    return kept


def _merge_adjacent(cands: list[Candidate]) -> list[Candidate]:
    """바로 이어지는 문장의 후보는 한 카드로("중요하니까" + "다시 한 번 기억해 두세요"). 강조와 '안 나온다'는 섞지 않는다.

    11/26 브라우저 전사 시험에서 찾음: Whisper가 한 말을 짧은 문장 여럿으로 끊어 같은 강조가 카드 두세 장으로 나뉘었다.
    """
    out: list[Candidate] = []
    for c in sorted(cands, key=lambda c: c.position):
        prev = out[-1] if out else None
        last_pos = prev.position + prev.quote.count("\n") if prev else -2
        if prev and c.position == last_pos + 1 and (prev.score < 0) == (c.score < 0):
            prev.quote = f"{prev.quote}\n{c.quote}"
            prev.context = f"{prev.context} {c.context}"[: CONTEXT_CHARS * 2]
            prev.score = min(prev.score, c.score) if c.score < 0 else max(prev.score, c.score)
            prev.cues = list(dict.fromkeys(prev.cues + c.cues))
            prev.repeated = sorted(set(prev.repeated) | set(c.repeated))
            continue
        out.append(c)
    return out


def transcript_text(lines: Iterable[tuple[float | None, str]]) -> str:
    """(시각, 문장) 목록을 다모아 전사본 꼴 글자로(시험·스크립트용)."""
    return "\n".join(f"[{format_time(t)}] {s}" if t is not None else s for t, s in lines)
