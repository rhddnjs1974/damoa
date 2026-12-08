"""학기별 과목 목록 API.

GET /api/terms  학기(최근 학기 먼저) → 과목. 연도를 모르는 학기("기본 학기")와 학기 없는 과목은 맨 뒤.
11/26: terms에는 수업 과목만 넣고, 직접 만든 프로젝트 과목은 projects에 따로 준다(학교 프로젝트 먼저, 이름 순).
과목 고르기(파일 옮기기·판단 창)가 두 목록을 함께 보인다.
과목마다 과제·주차 개수와, 과제·주차를 한 번이라도 가져왔는지(details_synced)를 함께 준다.
details_synced가 False면 개수 0은 "없음"이 아니라 "아직 안 가져옴"이다(이번 학기만 동기화한 경우).

GET /api/courses/{id}  과목 화면(11/19 4번 묶음, 결정 6: 주차 화면이 첫 화면). 주차마다 기간·이번 주·시험 주
(이름 규칙, services/course_weeks.py), eClass 항목과 항목에 붙인 내 필기, 내 파일. 과제마다 마감 주차와 내가 붙인 파일.
PUT    /api/files/{id}/module-item              내 필기를 강의안 항목에 붙이기·떼기(팀원 피드백 6-3)
POST   /api/assignments/{id}/files              과제에 내 파일 붙이기(팀원 피드백 6-2)
DELETE /api/assignments/{id}/files/{file_id}    떼기
"""

from __future__ import annotations

import uuid
from pathlib import Path
from datetime import date, datetime
from typing import Any, Literal

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.collections import (
    COLLECTION_TYPE_LABEL,
    CollectionOut,
    RelatedCourseOut,
    list_collections,
    related_courses,
)
from app.api.deps import AdapterFactory, get_adapter_factory, get_lms, get_storage_dir
from app.config import settings
from app.integrations import blob_store
from app.integrations.lms.base import LmsAuthError
from app.api.files import FileOut, file_out, preview_of
from app.db import get_session
from app.domain.classify.loader import term_windows
from app.domain.models import (
    Assignment,
    AssignmentFile,
    CollectionFile,
    Course,
    CourseKind,
    CourseModule,
    File,
    FileOrigin,
    FileText,
    LmsConnection,
    MaterialKind,
    ModuleItem,
    Project,
    ProjectFile,
    ProjectScope,
    Submission,
    SubmissionFile,
    SyncRun,
    SyncStatus,
    Term,
    User,
    utcnow,
)
from app.domain.normalize import UNKNOWN_TERM_SORT_KEY, pick_current_term
from app.domain.services.attachments import (
    AttachError,
    attach_to_assignment,
    attach_to_item,
    detach_from_assignment,
    detach_from_item,
)
from app.domain.services.course_weeks import (
    default_week_count,
    exam_label,
    today_kst,
    week_of_moment,
    week_range,
    week_start_of,
)
from app.domain.services import lecture_materials
from app.domain.services.course_focus import course_focus
from app.domain.services.material_kind import kind_of, kinds_for
from app.domain.services.metrics import log_event
from app.domain.services.portfolio import template_for
from app.domain.services.submissions import is_submitted
from app.domain.services.timeline import credit_of, is_restricted, term_label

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


class ProjectCourseOut(BaseModel):
    """직접 만든 프로젝트 과목(11/26)."""

    id: uuid.UUID  # 과목 id(과목 화면·파일 옮기기에 쓴다)
    name: str
    project_id: uuid.UUID
    scope: str  # SCHOOL / EXTERNAL
    status: str  # 프로젝트 상태(PLANNED / IN_PROGRESS / COMPLETED / ARCHIVED)
    # 12/8 모음을 프로젝트로 합침: 종류(예전 모음 종류 포함), 포트폴리오에 넣었는지
    kind: str = "TEAM_PROJECT"
    kind_label: str = ""
    in_portfolio: bool = True


class TermsOut(BaseModel):
    terms: list[TermOut]
    course_count: int  # 수업 과목 수
    projects: list[ProjectCourseOut] = []
    collections: list[CollectionOut] = []  # 11/29 모음(app/api/collections.py)


