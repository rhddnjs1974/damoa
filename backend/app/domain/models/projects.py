"""프로젝트·대외활동과 외부 링크.

정해진 형식이 없는 영역이라 템플릿(template_key)이 구조를 정하고, 본문은 sections(JSON)에 둔다.
외부 링크는 주소만 저장한다(크롤링하지 않음 — 인수인계 1절, 5.2).
"""

import uuid
from datetime import date
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa
from sqlalchemy import event
from sqlalchemy.orm import Mapped, Session, attributes, mapped_column, relationship

from app.db import Base
from app.domain.models.base import CreatedAtMixin, IdMixin, JSONList, TimestampMixin, enum_type
from app.domain.models.enums import CourseKind, ProjectKind, ProjectScope, ProjectStatus, Source

if TYPE_CHECKING:
    from app.domain.models.academic import Course
    from app.domain.models.files import File


class Project(IdMixin, TimestampMixin, Base):
    """프로젝트·대외활동·공모전 하나.

    sections 예: [{"key": "goal", "title": "목표", "body": "..."}, ...] — 키 목록은 템플릿이 정한다.

    11/26: 프로젝트마다 과목 행(courses.kind=PROJECT)이 하나 있고 course_id가 그것을 가리킨다(1:1).
    자료(파일)는 그 과목에 들어가 과목과 같은 방식으로 분류·목록·검색된다. 이 표는 포트폴리오 내용만 든다.
    title은 과목 이름(courses.name)과 같게 맞춘다(공개 프로필이 이 칸을 읽는다).
    """

    __tablename__ = "projects"
    __table_args__ = (
        sa.CheckConstraint(
            "start_date IS NULL OR end_date IS NULL OR start_date <= end_date",
            name="date_order",
        ),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    # 11/26 이 프로젝트의 과목(1:1). 과목을 지우면 프로젝트도 지운다
    course_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("courses.id", ondelete="CASCADE"), unique=True
    )
    kind: Mapped[ProjectKind] = mapped_column(enum_type(ProjectKind))
    title: Mapped[str] = mapped_column(sa.String(255))
    template_key: Mapped[str] = mapped_column(sa.String(64))  # 예: "team_project_v1"
    summary: Mapped[str | None] = mapped_column(sa.Text)
    role: Mapped[str | None] = mapped_column(sa.String(255))  # 내 역할
    start_date: Mapped[date | None] = mapped_column(sa.Date)
    end_date: Mapped[date | None] = mapped_column(sa.Date)
    status: Mapped[ProjectStatus] = mapped_column(
        enum_type(ProjectStatus), default=ProjectStatus.IN_PROGRESS
    )
    # 수업 프로젝트면 그 수업 과목(산출물 후보로 그 과목 제출 파일을 보인다). 프로젝트 과목은 고를 수 없다
    related_course_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("courses.id", ondelete="SET NULL"), index=True
    )
    sections: Mapped[list[Any]] = mapped_column(JSONList, default=list)
    is_public: Mapped[bool] = mapped_column(sa.Boolean, default=False, server_default=sa.false())  # 공개 프로필에 표시
    # 12/8 모음을 프로젝트로 합침: 포트폴리오 탭에 보일지(체크한 것만). 예전 모음에서 옮긴 것은 꺼짐
    in_portfolio: Mapped[bool] = mapped_column(sa.Boolean, default=True, server_default=sa.true())
    next_todo: Mapped[str | None] = mapped_column(sa.String(200))  # 다음 할 일 한 줄(12/8)
    next_due: Mapped[date | None] = mapped_column(sa.Date)  # 그 날짜(있으면 홈 달력에도)

    course: Mapped["Course"] = relationship(foreign_keys=[course_id])
    related_course: Mapped["Course | None"] = relationship(foreign_keys=[related_course_id])
    links: Mapped[list["ProjectLink"]] = relationship(
        back_populates="project",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ProjectLink.position",
    )
    files: Mapped[list["ProjectFile"]] = relationship(
        back_populates="project",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ProjectFile.position",
    )


class ProjectLink(IdMixin, TimestampMixin, Base):
    """프로젝트에 걸어 두는 외부 링크(GitHub, 노션, 발표 영상 등)."""

    __tablename__ = "project_links"

    project_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    label: Mapped[str] = mapped_column(sa.String(255))
    url: Mapped[str] = mapped_column(sa.String(2048))
    position: Mapped[int] = mapped_column(sa.Integer, default=0)

    project: Mapped[Project] = relationship(back_populates="links")


class ProjectFile(IdMixin, CreatedAtMixin, Base):
    """프로젝트의 '산출물'로 고른 파일(연결한 과목의 eClass 제출 파일이나 내가 올린 자료). 11/16 C안.

    파일 하나를 여러 프로젝트에 넣을 수 있다. 파일은 공개 프로필에 나오지 않는다(11/16 결정: 고른 항목만, 제출 파일 제외).
    """

    __tablename__ = "project_files"
    __table_args__ = (sa.UniqueConstraint("project_id", "file_id"),)

    project_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    file_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("files.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(sa.Integer, default=0)

    project: Mapped[Project] = relationship(back_populates="files")
    file: Mapped["File"] = relationship()


# ---------------------------------------------------------------------------
# 11/26 프로젝트 = 과목. 프로젝트 행을 어디서 만들든(API, 시연 데이터, 시험) 과목 행이 함께 생기고 이름이 맞춰진다
# ---------------------------------------------------------------------------

COURSE_NAME_CHARS = 255


def default_scope(kind: ProjectKind | str | None, related_course_id: uuid.UUID | None = None) -> ProjectScope:
    """학교 안·밖을 고르지 않았을 때의 기본값. 수업 과목을 연결했거나 팀 프로젝트면 학교, 그 밖에는 학교 밖.
    마이그레이션(e6f7a8b9c0d1)이 기존 프로젝트에 쓴 규칙과 같다. 사용자가 화면에서 바꿀 수 있다."""
    if related_course_id is not None or kind == ProjectKind.TEAM_PROJECT:
        return ProjectScope.SCHOOL
    return ProjectScope.EXTERNAL


def new_project_course(project: Project, scope: ProjectScope | None = None) -> "Course":
    """프로젝트의 과목 행(직접 만든 과목: 학기·eClass 정보 없음)."""
    from app.domain.models.academic import Course

    return Course(
        user_id=project.user_id,
        source=Source.MANUAL,
        external_id=None,
        kind=CourseKind.PROJECT,
        project_scope=scope or default_scope(project.kind, project.related_course_id),
        name=(project.title or "프로젝트")[:COURSE_NAME_CHARS],
        term_id=None,
    )


@event.listens_for(Session, "before_flush")
def _project_courses(session: Session, _flush_context: object, _instances: object) -> None:
    """새 프로젝트에 과목이 없으면 만들어 잇고, 제목을 고친 프로젝트는 과목 이름도 고친다."""
    for obj in list(session.new):
        if isinstance(obj, Project) and obj.course_id is None and obj.course is None and obj.user_id is not None:
            obj.course = new_project_course(obj)
    for obj in list(session.dirty):
        if not isinstance(obj, Project) or not obj.title or not attributes.get_history(obj, "title").has_changes():
            continue
        if obj.course is not None:
            obj.course.name = obj.title[:COURSE_NAME_CHARS]
