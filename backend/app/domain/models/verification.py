"""사람 검증 기록(11/20 6번 묶음, 결정 9: 유사 파일 정답 쌍과 AI 결과 채점 둘 다 팀원이 직접).

- similar_labels: 팀원이 자기 파일 두 개를 보고 '같은 내용/판만 다름/다름'을 고른 기록. 시스템이 찾은 쌍(similar_pairs에
  있는 쌍)과 시스템이 찾지 않은 같은 과목 파일 쌍을 섞어 보이고, 어느 쪽인지는 화면에 보이지 않는다. 정밀도·재현율 계산은
  app/domain/services/verification.py.
- ai_item_grades: 팀원이 자기 AI 산출물의 항목(ai_quality.item_keys 단위)마다 '맞음/일부 맞음/틀림'을 고른 기록.
  scripts/judge_ai_quality.py가 같은 항목을 Claude로 채점한 결과(judge_*)도 이 행에 둔다(사람 채점과 일치율용).

지표용 기록이라 사람·파일·산출물이 지워져도 행은 남기고 번호만 비운다(ON DELETE SET NULL, 결정: 탈퇴 때 지표용 기록은
사람 번호만 비워 남김). 그래서 계산에 필요한 값(시스템이 찾았는지, 표본을 뽑은 모집단 크기, 도구, 근거 확인 결과)은
표시할 때 행에 함께 적어 둔다.

열거형은 다른 갈래와 enums.py 끝이 겹치지 않게 이 파일에 둔다(값 문자열을 VARCHAR(32)로 저장하는 것은 같다).
"""

import uuid
from datetime import datetime
from enum import StrEnum

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.domain.models.base import IdMixin, TimestampMixin, UTCDateTime, enum_type
from app.domain.models.enums import SimilarKind


class PairLabel(StrEnum):
    """사람이 두 파일을 보고 고른 답. same·version은 정리함에 올라와야 하는 쌍(같은 문서), different는 아닌 쌍."""

    SAME = "same"  # 같은 내용
    VERSION = "version"  # 판만 다름(같은 문서의 다른 판)
    DIFFERENT = "different"  # 다름


class ItemGrade(StrEnum):
    """AI 결과 항목 하나의 채점."""

    CORRECT = "correct"  # 맞음
    PARTIAL = "partial"  # 일부 맞음
    WRONG = "wrong"  # 틀림


class SimilarLabel(IdMixin, TimestampMixin, Base):
    """유사 파일 정답 쌍 한 개. file_a_id < file_b_id(문자열 비교, similar_pairs와 같은 규칙)."""

    __tablename__ = "similar_labels"
    __table_args__ = (sa.UniqueConstraint("user_id", "file_a_id", "file_b_id"),)

    # 표시한 팀원(두 파일의 주인). 탈퇴하면 비운다
    user_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("users.id", ondelete="SET NULL"), index=True)
    file_a_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("files.id", ondelete="SET NULL"))
    file_b_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("files.id", ondelete="SET NULL"))
    label: Mapped[PairLabel] = mapped_column(enum_type(PairLabel))
    # 표시한 때 시스템이 이 쌍을 찾았는지(similar_pairs에 있었는지)와 그 종류·점수
    system: Mapped[bool] = mapped_column(sa.Boolean)
    system_kind: Mapped[SimilarKind | None] = mapped_column(enum_type(SimilarKind))
    system_score: Mapped[float | None] = mapped_column(sa.Float)
    same_course: Mapped[bool] = mapped_column(sa.Boolean)
    # 표시한 때 그 사람의 두 모집단 크기: 시스템이 찾은 쌍 수, 시스템이 찾지 않은 같은 과목 파일 쌍 수.
    # 표본 비율이 달라(시스템 쌍은 적고 나머지는 많음) 재현율을 어림할 때 층마다 늘려 센다
    system_pool: Mapped[int] = mapped_column(sa.Integer, default=0)
    other_pool: Mapped[int] = mapped_column(sa.Integer, default=0)


class AiItemGrade(IdMixin, TimestampMixin, Base):
    """AI 결과 항목 하나의 사람 채점(그리고 있으면 Claude 채점). 항목 키는 처음 만든 결과 기준(ai_quality.item_keys)."""

    __tablename__ = "ai_item_grades"
    __table_args__ = (sa.UniqueConstraint("artifact_id", "item_key"),)

    user_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("users.id", ondelete="SET NULL"), index=True)
    artifact_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("artifacts.id", ondelete="SET NULL"))
    tool: Mapped[str] = mapped_column(sa.String(16))  # vocab·flowchart·mindmap·summary·quiz·compare
    item_key: Mapped[str] = mapped_column(sa.String(64))
    grade: Mapped[ItemGrade] = mapped_column(enum_type(ItemGrade))
    # 채점한 때 1층 근거 확인 결과(content.grounding.items). None = 확인할 글이 없었거나 근거 확인 전 산출물
    grounded: Mapped[bool | None] = mapped_column(sa.Boolean)
    # scripts/judge_ai_quality.py의 Claude 채점(사람 채점과 일치율). 아직 안 했으면 None
    judge_grade: Mapped[ItemGrade | None] = mapped_column(enum_type(ItemGrade))
    judge_model: Mapped[str | None] = mapped_column(sa.String(128))
    judged_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
