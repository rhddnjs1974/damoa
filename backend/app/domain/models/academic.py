"""학사 구조: 학기 → 과목 → (주차 모듈·항목, 과제 → 제출물), 과목 간 관계.

LMS에서 온 행은 source + external_id(LMS 쪽 id, 문자열)를 갖는다.
동기화는 (소유 범위, source, external_id)로 기존 행을 찾아 갱신하고, 없으면 새로 넣는다.
"""

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base
from app.domain.models.base import (
    IdMixin,
    JSONList,
    TimestampMixin,
    UTCDateTime,
    enum_type,
)
from app.domain.models.enums import (
    CollectionType,
    CourseKind,
    ModuleItemKind,
    ProjectScope,
    RelationSource,
    RelationType,
    Season,
    Source,
    SubmissionState,
)

if TYPE_CHECKING:
    from app.domain.models.files import File


class Term(IdMixin, TimestampMixin, Base):
    """학기. name은 LMS 원문 그대로, year·season·sort_key는 app/domain/normalize/term.py로 계산.

    정렬: sort_key 오름차순 = 오래된 학기 → 최근 학기, 해석 못 한 학기("기본 학기" 등)는 맨 뒤.
    """

    __tablename__ = "terms"
    __table_args__ = (
        sa.UniqueConstraint("user_id", "source", "external_id"),
        sa.Index("ix_terms_user_sort", "user_id", "sort_key"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("users.id", ondelete="CASCADE"))
    source: Mapped[Source] = mapped_column(enum_type(Source), default=Source.MANUAL)
    external_id: Mapped[str | None] = mapped_column(sa.String(64))
    name: Mapped[str] = mapped_column(sa.String(100))  # 원문. 예: "2025년 2학기"
    year: Mapped[int | None] = mapped_column(sa.Integer)
    season: Mapped[Season] = mapped_column(enum_type(Season), default=Season.OTHER)
    start_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    end_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    sort_key: Mapped[int] = mapped_column(sa.Integer)

    courses: Mapped[list["Course"]] = relationship(back_populates="term", passive_deletes=True)


class Course(IdMixin, TimestampMixin, Base):
    """과목(수강 단위). 비교과(생활관 오리엔테이션 등)도 LMS에 있으면 과목으로 들어온다.

    11/26: 사용자가 직접 만든 프로젝트도 과목이다(kind=PROJECT, source=MANUAL, external_id 없음, 학기 없어도 됨).
    포트폴리오 내용은 projects 행(projects.course_id)이 들고 있다. 동기화는 (source, external_id)로만 과목을 찾으므로
    프로젝트 과목을 건드리지 않는다.
    """

    __tablename__ = "courses"
    __table_args__ = (
        sa.UniqueConstraint("user_id", "source", "external_id"),
        # 학교 안·밖 구분은 프로젝트 과목에만, 프로젝트 과목에는 반드시
        sa.CheckConstraint(
            "(kind = 'PROJECT' AND project_scope IS NOT NULL) OR (kind <> 'PROJECT' AND project_scope IS NULL)",
            name="project_scope_only_project",
        ),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("users.id", ondelete="CASCADE"))
    term_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("terms.id", ondelete="SET NULL"), index=True
    )
    connection_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("lms_connections.id", ondelete="SET NULL"), index=True
    )
    source: Mapped[Source] = mapped_column(enum_type(Source), default=Source.MANUAL)
    external_id: Mapped[str | None] = mapped_column(sa.String(64))
    # 11/26 과목 종류. 기존 행과 eClass 과목은 수업 과목(DB 기본값)
    kind: Mapped[CourseKind] = mapped_column(
        enum_type(CourseKind), default=CourseKind.LECTURE, server_default=CourseKind.LECTURE.value
    )
    project_scope: Mapped[ProjectScope | None] = mapped_column(enum_type(ProjectScope))  # 프로젝트 과목만
    collection_type: Mapped[CollectionType | None] = mapped_column(enum_type(CollectionType))  # 11/29 모음만
    name: Mapped[str] = mapped_column(sa.String(255))  # 원문. 예: "이산수학 01분반"
    course_code: Mapped[str | None] = mapped_column(sa.String(100))
    section: Mapped[str | None] = mapped_column(sa.String(20))  # "01분반". normalize로 추출
    is_credit: Mapped[bool | None] = mapped_column(sa.Boolean)  # 학점 과목 여부. 모르면 None
    lms_state: Mapped[str | None] = mapped_column(sa.String(32))  # LMS 원문 상태값(available 등)
    start_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    end_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    html_url: Mapped[str | None] = mapped_column(sa.String(2048))  # LMS 과목 페이지(서명 없는 주소)
    # 12/8 과목마다 '과제 포함'(기본 꺼짐): 켜면 과제물도 노트(요약)에 넣는다
    note_assignments: Mapped[bool] = mapped_column(sa.Boolean, default=False, server_default=sa.false())
    # 12/8 과목마다 '과제 포함'(기본 꺼짐): 켜면 과제물도 노트(요약)에 넣는다
    note_assignments: Mapped[bool] = mapped_column(sa.Boolean, default=False, server_default=sa.false())
    # 11/19 eClass에서 사라진 과목·과제 거르기(후보 15). 행은 지우지 않고 홈에서만 거른다(docs/data-model.md 10.6).
    # last_seen_run_id: 이 과목을 과목 목록에서 마지막으로 돌려준 동기화 실행
    # *_seen_run_id: 이 과목의 과제·eClass 일정·eClass 공지를 마지막으로 끝까지 받은 실행. 그 실행에서 표시가 남은
    # 과제·일정만 홈에 보인다. 비어 있으면 그 범위를 표시한 동기화가 아직 없다는 뜻이라 옛 데이터를 그대로 보인다
    last_seen_run_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("sync_runs.id", ondelete="SET NULL"))
    assignments_seen_run_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("sync_runs.id", ondelete="SET NULL")
    )
    events_seen_run_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("sync_runs.id", ondelete="SET NULL"))
    announcements_seen_run_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("sync_runs.id", ondelete="SET NULL")
    )

    term: Mapped[Term | None] = relationship(back_populates="courses")
    modules: Mapped[list["CourseModule"]] = relationship(
        back_populates="course",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="CourseModule.position",
    )
    assignments: Mapped[list["Assignment"]] = relationship(
        back_populates="course", cascade="all, delete-orphan", passive_deletes=True
    )

    @property
    def is_project(self) -> bool:
        return self.kind == CourseKind.PROJECT

    @property
    def is_user_made(self) -> bool:
        """사용자가 직접 만든 자료 칸(프로젝트 과목, 모음). 주차·학기가 없고 eClass에서 가져올 것이 없다."""
        return self.kind != CourseKind.LECTURE


