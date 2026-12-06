"""DB에서 분류 후보(과목 프로필)를 만든다."""

from __future__ import annotations

import html
import re
import uuid
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.domain.classify.classifier import (
    BATCH_ANCHOR_CONFIDENCE,
    PRIOR_NEAR,
    AssignmentRef,
    BatchFile,
    CourseCandidate,
    ItemRef,
    PriorFile,
    SubmissionRef,
    derive_aliases,
    name_skeleton,
)
from app.domain.classify.similarity import TfIdf, join_texts
from app.domain.models import (
    Assignment,
    ClassificationEvent,
    Course,
    CourseKind,
    Project,
    ProjectStatus,
    CourseModule,
    File,
    FileOrigin,
    FileText,
    ModuleItem,
    Season,
    Submission,
    SubmissionFile,
    Term,
)
from app.domain.normalize import pick_current_term, split_section

PROFILE_FILE_CHARS = 50_000  # 과목마다 이미 넣어 둔 파일 본문을 프로필에 이만큼까지
# eClass에 제출한 파일 본문(동기화가 받아 둠). 11/15 내 파일 dev 실측: 제한 없이 넣으면 정답 36% → 44%였지만
# 틀림도 4.9% → 7.7%(내가 쓴 보고서끼리 문체가 비슷해 제출물이 많은 과목이 다른 과목 보고서를 끌어감).
# 제출물마다 앞 2천 자, 과목마다 5천 자까지로 줄이니 정답 43.9%, 틀림 3.7%
SUBMISSION_TEXT_EACH = 2_000
SUBMISSION_TEXT_PER_COURSE = 5_000
DESCRIPTION_CHARS = 3_000

_TAG = re.compile(r"<[^>]+>")


def _strip_html(text: str | None) -> str:
    return html.unescape(_TAG.sub(" ", text or ""))[:DESCRIPTION_CHARS]


KST = timezone(timedelta(hours=9))
REGULAR_TERM = timedelta(weeks=17)
SEASONAL_TERM = timedelta(weeks=8)
# 1주차 기준일(한국 대학 학사일정 가정): 1학기 3월 2일, 2학기 9월 1일이 든 주의 월요일.
# 11/14 실측: eClass 학기 시작일은 개강보다 1~2주 이르고(2026-2학기 8/19), 끝 날짜는 비어 있다.
_SEMESTER_ANCHOR = {Season.SPRING: (3, 2), Season.FALL: (9, 1)}


@dataclass(frozen=True)
class TermWindow:
    start: datetime | None
    end: datetime | None
    week_start: datetime | None


def term_windows(terms: list[Term]) -> dict[uuid.UUID, TermWindow]:
    """학기마다 (시작, 끝, 1주차 시작). 끝이 비어 있으면 다음 학기 시작 전날, 계절학기는 8주까지."""
    dated = sorted((t for t in terms if t.start_at is not None), key=lambda t: t.start_at)  # type: ignore[arg-type,return-value]
    out: dict[uuid.UUID, TermWindow] = {t.id: TermWindow(None, None, None) for t in terms}
    for i, t in enumerate(dated):
        start = t.start_at
        assert start is not None
        seasonal = t.season in (Season.SUMMER, Season.WINTER)
        end = t.end_at
        if end is None:
            end = start + (SEASONAL_TERM if seasonal else REGULAR_TERM)
            later = [n.start_at for n in dated[i + 1 :] if n.start_at is not None and n.start_at > start]
            # 계절학기는 정규 학기와 겹치므로(여름학기 중 2학기 시작일이 먼저 옴) 다음 학기로 자르지 않는다
            if later and not seasonal:
                end = min(end, min(later) - timedelta(seconds=1))
        week_start = start
        anchor = _SEMESTER_ANCHOR.get(t.season)
        if anchor is not None and t.year is not None:
            day = date(t.year, *anchor)
            monday = day - timedelta(days=day.weekday())
            week_start = datetime(monday.year, monday.month, monday.day, tzinfo=KST).astimezone(UTC)
        out[t.id] = TermWindow(start, end, week_start)
    return out


