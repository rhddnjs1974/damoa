"""LMS 동기화 서비스 (자체 구현): 어댑터 DTO → 공통 모델, 그리고 M1 기록(sync_runs).

흐름
1. sync_runs에 RUNNING 행을 만들고 바로 commit한다(중간에 실패해도 "실패한 동기화"가 기록으로 남게).
2. get_current_user → lms_connections.external_user_id
3. list_courses → 학기(terms)·과목(courses) upsert 후 commit.
   학기명은 app/domain/normalize의 parse_term_name으로 연도·학기 구분·정렬 키를 계산한다.
4. 과목마다 list_assignments(내 제출물·첨부 메타데이터 포함)와 list_modules(주차·항목)를 upsert하고
   과목 단위로 commit한다.
5. (11/19) 이번 학기 과목의 eClass 일정·공지를 이번 학기 기간만 받아 calendar_events에 upsert(제목·시각·링크만).
6. 개수·details·errors·status·finished_at을 sync_runs에 기록하고 commit한다.

사라진 과목·과제·일정(11/19, 후보 15): 행은 지우지 않는다. 과목 목록에 나온 과목, 끝까지 받은 과목의 과제·일정·공지에
이번 실행 id(last_seen_run_id)를 표시하고, 과목에는 '과제(일정·공지)를 이 실행에서 끝까지 받음'(*_seen_run_id)을 적는다.
홈은 그 표시로 거른다(app/domain/services/calendar.py). 이번 학기 범위 동기화는 다른 학기 과목의 과제 표시를 건드리지 않는다.

범위(scope)
- ALL: 모든 과목의 과제·주차를 읽는다. 11/14 실측 67과목 기준 70초(docs/eclass-measurements.md).
- CURRENT_TERM: 과목 목록(학기·과목 행)은 전부 갱신하고, 과제·주차는 이번 학기 과목만 읽는다.
  수동 동기화 버튼용(인수인계 9절: 사용자 인내심 3~5초).
- 과목별 과제·주차 요청은 여러 개를 동시에 보내고(max_workers), DB 쓰기는 과목 순서대로 한 스레드에서 한다.

규칙
- 같은 행을 찾는 키는 (소유 범위, source, external_id). 여러 번 돌려도 행이 늘지 않고 바뀐 값만 갱신된다(멱등).
- 첨부 파일은 메타데이터만 저장한다. 다운로드 URL과 DTO.raw는 저장하지 않는다.
  예외: submission_texts=True이면 글자를 뽑을 수 있는 내 제출물(PDF·Word·PPT·HWPX·글자 파일, 20MB 이하) 중
  아직 본문이 없는 것만 받아 본문(file_texts)만 저장한다. 실물은 저장하지 않는다. 자동 분류의 과목 자료로 쓴다
  (docs/classification.md "제출물 본문"). 다운로드는 과제 목록을 받은 작업 스레드에서 바로 한다(URL이 단기 유효).
- 과목 단위 오류(권한 없음·미지원·요청 한도·시간 초과 등 LmsError)는 errors에 적고 다음으로 넘어간다 → PARTIAL.
- LmsAuthError(토큰·쿠키 없음/만료)는 바로 중단한다 → FAILED, 연동 상태 ERROR(다시 연결 필요).
- 이 모듈은 어댑터 인터페이스(app/integrations/lms/base.py)만 안다. canvas/나 httpx를 import하지 않는다.
- 이 함수는 commit한다(동기화 1회가 하나의 작업 단위). 호출 전에 세션에 다른 미완료 작업을 두지 말 것.
"""

from __future__ import annotations

import logging
import threading
import unicodedata
import uuid
from collections import Counter
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any, TypeVar
from urllib.parse import parse_qsl, urlsplit, urlunsplit

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.domain.models import (
    Assignment,
    CalendarEvent,
    CalendarKind,
    ConnectionStatus,
    Course,
    CourseModule,
    File,
    FileOrigin,
    FileText,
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
    utcnow,
)
from app.domain.normalize import (
    UNKNOWN_TERM_SORT_KEY,
    parse_term_name,
    parse_week_no,
    pick_current_term,
    split_section,
)
from app.domain.services.calendar import term_window
from app.integrations.extract import ExtractedText, extract_text
from app.integrations.lms.base import (
    LmsAdapter,
    LmsAnnouncement,
    LmsAssignment,
    LmsAuthError,
    LmsCalendarEvent,
    LmsCapability,
    LmsCourse,
    LmsError,
    LmsModule,
    LmsTerm,
)

__all__ = ["DEFAULT_MAX_WORKERS", "SyncScope", "sync"]

logger = logging.getLogger(__name__)

ModelT = TypeVar("ModelT")

# 저장하면 안 되는 query 파라미터(서명·토큰). 이런 값이 붙은 주소는 query를 버리고 저장한다.
_SECRET_QUERY_KEYS = frozenset({"verifier", "access_token", "token", "signature", "sig", "key"})

# 과목별 과제·주차를 동시에 요청하는 개수. 학교 서버에 부담을 주지 않을 만큼만.
DEFAULT_MAX_WORKERS = 4

# 본문을 받는 제출물: 글자를 뽑을 수 있는 형식, 이 크기 이하만(11/15 실측: 본인 제출물 173개 중 70개, 약 70초)
TEXT_SUFFIXES = frozenset({".pdf", ".docx", ".pptx", ".hwpx", ".hwp", ".txt", ".md"})  # .hwp는 11/19부터(5.0 바이너리)
MAX_TEXT_DOWNLOAD_BYTES = 20 * 1024 * 1024
# 본문 받기는 분류를 돕는 덤이라 실패해도 동기화 상태(성공·일부 실패)를 바꾸지 않는다.
# 다시 받아도 안 될 실패(없음·권한 없음·주소 없음)는 빈 본문으로 기록해 다음부터 받지 않고, 일시적인 실패는 다음에 다시 받는다
_PERMANENT_DOWNLOAD_STATUS = frozenset({403, 404, 410})


