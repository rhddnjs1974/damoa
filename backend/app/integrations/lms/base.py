"""LMS 어댑터 인터페이스와 LMS 중립 DTO (우리가 정의한 경계).

- 도메인 코드(app/domain)는 이 파일의 `LmsAdapter`·DTO만 보고 일한다.
  Canvas인지 Moodle인지는 몰라도 된다.
- 이 파일은 httpx·DB·ORM을 import하지 않는다(순수 파이썬).
- DTO 필드 이름은 LMS 중립. LMS 원본 값이 필요하면 `raw_*` 필드나 `raw`(디버깅용)를 본다.
- 시각은 모두 UTC timezone-aware `datetime`(없으면 None).
"""

from __future__ import annotations

import enum
import re
from abc import ABC, abstractmethod
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, ClassVar

# ---------------------------------------------------------------------------
# 열거형
# ---------------------------------------------------------------------------


class LmsProvider(enum.StrEnum):
    """지원(예정) LMS 종류. 값은 DB의 lms_connections.provider / source와 같다."""

    CANVAS = "canvas"
    MOODLE = "moodle"


class LmsCapability(enum.StrEnum):
    """어댑터가 실제로 가져올 수 있는 기능. 도메인은 호출 전에 `adapter.supports(...)`로 확인한다."""

    CURRENT_USER = "current_user"  # 로그인한 사용자 정보
    COURSES = "courses"  # 수강 과목 목록
    TERMS = "terms"  # 과목에 학기 정보가 붙어 옴
    ASSIGNMENTS = "assignments"  # 과목별 과제
    SUBMISSIONS = "submissions"  # 과제에 내 제출물 상태가 붙어 옴
    SUBMISSION_ATTACHMENTS = "submission_attachments"  # 내가 낸 제출 파일 다운로드
    MODULES = "modules"  # 주차/모듈 구조
    TODO = "todo"  # 마감 임박 할 일
    COURSE_FILES = "course_files"  # 교수가 올린 강의자료 파일 목록 (Canvas@중앙대: 학생 권한 401 → 미지원)
    # 11/19 홈 달력. eClass가 학생 토큰에 주는지는 아직 실측 전(docs/lms-adapter.md 8절)
    CALENDAR = "calendar"  # 과목 달력 일정(제목·시각·링크)
    ANNOUNCEMENTS = "announcements"  # 과목 공지(제목·올린 시각·링크, 본문은 쓰지 않음)
    # 12/6 주차 항목 외부 도구(중앙대 LearningX) 안의 강의 자료 원본. 학교 라이선스 확인 뒤 최재원 결정
    LECTURE_MATERIALS = "lecture_materials"


class SubmissionState(enum.StrEnum):
    """제출 상태(정규화). DB submissions.state 값과 같다."""

    UNSUBMITTED = "UNSUBMITTED"
    SUBMITTED = "SUBMITTED"
    GRADED = "GRADED"
    PENDING_REVIEW = "PENDING_REVIEW"
    OTHER = "OTHER"


class ModuleItemKind(enum.StrEnum):
    """모듈(주차) 항목 종류(정규화). DB module_items.kind 값과 같다."""

    FILE = "FILE"
    PAGE = "PAGE"
    ASSIGNMENT = "ASSIGNMENT"
    QUIZ = "QUIZ"
    DISCUSSION = "DISCUSSION"
    EXTERNAL_TOOL = "EXTERNAL_TOOL"  # LTI 도구. 중앙대는 대부분 LearningX 강의 영상/자료
    EXTERNAL_URL = "EXTERNAL_URL"
    SUBHEADER = "SUBHEADER"
    OTHER = "OTHER"


class TodoKind(enum.StrEnum):
    """할 일 종류(정규화)."""

    SUBMIT = "SUBMIT"  # 내가 제출해야 함
    GRADE = "GRADE"  # 내가 채점해야 함(조교·교수)
    OTHER = "OTHER"


# ---------------------------------------------------------------------------
# DTO (읽기 전용 값 객체)
#
# raw: LMS 원본 JSON(디버깅용). 다운로드 URL·개인정보가 들어 있을 수 있으므로
#      DB나 로그에 그대로 저장하지 말 것. 비교·해시에서는 제외된다.
# ---------------------------------------------------------------------------


def _raw_field() -> Any:
    return field(default=None, compare=False, hash=False, repr=False)


