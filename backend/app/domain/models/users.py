"""사용자와 LMS 연동 정보."""

import uuid
from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base
from app.domain.models.base import IdMixin, TimestampMixin, UTCDateTime, enum_type
from app.domain.models.enums import ConnectionStatus, LmsProvider


class User(IdMixin, TimestampMixin, Base):
    """다모아 사용자. 로그인 방식은 아직 미정이라 최소 정보만 둔다."""

    __tablename__ = "users"

    display_name: Mapped[str] = mapped_column(sa.String(100))
    email: Mapped[str | None] = mapped_column(sa.String(255), unique=True)

    connections: Mapped[list["LmsConnection"]] = relationship(
        back_populates="user", cascade="all, delete-orphan", passive_deletes=True
    )


class LmsConnection(IdMixin, TimestampMixin, Base):
    """사용자 한 명과 LMS 한 곳의 연동.

    토큰·쿠키는 DB에 저장하지 않는다(프로토타입: backend/.env에서 읽음, 인수인계 4.5).
    last_error에도 토큰·쿠키·요청 헤더를 넣지 말 것.
    """

    __tablename__ = "lms_connections"
    __table_args__ = (sa.UniqueConstraint("user_id", "provider", "base_url"),)

    user_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("users.id", ondelete="CASCADE"))
    provider: Mapped[LmsProvider] = mapped_column(enum_type(LmsProvider))
    base_url: Mapped[str] = mapped_column(sa.String(255))  # 예: https://eclass3.cau.ac.kr
    external_user_id: Mapped[str | None] = mapped_column(sa.String(64))  # LMS 쪽 사용자 id
    status: Mapped[ConnectionStatus] = mapped_column(
        enum_type(ConnectionStatus), default=ConnectionStatus.ACTIVE
    )
    last_synced_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    last_error: Mapped[str | None] = mapped_column(sa.String(1000))

    user: Mapped[User] = relationship(back_populates="connections")