def wants_text(filename: str | None, size_bytes: int | None) -> bool:
    """본문을 받을 제출물인지(형식·크기)."""
    suffix = ("." + filename.rsplit(".", 1)[-1].lower()) if filename and "." in filename else ""
    return suffix in TEXT_SUFFIXES and (size_bytes or 0) <= MAX_TEXT_DOWNLOAD_BYTES


class SyncScope(StrEnum):
    ALL = "all"
    CURRENT_TERM = "current_term"


AUTH_FAILED_PREFIX = "LMS 인증 실패"
AUTH_FAILED_MESSAGE = f"{AUTH_FAILED_PREFIX}: eClass 연결이 끊겼습니다. 설정에서 다시 연결해 주세요"


LIST_FAILED_MESSAGE = "과목 목록을 가져오지 못했습니다"


def connection_problem(connection: LmsConnection) -> str | None:
    """화면에 알릴 연결 문제.

    - 'auth': 저장된 토큰으로 연결하지 못함(만료, eClass에서 지움, 서버가 토큰을 풀지 못함) → 새 토큰을 넣어야 함
    - 'sync': eClass가 과목 목록을 주지 않음(점검·장애) → 잠시 뒤 다시
    - 'internal': 우리 서버 쪽 예외 → 원인을 eClass로 돌리지 않는다
    last_error 문구로 가른다. 인증 실패는 이 모듈과 자동 동기화(app/api/cron.py) 모두 AUTH_FAILED_PREFIX로 시작한다.
    """
    if connection.status != ConnectionStatus.ERROR:
        return None
    error = connection.last_error or ""
    if error.startswith(AUTH_FAILED_PREFIX):
        return "auth"
    return "sync" if error.startswith(LIST_FAILED_MESSAGE) else "internal"


# ---------------------------------------------------------------------------
# 작은 도우미
# ---------------------------------------------------------------------------


def _clip(text: str | None, limit: int) -> str | None:
    """DB 컬럼 길이에 맞춰 자른다(PostgreSQL은 길이를 넘으면 오류)."""
    if text is None:
        return None
    return text[:limit]


def _ext(value: str | None) -> str | None:
    """외부 id 정리. 빈 문자열은 None(=식별 불가)."""
    if value is None:
        return None
    value = str(value).strip()
    return value or None


def _safe_url(url: str | None) -> str | None:
    """서명·토큰이 든 query를 버린 주소. 컬럼 길이(2048)를 넘으면 저장하지 않는다."""
    if not url:
        return None
    parts = urlsplit(url)
    if parts.query:
        keys = {key.lower() for key, _ in parse_qsl(parts.query, keep_blank_values=True)}
        if keys & _SECRET_QUERY_KEYS:
            url = urlunsplit(parts._replace(query=""))
    return url if len(url) <= 2048 else None


def _upsert(
    session: Session,
    model: type[ModelT],
    keys: dict[str, Any],
    values: dict[str, Any],
    created: Counter[str],
    *,
    defaults: dict[str, Any] | None = None,
    lookup: sa.Select[Any] | None = None,
) -> ModelT:
    """keys로 기존 행을 찾아 values로 갱신하고, 없으면 만든다.

    defaults는 새로 만들 때만 쓰는 값(사용자가 나중에 고칠 수 있는 값을 덮어쓰지 않기 위해).
    lookup을 주면 keys 대신 그 조회문으로 기존 행을 찾는다(예: 다른 모듈로 옮겨진 모듈 항목).
    값이 같으면 대입하지 않는다 → 바뀐 것이 없으면 UPDATE도, updated_at 변경도 없다.
    """
    query = lookup if lookup is not None else sa.select(model).filter_by(**keys)
    row = session.scalars(query.limit(1)).first()
    if row is None:
        row = model(**keys, **(defaults or {}), **values)
        session.add(row)
        session.flush()  # id를 받고, 같은 실행 안의 다음 조회에서 보이게 한다(autoflush=False 대비)
        created[model.__tablename__] += 1  # type: ignore[attr-defined]
        return row
    for name, value in values.items():
        if getattr(row, name) != value:
            setattr(row, name, value)
    return row


@dataclass
class _CourseResult:
    """과목 하나를 처리한 결과. commit에 성공한 뒤에만 전체 합계에 더한다."""

    detail: dict[str, Any]
    assignments: int = 0
    submissions: int = 0
    files: int = 0
    modules: int = 0
    module_items: int = 0
    created: Counter[str] = field(default_factory=Counter)


