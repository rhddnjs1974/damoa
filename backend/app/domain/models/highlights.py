"""강의 녹음 전사본의 출제 암시 카드(11/26, docs/enrich.md '출제 암시').

전사본에서 교수님이 강조한 구간 하나가 카드 하나다. 카드에는 근거로 전사본의 원래 문장(quote)과 녹음 시각을 둔다.
quote는 전사본(file_texts.text)에 실제로 있는 문장이어야 한다(서버가 확인하고, 없으면 버림).
사용자가 '맞아요·아니에요'를 누르면 verdict에 남겨 출제 암시가 맞는지 보는 지표로 쓴다.
"""

import uuid
from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.domain.models.base import CreatedAtMixin, IdMixin, UTCDateTime


class LectureHighlight(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "lecture_highlights"
    __table_args__ = (sa.Index("ix_lecture_highlights_file_position", "file_id", "position"),)

    user_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("users.id", ondelete="CASCADE"), index=True)
    file_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("files.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(sa.Integer)  # 전사본 안 순서
    start_sec: Mapped[float | None] = mapped_column(sa.Float)  # 녹음 시각(전사본에 시각이 없으면 None)
    importance: Mapped[str] = mapped_column(sa.String(8))  # high | mid | low
    quote: Mapped[str] = mapped_column(sa.Text)  # 교수님 원래 문장(전사본에 있는 그대로)
    corrected: Mapped[str | None] = mapped_column(sa.Text)  # 오타를 고친 문장(AI 단계가 돌았을 때만)
    reason: Mapped[str] = mapped_column(sa.Text)  # 왜 중요하다고 봤나(강조 표현, 반복 등)
    concept: Mapped[str | None] = mapped_column(sa.String(120))  # 다루는 개념
    cues: Mapped[list[str]] = mapped_column(sa.JSON, default=list)  # 규칙이 찾은 강조 표현
    method: Mapped[str] = mapped_column(sa.String(16))  # rule(규칙만) | ai(규칙 후보를 Claude가 판단)
    verdict: Mapped[str | None] = mapped_column(sa.String(16))  # agree | disagree(사용자 판단)
    verdict_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
