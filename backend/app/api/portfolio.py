"""포트폴리오 API(C안, 11/16). 자체 구현, 설명은 docs/portfolio.md.

프로젝트: GET/POST /api/projects, GET/PATCH/DELETE /api/projects/{id}, PUT /api/projects/{id}/links,
          GET /api/projects/{id}/candidates, POST·DELETE /api/projects/{id}/files[/{file_id}]
          11/26: 프로젝트마다 과목(courses.kind=PROJECT)이 하나 있다(course_id). 제목(과 종류)만으로 만들 수 있고,
          자료는 그 과목 화면(/api/courses/{course_id})에서 올리고 옮긴다. 지우면 과목도 지운다(파일은 남음)
수상·자격·어학: GET/POST /api/profile-items, PATCH/DELETE /api/profile-items/{id},
          POST /api/profile-items/{id}/evidence(내 PC) · /evidence/register(배포 서버 Blob) · DELETE …/evidence
수상 사진(11/19): POST /api/profile-photos(내 PC) · /api/profile-photos/register(배포 서버 Blob) → 새 수상 등록에 photo_file_id,
          PUT /api/profile-items/{id}/photo(바꾸기·사진 없던 수상에 붙이기). 사진은 내 화면에서만(공개 화면에 없음)
프로필 카드(11/19 후보 22): GET/PUT /api/profile-card(이름·희망 직무·한 줄 소개·기술 태그·개수)
공개 프로필: GET/PUT /api/public-profile(내 설정), GET /api/public/{slug}(로그인 없이, 켜져 있고 '공개'로 표시한 것만)
"""

from __future__ import annotations

import hashlib
import os
import uuid
from datetime import date, datetime
from datetime import UTC, timedelta
from typing import Any
from urllib.parse import urlsplit

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Response, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_storage_dir
from app.api.files import FileOut, _own_blob_path, file_out, remove_unused_blobs
from app.db import get_session
from app.domain.models import (
    Assignment,
    Course,
    CourseKind,
    File,
    FileOrigin,
    ProfileItem,
    ProfileItemKind,
    Project,
    ProjectFile,
    ProjectKind,
    ProjectLink,
    ProjectScope,
    ProjectStatus,
    PublicProfile,
    Source,
    Submission,
    SubmissionFile,
    Term,
    User,
    utcnow,
)
from app.domain.models.projects import default_scope, new_project_course
from app.domain.services.metrics import log_event
from app.domain.services.reuse import REUSE_PORTFOLIO, past_term, user_terms
from app.domain.services.portfolio import (
    DEFAULT_NOTIFY_DAYS,
    PORTFOLIO_KINDS,
    TEMPLATES,
    SlugError,
    TagError,
    check_slug,
    clean_sections,
    clean_tags,
    default_expiry,
    expiry_of,
    progress_of,
    random_slug,
    section_texts,
    tag_suggestions,
    template_for,
)
from app.domain.services.profile_photos import MAX_PHOTO_BYTES, PhotoError, clean_photo
from app.domain.services.timeline import term_label
from app.domain.services.uploads import MAX_UPLOAD_BYTES, _storage_key, _write_blob, clean_filename, ensure_local_blob
from app.config import settings
from app.domain.services.my_files import MyFileError, check_room, unreferenced_keys
from app.integrations.blob_store import BLOB_KEY_PREFIX, BlobReadError, blob_enabled, delete_blob, read_blob

router = APIRouter(tags=["portfolio"])

MAX_LINKS = 20
MAX_EVIDENCE_BYTES = 20 * 1024 * 1024


def _today() -> date:
    """한국 날짜(만료 D-day 기준). 시험에서 바꿔 끼운다."""
    return (datetime.now(UTC) + timedelta(hours=9)).date()


def _not_found(what: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": f"{what}이(가) 없습니다"})


def _bad(message: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"message": message})


# ---------------------------------------------------------------------------
# 프로젝트
# ---------------------------------------------------------------------------


class TemplateOut(BaseModel):
    key: str
    kind: str
    name: str
    description: str
    sections: list[str]


class CourseRef(BaseModel):
    id: uuid.UUID
    name: str
    term_label: str


SCOPE_LABEL = {ProjectScope.SCHOOL: "학교 프로젝트", ProjectScope.EXTERNAL: "학교 밖 활동"}


class ProjectSummaryOut(BaseModel):
    id: uuid.UUID
    kind: str
    kind_label: str
    title: str
    status: str
    course_id: uuid.UUID  # 11/26 이 프로젝트의 과목(과목 화면 /courses/{course_id})
    scope: str  # SCHOOL / EXTERNAL
    scope_label: str
    related_course: CourseRef | None
    start_date: date | None
    end_date: date | None
    progress_done: int
    progress_total: int
    is_public: bool
    updated_at: datetime
    # 12/8 모음을 프로젝트로 합침: 포트폴리오 탭에 보일지, 다음 할 일 한 줄과 날짜
    in_portfolio: bool = True
    next_todo: str | None = None
    next_due: date | None = None


class SectionOut(BaseModel):
    key: str
    title: str
    source: str  # text / role / period / files / links
    body: str  # text 항목의 글(그 밖에는 빈 글)
    filled: bool


class LinkOut(BaseModel):
    label: str
    url: str


class ProjectFileOut(BaseModel):
    file: FileOut
    assignment_title: str | None


class ProjectDetailOut(ProjectSummaryOut):
    template_key: str
    summary: str | None
    role: str | None
    sections: list[SectionOut]
    links: list[LinkOut]
    files: list[ProjectFileOut]


class ProjectCreate(BaseModel):
    """11/26: 제목만 있으면 된다. 템플릿을 고르지 않으면 종류(kind, 없으면 팀 프로젝트)의 템플릿을 쓴다."""

    title: str = Field(min_length=1, max_length=255)
    template_key: str | None = None
    kind: ProjectKind | None = None
    scope: ProjectScope | None = None  # 없으면 default_scope(종류·연결 과목)
    related_course_id: uuid.UUID | None = None
    start_date: date | None = None
    end_date: date | None = None
    in_portfolio: bool | None = None  # 없으면 종류로 정함(예전 프로젝트 종류는 켬, 예전 모음 종류는 끔)




class SectionIn(BaseModel):
    key: str
    body: str = ""


class ProjectPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    summary: str | None = Field(default=None, max_length=2000)
    role: str | None = Field(default=None, max_length=255)
    start_date: date | None = None
    end_date: date | None = None
    status: ProjectStatus | None = None
    related_course_id: uuid.UUID | None = None
    is_public: bool | None = None
    sections: list[SectionIn] | None = None
    scope: ProjectScope | None = None  # 11/26 학교 안·밖(과목 행에 저장)
    in_portfolio: bool | None = None  # 12/8
    next_todo: str | None = Field(default=None, max_length=200)
    next_due: date | None = None
    kind: ProjectKind | None = None  # 12/8 종류 바꾸기(템플릿도 그 종류의 것으로, 적은 글은 키가 같으면 남음)


