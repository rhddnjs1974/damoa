"""CanvasAdapter 달력 일정·공지(11/19): Canvas 공식 REST API 형식의 합성 픽스처로 요청 모양과 DTO 변환을 확인한다.

실제 eClass가 이 API를 학생 토큰에 주는지는 아직 실측 전이다(docs/lms-adapter.md 8절). 네트워크는 쓰지 않는다.
"""

from datetime import UTC, datetime

import pytest

from app.integrations.lms.base import (
    LmsAuthError,
    LmsCapability,
    LmsNotSupportedError,
    LmsPermissionError,
)
from app.integrations.lms.canvas import mapper
from app.integrations.lms.moodle.adapter import MoodleAdapter
from tests.integrations.canvas_fake import BASE_URL, link_header, load_fixture

START = datetime(2026, 8, 31, 15, tzinfo=UTC)
END = datetime(2026, 12, 20, 14, 59, 59, tzinfo=UTC)


def test_capabilities_include_calendar_and_announcements(canvas_adapter):
    assert canvas_adapter.supports(LmsCapability.CALENDAR)
    assert canvas_adapter.supports(LmsCapability.ANNOUNCEMENTS)


def test_calendar_events_request_and_mapping(fake_canvas, canvas_adapter):
    fake_canvas.add_json("/api/v1/calendar_events", load_fixture("calendar_events.json"))

    events = canvas_adapter.list_calendar_events(["201", "202", "201", " "], START, END)

    [request] = fake_canvas.requests
    assert request.url.path == "/api/v1/calendar_events"
    assert request.url.params["type"] == "event"
    assert request.url.params.get_list("context_codes[]") == ["course_201", "course_202"]  # 중복·빈 값 제외
    assert request.url.params["start_date"] == "2026-08-31T15:00:00Z"
    assert request.url.params["end_date"] == "2026-12-20T14:59:59Z"
    assert request.url.params["per_page"] == "50"
    # 지워진 일정(workflow_state=deleted)은 뺀다. 과목이 아닌 문맥은 course_external_id가 None
    assert [e.external_id for e in events] == ["5101", "5102", "5104"]
    exam, holiday, personal = events
    assert (exam.course_external_id, exam.title, exam.all_day) == ("201", "중간고사(합성)", False)
    assert exam.start_at == datetime(2026, 10, 20, 1, tzinfo=UTC) and exam.end_at == datetime(2026, 10, 20, 3, tzinfo=UTC)
    assert exam.html_url == "https://canvas.test/calendar?event_id=5101&include_contexts=course_201"
    assert holiday.all_day is True and holiday.start_at == datetime(2026, 10, 8, 15, tzinfo=UTC)  # +09:00 → UTC
    assert personal.course_external_id is None and personal.end_at is None
    assert not hasattr(exam, "description")  # 본문·설명은 DTO에 없다


def test_announcements_request_and_mapping(fake_canvas, canvas_adapter):
    fake_canvas.add_json("/api/v1/announcements", load_fixture("announcements.json"))

    items = canvas_adapter.list_announcements(["201", "202"], START, END)

    [request] = fake_canvas.requests
    assert request.url.params.get_list("context_codes[]") == ["course_201", "course_202"]
    assert request.url.params["start_date"] == "2026-08-31T15:00:00Z"
    assert "type" not in request.url.params
    assert [(a.external_id, a.course_external_id, a.title) for a in items] == [
        ("6101", "201", "과제 2 안내(합성)"), ("6102", "202", "보강 일정(합성)")
    ]
    assert items[0].posted_at == datetime(2026, 10, 13, 5, 30, tzinfo=UTC)
    assert items[1].posted_at == datetime(2026, 10, 14, 15, tzinfo=UTC)  # posted_at이 없으면 예약 게시 시각
    assert items[0].html_url == "https://canvas.test/courses/201/discussion_topics/6101"
    assert not hasattr(items[0], "message")