@dataclass
class _RunState:
    errors: list[dict[str, Any]] = field(default_factory=list)
    course_details: list[dict[str, Any]] = field(default_factory=list)
    skipped_stages: list[str] = field(default_factory=list)
    created: Counter[str] = field(default_factory=Counter)
    term_count: int = 0
    course_count: int = 0
    assignment_count: int = 0
    submission_count: int = 0
    module_count: int = 0
    module_item_count: int = 0
    file_count: int = 0
    courses_listed: bool = False
    scope: "SyncScope" = SyncScope.ALL
    current_term: str | None = None
    detail_course_count: int = 0
    submission_text_count: int = 0
    submission_text_skipped: int = 0
    token_mark: datetime | None = None
    run_id: uuid.UUID | None = None  # 이번 실행. 과목·과제·일정에 '이번에 받음' 표시를 남길 때 쓴다(11/19)
    calendar_event_count: int | None = None  # None = 받지 못함·건너뜀
    announcement_count: int | None = None

    def record(self, stage: str, exc: BaseException, course_external_id: str | None = None) -> None:
        """errors에 한 건 추가. 메시지는 어댑터가 비밀값·query 없이 만든 것만 쓴다."""
        entry: dict[str, Any] = {"stage": stage, "error": type(exc).__name__}
        if course_external_id is not None:
            entry["course_external_id"] = course_external_id
        if isinstance(exc, LmsError):
            if exc.status_code is not None:
                entry["status_code"] = exc.status_code
            if exc.path:
                entry["path"] = _clip(exc.path, 300)
            entry["message"] = _clip(str(exc), 300)
        # LmsError가 아닌 예외(DB 오류 등)는 메시지에 SQL 파라미터가 섞일 수 있어 종류만 남긴다
        self.errors.append(entry)

    def add_course(self, result: _CourseResult) -> None:
        self.assignment_count += result.assignments
        self.submission_count += result.submissions
        self.file_count += result.files
        self.module_count += result.modules
        self.module_item_count += result.module_items
        self.created.update(result.created)
        self.course_details.append(result.detail)


def _call(state: _RunState, stage: str, course_external_id: str | None, fn: Any, *args: Any) -> Any:
    """어댑터 호출. LmsAuthError는 기록 후 다시 던지고(중단), 다른 LmsError는 기록 후 None."""
    try:
        return fn(*args)
    except LmsAuthError as exc:
        state.record(stage, exc, course_external_id)
        raise
    except LmsError as exc:
        state.record(stage, exc, course_external_id)
        return None


# 다른 스레드에서 받은 결과: ("ok", 값) 또는 ("error", 예외)
_Fetched = tuple[str, Any]


def _capture(fn: Callable[..., Any], *args: Any) -> _Fetched:
    """어댑터 호출 결과를 예외까지 담아 돌려준다(작업 스레드용). 기록은 _resolve가 순서대로 한다."""
    try:
        return ("ok", fn(*args))
    except LmsError as exc:
        return ("error", exc)


def _resolve(state: _RunState, stage: str, course_external_id: str | None, fetched: _Fetched) -> Any:
    """_call과 같은 규칙: LmsAuthError는 기록 후 다시 던지고, 다른 LmsError는 기록 후 None."""
    kind, value = fetched
    if kind == "ok":
        return value
    state.record(stage, value, course_external_id)
    if isinstance(value, LmsAuthError):
        raise value
    return None


# ---------------------------------------------------------------------------
# 진입점
# ---------------------------------------------------------------------------


def sync(
    session: Session,
    user: User,
    connection: LmsConnection,
    adapter: LmsAdapter,
    *,
    scope: SyncScope = SyncScope.ALL,
    run: SyncRun | None = None,
    now: datetime | None = None,
    max_workers: int = DEFAULT_MAX_WORKERS,
    submission_texts: bool = False,
) -> SyncRun:
    """한 사용자의 LMS 연동 하나를 동기화하고, 기록한 SyncRun(M1)을 돌려준다.

    run: API가 미리 만들어 둔 RUNNING 행(요청 즉시 id를 돌려주기 위해). 없으면 여기서 만든다.
    now: '이번 학기'를 고르는 기준 시각(테스트용). 없으면 현재 시각.
    submission_texts: 내 제출물 중 글자를 뽑을 수 있는 파일의 본문을 받아 둔다(아직 없는 것만).

    반환된 run.status: SUCCEEDED(오류 없음) / PARTIAL(일부 과목·단계 실패, errors 참고) /
    FAILED(인증 실패 또는 과목 목록을 못 받음). 예상하지 못한 예외(DB 오류 등)는 run을 FAILED로
    기록한 뒤 다시 던진다.
    """
    if user.id is None or connection.user_id != user.id:
        raise ValueError("connection이 이 사용자의 연동이 아닙니다(먼저 user·connection을 저장하세요)")
    if str(connection.provider) != str(adapter.provider):
        raise ValueError(f"연동 종류({connection.provider})와 어댑터({adapter.provider})가 다릅니다")
    if connection.status == ConnectionStatus.DISCONNECTED:
        raise ValueError("연동 해제된 연결은 동기화하지 않습니다")
    if max_workers < 1:
        raise ValueError("max_workers는 1 이상이어야 합니다")
    source = Source(str(adapter.provider))

    if run is None:
        run = SyncRun(
            user_id=user.id, connection_id=connection.id, status=SyncStatus.RUNNING, started_at=utcnow()
        )
        session.add(run)
        session.commit()
    elif run.user_id != user.id or run.status != SyncStatus.RUNNING:
        raise ValueError("run은 이 사용자의 RUNNING 상태 기록이어야 합니다")

    state = _RunState(scope=SyncScope(scope), run_id=run.id)
    state.token_mark = connection.token_set_at  # 도는 중에 사용자가 토큰을 바꾸면 끝날 때 연결 상태를 덮지 않는다
    try:
        _sync_all(
            session, user, connection, adapter, source, state, now or utcnow(), max_workers, submission_texts, run
        )
    except LmsAuthError:
        # 진행 중이던 과목만 되돌린다(이미 commit한 과목은 남는다). 오류는 _call이 기록했다.
        session.rollback()
        _finish(session, run, connection, state, SyncStatus.FAILED, ConnectionStatus.ERROR, AUTH_FAILED_MESSAGE)
        return run
    except Exception as exc:
        session.rollback()
        state.record("internal", exc)
        try:
            _finish(
                session,
                run,
                connection,
                state,
                SyncStatus.FAILED,
                ConnectionStatus.ERROR,
                f"동기화 중 예기치 않은 오류({type(exc).__name__})",
            )
        except Exception:  # DB 자체가 안 되는 경우 등 — 원래 예외를 살린다
            logger.exception("sync_runs 실패 기록을 저장하지 못했습니다")
            session.rollback()
        raise

    if not state.courses_listed:
        status, message = SyncStatus.FAILED, LIST_FAILED_MESSAGE
        conn_status = ConnectionStatus.ERROR
    elif state.errors:
        status, message = SyncStatus.PARTIAL, f"일부 항목을 가져오지 못했습니다({len(state.errors)}건)"
        conn_status = ConnectionStatus.ACTIVE
    else:
        status, message, conn_status = SyncStatus.SUCCEEDED, None, ConnectionStatus.ACTIVE
    _finish(session, run, connection, state, status, conn_status, message)
    return run