class LinkIn(BaseModel):
    label: str = Field(default="", max_length=255)
    url: str = Field(max_length=2048)


def _own_project(session: Session, user: User, project_id: uuid.UUID) -> Project:
    project = session.get(Project, project_id)
    if project is None or project.user_id != user.id:
        raise _not_found("프로젝트")
    return project


def _own_course_or_none(session: Session, user: User, course_id: uuid.UUID | None) -> Course | None:
    if course_id is None:
        return None
    course = session.get(Course, course_id)
    if course is None or course.user_id != user.id:
        raise _bad("고른 과목이 없습니다")
    if course.kind != CourseKind.LECTURE:
        raise _bad("연결 과목에는 수업 과목만 고를 수 있습니다")
    return course


def _course_ref(session: Session, course_id: uuid.UUID | None) -> CourseRef | None:
    if course_id is None:
        return None
    course = session.get(Course, course_id)
    if course is None:
        return None
    term = session.get(Term, course.term_id) if course.term_id is not None else None
    return CourseRef(id=course.id, name=course.name, term_label=term_label(term))


def _counts(session: Session, project: Project) -> tuple[int, int]:
    files = session.scalar(sa.select(sa.func.count()).select_from(ProjectFile).where(ProjectFile.project_id == project.id)) or 0
    links = session.scalar(sa.select(sa.func.count()).select_from(ProjectLink).where(ProjectLink.project_id == project.id)) or 0
    return files, links


def _scope_of(project: Project) -> ProjectScope:
    course = project.course
    if course is not None and course.project_scope is not None:
        return course.project_scope
    return default_scope(project.kind, project.related_course_id)


def _summary(session: Session, project: Project) -> ProjectSummaryOut:
    files, links = _counts(session, project)
    done, total, _ = progress_of(project, files, links)
    scope = _scope_of(project)
    return ProjectSummaryOut(
        id=project.id, kind=str(project.kind), kind_label=template_for(project).name, title=project.title,
        status=str(project.status), course_id=project.course_id, scope=str(scope), scope_label=SCOPE_LABEL[scope],
        related_course=_course_ref(session, project.related_course_id),
        start_date=project.start_date, end_date=project.end_date, progress_done=done, progress_total=total,
        is_public=bool(project.is_public), updated_at=project.updated_at,
        in_portfolio=bool(project.in_portfolio), next_todo=project.next_todo, next_due=project.next_due,
    )


