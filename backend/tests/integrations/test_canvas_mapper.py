"""mapper: Canvas JSON → LMS 중립 DTO (HTTP 없음)."""

from dataclasses import FrozenInstanceError
from datetime import UTC, datetime

import pytest

from app.integrations.lms.base import ModuleItemKind, SubmissionState, TodoKind, unique_terms
from app.integrations.lms.canvas import mapper
from tests.integrations.canvas_fake import BASE_URL, load_fixture


def _courses():
    rows = load_fixture("courses_page1.json") + load_fixture("courses_page2.json")
    return {c.external_id: c for c in (mapper.map_course(row, BASE_URL) for row in rows)}


# --- 과목 → 학기 -----------------------------------------------------------------


def test_course_with_term():
    course = _courses()["201"]
    assert course.name == "테스트 자료구조 01분반"
    assert course.course_code == "TEST201-01"
    assert course.state == "available"
    assert course.enrollment_types == ("student",)
    assert course.html_url == f"{BASE_URL}/courses/201"
    assert course.start_at == datetime(2026, 8, 31, 15, 0, tzinfo=UTC)  # +09:00 → UTC
    assert course.term is not None
    assert course.term.external_id == "31"
    assert course.term.name == "2026년 2학기"
    assert course.term.start_at == datetime(2026, 8, 31, 15, 0, tzinfo=UTC)
    assert course.term.is_default is False


def test_course_uses_original_name_over_nickname():
    course = _courses()["202"]
    assert course.name == "테스트 알고리즘 02분반"
    assert course.term.name == "2025년 2학기"


def test_course_in_default_term():
    course = _courses()["203"]
    assert course.term is not None
    assert course.term.name == "Default Term"
    assert course.term.is_default is True
    assert course.term.start_at is None


def test_course_without_term():
    course = _courses()["204"]
    assert course.term is None
    assert course.enrollment_types == ("ta",)


def test_access_restricted_course_maps_without_crashing():
    course = _courses()["205"]
    assert course.access_restricted is True
    assert course.name == ""
    assert course.term is None


def test_unique_terms_keeps_first_seen_order():
    terms = unique_terms(_courses().values())
    assert [t.name for t in terms] == ["2026년 2학기", "2025년 2학기", "Default Term", "2026년 하계계절학기"]


# --- 과제·제출물·첨부 -----------------------------------------------------------------


def _assignments():
    return {a.external_id: a for a in (mapper.map_assignment(row, "201") for row in load_fixture("assignments.json"))}


def test_graded_assignment_with_attachments_hyphen_content_type():
    assignment = _assignments()["501"]
    assert assignment.course_external_id == "201"
    assert assignment.title == "테스트 과제 1 (채점 완료)"
    assert assignment.due_at == datetime(2026, 9, 15, 14, 59, 59, tzinfo=UTC)
    assert assignment.points_possible == 100.0
    assert assignment.submission_types == ("online_upload",)
    assert assignment.published is True

    submission = assignment.submission
    assert submission is not None
    assert submission.external_id == "7001"
    assert submission.assignment_external_id == "501"
    assert submission.state is SubmissionState.GRADED
    assert submission.raw_state == "graded"
    assert submission.score == 95.0
    assert submission.grade == "95"
    assert submission.attempt == 1
    assert submission.excused is False  # null → False

    first, second = submission.attachments
    assert first.external_id == "9001"
    assert first.filename == "보고서_최종.pdf"  # display_name 우선
    assert first.content_type == "application/pdf"  # 'content-type'(하이픈)
    assert first.size_bytes == 123456
    assert first.download_url.endswith("verifier=FAKE")
    assert second.content_type == "application/zip"


def test_submitted_late_assignment_with_underscore_content_type():
    submission = _assignments()["502"].submission
    assert submission.state is SubmissionState.SUBMITTED
    assert submission.late is True
    assert submission.submitted_at == datetime(2026, 10, 1, 16, 0, tzinfo=UTC)  # 01:00+09:00
    (attachment,) = submission.attachments
    assert attachment.content_type.startswith("application/vnd.openxmlformats")  # 'content_type'(밑줄)
    assert attachment.filename == "발표자료.pptx"


def test_unsubmitted_assignment():
    submission = _assignments()["503"].submission
    assert submission.state is SubmissionState.UNSUBMITTED
    assert submission.submitted_at is None
    assert submission.missing is True
    assert submission.attempt is None
    assert submission.attachments == ()


def test_assignment_without_submission_key():
    assignment = _assignments()["504"]
    assert assignment.submission is None
    assert assignment.due_at is None
    assert assignment.points_possible is None
    assert assignment.published is None


