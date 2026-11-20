"""앱 안 의견 보내기(11/20 6번 묶음, 후보 19).

사용자가 위쪽 막대의 '의견 보내기'나 오류 화면의 '문제 알리기'로 보낸 글 한 건 = 한 행.
원래 관리자에게 보내는 글이라 관리자 지표 화면에 글 그대로 보인다(이름·이메일은 보이지 않는다).

- 자동으로 붙이는 것은 보낸 화면의 경로(질의 문자열 없이)와 브라우저 이름·판뿐이다.
  파일 내용·토큰·검색어는 넣지 않는다(app/domain/services/feedback.py가 경로에서 ?·# 뒤를 자른다).
- 탈퇴하면 그 사람의 글을 지운다(app/domain/services/account.py, 11/20 검토: 지표 기록이 아니라 사람이 쓴 글이라서). 외래키 SET NULL은
  다른 경로로 사용자 행이 지워질 때의 안전장치다. 보낸 때의 사용자 구분(cohort)을 복사해 두어 지표 범위를 가르고, 12/31 파일럿 삭제가
  사람 번호 빈 파일럿 글을 찾을 때도 쓴다.
- 열거형은 다른 갈래와 겹치지 않게 이 파일에 둔다(enums.py와 같은 꼴: 값 문자열을 VARCHAR(32)로 저장).
"""

import uuid
from datetime import datetime
from enum import StrEnum

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.domain.models.base import CreatedAtMixin, IdMixin, UTCDateTime, enum_type
from app.domain.models.enums import UserCohort

FEEDBACK_BODY_MAX = 2000  # 글 길이 상한(정한 값)


class FeedbackKind(StrEnum):
    """의견 종류."""

    INCONVENIENCE = "inconvenience"  # 불편
    BUG = "bug"  # 오류(오류 화면의 '문제 알리기'는 이것으로 미리 채운다)
    SUGGESTION = "suggestion"  # 제안


class FeedbackStatus(StrEnum):
    NEW = "new"  # 관리자가 아직 확인하지 않음
    SEEN = "seen"  # 관리자가 '확인함'을 누름


class Feedback(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "feedback"
    __table_args__ = (
        # 하루 상한 확인(사용자별 오늘 보낸 수)
        sa.Index("ix_feedback_user_created", "user_id", "created_at"),
        # 관리자 화면 최근 목록·기간 집계
        sa.Index("ix_feedback_created_at", "created_at"),
    )

    # 탈퇴해도 글과 지표는 남도록 SET NULL(11/19 결정: 지표용 기록은 사람 번호만 비워 남긴다)
    user_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("users.id", ondelete="SET NULL"))
    # 보낸 때의 사용자 구분(users.cohort 복사)
    cohort: Mapped[UserCohort] = mapped_column(enum_type(UserCohort))
    kind: Mapped[FeedbackKind] = mapped_column(enum_type(FeedbackKind))
    body: Mapped[str] = mapped_column(sa.String(FEEDBACK_BODY_MAX))
    # 보낸 화면 경로. 예: /courses/3f… (질의 문자열·# 뒤는 없음)
    path: Mapped[str | None] = mapped_column(sa.String(300))
    # 브라우저 이름과 큰 판. 예: "Chrome 131"
    browser: Mapped[str | None] = mapped_column(sa.String(64))
    status: Mapped[FeedbackStatus] = mapped_column(
        enum_type(FeedbackStatus), default=FeedbackStatus.NEW, server_default=FeedbackStatus.NEW.value
    )
    seen_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