def project_courses(session: Session, user: User) -> list[ProjectCourseOut]:
    rows = session.execute(
        sa.select(Course, Project)
        .join(Project, Project.course_id == Course.id)
        .where(Course.user_id == user.id, Course.kind == CourseKind.PROJECT, Project.user_id == user.id)
    ).all()
    out = [
        ProjectCourseOut(
            id=c.id, name=c.name, project_id=p.id, scope=str(c.project_scope or ProjectScope.EXTERNAL), status=str(p.status),
            kind=str(p.kind), kind_label=template_for(p).name, in_portfolio=bool(p.in_portfolio),
        )
        for c, p in rows
    ]
    return sorted(out, key=lambda r: (r.scope != ProjectScope.SCHOOL, r.name))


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


def _restricted_course_ids(session: Session, user: User) -> set[str]:
    """동기화 기록에 '접근 제한'으로 남은 과목의 LMS id. 이름·학기를 안 뒤에 eClass가 막은 과목도 여기로 안다."""
    rows = session.scalars(
        sa.select(SyncRun.details).where(SyncRun.user_id == user.id, SyncRun.status != SyncStatus.RUNNING)
    ).all()
    return {
        str(c.get("external_id")) for d in rows for c in (d or {}).get("courses", []) if c.get("access_restricted")
    }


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
    courses = session.scalars(
        sa.select(Course).where(Course.user_id == user.id, Course.kind == CourseKind.LECTURE).order_by(Course.name)
    ).all()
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
    return TermsOut(terms=out, course_count=len(courses), projects=project_courses(session, user),
                    collections=list_collections(session, user))


# ---------------------------------------------------------------------------
# 과목 상세: 주차별 eClass 항목·내 파일, 과제
# ---------------------------------------------------------------------------


class ItemOut(BaseModel):
    id: uuid.UUID | None = None  # 강의안 항목 id(내 필기 붙이기에 씀)
    title: str
    kind: str
    html_url: str | None = None  # eClass에서 열기(서명 없는 화면 주소)
    # 12/8 eClass(LearningX) 강의 항목의 내용 종류(mp4, pdf, …)와 학교가 준 출석 상태·기간(module_items.attendance)
    content_type: str | None = None
    attendance: str | None = None  # attendance | late | absent | none
    due_at: str | None = None
    late_at: str | None = None
    duration: float | None = None
    notes: list[FileOut] = []  # 이 항목에 붙인 내 필기(11/19). 주차의 files에는 다시 넣지 않는다


# 데이터가 없어도 그리는 주차 뒤로, 과제 마감만으로 주차 칸을 만드는 상한(학기 한참 뒤 마감 과제가 주차를 늘리지 않게).
# 과제의 마감 주차(AssignmentOut.week_no)도 같은 상한을 쓴다. 넘으면 주차 없음(칸 없는 주차를 카드에 적지 않게)
MAX_ASSIGNMENT_WEEK = 20


class WeekOut(BaseModel):
    week_no: int
    module_names: list[str]
    items: list[ItemOut]
    files: list[FileOut]
    # 11/19 4번 묶음: 기간(한국 날짜, 그 주 월~일. 학기 기준일을 모르면 없음), 이번 주, 시험 주(이름 규칙으로 추정)
    start_date: date | None = None
    end_date: date | None = None
    is_current: bool = False
    exam: str | None = None  # '중간고사' / '기말고사'
    exam_reason: str | None = None  # 어디서 그렇게 봤는지(예: "과제 '중간고사' 마감")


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
    # 11/16 A안: 점수(결정: 그대로 표시)와 그 제출에 붙은 파일
    points_possible: float | None = None
    score: float | None = None
    grade: str | None = None
    late: bool = False
    missing: bool = False
    submitted: bool = False  # 낸 과제인지(채점만 되고 낸 적 없는 것은 아님, submissions.is_submitted)
    files: list[FileOut] = []
    week_no: int | None = None  # 마감일이 학기 몇 주차인지(11/19, 학기 기준일을 모르거나 마감이 없으면 없음)
    attached: list[FileOut] = []  # 내가 붙인 파일(11/19, eClass 제출 파일 files와 따로)


