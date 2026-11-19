"""홈 달력 일정(11/19, 최재원 결정 4).

- 사용자가 직접 넣는 일정: 개인·팀플·시험·수업. 수업은 보통 매주 반복(요일·시각, 반복 끝 날짜).
- eClass 일정·공지: 동기화가 Canvas 공식 REST API(calendar_events, announcements)로 받아 제목·시각·링크만 넣는다.
  본문은 저장하지 않는다. 크롤링이 아니다(docs/lms-adapter.md).

시각은 UTC로 저장한다. 반복과 날짜 경계는 한국 시간(KST) 기준이다(app/domain/services/calendar.py).
"""

import uuid
from datetime import date, datetime

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.domain.models.base import IdMixin, TimestampMixin, UTCDateTime, enum_type
from app.domain.models.enums import CalendarKind, Source


class CalendarEvent(IdMixin, TimestampMixin, Base):
    """달력 일정 한 건. 매주 반복이면 한 행이 여러 날에 펼쳐진다(행은 하나)."""

    __tablename__ = "calendar_events"
    __table_args__ = (
        # eClass에서 온 행을 다시 찾는 키. 직접 넣은 일정은 external_id가 비어 있어 겹치지 않는다
        sa.UniqueConstraint("user_id", "source", "external_id"),
        sa.Index("ix_calendar_events_user_start", "user_id", "start_at"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("users.id", ondelete="CASCADE"))
    kind: Mapped[CalendarKind] = mapped_column(enum_type(CalendarKind))
    title: Mapped[str] = mapped_column(sa.String(255))
    # 하루 종일이면 start_at은 그날 0시(KST), end_at은 마지막 날 0시(KST, 그날 포함) 또는 비움
    start_at: Mapped[datetime] = mapped_column(UTCDateTime())
    end_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    all_day: Mapped[bool] = mapped_column(sa.Boolean, default=False)
    # 매주 반복 요일(KST, 월=0 … 일=6)을 쉼표로 이은 값. 예: "0,2" = 월·수. 비어 있으면 반복 없음.
    # 시작·끝 시각은 start_at·end_at의 KST 시각을 쓰고, start_at의 날짜부터 반복한다
    repeat_days: Mapped[str | None] = mapped_column(sa.String(16))
    repeat_until: Mapped[date | None] = mapped_column(sa.Date)  # 반복 마지막 날(KST, 그날 포함). 비면 끝 없음
    course_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("courses.id", ondelete="SET NULL"), index=True
    )
    memo: Mapped[str | None] = mapped_column(sa.Text)  # 직접 넣은 일정만. eClass 본문은 넣지 않는다
    source: Mapped[Source] = mapped_column(enum_type(Source), default=Source.MANUAL)
    # eClass 행만: "event:<id>" 또는 "announcement:<id>"(두 종류의 Canvas id가 겹칠 수 있어 앞에 붙임)
    external_id: Mapped[str | None] = mapped_column(sa.String(64))
    html_url: Mapped[str | None] = mapped_column(sa.String(2048))  # eClass 화면 주소(서명 없는 주소)
    # 이 행을 마지막으로 돌려준 동기화 실행(eClass 행만). 사라진 일정은 홈에서 거른다(행은 지우지 않음)
    last_seen_run_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("sync_runs.id", ondelete="SET NULL")
    )
