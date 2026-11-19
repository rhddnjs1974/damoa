"""LMS 동기화 서비스(app/domain/services/lms_sync.py) 테스트.

- FakeAdapter: LmsAdapter 인터페이스를 그대로 구현한 가짜(합성 데이터, 네트워크 없음).
- 마지막 두 테스트는 실제 CanvasAdapter + 가짜 Canvas 서버(tests/integrations/canvas_fake.py)로
  "어댑터 → 동기화 → 공통 모델"이 끝까지 맞물리는지 확인한다.
"""

from __future__ import annotations

import ast
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, ClassVar

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.db import Base
from app.domain.models import (
    Assignment,
    ConnectionStatus,
    Course,
    CourseModule,
    File,
    FileOrigin,
    LmsConnection,
    ModuleItem,
    ModuleItemKind,
    Season,
    Source,
    Submission,
    SubmissionFile,
    SubmissionState,
    SyncRun,
    SyncStatus,
    Term,
    User,
)
from app.domain.models import LmsProvider as DbLmsProvider
from app.domain.services import lms_sync
from app.domain.services.lms_sync import AUTH_FAILED_MESSAGE, sync
from app.integrations.lms.base import (
    LmsAdapter,
    LmsAssignment,
    LmsAttachment,
    LmsAuthError,
    LmsCapability,
    LmsCourse,
    LmsError,
    LmsModule,
    LmsModuleItem,
    LmsNotSupportedError,
    LmsPermissionError,
    LmsProvider,
    LmsRateLimitError,
    LmsSubmission,
    LmsTerm,
    LmsTodoItem,
    LmsUser,
)
from app.integrations.lms.base import ModuleItemKind as DtoItemKind
from app.integrations.lms.base import SubmissionState as DtoState

BASE = "https://lms.test"


def ts(*args: int) -> datetime:
    return datetime(*args, tzinfo=UTC)


# ---------------------------------------------------------------------------
# 가짜 어댑터와 합성 데이터
# ---------------------------------------------------------------------------

T_2021_1 = LmsTerm("11", "2021년 1학기", start_at=ts(2021, 3, 1), end_at=ts(2021, 6, 30))
T_2025_2 = LmsTerm("30", "2025년 2학기")
T_2026_SUMMER = LmsTerm("32", "2026년 하계계절학기")
T_DEFAULT = LmsTerm("1", "Default Term", is_default=True)

ALL_CAPABILITIES = frozenset(
    {
        LmsCapability.CURRENT_USER,
        LmsCapability.COURSES,
        LmsCapability.TERMS,
        LmsCapability.ASSIGNMENTS,
        LmsCapability.SUBMISSIONS,
        LmsCapability.MODULES,
        LmsCapability.TODO,
    }
)


def make_dataset(*, a1001_title: str = "프로그래밍 과제 1") -> tuple[list[LmsCourse], dict[str, Any], dict[str, Any]]:
    """학기 4개(기본 학기 포함) + 학기 없는 과목 + 접근 제한 과목, 과목 6개."""
    courses = [
        LmsCourse("101", "프로그래밍기초 03분반", course_code="CS101-03", term=T_2021_1, state="completed",
                  start_at=ts(2021, 3, 1), html_url=f"{BASE}/courses/101"),
        LmsCourse("202", "이산수학 01분반", course_code="MATH202-01", term=T_2025_2, state="completed"),
        LmsCourse("303", "여름 특강", term=T_2026_SUMMER, state="completed"),
        LmsCourse("404", "2026-2학기 테스트 생활관 오리엔테이션", term=T_DEFAULT, state="available"),
        LmsCourse("505", "학기없음 과목", term=None, state="available"),
        LmsCourse("606", "", term=None, access_restricted=True),
    ]
    two_files = (
        LmsAttachment("9001", "보고서.pdf", content_type="application/pdf", size_bytes=1234,
                      download_url=f"{BASE}/files/9001/download?download_frd=1&verifier=FAKE"),
        LmsAttachment("9002", "소스.zip", content_type="application/zip", size_bytes=2048,
                      download_url=f"{BASE}/files/9002/download?download_frd=1&verifier=FAKE"),
    )
    assignments: dict[str, Any] = {
        "101": [
            LmsAssignment(
                "1001", "101", a1001_title, due_at=ts(2021, 4, 1, 14, 59), points_possible=10,
                submission_types=("online_upload",), html_url=f"{BASE}/courses/101/assignments/1001",
                submission=LmsSubmission("7001", "1001", DtoState.SUBMITTED, raw_state="submitted",
                                         submitted_at=ts(2021, 3, 31, 12), attachments=two_files),
            )
        ],
        "202": [
            LmsAssignment(
                "2001", "202", "이산 과제 (미제출)", due_at=ts(2025, 10, 1),
                submission=LmsSubmission("7101", "2001", DtoState.UNSUBMITTED, raw_state="unsubmitted",
                                         missing=True),
            ),
            LmsAssignment(
                "2002", "202", "이산 과제 (채점)", points_possible=100,
                submission=LmsSubmission("7102", "2002", DtoState.GRADED, raw_state="graded",
                                         submitted_at=ts(2025, 9, 1), graded_at=ts(2025, 9, 5),
                                         score=95.0, grade="95", late=True),
            ),
            LmsAssignment("2003", "202", "출석 (제출 없음)", submission_types=("none",)),
        ],
    }
    modules: dict[str, Any] = {
        "101": [
            LmsModule(
                "801", "101", "lecture notes", position=1,
                items=(
                    LmsModuleItem("9101", "801", "week1", DtoItemKind.EXTERNAL_TOOL, raw_type="ExternalTool",
                                  position=1, external_url=f"{BASE}/learningx/lti/view/1?verifier=FAKE"),
                    LmsModuleItem("9102", "801", "week2", DtoItemKind.EXTERNAL_TOOL, position=2,
                                  external_url=f"{BASE}/learningx/lti/view/2"),
                    LmsModuleItem("9103", "801", "week3", DtoItemKind.EXTERNAL_TOOL, position=3),
                    LmsModuleItem("9104", "801", "강의계획서.pdf", DtoItemKind.FILE, position=4,
                                  content_external_id="9500"),
                ),
            )
        ],
        "202": LmsPermissionError("Canvas 권한 없음(401)", status_code=401, path="/api/v1/courses/202/modules"),
        "303": [
            LmsModule("803", "303", "3주차", position=1,
                      items=(LmsModuleItem("9301", "803", "강의자료", DtoItemKind.PAGE, position=1),)),
        ],
    }
    return courses, assignments, modules