class CourseDetailOut(BaseModel):
    id: uuid.UUID
    name: str
    # 11/26 과목 종류. 프로젝트 과목이면 주차 없이 자료 목록(unweeked_files)만 채우고, 포트폴리오 내용은
    # /api/projects/{project_id}로 읽고 고친다
    kind: str = "LECTURE"
    project_id: uuid.UUID | None = None
    project_scope: str | None = None
    # 11/29 모음이면 종류(STUDY 등)와 그 이름. 모음도 주차 없이 자료 목록만 채운다
    collection_type: str | None = None
    collection_type_label: str | None = None
    term_name: str | None
    is_current: bool
    # 11/16 A안
    term_id: uuid.UUID | None = None
    term_label: str = "학기 없음"
    term_year: int | None = None
    is_past: bool = False
    is_credit: bool | None = None
    credit_by: str = "unknown"
    restricted: bool = False
    html_url: str | None = None
    details_synced: bool = True
    upload_count: int = 0
    # 12/6 eClass 강의 자료: 받아 둔 수, 이 과목 주차에 LearningX 강의 항목이 있어 가져올 수 있는지
    lecture_material_count: int = 0
    lecture_source: bool = False
    current_term_year: int | None = None  # 'N년 전' 계산용(이번 학기의 연도)
    today: date | None = None  # 서버가 본 오늘(한국 날짜). 화면이 '이번 주'·마감 지남을 같은 기준으로 본다
    weeks: list[WeekOut]
    sections: list[SectionOut]
    unweeked_files: list[FileOut]
    assignments: list[AssignmentOut]
    # 11/28 최재원 결정 '여러 곳에 속하게': 파일은 원래 과목에 두고 프로젝트에도 보인다(연결은 project_files).
    # linked_files: 프로젝트 과목 화면에서, 다른 과목에 있는 파일 중 이 프로젝트에 연결한 것(원래 과목 이름은 course_name)
    # file_projects: 수업 과목 화면에서, 이 과목 파일이 연결된 프로젝트(파일 id → 프로젝트들)
    linked_files: list[FileOut] = []
    file_projects: dict[str, list[ProjectRefOut]] = {}
    # 12/2 모음과 과목 연결. 모음 화면: linked_files에 '모음에도 넣은' 과목 파일, related_courses에 관련 과목.
    # 수업 과목·프로젝트 화면: file_collections에 이 과목 파일이 들어간 모음(파일 id → 모음들)
    related_courses: list[RelatedCourseOut] = []
    file_collections: dict[str, list[CollectionRefOut]] = {}
    note_assignments: bool = False  # 12/8 '과제 포함'(노트에 과제물도 넣는지)


class ProjectRefOut(BaseModel):
    project_id: uuid.UUID
    course_id: uuid.UUID
    name: str


