"""홈 달력 일정 API(11/19, 최재원 결정 4). 로직은 app/domain/services/calendar.py.

- POST   /api/calendar/events        직접 넣는 일정(개인·팀플·시험·수업) 추가
- PATCH  /api/calendar/events/{id}   고치기(본인 일정, 직접 넣은 것만)
- DELETE /api/calendar/events/{id}   지우기(본인 일정, 직접 넣은 것만)
달력에 낼 일정(반복 펼침)은 GET /api/dashboard의 events가 준다.

eClass 일정·공지는 동기화가 넣고 여기서는 고치거나 지울 수 없다(다음 동기화가 다시 넣으므로).
시각은 timezone이 붙은 값만 받는다(화면은 +09:00으로 보냄). 하루 종일이면 날짜만 쓰고 0시(KST)로 맞춘다.
매주 반복인데 끝 날짜가 비어 있으면 일정 시작 날짜(KST)가 든 학기의 마지막 날로 채운다. 그런 학기가 없으면
(방학 중 시작, 학기 날짜를 모름) 끝 없음. 고치기(PATCH)는 반복을 새로 켤 때만 채우고, 이미 반복이던 일정의
빈 끝 날짜는 그대로 둔다. '반복 끝 날짜가 시작 날짜보다 빠릅니다'는 사용자가 적은(또는 이미 저장된) 끝 날짜에만 난다.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db import get_session
from app.domain.models import (
    MANUAL_CALENDAR_KINDS,
    CalendarEvent,
    CalendarKind,
    Course,
    Source,
    User,
)
from app.domain.services.calendar import (
    Occurrence,
    default_repeat_until,
    format_repeat_days,
    kst_day,
    kst_midnight,
    parse_repeat_days,
)

router = APIRouter(prefix="/calendar", tags=["calendar"])

ManualKind = Literal["personal", "team", "exam", "class"]
Weekday = Literal[0, 1, 2, 3, 4, 5, 6]


class CalendarEventIn(BaseModel):
    kind: ManualKind
    title: str = Field(min_length=1, max_length=200)
    start_at: AwareDatetime
    end_at: AwareDatetime | None = None
    all_day: bool = False
    repeat_days: list[Weekday] = Field(default_factory=list, max_length=7)  # 월=0 … 일=6(KST)
    repeat_until: date | None = None
    course_id: uuid.UUID | None = None
    memo: str | None = Field(default=None, max_length=2000)


class CalendarEventPatch(BaseModel):
    kind: ManualKind | None = None
    title: str | None = Field(default=None, min_length=1, max_length=200)
    start_at: AwareDatetime | None = None
    end_at: AwareDatetime | None = None
    all_day: bool | None = None
    repeat_days: list[Weekday] | None = Field(default=None, max_length=7)
    repeat_until: date | None = None
    course_id: uuid.UUID | None = None
    memo: str | None = Field(default=None, max_length=2000)


class CalendarEventOut(BaseModel):
    id: uuid.UUID
    kind: str  # personal / team / exam / class / lms_event / lms_announcement
    title: str
    start_at: datetime  # 이번 횟수의 시작(반복이면 그날)
    end_at: datetime | None
    all_day: bool
    repeat_days: list[int]
    repeat_until: date | None
    series_start_at: datetime  # 저장된 첫 시작(고치기 화면용)
    series_end_at: datetime | None
    course_id: uuid.UUID | None
    course_name: str | None
    memo: str | None
    source: str  # manual / canvas
    html_url: str | None  # eClass 행만
    editable: bool  # 직접 넣은 일정만 True


def event_out(occurrence: Occurrence, course_name: str | None) -> CalendarEventOut:
    event = occurrence.event
    manual = event.source == Source.MANUAL
    return CalendarEventOut(
        id=event.id,
        kind=str(event.kind),
        title=event.title,
        start_at=occurrence.start_at,
        end_at=occurrence.end_at,
        all_day=bool(event.all_day),
        repeat_days=parse_repeat_days(event.repeat_days),
        repeat_until=event.repeat_until,
        series_start_at=event.start_at,
        series_end_at=event.end_at,
        course_id=event.course_id,
        course_name=course_name,
        memo=event.memo if manual else None,
        source=str(event.source),
        html_url=event.html_url,
        editable=manual,
    )


def _bad(message: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"message": message})


def _own_event(session: Session, user: User, event_id: uuid.UUID) -> CalendarEvent:
    event = session.get(CalendarEvent, event_id)
    if event is None or event.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "일정을 찾을 수 없습니다"})
    if event.source != Source.MANUAL or event.kind not in MANUAL_CALENDAR_KINDS:
        raise _bad("eClass에서 온 일정은 여기서 고치거나 지울 수 없습니다")
    return event


def _course_name(session: Session, user: User, course_id: uuid.UUID | None) -> str | None:
    if course_id is None:
        return None
    course = session.get(Course, course_id)
    if course is None or course.user_id != user.id:
        raise _bad("내 과목이 아닙니다")
    return course.name


def _normalize(session: Session, user: User, event: CalendarEvent, *, fill_until: bool) -> None:
    """저장 전 검사와 정리: 제목, 하루 종일 0시 맞춤, 끝 ≥ 시작, 반복 끝 날짜."""
    event.title = (event.title or "").strip()
    if not event.title:
        raise _bad("제목을 적어 주세요")
    # 저장은 UTC(읽을 때도 UTC). 응답이 받은 그대로의 +09:00으로 나가지 않게 여기서 맞춘다
    event.start_at = event.start_at.astimezone(UTC)
    event.end_at = event.end_at.astimezone(UTC) if event.end_at is not None else None
    if event.all_day:
        event.start_at = kst_midnight(kst_day(event.start_at))
        if event.end_at is not None:
            event.end_at = kst_midnight(kst_day(event.end_at))
    if event.end_at is not None and event.end_at < event.start_at:
        raise _bad("끝이 시작보다 빠릅니다")
    if event.end_at is not None and event.end_at == event.start_at and not event.all_day:
        event.end_at = None
    if event.repeat_days is None:
        event.repeat_until = None
        return
    if event.repeat_until is None and fill_until:
        # 채운 값은 시작 날짜가 든 학기의 끝이라 시작보다 빠를 수 없다(아래 검사는 사용자가 적은 값용)
        event.repeat_until = default_repeat_until(session, user.id, kst_day(event.start_at))
    if event.repeat_until is not None and event.repeat_until < kst_day(event.start_at):
        raise _bad("반복 끝 날짜가 시작 날짜보다 빠릅니다")


def _out(session: Session, user: User, event: CalendarEvent) -> CalendarEventOut:
    name = _course_name(session, user, event.course_id) if event.course_id else None
    return event_out(Occurrence(event, event.start_at, event.end_at), name)


@router.post("/events", status_code=status.HTTP_201_CREATED, response_model=CalendarEventOut)
def create_event(
    body: CalendarEventIn,
    session: Session = Depends(get_session),
    user: User = Depends(get_current_user),
) -> CalendarEventOut:
    _course_name(session, user, body.course_id)
    event = CalendarEvent(
        user_id=user.id,
        kind=CalendarKind(body.kind),
        title=body.title,
        start_at=body.start_at,
        end_at=body.end_at,
        all_day=body.all_day,
        repeat_days=format_repeat_days(list(body.repeat_days)),
        repeat_until=body.repeat_until,
        course_id=body.course_id,
        memo=(body.memo or "").strip() or None,
        source=Source.MANUAL,
    )
    _normalize(session, user, event, fill_until=True)
    session.add(event)
    session.commit()
    return _out(session, user, event)


@router.patch("/events/{event_id}", response_model=CalendarEventOut)
def update_event(
    event_id: uuid.UUID,
    body: CalendarEventPatch,
    session: Session = Depends(get_session),
    user: User = Depends(get_current_user),
) -> CalendarEventOut:
    event = _own_event(session, user, event_id)
    was_repeating = event.repeat_days is not None
    given = body.model_dump(exclude_unset=True)
    if "course_id" in given:
        _course_name(session, user, body.course_id)
        event.course_id = body.course_id
    for name in ("title", "start_at", "end_at", "all_day", "repeat_until"):
        if name in given:
            if name in ("title", "start_at", "all_day") and given[name] is None:
                raise _bad("비울 수 없는 칸입니다")
            setattr(event, name, given[name])
    if "kind" in given:
        if body.kind is None:
            raise _bad("비울 수 없는 칸입니다")
        event.kind = CalendarKind(body.kind)
    if "repeat_days" in given:
        event.repeat_days = format_repeat_days(list(body.repeat_days or []))
    if "memo" in given:
        event.memo = (body.memo or "").strip() or None
    try:
        # 반복을 새로 켤 때만 끝 날짜를 채운다. 이미 반복이던 일정의 빈 끝(끝 없음)을 몰래 바꾸지 않는다
        _normalize(session, user, event, fill_until=not was_repeating)
    except HTTPException:
        session.rollback()
        raise
    session.commit()
    return _out(session, user, event)


@router.delete("/events/{event_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_event(
    event_id: uuid.UUID,
    session: Session = Depends(get_session),
    user: User = Depends(get_current_user),
) -> Response:
    event = _own_event(session, user, event_id)
    session.delete(event)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)