def test_more_than_ten_courses_are_split_into_batches_and_pages_followed(fake_canvas, canvas_adapter):
    calls: list[list[str]] = []
    rows = load_fixture("calendar_events.json")

    def handler(request):
        import httpx

        codes = request.url.params.get_list("context_codes[]")
        calls.append(codes)
        if request.url.params.get("page") == "2":
            return httpx.Response(200, json=[rows[1]])
        if len(codes) == 10:
            next_url = f"{BASE_URL}/api/v1/calendar_events?page=2&per_page=50"
            return httpx.Response(200, json=[rows[0]], headers={"Link": link_header(next=next_url)})
        return httpx.Response(200, json=[rows[0]])  # 다음 묶음에 같은 일정이 다시 와도 한 번만

    fake_canvas.add("/api/v1/calendar_events", handler)
    fake_canvas.add("/api/v1/calendar_events", handler, page="2")

    events = canvas_adapter.list_calendar_events([str(i) for i in range(301, 313)], START, END)

    assert [len(c) for c in calls] == [10, 0, 2]  # 첫 묶음 10개(+다음 페이지), 둘째 묶음 2개
    assert calls[0][0] == "course_301" and calls[2] == ["course_311", "course_312"]
    assert [e.external_id for e in events] == ["5101", "5102"]


def test_401_on_calendar_is_permission_not_auth(fake_canvas, canvas_adapter):
    fake_canvas.add_text("/api/v1/calendar_events", "", status=401)
    with pytest.raises(LmsPermissionError):
        canvas_adapter.list_calendar_events(["201"], START, END)
    fake_canvas.add_json("/api/v1/announcements", load_fixture("error_unauthorized_action.json"), status=401)
    with pytest.raises(LmsPermissionError):
        canvas_adapter.list_announcements(["201"], START, END)


def test_invalid_token_on_calendar_is_still_auth_error(fake_canvas, canvas_adapter):
    fake_canvas.add_json("/api/v1/calendar_events", load_fixture("error_invalid_token.json"), status=401)
    with pytest.raises(LmsAuthError):
        canvas_adapter.list_calendar_events(["201"], START, END)


def test_no_courses_means_no_request(fake_canvas, canvas_adapter):
    assert canvas_adapter.list_calendar_events([], START, END) == []
    assert canvas_adapter.list_announcements([], START, END) == []
    assert fake_canvas.requests == []


def test_naive_window_is_rejected(canvas_adapter):
    with pytest.raises(ValueError):
        canvas_adapter.list_calendar_events(["201"], datetime(2026, 9, 1), END)


def test_context_code_parsing():
    assert mapper.course_id_from_context("course_201") == "201"
    assert mapper.course_id_from_context("user_1001") is None
    assert mapper.course_id_from_context("group_5") is None
    assert mapper.course_id_from_context(None) is None
    # 분반 문맥은 과목 id가 아니다('section_456'으로 읽으면 동기화가 과목을 못 찾아 버린다)
    assert mapper.course_id_from_context("course_section_456") is None
    assert mapper.course_id_from_context("course_") is None


def test_section_events_map_to_their_course(fake_canvas, canvas_adapter):
    # Canvas 공식 형식: 분반별로 날짜를 달리 넣은 일정은 분반 문맥의 자식 일정으로 오고 과목은 effective_context_code에
    fake_canvas.add_json("/api/v1/calendar_events", load_fixture("calendar_events_sections.json"))

    events = canvas_adapter.list_calendar_events(["201", "202"], START, END)

    assert [(e.external_id, e.course_external_id) for e in events] == [
        ("5201", "201"),  # effective_context_code의 과목
        ("5202", "202"),  # 쉼표로 여러 문맥이면 과목 문맥인 첫 값
        ("5203", None),  # 분반 문맥만 오면 과목을 모른다(분반 id를 과목 id로 쓰지 않음)
    ]
    assert events[0].title == "분반별 퀴즈(합성, 01분반 날짜)"
    assert events[0].start_at == datetime(2026, 10, 21, 1, tzinfo=UTC)


def test_moodle_and_base_default_do_not_pretend():
    moodle = MoodleAdapter("https://moodle.test")
    assert not moodle.supports(LmsCapability.CALENDAR)
    with pytest.raises(LmsNotSupportedError):
        moodle.list_calendar_events(["1"], START, END)
    with pytest.raises(LmsNotSupportedError):
        moodle.list_announcements(["1"], START, END)
