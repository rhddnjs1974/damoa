"""학기명·분반·주차 정규화 테스트. 학기명은 인수인계 4.2 실측 목록 기준."""

import pytest

from app.domain.models.enums import Season
from app.domain.normalize import (
    UNKNOWN_TERM_SORT_KEY,
    extract_section,
    parse_term_name,
    parse_week_no,
    split_section,
    term_sort_key,
)

# ---------- 학기 ----------


@pytest.mark.parametrize(
    ("name", "year", "season"),
    [
        # 인수인계 4.2 실측 학기명
        ("2021년 1학기", 2021, Season.SPRING),
        ("2021년 2학기", 2021, Season.FALL),
        ("2022년 1학기", 2022, Season.SPRING),
        ("2022년 여름학기", 2022, Season.SUMMER),
        ("2025년 1학기", 2025, Season.SPRING),
        ("2025년 2학기", 2025, Season.FALL),
        ("2026년 1학기", 2026, Season.SPRING),
        ("2026년 2학기", 2026, Season.FALL),
        ("2026년 하계계절학기", 2026, Season.SUMMER),
        # 겨울·동계 계절학기
        ("2025년 동계계절학기", 2025, Season.WINTER),
        ("2025년 겨울학기", 2025, Season.WINTER),
        ("2025년 겨울계절학기", 2025, Season.WINTER),
        ("2024년 동기 계절학기", 2024, Season.WINTER),
        # 표기 변형
        ("2026년 하계 계절학기", 2026, Season.SUMMER),
        ("2024년 하기계절학기", 2024, Season.SUMMER),
        ("2025학년도 2학기", 2025, Season.FALL),
        ("2025-1학기", 2025, Season.SPRING),
        ("2025-2", 2025, Season.FALL),
        ("  2021년   1학기  ", 2021, Season.SPRING),
        ("２０２５년　１학기", 2025, Season.SPRING),  # 전각 숫자·공백
        ("Spring 2025", 2025, Season.SPRING),
        ("2025 Fall", 2025, Season.FALL),
        ("Fall2025", 2025, Season.FALL),
        ("Autumn 2024", 2024, Season.FALL),
        ("Summer Session 2024", 2024, Season.SUMMER),
        ("Winter 2023", 2023, Season.WINTER),
        ("2023 1st Semester", 2023, Season.SPRING),
        ("2023 second semester", 2023, Season.FALL),
    ],
)
def test_parse_term_name_known(name: str, year: int, season: Season) -> None:
    parsed = parse_term_name(name)
    assert parsed.year == year
    assert parsed.season == season
    assert parsed.sort_key == term_sort_key(year, season)
    assert parsed.sort_key < UNKNOWN_TERM_SORT_KEY


@pytest.mark.parametrize("name", ["기본 학기", "Default Term", "기타", "", "   ", None, "학기"])
def test_parse_term_name_unknown_goes_last(name: str | None) -> None:
    parsed = parse_term_name(name)
    assert parsed.year is None
    assert parsed.season == Season.OTHER
    assert parsed.sort_key == UNKNOWN_TERM_SORT_KEY


def test_parse_term_name_year_without_season() -> None:
    # 연도는 있지만 학기 구분을 모르면 그해의 맨 뒤
    parsed = parse_term_name("2023년 특별학기")
    assert (parsed.year, parsed.season) == (2023, Season.OTHER)
    assert parse_term_name("2023년 동계계절학기").sort_key < parsed.sort_key
    assert parsed.sort_key < parse_term_name("2024년 1학기").sort_key


def test_parse_term_name_season_without_year() -> None:
    # 학기 구분은 남기되 연도를 모르니 정렬은 맨 뒤
    parsed = parse_term_name("여름학기")
    assert (parsed.year, parsed.season) == (None, Season.SUMMER)
    assert parsed.sort_key == UNKNOWN_TERM_SORT_KEY


def test_year_digits_are_not_semester_number() -> None:
    # "2021학기"의 "1"을 1학기로 읽지 않는다
    assert parse_term_name("2021학기").season == Season.OTHER
    # 날짜처럼 생긴 문자열의 "-1"도 1학기가 아니다
    assert parse_term_name("2025-12-01").season == Season.OTHER


def test_real_term_list_sorts_chronologically() -> None:
    # 인수인계 4.2 학기 목록 + 기타. 오름차순 = 오래된 학기부터, 해석 불가 학기는 맨 뒤
    shuffled = [
        "2026년 2학기",
        "기본 학기",
        "2021년 2학기",
        "2026년 하계계절학기",
        "2022년 여름학기",
        "2025년 1학기",
        "2021년 1학기",
        "2026년 1학기",
        "2022년 1학기",
        "2025년 2학기",
        "2025년 동계계절학기",
    ]
    expected = [
        "2021년 1학기",
        "2021년 2학기",
        "2022년 1학기",
        "2022년 여름학기",
        "2025년 1학기",
        "2025년 2학기",
        "2025년 동계계절학기",
        "2026년 1학기",
        "2026년 하계계절학기",
        "2026년 2학기",
        "기본 학기",
    ]
    assert sorted(shuffled, key=lambda n: parse_term_name(n).sort_key) == expected