def _finish(
    session: Session,
    run: SyncRun,
    connection: LmsConnection,
    state: _RunState,
    status: SyncStatus,
    connection_status: ConnectionStatus,
    last_error: str | None,
) -> None:
    run.status = status
    run.finished_at = utcnow()
    run.term_count = state.term_count
    run.course_count = state.course_count
    run.assignment_count = state.assignment_count
    run.submission_count = state.submission_count
    run.module_count = state.module_count
    run.file_count = state.file_count
    run.errors = list(state.errors)
    trigger = (run.details or {}).get("trigger")  # 자동 동기화가 만든 기록인지(app/api/cron.py). 덮어쓰지 않게 이어받는다
    run.details = {
        "courses": list(state.course_details),
        "module_item_count": state.module_item_count,
        "created": dict(state.created),  # 이번 실행에서 새로 생긴 행 수(재실행이면 0 → 멱등 확인용)
        "skipped_stages": list(state.skipped_stages),
        "scope": str(state.scope),
        "current_term": state.current_term,
        "detail_course_count": state.detail_course_count,  # 과제·주차 단계까지 간 과목 수
        "submission_text_count": state.submission_text_count,  # 이번에 본문을 받아 저장한 제출물 수
        "submission_text_skipped": state.submission_text_skipped,  # 일시적 실패로 다음에 다시 받을 제출물 수
        # 11/19 이번 학기 eClass 일정·공지 수(None = 받지 못함·건너뜀)
        "calendar_event_count": state.calendar_event_count,
        "announcement_count": state.announcement_count,
    }
    if trigger:
        run.details["trigger"] = trigger
    # 이 실행이 도는 동안 사용자가 새 토큰을 저장했으면(PUT /api/lms/token) 옛 토큰으로 얻은 결과로
    # 연결 상태를 덮지 않는다. 새 토큰을 '받지 않는다'고 잘못 알리게 되기 때문이다
    session.refresh(connection, attribute_names=["token_set_at"])
    if connection.token_set_at == state.token_mark:
        connection.status = connection_status
        connection.last_error = _clip(last_error, 1000)
    if status != SyncStatus.FAILED:
        connection.last_synced_at = run.finished_at
    session.commit()


# ---------------------------------------------------------------------------
# 단계별 처리
# ---------------------------------------------------------------------------


