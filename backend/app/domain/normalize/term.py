"""학기명·분반·주차 정규화 (자체 구현).

LMS가 주는 원문 문자열을 공통 모델 값으로 바꾼다. 외부 라이브러리 없이 정규식만 쓴다.

- parse_term_name("2026년 하계계절학기") → ParsedTerm(year=2026, season=SUMMER, sort_key=20262)
- split_section("캡스톤디자인(1) 07분반") → ("캡스톤디자인(1)", "07분반")
- parse_week_no("Week 03") → 3

학기 정렬 키(sort_key)
- 연도 * 10 + 학기 순서. 학기 순서: 1학기(1) < 여름(2) < 2학기(3) < 겨울(4) < 기타(9).
  겨울 계절학기는 그해 2학기 뒤에 온다("2025년 동계계절학기"는 2025년 12월~2026년 2월).
- 연도를 알 수 없으면("기본 학기", "Default Term", 빈 값) UNKNOWN_TERM_SORT_KEY → 오름차순 정렬 시 맨 뒤.
"""

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import TypeVar

from app.domain.models.enums import Season

SEASON_ORDER: dict[Season, int] = {
    Season.SPRING: 1,
    Season.SUMMER: 2,
    Season.FALL: 3,
    Season.WINTER: 4,
    Season.OTHER: 9,
}

# 어떤 실제 학기(연도*10+순서, 최대 21009)보다 크다
UNKNOWN_TERM_SORT_KEY = 99_999

T = TypeVar("T")

# 주차로 인정하는 범위(0주차 = 오리엔테이션)
MIN_WEEK_NO = 0
MAX_WEEK_NO = 53


@dataclass(frozen=True)
class ParsedTerm:
    year: int | None
    season: Season
    sort_key: int


def _clean(text: str | None) -> str:
    """전각 문자(２０２５ 등)를 보통 문자로 바꾸고 공백을 하나로 줄인다."""
    if not text:
        return ""
    text = unicodedata.normalize("NFKC", text)
    return " ".join(text.split())


# ---------- 학기 ----------

_YEAR_RE = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")

# 위에서부터 차례로 검사한다. 계절학기를 먼저 봐야 "하계계절학기"의 "학기"를 1·2학기로 오해하지 않는다.
_SEASON_PATTERNS: list[tuple[Season, re.Pattern[str]]] = [
    (
        Season.SUMMER,
        re.compile(r"여름|하계|하기(?=\s*계절)|(?<![a-z])summer(?![a-z])", re.IGNORECASE),
    ),
    (
        Season.WINTER,
        re.compile(r"겨울|동계|동기(?=\s*계절)|(?<![a-z])winter(?![a-z])", re.IGNORECASE),
    ),
    (
        Season.SPRING,
        re.compile(
            r"(?<!\d)1\s*학기|(?<![a-z])spring(?![a-z])|(?<![a-z])(?:1st|first)\s+semester",
            re.IGNORECASE,
        ),
    ),
    (
        Season.FALL,
        re.compile(
            r"(?<!\d)2\s*학기|(?<![a-z])(?:fall|autumn)(?![a-z])|(?<![a-z])(?:2nd|second)\s+semester",
            re.IGNORECASE,
        ),
    ),
]

# "2025-1", "2025.2" 처럼 "학기" 글자 없이 연도 뒤에 1/2만 붙은 경우
_YEAR_DASH_SEMESTER_RE = re.compile(r"(?<!\d)(?:19|20)\d{2}\s*[-./]\s*([12])(?!\d)")


def term_sort_key(year: int | None, season: Season) -> int:
    """연도와 학기 구분으로 정렬 키를 만든다. 연도를 모르면 맨 뒤."""
    if year is None:
        return UNKNOWN_TERM_SORT_KEY
    return year * 10 + SEASON_ORDER[season]


def _detect_season(text: str) -> Season:
    for season, pattern in _SEASON_PATTERNS:
        if pattern.search(text):
            return season
    dash = _YEAR_DASH_SEMESTER_RE.search(text)
    if dash:
        return Season.SPRING if dash.group(1) == "1" else Season.FALL
    return Season.OTHER


def parse_term_name(name: str | None) -> ParsedTerm:
    """LMS 학기명 원문을 (연도, 학기 구분, 정렬 키)로 바꾼다.

    해석할 수 없는 이름("기본 학기", "Default Term", 빈 값)은 year=None, season=OTHER, 맨 뒤 정렬.
    연도는 있는데 학기 구분을 모르면("2023년 특별학기") season=OTHER로 그해 맨 뒤에 놓는다.
    학기 구분은 있는데 연도가 없으면("여름학기") season은 남기고 정렬은 맨 뒤로 보낸다.
    """
    text = _clean(name)
    year_match = _YEAR_RE.search(text)
    year = int(year_match.group(1)) if year_match else None
    season = _detect_season(text)
    return ParsedTerm(year=year, season=season, sort_key=term_sort_key(year, season))


