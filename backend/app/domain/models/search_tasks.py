"""파일럿 탐색 실험 과제(11/20 6번 묶음, 후보 4). M3 '자료 찾기 실험'의 참가자 쪽 상태.

과제 하나 = 한 행. 서버가 참가자 자신의 파일 하나를 고르고, 본문 속 짧은 구절과 과목·주차를 힌트로 보인다.
참가자가 그 파일을 열면 성공(found), '못 찾겠어요'는 포기(gave_up), 10분이 지나면 시간 초과(timeout).

지표는 이 표가 아니라 search_events에 남는다(시작할 때 experiment_tag='m3-task' 시작 행을 만들고 끝날 때 채운다,
app/domain/services/search_tasks.py). 이 표의 힌트는 참가자 파일 본문의 일부라서 사용자를 지우면 함께 지운다(CASCADE).
관리자 화면에는 이 표의 내용이 아니라 개수만 보인다.
"""

import uuid
from datetime import datetime
from enum import StrEnum

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.domain.models.base import CreatedAtMixin, IdMixin, UTCDateTime, enum_type


class SearchTaskStatus(StrEnum):
    WAITING = "waiting"  # 묶음 안에서 아직 시작하지 않음
    ACTIVE = "active"  # 시작함(시간이 흐르는 중)
    FOUND = "found"  # 그 파일을 열었다(성공)
    GAVE_UP = "gave_up"  # '못 찾겠어요'(실패)
    TIMEOUT = "timeout"  # 제한 시간이 지났다(실패)
    CANCELLED = "cancelled"  # 시작하지 않고 그만뒀거나 찾을 파일이 지워졌다(지표에서 뺌)


class SearchTask(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "search_tasks"
    __table_args__ = (sa.Index("ix_search_tasks_user_status", "user_id", "status"),)

    user_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("users.id", ondelete="CASCADE"))
    batch_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, index=True)  # 한 번에 받은 과제 묶음
    position: Mapped[int] = mapped_column(sa.Integer)  # 묶음 안 순서(1부터)
    # 찾아야 할 파일. 파일을 지우면 비고, 진행 중이면 과제를 취소한다
    file_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("files.id", ondelete="SET NULL"))
    # 힌트로 보인 과목·주차(고를 때의 값)
    course_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("courses.id", ondelete="SET NULL"))
    week_no: Mapped[int | None] = mapped_column(sa.Integer)
    hint: Mapped[str] = mapped_column(sa.String(200))  # 본문 속 구절(30~80자)
    status: Mapped[SearchTaskStatus] = mapped_column(enum_type(SearchTaskStatus), default=SearchTaskStatus.WAITING)
    session_key: Mapped[str] = mapped_column(sa.String(64))  # 과제 동안의 검색을 한 시도로 묶는 값
    # 지표용 시작 행(search_events). 그 행은 사용자를 지워도 남는다
    search_event_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("search_events.id", ondelete="SET NULL")
    )
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    deadline_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    ended_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