class FakeAdapter(LmsAdapter):
    provider: ClassVar[LmsProvider] = LmsProvider.CANVAS
    capabilities: ClassVar[frozenset[LmsCapability]] = ALL_CAPABILITIES

    def __init__(
        self,
        courses: list[LmsCourse] | Exception,
        assignments: dict[str, Any] | None = None,
        modules: dict[str, Any] | None = None,
        *,
        user: LmsUser | Exception | None = None,
    ) -> None:
        self.courses = courses
        self.assignments = assignments or {}
        self.modules = modules or {}
        self.user = user if user is not None else LmsUser("9001", "합성 사용자")
        self.calls: list[tuple[str, str | None]] = []

    @staticmethod
    def _give(value: Any) -> Any:
        if isinstance(value, Exception):
            raise value
        return list(value) if isinstance(value, list) else value

    def get_current_user(self) -> LmsUser:
        self.calls.append(("user", None))
        return self._give(self.user)

    def list_courses(self) -> list[LmsCourse]:
        self.calls.append(("courses", None))
        return self._give(self.courses)

    def list_assignments(self, course_external_id: str) -> list[LmsAssignment]:
        self.calls.append(("assignments", course_external_id))
        return self._give(self.assignments.get(course_external_id, []))

    def list_modules(self, course_external_id: str) -> list[LmsModule]:
        self.calls.append(("modules", course_external_id))
        return self._give(self.modules.get(course_external_id, []))

    def list_todo(self) -> list[LmsTodoItem]:
        return []

    def download_attachment(self, attachment: LmsAttachment) -> bytes:
        raise AssertionError("동기화는 첨부 파일을 내려받지 않아야 한다")


def make_adapter(**overrides: Any) -> FakeAdapter:
    courses, assignments, modules = make_dataset(**overrides)
    return FakeAdapter(courses, assignments, modules)


@pytest.fixture
def owner(session: Session) -> tuple[User, LmsConnection]:
    user = User(display_name="테스트학생")
    session.add(user)
    session.flush()
    connection = LmsConnection(user_id=user.id, provider=DbLmsProvider.CANVAS, base_url=BASE)
    session.add(connection)
    session.commit()
    return user, connection


def count(session: Session, model: Any) -> int:
    return session.scalar(sa.select(sa.func.count()).select_from(model)) or 0


def table_counts(session: Session) -> dict[str, int]:
    return {t.name: session.scalar(sa.select(sa.func.count()).select_from(t)) or 0 for t in Base.metadata.sorted_tables}


def all_db_text(session: Session) -> str:
    """DB 전체 행을 문자열로(비밀값·URL이 새지 않았는지 검사용)."""
    return "\n".join(
        repr(tuple(row)) for t in Base.metadata.sorted_tables for row in session.execute(sa.select(t))
    )


def by_external(session: Session, model: Any, external_id: str) -> Any:
    return session.scalars(sa.select(model).where(model.external_id == external_id)).one()


# ---------------------------------------------------------------------------
# 기본 동기화
# ---------------------------------------------------------------------------


def test_sync_counts_status_and_errors(session: Session, owner: tuple[User, LmsConnection]) -> None:
    user, connection = owner
    adapter = make_adapter()

    run = sync(session, user, connection, adapter)

    assert run.status == SyncStatus.PARTIAL  # 202의 주차가 권한 오류
    assert (run.term_count, run.course_count) == (4, 6)
    assert (run.assignment_count, run.submission_count, run.file_count, run.module_count) == (4, 3, 2, 2)
    assert run.details["module_item_count"] == 5
    assert run.started_at <= run.finished_at
    assert run.errors == [
        {
            "stage": "modules",
            "error": "LmsPermissionError",
            "course_external_id": "202",
            "status_code": 401,
            "path": "/api/v1/courses/202/modules",
            "message": "Canvas 권한 없음(401)",
        }
    ]
    # DB에 실제로 들어간 행 수와 기록한 개수가 같다
    assert count(session, Term) == 4
    assert count(session, Course) == 6
    assert count(session, Assignment) == 4
    assert count(session, Submission) == 3
    assert count(session, File) == 2
    assert count(session, SubmissionFile) == 2
    assert count(session, CourseModule) == 2
    assert count(session, ModuleItem) == 5

    # 과목별 details(M1 과목별 비교용). 못 가져온 단계는 None, 접근 제한 과목은 표시
    details = {c["external_id"]: c for c in run.details["courses"]}
    assert list(details) == ["101", "202", "303", "404", "505", "606"]
    assert details["101"]["assignment_count"] == 1 and details["101"]["module_item_count"] == 4
    assert details["202"]["assignment_count"] == 3 and details["202"]["module_count"] is None
    assert details["606"]["access_restricted"] is True and details["606"]["assignment_count"] is None
    assert run.details["created"]["courses"] == 6

    # 접근 제한 과목은 상세 요청을 하지 않는다
    assert ("assignments", "606") not in adapter.calls and ("modules", "606") not in adapter.calls

    # 연동 상태
    assert connection.external_user_id == "9001"
    assert connection.status == ConnectionStatus.ACTIVE
    assert connection.last_synced_at == run.finished_at
    assert "1건" in (connection.last_error or "")

    # 다시 읽어도 같은 값(commit됨)
    session.expire_all()
    stored = session.get(SyncRun, run.id)
    assert stored is not None and stored.status == SyncStatus.PARTIAL and stored.course_count == 6


