"""학기 타임라인(A안) API. 자체 구현, 설명은 docs/timeline.md.

GET   /api/timeline                 2021년부터 학기를 오래된 순으로: 학기 카드·빈 기간·학기 없는 과목
                                    (수업 과목만. 11/26부터 직접 만든 프로젝트 과목은 넣지 않는다)
PATCH /api/courses/{id}/credit      학점 과목 여부를 사용자가 고침(null이면 규칙으로 되돌림)
GET   /api/courses/{id}/related     교육과정표로 이어진 과목(먼저 들은 과목·이어 듣는 과목)
GET   /api/files/{id}/preview       파일 미리보기(저장된 본문 / eClass에서 받아 본 글·압축 목록 / 사진)
GET   /api/files/{id}/eclass        eClass 제출 파일: 그때 새 주소를 받아 그리로 보냄(내려받기·사진)
POST  /api/reuse                    지난 학기 자료를 열었다는 기록(자료 재사용률, event_logs "reuse.open")
"""

from __future__ import annotations

import html
import os
import uuid
from collections.abc import Iterable
from pathlib import Path
from typing import Literal

import httpx
import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.courses import _restricted_course_ids, _synced_course_ids
from app.api.deps import AdapterFactory, get_adapter_factory, get_lms
from app.config import settings
from app.db import get_session
from app.domain.curriculum import Curriculum, load_curriculum
from app.domain.models import (
    Artifact,
    Assignment,
    Course,
    CourseKind,
    File,
    FileOrigin,
    FileText,
    LmsConnection,
    RelationType,
    Submission,
    SubmissionFile,
    Term,
    User,
    utcnow,
)
from app.domain.normalize import UNKNOWN_TERM_SORT_KEY, pick_current_term
from app.domain.services.enrich import course_overlaps
from app.domain.services.metrics import log_event
from app.domain.services.search_tasks import note_file_opened
from app.domain.services.reuse import REUSE_ARTIFACT, REUSE_OPEN, kst_date, past_term
from app.domain.services.submission_files import (
    MAX_TEXT_FETCH_BYTES,
    MAX_ZIP_FETCH_BYTES,
    AttachmentGone,
    decode_text,
    find_attachment,
    list_zip,
    preview_kind,
)
from app.domain.services.submissions import submitted_clause
from app.domain.services.timeline import CreditBy, credit_of, find_gaps, is_restricted, term_label, term_position
from app.integrations.lms.base import LmsAuthError, LmsError, LmsPermissionError

router = APIRouter(tags=["timeline"])

# ---------------------------------------------------------------------------
# GET /api/timeline
# ---------------------------------------------------------------------------


class TimelineCourse(BaseModel):
    id: uuid.UUID
    name: str
    section: str | None
    is_credit: bool | None
    credit_by: CreditBy
    restricted: bool  # eClass가 기간이 지나 이름·내용을 주지 않는 과목
    assignment_count: int
    submitted_count: int
    file_count: int
    details_synced: bool


class TimelineTerm(BaseModel):
    id: uuid.UUID | None
    label: str  # 정리한 이름("2022년 여름 계절학기")
    raw_name: str  # eClass 원문
    year: int | None
    season: str | None
    is_current: bool
    is_past: bool
    courses: list[TimelineCourse]


class TimelineGap(BaseModel):
    from_label: str
    to_label: str
    missing: int
    from_year: int  # 첫 빠진 학기의 연도. 화면은 이 값으로 연도 묶음을 고른다(순서와 상관없이 같은 묶음)


class TimelineEntry(BaseModel):
    kind: Literal["term", "gap"]
    term: TimelineTerm | None = None
    gap: TimelineGap | None = None


class TimelineOut(BaseModel):
    entries: list[TimelineEntry]  # 오래된 순. 연도를 아는 학기와 그 사이 빈 기간
    undated: list[TimelineTerm]  # 연도를 모르는 학기("기본 학기")와 학기 없는 과목
    course_count: int
    credit_count: int
    first_label: str | None
    current_term_id: uuid.UUID | None
    needs_full_sync: bool  # 지난 학기 과목의 과제를 아직 안 가져옴 → '전체 학기 가져오기' 안내


def _count_by_course(session: Session, query: sa.Select) -> dict[uuid.UUID, int]:
    return {cid: n for cid, n in session.execute(query).all()}


