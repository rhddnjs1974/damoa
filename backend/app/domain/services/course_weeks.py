"""과목 화면의 주차 목록 계산(11/19 4번 묶음, 결정 6 '주차 화면을 첫 화면으로').

- 주차 기간: 자동 분류와 같은 1주차 기준(app/domain/classify/loader.py term_windows: 1학기 3월 2일, 2학기 9월 1일이 든
  주의 월요일, 그 밖의 학기는 eClass 학기 시작일)에서 7일씩. 기준을 모르면 기간 없음.
- 이번 주: 오늘(한국 날짜)이 그 주차 기간 안.
- 시험 주: 이름 규칙으로만 추정한다(일정 표가 생기면 그것을 먼저 쓰도록 바꿀 자리). 주차 모듈 이름, 주차 항목 제목,
  과제 제목(그 과제 마감일의 주차)에 아래 말이 있으면 그 주를 시험 주로 본다.
  - 중간고사: '중간고사', '중간 시험', '중간평가', 'midterm', 'mid-term'
  - 기말고사: '기말고사', '기말 시험', '기말평가', 'final exam', 'finals', 'final test'
  '중간 보고서', 'final project', 'final report'처럼 시험이 아닌 말은 잡지 않는다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from app.domain.classify.loader import KST, TermWindow
from app.domain.models import Season

# 기간을 아는 학기에서 데이터가 없어도 보여 줄 주차 수(정규 학기 16주, 계절학기 8주). 그 뒤 주차는 자료가 있을 때만
REGULAR_WEEKS = 16
SEASONAL_WEEKS = 8

_MIDTERM = re.compile(r"중간\s*(고사|시험|평가)|\bmid[\s\-]?term", re.IGNORECASE)
_FINAL = re.compile(r"기말\s*(고사|시험|평가)|\bfinal\s*(exam|test)|\bfinals\b", re.IGNORECASE)

MIDTERM = "중간고사"
FINAL = "기말고사"


def exam_label(text: str | None) -> str | None:
    """이름이 중간·기말 시험을 가리키면 그 이름, 아니면 None."""
    if not text:
        return None
    if _MIDTERM.search(text):
        return MIDTERM
    if _FINAL.search(text):
        return FINAL
    return None


@dataclass(frozen=True)
class WeekRange:
    start: date  # 그 주 월요일(한국 날짜)
    end: date  # 그 주 일요일


def week_start_of(window: TermWindow | None) -> datetime | None:
    if window is None:
        return None
    return window.week_start or window.start


def week_range(week_start: datetime | None, week_no: int) -> WeekRange | None:
    if week_start is None or week_no < 1:
        return None
    first = week_start.astimezone(KST).date()
    start = first + timedelta(weeks=week_no - 1)
    return WeekRange(start, start + timedelta(days=6))


def week_of_day(week_start: datetime | None, day: date) -> int | None:
    """한국 날짜 day가 몇 주차인지. 1주차 앞이면 None."""
    if week_start is None:
        return None
    first = week_start.astimezone(KST).date()
    if day < first:
        return None
    return (day - first).days // 7 + 1


def week_of_moment(week_start: datetime | None, moment: datetime | None) -> int | None:
    if moment is None:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return week_of_day(week_start, moment.astimezone(KST).date())


def default_week_count(season: Season | None, week_start: datetime | None) -> int:
    """데이터가 없어도 보여 줄 주차 수. 기간을 모르면 0(데이터가 있는 주차만)."""
    if week_start is None:
        return 0
    return SEASONAL_WEEKS if season in (Season.SUMMER, Season.WINTER) else REGULAR_WEEKS


def today_kst(now: datetime) -> date:
    return now.astimezone(KST).date()