def test_terms_are_normalized(session: Session, owner: tuple[User, LmsConnection]) -> None:
    user, connection = owner
    sync(session, user, connection, make_adapter())

    terms = session.scalars(sa.select(Term).order_by(Term.sort_key)).all()
    assert [(t.name, t.year, t.season, t.sort_key) for t in terms] == [
        ("2021년 1학기", 2021, Season.SPRING, 20211),
        ("2025년 2학기", 2025, Season.FALL, 20253),
        ("2026년 하계계절학기", 2026, Season.SUMMER, 20262),
        ("Default Term", None, Season.OTHER, 99_999),  # 기본 학기는 맨 뒤
    ]
    assert all(t.source == Source.CANVAS and t.user_id == user.id for t in terms)
    assert terms[0].start_at == ts(2021, 3, 1)

    c101 = by_external(session, Course, "101")
    assert c101.term_id == terms[0].id
    assert (c101.name, c101.section, c101.course_code, c101.lms_state) == (
        "프로그래밍기초 03분반", "03분반", "CS101-03", "completed"
    )
    assert c101.connection_id == connection.id and c101.is_credit is None
    assert by_external(session, Course, "202").section == "01분반"
    assert by_external(session, Course, "404").term_id == terms[3].id
    assert by_external(session, Course, "505").term_id is None
    restricted = by_external(session, Course, "606")
    assert restricted.name == "과목 606" and restricted.term_id is None  # 이름이 비어 와서 대체 이름


def test_assignments_submissions_and_file_metadata(session: Session, owner: tuple[User, LmsConnection]) -> None:
    user, connection = owner
    sync(session, user, connection, make_adapter())

    a1001 = by_external(session, Assignment, "1001")
    assert a1001.title == "프로그래밍 과제 1"
    assert a1001.due_at == ts(2021, 4, 1, 14, 59)
    assert a1001.submission_types == ["online_upload"]

    sub = session.scalars(sa.select(Submission).where(Submission.assignment_id == a1001.id)).one()
    assert (sub.state, sub.external_id, sub.user_id) == (SubmissionState.SUBMITTED, "7001", user.id)
    files = session.scalars(
        sa.select(File).join(SubmissionFile, SubmissionFile.file_id == File.id)
        .where(SubmissionFile.submission_id == sub.id).order_by(File.external_id)
    ).all()
    assert [(f.external_id, f.filename, f.content_type, f.size_bytes) for f in files] == [
        ("9001", "보고서.pdf", "application/pdf", 1234),
        ("9002", "소스.zip", "application/zip", 2048),
    ]
    c101 = by_external(session, Course, "101")
    for f in files:
        assert f.origin == FileOrigin.LMS_SUBMISSION and f.source == Source.CANVAS
        assert f.storage_key is None and f.sha256 is None  # 다운로드하지 않음
        assert f.course_id == c101.id and f.term_id == c101.term_id

    unsubmitted = session.scalars(
        sa.select(Submission).join(Assignment).where(Assignment.external_id == "2001")
    ).one()
    assert unsubmitted.state == SubmissionState.UNSUBMITTED
    assert unsubmitted.missing is True and unsubmitted.submitted_at is None

    graded = session.scalars(sa.select(Submission).join(Assignment).where(Assignment.external_id == "2002")).one()
    assert (graded.state, graded.score, graded.grade, graded.late) == (SubmissionState.GRADED, 95.0, "95", True)
    assert graded.graded_at == ts(2025, 9, 5)

    no_sub = by_external(session, Assignment, "2003")
    assert count(session, Submission) == 3 and no_sub.submission_types == ["none"]

    # 다운로드 URL·서명은 어디에도 저장되지 않는다
    text = all_db_text(session)
    assert "verifier" not in text and "/download" not in text


def test_modules_and_week_numbers(session: Session, owner: tuple[User, LmsConnection]) -> None:
    user, connection = owner
    sync(session, user, connection, make_adapter())

    module = by_external(session, CourseModule, "801")
    assert (module.name, module.week_no) == ("lecture notes", None)
    items = session.scalars(sa.select(ModuleItem).where(ModuleItem.module_id == module.id).order_by(ModuleItem.position)).all()
    assert [(i.title, i.week_no, i.kind) for i in items] == [
        ("week1", 1, ModuleItemKind.EXTERNAL_TOOL),
        ("week2", 2, ModuleItemKind.EXTERNAL_TOOL),
        ("week3", 3, ModuleItemKind.EXTERNAL_TOOL),
        ("강의계획서.pdf", None, ModuleItemKind.FILE),
    ]
    assert items[0].external_url == f"{BASE}/learningx/lti/view/1"  # 서명 query는 버림
    assert items[1].external_url == f"{BASE}/learningx/lti/view/2"
    assert items[3].content_external_id == "9500"

    # 제목에 주차가 없으면 모듈의 주차를 물려받는다("3주차" 모듈 안의 "강의자료")
    summer_item = by_external(session, ModuleItem, "9301")
    assert by_external(session, CourseModule, "803").week_no == 3 and summer_item.week_no == 3


# ---------------------------------------------------------------------------
# 멱등성: 두 번 돌려도 중복 없음, 바뀐 값만 갱신
# ---------------------------------------------------------------------------