@dataclass(frozen=True)
class LmsUser:
    external_id: str
    name: str
    short_name: str | None = None
    raw: Mapping[str, Any] | None = _raw_field()


@dataclass(frozen=True)
class LmsTerm:
    """학기. name은 원문 그대로("2025년 2학기"). 연도·학기 파싱은 domain/normalize가 한다."""

    external_id: str | None
    name: str | None
    start_at: datetime | None = None
    end_at: datetime | None = None
    is_default: bool = False  # LMS의 '기본 학기'(학기 미지정 과목 묶음)로 보이는 경우
    raw: Mapping[str, Any] | None = _raw_field()


@dataclass(frozen=True)
class LmsCourse:
    external_id: str
    name: str  # 원래 과목명(사용자 별명이 아님). 접근 제한 과목은 비어 있을 수 있음
    course_code: str | None = None
    term: LmsTerm | None = None  # 학기 정보가 없으면 None
    start_at: datetime | None = None
    end_at: datetime | None = None
    state: str | None = None  # LMS 원본 상태값(Canvas workflow_state: available/completed 등)
    enrollment_types: tuple[str, ...] = ()  # 내 역할(예: "student", "ta")
    access_restricted: bool = False  # 기간 만료 등으로 상세 정보가 숨겨진 과목
    html_url: str | None = None  # LMS 화면 주소(사용자가 클릭해서 여는 용도)
    raw: Mapping[str, Any] | None = _raw_field()


@dataclass(frozen=True)
class LmsAttachment:
    """제출물 첨부 파일 메타데이터.

    주의: download_url은 서명(verifier)이 붙은 **짧게 유효한 URL**이다.
    DB에 저장하지 말고(files 테이블에도 저장 금지), 필요할 때 다시 받아서 바로 쓴다.
    """

    external_id: str
    filename: str
    content_type: str | None = None
    size_bytes: int | None = None
    download_url: str | None = None  # 단기 유효. 저장 금지
    created_at: datetime | None = None
    updated_at: datetime | None = None
    raw: Mapping[str, Any] | None = _raw_field()


@dataclass(frozen=True)
class LmsSubmission:
    """과제에 대한 '내' 제출물."""

    external_id: str | None
    assignment_external_id: str
    state: SubmissionState
    raw_state: str | None = None  # LMS 원본 상태값(디버깅·통계용)
    submitted_at: datetime | None = None
    graded_at: datetime | None = None
    score: float | None = None
    grade: str | None = None
    late: bool = False
    missing: bool = False
    excused: bool = False
    attempt: int | None = None
    submission_type: str | None = None  # LMS 원본 값(예: online_upload)
    attachments: tuple[LmsAttachment, ...] = ()
    raw: Mapping[str, Any] | None = _raw_field()


@dataclass(frozen=True)
class LmsAssignment:
    external_id: str
    course_external_id: str | None
    title: str
    description: str | None = None  # HTML일 수 있음
    due_at: datetime | None = None
    unlock_at: datetime | None = None
    lock_at: datetime | None = None
    points_possible: float | None = None
    submission_types: tuple[str, ...] = ()  # LMS 원본 값 목록(예: online_upload, none)
    html_url: str | None = None
    published: bool | None = None
    submission: LmsSubmission | None = None  # 응답에 제출물 정보가 없으면 None
    raw: Mapping[str, Any] | None = _raw_field()


@dataclass(frozen=True)
class LmsModuleItem:
    external_id: str
    module_external_id: str
    title: str
    kind: ModuleItemKind
    raw_type: str | None = None  # LMS 원본 종류(Canvas type: ExternalTool 등)
    position: int | None = None
    indent: int = 0
    html_url: str | None = None  # LMS 화면 주소
    external_url: str | None = None  # 외부 도구/링크 주소(LearningX 등)
    content_external_id: str | None = None  # 항목이 가리키는 과제·파일 등의 id
    week_no: int | None = None  # LMS가 주차를 직접 알려 줄 때만(없으면 도메인이 제목에서 추출)
    raw: Mapping[str, Any] | None = _raw_field()