def _current_term_id(terms: Iterable[Term]) -> uuid.UUID | None:
    return pick_current_term([(t.id, t.start_at, t.end_at, t.sort_key) for t in terms], utcnow())


@router.get("/timeline", response_model=TimelineOut)
def timeline(session: Session = Depends(get_session), lms: tuple[User, LmsConnection] = Depends(get_lms)) -> TimelineOut:
    user, _ = lms
    terms = session.scalars(sa.select(Term).where(Term.user_id == user.id)).all()
    courses = session.scalars(
        sa.select(Course).where(Course.user_id == user.id, Course.kind == CourseKind.LECTURE).order_by(Course.name)
    ).all()
    current = _current_term_id(terms)
    current_sort = next((t.sort_key for t in terms if t.id == current), None)

    owned = Course.user_id == user.id
    assignments = _count_by_course(
        session,
        sa.select(Assignment.course_id, sa.func.count()).join(Course, Course.id == Assignment.course_id)
        .where(owned).group_by(Assignment.course_id),
    )
    submitted = _count_by_course(
        session,
        sa.select(Assignment.course_id, sa.func.count())
        .join(Submission, Submission.assignment_id == Assignment.id)
        .join(Course, Course.id == Assignment.course_id)
        .where(owned, Submission.user_id == user.id, submitted_clause())
        .group_by(Assignment.course_id),
    )
    files = _count_by_course(
        session,
        sa.select(File.course_id, sa.func.count())
        .where(
            File.user_id == user.id, File.course_id.is_not(None), File.superseded_by_id.is_(None),
            # eClass 제출 파일은 지금 제출본에 붙은 것만(다시 내기 전 파일은 과제 화면에 없음)
            sa.or_(File.origin != FileOrigin.LMS_SUBMISSION, sa.exists().where(SubmissionFile.file_id == File.id)),
        )
        .group_by(File.course_id),
    )
    synced = _synced_course_ids(session, user)
    blocked = _restricted_course_ids(session, user)

    by_term: dict[uuid.UUID | None, list[TimelineCourse]] = {}
    credit_count = 0
    needs_full_sync = False
    term_of = {t.id: t for t in terms}
    for c in courses:
        credit, by = credit_of(c)
        credit_count += credit is True
        details = (c.external_id or "") in synced
        # 처음부터 제한된 과목 + 이름·학기를 안 뒤에 eClass가 막은 과목(동기화 기록으로 앎, 11/16 검토)
        restricted = is_restricted(c) or (not details and (c.external_id or "") in blocked)
        term = term_of.get(c.term_id) if c.term_id is not None else None
        # 안내는 '지난 학기' 과목만 본다(학기를 모르는 과목·다음 학기는 전체 학기 가져오기와 상관없음)
        past_term = term is not None and current_sort is not None and term.sort_key < current_sort
        if not details and not restricted and past_term:
            needs_full_sync = True
        by_term.setdefault(c.term_id, []).append(
            TimelineCourse(
                id=c.id, name=c.name, section=c.section, is_credit=credit, credit_by=by, restricted=restricted,
                assignment_count=assignments.get(c.id, 0), submitted_count=submitted.get(c.id, 0),
                file_count=files.get(c.id, 0), details_synced=details,
            )
        )

    def term_out(t: Term) -> TimelineTerm:
        past = current_sort is not None and t.sort_key < current_sort and t.id != current
        return TimelineTerm(
            id=t.id, label=term_label(t), raw_name=t.name, year=t.year,
            season=str(t.season) if t.season is not None else None,
            is_current=t.id == current, is_past=past, courses=by_term[t.id],
        )

    dated = sorted(
        (t for t in terms if by_term.get(t.id) and t.year is not None and t.sort_key != UNKNOWN_TERM_SORT_KEY),
        key=lambda t: (t.sort_key, t.name),
    )
    # 빈 기간은 다음 학기 바로 앞에 둔다(사이에 '특별학기'처럼 칸을 못 정한 학기가 있어도 순서가 맞게)
    gaps = {g.before_term_id: g for g in find_gaps(list(dated))}
    entries: list[TimelineEntry] = []
    for t in dated:
        if (g := gaps.get(t.id)) is not None:
            entries.append(TimelineEntry(kind="gap", gap=TimelineGap(
                from_label=g.from_label, to_label=g.to_label, missing=g.missing, from_year=g.from_year,
            )))
        entries.append(TimelineEntry(kind="term", term=term_out(t)))

    undated = [term_out(t) for t in sorted(terms, key=lambda t: t.name) if by_term.get(t.id) and t not in dated]
    if by_term.get(None):
        undated.append(TimelineTerm(id=None, label="학기 없음", raw_name="", year=None, season=None,
                                    is_current=False, is_past=False, courses=by_term[None]))
    first = next((e.term.label for e in entries if e.term is not None), None)
    return TimelineOut(
        entries=entries, undated=undated, course_count=len(courses), credit_count=credit_count,
        first_label=first, current_term_id=current, needs_full_sync=needs_full_sync,
    )