def load_candidates(
    session: Session, user_id: uuid.UUID, now: datetime, *, exclude_file_ids: set[uuid.UUID] | None = None
) -> tuple[list[CourseCandidate], TfIdf]:
    """사용자의 과목(상세 정보가 막힌 종료 과목 제외)을 후보로. 반환: (후보, 본문 유사도 계산기).

    11/26: 프로젝트 과목도 후보다(보관한 프로젝트는 뺀다). 학기 대신 프로젝트 기간을 쓰고 주차는 정하지 않는다.
    과목 자료에는 수업 과목과 같은 것(이름, 이미 넣어 둔 파일 본문)에 더해 프로젝트의 한 줄 설명과 템플릿 글을 넣는다.
    """
    courses = session.scalars(
        sa.select(Course).where(
            Course.user_id == user_id,
            sa.or_(Course.lms_state.is_not(None), Course.course_code.is_not(None), Course.external_id.is_(None)),
        )
    ).all()
    projects = {
        p.course_id: p
        for p in session.scalars(sa.select(Project).where(Project.user_id == user_id)).all()
    }
    # 보관한 프로젝트는 자동 분류 후보에서 뺀다(과목 화면에 직접 놓는 것은 된다: uploads._bare_candidate)
    courses = [
        c for c in courses
        if c.kind != CourseKind.PROJECT or (c.id in projects and projects[c.id].status != ProjectStatus.ARCHIVED)
    ]
    if not courses:
        return [], TfIdf({})
    ids = [c.id for c in courses]
    terms = {t.id: t for t in session.scalars(sa.select(Term).where(Term.user_id == user_id)).all()}
    current = pick_current_term([(t.id, t.start_at, t.end_at, t.sort_key) for t in terms.values()], now)

    items: dict[uuid.UUID, list[ItemRef]] = defaultdict(list)
    for module in session.scalars(sa.select(CourseModule).where(CourseModule.course_id.in_(ids))).all():
        items[module.course_id].append(ItemRef(module.name, module.week_no))
    item_rows = session.execute(
        sa.select(CourseModule.course_id, ModuleItem.title, ModuleItem.week_no)
        .join(ModuleItem, ModuleItem.module_id == CourseModule.id)
        .where(CourseModule.course_id.in_(ids))
    ).all()
    for course_id, title, week_no in item_rows:
        items[course_id].append(ItemRef(title, week_no))

    assignments: dict[uuid.UUID, list[AssignmentRef]] = defaultdict(list)
    descriptions: dict[uuid.UUID, list[str]] = defaultdict(list)
    refs: dict[uuid.UUID, AssignmentRef] = {}
    for a in session.scalars(sa.select(Assignment).where(Assignment.course_id.in_(ids))).all():
        refs[a.id] = AssignmentRef(a.title, a.due_at)
        assignments[a.course_id].append(refs[a.id])
        descriptions[a.course_id].append(_strip_html(a.description))

    # 사용자가 eClass에 제출한 첨부 파일(이름·크기). 과목은 제출한 과제의 과목
    submissions: dict[uuid.UUID, list[SubmissionRef]] = defaultdict(list)
    sub_rows = session.execute(
        sa.select(Assignment.course_id, Assignment.id, File.filename, File.size_bytes)
        .join(Submission, Submission.assignment_id == Assignment.id)
        .join(SubmissionFile, SubmissionFile.submission_id == Submission.id)
        .join(File, File.id == SubmissionFile.file_id)
        .where(Assignment.course_id.in_(ids), Submission.user_id == user_id)
    ).all()
    for course_id, assignment_id, filename, size in sub_rows:
        submissions[course_id].append(SubmissionRef(filename, size, refs.get(assignment_id)))

    file_texts: dict[uuid.UUID, list[str]] = defaultdict(list)
    budget: dict[uuid.UUID, int] = defaultdict(lambda: PROFILE_FILE_CHARS)
    query = (
        sa.select(File.course_id, FileText.text)
        .join(FileText, FileText.file_id == File.id)
        .where(
            File.user_id == user_id,
            File.course_id.in_(ids),
            File.origin.in_([FileOrigin.USER_UPLOAD, FileOrigin.LMS_MATERIAL]),  # 12/6 eClass 강의 자료도 과목 근거
            File.superseded_by_id.is_(None),  # 백업본·이전 버전은 같은 내용이 남는 쪽에 있다
        )
        .order_by(File.created_at.desc())
    )
    if exclude_file_ids:
        query = query.where(File.id.not_in(exclude_file_ids))
    for course_id, text in session.execute(query).all():
        if budget[course_id] > 0 and text:
            file_texts[course_id].append(text[: budget[course_id]])
            budget[course_id] -= len(text)

    submission_texts: dict[uuid.UUID, list[str]] = defaultdict(list)
    sub_budget: dict[uuid.UUID, int] = defaultdict(lambda: SUBMISSION_TEXT_PER_COURSE)
    sub_query = (
        sa.select(Assignment.course_id, FileText.text)
        .join(Submission, Submission.assignment_id == Assignment.id)
        .join(SubmissionFile, SubmissionFile.submission_id == Submission.id)
        .join(FileText, FileText.file_id == SubmissionFile.file_id)
        .where(Assignment.course_id.in_(ids), Submission.user_id == user_id)
        .order_by(Assignment.due_at.desc().nulls_last(), SubmissionFile.file_id)
    )
    if exclude_file_ids:
        sub_query = sub_query.where(SubmissionFile.file_id.not_in(exclude_file_ids))
    for course_id, text in session.execute(sub_query).all():
        piece = (text or "")[: min(SUBMISSION_TEXT_EACH, sub_budget[course_id])]
        if piece:
            submission_texts[course_id].append(piece)
            sub_budget[course_id] -= len(piece)

    windows = term_windows(list(terms.values()))
    candidates: list[CourseCandidate] = []
    for c in courses:
        if c.kind == CourseKind.PROJECT:
            candidates.append(project_candidate(c, projects[c.id], file_texts[c.id]))
            continue
        if c.kind == CourseKind.COLLECTION:
            candidates.append(collection_candidate(c, file_texts[c.id]))
            continue
        term = terms.get(c.term_id) if c.term_id is not None else None
        window = windows.get(term.id) if term is not None else None
        base = split_section(c.name)[0] or c.name
        profile = join_texts(
            [
                c.name,
                *(i.title for i in items[c.id]),
                *(a.title for a in assignments[c.id]),
                *descriptions[c.id],
                *file_texts[c.id],
                *submission_texts[c.id],
            ]
        )
        candidates.append(
            CourseCandidate(
                id=c.id,
                name=c.name,
                base_name=base,
                term_name=term.name if term is not None else None,
                term_start=window.start if window is not None else None,
                term_end=window.end if window is not None else None,
                week_start=window.week_start if window is not None else None,
                is_current=term is not None and term.id == current,
                items=items[c.id],
                assignments=assignments[c.id],
                submissions=submissions[c.id],
                profile_text=profile,
            )
        )
    derive_aliases(candidates)
    return candidates, TfIdf({str(c.id): c.profile_text for c in candidates})