def _assignment_titles(session: Session, file_ids: list[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not file_ids:
        return {}
    rows = session.execute(
        sa.select(SubmissionFile.file_id, Assignment.title)
        .join(Submission, Submission.id == SubmissionFile.submission_id)
        .join(Assignment, Assignment.id == Submission.assignment_id)
        .where(SubmissionFile.file_id.in_(file_ids))
    ).all()
    return {fid: title for fid, title in rows}


def _detail(session: Session, project: Project) -> ProjectDetailOut:
    base = _summary(session, project)
    template = template_for(project)
    files, links = _counts(session, project)
    _, _, done = progress_of(project, files, links)
    texts = section_texts(project)
    rows = session.scalars(sa.select(ProjectFile).where(ProjectFile.project_id == project.id).order_by(ProjectFile.position)).all()
    titles = _assignment_titles(session, [r.file_id for r in rows])
    link_rows = session.scalars(sa.select(ProjectLink).where(ProjectLink.project_id == project.id).order_by(ProjectLink.position)).all()
    return ProjectDetailOut(
        **base.model_dump(),
        template_key=template.key, summary=project.summary, role=project.role,
        sections=[
            SectionOut(key=s.key, title=s.title, source=s.source, body=texts.get(s.key, "") if s.source == "text" else "",
                       filled=s.key in done)
            for s in template.sections
        ],
        links=[LinkOut(label=lk.label, url=lk.url) for lk in link_rows],
        files=[ProjectFileOut(file=file_out(session, r.file), assignment_title=titles.get(r.file_id)) for r in rows],
    )


@router.get("/portfolio/templates", response_model=list[TemplateOut])
def list_templates(user: User = Depends(get_current_user)) -> list[TemplateOut]:
    return [
        TemplateOut(key=t.key, kind=str(t.kind), name=t.name, description=t.description, sections=[s.title for s in t.sections])
        for t in TEMPLATES.values()
    ]


@router.get("/projects", response_model=list[ProjectSummaryOut])
def list_projects(session: Session = Depends(get_session), user: User = Depends(get_current_user)) -> list[ProjectSummaryOut]:
    projects = session.scalars(
        sa.select(Project).where(Project.user_id == user.id).order_by(Project.updated_at.desc())
    ).all()
    return [_summary(session, p) for p in projects]


@router.post("/projects", response_model=ProjectDetailOut, status_code=status.HTTP_201_CREATED)
def create_project(
    body: ProjectCreate, session: Session = Depends(get_session), user: User = Depends(get_current_user)
) -> ProjectDetailOut:
    if body.template_key is not None:
        template = TEMPLATES.get(body.template_key)
        if template is None:
            raise _bad("템플릿이 없습니다")
        if body.kind is not None and body.kind != template.kind:
            raise _bad("템플릿과 종류가 맞지 않습니다")
    else:
        kind = body.kind or ProjectKind.TEAM_PROJECT
        template = next(t for t in TEMPLATES.values() if t.kind == kind)
    if not body.title.strip():
        raise _bad("제목을 적어 주세요")
    if body.start_date and body.end_date and body.start_date > body.end_date:
        raise _bad("끝난 날짜가 시작한 날짜보다 앞입니다")
    course = _own_course_or_none(session, user, body.related_course_id)
    project = Project(
        user_id=user.id, kind=template.kind, title=body.title.strip(), template_key=template.key,
        related_course_id=course.id if course else None, sections=clean_sections(template, []), is_public=False,
        start_date=body.start_date, end_date=body.end_date,
        in_portfolio=body.in_portfolio if body.in_portfolio is not None else template.kind in PORTFOLIO_KINDS,
    )
    # 프로젝트의 과목(직접 만든 과목). 학기에 묶지 않는다
    project.course = new_project_course(project, body.scope)
    session.add(project)
    session.flush()
    log_event(session, "portfolio.project_created", user_id=user.id, props={
        "template": template.key, "with_course": course is not None, "scope": str(project.course.project_scope),
        "quick": body.template_key is None,
    })
    session.commit()
    return _detail(session, project)


@router.get("/projects/{project_id}", response_model=ProjectDetailOut)
def get_project(
    project_id: uuid.UUID, session: Session = Depends(get_session), user: User = Depends(get_current_user)
) -> ProjectDetailOut:
    return _detail(session, _own_project(session, user, project_id))


@router.patch("/projects/{project_id}", response_model=ProjectDetailOut)
def update_project(
    project_id: uuid.UUID, body: ProjectPatch, session: Session = Depends(get_session), user: User = Depends(get_current_user)
) -> ProjectDetailOut:
    project = _own_project(session, user, project_id)
    given = body.model_fields_set
    # 고치기 전에 모두 검사한다(틀린 값을 세션에 남기면 다음 요청에서 DB 제약에 걸림)
    if "title" in given and (body.title is None or not body.title.strip()):
        raise _bad("제목을 적어 주세요")
    start = body.start_date if "start_date" in given else project.start_date
    end = body.end_date if "end_date" in given else project.end_date
    if start and end and start > end:
        raise _bad("끝난 날짜가 시작한 날짜보다 앞입니다")
    course = _own_course_or_none(session, user, body.related_course_id) if "related_course_id" in given else None
    target = None
    if "kind" in given and body.kind is not None and body.kind != project.kind:
        target = next(t for t in TEMPLATES.values() if t.kind == body.kind)
        keep = {s.key for s in target.sections if s.source == "text"}
        texts = section_texts(project)
        if any(v.strip() and k not in keep for k, v in texts.items()):
            raise _bad("적어 둔 글 중 새 종류에 없는 항목이 있어 종류를 바꾸지 않았습니다. 그 글을 먼저 옮겨 주세요")
    if "title" in given and body.title is not None:
        project.title = body.title.strip()
    for name in ("summary", "role"):
        if name in given:
            value = getattr(body, name)
            setattr(project, name, value.strip() or None if isinstance(value, str) else None)
    project.start_date, project.end_date = start, end
    if "status" in given and body.status is not None:
        project.status = body.status
    if "related_course_id" in given:
        project.related_course_id = course.id if course else None
    if "is_public" in given and body.is_public is not None:
        project.is_public = body.is_public
    if "scope" in given and body.scope is not None:
        project.course.project_scope = body.scope
        project.updated_at = utcnow()  # 과목 행만 바뀌어도 목록을 최근 고친 순으로
    if "in_portfolio" in given and body.in_portfolio is not None:
        project.in_portfolio = body.in_portfolio
    if "next_todo" in given:
        project.next_todo = (body.next_todo or "").strip() or None
    if "next_due" in given:
        project.next_due = body.next_due
    if target is not None:
        project.kind = target.kind
        project.template_key = target.key
        kept = section_texts(project)
        project.sections = clean_sections(target, [{"key": k, "body": v} for k, v in kept.items()])
    if "sections" in given and body.sections is not None:
        merged = section_texts(project) | {s.key: s.body for s in body.sections}
        project.sections = clean_sections(template_for(project), [{"key": k, "body": v} for k, v in merged.items()])
    session.commit()
    return _detail(session, project)


@router.delete("/projects/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_project(project_id: uuid.UUID, session: Session = Depends(get_session), user: User = Depends(get_current_user)) -> Response:
    """프로젝트 글·링크·산출물 연결과 프로젝트 과목을 지운다. 파일 자체(제출물·올린 자료)는 그대로 남는다.

    프로젝트 과목에 넣어 둔 파일은 과목 칸이 비어 '분류 안 된 파일'로 돌아간다(files.course_id SET NULL).
    그 과목에 만든 AI 산출물은 과목과 함께 지워진다(artifacts.course_id CASCADE).
    """
    project = _own_project(session, user, project_id)
    course = project.course
    session.delete(project)
    if course is not None:
        session.execute(sa.update(File).where(File.course_id == course.id).values(course_id=None, week_no=None))
        session.delete(course)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _check_url(url: str) -> str:
    url = url.strip()
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise _bad(f"링크는 http:// 또는 https:// 로 시작해야 합니다: {url[:80]}")
    return url


@router.put("/projects/{project_id}/links", response_model=ProjectDetailOut)
def replace_links(
    project_id: uuid.UUID, body: list[LinkIn], session: Session = Depends(get_session), user: User = Depends(get_current_user)
) -> ProjectDetailOut:
    """링크는 주소와 이름만 저장한다(그 주소를 읽어 오지 않음, 크롤링 금지)."""
    project = _own_project(session, user, project_id)
    if len(body) > MAX_LINKS:
        raise _bad(f"링크는 {MAX_LINKS}개까지 넣을 수 있습니다")
    cleaned = [(lk.label.strip() or urlsplit(lk.url.strip()).netloc, _check_url(lk.url)) for lk in body if lk.url.strip()]
    session.execute(sa.delete(ProjectLink).where(ProjectLink.project_id == project.id))
    for i, (label, url) in enumerate(cleaned):
        session.add(ProjectLink(project_id=project.id, label=label[:255], url=url, position=i))
    project.updated_at = utcnow()  # 목록을 최근 고친 순으로
    session.commit()
    session.refresh(project)
    return _detail(session, project)


class CandidateOut(BaseModel):
    file: FileOut
    assignment_title: str | None
    submitted_at: datetime | None
    added: bool


@router.get("/projects/{project_id}/candidates", response_model=list[CandidateOut])
def file_candidates(
    project_id: uuid.UUID, session: Session = Depends(get_session), user: User = Depends(get_current_user)
) -> list[CandidateOut]:
    """산출물 후보: 이 프로젝트 과목에 올린 자료(11/26) + 연결한 수업 과목의 eClass 제출 파일(지금 제출본)과 올린 자료."""
    project = _own_project(session, user, project_id)
    added = set(session.scalars(sa.select(ProjectFile.file_id).where(ProjectFile.project_id == project.id)).all())
    own = session.scalars(
        sa.select(File).where(
            File.user_id == user.id, File.course_id == project.course_id,
            File.origin == FileOrigin.USER_UPLOAD, File.superseded_by_id.is_(None),
        ).order_by(File.created_at.desc())
    ).all()
    mine = [CandidateOut(file=file_out(session, f), assignment_title=None, submitted_at=None, added=f.id in added) for f in own]
    if project.related_course_id is None:
        return mine
    submitted = session.execute(
        sa.select(File, Assignment.title, Submission.submitted_at)
        .join(SubmissionFile, SubmissionFile.file_id == File.id)
        .join(Submission, Submission.id == SubmissionFile.submission_id)
        .join(Assignment, Assignment.id == Submission.assignment_id)
        .where(Assignment.course_id == project.related_course_id, Submission.user_id == user.id, File.user_id == user.id)
        .order_by(Submission.submitted_at.desc().nulls_last(), File.filename)
    ).all()
    uploads = session.scalars(
        sa.select(File).where(
            File.user_id == user.id, File.course_id == project.related_course_id,
            File.origin == FileOrigin.USER_UPLOAD, File.superseded_by_id.is_(None),
        ).order_by(File.created_at.desc())
    ).all()
    out = mine + [
        CandidateOut(file=file_out(session, f), assignment_title=t, submitted_at=at, added=f.id in added) for f, t, at in submitted
    ]
    out += [CandidateOut(file=file_out(session, f), assignment_title=None, submitted_at=None, added=f.id in added) for f in uploads]
    return out


class FileRef(BaseModel):
    file_id: uuid.UUID


@router.post("/projects/{project_id}/files", response_model=ProjectDetailOut)
def add_project_file(
    project_id: uuid.UUID, body: FileRef, session: Session = Depends(get_session), user: User = Depends(get_current_user)
) -> ProjectDetailOut:
    project = _own_project(session, user, project_id)
    file = session.get(File, body.file_id)
    if file is None or file.user_id != user.id:
        raise _not_found("파일")
    exists = session.scalar(sa.select(ProjectFile.id).where(ProjectFile.project_id == project.id, ProjectFile.file_id == file.id))
    if exists is None:
        last = session.scalar(sa.select(sa.func.max(ProjectFile.position)).where(ProjectFile.project_id == project.id))
        session.add(ProjectFile(project_id=project.id, file_id=file.id, position=(last or 0) + 1))
        project.updated_at = utcnow()
        try:
            session.flush()  # 같은 파일을 동시에 두 번 넣으면 여기서 걸린다(기록보다 먼저, 11/16 검토)
            if file.course_id is not None:
                # 과목 자료를 포트폴리오로 가져오면 재사용(11/16 결정: 학기 무관). 지난 학기인지도 함께 남긴다
                past = past_term(user_terms(session, user.id), file.term_id)
                log_event(session, REUSE_PORTFOLIO, user_id=user.id,
                          props={"origin": str(file.origin), "past": past is not None,
                                 "semesters_ago": past.semesters_ago if past else None, "ref_id": str(file.id)})
            session.commit()
        except IntegrityError:  # 같은 파일을 동시에 두 번 누름
            session.rollback()
    return _detail(session, project)


@router.delete("/projects/{project_id}/files/{file_id}", response_model=ProjectDetailOut)
def remove_project_file(
    project_id: uuid.UUID, file_id: uuid.UUID, session: Session = Depends(get_session), user: User = Depends(get_current_user)
) -> ProjectDetailOut:
    project = _own_project(session, user, project_id)
    gone = session.execute(sa.delete(ProjectFile).where(ProjectFile.project_id == project.id, ProjectFile.file_id == file_id))
    if gone.rowcount:
        project.updated_at = utcnow()
    session.commit()
    return _detail(session, project)


# ---------------------------------------------------------------------------
# 수상·자격·어학
# ---------------------------------------------------------------------------

_KIND_LABEL = {ProfileItemKind.AWARD: "수상", ProfileItemKind.CERTIFICATION: "자격증", ProfileItemKind.LANGUAGE_SCORE: "어학"}


class EvidenceOut(BaseModel):
    id: uuid.UUID
    filename: str
    has_content: bool


class PhotoOut(BaseModel):
    """수상 사진. 화면은 /api/files/{id}/content로 연다(본인만)."""

    id: uuid.UUID
    filename: str
    content_type: str | None
    size_bytes: int | None
    has_content: bool


class ProfileItemOut(BaseModel):
    id: uuid.UUID
    kind: str
    kind_label: str
    title: str
    issuer: str | None
    acquired_on: date | None
    expires_on: date | None
    score: str | None
    notify: bool
    notify_days_before: int | None
    is_public: bool
    days_left: int | None
    expiry_state: str  # none / ok / soon / notify / expired
    evidence: EvidenceOut | None
    photo: PhotoOut | None  # 수상만. 사진 없는 기존 수상은 None('사진 올리기' 카드)
    created_at: datetime


class ProfileItemIn(BaseModel):
    kind: ProfileItemKind
    title: str = Field(min_length=1, max_length=255)
    issuer: str | None = Field(default=None, max_length=255)
    acquired_on: date | None = None
    expires_on: date | None = None
    score: str | None = Field(default=None, max_length=50)
    notify: bool = True
    is_public: bool = False
    photo_file_id: uuid.UUID | None = None  # 새 수상은 필수(먼저 /api/profile-photos로 올린 사진)


class ProfileItemPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    issuer: str | None = Field(default=None, max_length=255)
    acquired_on: date | None = None
    expires_on: date | None = None
    score: str | None = Field(default=None, max_length=50)
    notify: bool | None = None
    is_public: bool | None = None


def _photo_out(file: File) -> PhotoOut:
    return PhotoOut(id=file.id, filename=file.filename, content_type=file.content_type, size_bytes=file.size_bytes,
                    has_content=file.storage_key is not None)


def _item_out(session: Session, item: ProfileItem) -> ProfileItemOut:
    exp = expiry_of(item, _today())
    evidence = session.get(File, item.evidence_file_id) if item.evidence_file_id is not None else None
    photo = session.get(File, item.photo_file_id) if item.photo_file_id is not None else None
    return ProfileItemOut(
        id=item.id, kind=str(item.kind), kind_label=_KIND_LABEL[ProfileItemKind(item.kind)], title=item.title,
        issuer=item.issuer, acquired_on=item.acquired_on, expires_on=item.expires_on, score=item.score,
        notify=item.notify_days_before is not None, notify_days_before=item.notify_days_before,
        is_public=bool(item.is_public), days_left=exp.days_left, expiry_state=exp.state,
        evidence=EvidenceOut(id=evidence.id, filename=evidence.filename, has_content=evidence.storage_key is not None)
        if evidence is not None else None,
        photo=_photo_out(photo) if photo is not None else None,
        created_at=item.created_at,
    )


def _own_item(session: Session, user: User, item_id: uuid.UUID) -> ProfileItem:
    item = session.get(ProfileItem, item_id)
    if item is None or item.user_id != user.id:
        raise _not_found("항목")
    return item


def _check_dates(acquired: date | None, expires: date | None) -> None:
    if acquired and expires and acquired > expires:
        raise _bad("만료일이 취득·응시일보다 앞입니다")


@router.get("/profile-items", response_model=list[ProfileItemOut])
def list_items(session: Session = Depends(get_session), user: User = Depends(get_current_user)) -> list[ProfileItemOut]:
    items = session.scalars(
        sa.select(ProfileItem).where(ProfileItem.user_id == user.id)
        .order_by(ProfileItem.acquired_on.desc().nulls_last(), ProfileItem.created_at.desc())
    ).all()
    return [_item_out(session, i) for i in items]


@router.post("/profile-items", response_model=ProfileItemOut, status_code=status.HTTP_201_CREATED)
def create_item(body: ProfileItemIn, session: Session = Depends(get_session), user: User = Depends(get_current_user)) -> ProfileItemOut:
    title = body.title.strip()
    if not title:
        raise _bad("이름을 적어 주세요")
    expires = body.expires_on if "expires_on" in body.model_fields_set else default_expiry(body.kind, body.acquired_on)
    _check_dates(body.acquired_on, expires)
    # 새 수상은 사진이 있어야 저장한다(11/19 결정 7). 사진은 먼저 /api/profile-photos로 올린다
    photo: File | None = None
    if body.kind == ProfileItemKind.AWARD:
        if body.photo_file_id is None:
            raise _bad("수상은 사진을 함께 올려야 저장됩니다")
        photo = _own_photo(session, user, body.photo_file_id)
    elif body.photo_file_id is not None:
        raise _bad("사진은 수상에만 붙입니다")
    # 같은 종류·이름·날짜·기관이 이미 있으면 덮어쓰지 않는다(11/16 검토: 다시 등록하면 공개 표시가 몰래 꺼지던 문제)
    issuer = (body.issuer or "").strip() or None
    same = session.scalars(
        sa.select(ProfileItem).where(
            ProfileItem.user_id == user.id, ProfileItem.kind == body.kind, ProfileItem.title == title,
            ProfileItem.acquired_on.is_(None) if body.acquired_on is None else ProfileItem.acquired_on == body.acquired_on,
            ProfileItem.issuer.is_(None) if issuer is None else ProfileItem.issuer == issuer,
        )
    ).first()
    if same is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"message": "같은 종류·이름·날짜·기관의 항목이 이미 있습니다. 목록에서 고치거나 지운 뒤 다시 등록해 주세요"},
        )
    created = True
    item = ProfileItem(user_id=user.id, kind=body.kind, title=title)
    session.add(item)
    item.issuer = issuer
    item.acquired_on = body.acquired_on
    if item.expires_on != expires:
        item.expiry_notified_at = None
    item.expires_on = expires
    item.score = (body.score or "").strip() or None if body.kind == ProfileItemKind.LANGUAGE_SCORE else None
    item.notify_days_before = DEFAULT_NOTIFY_DAYS if body.notify and expires is not None else None
    item.is_public = body.is_public
    item.photo_file_id = photo.id if photo is not None else None
    session.flush()
    if created:
        log_event(session, "portfolio.profile_item_created", user_id=user.id,
                  props={"kind": str(body.kind), "with_photo": photo is not None})
    session.commit()
    return _item_out(session, item)


@router.patch("/profile-items/{item_id}", response_model=ProfileItemOut)
def update_item(
    item_id: uuid.UUID, body: ProfileItemPatch, session: Session = Depends(get_session), user: User = Depends(get_current_user)
) -> ProfileItemOut:
    item = _own_item(session, user, item_id)
    given = body.model_fields_set
    acquired = body.acquired_on if "acquired_on" in given else item.acquired_on
    expires = body.expires_on if "expires_on" in given else item.expires_on
    _check_dates(acquired, expires)
    if "title" in given and not (body.title or "").strip():
        raise _bad("이름을 적어 주세요")
    if "title" in given:
        item.title = (body.title or "").strip()
    if "issuer" in given:
        item.issuer = (body.issuer or "").strip() or None
    if "score" in given:
        item.score = (body.score or "").strip() or None
    if expires != item.expires_on:
        item.expiry_notified_at = None
    item.acquired_on, item.expires_on = acquired, expires
    if "notify" in given and body.notify is not None:
        item.notify_days_before = DEFAULT_NOTIFY_DAYS if body.notify else None
    if item.expires_on is None:
        item.notify_days_before = None
    if "is_public" in given and body.is_public is not None:
        item.is_public = body.is_public
    session.commit()
    return _item_out(session, item)


@router.delete("/profile-items/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_item(item_id: uuid.UUID, session: Session = Depends(get_session), user: User = Depends(get_current_user)) -> Response:
    """항목만 지운다. 증빙 파일은 남는다(지우지 않고 남기기, 인수인계 11/4)."""
    session.delete(_own_item(session, user, item_id))
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _room_for(session: Session, user: User, incoming: int) -> None:
    """1인 저장 상한(결정 11). 증빙·수상 사진도 내 파일 용량에 든다. 넘으면 413.

    Blob 실물은 여기서 지우지 않는다(11/20 재검토 6번). 예전에는 413을 낼 때 확인 없이 지워, 이미 등록한 내 파일의 경로로
    다시 등록하면 그 파일의 실물이 사라졌다. Blob 등록 경로(register_evidence, register_photo)는 모두 거절을 받아
    _drop_rejected_blob으로 어느 행도 쓰지 않는 실물만 지운다.
    """
    try:
        check_room(session, user.id, incoming, int(settings.STORAGE_LIMIT_BYTES))
    except MyFileError as exc:
        raise HTTPException(status_code=exc.status, detail={"message": exc.message}) from None


def _save_evidence(session: Session, user: User, item: ProfileItem, filename: str, content_type: str | None,
                   data: bytes, key: str | None, storage_dir: Any) -> ProfileItemOut:
    if len(data) > MAX_EVIDENCE_BYTES:
        raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                            detail={"message": f"증빙 파일은 {MAX_EVIDENCE_BYTES // (1024 * 1024)}MB까지 올릴 수 있습니다"})
    _room_for(session, user, len(data))
    name = clean_filename(filename)
    sha = hashlib.sha256(data).hexdigest()
    local = key is None
    if key is None:
        key = _storage_key(sha, name)
        _write_blob(storage_dir, key, data)
    file = File(
        user_id=user.id, origin=FileOrigin.PROFILE_EVIDENCE, source=Source.MANUAL, filename=name,
        content_type=(content_type or None) and content_type[:255], size_bytes=len(data), storage_key=key, sha256=sha,
    )
    session.add(file)
    session.flush()
    if local:
        # 행을 넣어 files 쓰기 잠금과 순서가 정해진 뒤 실물을 다시 본다(11/20 재검토 1번, uploads.ensure_local_blob 설명)
        ensure_local_blob(storage_dir, key, data)
    item.evidence_file_id = file.id
    session.commit()
    return _item_out(session, item)


@router.post("/profile-items/{item_id}/evidence", response_model=ProfileItemOut)
def upload_evidence(
    item_id: uuid.UUID, file: UploadFile, session: Session = Depends(get_session),
    user: User = Depends(get_current_user), storage_dir: Any = Depends(get_storage_dir),
) -> ProfileItemOut:
    """내 PC: 증빙 파일을 이 서버에 바로 올린다. 배포 서버는 /evidence/register(Blob)."""
    if os.environ.get("VERCEL"):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail={"message": "지금은 파일을 올릴 수 없습니다. 새로 고친 뒤 다시 올려 주세요"})
    item = _own_item(session, user, item_id)
    data = file.file.read(MAX_EVIDENCE_BYTES + 1)
    return _save_evidence(session, user, item, file.filename or "", file.content_type, data, None, storage_dir)