# ---------------------------------------------------------------------------
# PATCH /api/courses/{id}/credit
# ---------------------------------------------------------------------------


class CreditPatch(BaseModel):
    is_credit: bool | None  # None = 사용자 표시를 지우고 규칙으로


class CreditOut(BaseModel):
    is_credit: bool | None
    credit_by: CreditBy


def _own_course(session: Session, user: User, course_id: uuid.UUID) -> Course:
    course = session.get(Course, course_id)
    if course is None or course.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "과목이 없습니다"})
    return course


@router.patch("/courses/{course_id}/credit", response_model=CreditOut)
def set_credit(
    course_id: uuid.UUID,
    body: CreditPatch,
    session: Session = Depends(get_session),
    lms: tuple[User, LmsConnection] = Depends(get_lms),
) -> CreditOut:
    user, _ = lms
    course = _own_course(session, user, course_id)
    if course.kind != CourseKind.LECTURE:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"message": "프로젝트와 모음에는 학점 표시가 없습니다"})
    course.is_credit = body.is_credit
    session.commit()
    credit, by = credit_of(course)
    return CreditOut(is_credit=credit, credit_by=by)


# ---------------------------------------------------------------------------
# GET /api/courses/{id}/related (교육과정표)
# ---------------------------------------------------------------------------


class RelatedAssignment(BaseModel):
    id: uuid.UUID
    title: str
    state: str
    score: float | None
    points_possible: float | None
    file_count: int


class RelatedCourse(BaseModel):
    id: uuid.UUID
    name: str
    term_label: str
    term_year: int | None
    is_current: bool
    relation: str  # PREREQUISITE / RELATED / OVERLAP
    evidence: list[str]  # "선수과목 · 소프트웨어학부 교육과정(2021학번)"
    assignments: list[RelatedAssignment]  # 그때 낸 과제(최근 것부터 3개까지)


class OverlapExample(BaseModel):
    file_id: uuid.UUID  # 이 과목 자료
    filename: str
    other_file_id: uuid.UUID  # 상대 과목 자료
    other_filename: str


class OverlapCourse(BaseModel):
    id: uuid.UUID
    name: str
    term_label: str
    is_current: bool
    shared: list[str]  # 겹치는 개념
    pair_count: int  # 개념이 겹치는 자료 쌍 수
    examples: list[OverlapExample]


class RelatedOut(BaseModel):
    catalog_links: int  # 교육과정표에 적힌 관계 수(0이면 아직 입력 전)
    in_catalog: bool  # 이 과목 이름이 교육과정표에 있는지
    earlier: list[RelatedCourse]  # 이 과목보다 먼저 듣는 과목(선수과목 등)
    later: list[RelatedCourse]  # 이 과목 다음에 듣는 과목
    same: list[RelatedCourse] = []  # 방향 없는 관계인데 같은 학기이거나 순서를 모름
    current_term_year: int | None = None  # 'N년 전' 계산용
    overlap: list[OverlapCourse] = []  # 교육과정표와 별개로 자료 내용이 겹치는 과목(12/6)


_RELATION_WORD = {"PREREQUISITE": "선수과목", "RELATED": "연관 과목", "OVERLAP": "내용 겹침"}


def get_curriculum() -> Curriculum:
    # 내 PC 화면 시험용: 시험용 교육과정 파일을 쓸 수 있다(배포 서버에서는 저장소의 파일만)
    test_file = os.environ.get("DAMOA_CURRICULUM_FILE")
    if test_file and not settings.is_production:
        return load_curriculum(Path(test_file))
    return load_curriculum()


