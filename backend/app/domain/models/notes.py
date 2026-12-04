"""과목 통합 노트(12/4 교수님 면담 '단권화', docs/course-notes.md).

과목 하나에 시험 범위마다 노트 하나(중간까지, 기말까지. 주차 없는 프로젝트·모음은 '전체' 하나).
노트는 단원(note_sections)으로, 단원은 문단(note_blocks)으로 나뉜다. 문단마다 근거(sources)가 붙는다.

- AI가 쓴 문단(origin=ai): 다모아가 자른 번호 붙은 근거 문단만 인용해 Claude가 쓴다. 서버가 인용 번호를 검사해 sources에 둔다
- 붙여 넣은 문단(origin=pasted): 사용자가 바깥 AI에서 받은 답. 출처는 '외부 AI 답'
- 직접 쓴 문단(origin=user)
'다시 쓰기'는 사용자가 고친 문단(edited)과 붙여 넣은·직접 쓴 문단을 남기고 나머지만 새로 쓴다.
"""

import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.domain.models.base import IdMixin, TimestampMixin, UTCDateTime


class CourseNote(IdMixin, TimestampMixin, Base):
    __tablename__ = "course_notes"
    __table_args__ = (sa.UniqueConstraint("user_id", "course_id", "scope", name="uq_course_notes_scope"),)

    user_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("users.id", ondelete="CASCADE"), index=True)
    course_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("courses.id", ondelete="CASCADE"), index=True)
    scope: Mapped[str] = mapped_column(sa.String(16))  # midterm | final | all
    week_from: Mapped[int | None] = mapped_column(sa.Integer)  # all이면 None
    week_to: Mapped[int | None] = mapped_column(sa.Integer)
    status: Mapped[str] = mapped_column(sa.String(16), default="empty")  # empty | writing | done | failed
    error: Mapped[str | None] = mapped_column(sa.String(200))  # 사용자에게 보일 이유
    written_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    model: Mapped[str | None] = mapped_column(sa.String(64))
    # 쓸 때 읽은 자료: [[파일 id, 글자 수], ...]. 지금 범위의 자료와 견줘 '새 자료 N개'를 센다
    source_files: Mapped[list[Any] | None] = mapped_column(sa.JSON(none_as_null=True))
    # 쓰는 동안: 주차 묶음 계획과 묶음마다 받은 단원(배포 함수 300초 상한 때문에 묶음 하나씩 요청마다 쓴다)
    plan: Mapped[dict[str, Any] | None] = mapped_column(sa.JSON(none_as_null=True))
    steps_done: Mapped[int] = mapped_column(sa.Integer, default=0, server_default="0")
    steps_total: Mapped[int] = mapped_column(sa.Integer, default=0, server_default="0")


class NoteSection(IdMixin, TimestampMixin, Base):
    __tablename__ = "note_sections"

    note_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("course_notes.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(sa.Integer)
    title: Mapped[str] = mapped_column(sa.String(120))
    week_from: Mapped[int | None] = mapped_column(sa.Integer)
    week_to: Mapped[int | None] = mapped_column(sa.Integer)


class NoteBlock(IdMixin, TimestampMixin, Base):
    __tablename__ = "note_blocks"

    section_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("note_sections.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(sa.Integer)
    text: Mapped[str] = mapped_column(sa.Text)
    origin: Mapped[str] = mapped_column(sa.String(16))  # ai | pasted | user
    edited: Mapped[bool] = mapped_column(sa.Boolean, default=False)  # AI가 쓴 문단을 사용자가 고쳤는지
    # 근거: [{"kind": lecture|note|assignment|other|recording, "file_id", "filename", "week", "page"?, "time"?,
    #        "importance"?, "emphasis"?}]. 붙여 넣은 문단은 [{"kind": "external_ai", "at": ISO 날짜}]
    sources: Mapped[list[Any]] = mapped_column(sa.JSON, default=list)
    # 표시: recording(녹음에서 강조, 중요도), note_only(필기로 더해짐, 강의 자료에 없음), no_source(근거 없음). 서버가 sources로 정한다
    badges: Mapped[list[Any]] = mapped_column(sa.JSON, default=list)
    # 기말 노트가 가리키는 중간 노트 단원: [{"section_id", "title", "week_from", "week_to"}]
    refs: Mapped[list[Any]] = mapped_column(sa.JSON, default=list)
