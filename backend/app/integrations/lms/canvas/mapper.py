"""Canvas JSON → LMS 중립 DTO 변환(순수 함수, HTTP 없음).

필드 이름은 Canvas 공개 REST API 문서 + 인수인계 4.2 실측 기준.
없는 필드는 None/기본값으로 둔다(응답마다 빠지는 필드가 있음). 확신 없는 부분은 docs/lms-adapter.md에 '미확인'.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from types import MappingProxyType
from typing import Any

from app.integrations.lms.base import (
    LmsAnnouncement,
    LmsAssignment,
    LmsAttachment,
    LmsCalendarEvent,
    LmsCourse,
    LmsModule,
    LmsModuleItem,
    LmsSubmission,
    LmsTerm,
    LmsTodoItem,
    LmsUser,
    ModuleItemKind,
    SubmissionState,
    TodoKind,
)

# Canvas 기본 학기 이름(학기 미지정 과목이 모이는 곳). eClass가 다른 이름을 쓰는지는 미확인
DEFAULT_TERM_NAMES = frozenset({"default term"})

_SUBMISSION_STATES = {
    "unsubmitted": SubmissionState.UNSUBMITTED,
    "submitted": SubmissionState.SUBMITTED,
    "graded": SubmissionState.GRADED,
    "pending_review": SubmissionState.PENDING_REVIEW,
}

_MODULE_ITEM_KINDS = {
    "File": ModuleItemKind.FILE,
    "Page": ModuleItemKind.PAGE,
    "Assignment": ModuleItemKind.ASSIGNMENT,
    "Quiz": ModuleItemKind.QUIZ,
    "Discussion": ModuleItemKind.DISCUSSION,
    "ExternalTool": ModuleItemKind.EXTERNAL_TOOL,
    "ExternalUrl": ModuleItemKind.EXTERNAL_URL,
    "SubHeader": ModuleItemKind.SUBHEADER,
}

_TODO_KINDS = {
    "submitting": TodoKind.SUBMIT,
    "grading": TodoKind.GRADE,
}


# --- 작은 도우미 ---------------------------------------------------------------


def _raw(data: Mapping[str, Any]) -> Mapping[str, Any]:
    return MappingProxyType(dict(data))


def to_id(value: Any) -> str | None:
    """Canvas id(숫자 또는 문자열) → 문자열. 없으면 None."""
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value)


def parse_datetime(value: Any) -> datetime | None:
    """ISO 8601 문자열 → UTC aware datetime. 형식이 이상하면 None(타임존 없으면 UTC로 간주)."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value)
    return text if text != "" else None


def _int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _bool(value: Any) -> bool:
    return value is True


def _dicts(value: Any) -> Iterable[Mapping[str, Any]]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, Mapping)]


# --- 정규화 ---------------------------------------------------------------------


def submission_state(workflow_state: Any) -> SubmissionState:
    """Canvas submission.workflow_state → SubmissionState. 값이 없으면 UNSUBMITTED."""
    if workflow_state is None or workflow_state == "":
        return SubmissionState.UNSUBMITTED
    return _SUBMISSION_STATES.get(str(workflow_state).lower(), SubmissionState.OTHER)


def module_item_kind(item_type: Any) -> ModuleItemKind:
    """Canvas module item type → ModuleItemKind."""
    return _MODULE_ITEM_KINDS.get(str(item_type), ModuleItemKind.OTHER)


# --- 변환 함수 -------------------------------------------------------------------


def map_user(data: Mapping[str, Any]) -> LmsUser:
    return LmsUser(
        external_id=to_id(data.get("id")) or "",
        name=_str(data.get("name")) or "",
        short_name=_str(data.get("short_name")),
        raw=_raw(data),
    )


def map_term(data: Any) -> LmsTerm | None:
    """course.term(include[]=term) → LmsTerm. term이 없거나 null이면 None."""
    if not isinstance(data, Mapping):
        return None
    name = _str(data.get("name"))
    return LmsTerm(
        external_id=to_id(data.get("id")),
        name=name,
        start_at=parse_datetime(data.get("start_at")),
        end_at=parse_datetime(data.get("end_at")),
        is_default=name is not None and name.strip().lower() in DEFAULT_TERM_NAMES,
        raw=_raw(data),
    )