def test_second_sync_is_idempotent_and_updates_changed_values(
    session: Session, owner: tuple[User, LmsConnection]
) -> None:
    user, connection = owner
    run1 = sync(session, user, connection, make_adapter())
    before = table_counts(session)
    ids_before = {c.external_id: c.id for c in session.scalars(sa.select(Course))}
    term_updated_before = by_external(session, Term, "11").updated_at

    # 사용자가 첨부 파일 하나를 다른 과목으로 옮겨 둔 상태(동기화가 덮어쓰면 안 됨)
    moved = by_external(session, File, "9002")
    other_course = by_external(session, Course, "202")
    moved.course_id = other_course.id
    session.commit()

    run2 = sync(session, user, connection, make_adapter(a1001_title="프로그래밍 과제 1 (수정됨)"))

    after = table_counts(session)
    assert after.pop("sync_runs") == before.pop("sync_runs") + 1
    assert after == before  # 다른 테이블은 행 수가 그대로
    assert run2.details["created"] == {}  # 새로 만든 행 없음
    assert (run2.course_count, run2.assignment_count, run2.submission_count, run2.file_count) == (
        run1.course_count, run1.assignment_count, run1.submission_count, run1.file_count
    )
    assert {c.external_id: c.id for c in session.scalars(sa.select(Course))} == ids_before

    session.expire_all()
    assert by_external(session, Assignment, "1001").title == "프로그래밍 과제 1 (수정됨)"
    assert by_external(session, Term, "11").updated_at == term_updated_before  # 안 바뀐 행은 UPDATE 없음
    assert by_external(session, File, "9002").course_id == other_course.id  # 사용자 분류 유지
    assert count(session, SubmissionFile) == 2


def test_course_that_becomes_access_restricted_keeps_known_info(
    session: Session, owner: tuple[User, LmsConnection]
) -> None:
    """기간이 지나 id만 오는 과목(access_restricted)이 이미 아는 학기·코드·상태·기간을 지우지 않는다(A안)."""
    user, connection = owner
    full = LmsCourse("202", "이산수학 01분반", course_code="MATH202-01", term=T_2025_2, state="completed",
                     start_at=ts(2025, 9, 1), end_at=ts(2025, 12, 20), html_url=f"{BASE}/courses/202")
    sync(session, user, connection, FakeAdapter([full]))
    term_id = by_external(session, Course, "202").term_id
    assert term_id is not None

    restricted = LmsCourse("202", "", term=None, access_restricted=True, html_url=f"{BASE}/courses/202")
    run = sync(session, user, connection, FakeAdapter([restricted]))

    assert run.status == SyncStatus.SUCCEEDED
    session.expire_all()
    course = by_external(session, Course, "202")
    assert (course.name, course.section, course.term_id, course.course_code, course.lms_state) == (
        "이산수학 01분반", "01분반", term_id, "MATH202-01", "completed"
    )
    assert (course.start_at, course.end_at) == (ts(2025, 9, 1), ts(2025, 12, 20))

    # 처음 보는 접근 제한 과목은 대체 이름으로 만들어진다
    sync(session, user, connection, FakeAdapter([restricted, LmsCourse("707", "", course_code="OLD-707",
                                                                       access_restricted=True)]))
    new = by_external(session, Course, "707")
    assert (new.name, new.course_code, new.term_id) == ("OLD-707", "OLD-707", None)


def test_module_item_moved_to_another_module_is_moved_not_duplicated(
    session: Session, owner: tuple[User, LmsConnection]
) -> None:
    """Canvas 모듈 항목 id는 과목 안에서 유일하고, 다른 모듈로 옮겨도 그대로다 → 행을 옮긴다."""
    user, connection = owner
    course = LmsCourse("101", "과목 01분반", term=T_2025_2)
    before = [
        LmsModule("801", "101", "1주차", position=1,
                  items=(LmsModuleItem("9101", "801", "자료", DtoItemKind.PAGE, position=1),)),
        LmsModule("802", "101", "2주차", position=2),
    ]
    after = [
        LmsModule("801", "101", "1주차", position=1),
        LmsModule("802", "101", "2주차", position=2,
                  items=(LmsModuleItem("9101", "802", "자료", DtoItemKind.PAGE, position=1),)),
    ]
    sync(session, user, connection, FakeAdapter([course], {}, {"101": before}))
    item_id = by_external(session, ModuleItem, "9101").id

    run = sync(session, user, connection, FakeAdapter([course], {}, {"101": after}))

    assert run.details["created"] == {}
    session.expire_all()
    item = by_external(session, ModuleItem, "9101")  # .one(): 한 행뿐
    assert (item.id, item.module_id, item.week_no) == (item_id, by_external(session, CourseModule, "802").id, 2)


def test_week_no_hint_from_adapter_wins_over_name(session: Session, owner: tuple[User, LmsConnection]) -> None:
    """Moodle 주별 형식처럼 이름이 날짜("9월 1일 - 9월 7일")여도 어댑터가 준 week_no를 쓴다."""
    user, connection = owner
    modules = {
        "101": [
            LmsModule("801", "101", "9월 1일 - 9월 7일", position=1, week_no=1,
                      items=(LmsModuleItem("9101", "801", "강의 슬라이드", DtoItemKind.FILE, position=1),
                             LmsModuleItem("9102", "801", "보충", DtoItemKind.PAGE, position=2, week_no=2))),
            LmsModule("802", "101", "9월 8일 - 9월 14일", position=2),  # 힌트도 이름의 주차도 없음
        ]
    }
    sync(session, user, connection, FakeAdapter([LmsCourse("101", "과목 01분반")], {}, modules))

    assert by_external(session, CourseModule, "801").week_no == 1
    assert by_external(session, CourseModule, "802").week_no is None
    assert by_external(session, ModuleItem, "9101").week_no == 1  # 모듈 주차를 물려받음
    assert by_external(session, ModuleItem, "9102").week_no == 2  # 항목 힌트가 우선


# ---------------------------------------------------------------------------
# 오류 처리
# ---------------------------------------------------------------------------


def test_auth_failure_on_course_list_fails_run(session: Session, owner: tuple[User, LmsConnection]) -> None:
    user, connection = owner
    adapter = FakeAdapter(LmsAuthError("Canvas 인증 실패(401)", status_code=401, path="/api/v1/courses"))

    run = sync(session, user, connection, adapter)

    assert run.status == SyncStatus.FAILED and run.finished_at is not None
    assert [(e["stage"], e["error"]) for e in run.errors] == [("courses", "LmsAuthError")]
    assert run.course_count == 0 and count(session, Course) == 0
    assert connection.status == ConnectionStatus.ERROR
    assert connection.last_error == AUTH_FAILED_MESSAGE
    assert connection.last_synced_at is None