@dataclass(frozen=True)
class LmsModule:
    """주차/모듈.

    week_no: LMS가 주차 번호를 직접 주는 경우의 힌트(예: Moodle 주별 형식 과목의 섹션 번호 —
    섹션 이름이 "9월 1일 - 9월 7일"처럼 날짜라 이름으로는 주차를 알 수 없다). Canvas는 주지 않으므로 None.
    None이면 domain/normalize가 name·항목 제목("3주차", "week3")에서 주차를 추출한다.
    """

    external_id: str
    course_external_id: str
    name: str
    position: int | None = None
    unlock_at: datetime | None = None
    state: str | None = None  # LMS 원본 진행 상태(Canvas: locked/unlocked/started/completed)
    items_count: int | None = None
    items: tuple[LmsModuleItem, ...] = ()
    week_no: int | None = None  # LMS가 준 주차 번호(위 설명). 모르면 None
    raw: Mapping[str, Any] | None = _raw_field()


@dataclass(frozen=True)
class LmsTodoItem:
    kind: TodoKind
    title: str
    course_external_id: str | None = None
    course_name: str | None = None
    due_at: datetime | None = None
    html_url: str | None = None
    assignment: LmsAssignment | None = None
    raw_kind: str | None = None
    raw: Mapping[str, Any] | None = _raw_field()


@dataclass(frozen=True)
class LmsCalendarEvent:
    """과목 달력 일정(11/19). 홈 달력에 제목·시각·링크만 쓴다.

    all_day이면 start_at은 그날 0시(LMS가 준 시각 그대로), end_at은 같거나 마지막 날 0시.
    """

    external_id: str
    course_external_id: str | None  # LMS가 준 과목(Canvas context_code "course_123" → "123"). 과목이 아니면 None
    title: str
    start_at: datetime | None = None
    end_at: datetime | None = None
    all_day: bool = False
    html_url: str | None = None
    raw: Mapping[str, Any] | None = _raw_field()


@dataclass(frozen=True)
class LmsAnnouncement:
    """과목 공지(11/19). 본문(message)은 DTO에 담지 않는다(저장하지 않으므로)."""

    external_id: str
    course_external_id: str | None
    title: str
    posted_at: datetime | None = None
    html_url: str | None = None
    raw: Mapping[str, Any] | None = _raw_field()


def unique_terms(courses: Iterable[LmsCourse]) -> list[LmsTerm]:
    """과목 목록에서 학기를 중복 없이 뽑는다(처음 나온 순서 유지, 학기 없는 과목은 제외)."""
    seen: set[str | None] = set()
    terms: list[LmsTerm] = []
    for course in courses:
        term = course.term
        if term is None:
            continue
        key = term.external_id if term.external_id is not None else f"name:{term.name}"
        if key in seen:
            continue
        seen.add(key)
        terms.append(term)
    return terms


# ---------------------------------------------------------------------------
# 에러 계층
#
# 메시지에 토큰·쿠키·서명 URL(query string)을 절대 넣지 않는다.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LectureMaterial:
    """강의 자료 항목 하나(값만, 비밀 없음). 12/6 eClass(LearningX) 강의 자료 받기(canvas/learningx.py)."""

    item_id: str
    course_id: str
    title: str
    week_no: int | None
    content_type: str  # pdf, file, mp4, ...
    content_id: str | None
    file_name: str | None
    published: bool
    updated_at: str | None
    # 12/8 영상 출석: 학교가 정한 기간(ISO 문자열 그대로)과 영상 길이(초). 출석 상태는 attendance_statuses로 따로 받는다
    due_at: str | None = None
    late_at: str | None = None
    unlock_at: str | None = None
    lock_at: str | None = None
    duration: float | None = None
    use_attendance: bool | None = None

    @property
    def downloadable(self) -> bool:
        return self.content_type in DOWNLOADABLE_MATERIALS and bool(self.content_id) and self.published


DOWNLOADABLE_MATERIALS = frozenset({"pdf", "file"})  # 12/6 최재원 결정: PDF와 파일만(영상은 받지 않음)


def lecture_tool_url(external_url: str | None) -> bool:
    """주차 항목의 외부 도구 주소가 LearningX 강의 항목인지(…/learningx/lti/…/items/view/{번호})."""
    return bool(external_url) and re.search(r"/learningx/lti/[^?#]*/items/view/\d+", external_url or "") is not None


def lecture_item_id(external_url: str | None) -> str | None:
    m = re.search(r"/items/view/(\d+)", external_url or "")
    return m.group(1) if m else None


