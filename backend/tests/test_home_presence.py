"""eClass에서 사라진 과목·과제·일정을 홈에서 빼기(11/19, 후보 15)와 eClass 일정·공지 동기화(결정 4).

동기화가 남긴 '이번 실행에서 받음' 표시로 홈(달력·이번 주·다가오는 7일·과목 줄)만 거르고, 행은 지우지 않는다.
가짜 어댑터(tests/test_lms_sync.py의 FakeAdapter)와 합성 데이터만 쓴다.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any, ClassVar

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api import dashboard as dashboard_api
from app.domain.models import (
    Assignment,
    CalendarEvent,
    CalendarKind,
    Course,
    CourseModule,
    File,
    FileOrigin,
    LmsConnection,
    ModuleItem,
    ModuleItemKind,
    SimilarKind,
    SimilarPair,
    Source,
    SyncStatus,
    User,
)
from app.domain.models import LmsProvider as DbLmsProvider
from app.domain.services.lms_sync import SyncScope, sync
from app.integrations.lms.base import (
    LmsAnnouncement,
    LmsAssignment,
    LmsAuthError,
    LmsCalendarEvent,
    LmsCapability,
    LmsCourse,
    LmsPermissionError,
    LmsSubmission,
    LmsTerm,
)
from app.integrations.lms.base import SubmissionState as DtoState
from tests.test_api_files import api, courses  # noqa: F401  (픽스처 재사용)
from tests.test_lms_sync import ALL_CAPABILITIES, FakeAdapter

NOW = datetime(2026, 10, 14, 3, 0, tzinfo=UTC)  # 2026-10-14(수) 12시 KST, 2026년 2학기 7주차
BASE = "https://lms.test"
FALL = LmsTerm("t26", "2026년 2학기", start_at=datetime(2026, 8, 31, 15, tzinfo=UTC),
               end_at=datetime(2026, 12, 20, 14, 59, tzinfo=UTC))
PAST = LmsTerm("t25", "2025년 2학기", start_at=datetime(2025, 8, 31, 15, tzinfo=UTC),
               end_at=datetime(2025, 12, 21, 14, 59, tzinfo=UTC))


def ts(*args: int) -> datetime:
    return datetime(*args, tzinfo=UTC)


def assignment(ext: str, course: str, title: str, due: datetime) -> LmsAssignment:
    return LmsAssignment(ext, course, title, due_at=due, submission_types=("online_upload",),
                         html_url=f"{BASE}/courses/{course}/assignments/{ext}",
                         submission=LmsSubmission(f"s{ext}", ext, DtoState.UNSUBMITTED))


def dataset(*, drop_course: bool = False, drop_assignment: bool = False) -> tuple[list[LmsCourse], dict[str, Any]]:
    courses = [
        LmsCourse("c1", "자료구조 01분반", term=FALL, state="available"),
        LmsCourse("c2", "수강정정한 과목 02분반", term=FALL, state="available"),
        LmsCourse("c9", "지난 학기 과목 01분반", term=PAST, state="completed"),
    ]
    if drop_course:
        courses = [c for c in courses if c.external_id != "c2"]
    c1 = [assignment("a1", "c1", "과제 1", ts(2026, 10, 15, 14, 59))]
    if not drop_assignment:
        c1.append(assignment("a2", "c1", "교수가 지운 과제", ts(2026, 10, 16, 14, 59)))
    return courses, {
        "c1": c1,
        "c2": [assignment("b1", "c2", "뺀 과목 과제", ts(2026, 10, 15, 5))],
        "c9": [assignment("p1", "c9", "작년 과제", ts(2025, 10, 15, 5))],
    }


class CalendarAdapter(FakeAdapter):
    """달력 일정·공지까지 주는 가짜 어댑터."""

    capabilities: ClassVar[frozenset[LmsCapability]] = ALL_CAPABILITIES | {
        LmsCapability.CALENDAR, LmsCapability.ANNOUNCEMENTS
    }

    def __init__(self, courses: Any, assignments: Any, *, events: Any = (), announcements: Any = ()) -> None:
        super().__init__(courses, assignments, {})
        self.events = events
        self.announcements = announcements
        self.window_calls: list[tuple[str, tuple[str, ...], datetime, datetime]] = []

    def list_calendar_events(self, course_external_ids: Sequence[str], start: datetime, end: datetime) -> list[LmsCalendarEvent]:
        self.window_calls.append(("calendar", tuple(course_external_ids), start, end))
        return self._give(list(self.events) if not isinstance(self.events, Exception) else self.events)

    def list_announcements(self, course_external_ids: Sequence[str], start: datetime, end: datetime) -> list[LmsAnnouncement]:
        self.window_calls.append(("announcements", tuple(course_external_ids), start, end))
        return self._give(list(self.announcements) if not isinstance(self.announcements, Exception) else self.announcements)


EVENTS = (
    LmsCalendarEvent("e1", "c1", "중간고사", start_at=ts(2026, 10, 20, 1), end_at=ts(2026, 10, 20, 3),
                     html_url=f"{BASE}/calendar?event_id=e1"),
    LmsCalendarEvent("e2", "c1", "휴강", start_at=ts(2026, 10, 15, 15), end_at=ts(2026, 10, 15, 15), all_day=True,
                     html_url=f"{BASE}/calendar?event_id=e2"),
    LmsCalendarEvent("e3", None, "과목 아닌 일정", start_at=ts(2026, 10, 16, 1)),
    LmsCalendarEvent("e4", "c1", "시각 없는 일정", start_at=None),
)
ANNOUNCEMENTS = (
    LmsAnnouncement("n1", "c2", "보강 안내", posted_at=ts(2026, 10, 13, 5),
                    html_url=f"{BASE}/courses/c2/discussion_topics/n1"),
)


@pytest.fixture
def connection(session: Session, user: User) -> LmsConnection:
    conn = LmsConnection(user_id=user.id, provider=DbLmsProvider.CANVAS, base_url=BASE)
    session.add(conn)
    session.commit()
    return conn


@pytest.fixture
def at_now(monkeypatch: pytest.MonkeyPatch) -> datetime:
    monkeypatch.setattr(dashboard_api, "utcnow", lambda: NOW)
    return NOW


def run_sync(session: Session, user: User, connection: LmsConnection, adapter: FakeAdapter,
             scope: SyncScope = SyncScope.ALL) -> Any:
    run = sync(session, user, connection, adapter, scope=scope, now=NOW)
    session.expire_all()
    return run


def home(client: TestClient, start: str = "2026-10-01", end: str = "2026-11-01") -> dict[str, Any]:
    res = client.get("/api/dashboard", params={"start": start, "end": end})
    assert res.status_code == 200, res.text
    return res.json()


def ext(session: Session, model: Any, external_id: str) -> Any:
    return session.scalars(sa.select(model).where(model.external_id == external_id)).one()


# ---------------------------------------------------------------------------
# 사라진 과목·과제
# ---------------------------------------------------------------------------


def test_course_and_assignment_gone_from_eclass_leave_home_but_rows_stay(
    client: TestClient, session: Session, user: User, connection: LmsConnection, at_now: datetime
) -> None:
    run1 = run_sync(session, user, connection, FakeAdapter(*dataset()))
    first = home(client)
    assert {c["base_name"] for c in first["courses"]} == {"자료구조", "수강정정한 과목"}
    assert {a["title"] for a in first["assignments"]} == {"과제 1", "교수가 지운 과제", "뺀 과목 과제"}
    assert ext(session, Course, "c1").last_seen_run_id == run1.id
    assert ext(session, Assignment, "a1").last_seen_run_id == run1.id == ext(session, Course, "c1").assignments_seen_run_id

    run2 = run_sync(session, user, connection, FakeAdapter(*dataset(drop_course=True, drop_assignment=True)))
    assert run2.status == SyncStatus.SUCCEEDED
    body = home(client)
    assert [c["base_name"] for c in body["courses"]] == ["자료구조"]
    assert [a["title"] for a in body["assignments"]] == ["과제 1"]
    assert [a["title"] for a in body["upcoming"]] == ["과제 1"]
    assert body["week"]["total"] == 1
    assert body["courses"][0]["todo_this_week"] == 1

    # 행은 그대로이고, 과목 화면·타임라인은 거르지 않는다(범위 밖)
    assert session.scalar(sa.select(sa.func.count()).select_from(Course)) == 3
    assert session.scalar(sa.select(sa.func.count()).select_from(Assignment)) == 4
    dropped = ext(session, Course, "c2")
    assert client.get(f"/api/courses/{dropped.id}").status_code == 200
    c1 = client.get(f"/api/courses/{ext(session, Course, 'c1').id}").json()
    assert "교수가 지운 과제" in str(c1)


def test_current_term_sync_leaves_other_terms_assignments_alone(
    client: TestClient, session: Session, user: User, connection: LmsConnection, at_now: datetime
) -> None:
    run1 = run_sync(session, user, connection, FakeAdapter(*dataset()))
    adapter = FakeAdapter(*dataset(drop_assignment=True))
    run2 = run_sync(session, user, connection, adapter, SyncScope.CURRENT_TERM)
    assert ("assignments", "c9") not in adapter.calls

    past = ext(session, Course, "c9")
    assert past.last_seen_run_id == run2.id  # 과목 목록은 전부 받으므로 과목 표시는 새 실행
    assert past.assignments_seen_run_id == run1.id  # 과제는 건드리지 않음
    assert ext(session, Assignment, "p1").last_seen_run_id == run1.id
    last_year = home(client, "2025-10-01", "2025-11-01")
    assert [a["title"] for a in last_year["assignments"]] == ["작년 과제"]
    assert "교수가 지운 과제" not in {a["title"] for a in home(client)["assignments"]}


def test_failed_assignment_stage_keeps_what_home_showed(
    client: TestClient, session: Session, user: User, connection: LmsConnection, at_now: datetime
) -> None:
    run_sync(session, user, connection, FakeAdapter(*dataset()))
    courses, assignments = dataset()
    assignments["c1"] = LmsPermissionError("권한 없음", status_code=401)
    run = run_sync(session, user, connection, FakeAdapter(courses, assignments))
    assert run.status == SyncStatus.PARTIAL
    assert {a["title"] for a in home(client)["assignments"]} == {"과제 1", "교수가 지운 과제", "뺀 과목 과제"}


def test_auth_failure_after_course_list_does_not_hide_courses(
    client: TestClient, session: Session, user: User, connection: LmsConnection, at_now: datetime
) -> None:
    run_sync(session, user, connection, FakeAdapter(*dataset()))
    courses, assignments = dataset()
    assignments["c1"] = LmsAuthError("만료")
    run = run_sync(session, user, connection, FakeAdapter(courses, assignments))
    assert run.status == SyncStatus.FAILED
    body = home(client)
    assert {c["base_name"] for c in body["courses"]} == {"자료구조", "수강정정한 과목"}
    assert "과제 1" in {a["title"] for a in body["assignments"]}


def test_old_rows_without_any_marking_sync_stay_visible(
    client: TestClient, session: Session, courses: dict[str, Course], user: User, at_now: datetime  # noqa: F811
) -> None:
    # 표시 칸이 생기기 전 데이터(동기화가 아직 표시를 남기지 않음): 그대로 보인다
    for key in ("dm", "ml"):
        session.add(Assignment(course_id=courses[key].id, source=Source.CANVAS, external_id=f"old-{key}",
                               title=f"옛 과제 {key}", due_at=ts(2026, 10, 15, 5), submission_types=["online_upload"]))
    session.commit()
    body = home(client)
    assert len(body["courses"]) == 3
    assert {a["title"] for a in body["assignments"]} == {"옛 과제 dm", "옛 과제 ml"}


def test_marking_does_not_touch_updated_at(
    session: Session, user: User, connection: LmsConnection
) -> None:
    run_sync(session, user, connection, FakeAdapter(*dataset()))
    before = {c.external_id: c.updated_at for c in session.scalars(sa.select(Course))}
    a_before = ext(session, Assignment, "a1").updated_at
    run2 = run_sync(session, user, connection, FakeAdapter(*dataset()))
    assert run2.details["created"] == {}
    assert {c.external_id: c.updated_at for c in session.scalars(sa.select(Course))} == before
    assert ext(session, Assignment, "a1").updated_at == a_before
    assert ext(session, Assignment, "a1").last_seen_run_id == run2.id


# ---------------------------------------------------------------------------
# eClass 일정·공지 동기화
# ---------------------------------------------------------------------------


def test_calendar_and_announcements_are_upserted_for_current_term_only(
    client: TestClient, session: Session, user: User, connection: LmsConnection, at_now: datetime
) -> None:
    courses, assignments = dataset()
    adapter = CalendarAdapter(courses, assignments, events=EVENTS, announcements=ANNOUNCEMENTS)
    run = run_sync(session, user, connection, adapter)
    assert run.status == SyncStatus.SUCCEEDED, run.errors
    assert run.details["calendar_event_count"] == 2 and run.details["announcement_count"] == 1

    # 이번 학기 과목만(지난 학기 c9 제외), 이번 학기 기간만
    assert [(kind, ids) for kind, ids, _, _ in adapter.window_calls] == [
        ("calendar", ("c1", "c2")), ("announcements", ("c1", "c2"))
    ]
    _, _, start, end = adapter.window_calls[0]
    assert start == FALL.start_at and end == FALL.end_at

    rows = {r.external_id: r for r in session.scalars(sa.select(CalendarEvent))}
    assert set(rows) == {"event:e1", "event:e2", "announcement:n1"}  # 과목 아닌 것·시각 없는 것은 건너뜀
    exam = rows["event:e1"]
    assert (exam.kind, exam.title, exam.source, exam.course_id) == (
        CalendarKind.LMS_EVENT, "중간고사", Source.CANVAS, ext(session, Course, "c1").id
    )
    assert exam.html_url == f"{BASE}/calendar?event_id=e1" and exam.memo is None
    assert rows["event:e2"].all_day is True
    notice = rows["announcement:n1"]
    assert notice.kind == CalendarKind.LMS_ANNOUNCEMENT and notice.start_at == ts(2026, 10, 13, 5)

    events = {e["title"]: e for e in home(client)["events"]}
    assert set(events) == {"중간고사", "휴강", "보강 안내"}
    assert events["중간고사"]["editable"] is False and events["중간고사"]["source"] == "canvas"
    assert events["보강 안내"]["course_name"] == "수강정정한 과목 02분반"

    # 같은 응답으로 다시: 행이 늘지 않음
    again = run_sync(session, user, connection,
                     CalendarAdapter(courses, assignments, events=EVENTS, announcements=ANNOUNCEMENTS))
    assert again.details["created"] == {}
    assert session.scalar(sa.select(sa.func.count()).select_from(CalendarEvent)) == 3


def test_event_removed_in_eclass_leaves_home_and_dropped_course_hides_its_notices(
    client: TestClient, session: Session, user: User, connection: LmsConnection, at_now: datetime
) -> None:
    courses, assignments = dataset()
    run_sync(session, user, connection, CalendarAdapter(courses, assignments, events=EVENTS, announcements=ANNOUNCEMENTS))
    courses2, assignments2 = dataset(drop_course=True)
    run_sync(session, user, connection, CalendarAdapter(courses2, assignments2, events=EVENTS[1:], announcements=()))
    assert {e["title"] for e in home(client)["events"]} == {"휴강"}
    assert session.scalar(sa.select(sa.func.count()).select_from(CalendarEvent)) == 3  # 지우지 않음


def test_calendar_permission_error_is_recorded_and_keeps_previous_events(
    client: TestClient, session: Session, user: User, connection: LmsConnection, at_now: datetime
) -> None:
    courses, assignments = dataset()
    run_sync(session, user, connection, CalendarAdapter(courses, assignments, events=EVENTS, announcements=ANNOUNCEMENTS))
    denied = LmsPermissionError("Canvas 권한 없음(401)", status_code=401, path="/api/v1/calendar_events")
    run = run_sync(session, user, connection,
                   CalendarAdapter(courses, assignments, events=denied, announcements=()))
    assert run.status == SyncStatus.PARTIAL
    assert [e["stage"] for e in run.errors] == ["calendar"]
    assert run.details["calendar_event_count"] is None and run.details["announcement_count"] == 0
    # 일정은 지난번 것이 그대로, 공지는 이번에 0개를 받았으니 빠짐. 과제는 정상
    titles = {e["title"] for e in home(client)["events"]}
    assert titles == {"중간고사", "휴강"}
    assert "과제 1" in {a["title"] for a in home(client)["assignments"]}


def test_calendar_auth_error_stops_the_sync(
    session: Session, user: User, connection: LmsConnection
) -> None:
    courses, assignments = dataset()
    run = run_sync(session, user, connection,
                   CalendarAdapter(courses, assignments, events=LmsAuthError("만료"), announcements=()))
    assert run.status == SyncStatus.FAILED
    assert connection.status.value == "ERROR"


def test_without_calendar_capability_home_still_works(
    client: TestClient, session: Session, user: User, connection: LmsConnection, at_now: datetime
) -> None:
    run = run_sync(session, user, connection, FakeAdapter(*dataset()))
    assert run.status == SyncStatus.SUCCEEDED
    assert "calendar" in run.details["skipped_stages"] and "announcements" in run.details["skipped_stages"]
    assert run.details["calendar_event_count"] is None
    assert home(client)["events"] == []


def test_real_canvas_adapter_stores_titles_and_links_only(session: Session, user: User) -> None:
    """실제 CanvasAdapter + 가짜 Canvas 서버(공식 API 형식 합성 응답) → calendar_events."""
    from tests.integrations.canvas_fake import BASE_URL
    from tests.test_lms_sync import _canvas_adapter, all_db_text

    conn = LmsConnection(user_id=user.id, provider=DbLmsProvider.CANVAS, base_url=BASE_URL)
    session.add(conn)
    session.commit()
    fake, make = _canvas_adapter()
    with make() as adapter:
        run = sync(session, user, conn, adapter, now=NOW)
    assert run.status == SyncStatus.SUCCEEDED, run.errors

    [calendar_request] = fake.requests_to("/api/v1/calendar_events")
    assert calendar_request.url.params.get_list("context_codes[]") == ["course_201"]  # 이번 학기 과목만
    assert calendar_request.url.params["start_date"] == "2026-08-31T15:00:00Z"
    rows = {r.external_id: r for r in session.scalars(sa.select(CalendarEvent))}
    assert set(rows) == {"event:5101", "announcement:6101"}  # 202(지난 학기)·지워진 일정·과목 아닌 일정은 없음
    text = all_db_text(session)
    assert "저장하면 안 됨" not in text and "합성 강의실" not in text  # 본문·장소는 저장하지 않는다


# ---------------------------------------------------------------------------
# 과목 줄 값
# ---------------------------------------------------------------------------


def test_course_row_has_week_items_and_similar_pairs(
    client: TestClient, session: Session, courses: dict[str, Course], user: User, at_now: datetime  # noqa: F811
) -> None:
    dm = courses["dm"]
    module = CourseModule(course_id=dm.id, source=Source.CANVAS, external_id="m-dm-7", name="7주차", position=2)
    session.add(module)
    session.flush()
    for i, (title, kind) in enumerate([("7주차", ModuleItemKind.SUBHEADER), ("7주차 강의: 그래프", ModuleItemKind.EXTERNAL_TOOL),
                                       ("7주차 퀴즈", ModuleItemKind.QUIZ)]):
        session.add(ModuleItem(module_id=module.id, source=Source.CANVAS, external_id=f"dm7-{i}", title=title,
                               kind=kind, position=i, week_no=7))
    files = [File(user_id=user.id, origin=FileOrigin.USER_UPLOAD, filename=f"필기{i}.txt", course_id=c.id)
             for i, c in enumerate([dm, dm, dm, courses["ml"]])]
    session.add_all(files)
    session.flush()
    session.add_all([
        SimilarPair(user_id=user.id, file_a_id=files[0].id, file_b_id=files[1].id, kind=SimilarKind.SAME, score=1.0),
        SimilarPair(user_id=user.id, file_a_id=files[2].id, file_b_id=files[3].id, kind=SimilarKind.SIMILAR, score=0.9),
    ])
    session.commit()

    rows = {c["base_name"]: c for c in home(client)["courses"]}
    assert rows["이산수학"]["week_item_count"] == 2 and rows["이산수학"]["week_first_item"] == "7주차 강의: 그래프"
    assert rows["이산수학"]["similar_count"] == 2  # 같은 과목 쌍 1 + 다른 과목과 걸친 쌍 1
    assert rows["머신러닝프로젝트"]["similar_count"] == 1
    assert rows["컴퓨터그래픽스"]["week_item_count"] == 0 and rows["컴퓨터그래픽스"]["week_first_item"] is None
    assert rows["컴퓨터그래픽스"]["similar_count"] == 0