def _sync_all(
    session: Session,
    user: User,
    connection: LmsConnection,
    adapter: LmsAdapter,
    source: Source,
    state: _RunState,
    now: datetime,
    max_workers: int,
    submission_texts: bool = False,
    run: SyncRun | None = None,
) -> None:
    def progress(stage: str, done: int, total: int) -> None:
        """진행 중인 실행에 어디까지 왔는지 적는다(화면이 'n/m 과목'으로 보임). 바로 다음 commit에 함께 저장된다.

        _finish가 details를 새로 쓰므로 끝나면 사라진다. JSON 칸은 새 dict를 넣어야 바뀐 것으로 잡힌다.
        """
        if run is not None:
            run.details = {**(run.details or {}), "progress": {"stage": stage, "done": done, "total": total}}

    progress("courses", 0, 0)
    session.commit()  # '과목 목록 받는 중'을 바로 보이게
    lms_user = _call(state, "current_user", None, adapter.get_current_user)
    if lms_user is not None and _ext(lms_user.external_id):
        connection.external_user_id = _clip(_ext(lms_user.external_id), 64)
    # 실명(lms_user.name)은 저장하지 않는다(docs/data-model.md 5절)

    courses: list[LmsCourse] | None = _call(state, "courses", None, adapter.list_courses)
    if courses is None:
        return
    state.courses_listed = True

    # 1) 학기·과목 upsert (과목 목록 순서 유지, 같은 id가 두 번 오면 처음 것만)
    created: Counter[str] = Counter()
    term_cache: dict[tuple[str, str | None], Term] = {}
    synced: list[tuple[LmsCourse, Course]] = []
    seen: set[str] = set()
    for dto in courses:
        external_id = _ext(dto.external_id)
        if external_id is None or external_id in seen:
            continue
        seen.add(external_id)
        term = _upsert_term(session, user, source, dto.term, term_cache, created)
        course = _upsert_course(session, user, connection, source, dto, external_id, term, created)
        synced.append((dto, course))
    # 이번 과목 목록에 나온 과목 표시(11/19). 홈은 과목 목록을 받은 가장 최근 실행에 나온 과목만 보인다
    _mark_seen(session, Course, [course.id for _, course in synced], last_seen_run_id=state.run_id)
    session.commit()
    state.term_count = len(term_cache)  # 이번에 받은 서로 다른 학기 수
    state.course_count = len(synced)
    state.created.update(created)

    do_assignments = adapter.supports(LmsCapability.ASSIGNMENTS)
    do_modules = adapter.supports(LmsCapability.MODULES)
    if not do_assignments:
        state.skipped_stages.append("assignments")
    if not do_modules:
        state.skipped_stages.append("modules")

    # 2) 범위 안의 과목만 과제·주차를 읽는다
    targets = synced
    if state.scope == SyncScope.CURRENT_TERM:
        targets = _current_term_courses(synced, now, state)
    progress("details", 0, len(targets))
    session.commit()

    # 3) 과목별 과제·주차 요청은 동시에, 저장은 과목 순서대로 → 과목 단위 commit
    auth_failed = threading.Event()  # 인증 실패를 본 뒤에는 새 요청을 보내지 않는다
    fetch_texts = submission_texts and do_assignments and adapter.supports(LmsCapability.SUBMISSION_ATTACHMENTS)
    have_text: frozenset[str] = frozenset()
    if fetch_texts:
        # 이미 본문을 받아 둔 제출물(첨부 id). 작업 스레드는 DB를 보지 않으므로 미리 읽어 둔다
        have_text = frozenset(
            session.scalars(
                sa.select(File.external_id)
                .join(FileText, FileText.file_id == File.id)
                .where(File.user_id == user.id, File.source == source, File.origin == FileOrigin.LMS_SUBMISSION)
            ).all()
        )

    def fetch_attachment_texts(assignments: list[LmsAssignment]) -> dict[str, _Fetched]:
        out: dict[str, _Fetched] = {}
        for a in assignments:
            for att in a.submission.attachments if a.submission is not None else ():
                key = _ext(att.external_id)
                if key is None or key in have_text or key in out or not wants_text(att.filename, att.size_bytes):
                    continue
                if auth_failed.is_set():
                    return out
                try:
                    data = adapter.download_attachment(att)
                except LmsAuthError as exc:
                    auth_failed.set()
                    out[key] = ("error", exc)  # 인증 실패는 동기화를 멈춘다(_resolve)
                    return out
                except LmsError as exc:
                    if exc.status_code in _PERMANENT_DOWNLOAD_STATUS or not att.download_url:
                        reason = f"download {exc.status_code or 'no-url'}"
                        out[key] = ("ok", ExtractedText(method="none", text="", error=reason))
                    else:
                        out[key] = ("skip", type(exc).__name__)
                    continue
                except Exception as exc:  # 예상 못 한 다운로드 오류도 이 파일만 건너뛴다
                    out[key] = ("skip", type(exc).__name__)
                    continue
                out[key] = ("ok", extract_text(att.filename or "", data))
        return out

    def fetch(dto: LmsCourse) -> dict[str, _Fetched]:
        external_id = _ext(dto.external_id) or ""
        fetched: dict[str, _Fetched] = {}
        if dto.access_restricted:
            return fetched  # 요청해 봐야 권한 오류만 난다
        for stage, enabled, fn in (
            ("assignments", do_assignments, adapter.list_assignments),
            ("modules", do_modules, adapter.list_modules),
        ):
            if not enabled or auth_failed.is_set():
                continue
            fetched[stage] = _capture(fn, external_id)
            if isinstance(fetched[stage][1], LmsAuthError):
                auth_failed.set()
        if fetch_texts and fetched.get("assignments", ("error", None))[0] == "ok":
            fetched["texts"] = ("ok", fetch_attachment_texts(fetched["assignments"][1]))
        return fetched

    with ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="lms-sync") as pool:
        futures: list[Future[dict[str, _Fetched]]] = [pool.submit(fetch, dto) for dto, _ in targets]
        try:
            for index, ((dto, course), future) in enumerate(zip(targets, futures, strict=True)):
                result = _sync_course(session, user, source, dto, course, state, future.result())
                progress("details", index + 1, len(targets))
                session.commit()
                state.add_course(result)
                if not dto.access_restricted:
                    state.detail_course_count += 1
        finally:
            for future in futures:
                future.cancel()  # 인증 실패 등으로 멈추면 아직 시작 안 한 요청은 보내지 않는다

    # 4) 이번 학기 과목의 eClass 일정·공지(11/19). 범위와 상관없이 이번 학기만, 이번 학기 기간만
    current = targets if state.scope == SyncScope.CURRENT_TERM else _pick_current_term(synced, now)[1]
    _sync_calendar(session, user, adapter, source, state, current, now)


def _mark_seen(session: Session, model: type[Any], ids: list[uuid.UUID], **values: Any) -> None:
    """'이번 실행에서 받음' 표시(11/19). 실행마다 값이 바뀌므로 '값이 같으면 UPDATE 없음' 규칙의 예외다.

    updated_at은 그대로 둔다(내용이 바뀐 것이 아니므로). 표시는 이 실행이 받은 행에만 남긴다.
    """
    if not ids or values.get(next(iter(values))) is None:
        return
    session.flush()  # 앞서 고친 값이 이 UPDATE 뒤에 덮이지 않게 먼저 보낸다
    for i in range(0, len(ids), 500):
        session.execute(
            sa.update(model)
            .where(model.id.in_(ids[i : i + 500]))
            .values(**values, updated_at=model.updated_at)
            .execution_options(synchronize_session="fetch")
        )


def _pick_current_term(
    synced: list[tuple[LmsCourse, Course]], now: datetime
) -> tuple[LmsTerm | None, list[tuple[LmsCourse, Course]]]:
    """이번 학기와 그 학기 과목. 학기를 고를 수 없으면 (None, [])."""
    terms: dict[str, LmsTerm] = {}
    for dto, _ in synced:
        if dto.term is None or dto.term.is_default:
            continue
        key = _term_identity(dto.term)
        if key is not None:
            terms.setdefault(key, dto.term)
    candidates = [
        (key, term.start_at, term.end_at, parse_term_name(term.name).sort_key) for key, term in terms.items()
    ]
    current_key = pick_current_term(candidates, now)
    if current_key is None:
        return None, []
    return terms[current_key], [
        (dto, course)
        for dto, course in synced
        if dto.term is not None and not dto.term.is_default and _term_identity(dto.term) == current_key
    ]