def _submitted_assignments(session: Session, user: User, course_id: uuid.UUID, limit: int = 3) -> list[RelatedAssignment]:
    rows = session.execute(
        sa.select(Assignment, Submission)
        .join(Submission, Submission.assignment_id == Assignment.id)
        .where(Assignment.course_id == course_id, Submission.user_id == user.id, submitted_clause())
        .order_by(sa.func.coalesce(Submission.submitted_at, Assignment.due_at).desc().nulls_last(), Assignment.title)
        .limit(limit)
    ).all()
    counts = _count_by_course(
        session,
        sa.select(SubmissionFile.submission_id, sa.func.count())
        .where(SubmissionFile.submission_id.in_([s.id for _, s in rows]))
        .group_by(SubmissionFile.submission_id),
    ) if rows else {}
    return [
        RelatedAssignment(id=a.id, title=a.title, state=str(s.state), score=s.score, points_possible=a.points_possible,
                          file_count=counts.get(s.id, 0))
        for a, s in rows
    ]


@router.get("/courses/{course_id}/related", response_model=RelatedOut)
def related_courses(
    course_id: uuid.UUID,
    session: Session = Depends(get_session),
    lms: tuple[User, LmsConnection] = Depends(get_lms),
    curriculum: Curriculum = Depends(get_curriculum),
) -> RelatedOut:
    user, _ = lms
    course = _own_course(session, user, course_id)
    key = curriculum.key(course.name)
    # 상대 과목 열쇠 → [(관계, 근거 글, 방향)]. 선수과목은 표의 방향(from이 먼저), 방향 없는 관계는 None
    hits_by_key: dict[str, list[tuple[str, str, str | None]]] = {}
    for link in curriculum.links:
        # 근거 글에 표의 방향을 그대로 적는다("선수과목: 이산수학 → 수치해석"). 화면의 앞뒤는 실제로 들은 순서라 다를 수 있음
        arrow = "→" if link.type == RelationType.PREREQUISITE else "·"
        evidence = f"{_RELATION_WORD[str(link.type)]}: {link.from_name} {arrow} {link.to_name} · {link.source.title}" + (
            f" ({link.note})" if link.note else ""
        )
        directed = link.type == RelationType.PREREQUISITE
        if link.to_key == key:
            hits_by_key.setdefault(link.from_key, []).append((str(link.type), evidence, "earlier" if directed else None))
        elif link.from_key == key:
            hits_by_key.setdefault(link.to_key, []).append((str(link.type), evidence, "later" if directed else None))
    terms = session.scalars(sa.select(Term).where(Term.user_id == user.id)).all()
    term_of = {t.id: t for t in terms}
    current = _current_term_id(terms)
    current_year = term_of[current].year if current in term_of else None

    def overlap(exclude: list[uuid.UUID]) -> list[OverlapCourse]:
        rows = course_overlaps(session, user, course, exclude=exclude)
        out = []
        for o in rows:
            t = term_of.get(o.term_id) if o.term_id is not None else None
            out.append(OverlapCourse(
                id=o.course_id, name=o.course_name, term_label=term_label(t), is_current=t is not None and t.id == current,
                shared=o.shared, pair_count=o.pair_count,
                examples=[OverlapExample(file_id=a, filename=an, other_file_id=b, other_filename=bn)
                          for a, an, b, bn in o.examples],
            ))
        return out

    if not hits_by_key:
        return RelatedOut(catalog_links=len(curriculum.links), in_catalog=curriculum.known(course.name), earlier=[],
                          later=[], current_term_year=current_year, overlap=overlap([]))
    mine = session.scalars(
        sa.select(Course).where(Course.user_id == user.id, Course.id != course.id, Course.kind == CourseKind.LECTURE)
    ).all()

    def order_key(term: Term | None) -> int | None:  # 연도를 모르는 학기("기본 학기")는 순서를 모름
        return term.sort_key if term is not None and term.sort_key != UNKNOWN_TERM_SORT_KEY else None

    this_sort = order_key(term_of.get(course.term_id) if course.term_id is not None else None)

    earlier: list[RelatedCourse] = []
    later: list[RelatedCourse] = []
    same: list[RelatedCourse] = []
    for other in mine:
        hits = hits_by_key.get(curriculum.key(other.name))
        if not hits:
            continue
        t = term_of.get(other.term_id) if other.term_id is not None else None
        hits = sorted(hits, key=lambda h: h[2] is None)  # 선수과목 근거를 앞에
        out = RelatedCourse(
            id=other.id, name=other.name, term_label=term_label(t), term_year=t.year if t else None,
            is_current=t is not None and t.id == current, relation=hits[0][0], evidence=[e for _, e, _ in hits],
            assignments=_submitted_assignments(session, user, other.id),
        )
        # 실제로 들은 순서를 알면 그것을 따른다(선수과목을 나중에 들은 경우도 있음, 11/16 실제 데이터에서 확인).
        # 순서를 모르면 선수과목은 표의 방향, 방향 없는 관계는 '같은 학기·순서 모름'으로
        other_sort = order_key(t)
        if this_sort is not None and other_sort is not None:
            direction = "same" if other_sort == this_sort else "later" if other_sort > this_sort else "earlier"
        else:
            direction = hits[0][2] or "same"
        {"earlier": earlier, "later": later, "same": same}[direction].append(out)

    def order(rows: list[RelatedCourse]) -> list[RelatedCourse]:
        return sorted(rows, key=lambda r: (-(r.term_year or 0), r.name))

    linked = [r.id for r in earlier + later + same]
    return RelatedOut(catalog_links=len(curriculum.links), in_catalog=True, earlier=order(earlier), later=order(later),
                      same=order(same), current_term_year=current_year, overlap=overlap(linked))


