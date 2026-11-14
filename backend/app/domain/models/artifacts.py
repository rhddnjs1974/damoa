"""산출물(단어장·순서도·마인드맵 등)과 단어 카드, 퀴즈 기록.

산출물은 과목(또는 프로젝트)에 귀속된다 — 인수인계 5.4 "도구들이 과목에 귀속된다".
그래서 course_id, project_id 중 하나 이상이 반드시 있어야 한다(CHECK 제약).
"""

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base
from app.domain.models.base import (
    CreatedAtMixin,
    IdMixin,
    JSONDict,
    JSONList,
    TimestampMixin,
    UTCDateTime,
    enum_type,
)
from app.domain.models.enums import ArtifactKind, QuizMethod

if TYPE_CHECKING:
    from app.domain.models.academic import Course
    from app.domain.models.projects import Project


class Artifact(IdMixin, TimestampMixin, Base):
    """산출물 한 개.

    content(JSON)는 도구별 본문이다. 예: 순서도·마인드맵 {"version": 1, "nodes": [...], "edges": [...]}.
    단어장(VOCAB)의 카드는 content가 아니라 vocab_cards 테이블에 둔다(퀴즈·검색용).

    과목이나 프로젝트를 지우면 그에 귀속된 산출물도 함께 지워진다(ON DELETE CASCADE).
    """

    __tablename__ = "artifacts"
    __table_args__ = (
        sa.CheckConstraint(
            "course_id IS NOT NULL OR project_id IS NOT NULL", name="course_or_project"
        ),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[ArtifactKind] = mapped_column(enum_type(ArtifactKind))
    title: Mapped[str] = mapped_column(sa.String(255))
    course_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("courses.id", ondelete="CASCADE"), index=True
    )
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    week_no: Mapped[int | None] = mapped_column(sa.Integer)
    content: Mapped[dict[str, Any]] = mapped_column(JSONDict, default=dict)
    # 공개 프로필(포트폴리오)에 보일지. 기본 비공개 — 인수인계 5.3 "쌓인 내용이 포트폴리오로", 6절 C안
    is_public: Mapped[bool] = mapped_column(sa.Boolean, default=False, server_default=sa.false())

    course: Mapped["Course | None"] = relationship()
    project: Mapped["Project | None"] = relationship()
    vocab_cards: Mapped[list["VocabCard"]] = relationship(
        back_populates="artifact",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="VocabCard.position",
    )
    quiz_attempts: Mapped[list["QuizAttempt"]] = relationship(
        back_populates="artifact", cascade="all, delete-orphan", passive_deletes=True
    )


class VocabCard(IdMixin, TimestampMixin, Base):
    """단어장 카드. position은 표시 순서(0부터). 순서를 바꾸기 쉽도록 유니크는 걸지 않았다."""

    __tablename__ = "vocab_cards"
    __table_args__ = (sa.Index("ix_vocab_cards_artifact_position", "artifact_id", "position"),)

    artifact_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("artifacts.id", ondelete="CASCADE")
    )
    term: Mapped[str] = mapped_column(sa.String(500))  # 단어·용어
    definition: Mapped[str] = mapped_column(sa.Text)
    example: Mapped[str | None] = mapped_column(sa.Text)
    position: Mapped[int] = mapped_column(sa.Integer, default=0)

    artifact: Mapped[Artifact] = relationship(back_populates="vocab_cards")


class QuizAttempt(IdMixin, CreatedAtMixin, Base):
    """단어장 퀴즈 1회 풀이 기록. method=ai면 생성 비용은 ai_usage_logs에 따로 남는다."""

    __tablename__ = "quiz_attempts"
    __table_args__ = (
        sa.CheckConstraint(
            "total >= 0 AND correct >= 0 AND correct <= total", name="score_range"
        ),
    )

    artifact_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("artifacts.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    method: Mapped[QuizMethod] = mapped_column(enum_type(QuizMethod), default=QuizMethod.RULE)
    total: Mapped[int] = mapped_column(sa.Integer)
    correct: Mapped[int] = mapped_column(sa.Integer, default=0)
    started_at: Mapped[datetime] = mapped_column(UTCDateTime())
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime())  # 중도 이탈이면 None
    # 문항별 결과. 예: [{"card_id": "...", "correct": true}]
    details: Mapped[list[Any]] = mapped_column(JSONList, default=list)

    artifact: Mapped[Artifact] = relationship(back_populates="quiz_attempts")