class CollectionRefOut(BaseModel):
    course_id: uuid.UUID
    name: str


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
    is_project = course.kind == CourseKind.PROJECT
    user_made = course.is_user_made  # 프로젝트 과목·모음(11/29): 주차·eClass 없음
    project_id = (
        session.scalar(sa.select(Project.id).where(Project.course_id == course.id, Project.user_id == user.id))
        if is_project else None
    )

    now = utcnow()
    today = today_kst(now)
    window = term_windows(list(terms)).get(term.id) if term is not None else None
    first_week = week_start_of(window)
    weeks: dict[int, WeekOut] = {}

    def week(no: int) -> WeekOut:
        if no not in weeks:
            span = week_range(first_week, no)
            weeks[no] = WeekOut(
                week_no=no, module_names=[], items=[], files=[],
                start_date=span.start if span else None, end_date=span.end if span else None,
                is_current=span is not None and span.start <= today <= span.end,
            )
        return weeks[no]

    def mark_exam(no: int | None, text: str, reason: str) -> None:
        label = exam_label(text)
        if label is not None and no is not None and no in weeks and weeks[no].exam is None:
            weeks[no].exam, weeks[no].exam_reason = label, reason

    # 학기 기준일을 알면 데이터가 없어도 정규 학기 16주(계절학기 8주)를 그린다(주차 칸에 바로 놓을 수 있게)
    for no in range(1, default_week_count(term.season if term is not None else None, first_week) + 1):
        week(no)

    sections: list[SectionOut] = []
    item_outs: dict[uuid.UUID, ItemOut] = {}
    modules = session.scalars(
        sa.select(CourseModule).where(CourseModule.course_id == course.id).order_by(CourseModule.position)
    ).all()
    for module in modules:
        items = session.scalars(
            sa.select(ModuleItem).where(ModuleItem.module_id == module.id).order_by(ModuleItem.position)
        ).all()
        if module.week_no is not None:
            week(module.week_no).module_names.append(module.name)
            mark_exam(module.week_no, module.name, f"주차 이름 '{module.name}'")
        loose: list[ItemOut] = []
        for item in items:
            att = item.attendance or {}
            out = ItemOut(id=item.id, title=item.title, kind=str(item.kind), html_url=item.html_url,
                          content_type=att.get("type"), attendance=att.get("status"), due_at=att.get("due_at"),
                          late_at=att.get("late_at"), duration=att.get("duration"))
            item_outs[item.id] = out
            target = item.week_no if item.week_no is not None else module.week_no
            if target is not None:
                week(target).items.append(out)
                mark_exam(target, item.title, f"항목 '{item.title}'")
            else:
                loose.append(out)
        if module.week_no is None and loose:
            sections.append(SectionOut(name=module.name, items=loose))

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
    due_week = {a.id: week_of_moment(first_week, a.due_at) for a in assignments}
    for a in assignments:
        no = due_week[a.id]
        if no is not None and no <= MAX_ASSIGNMENT_WEEK:
            week(no)
            mark_exam(no, a.title, f"과제 '{a.title}' 마감")
    # 과제에 내가 붙인 파일(11/19). 옛 판이 된 파일은 화면에서만 거른다(연결은 지우지 않음)
    attached: dict[uuid.UUID, list[FileOut]] = {}
    if assignments:
        rows = session.execute(
            sa.select(AssignmentFile.assignment_id, File)
            .join(File, File.id == AssignmentFile.file_id)
            .where(
                AssignmentFile.assignment_id.in_([a.id for a in assignments]),
                AssignmentFile.user_id == user.id,
                File.user_id == user.id,
                File.superseded_by_id.is_(None),
            )
            .order_by(File.filename)
        ).all()
        for assignment_id, f in rows:
            attached.setdefault(assignment_id, []).append(file_out(session, f))
    # 제출물에 붙은 파일은 그 과제 아래에 보인다(주차 목록에는 내가 올린 자료만)
    files_of_sub: dict[uuid.UUID, list[FileOut]] = {}
    linked: set[uuid.UUID] = set()
    if subs:
        rows = session.execute(
            sa.select(SubmissionFile.submission_id, File)
            .join(File, File.id == SubmissionFile.file_id)
            .where(SubmissionFile.submission_id.in_([s.id for s in subs.values()]), File.user_id == user.id)
            .order_by(File.filename)
        ).all()
        for sub_id, f in rows:
            linked.add(f.id)
            files_of_sub.setdefault(sub_id, []).append(file_out(session, f))

    unweeked: list[FileOut] = []
    files = session.scalars(
        sa.select(File)
        .where(File.user_id == user.id, File.course_id == course.id, File.superseded_by_id.is_(None))
        .order_by(File.created_at.desc())
    ).all()
    # 지금 제출본에 붙지 않은 eClass 제출 파일(다시 내기 전 파일)은 보이지 않는다. eClass에서 다시 받을 수 없어 열리지 않음
    orphans = set(
        session.scalars(
            sa.select(File.id).where(
                File.user_id == user.id, File.course_id == course.id, File.origin == FileOrigin.LMS_SUBMISSION,
                ~sa.exists().where(SubmissionFile.file_id == File.id),
            )
        ).all()
    )
    upload_count = 0
    material_count = 0  # 12/6 eClass에서 받은 강의 자료 수
    kinds = kinds_for(session, files)  # 12/2 자료 종류(한 번에 추론)
    # 12/2 칸반 카드 미리보기(본문 앞 400자만 읽어 다듬음)
    previews = {
        fid: preview_of(head) for fid, head in session.execute(
            sa.select(FileText.file_id, sa.func.substr(FileText.text, 1, 400))
            .where(FileText.file_id.in_([f.id for f in files]))
        ).all()
    } if files else {}
    for file in files:
        if file.id in linked or file.id in orphans:
            continue
        upload_count += file.origin not in (FileOrigin.LMS_SUBMISSION, FileOrigin.LMS_MATERIAL)
        material_count += file.origin == FileOrigin.LMS_MATERIAL
        out = file_out(session, file, kinds.get(file.id), previews.get(file.id))
        if file.module_item_id is not None and file.module_item_id in item_outs:
            # 강의안 항목에 붙인 파일(내 필기, 12/2부터 강의안 원본도)은 그 항목 바로 아래에(주차 칸에 한 번 더 넣지 않는다)
            item_outs[file.module_item_id].notes.append(out)
        elif file.week_no is not None and not user_made:
            week(file.week_no).files.append(out)
        else:
            unweeked.append(out)

    linked_files: list[FileOut] = []
    file_projects: dict[str, list[ProjectRefOut]] = {}
    if is_project and project_id is not None:
        rows = session.scalars(
            sa.select(File).join(ProjectFile, ProjectFile.file_id == File.id)
            .where(ProjectFile.project_id == project_id, File.user_id == user.id,
                   sa.or_(File.course_id.is_(None), File.course_id != course.id))
            .order_by(ProjectFile.position, File.created_at)
        ).all()
        linked_files = [file_out(session, f) for f in rows]
    if files:
        # 프로젝트 과목의 파일도 다른 프로젝트에 연결할 수 있다(11/28 스테이징 확인에서 찾음: 이름표가 안 보였음). 자기 자신은 뺀다
        refs = session.execute(
            sa.select(ProjectFile.file_id, Project.id, Project.course_id, Course.name)
            .join(Project, Project.id == ProjectFile.project_id).join(Course, Course.id == Project.course_id)
            .where(Project.user_id == user.id, ProjectFile.file_id.in_([f.id for f in files]),
                   Project.course_id != course.id)
        ).all()
        for fid, pid, cid, name in refs:
            file_projects.setdefault(str(fid), []).append(ProjectRefOut(project_id=pid, course_id=cid, name=name))
    is_collection = course.kind == CourseKind.COLLECTION
    related: list[RelatedCourseOut] = []
    file_collections: dict[str, list[CollectionRefOut]] = {}
    if is_collection:
        rows = session.scalars(
            sa.select(File).join(CollectionFile, CollectionFile.file_id == File.id)
            .where(CollectionFile.collection_id == course.id, File.user_id == user.id, File.superseded_by_id.is_(None))
            .order_by(CollectionFile.created_at)
        ).all()
        linked_files = [file_out(session, f) for f in rows]
        related = related_courses(session, user, course)
    elif is_project:
        related = related_courses(session, user, course)  # 12/8 모음에서 옮긴 프로젝트의 관련 과목
    if not is_collection and files:
        crefs = session.execute(
            sa.select(CollectionFile.file_id, Course.id, Course.name).join(Course, Course.id == CollectionFile.collection_id)
            .where(CollectionFile.user_id == user.id, CollectionFile.file_id.in_([f.id for f in files]))
            .order_by(Course.name)
        ).all()
        for fid, cid, name in crefs:
            file_collections.setdefault(str(fid), []).append(CollectionRefOut(course_id=cid, name=name))

    credit, credit_by = credit_of(course)
    details_synced = (course.external_id or "") in _synced_course_ids(session, user)
    current_sort = next((t.sort_key for t in terms if t.id == current), None)
    return CourseDetailOut(
        id=course.id,
        name=course.name,
        kind=str(course.kind),
        project_id=project_id,
        project_scope=str(course.project_scope) if course.project_scope is not None else None,
        collection_type=str(course.collection_type) if course.collection_type is not None else None,
        collection_type_label=COLLECTION_TYPE_LABEL[course.collection_type] if course.collection_type is not None else None,
        term_name=term.name if term is not None else None,
        is_current=term is not None and term.id == current,
        term_id=course.term_id,
        term_label=term_label(term),
        term_year=term.year if term is not None else None,
        is_past=term is not None and current_sort is not None and term.id != current and term.sort_key < current_sort,
        is_credit=credit,
        credit_by=credit_by,
        restricted=not user_made and (is_restricted(course) or (
            not details_synced and (course.external_id or "") in _restricted_course_ids(session, user)
        )),
        html_url=course.html_url,
        details_synced=details_synced or user_made,  # 프로젝트 과목·모음은 eClass에서 가져올 것이 없다
        upload_count=upload_count,
        lecture_material_count=material_count,
        lecture_source=not user_made and lecture_materials.has_lecture_tools(session, course),
        current_term_year=next((t.year for t in terms if t.id == current), None),
        today=today,
        weeks=[weeks[k] for k in sorted(weeks)],
        sections=sections,
        unweeked_files=unweeked,
        linked_files=linked_files,
        file_projects=file_projects,
        related_courses=related,
        file_collections=file_collections,
        note_assignments=bool(course.note_assignments),
        assignments=[
            AssignmentOut(
                id=a.id,
                title=a.title,
                due_at=a.due_at,
                state=str(subs[a.id].state) if a.id in subs else None,
                submitted_at=subs[a.id].submitted_at if a.id in subs else None,
                html_url=a.html_url,
                points_possible=a.points_possible,
                score=subs[a.id].score if a.id in subs else None,
                grade=subs[a.id].grade if a.id in subs else None,
                late=bool(subs[a.id].late) if a.id in subs else False,
                missing=bool(subs[a.id].missing) if a.id in subs else False,
                submitted=is_submitted(subs.get(a.id)),
                files=files_of_sub.get(subs[a.id].id, []) if a.id in subs else [],
                # 주차 칸과 같은 상한(MAX_ASSIGNMENT_WEEK). 넘는 마감은 칸이 없어 화면에서 사라지고, 그 카드에 놓으면
                # 그 주차로 올라가 파일 하나만 있는 엉뚱한 주차 줄이 생겼다
                week_no=due_week[a.id] if due_week[a.id] is not None and due_week[a.id] <= MAX_ASSIGNMENT_WEEK else None,
                attached=attached.get(a.id, []),
            )
            for a in assignments
        ],
    )