def _current_term_courses(
    synced: list[tuple[LmsCourse, Course]], now: datetime, state: _RunState
) -> list[tuple[LmsCourse, Course]]:
    """이번 학기 과목만. 학기를 고를 수 없으면 빈 목록(details.skipped_stages에 표시)."""
    term, courses = _pick_current_term(synced, now)
    if term is None:
        state.skipped_stages.append("current_term_unknown")
        return []
    state.current_term = (term.name or "").strip() or None
    return courses


def _sync_calendar(
    session: Session,
    user: User,
    adapter: LmsAdapter,
    source: Source,
    state: _RunState,
    current: list[tuple[LmsCourse, Course]],
    now: datetime,
) -> None:
    """이번 학기 과목의 eClass 일정·공지를 이번 학기 기간만 받아 calendar_events에 upsert(11/19, 결정 4).

    제목·시각·링크만 저장한다(본문·설명 없음). 기능이 없으면 skipped_stages에 적고, 권한 오류 등 LmsError는
    다른 단계처럼 errors에 적고 계속한다(인증 실패는 동기화를 멈춘다). 사라진 일정은 지우지 않고, 과목에
    '이 실행에서 끝까지 받음'을 표시해 홈이 거르게 한다(app/domain/services/calendar.py).
    """
    do_events = adapter.supports(LmsCapability.CALENDAR)
    do_announcements = adapter.supports(LmsCapability.ANNOUNCEMENTS)
    if not do_events:
        state.skipped_stages.append("calendar")
    if not do_announcements:
        state.skipped_stages.append("announcements")
    courses = [course for dto, course in current if not dto.access_restricted and course.external_id]
    if not courses or not (do_events or do_announcements):
        return
    by_external = {str(course.external_id): course for course in courses}
    start, end = term_window(session, user.id, courses[0].term_id, now)
    ids = list(by_external)

    if do_events:
        events: list[LmsCalendarEvent] | None = _call(
            state, "calendar", None, adapter.list_calendar_events, ids, start, end
        )
        if events is not None:
            rows = [
                (f"event:{_ext(e.external_id)}", e.course_external_id, e.title, e.start_at, e.end_at, e.all_day, e.html_url)
                for e in events
                if _ext(e.external_id) is not None
            ]
            state.calendar_event_count = _save_lms_entries(
                session, user, source, state, CalendarKind.LMS_EVENT, rows, by_external
            )
            _mark_seen(session, Course, [c.id for c in courses], events_seen_run_id=state.run_id)
            session.commit()
    if do_announcements:
        announcements: list[LmsAnnouncement] | None = _call(
            state, "announcements", None, adapter.list_announcements, ids, start, end
        )
        if announcements is not None:
            rows = [
                (f"announcement:{_ext(a.external_id)}", a.course_external_id, a.title, a.posted_at, None, False, a.html_url)
                for a in announcements
                if _ext(a.external_id) is not None
            ]
            state.announcement_count = _save_lms_entries(
                session, user, source, state, CalendarKind.LMS_ANNOUNCEMENT, rows, by_external
            )
            _mark_seen(session, Course, [c.id for c in courses], announcements_seen_run_id=state.run_id)
            session.commit()


def _save_lms_entries(
    session: Session,
    user: User,
    source: Source,
    state: _RunState,
    kind: CalendarKind,
    rows: list[tuple[str, str | None, str | None, datetime | None, datetime | None, bool, str | None]],
    by_external: dict[str, Course],
) -> int:
    """eClass 일정·공지 행 upsert. 과목을 모르거나 시각이 없는 것은 건너뛴다. 저장한 수를 돌려준다."""
    seen: list[uuid.UUID] = []
    done: set[str] = set()
    for key, course_external_id, title, start_at, end_at, all_day, html_url in rows:
        course = by_external.get(_ext(course_external_id) or "")
        external_id = _clip(key, 64) or ""
        if course is None or start_at is None or external_id in done:
            continue
        done.add(external_id)
        row = _upsert(
            session,
            CalendarEvent,
            {"user_id": user.id, "source": source, "external_id": external_id},
            {
                "kind": kind,
                "title": _clip((title or "").strip() or "(제목 없음)", 255),
                "start_at": start_at,
                "end_at": end_at if end_at is not None and end_at >= start_at else None,
                "all_day": bool(all_day),
                "course_id": course.id,
                "html_url": _safe_url(html_url),
            },
            state.created,
        )
        seen.append(row.id)
    _mark_seen(session, CalendarEvent, seen, last_seen_run_id=state.run_id)
    return len(seen)


def _term_identity(term: LmsTerm) -> str | None:
    external_id = _ext(term.external_id)
    if external_id is not None:
        return f"id:{external_id}"
    name = (term.name or "").strip()
    return f"name:{name}" if name else None


