"""프로젝트·대외활동과 외부 링크.

정해진 형식이 없는 영역이라 템플릿(template_key)이 구조를 정하고, 본문은 sections(JSON)에 둔다.
외부 링크는 주소만 저장한다(크롤링하지 않음 — 인수인계 1절, 5.2).
"""

import uuid
from datetime import date
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base
from app.domain.models.base import IdMixin, JSONList, TimestampMixin, enum_type
from app.domain.models.enums import ProjectKind, ProjectStatus

if TYPE_CHECKING:
    from app.domain.models.academic import Course


class Project(IdMixin, TimestampMixin, Base):
    """프로젝트·대외활동·공모전 하나.

    sections 예: [{"key": "goal", "title": "목표", "body": "..."}, ...] — 키 목록은 템플릿이 정한다.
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
    related_course_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("courses.id", ondelete="SET NULL"), index=True
    )
    sections: Mapped[list[Any]] = mapped_column(JSONList, default=list)
    is_public: Mapped[bool] = mapped_column(sa.Boolean, default=False)  # 공개 프로필에 표시

    related_course: Mapped["Course | None"] = relationship()
    links: Mapped[list["ProjectLink"]] = relationship(
        back_populates="project",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ProjectLink.position",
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