# ---------------------------------------------------------------------------
# 내 파일 붙이기(11/19 4번 묶음): 강의안 항목에 내 필기, 과제에 내 파일. 본인 것끼리만
# ---------------------------------------------------------------------------


def _attach_error(exc: AttachError) -> HTTPException:
    code = status.HTTP_404_NOT_FOUND if exc.not_found else status.HTTP_400_BAD_REQUEST
    return HTTPException(status_code=code, detail={"message": str(exc)})


class ItemAttachIn(BaseModel):
    module_item_id: uuid.UUID | None  # None이면 뗀다
    # 12/2 '강의안 올리기': 이 파일을 그 항목의 강의안 원본으로 붙인다(자료 종류를 강의 자료로 고름). False면 지금처럼 내 필기
    as_lecture: bool = False


@router.put("/files/{file_id}/module-item", response_model=FileOut)
def set_module_item(
    file_id: uuid.UUID,
    body: ItemAttachIn,
    session: Session = Depends(get_session),
    lms: tuple[User, LmsConnection] = Depends(get_lms),
) -> FileOut:
    """내 필기를 강의안 항목에 붙인다. 파일은 그 항목의 과목·주차로 옮긴다(자동 분류 기록이 있으면 확정·고침으로 남음)."""
    user, _ = lms
    try:
        if body.module_item_id is None:
            file = detach_from_item(session, user, file_id)
        else:
            file = attach_to_item(session, user, file_id, body.module_item_id)
    except AttachError as exc:
        raise _attach_error(exc) from None
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"message": str(exc)}) from None
    if body.module_item_id is not None and body.as_lecture:
        _set_kind(session, user, file, MaterialKind.LECTURE, via="lecture_upload")
    return file_out(session, file)


