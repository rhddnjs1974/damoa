"""슬라이드별 해설(12/8 최재원 '이해 과목은 강의안 슬라이드를 한 장씩 띄우고 그 밑에 필기·녹음·AI 요약').

12/9 최재원 '첫 슬라이드부터 마지막 슬라이드까지 파악하고 어떻게 설명할지 정한 뒤 슬라이드별로 나눠야 한다. 넓게는 한 학기 전체를'.
그래서 세 단계로 쓴다(services/slides.py).
1. 과목 지도(slide_course_maps): 과목의 강의안 전부를 읽고 학기 흐름과 강의안마다 맡은 부분을 정리한다. 강의안이 늘면 다시 쓴다.
2. 강의안 계획(slide_deck_plans): 그 강의안 모든 쪽을 보고 흐름·묶음과 쪽마다 설명할 것·깊이·이을 곳을 정한다.
3. 쪽 해설(slide_explanations): 계획을 따라 묶음마다 슬라이드 그림과 함께 쓴다. 한 번 쓴 쪽은 다시 쓰지 않는다.
"""

import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.domain.models.base import CreatedAtMixin, IdMixin, UTCDateTime


class SlideExplanation(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "slide_explanations"
    __table_args__ = (sa.UniqueConstraint("file_id", "page"),)

    user_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("users.id", ondelete="CASCADE"), index=True)
    file_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("files.id", ondelete="CASCADE"))
    page: Mapped[int] = mapped_column(sa.Integer)  # 1부터
    text: Mapped[str] = mapped_column(sa.Text)  # 해설(마크다운, 글도 그림도 없는 쪽은 빈 글)
    terms: Mapped[list[dict[str, str]]] = mapped_column(sa.JSON, default=list)  # 이 쪽 핵심 용어 [{name, text}]
    model: Mapped[str | None] = mapped_column(sa.String(64))
    summary: Mapped[str] = mapped_column(sa.Text, default="", server_default="")  # 한 줄 요약
    version: Mapped[int] = mapped_column(sa.Integer, default=1, server_default="1")  # 쓰는 방식 판(옛 판은 다시 씀)


class SlideCourseMap(IdMixin, CreatedAtMixin, Base):
    """과목 지도: 학기 흐름과 강의안마다 맡은 부분. 사용자·과목마다 하나."""

    __tablename__ = "slide_course_maps"
    __table_args__ = (sa.UniqueConstraint("user_id", "course_id"),)

    user_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("users.id", ondelete="CASCADE"), index=True)
    course_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("courses.id", ondelete="CASCADE"))
    decks_key: Mapped[str] = mapped_column(sa.String(64))  # 읽은 강의안 목록의 지문(강의안이 늘거나 바뀌면 다시 씀)
    # 과목 이름과 강의안 파일 내용 묶음의 지문(12/9 수강생끼리 나눠 쓰기). 같으면 다른 사람이 쓴 지도를 옮긴다
    share_key: Mapped[str | None] = mapped_column(sa.String(64), index=True)
    data: Mapped[dict[str, Any]] = mapped_column(sa.JSON, default=dict)  # {overview, decks: {file_id: {...}}}
    model: Mapped[str | None] = mapped_column(sa.String(64))
    updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


class SlideDeckPlan(IdMixin, CreatedAtMixin, Base):
    """강의안 계획: 흐름, 묶음, 쪽마다 설명할 것·깊이·이을 곳, 쓰는 묶음(chunks). 강의안 파일마다 하나."""

    __tablename__ = "slide_deck_plans"

    user_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("users.id", ondelete="CASCADE"), index=True)
    file_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("files.id", ondelete="CASCADE"), unique=True)
    page_count: Mapped[int] = mapped_column(sa.Integer)
    # 과목 강의안 묶음과 이 강의안 파일 내용의 지문(12/9). 같으면 다른 사람이 쓴 계획·해설을 옮긴다. NULL = 나누지 않음
    share_key: Mapped[str | None] = mapped_column(sa.String(64), index=True)
    data: Mapped[dict[str, Any]] = mapped_column(sa.JSON, default=dict)  # {overview, sections, pages, chunks}
    model: Mapped[str | None] = mapped_column(sa.String(64))