# ---------------------------------------------------------------------------
# 파일 미리보기와 eClass 새 주소
# ---------------------------------------------------------------------------


class ZipEntryOut(BaseModel):
    name: str
    size: int
    is_dir: bool


class PreviewOut(BaseModel):
    kind: Literal["text", "code", "zip", "image", "none"]
    source: Literal["stored", "eclass", "upload"]  # 저장된 본문 / eClass에서 받아 봄 / 내가 올린 원본
    text: str | None = None
    truncated: bool = False
    zip_entries: list[ZipEntryOut] = Field(default_factory=list)
    zip_total: int = 0
    image_url: str | None = None
    open_url: str | None = None  # 원본 열기·내려받기 주소(다모아 주소. eClass 서명 주소는 넣지 않음)
    message: str | None = None  # 미리보기가 없을 때 이유
    # 제출 정보(eClass 제출물)
    assignment_title: str | None = None
    submitted_at: str | None = None


def _own_file(session: Session, user: User, file_id: uuid.UUID) -> File:
    file = session.get(File, file_id)
    if file is None or file.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "파일이 없습니다"})
    return file


def _lms_error(exc: LmsError) -> HTTPException:
    if isinstance(exc, LmsAuthError):
        return HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"message": "eClass 토큰이 없거나 만료됐습니다. 설정에서 토큰을 다시 넣어 주세요"},
        )
    if isinstance(exc, AttachmentGone):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": str(exc)})
    # 지난 학기 과목은 기간이 지나면 eClass가 막는다(401·403 → LmsPermissionError). 다시 시도해도 소용없다
    if isinstance(exc, LmsPermissionError):
        return HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"message": "eClass가 이 과목 열람을 막아 원본을 받을 수 없습니다(기간이 지난 과목일 수 있습니다)"},
        )
    if exc.status_code in (404, 410):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "eClass에서 이 과목이나 과제를 찾지 못했습니다"})
    return HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail={"message": "eClass에서 파일을 받지 못했습니다. 잠시 뒤 다시 시도해 주세요"},
    )


def _fresh_attachment(session: Session, connection: LmsConnection, file: File, factory: AdapterFactory):
    """(어댑터, 새 주소가 붙은 첨부). 어댑터는 호출한 쪽이 닫는다.

    eClass 과목은 제출물 연결로 찾는다(사용자가 파일의 과목 분류를 옮겨도 원래 과제의 과목). 연결이 없으면 파일의 과목.
    """
    course_ext = session.scalar(
        sa.select(Course.external_id)
        .join(Assignment, Assignment.course_id == Course.id)
        .join(Submission, Submission.assignment_id == Assignment.id)
        .join(SubmissionFile, SubmissionFile.submission_id == Submission.id)
        .where(SubmissionFile.file_id == file.id, Course.user_id == file.user_id)
        .limit(1)
    )
    if course_ext is None and file.course_id is not None:
        course = session.get(Course, file.course_id)
        course_ext = course.external_id if course is not None and course.user_id == file.user_id else None
    if not course_ext or not file.external_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "eClass 과목을 알 수 없는 파일입니다"})
    adapter = factory(connection)
    try:
        return adapter, find_attachment(adapter, course_ext, file.external_id)
    except BaseException:
        adapter.close()
        raise