class CourseModule(IdMixin, TimestampMixin, Base):
    """과목의 주차 구조(모듈). 예: "lecture notes", "1주차"."""

    __tablename__ = "course_modules"
    __table_args__ = (sa.UniqueConstraint("course_id", "source", "external_id"),)

    course_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("courses.id", ondelete="CASCADE"))
    source: Mapped[Source] = mapped_column(enum_type(Source), default=Source.MANUAL)
    external_id: Mapped[str | None] = mapped_column(sa.String(64))
    name: Mapped[str] = mapped_column(sa.String(255))
    position: Mapped[int | None] = mapped_column(sa.Integer)
    week_no: Mapped[int | None] = mapped_column(sa.Integer)  # 이름에서 추출한 주차(없으면 None)

    course: Mapped[Course] = relationship(back_populates="modules")
    items: Mapped[list["ModuleItem"]] = relationship(
        back_populates="module",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ModuleItem.position",
    )


class ModuleItem(IdMixin, TimestampMixin, Base):
    """모듈 안의 항목. 중앙대는 대부분 EXTERNAL_TOOL(LearningX)이라 실물 파일은 받을 수 없다."""

    __tablename__ = "module_items"
    __table_args__ = (sa.UniqueConstraint("module_id", "source", "external_id"),)

    module_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("course_modules.id", ondelete="CASCADE")
    )
    source: Mapped[Source] = mapped_column(enum_type(Source), default=Source.MANUAL)
    external_id: Mapped[str | None] = mapped_column(sa.String(64))
    title: Mapped[str] = mapped_column(sa.String(500))
    kind: Mapped[ModuleItemKind] = mapped_column(
        enum_type(ModuleItemKind), default=ModuleItemKind.OTHER
    )
    position: Mapped[int | None] = mapped_column(sa.Integer)
    week_no: Mapped[int | None] = mapped_column(sa.Integer)  # 제목("week3")에서 추출
    content_external_id: Mapped[str | None] = mapped_column(sa.String(64))  # 가리키는 대상의 LMS id
    external_url: Mapped[str | None] = mapped_column(sa.String(2048))
    html_url: Mapped[str | None] = mapped_column(sa.String(2048))
    # 12/8 eClass(LearningX) 강의 항목의 출석 상태와 기간(services/lecture_materials.py가 강의 자료 목록을 받을 때 저장).
    # {"type": "mp4"|"pdf"|..., "status": "attendance"|"late"|"absent"|"none", "due_at", "late_at", "unlock_at", "lock_at",
    #  "duration": 초, "use_attendance": bool}. 학교가 준 값 그대로이며 공식 출석부가 아니다
    attendance: Mapped[dict[str, Any] | None] = mapped_column(sa.JSON(none_as_null=True))

    module: Mapped[CourseModule] = relationship(back_populates="items")