class EvidenceRegister(BaseModel):
    pathname: str
    filename: str
    content_type: str | None = None


@router.post("/profile-items/{item_id}/evidence/register", response_model=ProfileItemOut)
def register_evidence(
    item_id: uuid.UUID, body: EvidenceRegister, session: Session = Depends(get_session),
    user: User = Depends(get_current_user), storage_dir: Any = Depends(get_storage_dir),
) -> ProfileItemOut:
    if not blob_enabled():
        raise _bad("지금은 파일을 올릴 수 없습니다. 새로 고친 뒤 다시 올려 주세요")
    if not _own_blob_path(user, body.pathname):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail={"message": "내가 올린 파일이 아닙니다"})
    try:
        item = _own_item(session, user, item_id)
        try:
            data = read_blob(body.pathname, MAX_EVIDENCE_BYTES + 1)
        except BlobReadError as exc:
            raise _bad(str(exc)) from None
        return _save_evidence(session, user, item, body.filename, body.content_type, data, BLOB_KEY_PREFIX + body.pathname,
                              storage_dir)
    except HTTPException:
        _drop_rejected_blob(session, body.pathname)
        raise


def _drop_rejected_blob(session: Session, pathname: str) -> None:
    """등록을 거절하면 받은 Blob 실물을 지운다(11/19 검토 2번: 등록되지 않은 실물은 용량에도 안 잡히고 지울 길도 없음).

    경로가 u/<내 id>/ 아래인지 확인한 뒤에만 부른다. 그 경로를 이미 어느 files 행이 쓰면 지우지 않는다(11/20 재검토 6번:
    등록한 수상 사진 경로를 없는 항목의 증빙으로 다시 보내면 404와 함께 사진 실물이 사라졌다). 확인하지 못하면 지우지 않고
    정리 작업에 맡긴다. 지우기에 실패해도 거절은 그대로 내고, 남은 것은 하루 1회 정리가 지운다."""
    session.rollback()  # 거절 도중 남은 바뀐 내용은 버리고 DB를 새로 본다
    remove_unused_blobs(session, [pathname], reason="register_rejected")  # 잠금 아래에서 확인(11/20 재검토 4번 검증 3)