def test_auth_failure_midway_keeps_finished_courses_and_stops(
    session: Session, owner: tuple[User, LmsConnection]
) -> None:
    user, connection = owner
    courses, assignments, modules = make_dataset()
    assignments["202"] = LmsAuthError("토큰 만료", status_code=401, path="/api/v1/courses/202/assignments")
    adapter = FakeAdapter(courses, assignments, modules)

    # 요청 순서가 정해지도록 한 번에 하나씩. 동시 요청이면 이미 보낸 요청은 막을 수 없다
    run = sync(session, user, connection, adapter, max_workers=1)

    assert run.status == SyncStatus.FAILED
    assert [(e["stage"], e.get("course_external_id")) for e in run.errors] == [("assignments", "202")]
    assert ("modules", "202") not in adapter.calls  # 인증 실패를 본 뒤로 새 요청 없음
    assert ("assignments", "303") not in adapter.calls  # 바로 중단
    # 과목 목록과 앞서 끝난 과목(101)은 저장돼 있다
    assert run.course_count == 6 and run.assignment_count == 1
    assert count(session, Course) == 6
    assert [a.external_id for a in session.scalars(sa.select(Assignment))] == ["1001"]
    assert connection.status == ConnectionStatus.ERROR


def test_not_supported_and_other_lms_errors_are_recorded_and_sync_continues(
    session: Session, owner: tuple[User, LmsConnection]
) -> None:
    user, connection = owner
    courses, assignments, modules = make_dataset()
    modules["101"] = LmsNotSupportedError("주차 미지원")
    assignments["303"] = LmsRateLimitError("요청 한도 초과(429)", status_code=429)
    adapter = FakeAdapter(courses, assignments, modules)

    run = sync(session, user, connection, adapter)

    assert run.status == SyncStatus.PARTIAL
    assert sorted((e["stage"], e["course_external_id"], e["error"]) for e in run.errors) == [
        ("assignments", "303", "LmsRateLimitError"),
        ("modules", "101", "LmsNotSupportedError"),
        ("modules", "202", "LmsPermissionError"),
    ]
    assert ("modules", "505") in adapter.calls  # 뒤 과목까지 진행
    assert count(session, Assignment) == 4  # 101의 과제는 주차 오류와 상관없이 저장


def test_course_list_error_other_than_auth_fails_run(session: Session, owner: tuple[User, LmsConnection]) -> None:
    user, connection = owner
    run = sync(session, user, connection, FakeAdapter(LmsRateLimitError("한도 초과", status_code=429)))
    assert run.status == SyncStatus.FAILED
    assert connection.status == ConnectionStatus.ERROR and connection.last_synced_at is None


def test_capability_missing_skips_stage_without_error(session: Session, owner: tuple[User, LmsConnection]) -> None:
    user, connection = owner

    class NoModulesAdapter(FakeAdapter):
        capabilities: ClassVar[frozenset[LmsCapability]] = ALL_CAPABILITIES - {LmsCapability.MODULES}

    courses, assignments, _ = make_dataset()
    adapter = NoModulesAdapter(courses, assignments, {})

    run = sync(session, user, connection, adapter)

    assert run.status == SyncStatus.SUCCEEDED and run.errors == []
    # 이 가짜 어댑터는 달력 일정·공지 기능(11/19)도 없어 함께 건너뛴다(오류 아님)
    assert run.details["skipped_stages"] == ["modules", "calendar", "announcements"]
    assert not any(kind == "modules" for kind, _ in adapter.calls)
    assert connection.last_error is None


def test_current_user_error_is_recorded_but_sync_continues(
    session: Session, owner: tuple[User, LmsConnection]
) -> None:
    user, connection = owner
    courses, assignments, modules = make_dataset()
    adapter = FakeAdapter(courses, assignments, modules, user=LmsPermissionError("권한 없음", status_code=403))
    run = sync(session, user, connection, adapter)
    assert run.status == SyncStatus.PARTIAL and run.course_count == 6
    assert connection.external_user_id is None


def test_unexpected_error_marks_run_failed_and_reraises(session: Session, owner: tuple[User, LmsConnection]) -> None:
    user, connection = owner
    courses, assignments, modules = make_dataset()
    assignments["202"] = RuntimeError("어댑터 버그")
    adapter = FakeAdapter(courses, assignments, modules)

    with pytest.raises(RuntimeError):
        sync(session, user, connection, adapter)

    session.expire_all()
    run = session.scalars(sa.select(SyncRun)).one()
    assert run.status == SyncStatus.FAILED and run.finished_at is not None
    assert run.errors[-1] == {"stage": "internal", "error": "RuntimeError"}  # 메시지는 남기지 않음
    assert count(session, Assignment) == 1  # 앞서 commit된 과목(101)만


def test_wrong_owner_or_provider_is_rejected_before_any_run(
    session: Session, owner: tuple[User, LmsConnection]
) -> None:
    user, connection = owner
    stranger = User(display_name="다른 사용자")
    session.add(stranger)
    session.commit()
    with pytest.raises(ValueError):
        sync(session, stranger, connection, make_adapter())

    connection.provider = DbLmsProvider.MOODLE
    session.commit()
    with pytest.raises(ValueError):
        sync(session, user, connection, make_adapter())
    assert count(session, SyncRun) == 0