def _submission_info(session: Session, file: File) -> tuple[str | None, str | None]:
    row = session.execute(
        sa.select(Assignment.title, Submission.submitted_at)
        .join(Submission, Submission.assignment_id == Assignment.id)
        .join(SubmissionFile, SubmissionFile.submission_id == Submission.id)
        .where(SubmissionFile.file_id == file.id)
        .limit(1)
    ).first()
    if row is None:
        return None, None
    return row[0], row[1].isoformat() if row[1] is not None else None


@router.get("/files/{file_id}/preview", response_model=PreviewOut)
def preview(
    file_id: uuid.UUID,
    session: Session = Depends(get_session),
    lms: tuple[User, LmsConnection] = Depends(get_lms),
    factory: AdapterFactory = Depends(get_adapter_factory),
) -> PreviewOut:
    user, connection = lms
    file = _own_file(session, user, file_id)
    note_file_opened(session, user.id, file.id)  # 파일럿 탐색 실험: 찾던 파일이면 성공(services/search_tasks.py)
    stored = session.scalars(sa.select(FileText).where(FileText.file_id == file.id)).first()
    kind = preview_kind(file.filename)

    if file.origin != FileOrigin.LMS_SUBMISSION:
        open_url = f"/api/files/{file.id}/content" if file.storage_key else None
        if kind == "image" and open_url:
            return PreviewOut(kind="image", source="upload", image_url=open_url, open_url=open_url)
        if stored is not None and stored.text:
            text, cut = decode_text(stored.text.encode("utf-8"))
            return PreviewOut(kind="code" if kind == "code" else "text", source="upload", text=text,
                              truncated=cut or stored.truncated, open_url=open_url)
        return PreviewOut(kind="none", source="upload", open_url=open_url, message="미리 볼 글자가 없는 파일입니다")

    title, submitted_at = _submission_info(session, file)
    base = PreviewOut(kind="none", source="eclass", open_url=f"/api/files/{file.id}/eclass",
                      assignment_title=title, submitted_at=submitted_at)
    if stored is not None and stored.text:
        text, cut = decode_text(stored.text.encode("utf-8"))
        return base.model_copy(update={"kind": "text", "source": "stored", "text": text, "truncated": cut or stored.truncated})
    if kind == "image":
        return base.model_copy(update={"kind": "image", "image_url": f"/api/files/{file.id}/eclass"})
    limit = MAX_TEXT_FETCH_BYTES if kind in ("code", "text") else MAX_ZIP_FETCH_BYTES if kind == "zip" else None
    if limit is None:
        return base.model_copy(update={"message": "다모아에서 미리 볼 수 없는 형식입니다. 내려받아 열어 주세요"})
    if file.size_bytes is not None and file.size_bytes > limit:
        return base.model_copy(update={"message": f"{limit // (1024 * 1024)}MB보다 커서 미리 보지 않습니다. 내려받아 열어 주세요"})
    try:
        adapter, att = _fresh_attachment(session, connection, file, factory)
        with adapter:
            if att.size_bytes is not None and att.size_bytes > limit:
                return base.model_copy(update={"message": "파일이 커서 미리 보지 않습니다. 내려받아 열어 주세요"})
            data = adapter.download_attachment(att)
    except LmsError as exc:
        raise _lms_error(exc) from None
    if len(data) > limit:
        return base.model_copy(update={"message": "파일이 커서 미리 보지 않습니다. 내려받아 열어 주세요"})
    if kind in ("code", "text"):
        text, cut = decode_text(data)
        return base.model_copy(update={"kind": kind, "text": text, "truncated": cut})
    listing = list_zip(data)
    if listing.error is not None:
        return base.model_copy(update={"message": "압축 파일을 읽지 못했습니다. 내려받아 열어 주세요"})
    return base.model_copy(update={
        "kind": "zip", "zip_total": listing.total,
        "zip_entries": [ZipEntryOut(name=e.name, size=e.size, is_dir=e.is_dir) for e in listing.entries],
    })


_ERROR_PAGE = """<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>다모아</title></head>
<body style="font-family:system-ui,'Malgun Gothic',sans-serif;max-width:560px;margin:48px auto;padding:0 16px;color:#0f172a">
<h1 style="font-size:18px">파일을 열지 못했습니다</h1><p>{message}</p>
<p><a href="/settings">설정(eClass 토큰)</a></p></body></html>"""


