"""홈 화면 API (11/15, 팀원 목업의 홈: 월 달력 + 이번 주 할 일 + 다가오는 7일 + 이번 학기 과목 줄).

GET /api/dashboard?start=YYYY-MM-DD&end=YYYY-MM-DD
- current_term: 이번 학기 이름과 지금이 몇 주차인지(1학기 3/2, 2학기 9/1이 든 주의 월요일 기준, 16주)
- courses: 이번 학기 과목 줄(11/19 결정 2: 카드를 한 줄로). 이번 주 미제출 수, 이번 주 eClass 주차 항목 수와
  첫 항목 이름, 정리할 유사 쌍 수. 예전 카드 값(내가 올린 파일 수, 다음 마감, 최근 파일)도 그대로 준다.
  파일 수(file_count)는 과목 화면의 '내 자료'(upload_count)와 같은 정의다. eClass 제출 파일은 세지 않는다(11/19)
- assignments: [start, end) 안에 마감인 과제(모든 학기). 달력과 "다가오는 7일"이 쓴다
- events: [start, end) 날짜(KST)의 일정(11/19 결정 4). 직접 넣은 개인·팀플·시험·수업(매주 반복은 펼침)과
  eClass 일정·공지(제목·링크만). 로직은 app/domain/services/calendar.py
- week: 이번 주(월~일) 마감 과제 수와 그중 제출한 수, 이번 주 출석 인정 기간이 끝나는 영상 수와 그중 출석·지각한 수
- 12/9 eClass 강의 영상(최재원 "동영상 기간도 과제처럼"): 출석 인정 마감(module_items.attendance의 due_at)이 있는 영상을
  assignments·upcoming에 과제처럼 넣는다(kind="video"). 상태는 학교가 준 출석 상태로: 출석·지각 done, 결석 missed,
  기록 없음은 마감 전 todo·지난 뒤 missed. 출석을 쓰지 않는 영상(use_attendance=false)은 none(달력에만, 세지 않음)
- term_end: 오늘(KST)이 든 학기의 마지막 날. 오늘 시작하는 매주 반복의 기본 끝 날짜와 같은 규칙
  (services/calendar.default_repeat_until). 방학 중이거나 학기 날짜를 모르면 null

과제 상태(state): done(제출함) / todo(아직, 마감 전) / missed(마감 지났는데 제출 기록 없음) / none(온라인 제출 대상이 아님).

eClass에서 사라진 과목·과제·일정(11/19, 후보 15)은 여기서만 거른다(행은 지우지 않음). 가장 최근 동기화가
돌려준 것만 보이고, 표시를 남긴 동기화가 아직 없는 옛 데이터는 그대로 보인다. 과목 화면·타임라인은 거르지 않는다.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time, timedelta

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy.orm import Session, aliased

from app.api.calendar import CalendarEventOut, event_out
from app.api.deps import get_lms
from app.db import get_session
from app.domain.classify.loader import KST, term_windows
from app.domain.models import (
    Assignment,
    Course,
    CourseModule,
    File,
    FileOrigin,
    LmsConnection,
    ModuleItem,
    ModuleItemKind,
    Project,
    ProjectStatus,
    Season,
    SimilarPair,
    SimilarStatus,
    Submission,
    Term,
    User,
    utcnow,
)
from app.domain.normalize import pick_current_term, split_section
from app.domain.services.calendar import (
    course_list_run_id,
    default_repeat_until,
    events_in_range,
    visible_assignment,
    visible_course,
)
from app.domain.services.submissions import is_submitted


def _project_todos(session: Session, user: User, start: date, end: date) -> list[CalendarEventOut]:
    """12/8 프로젝트 '다음 할 일'에 날짜가 있으면 그날 하루 일정으로 보인다(종류 project_todo, 고치기는 프로젝트 화면에서).
    보관한 프로젝트는 뺀다."""
    rows = session.scalars(
        sa.select(Project).where(Project.user_id == user.id, Project.next_due.is_not(None), Project.next_due >= start,
                                 Project.next_due < end, Project.status != ProjectStatus.ARCHIVED)
    ).all()
    out: list[CalendarEventOut] = []
    for p in rows:
        if p.next_due is None:
            continue
        at = datetime.combine(p.next_due, time(0, 0), tzinfo=KST).astimezone(UTC)
        out.append(CalendarEventOut(
            id=p.id, kind="project_todo", title=p.next_todo or "다음 할 일", start_at=at, end_at=None, all_day=True,
            repeat_days=[], repeat_until=None, series_start_at=at, series_end_at=None, course_id=p.course_id,
            course_name=p.title, memo=None, source="manual", html_url=None, editable=False,
        ))
    return out

router = APIRouter(tags=["dashboard"])

REGULAR_WEEKS = 16
MAX_RANGE = timedelta(days=62)
UPCOMING_DAYS = 7
_OFFLINE = {"none", "on_paper", "not_graded", "external_tool"}


class TermNow(BaseModel):
    id: uuid.UUID
    name: str
    week_no: int | None
    week_total: int | None


class DueOut(BaseModel):
    title: str
    due_at: datetime


class LatestFileOut(BaseModel):
    id: uuid.UUID
    filename: str
    created_at: datetime


class CourseCardOut(BaseModel):
    id: uuid.UUID
    name: str
    base_name: str
    file_count: int
    todo_this_week: int
    next_due: DueOut | None
    latest_file: LatestFileOut | None
    # 11/19 과목 줄
    week_item_count: int  # 이번 주차의 eClass 주차 항목 수(소제목 제외). 주차를 모르면 0
    week_first_item: str | None  # 그중 첫 항목 이름
    similar_count: int  # 이 과목 파일이 낀 정리할 유사 파일 쌍 수


class AssignmentOut(BaseModel):
    id: uuid.UUID
    course_id: uuid.UUID
    course_name: str
    title: str
    due_at: datetime
    state: str
    html_url: str | None
    kind: str = "assignment"  # assignment | video(12/9 eClass 강의 영상, id는 주차 항목)
    attendance: str | None = None  # 영상: attendance | late | absent | none(학교가 준 값)
    unlock_at: datetime | None = None  # 영상: 볼 수 있게 열리는 때
    late_at: datetime | None = None  # 영상: 지각으로 인정되는 끝


class UndatedOut(BaseModel):
    """12/6 박해용: 교수님이 기한을 자료 안에만 적고 eClass에는 안 넣은 과제도 홈에서 따로 보이게."""

    id: uuid.UUID
    course_id: uuid.UUID
    course_name: str
    title: str
    done: bool
    html_url: str | None


class WeekOut(BaseModel):
    start: date
    total: int
    done: int
    video_total: int = 0  # 12/9 이번 주에 출석 인정 기간이 끝나는 영상
    video_done: int = 0  # 그중 출석·지각


class DashboardOut(BaseModel):
    today: date
    current_term: TermNow | None
    courses: list[CourseCardOut]
    assignments: list[AssignmentOut]
    week: WeekOut
    upcoming: list[AssignmentOut]  # 오늘 다음 날부터 7일 안에 마감(달력 범위와 상관없이)
    events: list[CalendarEventOut] = []  # 11/19 [start, end) 날짜의 일정
    term_end: date | None = None  # 11/19 오늘이 든 학기의 마지막 날(KST). 방학 중이면 None
    undated: list[UndatedOut] = []  # 12/6 이번 학기 과목의 제출 기한 없는 과제(오프라인 제출만인 과제는 뺌)


def _state(due: datetime, sub: Submission | None, types: list[str], now: datetime) -> str:
    # 채점만 되고 낸 적은 없는 과제(미제출 0점 처리 등)는 제출로 보지 않는다(검토에서 찾음, 규칙은 submissions.py)
    if is_submitted(sub):
        return "done"
    if types and all(t in _OFFLINE for t in types):
        return "none"
    return "missed" if due < now else "todo"


VIDEO_TYPES = ("mp4", "movie", "everlec", "screenlecture")  # 과목 화면(CourseDetailPage)과 같은 목록


def _when(value: object) -> datetime | None:
    """학교가 준 ISO 시각 글자를 시각으로. 읽지 못하면 None."""
    if not isinstance(value, str) or not value:
        return None
    try:
        got = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return got if got.tzinfo is not None else got.replace(tzinfo=UTC)


def _video_state(att: dict, due: datetime, now: datetime) -> str:
    if att.get("use_attendance") is False:
        return "none"
    status_ = att.get("status")
    if status_ in ("attendance", "late"):
        return "done"
    if status_ == "absent":
        return "missed"
    return "missed" if due < now else "todo"


def _videos(session: Session, user: User, list_run: uuid.UUID | None, lo: datetime, hi: datetime,
            now: datetime) -> list[AssignmentOut]:
    """출석 인정 마감이 [lo, hi) 안인 eClass 강의 영상(마감 순). JSON 칸이라 범위는 읽은 뒤 거른다."""
    rows = session.execute(
        sa.select(ModuleItem, Course.id, Course.name)
        .join(CourseModule, CourseModule.id == ModuleItem.module_id)
        .join(Course, Course.id == CourseModule.course_id)
        .where(Course.user_id == user.id, ModuleItem.attendance.is_not(None), visible_course(list_run))
    ).all()
    out: list[AssignmentOut] = []
    for item, course_id, course_name in rows:
        att = item.attendance if isinstance(item.attendance, dict) else {}
        due = _when(att.get("due_at"))
        if str(att.get("type") or "") not in VIDEO_TYPES or due is None or not lo <= due < hi:
            continue
        out.append(AssignmentOut(
            id=item.id, course_id=course_id, course_name=course_name, title=item.title, due_at=due,
            state=_video_state(att, due, now), html_url=item.html_url, kind="video",
            attendance=att.get("status") if isinstance(att.get("status"), str) else None,
            unlock_at=_when(att.get("unlock_at")), late_at=_when(att.get("late_at")),
        ))
    out.sort(key=lambda v: (v.due_at, v.title))
    return out


def _kst_midnight(day: date) -> datetime:
    return datetime.combine(day, time(0, 0), tzinfo=KST).astimezone(UTC)


def _similar_counts(session: Session, user: User, course_ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    """과목마다 그 과목 파일이 낀 정리할 유사 쌍 수(정리함과 같은 조건: 열린 쌍, 두 파일 모두 백업본·이전 판 아님)."""
    if not course_ids:
        return {}
    file_a, file_b = aliased(File), aliased(File)
    rows = session.execute(
        sa.select(SimilarPair.id, file_a.course_id, file_b.course_id)
        .join(file_a, file_a.id == SimilarPair.file_a_id)
        .join(file_b, file_b.id == SimilarPair.file_b_id)
        .where(
            SimilarPair.user_id == user.id,
            SimilarPair.status == SimilarStatus.OPEN,
            file_a.superseded_by_id.is_(None),
            file_b.superseded_by_id.is_(None),
            sa.or_(file_a.course_id.in_(course_ids), file_b.course_id.in_(course_ids)),
        )
    ).all()
    counts: dict[uuid.UUID, int] = {}
    for _, a, b in rows:
        for course_id in {a, b}:  # 두 파일이 같은 과목이면 한 번만
            if course_id is not None:
                counts[course_id] = counts.get(course_id, 0) + 1
    return counts


def _week_items(
    session: Session, course_ids: list[uuid.UUID], week_no: int | None
) -> dict[uuid.UUID, list[str]]:
    """과목마다 이번 주차 eClass 주차 항목 이름(모듈 순서·항목 순서, 소제목 제외)."""
    if not course_ids or week_no is None:
        return {}
    rows = session.execute(
        sa.select(CourseModule.course_id, ModuleItem.title)
        .join(CourseModule, CourseModule.id == ModuleItem.module_id)
        .where(
            CourseModule.course_id.in_(course_ids),
            ModuleItem.week_no == week_no,
            ModuleItem.kind != ModuleItemKind.SUBHEADER,
        )
        .order_by(CourseModule.position, ModuleItem.position, ModuleItem.title)
    ).all()
    out: dict[uuid.UUID, list[str]] = {}
    for course_id, title in rows:
        out.setdefault(course_id, []).append(title)
    return out


@router.get("/dashboard", response_model=DashboardOut)
def dashboard(
    start: date | None = Query(default=None),
    end: date | None = Query(default=None),
    session: Session = Depends(get_session),
    lms: tuple[User, LmsConnection] = Depends(get_lms),
) -> DashboardOut:
    user, _ = lms
    now = utcnow()
    today = now.astimezone(KST).date()
    start = start or today.replace(day=1)
    end = end or (start + timedelta(days=42))
    if end <= start or end - start > MAX_RANGE:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"message": "기간은 62일까지입니다"})

    terms = session.scalars(sa.select(Term).where(Term.user_id == user.id)).all()
    current_id = pick_current_term([(t.id, t.start_at, t.end_at, t.sort_key) for t in terms], now)
    current = next((t for t in terms if t.id == current_id), None)
    term_now: TermNow | None = None
    term_end = default_repeat_until(session, user.id, today)
    if current is not None:
        window = term_windows(list(terms)).get(current.id)
        week = None
        if window is not None and window.week_start is not None and now >= window.week_start:
            week = (now - window.week_start).days // 7 + 1
        regular = current.season in (Season.SPRING, Season.FALL)
        total = REGULAR_WEEKS if regular else None
        if week is not None and total is not None and week > total:
            week = None  # 방학 중
        term_now = TermNow(id=current.id, name=current.name, week_no=week, week_total=total)

    # eClass에서 사라진 과목·과제는 홈에서 뺀다(행은 그대로). 과목 목록을 받은 가장 최근 실행 기준
    list_run = course_list_run_id(session, user.id)

    # 이번 주(월요일 0시 KST) ~ 다음 월요일
    week_start_day = today - timedelta(days=today.weekday())
    week_lo, week_hi = _kst_midnight(week_start_day), _kst_midnight(week_start_day + timedelta(days=7))
    up_lo, up_hi = _kst_midnight(today + timedelta(days=1)), _kst_midnight(today + timedelta(days=UPCOMING_DAYS + 1))
    lo = min(_kst_midnight(start), week_lo, _kst_midnight(today))
    hi = max(_kst_midnight(end), week_hi, up_hi)

    rows = session.execute(
        sa.select(Assignment, Course.name)
        .join(Course, Course.id == Assignment.course_id)
        .where(
            Course.user_id == user.id,
            Assignment.due_at.is_not(None),
            Assignment.due_at >= lo,
            Assignment.due_at < hi,
            visible_course(list_run),
            visible_assignment(),
        )
        .order_by(Assignment.due_at)
    ).all()
    subs = {
        s.assignment_id: s
        for s in session.scalars(
            sa.select(Submission).where(
                Submission.user_id == user.id, Submission.assignment_id.in_([a.id for a, _ in rows])
            )
        ).all()
    } if rows else {}

    in_range: list[AssignmentOut] = []
    upcoming: list[AssignmentOut] = []
    week_total = week_done = 0
    todo_week: dict[uuid.UUID, int] = {}
    for a, course_name in rows:
        due = a.due_at
        assert due is not None
        state = _state(due, subs.get(a.id), list(a.submission_types or []), now)
        if week_lo <= due < week_hi and state != "none":
            week_total += 1
            week_done += state == "done"
            if state != "done":
                todo_week[a.course_id] = todo_week.get(a.course_id, 0) + 1
        out = AssignmentOut(
            id=a.id, course_id=a.course_id, course_name=course_name, title=a.title,
            due_at=due, state=state, html_url=a.html_url,
        )
        if _kst_midnight(start) <= due < _kst_midnight(end):
            in_range.append(out)
        if up_lo <= due < up_hi and state != "none":
            upcoming.append(out)

    video_total = video_done = 0
    for v in _videos(session, user, list_run, lo, hi, now):
        if week_lo <= v.due_at < week_hi and v.state != "none":
            video_total += 1
            video_done += v.state == "done"
        if _kst_midnight(start) <= v.due_at < _kst_midnight(end):
            in_range.append(v)
        if up_lo <= v.due_at < up_hi and v.state != "none":
            upcoming.append(v)
    in_range.sort(key=lambda a: a.due_at)
    upcoming.sort(key=lambda a: a.due_at)

    cards: list[CourseCardOut] = []
    if current is not None:
        courses = session.scalars(
            sa.select(Course)
            .where(Course.user_id == user.id, Course.term_id == current.id, visible_course(list_run))
            .order_by(Course.name)
        ).all()
        ids = [c.id for c in courses]
        file_counts = dict(
            session.execute(
                sa.select(File.course_id, sa.func.count())
                .where(
                    File.course_id.in_(ids),
                    File.user_id == user.id,
                    File.superseded_by_id.is_(None),
                    # eClass 제출 파일은 과목 화면에서도 과제 아래에만 있고 '내 자료' 수에 들지 않는다(courses.py와 같게)
                    File.origin != FileOrigin.LMS_SUBMISSION,
                )
                .group_by(File.course_id)
            ).all()
        ) if ids else {}
        similar = _similar_counts(session, user, ids)
        week_items = _week_items(session, ids, term_now.week_no if term_now is not None else None)
        for c in courses:
            next_due = session.execute(
                sa.select(Assignment.title, Assignment.due_at)
                .join(Course, Course.id == Assignment.course_id)
                .where(Assignment.course_id == c.id, Assignment.due_at >= now, visible_assignment())
                .order_by(Assignment.due_at)
                .limit(1)
            ).first()
            latest = session.scalars(
                sa.select(File)
                .where(File.course_id == c.id, File.user_id == user.id, File.superseded_by_id.is_(None))
                .order_by(File.created_at.desc())
                .limit(1)
            ).first()
            items = week_items.get(c.id, [])
            cards.append(
                CourseCardOut(
                    id=c.id,
                    name=c.name,
                    base_name=split_section(c.name)[0] or c.name,
                    file_count=file_counts.get(c.id, 0),
                    todo_this_week=todo_week.get(c.id, 0),
                    next_due=DueOut(title=next_due[0], due_at=next_due[1]) if next_due else None,
                    latest_file=LatestFileOut(id=latest.id, filename=latest.filename, created_at=latest.created_at)
                    if latest is not None
                    else None,
                    week_item_count=len(items),
                    week_first_item=items[0] if items else None,
                    similar_count=similar.get(c.id, 0),
                )
            )

    events = [event_out(occ, name) for occ, name in events_in_range(session, user.id, start, end, list_run)]
    events += _project_todos(session, user, start, end)

    undated: list[UndatedOut] = []
    if current is not None:
        u_rows = session.execute(
            sa.select(Assignment, Course.name)
            .join(Course, Course.id == Assignment.course_id)
            .where(Course.user_id == user.id, Course.term_id == current.id, Assignment.due_at.is_(None),
                   visible_course(list_run), visible_assignment())
            .order_by(Course.name, Assignment.title)
        ).all()
        u_subs = {
            s.assignment_id: s
            for s in session.scalars(sa.select(Submission).where(
                Submission.user_id == user.id, Submission.assignment_id.in_([a.id for a, _ in u_rows])))
        } if u_rows else {}
        for a, course_name in u_rows:
            types = list(a.submission_types or [])
            if types and all(t in _OFFLINE for t in types):
                continue
            undated.append(UndatedOut(id=a.id, course_id=a.course_id, course_name=course_name, title=a.title,
                                      done=is_submitted(u_subs.get(a.id)), html_url=a.html_url))

    return DashboardOut(
        today=today,
        current_term=term_now,
        courses=cards,
        assignments=in_range,
        week=WeekOut(start=week_start_day, total=week_total, done=week_done, video_total=video_total,
                     video_done=video_done),
        upcoming=upcoming,
        events=events,
        term_end=term_end,
        undated=undated,
    )