@router.delete("/profile-items/{item_id}/evidence", response_model=ProfileItemOut)
def unlink_evidence(item_id: uuid.UUID, session: Session = Depends(get_session), user: User = Depends(get_current_user)) -> ProfileItemOut:
    item = _own_item(session, user, item_id)
    item.evidence_file_id = None
    session.commit()
    return _item_out(session, item)


# ---------------------------------------------------------------------------
# 수상 사진(11/19 5번 묶음, 결정 7: 내 화면에서만 갤러리, 새 수상은 사진 필수)
# ---------------------------------------------------------------------------

_PHOTO_TYPES = ("image/jpeg", "image/png", "image/webp")


def _own_photo(session: Session, user: User, file_id: uuid.UUID) -> File:
    """내가 /api/profile-photos로 올린 사진인지. 남의 파일, 내 학습 자료, 사진이 아닌 증빙은 받지 않는다."""
    file = session.get(File, file_id)
    if (file is None or file.user_id != user.id or file.origin != FileOrigin.PROFILE_EVIDENCE
            or file.content_type not in _PHOTO_TYPES):
        raise _bad("고른 사진이 없습니다. 사진을 다시 올려 주세요")
    return file


def _photo_error(exc: PhotoError) -> HTTPException:
    return HTTPException(status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail={"message": str(exc)})


