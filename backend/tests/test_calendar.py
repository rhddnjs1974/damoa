"""홈 달력 일정(11/19, 결정 4): 직접 넣는 일정 API, 매주 반복 펼침, 한국 시간 경계, 홈 응답의 events. 합성 데이터만."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api import calendar as calendar_api
from app.api import dashboard as dashboard_api
from app.api.deps import SESSION_COOKIE, session_lifetime
from app.domain.models import CalendarEvent, CalendarKind, Course, Source, User
from app.domain.services.auth import hash_password, make_session_token
from app.domain.services.calendar import KST, event_days, expand, format_repeat_days, parse_repeat_days
from tests.conftest import TEST_SECRET
from tests.test_api_files import api, courses  # noqa: F401  (픽스처 재사용)

NOW = datetime(2026, 10, 14, 3, 0, tzinfo=UTC)  # 2026-10-14(수) 12시 KST


@pytest.fixture
def at_now(monkeypatch: pytest.MonkeyPatch) -> datetime:
    monkeypatch.setattr(dashboard_api, "utcnow", lambda: NOW)
    monkeypatch.setattr(calendar_api, "utcnow", lambda: NOW)
    return NOW


def kst(*args: int) -> str:
    return datetime(*args, tzinfo=KST).isoformat()


def month(api: TestClient, start: str, end: str) -> dict:  # noqa: F811
    res = api.get("/api/dashboard", params={"start": start, "end": end})
    assert res.status_code == 200, res.text
    return res.json()


def add(api: TestClient, **body: object) -> dict:  # noqa: F811
    res = api.post("/api/calendar/events", json=body)
    assert res.status_code == 201, res.text
    return res.json()


# ---------------------------------------------------------------------------
# 추가·고치기·지우기
# ---------------------------------------------------------------------------


def test_create_personal_event_shows_on_its_kst_day(
    api: TestClient, courses: dict[str, Course], at_now: datetime  # noqa: F811
) -> None:
    made = add(api, kind="team", title="  팀플 회의 ", start_at=kst(2026, 10, 15, 19, 0), end_at=kst(2026, 10, 15, 20, 30),
               course_id=str(courses["ml"].id), memo="역할 나누기")
    assert made["title"] == "팀플 회의" and made["kind"] == "team" and made["editable"] is True
    assert made["source"] == "manual" and made["html_url"] is None
    assert made["start_at"].startswith("2026-10-15T10:00:00") and made["course_name"] == "머신러닝프로젝트 01분반"
    assert made["repeat_days"] == [] and made["repeat_until"] is None

    body = month(api, "2026-10-01", "2026-11-01")
    [event] = body["events"]
    assert event["id"] == made["id"] and event["memo"] == "역할 나누기" and event["course_id"] == str(courses["ml"].id)
    assert body["term_end"] == "2026-12-20"
    assert month(api, "2026-11-01", "2026-12-01")["events"] == []


def test_kst_day_boundaries(api: TestClient, courses: dict[str, Course], at_now: datetime) -> None:  # noqa: F811
    # 10/31 23:30 KST(= 10/31 14:30 UTC)는 10월, 11/1 00:30 KST(= 10/31 15:30 UTC)는 11월
    late = add(api, kind="personal", title="10월 마지막", start_at=kst(2026, 10, 31, 23, 30))
    early = add(api, kind="personal", title="11월 처음", start_at="2026-10-31T15:30:00Z")
    october = {e["title"] for e in month(api, "2026-10-01", "2026-11-01")["events"]}
    november = {e["title"] for e in month(api, "2026-11-01", "2026-12-01")["events"]}
    assert october == {"10월 마지막"} and november == {"11월 처음"}
    assert late["start_at"].startswith("2026-10-31T14:30:00") and early["start_at"].startswith("2026-10-31T15:30:00")


def test_all_day_event_is_pinned_to_kst_midnight_and_spans_days(
    api: TestClient, courses: dict[str, Course], at_now: datetime  # noqa: F811
) -> None:
    made = add(api, kind="exam", title="기말 주간", all_day=True,
               start_at=kst(2026, 12, 14, 15, 0), end_at=kst(2026, 12, 16, 9, 0))
    assert made["start_at"].startswith("2026-12-13T15:00:00")  # 12/14 0시 KST
    assert made["end_at"].startswith("2026-12-15T15:00:00")  # 마지막 날 12/16 0시 KST(그날 포함)
    # 11월 말에 시작하는 범위에도, 12/16만 걸친 범위에도 나온다
    assert [e["title"] for e in month(api, "2026-12-16", "2026-12-17")["events"]] == ["기말 주간"]
    assert month(api, "2026-12-17", "2026-12-31")["events"] == []
    first, last = event_days(
        datetime(2026, 12, 13, 15, tzinfo=UTC), datetime(2026, 12, 15, 15, tzinfo=UTC), True
    )
    assert (first, last) == (date(2026, 12, 14), date(2026, 12, 16))


def test_weekly_class_repeats_on_kst_weekdays_until_term_end(
    api: TestClient, courses: dict[str, Course], at_now: datetime  # noqa: F811
) -> None:
    # 월·수 09:00~10:15(KST) 수업, 끝 날짜를 비우면 이번 학기 마지막 날(12/20)까지
    made = add(api, kind="class", title="이산수학", start_at=kst(2026, 9, 2, 9, 0), end_at=kst(2026, 9, 2, 10, 15),
               repeat_days=[2, 0], course_id=str(courses["dm"].id))
    assert made["repeat_days"] == [0, 2] and made["repeat_until"] == "2026-12-20"

    october = [e for e in month(api, "2026-10-01", "2026-11-01")["events"] if e["title"] == "이산수학"]
    days = [datetime.fromisoformat(e["start_at"]).astimezone(KST) for e in october]
    assert len(days) == 8  # 10월의 월(5, 12, 19, 26)·수(7, 14, 21, 28)
    assert all(d.weekday() in (0, 2) and (d.hour, d.minute) == (9, 0) for d in days)
    assert all(e["series_start_at"].startswith("2026-09-02T00:00:00") for e in october)
    ends = {datetime.fromisoformat(e["end_at"]) - datetime.fromisoformat(e["start_at"]) for e in october}
    assert ends == {timedelta(minutes=75)}
    # 학기 끝 다음 날부터는 없다
    assert month(api, "2026-12-21", "2027-01-31")["events"] == []
    december = [datetime.fromisoformat(e["start_at"]).astimezone(KST).date()
                for e in month(api, "2026-12-14", "2026-12-21")["events"]]
    assert december == [date(2026, 12, 14), date(2026, 12, 16)]


def test_repeat_weekday_uses_kst_not_utc(api: TestClient, courses: dict[str, Course], at_now: datetime) -> None:  # noqa: F811
    # 월요일 00:30 KST는 UTC로 일요일. 요일은 KST로 센다
    add(api, kind="class", title="새벽 수업", start_at=kst(2026, 10, 5, 0, 30), repeat_days=[0], repeat_until="2026-10-19")
    days = [datetime.fromisoformat(e["start_at"]).astimezone(KST).date()
            for e in month(api, "2026-10-01", "2026-11-01")["events"]]
    assert days == [date(2026, 10, 5), date(2026, 10, 12), date(2026, 10, 19)]


def test_patch_and_delete_own_event(api: TestClient, courses: dict[str, Course], at_now: datetime) -> None:  # noqa: F811
    made = add(api, kind="class", title="수업", start_at=kst(2026, 10, 6, 13, 0), repeat_days=[1])
    res = api.patch(f"/api/calendar/events/{made['id']}",
                    json={"title": "자료구조 수업", "repeat_days": [], "memo": "강의실 바뀜", "kind": "personal"})
    assert res.status_code == 200, res.text
    out = res.json()
    assert out["title"] == "자료구조 수업" and out["repeat_days"] == [] and out["repeat_until"] is None
    assert out["memo"] == "강의실 바뀜" and out["kind"] == "personal"
    assert [e["title"] for e in month(api, "2026-10-01", "2026-11-01")["events"]] == ["자료구조 수업"]

    assert api.delete(f"/api/calendar/events/{made['id']}").status_code == 204
    assert month(api, "2026-10-01", "2026-11-01")["events"] == []
    assert api.delete(f"/api/calendar/events/{made['id']}").status_code == 404


def test_validation_errors(api: TestClient, courses: dict[str, Course], session: Session, at_now: datetime) -> None:  # noqa: F811
    base = {"kind": "personal", "title": "x", "start_at": kst(2026, 10, 15, 10, 0)}
    bad = [
        ({**base, "end_at": kst(2026, 10, 15, 9, 0)}, 400),  # 끝이 시작보다 빠름
        ({**base, "repeat_days": [1], "repeat_until": "2026-10-01"}, 400),  # 반복 끝이 시작보다 빠름
        ({**base, "title": "   "}, 400),
        ({**base, "start_at": "2026-10-15T10:00:00"}, 422),  # 시간대 없는 시각
        ({**base, "kind": "lms_event"}, 422),  # eClass 종류는 직접 못 넣음
        ({**base, "repeat_days": [7]}, 422),
        ({**base, "course_id": "00000000-0000-0000-0000-000000000000"}, 400),
    ]
    for body, code in bad:
        res = api.post("/api/calendar/events", json=body)
        assert res.status_code == code, (body, res.text)
    assert session.scalar(sa.select(sa.func.count()).select_from(CalendarEvent)) == 0
    # 고칠 때도 같은 검사, 실패하면 그대로
    made = add(api, **base)
    assert api.patch(f"/api/calendar/events/{made['id']}", json={"end_at": kst(2026, 10, 15, 8, 0)}).status_code == 400
    assert api.patch(f"/api/calendar/events/{made['id']}", json={"title": None}).status_code == 400
    session.expire_all()
    assert session.get(CalendarEvent, uuid.UUID(made["id"])).end_at is None  # type: ignore[union-attr]


def test_only_owner_can_change_and_eclass_rows_are_read_only(
    api: TestClient, courses: dict[str, Course], session: Session, user: User, at_now: datetime  # noqa: F811
) -> None:
    made = add(api, kind="personal", title="내 일정", start_at=kst(2026, 10, 15, 10, 0))
    lms_row = CalendarEvent(user_id=user.id, kind=CalendarKind.LMS_EVENT, title="eClass 일정", source=Source.CANVAS,
                            external_id="event:1", start_at=datetime(2026, 10, 16, 1, tzinfo=UTC),
                            course_id=courses["dm"].id, html_url="https://lms.test/calendar?event_id=1")
    session.add(lms_row)
    other = User(display_name="다른학생", email="other@example.com", password_hash=hash_password("other-password-1"))
    session.add(other)
    session.commit()

    assert api.patch(f"/api/calendar/events/{lms_row.id}", json={"title": "바꿈"}).status_code == 400
    assert api.delete(f"/api/calendar/events/{lms_row.id}").status_code == 400
    eclass = [e for e in month(api, "2026-10-01", "2026-11-01")["events"] if e["source"] == "canvas"]
    assert eclass[0]["editable"] is False and eclass[0]["html_url"].startswith("https://lms.test/")

    # 다른 사람으로 로그인: 남의 일정은 없는 것처럼, 남의 과목에는 못 붙임
    api.cookies.set(SESSION_COOKIE, make_session_token(other.id, TEST_SECRET, session_lifetime()))
    assert api.patch(f"/api/calendar/events/{made['id']}", json={"title": "가로챔"}).status_code == 404
    assert api.delete(f"/api/calendar/events/{made['id']}").status_code == 404
    res = api.post("/api/calendar/events", json={"kind": "personal", "title": "x", "start_at": kst(2026, 10, 15, 1, 0),
                                                 "course_id": str(courses["dm"].id)})
    assert res.status_code == 400
    assert month(api, "2026-10-01", "2026-11-01")["events"] == []

    api.cookies.clear()
    assert api.post("/api/calendar/events", json={"kind": "personal", "title": "x",
                                                  "start_at": kst(2026, 10, 15, 1, 0)}).status_code == 401


# ---------------------------------------------------------------------------
# 순수 함수
# ---------------------------------------------------------------------------


def test_repeat_days_round_trip() -> None:
    assert format_repeat_days([4, 0, 4, 9]) == "0,4"
    assert format_repeat_days([]) is None
    assert parse_repeat_days("0,4") == [0, 4]
    assert parse_repeat_days("x,8,2") == [2]
    assert parse_repeat_days(None) == []


def test_expand_handles_timed_event_crossing_midnight() -> None:
    event = CalendarEvent(kind=CalendarKind.TEAM, title="밤샘", all_day=False,
                          start_at=datetime(2026, 10, 15, 14, tzinfo=UTC),  # 10/15 23시 KST
                          end_at=datetime(2026, 10, 15, 17, tzinfo=UTC))  # 10/16 02시 KST
    assert len(expand(event, date(2026, 10, 16), date(2026, 10, 17))) == 1  # 다음 날 범위에도 걸친다
    assert expand(event, date(2026, 10, 17), date(2026, 10, 18)) == []
    midnight = CalendarEvent(kind=CalendarKind.TEAM, title="자정까지", all_day=False,
                             start_at=datetime(2026, 10, 15, 13, tzinfo=UTC),
                             end_at=datetime(2026, 10, 15, 15, tzinfo=UTC))  # 10/16 0시 KST에 끝남
    assert expand(midnight, date(2026, 10, 16), date(2026, 10, 17)) == []