class LmsError(Exception):
    """LMS 연동 오류의 최상위. status_code·path는 있으면 채운다(path에는 query string 없음)."""

    def __init__(self, message: str, *, status_code: int | None = None, path: str | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.path = path


class LmsAuthError(LmsError):
    """인증 실패: 토큰/쿠키가 없거나, 틀렸거나, 만료됨. → 다시 연결(재로그인)해야 함."""


class LmsPermissionError(LmsError):
    """인증은 됐지만 권한이 없음(예: 학생이 강의자료 파일 목록 조회 → 401)."""


class LmsNotSupportedError(LmsError):
    """이 어댑터(또는 이 LMS)가 지원하지 않는 기능."""


class LmsRateLimitError(LmsError):
    """요청 한도 초과. 잠시 후 다시 시도."""


class LmsTimeoutError(LmsError):
    """LMS 서버가 제한 시간 안에 응답하지 않음."""


# ---------------------------------------------------------------------------
# 어댑터 인터페이스
# ---------------------------------------------------------------------------


class LmsAdapter(ABC):
    """모든 LMS 어댑터가 구현하는 인터페이스.

    - 동기 방식. 한 어댑터 객체 = 한 사용자의 한 LMS 연결.
    - 지원하지 않는 기능은 빈 목록을 돌려주지 말고 `LmsNotSupportedError`를 던진다(있는 척 금지).
    - `with get_adapter(...) as adapter:` 처럼 쓰면 끝날 때 연결을 닫는다.
    """

    provider: ClassVar[LmsProvider]
    capabilities: ClassVar[frozenset[LmsCapability]] = frozenset()

    def supports(self, capability: LmsCapability) -> bool:
        return capability in self.capabilities

    def require(self, capability: LmsCapability) -> None:
        """지원하지 않으면 LmsNotSupportedError."""
        if not self.supports(capability):
            raise LmsNotSupportedError(f"{self.provider} 어댑터는 {capability} 기능을 지원하지 않습니다")

    @abstractmethod
    def get_current_user(self) -> LmsUser:
        """연결된 계정의 사용자 정보. 연결 확인용으로도 쓴다."""

    @abstractmethod
    def list_courses(self) -> list[LmsCourse]:
        """수강 과목 전체(지난 학기 포함). 각 과목에 학기(term)가 붙어 있다."""

    @abstractmethod
    def list_assignments(self, course_external_id: str) -> list[LmsAssignment]:
        """과목의 과제 목록. 각 과제에 내 제출물(submission)이 붙어 있다."""

    @abstractmethod
    def list_modules(self, course_external_id: str) -> list[LmsModule]:
        """과목의 주차/모듈 구조(항목 포함)."""

    @abstractmethod
    def list_todo(self) -> list[LmsTodoItem]:
        """마감 임박 할 일 목록."""

    @abstractmethod
    def download_attachment(self, attachment: LmsAttachment) -> bytes:
        """제출물 첨부 파일 내용을 내려받는다(download_url은 단기 유효)."""

    def list_course_files(self, course_external_id: str) -> list[LmsAttachment]:
        """교수가 올린 강의자료 파일 목록. 기본은 미지원."""
        raise LmsNotSupportedError(f"{self.provider} 어댑터는 강의자료 파일 목록을 지원하지 않습니다")

    def list_calendar_events(
        self, course_external_ids: Sequence[str], start: datetime, end: datetime
    ) -> list[LmsCalendarEvent]:
        """과목들의 달력 일정 중 [start, end) 기간에 걸친 것. 기본은 미지원(capability CALENDAR)."""
        raise LmsNotSupportedError(f"{self.provider} 어댑터는 달력 일정을 지원하지 않습니다")

    def list_announcements(
        self, course_external_ids: Sequence[str], start: datetime, end: datetime
    ) -> list[LmsAnnouncement]:
        """과목들의 공지 중 [start, end) 기간에 올린 것. 기본은 미지원(capability ANNOUNCEMENTS)."""
        raise LmsNotSupportedError(f"{self.provider} 어댑터는 공지 목록을 지원하지 않습니다")

    def open_lecture_materials(self, course_external_id: str, tool_id: str, tool_url: str) -> Any:
        """주차 항목의 외부 도구(도구 id·주소)로 강의 자료 접속을 연다(capability LECTURE_MATERIALS). 기본은 미지원.

        돌려주는 객체: list_materials(과목 id), download(항목, max_bytes) → (내용, 파일 이름), close().
        """
        raise LmsNotSupportedError(f"{self.provider} 어댑터는 강의 자료 받기를 지원하지 않습니다")

    def close(self) -> None:
        """네트워크 연결 등 자원 정리. 기본은 할 일 없음."""

    def __enter__(self) -> LmsAdapter:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()