def _upsert_term(
    session: Session,
    user: User,
    source: Source,
    term: LmsTerm | None,
    cache: dict[tuple[str, str | None], Term],
    created: Counter[str],
) -> Term | None:
    if term is None:
        return None
    name = (term.name or "").strip()
    external_id = _ext(term.external_id)
    if external_id is None and not name:
        return None  # 식별할 수 없는 학기 → 과목은 학기 없음으로

    cache_key = ("id", external_id) if external_id else ("name", name)
    if cache_key in cache:
        return cache[cache_key]

    if term.is_default:
        # LMS '기본 학기'(학기 미지정 과목 묶음): 이름과 상관없이 연도 모름·맨 뒤
        year, season, sort_key = None, Season.OTHER, UNKNOWN_TERM_SORT_KEY
    else:
        parsed = parse_term_name(name)
        year, season, sort_key = parsed.year, parsed.season, parsed.sort_key

    keys: dict[str, Any] = {"user_id": user.id, "source": source, "external_id": external_id}
    if external_id is None:
        keys["name"] = _clip(name, 100)  # id가 없으면 이름으로 같은 학기를 찾는다
    values: dict[str, Any] = {
        "year": year,
        "season": season,
        "sort_key": sort_key,
        "start_at": term.start_at,
        "end_at": term.end_at,
    }
    if external_id is not None:
        values["name"] = _clip(name, 100)
    row = _upsert(session, Term, keys, values, created)
    cache[cache_key] = row
    return row


def _upsert_course(
    session: Session,
    user: User,
    connection: LmsConnection,
    source: Source,
    dto: LmsCourse,
    external_id: str,
    term: Term | None,
    created: Counter[str],
) -> Course:
    values: dict[str, Any] = {
        "connection_id": connection.id,
        "html_url": _safe_url(dto.html_url),
    }
    details: dict[str, Any] = {
        "term_id": term.id if term is not None else None,
        "course_code": _clip(dto.course_code, 100),
        "lms_state": _clip(dto.state, 32),
        "start_at": dto.start_at,
        "end_at": dto.end_at,
    }
    defaults: dict[str, Any] = {}
    name = (dto.name or "").strip()
    if name and not dto.access_restricted:
        values.update(details)
        values["name"] = _clip(name, 255)
        values["section"] = _clip(split_section(name)[1], 20)
    else:
        # 접근 제한 과목(Canvas는 id만 줌) 등 정보가 비어 오는 경우: 이미 아는 이름·학기·과목 코드·
        # 상태·기간은 지우지 않고(지난 학기 조회 A안), 처음 보는 과목이면 받은 값과 대체 이름으로 만든다
        defaults.update(details)
        defaults["name"] = _clip(name or dto.course_code or f"과목 {external_id}", 255)
        if name:
            defaults["section"] = _clip(split_section(name)[1], 20)
    # is_credit은 LMS로 알 수 없어 건드리지 않는다(사용자가 정한 값 보존)
    return _upsert(
        session,
        Course,
        {"user_id": user.id, "source": source, "external_id": external_id},
        values,
        created,
        defaults=defaults,
    )


def _sync_course(
    session: Session,
    user: User,
    source: Source,
    dto: LmsCourse,
    course: Course,
    state: _RunState,
    fetched: dict[str, _Fetched],
) -> _CourseResult:
    external_id = course.external_id or ""
    detail: dict[str, Any] = {
        "external_id": external_id,
        "name": course.name,
        "term": dto.term.name if dto.term is not None else None,
        # None = 이 단계를 가져오지 못함(오류·건너뜀). 0 = 가져왔는데 0개. M1 비교 때 None은 제외한다.
        "assignment_count": None,
        "submission_count": None,
        "file_count": None,
        "module_count": None,
        "module_item_count": None,
    }
    result = _CourseResult(detail=detail)
    if dto.access_restricted:
        # 기간이 지나 상세가 막힌 과목: 요청해 봐야 권한 오류만 나므로 건너뛴다(오류로 세지 않음)
        detail["access_restricted"] = True
        return result

    if "assignments" in fetched:
        assignments = _resolve(state, "assignments", external_id, fetched["assignments"])
        texts: dict[str, ExtractedText] = {}
        for key, got in (fetched["texts"][1] if "texts" in fetched else {}).items():
            if got[0] == "skip":
                state.submission_text_skipped += 1  # 일시적 실패: 상태는 그대로, 다음 동기화에서 다시 받는다
                continue
            text = _resolve(state, "submission_text", external_id, got)  # 인증 실패면 여기서 중단
            if text is not None:
                texts[key] = text
        if assignments is not None:
            seen = _save_assignments(session, user, source, course, assignments, state, result, texts)
            # 이번에 받은 과제와 '이 과목의 과제를 이 실행에서 끝까지 받음' 표시(11/19, 사라진 과제는 홈에서 거름)
            _mark_seen(session, Assignment, seen, last_seen_run_id=state.run_id)
            _mark_seen(session, Course, [course.id], assignments_seen_run_id=state.run_id)
            detail["assignment_count"] = result.assignments
            detail["submission_count"] = result.submissions
            detail["file_count"] = result.files

    if "modules" in fetched:
        modules = _resolve(state, "modules", external_id, fetched["modules"])
        if modules is not None:
            _save_modules(session, source, course, modules, result)
            detail["module_count"] = result.modules
            detail["module_item_count"] = result.module_items
    return result