def test_sync_module_depends_only_on_adapter_interface() -> None:
    """경계 규칙: 동기화 서비스는 base.py 인터페이스만 안다(canvas/·httpx import 금지).
    본문 추출(extract)은 domain 전체에 허용된 모듈이라 함께 허용한다(제출물 본문, 11/15)."""
    tree = ast.parse(Path(lms_sync.__file__).read_text(encoding="utf-8"))
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module)
    lms_imports = [name for name in imported if name.startswith("app.integrations")]
    assert sorted(set(lms_imports)) == ["app.integrations.extract", "app.integrations.lms.base"]
    assert not any(name.split(".")[0] == "httpx" for name in imported)


# ---------------------------------------------------------------------------
# 실제 CanvasAdapter + 가짜 Canvas 서버 → 동기화 (어댑터와 모델이 맞물리는지)
# ---------------------------------------------------------------------------


def _canvas_adapter() -> tuple[Any, Callable[[], Any]]:
    from app.integrations.lms.canvas.adapter import CanvasAdapter
    from app.integrations.lms.canvas.auth import BearerTokenAuth
    from tests.integrations.canvas_fake import BASE_URL, FAKE_TOKEN, FakeCanvas, link_header, load_fixture

    fake = FakeCanvas()
    fake.add_json("/api/v1/users/self", load_fixture("users_self.json"))
    next_url = f"{BASE_URL}/api/v1/courses?page=2&per_page=100&include%5B%5D=term"
    fake.add_json("/api/v1/courses", load_fixture("courses_page1.json"), headers={"Link": link_header(next=next_url)})
    fake.add_json("/api/v1/courses", load_fixture("courses_page2.json"), page="2")
    fake.add_json("/api/v1/courses/201/assignments", load_fixture("assignments.json"))
    fake.add_json("/api/v1/courses/201/modules", load_fixture("modules.json"))
    fake.add_json("/api/v1/courses/201/modules/802/items", load_fixture("module_802_items.json"))
    for course_id in ("202", "203", "204", "206"):
        fake.add_json(f"/api/v1/courses/{course_id}/assignments", [])
        fake.add_json(f"/api/v1/courses/{course_id}/modules", [])
    # 11/19 이번 학기 eClass 일정·공지(Canvas 공식 API 형식의 합성 응답)
    fake.add_json("/api/v1/calendar_events", load_fixture("calendar_events.json"))
    fake.add_json("/api/v1/announcements", load_fixture("announcements.json"))

    def make() -> Any:
        return CanvasAdapter(BASE_URL, BearerTokenAuth(FAKE_TOKEN), transport=fake.transport)

    return fake, make


def test_real_canvas_adapter_syncs_into_common_model(session: Session) -> None:
    from tests.integrations.canvas_fake import BASE_URL, FAKE_TOKEN

    user = User(display_name="테스트학생")
    session.add(user)
    session.flush()
    connection = LmsConnection(user_id=user.id, provider=DbLmsProvider.CANVAS, base_url=BASE_URL)
    session.add(connection)
    session.commit()
    fake, make = _canvas_adapter()

    with make() as adapter:
        run = sync(session, user, connection, adapter)

    assert run.status == SyncStatus.SUCCEEDED, run.errors
    # 과목 6(201~206), 학기 4(2026-2, 2025-2, Default, 2026 하계), 과제 4, 제출물 3(504는 없음),
    # 첨부 3, 모듈 3(801, 802, 803), 항목 12(801: 9, 802: items_url로 3, 803: 0)
    assert (run.course_count, run.term_count, run.assignment_count, run.submission_count) == (6, 4, 4, 3)
    assert (run.file_count, run.module_count, run.details["module_item_count"]) == (3, 3, 12)
    assert connection.external_user_id == "1001"
    assert not any(r.url.path == "/api/v1/courses/205/assignments" for r in fake.requests)  # 접근 제한 과목

    c202 = by_external(session, Course, "202")
    assert (c202.name, c202.section) == ("테스트 알고리즘 02분반", "02분반")  # 별명이 아닌 원래 이름
    assert by_external(session, Course, "205").name == "과목 205"
    default = session.scalars(sa.select(Term).where(Term.name == "Default Term")).one()
    assert (default.year, default.season) == (None, Season.OTHER)
    assert by_external(session, Term, "32").season == Season.SUMMER
    late = session.scalars(sa.select(Submission).where(Submission.external_id == "7002")).one()
    assert late.late is True and late.submitted_at == ts(2026, 10, 1, 16)  # +09:00 → UTC
    item_kinds = {i.external_id: i.kind for i in session.scalars(sa.select(ModuleItem))}
    assert item_kinds["9101"] == ModuleItemKind.EXTERNAL_TOOL and item_kinds["9203"] == ModuleItemKind.OTHER

    text = all_db_text(session)
    assert FAKE_TOKEN not in text and "verifier" not in text and "sessionless_launch" not in text

    # 같은 응답으로 다시 동기화 → 행 수 그대로
    before = table_counts(session)
    with make() as adapter:
        run2 = sync(session, user, connection, adapter)
    after = table_counts(session)
    assert run2.status == SyncStatus.SUCCEEDED and run2.details["created"] == {}
    assert after["sync_runs"] == before["sync_runs"] + 1
    assert {k: v for k, v in after.items() if k != "sync_runs"} == {k: v for k, v in before.items() if k != "sync_runs"}


# ---------------------------------------------------------------------------
# 범위(scope): 이번 학기만
# ---------------------------------------------------------------------------


def test_current_term_scope_lists_all_courses_but_reads_details_only_for_current_term(
    session: Session, owner: tuple[User, LmsConnection]
) -> None:
    user, connection = owner
    adapter = make_adapter()

    # 합성 데이터에서 날짜가 있는 학기는 2021년 1학기(3/1~6/30)뿐
    run = sync(session, user, connection, adapter, scope=lms_sync.SyncScope.CURRENT_TERM, now=ts(2021, 4, 15))

    assert run.status == SyncStatus.SUCCEEDED
    assert run.course_count == 6  # 과목 목록은 전부 갱신
    assert count(session, Course) == 6
    detail_calls = {c for c in adapter.calls if c[0] in ("assignments", "modules")}
    assert detail_calls == {("assignments", "101"), ("modules", "101")}
    assert run.details["scope"] == "current_term"
    assert run.details["current_term"] == "2021년 1학기"
    assert run.details["detail_course_count"] == 1
    assert [c["external_id"] for c in run.details["courses"]] == ["101"]