class MaterialKindIn(BaseModel):
    kind: Literal["LECTURE", "NOTE", "ASSIGNMENT", "OTHER", "SUMMARY"] | None  # None이면 고른 값을 지우고 다시 추론


def _set_kind(session: Session, user: User, file: File, kind: MaterialKind | None, *, via: str) -> None:
    before = kind_of(session, file)
    file.material_kind = kind
    session.flush()
    after = kind_of(session, file)
    # 추론이 맞았는지 보려고 남긴다(파일 이름은 남기지 않음). auto_before: 바꾸기 전 값이 추론이었는지
    log_event(session, "material_kind.set", user_id=user.id, props={
        "before": str(before.kind), "after": str(after.kind), "auto_before": before.auto, "via": via,
    })
    session.commit()


@router.put("/files/{file_id}/material-kind", response_model=FileOut)
def set_material_kind(
    file_id: uuid.UUID,
    body: MaterialKindIn,
    session: Session = Depends(get_session),
    lms: tuple[User, LmsConnection] = Depends(get_lms),
) -> FileOut:
    """자료 종류를 고른다(12/2). 과목 화면의 세 구역 가운데 어디에 보일지가 바뀐다. 파일 자리(과목·주차)는 그대로."""
    user, _ = lms
    file = session.get(File, file_id)
    if file is None or file.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "파일이 없습니다"})
    _set_kind(session, user, file, MaterialKind(body.kind) if body.kind is not None else None, via="picker")
    return file_out(session, file)