# ---------- 분반 ----------

# "07분반", "(01분반)", "[3 분반]"
_SECTION_SUFFIX_RE = re.compile(r"[(\[]?\s*(?<!\d)(\d{1,3})\s*분반\s*[)\]]?")
# "분반 07", "(분반: 3)"
_SECTION_PREFIX_RE = re.compile(r"[(\[]?\s*분반\s*[:#]?\s*(\d{1,3})(?!\d)\s*[)\]]?")


def split_section(course_name: str | None) -> tuple[str, str | None]:
    """과목명에서 분반을 떼어 낸다. 반환: (분반을 뺀 과목명, "07분반" 또는 None).

    분반 번호는 두 자리로 맞춘다("3분반" → "03분반"). 분반이 여러 번 나오면 마지막 것을 쓴다.
    """
    text = _clean(course_name)
    matches = list(_SECTION_SUFFIX_RE.finditer(text)) or list(_SECTION_PREFIX_RE.finditer(text))
    if not matches:
        return text, None
    match = matches[-1]
    section = f"{int(match.group(1)):02d}분반"
    base = _clean(text[: match.start()] + " " + text[match.end() :]).strip(" -_/·")
    return (base or text), section


def extract_section(course_name: str | None) -> str | None:
    """과목명에서 분반만 꺼낸다. 예: "이산수학 01분반" → "01분반"."""
    return split_section(course_name)[1]


# ---------- 주차 ----------

_WEEK_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"(?<!\d)(\d{1,2})\s*[~∼\-–]\s*\d{1,2}\s*주"),  # 범위 "1~2주차" → 앞 숫자
    re.compile(r"(?<![a-z])week\s*[-_.:#]?\s*(\d{1,2})(?!\d)", re.IGNORECASE),  # week3, Week 03
    re.compile(r"(?<![a-z0-9])w(\d{1,2})(?!\d)", re.IGNORECASE),  # W3, w03
    re.compile(r"제\s*(\d{1,2})\s*주"),  # 제3주, 제 3 주차
    re.compile(r"(?<!\d)(\d{1,2})\s*주차"),  # 3주차, 03 주차
    re.compile(r"(?<!\d)(\d{1,2})\s*주(?![가-힣])"),  # "3주", "3주 강의" ("3주년"은 제외)
]


def parse_week_no(text: str | None) -> int | None:
    """모듈·항목 이름에서 주차 번호를 꺼낸다. 없거나 범위(0~53)를 벗어나면 None.

    여러 표현이 섞여 있으면 문자열에서 가장 앞에 나온 것을 쓴다.
    "lecture notes", "Weekly quiz", "3강"(강의 번호)은 주차로 보지 않는다.
    """
    cleaned = _clean(text)
    candidates: list[tuple[int, int]] = []  # (시작 위치, 주차)
    for pattern in _WEEK_PATTERNS:
        for match in pattern.finditer(cleaned):
            week = int(match.group(1))
            if MIN_WEEK_NO <= week <= MAX_WEEK_NO:
                candidates.append((match.start(), week))
    if not candidates:
        return None
    return min(candidates)[1]


def pick_current_term(
    terms: Iterable[tuple[T, datetime | None, datetime | None, int]], now: datetime
) -> T | None:
    """(학기, 시작, 끝, sort_key) 목록에서 '이번 학기'를 고른다. 고를 수 없으면 None.

    1. 오늘이 기간 안인 학기(여럿이면 가장 늦게 시작한 것)
    2. 이미 시작한 학기 중 가장 최근 것(방학 중)
    3. 날짜가 하나도 없으면 이름으로 계산한 sort_key가 가장 큰 것
    연도를 모르는 학기("기본 학기" 등, sort_key = UNKNOWN_TERM_SORT_KEY)는 고르지 않는다.
    """
    rows = [row for row in terms if row[3] != UNKNOWN_TERM_SORT_KEY]
    dated = [row for row in rows if row[1] is not None]
    ongoing = [row for row in dated if row[1] <= now and (row[2] is None or now <= row[2])]  # type: ignore[operator]
    if ongoing:
        return max(ongoing, key=lambda row: row[1])[0]  # type: ignore[arg-type,return-value]
    started = [row for row in dated if row[1] <= now]  # type: ignore[operator]
    if started:
        return max(started, key=lambda row: row[1])[0]  # type: ignore[arg-type,return-value]
    if rows and not dated:
        return max(rows, key=lambda row: row[3])[0]
    return None
