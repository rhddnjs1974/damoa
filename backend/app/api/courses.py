"""학기별 과목 목록 API.

GET /api/terms  학기(최근 학기 먼저) → 과목. 연도를 모르는 학기("기본 학기")와 학기 없는 과목은 맨 뒤.
과목마다 과제·주차 개수와, 과제·주차를 한 번이라도 가져왔는지(details_synced)를 함께 준다.
details_synced가 False면 개수 0은 "없음"이 아니라 "아직 안 가져옴"이다(이번 학기만 동기화한 경우).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import get_lms
from app.api.files import FileOut, file_out
from app.db import get_session
from app.domain.models import (
    Assignment,
    Course,
    CourseModule,
    File,
    LmsConnection,
    ModuleItem,
    Submission,
    SyncRun,
    SyncStatus,
    Term,
    User,
    utcnow,
)
from app.domain.normalize import UNKNOWN_TERM_SORT_KEY, pick_current_term

router = APIRouter(tags=["courses"])

NO_TERM_NAME = "학기 정보 없음"


class CourseOut(BaseModel):
    id: uuid.UUID
    name: str
    section: str | None
    course_code: str | None
    lms_state: str | None
    assignment_count: int
    module_count: int
    details_synced: bool


class TermOut(BaseModel):
    id: uuid.UUID | None  # None = 학기 없는 과목 묶음
    name: str
    year: int | None
    season: str | None
    is_current: bool
    courses: list[CourseOut]


class TermsOut(BaseModel):
    terms: list[TermOut]
    course_count: int


def _synced_course_ids(session: Session, user: User) -> set[str]:
    """과제·주차 단계를 성공적으로 거친 적이 있는 과목의 LMS id.

    실패(FAILED)한 실행도 본다. 과목 단위로 commit하므로, 도중에 인증이 만료돼도 앞서 끝난 과목은
    저장돼 있고 details.courses에 그 과목들만 들어 있다.
    """
    rows = session.scalars(
        sa.select(SyncRun.details).where(SyncRun.user_id == user.id, SyncRun.status != SyncStatus.RUNNING)
    ).all()
    synced: set[str] = set()
    for details in rows:
        for course in (details or {}).get("courses", []):
            if course.get("assignment_count") is not None or course.get("module_count") is not None:
                synced.add(str(course.get("external_id")))
    return synced


def _counts(session: Session, column: Any, model: Any, user: User) -> dict[uuid.UUID, int]:
    query = (
        sa.select(column, sa.func.count())
        .select_from(model)
        .join(Course, Course.id == column)
        .where(Course.user_id == user.id)
        .group_by(column)
    )
    return {course_id: count for course_id, count in session.execute(query).all()}


@router.get("/terms", response_model=TermsOut)
def list_terms(
    session: Session = Depends(get_session),
    lms: tuple[User, LmsConnection] = Depends(get_lms),
) -> TermsOut:
    user, _ = lms
    terms = session.scalars(sa.select(Term).where(Term.user_id == user.id)).all()
    courses = session.scalars(sa.select(Course).where(Course.user_id == user.id).order_by(Course.name)).all()
    assignment_counts = _counts(session, Assignment.course_id, Assignment, user)
    module_counts = _counts(session, CourseModule.course_id, CourseModule, user)
    synced = _synced_course_ids(session, user)

    current = pick_current_term([(t.id, t.start_at, t.end_at, t.sort_key) for t in terms], utcnow())

    by_term: dict[uuid.UUID | None, list[CourseOut]] = {}
    for course in courses:
        by_term.setdefault(course.term_id, []).append(
            CourseOut(
                id=course.id,
                name=course.name,
                section=course.section,
                course_code=course.course_code,
                lms_state=course.lms_state,
                assignment_count=assignment_counts.get(course.id, 0),
                module_count=module_counts.get(course.id, 0),
                details_synced=(course.external_id or "") in synced,
            )
        )

    # 최근 학기 먼저, 연도를 모르는 학기는 그 뒤, 학기 없는 과목은 맨 끝
    ordered = sorted(terms, key=lambda t: (t.sort_key == UNKNOWN_TERM_SORT_KEY, -t.sort_key, t.name))
    out = [
        TermOut(
            id=t.id,
            name=t.name,
            year=t.year,
            season=str(t.season) if t.season is not None else None,
            is_current=t.id == current,
            courses=by_term[t.id],
        )
        for t in ordered
        if by_term.get(t.id)
    ]
    if by_term.get(None):
        out.append(TermOut(id=None, name=NO_TERM_NAME, year=None, season=None, is_current=False, courses=by_term[None]))
    return TermsOut(terms=out, course_count=len(courses))


# ---------------------------------------------------------------------------
# 과목 상세: 주차별 eClass 항목·내 파일, 과제
# ---------------------------------------------------------------------------


class ItemOut(BaseModel):
    title: str
    kind: str


class WeekOut(BaseModel):
    week_no: int
    module_names: list[str]
    items: list[ItemOut]
    files: list[FileOut]


class SectionOut(BaseModel):
    """주차 번호가 없는 모듈(예: "lecture notes")."""

    name: str
    items: list[ItemOut]


class AssignmentOut(BaseModel):
    id: uuid.UUID
    title: str
    due_at: datetime | None
    state: str | None
    submitted_at: datetime | None
    html_url: str | None


class CourseDetailOut(BaseModel):
    id: uuid.UUID
    name: str
    term_name: str | None
    is_current: bool
    weeks: list[WeekOut]
    sections: list[SectionOut]
    unweeked_files: list[FileOut]
    assignments: list[AssignmentOut]


@router.get("/courses/{course_id}", response_model=CourseDetailOut)
def course_detail(
    course_id: uuid.UUID,
    session: Session = Depends(get_session),
    lms: tuple[User, LmsConnection] = Depends(get_lms),
) -> CourseDetailOut:
    user, _ = lms
    course = session.get(Course, course_id)
    if course is None or course.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "과목이 없습니다"})
    term = session.get(Term, course.term_id) if course.term_id is not None else None
    terms = session.scalars(sa.select(Term).where(Term.user_id == user.id)).all()
    current = pick_current_term([(t.id, t.start_at, t.end_at, t.sort_key) for t in terms], utcnow())

    weeks: dict[int, WeekOut] = {}

    def week(no: int) -> WeekOut:
        if no not in weeks:
            weeks[no] = WeekOut(week_no=no, module_names=[], items=[], files=[])
        return weeks[no]

    sections: list[SectionOut] = []
    modules = session.scalars(
        sa.select(CourseModule).where(CourseModule.course_id == course.id).order_by(CourseModule.position)
    ).all()
    for module in modules:
        items = session.scalars(
            sa.select(ModuleItem).where(ModuleItem.module_id == module.id).order_by(ModuleItem.position)
        ).all()
        if module.week_no is not None:
            week(module.week_no).module_names.append(module.name)
        loose: list[ItemOut] = []
        for item in items:
            out = ItemOut(title=item.title, kind=str(item.kind))
            target = item.week_no if item.week_no is not None else module.week_no
            if target is not None:
                week(target).items.append(out)
            else:
                loose.append(out)
        if module.week_no is None and loose:
            sections.append(SectionOut(name=module.name, items=loose))

    unweeked: list[FileOut] = []
    files = session.scalars(
        sa.select(File)
        .where(File.user_id == user.id, File.course_id == course.id, File.superseded_by_id.is_(None))
        .order_by(File.created_at.desc())
    ).all()
    for file in files:
        if file.week_no is not None:
            week(file.week_no).files.append(file_out(session, file))
        else:
            unweeked.append(file_out(session, file))

    assignments = session.scalars(
        sa.select(Assignment).where(Assignment.course_id == course.id).order_by(Assignment.due_at.is_(None), Assignment.due_at)
    ).all()
    subs = {
        s.assignment_id: s
        for s in session.scalars(
            sa.select(Submission).where(
                Submission.user_id == user.id, Submission.assignment_id.in_([a.id for a in assignments])
            )
        ).all()
    }
    return CourseDetailOut(
        id=course.id,
        name=course.name,
        term_name=term.name if term is not None else None,
        is_current=term is not None and term.id == current,
        weeks=[weeks[k] for k in sorted(weeks)],
        sections=sections,
        unweeked_files=unweeked,
        assignments=[
            AssignmentOut(
                id=a.id,
                title=a.title,
                due_at=a.due_at,
                state=str(subs[a.id].state) if a.id in subs else None,
                submitted_at=subs[a.id].submitted_at if a.id in subs else None,
                html_url=a.html_url,
            )
            for a in assignments
        ],
    )
