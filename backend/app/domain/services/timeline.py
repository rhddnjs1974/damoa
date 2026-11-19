"""학기 타임라인(A안) 계산. 자체 구현.

- 학기 이름 정리: eClass 원문은 "2022년 여름학기", "2026년 하계계절학기"처럼 섞여 있어 연도·학기 구분으로
  같은 꼴의 이름을 만든다("2022년 여름 계절학기"). 원문은 그대로 함께 돌려준다.
- 빈 기간: 정규 학기(1학기·2학기) 사이에 기록이 없는 학기를 센다(휴학·군 복무 등. 이유는 모름).
  계절학기는 빠져도 빈 기간으로 치지 않는다.
- 학점 과목 구분(11/16 결정 "규칙 + 사용자 수정"): eClass는 학점 여부를 주지 않는다. 과목 이름이나 코드에
  "NN분반"이 있으면 학점 과목으로 본다(실제 데이터에서 학점 과목 46개와 학교 공통 교육·행사 16개가 이 규칙으로
  정확히 나뉨). 사용자가 고치면 courses.is_credit에 남기고(동기화는 이 칸을 건드리지 않음) 그 값을 먼저 쓴다.
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from dataclasses import dataclass, field
from typing import Literal

from app.domain.models import Course, Season, Term
from app.domain.normalize import UNKNOWN_TERM_SORT_KEY

__all__ = [
    "CreditBy",
    "Gap",
    "course_key",
    "credit_of",
    "find_gaps",
    "is_restricted",
    "regular_label",
    "term_label",
    "term_position",
]

CreditBy = Literal["user", "rule", "unknown"]

_SECTION_RE = re.compile(r"(?<!\d)\d{1,3}\s*분반")


def term_label(term: Term | None) -> str:
    """같은 꼴의 학기 이름. 해석하지 못한 학기("기본 학기")는 원문."""
    if term is None:
        return "학기 없음"
    if term.year is None or term.sort_key == UNKNOWN_TERM_SORT_KEY:
        return term.name
    names = {
        Season.SPRING: "1학기",
        Season.SUMMER: "여름 계절학기",
        Season.FALL: "2학기",
        Season.WINTER: "겨울 계절학기",
    }
    season = Season(term.season) if term.season is not None else Season.OTHER
    if season not in names:
        return term.name
    return f"{term.year}년 {names[season]}"


def is_restricted(course: Course) -> bool:
    """기간이 지나 eClass가 id만 주는 과목(처음 볼 때부터 제한돼 이름·코드·학기가 없음)."""
    return course.term_id is None and course.course_code is None and course.lms_state is None


def credit_of(course: Course) -> tuple[bool | None, CreditBy]:
    """(학점 과목인지, 누가 정했는지). 모르면 (None, 'unknown')."""
    if course.is_credit is not None:
        return course.is_credit, "user"
    if is_restricted(course):
        return None, "unknown"
    text = f"{course.name or ''} {course.course_code or ''}"
    return (course.section is not None or bool(_SECTION_RE.search(text))), "rule"


# ---------- 빈 기간 ----------

# 정규 학기를 정수 칸으로: 2021년 1학기 = 2021*2, 2021년 2학기 = 2021*2+1. 계절학기는 그 사이(반 칸)
_POSITION = {Season.SPRING: 0.0, Season.SUMMER: 0.5, Season.FALL: 1.0, Season.WINTER: 1.5}


def regular_label(slot: int) -> str:
    year, half = divmod(slot, 2)
    return f"{year}년 {half + 1}학기"


@dataclass
class Gap:
    before_term_id: uuid.UUID  # 빈 기간 바로 다음 학기(그 앞에 놓는다)
    from_label: str
    to_label: str
    missing: int  # 비어 있는 정규 학기 수
    from_year: int  # 첫 빠진 학기의 연도(화면이 연도 묶음을 고를 때 쓴다)
    labels: list[str] = field(default_factory=list)


def term_position(term: Term) -> float | None:
    if term.year is None or term.sort_key == UNKNOWN_TERM_SORT_KEY:
        return None
    season = Season(term.season) if term.season is not None else Season.OTHER
    if season not in _POSITION:
        return None
    return term.year * 2 + _POSITION[season]


def find_gaps(terms: list[Term]) -> list[Gap]:
    """오래된 순으로 놓았을 때 이웃한 두 학기 사이에 빠진 정규 학기. 마지막 학기 뒤는 보지 않는다."""
    placed = sorted(((p, t) for t in terms if (p := term_position(t)) is not None), key=lambda pt: (pt[0], pt[1].name))
    gaps: list[Gap] = []
    for (a, _), (b, term_b) in zip(placed, placed[1:], strict=False):
        first = int(a) + 1  # a보다 큰 첫 정수 칸
        slots = [s for s in range(first, int(b) + 1) if a < s < b]
        if slots:
            labels = [regular_label(s) for s in slots]
            gaps.append(Gap(before_term_id=term_b.id, from_label=labels[0], to_label=labels[-1], missing=len(slots),
                            from_year=slots[0] // 2, labels=labels))
    return gaps


# ---------- 과목 이름 맞추기(교육과정표) ----------

_NOISE_RE = re.compile(r"[\s()\[\]{}·・\-_/,.:]+")


def course_key(name: str | None) -> str:
    """과목 이름을 비교용 열쇠로: 분반 떼기, 전각→반각, 공백·괄호·기호 빼기, 소문자.

    "선형대수학 03분반" → "선형대수학", "Linear Algebra (02분반)" → "linearalgebra".
    """
    from app.domain.normalize import split_section

    base, _ = split_section(unicodedata.normalize("NFKC", name or ""))
    return _NOISE_RE.sub("", base).lower()