def test_current_term_scope_without_determinable_term_reads_no_details(
    session: Session, owner: tuple[User, LmsConnection]
) -> None:
    user, connection = owner
    adapter = make_adapter()

    # 날짜 있는 학기(2021-1)가 아직 시작 전 → 고를 수 없음
    run = sync(session, user, connection, adapter, scope=lms_sync.SyncScope.CURRENT_TERM, now=ts(2020, 1, 1))

    assert run.status == SyncStatus.SUCCEEDED
    assert run.course_count == 6
    assert not [c for c in adapter.calls if c[0] in ("assignments", "modules")]
    assert run.details["current_term"] is None
    assert "current_term_unknown" in run.details["skipped_stages"]


def test_all_scope_records_scope_and_reads_every_accessible_course(
    session: Session, owner: tuple[User, LmsConnection]
) -> None:
    user, connection = owner
    adapter = make_adapter()

    run = sync(session, user, connection, adapter)

    assert run.details["scope"] == "all"
    assert run.details["current_term"] is None
    assert run.details["detail_course_count"] == 5  # 접근 제한 과목(606)은 요청하지 않으므로 세지 않음
    assert ("assignments", "606") not in adapter.calls


def test_sync_reuses_given_running_run(session: Session, owner: tuple[User, LmsConnection]) -> None:
    user, connection = owner
    pending = SyncRun(user_id=user.id, connection_id=connection.id, status=SyncStatus.RUNNING)
    session.add(pending)
    session.commit()

    run = sync(session, user, connection, make_adapter(), run=pending)

    assert run is pending
    assert run.status != SyncStatus.RUNNING and run.finished_at is not None
    assert run.course_count == 6
    assert count(session, SyncRun) == 1


def test_sync_rejects_finished_run(session: Session, owner: tuple[User, LmsConnection]) -> None:
    user, connection = owner
    done = SyncRun(user_id=user.id, connection_id=connection.id, status=SyncStatus.SUCCEEDED)
    session.add(done)
    session.commit()

    with pytest.raises(ValueError):
        sync(session, user, connection, make_adapter(), run=done)


def test_parallel_and_sequential_sync_store_the_same_rows(session: Session, owner: tuple[User, LmsConnection]) -> None:
    user, connection = owner
    sync(session, user, connection, make_adapter(), max_workers=1)
    sequential = table_counts(session)

    run = sync(session, user, connection, make_adapter(), max_workers=4)

    assert table_counts(session) == {**sequential, "sync_runs": sequential["sync_runs"] + 1}
    assert run.details["created"] == {}  # 두 번째 실행은 새 행이 없다(멱등)


# ---------------------------------------------------------------------------
# 제출물 본문(자동 분류의 과목 자료, 11/15)
# ---------------------------------------------------------------------------


class TextAdapter(FakeAdapter):
    """첨부를 내려받을 수 있는 가짜 어댑터. 받은 첨부 id를 기록한다."""

    capabilities: ClassVar[frozenset[LmsCapability]] = ALL_CAPABILITIES | {LmsCapability.SUBMISSION_ATTACHMENTS}

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.downloads: list[str] = []

    def download_attachment(self, attachment: LmsAttachment) -> bytes:
        from tests.test_classify import minimal_pdf

        self.downloads.append(attachment.external_id)
        return minimal_pdf("Process scheduling report")


def test_submission_texts_are_fetched_once_for_text_files_only(
    session: Session, owner: tuple[User, LmsConnection]
) -> None:
    from app.domain.models import FileText

    user, connection = owner
    courses, assignments, modules = make_dataset()
    adapter = TextAdapter(courses, assignments, modules)
    run = sync(session, user, connection, adapter, submission_texts=True)

    assert adapter.downloads == ["9001"]  # 보고서.pdf만. 소스.zip은 글자를 못 뽑으니 받지 않는다
    text = session.scalars(sa.select(FileText).join(File, File.id == FileText.file_id).where(File.external_id == "9001")).one()
    assert text.method == "pdf" and "scheduling" in text.text
    assert run.details["submission_text_count"] == 1
    assert session.scalar(sa.select(sa.func.count()).select_from(File).where(File.storage_key.is_not(None))) == 0  # 실물은 저장 안 함

    # 다시 동기화하면 이미 받은 본문은 받지 않는다
    adapter2 = TextAdapter(courses, assignments, modules)
    sync(session, user, connection, adapter2, submission_texts=True)
    assert adapter2.downloads == []


def test_submission_texts_off_by_default(session: Session, owner: tuple[User, LmsConnection]) -> None:
    user, connection = owner
    adapter = TextAdapter(*make_dataset())
    sync(session, user, connection, adapter)
    assert adapter.downloads == []


def test_submission_texts_need_the_download_capability(session: Session, owner: tuple[User, LmsConnection]) -> None:
    user, connection = owner
    adapter = TextAdapter(*make_dataset())
    adapter.capabilities = ALL_CAPABILITIES  # type: ignore[misc]  # 첨부 다운로드를 지원하지 않는 LMS
    sync(session, user, connection, adapter, submission_texts=True)
    assert adapter.downloads == []


