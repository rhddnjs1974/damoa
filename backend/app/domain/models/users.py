"""사용자와 LMS 연동 정보."""

import uuid
from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base
from app.domain.models.base import IdMixin, TimestampMixin, UTCDateTime, enum_type
from app.domain.models.enums import ConnectionStatus, LmsProvider, UserCohort


class User(IdMixin, TimestampMixin, Base):
    """다모아 사용자. 11/15부터 이메일 + 비밀번호로 로그인한다(app/domain/services/auth.py).

    password_hash는 scrypt 해시. 비어 있으면 그 계정으로는 로그인할 수 없다(예: 예전 시연 사용자).
    """

    __tablename__ = "users"

    display_name: Mapped[str] = mapped_column(sa.String(100))
    email: Mapped[str | None] = mapped_column(sa.String(255), unique=True)
    password_hash: Mapped[str | None] = mapped_column(sa.String(255))
    # 세션 세대. 로그아웃하면 1 올려서 그 전에 발급한 로그인 쿠키를 모두 무효로 만든다
    session_epoch: Mapped[int] = mapped_column(sa.Integer, default=0, server_default="0")
    # 사용 통계(Amplitude) 보내기 동의(11/16 결정: 기본 꺼짐, 동의해야 보냄). None = 아직 묻지 않음
    analytics_consent: Mapped[bool | None] = mapped_column(sa.Boolean)
    analytics_consent_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    # 사용자 구분(11/20 6번 묶음, 결정 11). 지표의 '파일럿만' 범위와 파일럿 가입 상한에 쓴다
    cohort: Mapped[UserCohort] = mapped_column(
        enum_type(UserCohort), default=UserCohort.TEAM, server_default=UserCohort.TEAM.value
    )
    # 개인정보 처리 안내 동의(11/20 6번 묶음, 마이그레이션 d2e3f4a5b6c7). privacy_version이 지금 안내 판
    # (app/domain/services/privacy.py PRIVACY_VERSION)과 다르면 로그인 뒤 동의 화면이 다른 화면을 막는다
    privacy_agreed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    privacy_version: Mapped[str | None] = mapped_column(sa.String(32))
    # 비밀번호 재설정 코드(관리자가 발급, 1시간짜리 한 번 쓰는 코드). 코드 원문은 저장하지 않고 scrypt 해시만 둔다.
    # reset_attempts: 이 코드로 틀린 횟수. 상한에 닿으면 코드를 버린다(app/domain/services/auth.py)
    reset_code_hash: Mapped[str | None] = mapped_column(sa.String(255))
    reset_code_expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    reset_attempts: Mapped[int] = mapped_column(sa.Integer, default=0, server_default="0")

    connections: Mapped[list["LmsConnection"]] = relationship(
        back_populates="user", cascade="all, delete-orphan", passive_deletes=True
    )


class LmsConnection(IdMixin, TimestampMixin, Base):
    """사용자 한 명과 LMS 한 곳의 연동.

    11/15부터 사용자가 화면에 넣은 액세스 토큰을 암호문으로만 저장한다(token_ciphertext,
    app/domain/services/token_box.py). 원문·쿠키·요청 헤더는 어디에도(last_error 포함) 넣지 말 것.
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
    token_ciphertext: Mapped[str | None] = mapped_column(sa.Text)
    token_set_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

    user: Mapped[User] = relationship(back_populates="connections")
