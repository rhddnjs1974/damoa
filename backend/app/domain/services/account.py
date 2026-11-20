"""계정 지우기(탈퇴)와 eClass에서 가져온 데이터만 지우기(11/20 6번 묶음, 후보 5). DB 쪽 일만 한다.

실물(Vercel Blob, 내 PC 저장 폴더)을 지우는 일은 API(app/api/account.py purge_account)가 이 결과를 받아 한다.
commit은 호출한 쪽에서.

탈퇴(delete_account_rows, 11/19 결정: 계정·올린 파일·Blob 실물을 실제로 지우고 지표용 기록은 사람 번호만 비워 남김)
- users 행을 지운다. 사용자에 딸린 표는 외래키 ON DELETE CASCADE로 함께 지워진다(학기·과목·과제·제출물·파일·본문·
  유사 쌍·AI 결과물·문제 풀이·프로젝트·포트폴리오 항목·공개 프로필·달력 일정·eClass 연결).
- 지표용 기록(sync_runs, classification_events, search_events, ai_usage_logs, event_logs)은 외래키가 ON DELETE SET NULL이라
  사람 번호만 비고 남는다(앞의 셋은 마이그레이션 d2e3f4a5b6c7에서 바꿈). 외래키 설정과 상관없이 남도록 지우기 전에 직접 비운다.
  검색 기록의 검색어(query)와 필터는 본인이 쓴 글이라 함께 비운다(검색 성공률·소요 시간 계산에는 쓰지 않음).

eClass 데이터만 지우기(delete_eclass_rows)
- 지우는 것: eClass 연결(저장한 토큰 포함), source=canvas인 학기·과목(과목에 딸린 주차·항목·과제·제출물·과목 관계는
  CASCADE), source=canvas인 파일(eClass 제출물 첨부), source=canvas인 달력 일정.
- 남기는 것: 내가 올린 파일(files.course_id·term_id·module_item_id는 SET NULL이라 과목 연결만 풀림. week_no도 함께 비움),
  내가 넣은 달력 일정(과목 연결만 풀림), 프로젝트(과목 연결만 풀림), 지표용 기록.
- AI 결과물(artifacts)은 과목이 지워지면 CASCADE로 함께 지워진다(과목 또는 프로젝트 중 하나는 있어야 하는 표). 프로젝트에도
  속한 결과물은 과목 연결만 풀어 남긴다. 지우기 전에 몇 개가 지워지는지 eclass_counts로 화면에 보인다.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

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
    File,
    LmsConnection,
    SearchEvent,
    Source,
    SyncRun,
    Term,
    User,
)

__all__ = [
    "AccountDeleteRows",
    "EclassCounts",
    "delete_account_rows",
    "delete_eclass_rows",
    "eclass_counts",
]

# 지표용 기록: 탈퇴해도 사람 번호만 비워 남긴다
METRIC_TABLES = (SyncRun, ClassificationEvent, SearchEvent, AiUsageLog, EventLog)


@dataclass
class AccountDeleteRows:
    files: int  # 지운 files 행 수(옛 판·eClass 제출물 포함)
    storage_keys: list[str] = field(default_factory=list)  # 지운 행이 쓰던 실물 키(blob: 꼴과 내 PC 저장 꼴이 섞임)


def _storage_keys(session: Session, condition: sa.ColumnElement[bool]) -> list[str]:
    keys = session.scalars(sa.select(File.storage_key).where(condition, File.storage_key.is_not(None)).distinct()).all()
    return sorted(k for k in keys if k)


def delete_account_rows(session: Session, user_id: uuid.UUID) -> AccountDeleteRows:
    """사용자 행을 지운다(딸린 행은 CASCADE). 지표용 기록은 사람 번호만 비운다. 없는 사용자면 LookupError."""
    if session.get(User, user_id) is None:
        raise LookupError("사용자가 없습니다")
    files = session.scalar(sa.select(sa.func.count()).select_from(File).where(File.user_id == user_id)) or 0
    keys = _storage_keys(session, File.user_id == user_id)
    # 검색어는 본인이 직접 쓴 글이라 사람 번호와 함께 비운다(검색 성공률·소요 시간은 남음)
    session.execute(sa.update(SearchEvent).where(SearchEvent.user_id == user_id).values(query="", filters={}))
    for model in METRIC_TABLES:
        session.execute(sa.update(model).where(model.user_id == user_id).values(user_id=None))
    session.execute(sa.delete(User).where(User.id == user_id))
    session.expire_all()  # 지운 행을 들고 있던 객체를 버린다(ORM을 거치지 않고 지웠으므로)
    return AccountDeleteRows(files=int(files), storage_keys=keys)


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
    session.execute(sa.delete(File).where(File.user_id == user_id, File.source == Source.CANVAS))
    session.execute(sa.delete(CalendarEvent).where(CalendarEvent.user_id == user_id, CalendarEvent.source == Source.CANVAS))
    session.execute(sa.delete(Course).where(Course.user_id == user_id, Course.source == Source.CANVAS))
    session.execute(sa.delete(Term).where(Term.user_id == user_id, Term.source == Source.CANVAS))
    session.execute(sa.delete(LmsConnection).where(LmsConnection.user_id == user_id))
    session.expire_all()
    return counts