class FailingTextAdapter(TextAdapter):
    def __init__(self, error: Exception, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.error = error

    def download_attachment(self, attachment: LmsAttachment) -> bytes:
        self.downloads.append(attachment.external_id)
        raise self.error


@pytest.mark.parametrize(
    ("error", "retried"),
    [
        (LmsError("없음", status_code=404), False),  # 다시 받아도 안 됨 → 빈 본문으로 기록, 다음부터 안 받음
        (LmsError("잠시 오류", status_code=503), True),  # 일시적 → 다음 동기화에서 다시
        (ValueError("예상 못 한 오류"), True),  # 어댑터 밖 예외도 이 파일만 건너뜀
    ],
)
def test_submission_text_download_failure_does_not_change_sync_status(
    session: Session, owner: tuple[User, LmsConnection], error: Exception, retried: bool
) -> None:
    user, connection = owner
    run = sync(session, user, connection, FailingTextAdapter(error, *make_dataset()), submission_texts=True)
    assert run.status != SyncStatus.FAILED
    assert not any(e["stage"] == "submission_text" for e in run.errors)
    again = FailingTextAdapter(error, *make_dataset())
    sync(session, user, connection, again, submission_texts=True)
    assert again.downloads == (["9001"] if retried else [])


def test_resubmission_unlinks_files_of_the_earlier_attempt(session: Session, owner: tuple[User, LmsConnection]) -> None:
    """다시 제출하면 eClass는 지금 제출본의 첨부만 준다 → 이전 첨부는 과제에서 뺀다(파일 행은 남김). 11/16 검토."""
    import dataclasses

    user, connection = owner
    sync(session, user, connection, make_adapter())
    courses, assignments, modules = make_dataset()
    a = assignments["101"][0]
    new_file = LmsAttachment("9003", "보고서_수정.pdf", size_bytes=999, download_url=f"{BASE}/files/9003/download?verifier=FAKE")
    resubmitted = dataclasses.replace(a.submission, attachments=(a.submission.attachments[0], new_file))
    assignments["101"] = [dataclasses.replace(a, submission=resubmitted)]
    sync(session, user, connection, FakeAdapter(courses, assignments, modules))

    sub = by_external(session, Submission, "7001")
    linked = set(session.scalars(
        sa.select(File.external_id).join(SubmissionFile, SubmissionFile.file_id == File.id)
        .where(SubmissionFile.submission_id == sub.id)
    ).all())
    assert linked == {"9001", "9003"}
    assert by_external(session, File, "9002") is not None  # 행은 남는다


def test_progress_is_saved_with_each_course_commit_and_cleared_at_the_end(
    session: Session, owner: tuple[User, LmsConnection], monkeypatch: pytest.MonkeyPatch
) -> None:
    """11/19: 화면이 'n/m 과목'을 보이도록 과목마다 commit할 때 진행 정도를 함께 저장한다."""
    user, connection = owner
    pending = SyncRun(user_id=user.id, connection_id=connection.id, status=SyncStatus.RUNNING,
                      details={"trigger": "auto"})
    session.add(pending)
    session.commit()
    seen: list[tuple[str, int, int]] = []
    real_commit = session.commit

    def recording_commit() -> None:
        progress = (pending.details or {}).get("progress")
        if progress and pending.status == SyncStatus.RUNNING:
            seen.append((progress["stage"], progress["done"], progress["total"]))
        real_commit()

    monkeypatch.setattr(session, "commit", recording_commit)
    run = sync(session, user, connection, make_adapter(), run=pending)

    # 과목 목록 받는 중 → 대상 6과목(접근 제한 606 포함, 요청은 안 해도 차례는 센다) 하나씩
    assert seen[0] == ("courses", 0, 0)
    details = [s for s in seen if s[0] == "details"]
    assert details[0] == ("details", 0, 6) and details[-1] == ("details", 6, 6)
    assert [d[1] for d in details] == sorted(d[1] for d in details)
    # 끝나면 진행 표시는 지우고 자동 동기화 표시는 남긴다
    assert "progress" not in run.details and run.details["trigger"] == "auto"


def test_token_saved_during_a_run_is_not_blamed_for_the_old_tokens_failure(
    session: Session, owner: tuple[User, LmsConnection]
) -> None:
    """11/19 검토: 옛 토큰으로 도는 동안 사용자가 새 토큰을 저장하면, 끝날 때 연결 상태를 덮지 않는다."""
    user, connection = owner
    connection.token_set_at = datetime(2026, 11, 19, 1, 0, tzinfo=UTC)
    session.commit()

    class Replaced(FakeAdapter):
        def get_current_user(self) -> LmsUser:
            # 다른 요청(PUT /api/lms/token)이 새 토큰을 저장한 것과 같은 DB 변화
            session.execute(
                sa.update(LmsConnection)
                .where(LmsConnection.id == connection.id)
                .values(token_set_at=datetime(2026, 11, 19, 1, 5, tzinfo=UTC), status=ConnectionStatus.ACTIVE,
                        last_error=None)
            )
            session.commit()  # 다른 요청의 트랜잭션이 끝난 것과 같게
            raise LmsAuthError("옛 토큰 만료", status_code=401, path="/api/v1/users/self")

    run = sync(session, user, connection, Replaced([]))

    assert run.status == SyncStatus.FAILED  # 이 실행 자체는 실패로 남는다
    session.refresh(connection)
    assert connection.status == ConnectionStatus.ACTIVE and connection.last_error is None
    assert lms_sync.connection_problem(connection) is None


def test_connection_problem_kinds() -> None:
    conn = LmsConnection(status=ConnectionStatus.ACTIVE, last_error="일부 항목을 가져오지 못했습니다(1건)")
    assert lms_sync.connection_problem(conn) is None
    conn.status = ConnectionStatus.ERROR
    for error, kind in (
        (AUTH_FAILED_MESSAGE, "auth"),
        ("LMS 인증 실패(토큰·쿠키 없음, 오류 또는 만료) — 다시 연결이 필요합니다", "auth"),  # 11/19 전에 저장된 문구
        ("LMS 인증 실패: 저장된 eClass 토큰을 풀 수 없습니다", "auth"),  # 자동 동기화
        (lms_sync.LIST_FAILED_MESSAGE, "sync"),
        ("동기화 중 예기치 않은 오류(IntegrityError)", "internal"),
        (None, "internal"),
    ):
        conn.last_error = error
        assert lms_sync.connection_problem(conn) == kind, error