class Assignment(IdMixin, TimestampMixin, Base):
    """과제."""

    __tablename__ = "assignments"
    __table_args__ = (sa.UniqueConstraint("course_id", "source", "external_id"),)

    course_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("courses.id", ondelete="CASCADE"))
    source: Mapped[Source] = mapped_column(enum_type(Source), default=Source.MANUAL)
    external_id: Mapped[str | None] = mapped_column(sa.String(64))
    title: Mapped[str] = mapped_column(sa.String(500))
    description: Mapped[str | None] = mapped_column(sa.Text)  # LMS 원문 HTML일 수 있음(표시 전 정화)
    due_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), index=True)
    points_possible: Mapped[float | None] = mapped_column(sa.Float)
    # 이 과제를 마지막으로 돌려준 동기화 실행(11/19). 과목의 assignments_seen_run_id와 같아야 홈에 보인다
    last_seen_run_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("sync_runs.id", ondelete="SET NULL"))
    # LMS 원문 값 목록. 예: ["online_upload"]
    submission_types: Mapped[list[Any]] = mapped_column(JSONList, default=list)
    html_url: Mapped[str | None] = mapped_column(sa.String(2048))

    course: Mapped[Course] = relationship(back_populates="assignments")
    submissions: Mapped[list["Submission"]] = relationship(
        back_populates="assignment", cascade="all, delete-orphan", passive_deletes=True
    )


class Submission(IdMixin, TimestampMixin, Base):
    """내 제출물. 과제 하나에 사용자당 한 행(LMS가 주는 최신 상태)."""

    __tablename__ = "submissions"
    __table_args__ = (
        sa.UniqueConstraint("assignment_id", "user_id"),
        sa.UniqueConstraint("user_id", "source", "external_id"),
    )

    assignment_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("assignments.id", ondelete="CASCADE")
    )
    user_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("users.id", ondelete="CASCADE"))
    source: Mapped[Source] = mapped_column(enum_type(Source), default=Source.MANUAL)
    external_id: Mapped[str | None] = mapped_column(sa.String(64))
    state: Mapped[SubmissionState] = mapped_column(
        enum_type(SubmissionState), default=SubmissionState.UNSUBMITTED
    )
    submitted_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    graded_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    score: Mapped[float | None] = mapped_column(sa.Float)
    grade: Mapped[str | None] = mapped_column(sa.String(32))
    late: Mapped[bool] = mapped_column(sa.Boolean, default=False)
    missing: Mapped[bool] = mapped_column(sa.Boolean, default=False)

    assignment: Mapped[Assignment] = relationship(back_populates="submissions")
    # 제출 첨부 파일(submission_files를 거쳐 files와 연결)
    files: Mapped[list["File"]] = relationship(secondary="submission_files")


class CourseRelation(IdMixin, TimestampMixin, Base):
    """과목 간 관계(선수과목·내용 겹침). 우선순위 낮음 — 테이블만 준비."""

    __tablename__ = "course_relations"
    __table_args__ = (
        sa.UniqueConstraint("from_course_id", "to_course_id", "relation_type"),
        sa.CheckConstraint("from_course_id <> to_course_id", name="not_self"),
    )

    from_course_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("courses.id", ondelete="CASCADE")
    )
    to_course_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("courses.id", ondelete="CASCADE"), index=True
    )
    relation_type: Mapped[RelationType] = mapped_column(enum_type(RelationType))
    source: Mapped[RelationSource] = mapped_column(
        enum_type(RelationSource), default=RelationSource.MANUAL
    )
    score: Mapped[float | None] = mapped_column(sa.Float)  # 연관도(0~1, ai/catalog일 때)