def map_course(data: Mapping[str, Any], base_url: str | None = None) -> LmsCourse:
    course_id = to_id(data.get("id")) or ""
    # 사용자가 과목 별명을 정하면 name=별명, original_name=원래 이름
    name = _str(data.get("original_name")) or _str(data.get("name")) or ""
    enrollment_types = tuple(
        str(e["type"]) for e in _dicts(data.get("enrollments")) if e.get("type") is not None
    )
    html_url = f"{base_url.rstrip('/')}/courses/{course_id}" if base_url and course_id else None
    return LmsCourse(
        external_id=course_id,
        name=name,
        course_code=_str(data.get("course_code")),
        term=map_term(data.get("term")),
        start_at=parse_datetime(data.get("start_at")),
        end_at=parse_datetime(data.get("end_at")),
        state=_str(data.get("workflow_state")),
        enrollment_types=enrollment_types,
        access_restricted=_bool(data.get("access_restricted_by_date")),
        html_url=html_url,
        raw=_raw(data),
    )


def map_attachment(data: Mapping[str, Any]) -> LmsAttachment:
    """Canvas File 객체 → LmsAttachment. 'content-type'(공식 문서)과 'content_type' 둘 다 받는다."""
    content_type = data.get("content-type")
    if content_type is None:
        content_type = data.get("content_type")
    return LmsAttachment(
        external_id=to_id(data.get("id")) or "",
        filename=_str(data.get("display_name")) or _str(data.get("filename")) or "",
        content_type=_str(content_type),
        size_bytes=_int(data.get("size")),
        download_url=_str(data.get("url")),
        created_at=parse_datetime(data.get("created_at")),
        updated_at=parse_datetime(data.get("updated_at")),
        raw=_raw(data),
    )


def map_submission(data: Mapping[str, Any], assignment_external_id: str | None = None) -> LmsSubmission:
    return LmsSubmission(
        external_id=to_id(data.get("id")),
        assignment_external_id=assignment_external_id or to_id(data.get("assignment_id")) or "",
        state=submission_state(data.get("workflow_state")),
        raw_state=_str(data.get("workflow_state")),
        submitted_at=parse_datetime(data.get("submitted_at")),
        graded_at=parse_datetime(data.get("graded_at")),
        score=_float(data.get("score")),
        grade=_str(data.get("grade")),
        late=_bool(data.get("late")),
        missing=_bool(data.get("missing")),
        excused=_bool(data.get("excused")),
        attempt=_int(data.get("attempt")),
        submission_type=_str(data.get("submission_type")),
        attachments=tuple(map_attachment(a) for a in _dicts(data.get("attachments"))),
        raw=_raw(data),
    )


def map_assignment(data: Mapping[str, Any], course_external_id: str | None = None) -> LmsAssignment:
    assignment_id = to_id(data.get("id")) or ""
    submission_data = data.get("submission")
    submission = (
        map_submission(submission_data, assignment_id) if isinstance(submission_data, Mapping) else None
    )
    submission_types = data.get("submission_types")
    published = data.get("published")
    return LmsAssignment(
        external_id=assignment_id,
        course_external_id=to_id(data.get("course_id")) or course_external_id,
        title=_str(data.get("name")) or "",
        description=_str(data.get("description")),
        due_at=parse_datetime(data.get("due_at")),
        unlock_at=parse_datetime(data.get("unlock_at")),
        lock_at=parse_datetime(data.get("lock_at")),
        points_possible=_float(data.get("points_possible")),
        submission_types=tuple(str(t) for t in submission_types) if isinstance(submission_types, list) else (),
        html_url=_str(data.get("html_url")),
        published=published if isinstance(published, bool) else None,
        submission=submission,
        raw=_raw(data),
    )


def map_module_item(data: Mapping[str, Any], module_external_id: str | None = None) -> LmsModuleItem:
    return LmsModuleItem(
        external_id=to_id(data.get("id")) or "",
        module_external_id=to_id(data.get("module_id")) or module_external_id or "",
        title=_str(data.get("title")) or "",
        kind=module_item_kind(data.get("type")),
        raw_type=_str(data.get("type")),
        position=_int(data.get("position")),
        indent=_int(data.get("indent")) or 0,
        html_url=_str(data.get("html_url")),
        external_url=_str(data.get("external_url")),
        content_external_id=to_id(data.get("content_id")),
        raw=_raw(data),
    )