def _save_assignments(
    session: Session,
    user: User,
    source: Source,
    course: Course,
    assignments: list[LmsAssignment],
    state: _RunState,
    result: _CourseResult,
    texts: dict[str, ExtractedText] | None = None,
) -> list[uuid.UUID]:
    """과제·제출물·첨부 upsert. 이번 응답에 있던 과제 id를 돌려준다."""
    seen: list[uuid.UUID] = []
    for dto in assignments:
        external_id = _ext(dto.external_id)
        if external_id is None:
            continue
        assignment = _upsert(
            session,
            Assignment,
            {"course_id": course.id, "source": source, "external_id": external_id},
            {
                "title": _clip(dto.title or "(제목 없음)", 500),
                "description": dto.description,
                "due_at": dto.due_at,
                "points_possible": dto.points_possible,
                "submission_types": list(dto.submission_types),
                "html_url": _safe_url(dto.html_url),
            },
            result.created,
        )
        result.assignments += 1
        seen.append(assignment.id)

        sub = dto.submission
        if sub is None:
            continue  # 응답에 제출물 정보가 없음(제출 대상이 아닌 과제 등)
        submission = _upsert(
            session,
            Submission,
            {"assignment_id": assignment.id, "user_id": user.id},
            {
                "source": source,
                "external_id": _clip(_ext(sub.external_id), 64),
                "state": SubmissionState(str(sub.state)),
                "submitted_at": sub.submitted_at,
                "graded_at": sub.graded_at,
                "score": sub.score,
                "grade": _clip(sub.grade, 32),
                "late": bool(sub.late),
                "missing": bool(sub.missing),
            },
            result.created,
        )
        result.submissions += 1

        kept: list[uuid.UUID] = []  # 이번 응답(지금 제출본)에 있는 첨부
        complete = True  # id가 없어 건너뛴 첨부가 있으면 이전 제출본 연결을 지우지 않는다
        for attachment in sub.attachments:
            attachment_id = _ext(attachment.external_id)
            if attachment_id is None:
                state.record(
                    "attachments", LmsError("첨부 파일 id가 없어 건너뜀"), course.external_id
                )
                complete = False
                continue
            # 메타데이터만. download_url은 서명된 단기 URL이라 저장하지 않는다(다운로드도 여기서 안 함)
            file = _upsert(
                session,
                File,
                {"user_id": user.id, "source": source, "external_id": _clip(attachment_id, 64)},
                {
                    # NFC: 맥에서 낸 파일은 한글이 자모로 풀려(NFD) 와서 검색어와 글자가 달라진다(11/16 검색 검토)
                    "filename": _clip(unicodedata.normalize("NFC", attachment.filename or "(이름 없음)"), 255),
                    "content_type": _clip(attachment.content_type, 255),
                    "size_bytes": attachment.size_bytes,
                },
                result.created,
                # 분류(과목·학기)는 처음 만들 때만 채운다 → 사용자가 옮긴 분류를 덮어쓰지 않는다
                defaults={
                    "origin": FileOrigin.LMS_SUBMISSION,
                    "course_id": course.id,
                    "term_id": course.term_id,
                },
            )
            _upsert(
                session,
                SubmissionFile,
                {"submission_id": submission.id, "file_id": file.id},
                {},
                result.created,
            )
            kept.append(file.id)
            result.files += 1
            extracted = (texts or {}).get(attachment_id)
            if extracted is not None:
                _upsert(
                    session,
                    FileText,
                    {"file_id": file.id},
                    {
                        "method": extracted.method,
                        "text": extracted.text,
                        "char_count": extracted.char_count,
                        "truncated": extracted.truncated,
                        "error": _clip(extracted.error, 200),
                    },
                    result.created,
                )
                state.submission_text_count += 1

        # 다시 제출하면 eClass는 지금 제출본의 첨부만 준다. 이전 제출본 파일은 이 과제 아래에서 뺀다
        # (파일 행과 뽑아 둔 본문은 남긴다. eClass에서 다시 받을 수 없어 열 수 없는 파일이 과제 밑에 보이던 문제, 11/16 검토)
        if complete:
            session.flush()
            stale = sa.delete(SubmissionFile).where(SubmissionFile.submission_id == submission.id)
            if kept:
                stale = stale.where(SubmissionFile.file_id.not_in(kept))
            session.execute(stale.execution_options(synchronize_session=False))
    return seen


def _save_modules(
    session: Session,
    source: Source,
    course: Course,
    modules: list[LmsModule],
    result: _CourseResult,
) -> None:
    for dto in modules:
        external_id = _ext(dto.external_id)
        if external_id is None:
            continue
        # LMS가 주차 번호를 직접 주면(예: Moodle 주별 형식의 섹션 번호) 그 값, 없으면 이름에서 추출
        module_week = dto.week_no if dto.week_no is not None else parse_week_no(dto.name)
        module = _upsert(
            session,
            CourseModule,
            {"course_id": course.id, "source": source, "external_id": external_id},
            {"name": _clip(dto.name or "", 255), "position": dto.position, "week_no": module_week},
            result.created,
        )
        result.modules += 1

        for item in dto.items:
            item_id = _ext(item.external_id)
            if item_id is None:
                continue
            # 주차: LMS가 준 값 → 항목 제목("week3") → 모듈 주차("3주차" 모듈 안의 "강의자료") 순
            week = item.week_no if item.week_no is not None else parse_week_no(item.title)
            item_key = _clip(item_id, 64)
            # 항목 id는 과목 안에서 유일하고, 교수가 항목을 다른 모듈(주차)로 옮겨도 그대로다.
            # 그래서 모듈이 아니라 과목 범위에서 찾아 module_id를 옮긴다(같은 항목이 두 주차에 생기지 않게).
            lookup = (
                sa.select(ModuleItem)
                .join(CourseModule, ModuleItem.module_id == CourseModule.id)
                .where(
                    CourseModule.course_id == course.id,
                    ModuleItem.source == source,
                    ModuleItem.external_id == item_key,
                )
            )
            _upsert(
                session,
                ModuleItem,
                {"source": source, "external_id": item_key},
                {
                    "module_id": module.id,
                    "title": _clip(item.title or "", 500),
                    "kind": ModuleItemKind(str(item.kind)),
                    "position": item.position,
                    "week_no": week if week is not None else module_week,
                    "content_external_id": _clip(_ext(item.content_external_id), 64),
                    "external_url": _safe_url(item.external_url),
                    "html_url": _safe_url(item.html_url),
                },
                result.created,
                lookup=lookup,
            )
            result.module_items += 1