@router.get("/files/{file_id}/eclass", response_model=None)
def eclass_redirect(
    file_id: uuid.UUID,
    request: Request,
    session: Session = Depends(get_session),
    lms: tuple[User, LmsConnection] = Depends(get_lms),
    factory: AdapterFactory = Depends(get_adapter_factory),
) -> Response:
    """새 탭으로 연 '내려받기'가 실패하면 JSON 대신 한국어 안내 화면을 보인다(사진 <img>는 화면이 따로 처리)."""
    try:
        return _eclass_redirect(file_id, session, lms, factory)
    except HTTPException as exc:
        if "text/html" not in request.headers.get("accept", ""):
            raise
        message = exc.detail.get("message", "") if isinstance(exc.detail, dict) else str(exc.detail)
        return HTMLResponse(_ERROR_PAGE.format(message=html.escape(message)), status_code=exc.status_code,
                            headers={"Cache-Control": "no-store"})


def _eclass_redirect(
    file_id: uuid.UUID, session: Session, lms: tuple[User, LmsConnection], factory: AdapterFactory
) -> RedirectResponse:
    user, connection = lms
    file = _own_file(session, user, file_id)
    if file.origin != FileOrigin.LMS_SUBMISSION:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "eClass 제출 파일이 아닙니다"})
    try:
        adapter, att = _fresh_attachment(session, connection, file, factory)
        adapter.close()
    except LmsError as exc:
        raise _lms_error(exc) from None
    url = httpx.URL(str(att.download_url))
    base = httpx.URL(connection.base_url)
    # 열린 리다이렉트를 막는다: 연결한 eClass와 같은 호스트의 https 주소만
    if url.scheme != "https" or url.host != base.host:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail={"message": "eClass가 알 수 없는 주소를 주었습니다"})
    return RedirectResponse(
        str(url), status_code=status.HTTP_302_FOUND,
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )


# ---------------------------------------------------------------------------
# POST /api/reuse (자료 재사용률 바탕 기록)
# ---------------------------------------------------------------------------


class ReuseIn(BaseModel):
    kind: Literal["course", "file", "related", "artifact"]
    id: uuid.UUID
    via: Literal["timeline", "course", "related", "search", "home", "tools"] = "timeline"


@router.post("/reuse", status_code=status.HTTP_204_NO_CONTENT)
def record_reuse(
    body: ReuseIn,
    session: Session = Depends(get_session),
    lms: tuple[User, LmsConnection] = Depends(get_lms),
) -> None:
    """자료 재사용률 바탕 기록(정의는 app/domain/services/reuse.py, docs/metrics.md).

    - 과목·파일: 지난 학기 것을 열 때만 reuse.open. 이번 학기·학기 모름은 남기지 않는다
    - AI 결과물: 만든 날(한국 날짜) 다음 날 이후에 열 때만 reuse.artifact_open(만든 직후 자동으로 열리는 것은 제외)
    """
    user, _ = lms
    if body.kind == "artifact":
        artifact = session.get(Artifact, body.id)
        if artifact is None or artifact.user_id != user.id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "산출물이 없습니다"})
        days = (kst_date(utcnow()) - kst_date(artifact.created_at)).days
        if days < 1:
            return
        content = artifact.content if isinstance(artifact.content, dict) else {}
        log_event(session, REUSE_ARTIFACT, user_id=user.id,
                  props={"kind": "artifact", "via": body.via, "tool": content.get("tool"), "days_since": days,
                         "ref_id": str(artifact.id)})
        session.commit()
        return
    if body.kind == "file":
        file = _own_file(session, user, body.id)
        term_id, origin = file.term_id, str(file.origin)
    else:
        course = _own_course(session, user, body.id)
        term_id, origin = course.term_id, None
    past = past_term(session.scalars(sa.select(Term).where(Term.user_id == user.id)).all(), term_id)
    if past is None:
        return  # 이번 학기·학기 모름은 '다시 꺼내 씀'이 아니다
    props: dict[str, object] = {
        "kind": body.kind, "via": body.via, "term_year": past.term.year, "semesters_ago": past.semesters_ago,
        "ref_id": str(body.id),  # 11/16부터: 자료 기준 재사용률(같은 자료를 여러 번 열어도 하나로)
    }
    if origin is not None:
        props["origin"] = origin
    log_event(session, REUSE_OPEN, user_id=user.id, props=props)
    session.commit()