@pytest.mark.parametrize(
    ("workflow_state", "expected"),
    [
        ("unsubmitted", SubmissionState.UNSUBMITTED),
        ("submitted", SubmissionState.SUBMITTED),
        ("graded", SubmissionState.GRADED),
        ("pending_review", SubmissionState.PENDING_REVIEW),
        (None, SubmissionState.UNSUBMITTED),
        ("deleted", SubmissionState.OTHER),
    ],
)
def test_submission_state_mapping(workflow_state, expected):
    assert mapper.submission_state(workflow_state) is expected


# --- 모듈 -------------------------------------------------------------------------


def test_module_items_kinds_including_external_tool():
    module = mapper.map_module(load_fixture("modules.json")[0], "201")
    assert module.external_id == "801"
    assert module.course_external_id == "201"
    assert module.name == "lecture notes"
    assert module.items_count == 9
    kinds = [item.kind for item in module.items]
    assert kinds == [
        ModuleItemKind.EXTERNAL_TOOL,
        ModuleItemKind.EXTERNAL_TOOL,
        ModuleItemKind.SUBHEADER,
        ModuleItemKind.FILE,
        ModuleItemKind.PAGE,
        ModuleItemKind.EXTERNAL_URL,
        ModuleItemKind.ASSIGNMENT,
        ModuleItemKind.QUIZ,
        ModuleItemKind.DISCUSSION,
    ]
    week1 = module.items[0]
    assert week1.title == "week1"
    assert week1.raw_type == "ExternalTool"
    assert week1.module_external_id == "801"
    assert "/learningx/lti/lecture_attendance/items/view/1" in week1.external_url
    assert module.items[3].indent == 1
    assert module.items[6].content_external_id == "501"


def test_unknown_module_item_type_is_other():
    item = mapper.map_module_item({"id": 1, "title": "x", "type": "SomethingNew"}, "9")
    assert item.kind is ModuleItemKind.OTHER
    assert item.raw_type == "SomethingNew"
    assert item.module_external_id == "9"


def test_module_with_items_passed_separately():
    module_row = load_fixture("modules.json")[1]  # items 키 없음
    module = mapper.map_module(module_row, "201", load_fixture("module_802_items.json"))
    assert [i.title for i in module.items] == ["week3", "week4", "알 수 없는 종류"]


# --- 할 일 ------------------------------------------------------------------------


def test_todo_items():
    items = [mapper.map_todo_item(row) for row in load_fixture("todo.json")]

    assignment_todo = items[0]
    assert assignment_todo.kind is TodoKind.SUBMIT
    assert assignment_todo.raw_kind == "submitting"
    assert assignment_todo.title == "테스트 과제 3 (미제출)"
    assert assignment_todo.course_external_id == "201"
    assert assignment_todo.course_name == "테스트 자료구조 01분반"
    assert assignment_todo.due_at == datetime(2026, 11, 5, 14, 59, 59, tzinfo=UTC)
    assert assignment_todo.html_url.endswith("/assignments/503#submit")
    assert assignment_todo.assignment.external_id == "503"
    assert assignment_todo.assignment.course_external_id == "201"

    quiz_todo = items[1]
    assert quiz_todo.kind is TodoKind.SUBMIT
    assert quiz_todo.title == "테스트 퀴즈 1"
    assert quiz_todo.assignment is None
    assert quiz_todo.due_at == datetime(2026, 11, 3, 14, 59, 59, tzinfo=UTC)

    grading_todo = items[2]
    assert grading_todo.kind is TodoKind.GRADE
    assert grading_todo.course_external_id == "204"
    assert grading_todo.html_url.endswith("/assignments/601")


# --- 공통 -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2026-09-01T00:00:00Z", datetime(2026, 9, 1, tzinfo=UTC)),
        ("2026-09-01T09:00:00+09:00", datetime(2026, 9, 1, tzinfo=UTC)),
        ("2026-09-01T00:00:00", datetime(2026, 9, 1, tzinfo=UTC)),  # 타임존 없음 → UTC
        ("not a date", None),
        ("", None),
        (None, None),
    ],
)
def test_parse_datetime(value, expected):
    assert mapper.parse_datetime(value) == expected


def test_ids_are_strings():
    assert mapper.to_id(123) == "123"
    assert mapper.to_id("123") == "123"
    assert mapper.to_id(None) is None


def test_dtos_are_frozen_hashable_and_raw_is_ignored_in_equality():
    row = load_fixture("assignments.json")[0]
    a = mapper.map_assignment(row, "201")
    b = mapper.map_assignment({**row, "extra_field": "ignored"}, "201")
    assert a == b  # raw는 비교에서 제외
    assert hash(a) == hash(b)
    assert a.raw["id"] == 501
    with pytest.raises(FrozenInstanceError):
        a.title = "changed"  # type: ignore[misc]
