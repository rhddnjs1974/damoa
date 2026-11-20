"""계정 지우기(탈퇴)와 eClass에서 가져온 데이터만 지우기(11/20 6번 묶음, 후보 5). DB 쪽 일만 한다.

실물(Vercel Blob, 내 PC 저장 폴더)을 지우는 일은 API(app/api/account.py purge_account)가 이 결과를 받아 한다.
commit은 호출한 쪽에서.

탈퇴(delete_account_rows, 11/19 결정: 계정·올린 파일·Blob 실물을 실제로 지우고 지표용 기록은 사람 번호만 비워 남김)
- users 행을 지운다. 사용자에 딸린 표는 외래키 ON DELETE CASCADE로 함께 지워진다(학기·과목·과제·제출물·파일·본문·
  유사 쌍·AI 결과물·문제 풀이·프로젝트·포트폴리오 항목·공개 프로필·달력 일정·eClass 연결·탐색 실험 과제와 힌트).
- 의견 글(feedback)은 본인이 쓴 글이라 행을 지운다(외래키는 SET NULL이지만 지우기 전에 직접 지운다). 지운 수는
  호출한 쪽이 사람 번호 없는 'account.deleted' 기록에 남긴다.
- 지표용 기록(sync_runs, classification_events, search_events, ai_usage_logs, event_logs)은 외래키가 ON DELETE SET NULL이라
  사람 번호만 비고 남는다(앞의 셋은 마이그레이션 d2e3f4a5b6c7에서 바꿈). 외래키 설정과 상관없이 남도록 지우기 전에 직접 비운다.
  - 검색 기록: 검색어(query)와 사용자가 고른 검색 조건(filters의 kind·term_id 등)은 본인이 쓴 것이라 비운다. 탐색 실험 키
    (EXPERIMENT_FILTER_KEYS: task·position·cohort·outcome·observed·batch)는 실험 지표(search_experiment.py)가 쓰므로 남긴다.
    사람 번호가 빈 뒤에도 '파일럿만' 범위로 가를 수 있게, cohort가 없는 행에는 지금의 users.cohort를 적어 둔다
    (관리자가 넣은 구글 드라이브 관찰 행은 관찰한 참가자 구분이 이미 있으므로 그대로 둔다).
  - 동기화 기록: details·errors·verified_details에서 과목·학기 이름, eClass 번호, 오류 경로·문구를 지우고 개수만 남긴다
    (count_only_sync_run). 과목별 일치율(sync_accuracy.course_agreement)을 낼 수 있게 eClass 과목 번호는 실행 안에서만 통하는
    익명 키(anon-1, anon-2…)로 바꾼다.

eClass 데이터만 지우기(delete_eclass_rows)
- 지우는 것: eClass 연결(저장한 토큰 포함), source=canvas인 학기·과목(과목에 딸린 주차·항목·과제·제출물·과목 관계는
  CASCADE), source=canvas인 파일(eClass 제출물 첨부), source=canvas인 달력 일정.
- 함께 비우는 것: 내 동기화 기록의 이름·번호(탈퇴와 같은 count_only_sync_run, 행과 개수는 남음), 지우는 eClass 제출물에서
  고른 탐색 실험 과제의 힌트 구절과 주차(search_tasks.hint·week_no. 과제 행은 남고 파일 연결은 외래키 SET NULL로 풀림).
- 남기는 것: 내가 올린 파일(files.course_id·term_id·module_item_id는 SET NULL이라 과목 연결만 풀림. week_no도 함께 비움),
  내가 넣은 달력 일정(과목 연결만 풀림), 프로젝트(과목 연결만 풀림), 지표용 기록.
- AI 결과물(artifacts)은 과목이 지워지면 CASCADE로 함께 지워진다(과목 또는 프로젝트 중 하나는 있어야 하는 표). 프로젝트에도
  속한 결과물은 과목 연결만 풀어 남긴다. 지우기 전에 몇 개가 지워지는지 eclass_counts로 화면에 보인다.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.domain.models import (
    AiUsageLog,
    Artifact,
    Assignment,
    CalendarEvent,
    ClassificationEvent,
    Course,
    EventLog,
    Feedback,
    File,
    LmsConnection,
    SearchEvent,
    SearchTask,
    Source,
    SyncRun,
    Term,
    User,
)

__all__ = [
    "EXPERIMENT_FILTER_KEYS",
    "AccountDeleteRows",
    "EclassCounts",
    "count_only_sync_run",
    "delete_account_rows",
    "delete_eclass_rows",
    "eclass_counts",
]

# 지표용 기록: 탈퇴해도 사람 번호만 비워 남긴다
METRIC_TABLES = (SyncRun, ClassificationEvent, SearchEvent, AiUsageLog, EventLog)

# search_events.filters에서 탈퇴 뒤에도 남기는 키(허용 목록). 탐색 실험 기록(app/domain/services/search_tasks.py의
# _begin·_finish·add_gdrive)이 넣고 search_experiment.py가 세는 값이다. 목록에 없는 키(사용자가 고른 검색 조건)는 지운다
EXPERIMENT_FILTER_KEYS = ("task", "position", "cohort", "outcome", "observed", "batch")

# sync_runs에서 남기는 칸(허용 목록). 모두 개수·범위·단계 이름이다(lms_sync.py _finish). current_term(학기 이름)은 뺀다
SYNC_DETAIL_KEYS = (
    "scope", "trigger", "progress", "created", "skipped_stages", "module_item_count", "detail_course_count",
    "submission_text_count", "submission_text_skipped", "calendar_event_count", "announcement_count",
)
SYNC_ERROR_KEYS = ("stage", "error", "status_code")  # 오류 한 건에서 남기는 칸(과목 번호·eClass 경로·문구는 뺌)
ANON_COURSE_PREFIX = "anon-"


@dataclass
class AccountDeleteRows:
    files: int  # 지운 files 행 수(옛 판·eClass 제출물 포함)
    storage_keys: list[str] = field(default_factory=list)  # 지운 행이 쓰던 실물 키(blob: 꼴과 내 PC 저장 꼴이 섞임)
    feedback: int = 0  # 지운 의견 글 수


def _storage_keys(session: Session, condition: sa.ColumnElement[bool]) -> list[str]:
    keys = session.scalars(sa.select(File.storage_key).where(condition, File.storage_key.is_not(None)).distinct()).all()
    return sorted(k for k in keys if k)


def _course_counts(entry: Any, anon: Any) -> dict[str, Any] | None:
    """과목 한 줄에서 개수와 접근 제한 표시만 남기고, eClass 과목 번호는 익명 키로 바꾼다."""
    if not isinstance(entry, dict):
        return None
    out = {k: v for k, v in entry.items() if k.endswith("_count") or k == "access_restricted"}
    if entry.get("external_id"):
        out["external_id"] = anon(entry["external_id"])
    return out


def count_only_sync_run(run: SyncRun) -> None:
    """동기화 기록 한 행에서 과목·학기 이름, eClass 번호, 오류 경로·문구를 지우고 개수만 남긴다.

    M1 집계가 쓰는 칸(course_count 같은 개수 칸, details.scope, verified_* 개수)은 그대로다. 과목별 일치율이 details와
    verified_details를 과목 번호로 잇기 때문에, 같은 실행 안에서는 같은 번호를 같은 익명 키로 바꾼다.
    """
    keys: dict[str, str] = {}

    def anon(external_id: Any) -> str:
        key = str(external_id)
        if key not in keys:
            keys[key] = f"{ANON_COURSE_PREFIX}{len(keys) + 1}"
        return keys[key]

    details = run.details or {}
    kept: dict[str, Any] = {k: details[k] for k in SYNC_DETAIL_KEYS if k in details}
    if isinstance(details.get("courses"), list):
        kept["courses"] = [c for c in (_course_counts(e, anon) for e in details["courses"]) if c is not None]
    run.details = kept
    run.errors = [
        {k: e[k] for k in SYNC_ERROR_KEYS if k in e} if isinstance(e, dict) else {"error": "unknown"}
        for e in (run.errors or [])
    ]
    verified = run.verified_details
    if isinstance(verified, dict):
        courses = verified.get("courses")
        run.verified_details = {
            "courses": [c for c in (_course_counts(e, anon) for e in courses) if c is not None]
        } if isinstance(courses, list) else {}


def _count_only_sync_runs(session: Session, user_id: uuid.UUID) -> None:
    for run in session.scalars(sa.select(SyncRun).where(SyncRun.user_id == user_id)).all():
        count_only_sync_run(run)
    session.flush()


def _strip_search_events(session: Session, user: User) -> None:
    """검색어와 사용자가 고른 검색 조건을 비우고 실험 키만 남긴다. cohort가 없는 행에는 지금 구분을 적는다."""
    cohort = str(user.cohort) if user.cohort is not None else None
    for event in session.scalars(sa.select(SearchEvent).where(SearchEvent.user_id == user.id)).all():
        kept = {k: v for k, v in (event.filters or {}).items() if k in EXPERIMENT_FILTER_KEYS}
        if not kept.get("cohort") and cohort:
            kept["cohort"] = cohort
        event.query = ""
        event.filters = kept
    session.flush()


def delete_account_rows(session: Session, user_id: uuid.UUID) -> AccountDeleteRows:
    """사용자 행과 의견 글을 지운다(딸린 행은 CASCADE). 지표용 기록은 사람 번호를 비우고 이름·검색어를 지운다.
    없는 사용자면 LookupError."""
    user = session.get(User, user_id)
    if user is None:
        raise LookupError("사용자가 없습니다")
    files = session.scalar(sa.select(sa.func.count()).select_from(File).where(File.user_id == user_id)) or 0
    keys = _storage_keys(session, File.user_id == user_id)
    _strip_search_events(session, user)
    _count_only_sync_runs(session, user_id)
    feedback = session.execute(sa.delete(Feedback).where(Feedback.user_id == user_id)).rowcount or 0
    for model in METRIC_TABLES:
        session.execute(sa.update(model).where(model.user_id == user_id).values(user_id=None))
    session.execute(sa.delete(User).where(User.id == user_id))
    session.expire_all()  # 지운 행을 들고 있던 객체를 버린다(ORM을 거치지 않고 지웠으므로)
    return AccountDeleteRows(files=int(files), storage_keys=keys, feedback=int(feedback))


@dataclass
class EclassCounts:
    """eClass에서 가져온 데이터 개수(지우기 전 확인 화면과 지운 결과)."""

    connected: bool  # 저장한 eClass 토큰이 있는지
    terms: int
    courses: int
    assignments: int
    files: int  # eClass 제출물 첨부(파일 행)
    calendar_events: int
    artifacts: int  # 과목과 함께 지워지는 내 AI 결과물
    my_files_unlinked: int  # 과목 연결만 풀리는 내가 올린 파일
    storage_keys: list[str] = field(default_factory=list)


def _canvas_course_ids(user_id: uuid.UUID) -> sa.Select[tuple[uuid.UUID]]:
    return sa.select(Course.id).where(Course.user_id == user_id, Course.source == Source.CANVAS)


def eclass_counts(session: Session, user_id: uuid.UUID) -> EclassCounts:
    def count(model: type, *conditions: sa.ColumnElement[bool]) -> int:
        return int(session.scalar(sa.select(sa.func.count()).select_from(model).where(*conditions)) or 0)

    courses = _canvas_course_ids(user_id)
    canvas_terms = sa.select(Term.id).where(Term.user_id == user_id, Term.source == Source.CANVAS)
    connected = session.scalar(
        sa.select(sa.func.count()).select_from(LmsConnection)
        .where(LmsConnection.user_id == user_id, LmsConnection.token_ciphertext.is_not(None))
    )
    return EclassCounts(
        connected=bool(connected),
        terms=count(Term, Term.user_id == user_id, Term.source == Source.CANVAS),
        courses=count(Course, Course.user_id == user_id, Course.source == Source.CANVAS),
        assignments=count(Assignment, Assignment.course_id.in_(courses)),
        files=count(File, File.user_id == user_id, File.source == Source.CANVAS),
        calendar_events=count(CalendarEvent, CalendarEvent.user_id == user_id, CalendarEvent.source == Source.CANVAS),
        artifacts=count(Artifact, Artifact.user_id == user_id, Artifact.course_id.in_(courses), Artifact.project_id.is_(None)),
        my_files_unlinked=count(
            File, File.user_id == user_id, File.source != Source.CANVAS,
            sa.or_(File.course_id.in_(courses), File.term_id.in_(canvas_terms)),
        ),
    )


def delete_eclass_rows(session: Session, user_id: uuid.UUID) -> EclassCounts:
    """eClass에서 가져온 행과 eClass 연결을 지운다. 내가 올린 파일은 남기고 과목 연결만 푼다. 지운 개수를 돌려준다."""
    counts = eclass_counts(session, user_id)
    courses = _canvas_course_ids(user_id)
    canvas_terms = sa.select(Term.id).where(Term.user_id == user_id, Term.source == Source.CANVAS)
    counts.storage_keys = _storage_keys(session, sa.and_(File.user_id == user_id, File.source == Source.CANVAS))

    # 내가 올린 파일: 외래키 SET NULL로도 풀리지만, 주차 번호도 함께 비우려고 먼저 직접 푼다
    session.execute(
        sa.update(File)
        .where(File.user_id == user_id, File.source != Source.CANVAS, File.course_id.in_(courses))
        .values(course_id=None, week_no=None, module_item_id=None)
    )
    session.execute(
        sa.update(File)
        .where(File.user_id == user_id, File.source != Source.CANVAS, File.term_id.in_(canvas_terms))
        .values(term_id=None)
    )
    # 프로젝트에도 속한 AI 결과물은 과목 연결만 푼다(과목만 있는 결과물은 과목과 함께 지워진다)
    session.execute(
        sa.update(Artifact)
        .where(Artifact.user_id == user_id, Artifact.course_id.in_(courses), Artifact.project_id.is_not(None))
        .values(course_id=None)
    )
    # 지우는 eClass 제출물에서 고른 탐색 실험 힌트 구절. 과제 행은 남기고(파일 연결은 외래키 SET NULL로 풀려 진행 중인 과제는
    # 다음 정리 때 취소됨) 구절과 주차만 비운다. 실험 지표는 search_events에 있어 영향이 없다
    canvas_files = sa.select(File.id).where(File.user_id == user_id, File.source == Source.CANVAS)
    session.execute(
        sa.update(SearchTask)
        .where(SearchTask.user_id == user_id, SearchTask.file_id.in_(canvas_files))
        .values(hint="", week_no=None)
    )
    # 동기화 기록에 남은 과목·학기 이름과 eClass 번호(행과 개수는 남김)
    _count_only_sync_runs(session, user_id)
    session.execute(sa.delete(File).where(File.user_id == user_id, File.source == Source.CANVAS))
    session.execute(sa.delete(CalendarEvent).where(CalendarEvent.user_id == user_id, CalendarEvent.source == Source.CANVAS))
    session.execute(sa.delete(Course).where(Course.user_id == user_id, Course.source == Source.CANVAS))
    session.execute(sa.delete(Term).where(Term.user_id == user_id, Term.source == Source.CANVAS))
    session.execute(sa.delete(LmsConnection).where(LmsConnection.user_id == user_id))
    session.expire_all()
    return counts