class NoteIncludeIn(BaseModel):
    include: bool | None  # None이면 고른 값을 지우고 기본값(과제물은 과목의 '과제 포함', 나머지는 넣음)


@router.put("/files/{file_id}/note-include", response_model=FileOut)
def set_note_include(
    file_id: uuid.UUID,
    body: NoteIncludeIn,
    session: Session = Depends(get_session),
    lms: tuple[User, LmsConnection] = Depends(get_lms),
) -> FileOut:
    """12/8 자료 탭 '요약에 넣기' 체크. 노트는 다음 '새 자료로 고치기' 때 이 선택을 따른다(뺀 파일의 AI 문단은 지워짐)."""
    user, _ = lms
    file = session.get(File, file_id)
    if file is None or file.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "파일이 없습니다"})
    if file.note_include != body.include:
        file.note_include = body.include
        log_event(session, "note.include_set", user_id=user.id, props={
            "include": body.include, "kind": str(kind_of(session, file).kind)})
        session.commit()
    return file_out(session, file)


class NoteAssignmentsIn(BaseModel):
    on: bool


@router.put("/courses/{course_id}/note-assignments", response_model=NoteAssignmentsIn)
def set_note_assignments(
    course_id: uuid.UUID,
    body: NoteAssignmentsIn,
    session: Session = Depends(get_session),
    lms: tuple[User, LmsConnection] = Depends(get_lms),
) -> NoteAssignmentsIn:
    """12/8 과목마다 '과제 포함'(기본 꺼짐). 켜면 과제물도 노트에 넣는다(파일마다 직접 고른 값이 있으면 그것이 먼저)."""
    user, _ = lms
    course = session.get(Course, course_id)
    if course is None or course.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "과목이 없습니다"})
    if course.note_assignments != body.on:
        course.note_assignments = body.on
        log_event(session, "note.assignments_set", user_id=user.id, props={"on": body.on})
        session.commit()
    return NoteAssignmentsIn(on=course.note_assignments)


class AssignmentAttachIn(BaseModel):
    file_id: uuid.UUID


@router.post("/assignments/{assignment_id}/files", response_model=FileOut, status_code=status.HTTP_201_CREATED)
def attach_assignment_file(
    assignment_id: uuid.UUID,
    body: AssignmentAttachIn,
    session: Session = Depends(get_session),
    lms: tuple[User, LmsConnection] = Depends(get_lms),
) -> FileOut:
    """과제에 내 파일을 붙인다. 파일 자리(과목·주차)는 바꾸지 않는다. 이미 붙어 있으면 그대로."""
    user, _ = lms
    try:
        file = attach_to_assignment(session, user, body.file_id, assignment_id)
    except AttachError as exc:
        raise _attach_error(exc) from None
    return file_out(session, file)