def _too_big_photo() -> HTTPException:
    return HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                         detail={"message": f"수상 사진은 {MAX_PHOTO_BYTES // (1024 * 1024)}MB까지 올릴 수 있습니다"})


def _photo_name(filename: str, ext: str) -> str:
    stem = os.path.splitext(clean_filename(filename))[0] or "수상 사진"
    return f"{stem[:200]}{ext}"


def _new_photo(session: Session, user: User, name: str, content_type: str, data: bytes, key: str,
               storage_dir: Any = None) -> PhotoOut:
    """증빙 파일과 같은 방식으로 files에 넣는다(origin=PROFILE_EVIDENCE, 과목 없음). 그래서 내 자료 목록·과목·검색·
    유사 파일 정리함·자동 분류에 나오지 않는다(그 목록들은 USER_UPLOAD·eClass 제출물·과목으로 고른다).
    storage_dir: 내 PC 저장일 때만. 행을 넣은 뒤 실물을 다시 본다(11/20 재검토 1번, uploads.ensure_local_blob 설명)."""
    file = File(
        user_id=user.id, origin=FileOrigin.PROFILE_EVIDENCE, source=Source.MANUAL, filename=name,
        content_type=content_type, size_bytes=len(data), storage_key=key, sha256=hashlib.sha256(data).hexdigest(),
    )
    session.add(file)
    session.flush()
    if storage_dir is not None:
        ensure_local_blob(storage_dir, key, data)
    log_event(session, "portfolio.photo_uploaded", user_id=user.id, props={"type": content_type, "bytes": len(data)})
    session.commit()
    return _photo_out(file)


@router.post("/profile-photos", response_model=PhotoOut, status_code=status.HTTP_201_CREATED)
def upload_photo(
    file: UploadFile, session: Session = Depends(get_session),
    user: User = Depends(get_current_user), storage_dir: Any = Depends(get_storage_dir),
) -> PhotoOut:
    """내 PC: 수상 사진을 이 서버에 바로 올린다. 형식을 확인하고 위치 등 촬영 정보를 한 번 더 지운 뒤 저장한다."""
    if os.environ.get("VERCEL"):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail={"message": "지금은 파일을 올릴 수 없습니다. 새로 고친 뒤 다시 올려 주세요"})
    data = file.file.read(MAX_PHOTO_BYTES + 1)
    if len(data) > MAX_PHOTO_BYTES:
        raise _too_big_photo()
    try:
        kind, clean = clean_photo(data)
    except PhotoError as exc:
        raise _photo_error(exc) from None
    name = _photo_name(file.filename or "", kind.ext)
    _room_for(session, user, len(clean))
    key = _storage_key(hashlib.sha256(clean).hexdigest(), name)
    _write_blob(storage_dir, key, clean)
    return _new_photo(session, user, name, kind.content_type, clean, key, storage_dir)


class PhotoRegister(BaseModel):
    pathname: str = Field(max_length=900)
    filename: str = Field(max_length=500)


@router.post("/profile-photos/register", response_model=PhotoOut, status_code=status.HTTP_201_CREATED)
def register_photo(
    body: PhotoRegister, session: Session = Depends(get_session), user: User = Depends(get_current_user),
) -> PhotoOut:
    """배포 서버: 브라우저가 Blob에 올린 사진을 등록한다. 서버가 Blob 실물을 다시 쓰지 못하므로 촬영 정보(EXIF 등)가
    남아 있으면 받지 않는다(화면은 늘 canvas로 다시 그려 올리므로 정상 흐름에서는 남아 있지 않다)."""
    if not blob_enabled():
        raise _bad("지금은 파일을 올릴 수 없습니다. 새로 고친 뒤 다시 올려 주세요")
    if not _own_blob_path(user, body.pathname):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail={"message": "내가 올린 파일이 아닙니다"})
    try:
        try:
            data = read_blob(body.pathname, MAX_PHOTO_BYTES + 1)
        except BlobReadError as exc:
            raise _bad(str(exc)) from None
        if len(data) > MAX_PHOTO_BYTES:
            raise _too_big_photo()
        try:
            kind, clean = clean_photo(data)
        except PhotoError as exc:
            raise _photo_error(exc) from None
        if clean != data:
            raise _bad("사진에 위치 등 촬영 정보가 남아 있습니다. 화면을 새로고침한 뒤 다시 올려 주세요")
        _room_for(session, user, len(data))
        return _new_photo(session, user, _photo_name(body.filename, kind.ext), kind.content_type, data,
                          BLOB_KEY_PREFIX + body.pathname)
    except HTTPException:
        _drop_rejected_blob(session, body.pathname)  # 촬영 정보·크기·형식·상한 거절 모두(이미 등록된 경로면 남김)
        raise


