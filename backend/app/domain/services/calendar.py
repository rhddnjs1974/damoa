"""홈 달력 일정과 'eClass에서 사라진 것 거르기'(11/19, 결정 4·후보 15). 자체 구현.

일정
- 시각은 UTC로 저장하고, 날짜 경계·매주 반복은 한국 시간(KST) 기준으로 계산한다.
- 매주 반복: start_at의 KST 날짜부터 repeat_until(KST, 그날 포함)까지, repeat_days 요일(월=0 … 일=6)마다
  start_at·end_at의 KST 시각으로 한 번씩. 행은 하나이고 화면에 낼 때만 펼친다.
- 하루 종일: start_at = 첫날 0시(KST), end_at = 마지막 날 0시(KST, 그날 포함) 또는 비움.

사라진 것 거르기(행은 지우지 않는다, 인수인계 9절)
- 과목: 과목 목록을 받은 가장 최근 동기화 실행(과목 행의 last_seen_run_id 중 가장 늦게 시작한 실행)에 나온 과목만.
  그런 실행이 없으면(표시 칸이 생기기 전 데이터) 모두 보인다. 직접 만든 과목(source=manual)은 늘 보인다.
- 과제: 그 과목의 과제를 마지막으로 끝까지 받은 실행(courses.assignments_seen_run_id)에 나온 과제만.
  과목에 그 표시가 없으면(이번 학기 범위 동기화가 건드리지 않은 다른 학기 과목, 옛 데이터) 모두 보인다.
- eClass 일정·공지: 과제와 같은 방식(courses.events_seen_run_id / announcements_seen_run_id).
이 규칙은 홈(달력·이번 주 할 일·다가오는 7일·과목 줄)에만 쓴다. 과목 화면과 타임라인은 그대로 둔다.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, timezone

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.domain.classify.loader import term_windows
from app.domain.models import (
    Assignment,
    CalendarEvent,
    CalendarKind,
    Course,
    Source,
    SyncRun,
    Term,
)
from app.domain.normalize import pick_current_term

KST =timezone(timedelta(hours=9))
# 학기 기간을 모를 때 eClass 일정·공지를 받을 기간(오늘 앞뒤). 정규 학기 17주보다 조금 넓게
FALLBACK_WINDOW = timedelta(weeks=20)


# ---------------------------------------------------------------------------
# 날짜·반복
# ---------------------------------------------------------------------------


def kst_day(value: datetime) -> date:
    return value.astimezone(KST).date()


def kst_midnight(day: date) -> datetime:
    """그날 0시(KST)를 UTC로."""
    return datetime.combine(day, time(0, 0), tzinfo=KST).astimezone(UTC)


def parse_repeat_days(value: str | None) -> list[int]:
    """'0,2' → [0, 2]. 이상한 값은 버린다."""
    days: set[int] = set()
    for part in (value or "").split(","):
        part = part.strip()
        if part.isdigit() and 0 <= int(part) <= 6:
            days.add(int(part))
    return sorted(days)


def format_repeat_days(days: list[int] | None) -> str | None:
    clean = sorted({d for d in days or [] if 0 <= d <= 6})
    return ",".join(str(d) for d in clean) or None


def event_days(start_at: datetime, end_at: datetime | None, all_day: bool) -> tuple[date, date]:
    """일정 하나가 걸친 첫날·마지막 날(KST, 둘 다 포함)."""
    first = kst_day(start_at)
    if end_at is None or end_at <= start_at:
        return first, first
    if all_day:
        return first, max(first, kst_day(end_at))  # 하루 종일의 end_at은 마지막 날 0시(그날 포함)
    return first, max(first, kst_day(end_at - timedelta(microseconds=1)))  # 0시에 끝나면 전날까지


@dataclass(frozen=True)
class Occurrence:
    """화면에 낼 한 번의 일정(반복이면 그날의 한 번)."""

    event: CalendarEvent
    start_at: datetime
    end_at: datetime | None


def expand(event: CalendarEvent, lo: date, hi: date) -> list[Occurrence]:
    """[lo, hi) 날짜(KST)에 걸치는 횟수들. 반복 일정은 요일마다 펼친다."""
    days = parse_repeat_days(event.repeat_days)
    if not days:
        first, last = event_days(event.start_at, event.end_at, event.all_day)
        if first < hi and last >= lo:
            return [Occurrence(event, event.start_at, event.end_at)]
        return []
    local_start = event.start_at.astimezone(KST)
    duration = (event.end_at - event.start_at) if event.end_at is not None and not event.all_day else None
    first_day = local_start.date()
    last_day = hi - timedelta(days=1)
    if event.repeat_until is not None:
        last_day = min(last_day, event.repeat_until)
    day = max(first_day, lo)
    out: list[Occurrence] = []
    while day <= last_day:
        if day.weekday() in days:
            start = datetime.combine(day, local_start.time(), tzinfo=KST).astimezone(UTC)
            out.append(Occurrence(event, start, start + duration if duration is not None else None))
        day += timedelta(days=1)
    return out


# ---------------------------------------------------------------------------
# 사라진 과목·과제·일정 거르기
# ---------------------------------------------------------------------------


def course_list_run_id(session: Session, user_id: uuid.UUID) -> uuid.UUID | None:
    """과목 목록을 받은 가장 최근 실행(과목 행에 표시를 남긴 실행 중 가장 늦게 시작한 것). 없으면 None."""
    marked = sa.select(Course.last_seen_run_id).where(
        Course.user_id == user_id, Course.last_seen_run_id.is_not(None)
    )
    return session.scalar(
        sa.select(SyncRun.id)
        .where(SyncRun.id.in_(marked))
        .order_by(SyncRun.started_at.desc(), SyncRun.created_at.desc())
        .limit(1)
    )


def visible_course(list_run_id: uuid.UUID | None) -> sa.ColumnElement[bool]:
    """홈에 보일 과목 조건(Course를 조회에 넣을 것)."""
    if list_run_id is None:
        return sa.true()
    return sa.or_(Course.source == Source.MANUAL, Course.last_seen_run_id == list_run_id)


def visible_assignment() -> sa.ColumnElement[bool]:
    """홈에 보일 과제 조건(Assignment와 Course를 함께 조회할 것)."""
    return sa.or_(
        Assignment.source == Source.MANUAL,
        Course.assignments_seen_run_id.is_(None),
        Assignment.last_seen_run_id == Course.assignments_seen_run_id,
    )


def visible_lms_entry() -> sa.ColumnElement[bool]:
    """eClass 일정·공지 행이 마지막으로 끝까지 받은 실행에 나왔는지(CalendarEvent와 Course를 함께 조회할 것)."""
    return sa.or_(
        sa.and_(
            CalendarEvent.kind == CalendarKind.LMS_EVENT,
            sa.or_(
                Course.events_seen_run_id.is_(None),
                CalendarEvent.last_seen_run_id == Course.events_seen_run_id,
            ),
        ),
        sa.and_(
            CalendarEvent.kind == CalendarKind.LMS_ANNOUNCEMENT,
            sa.or_(
                Course.announcements_seen_run_id.is_(None),
                CalendarEvent.last_seen_run_id == Course.announcements_seen_run_id,
            ),
        ),
    )


def events_in_range(
    session: Session, user_id: uuid.UUID, lo: date, hi: date, list_run_id: uuid.UUID | None
) -> list[tuple[Occurrence, str | None]]:
    """[lo, hi) 날짜(KST)의 일정(반복은 펼침)과 과목 이름. 시작 시각 순.

    직접 넣은 일정은 연결한 과목이 사라져도 보인다(사용자 데이터). eClass 일정·공지는 과목이 보일 때만.
    """
    lo_at, hi_at = kst_midnight(lo), kst_midnight(hi)
    repeating = sa.and_(
        CalendarEvent.repeat_days.is_not(None),
        sa.or_(CalendarEvent.repeat_until.is_(None), CalendarEvent.repeat_until >= lo),
    )
    # 하루 넘게 걸친 일정도 잡도록 끝(없으면 시작)이 lo 이후인 것
    overlapping = sa.func.coalesce(CalendarEvent.end_at, CalendarEvent.start_at) >= lo_at - timedelta(days=1)
    manual = CalendarEvent.source == Source.MANUAL
    lms_ok = sa.and_(Course.id.is_not(None), visible_course(list_run_id), visible_lms_entry())
    rows = session.execute(
        sa.select(CalendarEvent, Course.name)
        .outerjoin(Course, Course.id == CalendarEvent.course_id)
        .where(
            CalendarEvent.user_id == user_id,
            CalendarEvent.start_at < hi_at,
            sa.or_(repeating, overlapping),
            sa.or_(manual, lms_ok),
        )
    ).all()
    out: list[tuple[Occurrence, str | None]] = []
    for event, course_name in rows:
        for occurrence in expand(event, lo, hi):
            out.append((occurrence, course_name))
    out.sort(key=lambda pair: (pair[0].start_at, not pair[0].event.all_day, pair[0].event.title))
    return out


# ---------------------------------------------------------------------------
# 학기 기간
# ---------------------------------------------------------------------------


def term_window(session: Session, user_id: uuid.UUID, term_id: uuid.UUID | None, now: datetime) -> tuple[datetime, datetime]:
    """학기 기간(시작, 끝). 학기 날짜를 모르면 오늘 앞뒤 20주."""
    terms = list(session.scalars(sa.select(Term).where(Term.user_id == user_id)).all())
    window = term_windows(terms).get(term_id) if term_id is not None else None
    start = window.start if window is not None and window.start is not None else now - FALLBACK_WINDOW
    end = window.end if window is not None and window.end is not None else max(now, start) + FALLBACK_WINDOW
    return start, end


def default_repeat_until(session: Session, user_id: uuid.UUID, now: datetime) -> date | None:
    """매주 반복의 기본 끝 날짜: 이번 학기 마지막 날(KST). 이번 학기를 모르면 None(끝 없음)."""
    terms = list(session.scalars(sa.select(Term).where(Term.user_id == user_id)).all())
    current = pick_current_term([(t.id, t.start_at, t.end_at, t.sort_key) for t in terms], now)
    if current is None:
        return None
    window = term_windows(terms).get(current)
    if window is None or window.end is None:
        return None
    return kst_day(window.end)