def _kst_day_start(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=KST).astimezone(UTC)


def project_candidate(course: Course, project: Project, texts: Sequence[str] = ()) -> CourseCandidate:
    """프로젝트 과목 후보. 기간은 한국 날짜로 시작한 날 0시 ~ 끝난 날 24시(끝난 날이 없으면 지금도 진행 중)."""
    body = [str(r.get("body") or "") for r in (project.sections or []) if isinstance(r, dict)]
    start = _kst_day_start(project.start_date) if project.start_date is not None else None
    end = _kst_day_start(project.end_date) + timedelta(days=1) - timedelta(seconds=1) if project.end_date is not None else None
    if start is None:
        end = None  # 끝난 날만 있으면 기간으로 쓰지 않는다(언제 시작했는지 모름)
    return CourseCandidate(
        id=course.id,
        name=course.name,
        base_name=course.name.strip(),
        term_name="프로젝트",
        term_start=start,
        term_end=end,
        is_project=True,
        profile_text=join_texts([course.name, project.summary or "", project.role or "", *body, *texts]),
    )


def collection_candidate(course: Course, texts: Sequence[str] = ()) -> CourseCandidate:
    """모음 후보(11/29). 프로젝트 과목처럼 주차가 없고, 기간도 없다(늘 열려 있음). 근거는 이름과 이미 넣은 파일의 글.

    기간이 없으면 contains가 거짓이라 '학기 안' 가산을 받지 않는다. 이름·글·폴더 이름 근거로만 점수를 받는다."""
    return CourseCandidate(
        id=course.id,
        name=course.name,
        base_name=course.name.strip(),
        term_name="모음",
        term_start=None,
        term_end=None,
        is_project=True,  # 주차를 매기지 않고, 흔한 말뿐인 이름은 이름 근거로 쓰지 않는다(프로젝트와 같은 처리)
        profile_text=join_texts([course.name, *texts]),
    )