class PhotoRef(BaseModel):
    photo_file_id: uuid.UUID


@router.put("/profile-items/{item_id}/photo", response_model=ProfileItemOut)
def set_photo(
    item_id: uuid.UUID, body: PhotoRef, session: Session = Depends(get_session), user: User = Depends(get_current_user)
) -> ProfileItemOut:
    """사진 바꾸기, 사진 없던 기존 수상에 붙이기. 빼기는 없다(새 수상은 사진 필수라 바꾸기만). 옛 사진 파일은 남는다."""
    item = _own_item(session, user, item_id)
    if item.kind != ProfileItemKind.AWARD:
        raise _bad("사진은 수상에만 붙입니다")
    item.photo_file_id = _own_photo(session, user, body.photo_file_id).id
    session.commit()
    return _item_out(session, item)


# ---------------------------------------------------------------------------
# 공개 프로필
# ---------------------------------------------------------------------------


class PublicSettingsOut(BaseModel):
    slug: str | None
    suggested_slug: str
    is_enabled: bool
    headline: str | None
    public_name: str | None
    affiliation: str | None
    default_name: str  # 가입 이름(공개 이름을 비우면 이것)
    public_projects: int
    public_items: int
    hidden: int  # 공개하지 않은 프로젝트·항목 수


class PublicSettingsIn(BaseModel):
    slug: str = Field(max_length=64)
    is_enabled: bool = False
    headline: str | None = Field(default=None, max_length=255)
    public_name: str | None = Field(default=None, max_length=100)
    affiliation: str | None = Field(default=None, max_length=255)


def _settings_out(session: Session, user: User, profile: PublicProfile | None) -> PublicSettingsOut:
    rows = session.execute(sa.select(Project.is_public, Project.status).where(Project.user_id == user.id)).all()
    items = session.execute(sa.select(ProfileItem.is_public, sa.func.count()).where(ProfileItem.user_id == user.id).group_by(ProfileItem.is_public)).all()
    pub_p = sum(1 for flag, st in rows if flag and st != ProjectStatus.ARCHIVED)
    pub_i = sum(n for flag, n in items if flag)
    hidden = (len(rows) - pub_p) + sum(n for flag, n in items if not flag)
    return PublicSettingsOut(
        slug=profile.slug if profile else None, suggested_slug=random_slug(), is_enabled=bool(profile and profile.is_enabled),
        headline=profile.headline if profile else None, public_name=profile.public_name if profile else None,
        affiliation=profile.affiliation if profile else None, default_name=user.display_name,
        public_projects=pub_p, public_items=pub_i, hidden=hidden,
    )


@router.get("/public-profile", response_model=PublicSettingsOut)
def get_public_settings(session: Session = Depends(get_session), user: User = Depends(get_current_user)) -> PublicSettingsOut:
    profile = session.scalars(sa.select(PublicProfile).where(PublicProfile.user_id == user.id)).first()
    return _settings_out(session, user, profile)


@router.put("/public-profile", response_model=PublicSettingsOut)
def save_public_settings(
    body: PublicSettingsIn, session: Session = Depends(get_session), user: User = Depends(get_current_user)
) -> PublicSettingsOut:
    profile = session.scalars(sa.select(PublicProfile).where(PublicProfile.user_id == user.id)).first()
    if not body.is_enabled and profile is not None and profile.is_enabled:
        # 끄기는 늘 된다(11/16 검토: 주소 칸에 틀린 값이 있으면 끌 수 없어 공개 상태로 남던 문제). 다른 칸은 그대로
        profile.is_enabled = False
        session.commit()
        return _settings_out(session, user, profile)
    try:
        slug = check_slug(body.slug)
    except SlugError as exc:
        raise _bad(str(exc)) from None
    taken = session.scalar(sa.select(PublicProfile.user_id).where(PublicProfile.slug == slug))
    if taken is not None and taken != user.id:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={"message": "이미 다른 사람이 쓰는 주소입니다"})
    turned_on = body.is_enabled and not (profile and profile.is_enabled)
    if profile is None:
        profile = PublicProfile(user_id=user.id, slug=slug)
        session.add(profile)
    profile.slug = slug
    profile.is_enabled = body.is_enabled
    # 보낸 칸만 고친다. 한 줄 소개는 프로필 카드에서도 고치므로, 이 폼이 옛 값을 늘 덮어쓰면 카드에서 바꾼 값이
    # 조용히 되돌아간다(11/19 검토 10). 빼고 보내면 그대로 두고, 비우려면 null이나 빈 글을 보낸다
    given = body.model_fields_set
    if "headline" in given:
        profile.headline = (body.headline or "").strip() or None
    if "public_name" in given:
        profile.public_name = (body.public_name or "").strip() or None
    if "affiliation" in given:
        profile.affiliation = (body.affiliation or "").strip() or None
    try:
        session.flush()
    except IntegrityError:  # 같은 주소를 동시에 고름
        session.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={"message": "이미 다른 사람이 쓰는 주소입니다"}) from None
    if turned_on:
        log_event(session, "portfolio.public_enabled", user_id=user.id, props={})
    session.commit()
    return _settings_out(session, user, profile)


class PublicSection(BaseModel):
    title: str
    body: str


class PublicProject(BaseModel):
    title: str
    kind_label: str
    status: str
    start_date: date | None
    end_date: date | None
    role: str | None
    summary: str | None
    sections: list[PublicSection]
    links: list[LinkOut]


class PublicItem(BaseModel):
    kind: str
    kind_label: str
    title: str
    issuer: str | None
    acquired_on: date | None
    expires_on: date | None
    score: str | None


class PublicProfileOut(BaseModel):
    name: str
    affiliation: str | None
    headline: str | None
    desired_role: str | None  # 프로필 카드의 희망 직무(11/19)
    skill_tags: list[str]  # 프로필 카드의 기술 태그(11/19)
    projects: list[PublicProject]
    items: list[PublicItem]
    updated_at: datetime