def test_term_sort_key_values() -> None:
    assert term_sort_key(2025, Season.SPRING) == 20251
    assert term_sort_key(2025, Season.SUMMER) == 20252
    assert term_sort_key(2025, Season.FALL) == 20253
    assert term_sort_key(2025, Season.WINTER) == 20254
    assert term_sort_key(2025, Season.OTHER) == 20259
    assert term_sort_key(None, Season.FALL) == UNKNOWN_TERM_SORT_KEY


# ---------- 분반 ----------


@pytest.mark.parametrize(
    ("course_name", "base", "section"),
    [
        # 인수인계 4.2의 2026년 2학기 과목명
        ("머신러닝프로젝트 01분반", "머신러닝프로젝트", "01분반"),
        ("이산수학 01분반", "이산수학", "01분반"),
        ("캡스톤디자인(1) 07분반", "캡스톤디자인(1)", "07분반"),
        ("컴퓨터그래픽스 01분반", "컴퓨터그래픽스", "01분반"),
        ("2026-2학기 서울 생활관 오리엔테이션", "2026-2학기 서울 생활관 오리엔테이션", None),
        # 표기 변형
        ("머신러닝프로젝트(01분반)", "머신러닝프로젝트", "01분반"),
        ("자료구조 [3 분반]", "자료구조", "03분반"),
        ("운영체제 분반 2", "운영체제", "02분반"),
        ("알고리즘 01분반 (영어강의)", "알고리즘 (영어강의)", "01분반"),
        ("  이산수학   01분반 ", "이산수학", "01분반"),
        ("1234분반", "1234분반", None),  # 네 자리 이상은 분반 번호로 보지 않음
        ("", "", None),
        (None, "", None),
    ],
)
def test_split_section(course_name: str | None, base: str, section: str | None) -> None:
    assert split_section(course_name) == (base, section)
    assert extract_section(course_name) == section


# ---------- 주차 ----------


@pytest.mark.parametrize(
    ("text", "week"),
    [
        # 인수인계 4.2: "lecture notes" 모듈 안의 week1~week14
        ("week1", 1),
        ("week3", 3),
        ("week14", 14),
        ("Week 03", 3),
        ("WEEK-5", 5),
        ("week_7 slides", 7),
        ("W3 강의", 3),
        ("3주차", 3),
        ("03 주차", 3),
        ("3주차강의", 3),
        ("제3주", 3),
        ("제 3 주차", 3),
        ("2주 강의", 2),
        ("14주차(기말고사)", 14),
        ("0주차 오리엔테이션", 0),
        ("1~2주차", 1),
        ("Week 1-2", 1),
        ("[5주차] 정렬 알고리즘", 5),
        # 주차가 아닌 것
        ("lecture notes", None),
        ("Weekly quiz", None),
        ("hw3", None),
        ("3강", None),
        ("3주년 기념", None),
        ("123주차", None),
        ("week99", None),
        ("", None),
        (None, None),
    ],
)
def test_parse_week_no(text: str | None, week: int | None) -> None:
    assert parse_week_no(text) == week


# --- pick_current_term ------------------------------------------------------

from datetime import UTC, datetime  # noqa: E402

from app.domain.normalize import UNKNOWN_TERM_SORT_KEY, pick_current_term  # noqa: E402


def _d(y: int, m: int, d: int) -> datetime:
    return datetime(y, m, d, tzinfo=UTC)


def test_pick_current_term_prefers_ongoing_then_latest_started_then_name_order() -> None:
    terms = [
        ("2026-1", _d(2026, 3, 1), _d(2026, 6, 30), 20261),
        ("2026-summer", _d(2026, 6, 22), _d(2026, 8, 10), 20262),
        ("2026-2", _d(2026, 9, 1), _d(2026, 12, 31), 20263),
        ("default", _d(2000, 1, 1), None, UNKNOWN_TERM_SORT_KEY),
    ]
    assert pick_current_term(terms, _d(2026, 11, 14)) == "2026-2"
    assert pick_current_term(terms, _d(2026, 6, 25)) == "2026-summer"  # 겹치면 늦게 시작한 학기
    assert pick_current_term(terms, _d(2026, 8, 20)) == "2026-summer"  # 방학 중 → 가장 최근에 시작한 학기
    assert pick_current_term(terms, _d(2025, 1, 1)) is None  # 시작한 학기 없음
    assert pick_current_term([("a", None, None, 20251), ("b", None, None, 20263)], _d(2026, 1, 1)) == "b"
    assert pick_current_term([("default", None, None, UNKNOWN_TERM_SORT_KEY)], _d(2026, 1, 1)) is None
