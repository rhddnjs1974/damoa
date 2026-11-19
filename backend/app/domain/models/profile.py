"""프로필 항목(수상·자격증·어학 점수)과 공개 프로필 설정."""

import uuid
from datetime import date, datetime
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base
from app.domain.models.base import IdMixin, JSONList, TimestampMixin, UTCDateTime, enum_type
from app.domain.models.enums import ProfileItemKind

if TYPE_CHECKING:
    from app.domain.models.files import File


class ProfileItem(IdMixin, TimestampMixin, Base):
    """수상·자격증·어학 점수 한 건.

    만료 알림: expires_on - notify_days_before <= 오늘 이고 expiry_notified_at이 비어 있으면 알림 대상.
    알림을 보낸 뒤 expiry_notified_at을 채워 중복 알림을 막는다(만료일을 고치면 다시 None으로).
    """

    __tablename__ = "profile_items"
    __table_args__ = (
        sa.CheckConstraint(
            "acquired_on IS NULL OR expires_on IS NULL OR acquired_on <= expires_on",
            name="date_order",
        ),
        sa.CheckConstraint(
            "notify_days_before IS NULL OR notify_days_before >= 0",
            name="notify_days_non_negative",
        ),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[ProfileItemKind] = mapped_column(enum_type(ProfileItemKind))
    title: Mapped[str] = mapped_column(sa.String(255))  # 예: "정보처리기사", "TOEIC"
    issuer: Mapped[str | None] = mapped_column(sa.String(255))  # 발급·주최 기관
    acquired_on: Mapped[date | None] = mapped_column(sa.Date)
    expires_on: Mapped[date | None] = mapped_column(sa.Date, index=True)  # 유효기간 없으면 None
    score: Mapped[str | None] = mapped_column(sa.String(50))  # "900", "IH"처럼 숫자가 아닐 수 있음
    evidence_file_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("files.id", ondelete="SET NULL")
    )
    # 수상 사진(11/19 결정 7): 내 화면 갤러리에만 보인다. 증빙과 같은 files 행(origin=PROFILE_EVIDENCE)
    photo_file_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("files.id", ondelete="SET NULL")
    )
    notify_days_before: Mapped[int | None] = mapped_column(sa.Integer)  # None이면 알림 안 함
    expiry_notified_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    is_public: Mapped[bool] = mapped_column(sa.Boolean, default=False, server_default=sa.false())

    evidence_file: Mapped["File | None"] = relationship(foreign_keys=[evidence_file_id])
    photo_file: Mapped["File | None"] = relationship(foreign_keys=[photo_file_id])


class PublicProfile(IdMixin, TimestampMixin, Base):
    """공개 프로필 링크 설정(사용자당 하나). 공개 주소 예: /p/{slug}

    무엇을 보여 줄지는 각 항목의 is_public(profile_items, projects, artifacts)으로 정한다.
    과목·제출 파일은 아직 공개 대상이 아니다(docs/data-model.md 9절 13번).
    """

    __tablename__ = "public_profiles"

    user_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("users.id", ondelete="CASCADE"), unique=True
    )
    slug: Mapped[str] = mapped_column(sa.String(64), unique=True)
    is_enabled: Mapped[bool] = mapped_column(sa.Boolean, default=False)
    headline: Mapped[str | None] = mapped_column(sa.String(255))  # 한 줄 소개
    public_name: Mapped[str | None] = mapped_column(sa.String(100))  # 공개 화면에 쓸 이름(비우면 가입 이름)
    affiliation: Mapped[str | None] = mapped_column(sa.String(255))  # 학교·학과(사용자가 적음)
    # 프로필 카드(11/19 후보 22). 공개 화면 머리에도 나온다(링크를 켰을 때만)
    desired_role: Mapped[str | None] = mapped_column(sa.String(100))  # 희망 직무
    skill_tags: Mapped[list[Any]] = mapped_column(JSONList, default=list, server_default=sa.text("'[]'"))