@router.get("/public/{slug}", response_model=PublicProfileOut)
def public_profile(slug: str, response: Response, session: Session = Depends(get_session)) -> PublicProfileOut:
    """로그인 없이. 켜져 있는 프로필의 '공개'로 표시한 프로젝트·항목만. 과목·점수·파일·이메일은 넣지 않는다."""
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Robots-Tag"] = "noindex"
    profile = session.scalars(sa.select(PublicProfile).where(PublicProfile.slug == slug.lower())).first()
    if profile is None or not profile.is_enabled:
        raise _not_found("공개 프로필")
    user = session.get(User, profile.user_id)
    if user is None:
        raise _not_found("공개 프로필")
    projects = session.scalars(
        sa.select(Project).where(Project.user_id == user.id, Project.is_public.is_(True), Project.in_portfolio.is_(True),
                                 Project.status != ProjectStatus.ARCHIVED)
        .order_by(Project.start_date.desc().nulls_last(), Project.updated_at.desc())
    ).all()
    items = session.scalars(
        sa.select(ProfileItem).where(ProfileItem.user_id == user.id, ProfileItem.is_public.is_(True))
        .order_by(ProfileItem.acquired_on.desc().nulls_last())
    ).all()
    out_projects: list[PublicProject] = []
    stamps = [profile.updated_at]
    for p in projects:
        texts = section_texts(p)
        links = session.scalars(sa.select(ProjectLink).where(ProjectLink.project_id == p.id).order_by(ProjectLink.position)).all()
        out_projects.append(PublicProject(
            title=p.title, kind_label=template_for(p).name, status=str(p.status), start_date=p.start_date, end_date=p.end_date,
            role=p.role, summary=p.summary,
            sections=[PublicSection(title=s.title, body=texts[s.key]) for s in template_for(p).sections
                      if s.source == "text" and texts.get(s.key, "").strip()],
            links=[LinkOut(label=lk.label, url=lk.url) for lk in links],
        ))
        stamps.append(p.updated_at)
    out_items = [
        PublicItem(kind=str(i.kind), kind_label=_KIND_LABEL[ProfileItemKind(i.kind)], title=i.title, issuer=i.issuer,
                   acquired_on=i.acquired_on, expires_on=i.expires_on, score=i.score)
        for i in items
    ]
    stamps += [i.updated_at for i in items]
    # 방문자가 연 것이라 주인의 활동으로 남기지 않는다(M4 '그 달 활동 사용자'에 섞이지 않게, 11/16 검토)
    log_event(session, "portfolio.public_view", user_id=None, props={"profile_id": str(profile.id)})
    session.commit()
    return PublicProfileOut(
        name=profile.public_name or user.display_name, affiliation=profile.affiliation, headline=profile.headline,
        desired_role=profile.desired_role, skill_tags=_tags_of(profile),
        projects=out_projects, items=out_items, updated_at=max(s for s in stamps if s is not None),
    )


# ---------------------------------------------------------------------------
# 프로필 카드(11/19 후보 22): 포트폴리오 맨 위. 희망 직무·기술 태그는 public_profiles에 둔다(한 줄 소개와 같은 행)
# ---------------------------------------------------------------------------


class CardCounts(BaseModel):
    awards: int
    certifications: int
    languages: int
    projects: int  # 보관(ARCHIVED)은 빼고 센다


class ProfileCardOut(BaseModel):
    name: str  # 공개 이름(없으면 가입 이름)
    desired_role: str | None
    headline: str | None
    skill_tags: list[str]
    tag_suggestions: list[str]  # 프로젝트 '사용 기술'에서 모은 후보(이미 넣은 것은 뺌)
    counts: CardCounts
    is_public: bool  # 공개 링크가 켜져 있으면 희망 직무·한 줄 소개·기술 태그가 공개 화면 머리에도 나온다


class ProfileCardIn(BaseModel):
    desired_role: str | None = Field(default=None, max_length=100)
    headline: str | None = Field(default=None, max_length=255)
    skill_tags: list[str] | None = Field(default=None, max_length=100)


def _tags_of(profile: PublicProfile | None) -> list[str]:
    return [str(t) for t in (profile.skill_tags or []) if isinstance(t, str)] if profile is not None else []


def _card_out(session: Session, user: User, profile: PublicProfile | None) -> ProfileCardOut:
    kinds = dict(session.execute(
        sa.select(ProfileItem.kind, sa.func.count()).where(ProfileItem.user_id == user.id).group_by(ProfileItem.kind)
    ).all())
    projects = session.scalars(
        sa.select(Project).where(Project.user_id == user.id).order_by(Project.updated_at.desc())
    ).all()
    tags = _tags_of(profile)
    return ProfileCardOut(
        name=(profile.public_name if profile else None) or user.display_name,
        desired_role=profile.desired_role if profile else None,
        headline=profile.headline if profile else None,
        skill_tags=tags,
        tag_suggestions=tag_suggestions(list(projects), tags),
        counts=CardCounts(
            awards=kinds.get(ProfileItemKind.AWARD, 0), certifications=kinds.get(ProfileItemKind.CERTIFICATION, 0),
            languages=kinds.get(ProfileItemKind.LANGUAGE_SCORE, 0),
            projects=sum(1 for p in projects if p.status != ProjectStatus.ARCHIVED and p.in_portfolio),
        ),
        is_public=bool(profile and profile.is_enabled),
    )


def _my_profile(session: Session, user: User) -> PublicProfile | None:
    return session.scalars(sa.select(PublicProfile).where(PublicProfile.user_id == user.id)).first()


@router.get("/profile-card", response_model=ProfileCardOut)
def get_profile_card(session: Session = Depends(get_session), user: User = Depends(get_current_user)) -> ProfileCardOut:
    return _card_out(session, user, _my_profile(session, user))


@router.put("/profile-card", response_model=ProfileCardOut)
def save_profile_card(
    body: ProfileCardIn, session: Session = Depends(get_session), user: User = Depends(get_current_user)
) -> ProfileCardOut:
    """보낸 칸만 고친다. 공개 프로필 설정이 아직 없으면 꺼진 상태로 만든다(주소는 무작위 추천값, 켤 때 바꿀 수 있음)."""
    given = body.model_fields_set
    tags: list[str] | None = None
    if "skill_tags" in given:
        try:
            tags = clean_tags(body.skill_tags or [])
        except TagError as exc:
            raise _bad(str(exc)) from None
    profile = _my_profile(session, user)
    if profile is None:
        slug = random_slug()
        while session.scalar(sa.select(PublicProfile.id).where(PublicProfile.slug == slug)) is not None:
            slug = random_slug()
        profile = PublicProfile(user_id=user.id, slug=slug, is_enabled=False, skill_tags=[])
        session.add(profile)
    if "desired_role" in given:
        profile.desired_role = (body.desired_role or "").strip() or None
    if "headline" in given:
        profile.headline = (body.headline or "").strip() or None
    if tags is not None:
        profile.skill_tags = tags
    try:
        session.flush()
    except IntegrityError:  # 같은 사용자가 두 탭에서 동시에 처음 저장
        session.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail={"message": "다른 창에서 먼저 저장했습니다. 새로고침한 뒤 다시 저장해 주세요"}) from None
    session.commit()
    return _card_out(session, user, profile)