def map_module(
    data: Mapping[str, Any],
    course_external_id: str,
    items: Iterable[Mapping[str, Any]] | None = None,
) -> LmsModule:
    """모듈 → LmsModule. items를 따로 받아 왔으면(items_url) 그것을 쓰고, 아니면 data['items']."""
    module_id = to_id(data.get("id")) or ""
    item_dicts = list(items) if items is not None else list(_dicts(data.get("items")))
    mapped_items = tuple(map_module_item(item, module_id) for item in item_dicts if isinstance(item, Mapping))
    items_count = _int(data.get("items_count"))
    return LmsModule(
        external_id=module_id,
        course_external_id=course_external_id,
        name=_str(data.get("name")) or "",
        position=_int(data.get("position")),
        unlock_at=parse_datetime(data.get("unlock_at")),
        state=_str(data.get("state")),
        items_count=items_count if items_count is not None else len(mapped_items),
        items=mapped_items,
        raw=_raw(data),
    )


def map_todo_item(data: Mapping[str, Any]) -> LmsTodoItem:
    """/users/self/todo 항목. 과제는 'assignment', 퀴즈는 'quiz' 키에 들어 있다."""
    course_id = to_id(data.get("course_id"))
    assignment_data = data.get("assignment")
    assignment = (
        map_assignment(assignment_data, course_id) if isinstance(assignment_data, Mapping) else None
    )
    quiz = data.get("quiz") if isinstance(data.get("quiz"), Mapping) else None
    if assignment is not None:
        title, due_at = assignment.title, assignment.due_at
    elif quiz is not None:
        title, due_at = _str(quiz.get("title")) or "", parse_datetime(quiz.get("due_at"))
    else:
        title, due_at = "", None
    html_url = _str(data.get("html_url")) or (assignment.html_url if assignment else None)
    raw_kind = _str(data.get("type"))
    return LmsTodoItem(
        kind=_TODO_KINDS.get(raw_kind or "", TodoKind.OTHER),
        title=title,
        course_external_id=course_id or (assignment.course_external_id if assignment else None),
        course_name=_str(data.get("context_name")),
        due_at=due_at,
        html_url=html_url,
        assignment=assignment,
        raw_kind=raw_kind,
        raw=_raw(data),
    )


# --- 11/19 달력 일정·공지 (Canvas 공식 REST API 문서의 필드 이름. eClass 실측 전) ---------------------


_COURSE_CONTEXT = re.compile(r"course_(\d+)")


def course_id_from_context(context_code: Any) -> str | None:
    """Canvas context_code("course_123") → "123".

    과목이 아닌 문맥(user_, group_)과 분반 문맥(course_section_456)은 None. 분반 id를 과목 id로 읽으면
    동기화가 과목을 못 찾아 일정을 조용히 버리므로, 'course_' 뒤가 숫자 id일 때만 과목으로 본다.
    """
    text = _str(context_code)
    if text is None:
        return None
    match = _COURSE_CONTEXT.fullmatch(text.strip())
    return match.group(1) if match else None


def course_id_from_event(data: Mapping[str, Any]) -> str | None:
    """CalendarEvent의 과목 id. effective_context_code → context_code → all_context_codes 순으로 첫 과목 문맥.

    Canvas 공식 문서: 분반별로 날짜를 달리 넣은 일정은 학생에게 분반의 자식 일정으로 오고, context_code는
    분반("course_section_456"), effective_context_code는 그 과목("course_123")이다. 여러 문맥이면 쉼표로 잇는다.
    """
    for key in ("effective_context_code", "context_code", "all_context_codes"):
        raw = _str(data.get(key))
        for part in (raw or "").split(","):
            course_id = course_id_from_context(part)
            if course_id is not None:
                return course_id
    return None


def map_calendar_event(data: Mapping[str, Any]) -> LmsCalendarEvent:
    """CalendarEvent 객체 → LmsCalendarEvent. 설명(description)·장소는 쓰지 않는다(저장하지 않음)."""
    return LmsCalendarEvent(
        external_id=to_id(data.get("id")) or "",
        course_external_id=course_id_from_event(data),
        title=_str(data.get("title")) or "",
        start_at=parse_datetime(data.get("start_at")),
        end_at=parse_datetime(data.get("end_at")),
        all_day=_bool(data.get("all_day")),
        html_url=_str(data.get("html_url")),
        raw=_raw(data),
    )


def map_announcement(data: Mapping[str, Any]) -> LmsAnnouncement:
    """DiscussionTopic(공지) 객체 → LmsAnnouncement. 본문(message)은 담지 않는다."""
    return LmsAnnouncement(
        external_id=to_id(data.get("id")) or "",
        course_external_id=course_id_from_context(data.get("context_code")),
        title=_str(data.get("title")) or "",
        posted_at=parse_datetime(data.get("posted_at")) or parse_datetime(data.get("delayed_post_at")),
        html_url=_str(data.get("html_url")),
        raw=_raw(data),
    )