@router.delete("/assignments/{assignment_id}/files/{file_id}", status_code=status.HTTP_204_NO_CONTENT)
def detach_assignment_file(
    assignment_id: uuid.UUID,
    file_id: uuid.UUID,
    session: Session = Depends(get_session),
    lms: tuple[User, LmsConnection] = Depends(get_lms),
) -> Response:
    user, _ = lms
    try:
        detach_from_assignment(session, user, file_id, assignment_id)
    except AttachError as exc:
        raise _attach_error(exc) from None
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---------------------------------------------------------------------------
# 12/2 과목 화면 세 번째 구역: 강의 자료와 내 필기에 함께 나온 개념, 필기에서 강조한 곳(services/course_focus.py)
# ---------------------------------------------------------------------------


class SharedConceptOut(BaseModel):
    concept: str
    lecture_files: list[str]
    my_files: list[str]


class EmphasisOut(BaseModel):
    text: str
    file_id: uuid.UUID
    filename: str


class WeekFocusOut(BaseModel):
    week_no: int | None
    shared: list[SharedConceptOut]
    emphasis: list[EmphasisOut]


class LectureImportOut(BaseModel):
    imported: int
    same: int  # 이미 올린 파일과 똑같아 받지 않음
    videos: int  # 영상이라 받지 않음
    archives: int  # 묶음 파일(ZIP 등)이라 받지 않음(12/7)
    remaining: int  # 상한·저장 공간 때문에 다음에
    failed: int
    no_room: bool
    errors: list[str]


@router.post("/courses/{course_id}/lecture-materials", response_model=LectureImportOut)
def import_lecture_materials(
    course_id: uuid.UUID,
    session: Session = Depends(get_session),
    lms: tuple[User, LmsConnection] = Depends(get_lms),
    adapter_factory: AdapterFactory = Depends(get_adapter_factory),
    storage_dir: Path = Depends(get_storage_dir),
) -> LectureImportOut:
    """이 과목의 eClass 강의 자료(PDF·파일) 중 아직 없는 것을 받는다(12/6). 지난 학기 과목도 된다.

    한 번에 lecture_materials.MAX_FILES_PER_RUN개, BUTTON_SECONDS 안에서. remaining이 0보다 크면 화면이 다시 부른다.
    """
    user, connection = lms
    course = session.get(Course, course_id)
    if course is None or course.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "과목이 없습니다"})
    if course.is_user_made or not lecture_materials.has_lecture_tools(session, course):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail={"message": "이 과목에는 eClass 강의 자료 항목이 없습니다. 먼저 동기화해 주세요"})
    try:
        adapter = adapter_factory(connection)
    except LmsAuthError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"message": str(exc)}) from None
    try:
        with adapter:
            report = lecture_materials.import_materials(
                session, user, adapter, [course], storage_dir, int(settings.STORAGE_LIMIT_BYTES),
                seconds=lecture_materials.BUTTON_SECONDS, upload=blob_store.server_uploader(),
            )
    except LmsAuthError:
        session.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail={"message": "eClass 인증이 만료되었습니다. 설정에서 토큰을 다시 넣어 주세요"}) from None
    return LectureImportOut(imported=report.imported, same=report.same, videos=report.videos, archives=report.archives, remaining=report.remaining,
                            failed=report.failed, no_room=report.no_room, errors=report.errors[:5])


@router.get("/courses/{course_id}/focus", response_model=list[WeekFocusOut])
def course_focus_view(
    course_id: uuid.UUID,
    session: Session = Depends(get_session),
    lms: tuple[User, LmsConnection] = Depends(get_lms),
) -> list[WeekFocusOut]:
    user, _ = lms
    course = session.get(Course, course_id)
    if course is None or course.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "과목이 없습니다"})
    return [
        WeekFocusOut(
            week_no=w.week_no,
            shared=[SharedConceptOut(concept=s.concept, lecture_files=s.lecture_files, my_files=s.my_files) for s in w.shared],
            emphasis=[EmphasisOut(text=e.text, file_id=e.file_id, filename=e.filename) for e in w.emphasis],
        )
        for w in course_focus(session, user, course)
    ]