def load_prior_files(session: Session, user_id: uuid.UUID, files: Sequence[BatchFile]) -> list[PriorFile]:
    """이번에 올리는 파일과 이어질 수 있는, 이미 과목이 정해진 내 파일(apply_prior_context의 근거).

    - 직접 올린 파일 중 지금 판(옛 판·백업본 제외)이고 과목이 있는 것
    - 이번 파일과 수정 시각이 PRIOR_NEAR 이내이거나 이름 꼴(name_skeleton)이 같은 것만 돌려준다
    - 자동 분류만 되고 아직 사용자가 손대지 않은 파일은 확신도가 BATCH_ANCHOR_CONFIDENCE 이상일 때만 신뢰한다.
      묶음·이전 파일 근거로만 넣은 파일(확신 0.4)이 다시 근거가 되어 틀린 자리가 번지지 않게 한다.
      분류 기록이 없는 파일(과목 카드에 직접 놓음)과 사용자가 확정·고친 파일은 신뢰한다.
      신뢰하지 못한 파일도 trusted=False로 돌려준다. 넣는 근거로는 안 쓰지만 과목이 갈렸는지 볼 때는 쓴다
      (검토에서 찾음: 아예 빼면 다른 과목 파일이 섞인 시간대를 한 과목으로 봤다).
    """
    if not files:
        return []
    keys = {k for f in files if (k := name_skeleton(f.filename)) is not None}
    dates = [f.file_date for f in files]
    lo, hi = min(dates) - PRIOR_NEAR, max(dates) + PRIOR_NEAR
    rows = session.execute(
        sa.select(File.id, File.filename, File.modified_at, File.course_id).where(
            File.user_id == user_id,
            File.origin.in_([FileOrigin.USER_UPLOAD, FileOrigin.LMS_MATERIAL]),  # 12/6 eClass 강의 자료도 과목 근거
            File.course_id.is_not(None),
            File.superseded_by_id.is_(None),
        )
    ).all()

    def related(filename: str, modified_at: datetime | None) -> bool:
        if modified_at is not None:
            when = modified_at if modified_at.tzinfo is not None else modified_at.replace(tzinfo=UTC)
            if lo <= when <= hi and any(abs(when - d) <= PRIOR_NEAR for d in dates):
                return True
        return bool(keys) and name_skeleton(filename) in keys

    picked = [r for r in rows if related(r.filename, r.modified_at)]
    if not picked:
        return []
    latest: dict[uuid.UUID, ClassificationEvent] = {}
    ids = [r.id for r in picked]
    for start in range(0, len(ids), 500):
        for event in session.scalars(
            sa.select(ClassificationEvent)
            .where(ClassificationEvent.file_id.in_(ids[start : start + 500]))
            .order_by(ClassificationEvent.created_at)
        ).all():
            latest[event.file_id] = event  # type: ignore[index]  # 나중 기록이 덮어쓴다
    out: list[PriorFile] = []
    for r in picked:
        event = latest.get(r.id)
        trusted = (
            event is None
            or event.decided_at is not None
            or (event.confidence is not None and event.confidence >= BATCH_ANCHOR_CONFIDENCE)
        )
        when = r.modified_at
        if when is not None and when.tzinfo is None:
            when = when.replace(tzinfo=UTC)
        out.append(PriorFile(r.filename, when, r.course_id, trusted=trusted))
    return out
