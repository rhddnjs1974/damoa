"""평가 지표(M1~M4) 측정용 로그와 일반 사용 로그.

인수인계 7절: "측정에 필요한 로그를 처음부터 심어 달라". 계산 방법은 docs/data-model.md의
"지표별 기록 위치"를 따른다. 로그 행에는 토큰·쿠키·비밀번호·LLM 프롬프트 원문을 넣지 않는다.
"""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.domain.models.base import (
    CreatedAtMixin,
    IdMixin,
    JSONDict,
    JSONList,
    UTCDateTime,
    enum_type,
    utcnow,
)
from app.domain.models.enums import ClassificationMethod, SearchResultKind, SyncStatus


class SyncRun(IdMixin, CreatedAtMixin, Base):
    """M1 동기화 정확도. LMS 동기화 1회 = 한 행.

    *_count: 이번 동기화에서 LMS로부터 받아 저장한 개수(시스템이 기록).
    verified_*: 사람이 eClass 화면에서 직접 센 값(나중에 채움). 둘을 비교해 정확도를 낸다.
    details / verified_details: 과목별 개수. 형식은 docs/data-model.md 참고.
    """

    __tablename__ = "sync_runs"
    __table_args__ = (sa.Index("ix_sync_runs_connection_started", "connection_id", "started_at"),)

    # 탈퇴해도 측정 기록은 사람 번호만 비워 남도록 SET NULL(11/20 6번 묶음, 마이그레이션 d2e3f4a5b6c7)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    # 연동을 지워도 측정 기록은 남도록 SET NULL
    connection_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("lms_connections.id", ondelete="SET NULL")
    )
    started_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    status: Mapped[SyncStatus] = mapped_column(enum_type(SyncStatus), default=SyncStatus.RUNNING)

    term_count: Mapped[int] = mapped_column(sa.Integer, default=0)
    course_count: Mapped[int] = mapped_column(sa.Integer, default=0)
    assignment_count: Mapped[int] = mapped_column(sa.Integer, default=0)
    submission_count: Mapped[int] = mapped_column(sa.Integer, default=0)
    module_count: Mapped[int] = mapped_column(sa.Integer, default=0)
    file_count: Mapped[int] = mapped_column(sa.Integer, default=0)  # 제출 첨부 메타데이터 수
    # 오류 목록. 예: [{"stage": "assignments", "course_external_id": "123", "error": "LmsPermissionError"}]
    errors: Mapped[list[Any]] = mapped_column(JSONList, default=list)
    # 과목별 개수(시스템). 예: {"courses": [{"external_id": "123", "name": "...", "assignment_count": 5}]}
    details: Mapped[dict[str, Any]] = mapped_column(JSONDict, default=dict)

    verified_course_count: Mapped[int | None] = mapped_column(sa.Integer)
    verified_assignment_count: Mapped[int | None] = mapped_column(sa.Integer)
    # 과목별 사람이 센 값. 예: {"courses": [{"external_id": "123", "assignment_count": 5}]}
    verified_details: Mapped[dict[str, Any] | None] = mapped_column(JSONDict)
    verified_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    verification_note: Mapped[str | None] = mapped_column(sa.String(500))  # 누가·어떻게 셌는지


class ClassificationEvent(IdMixin, CreatedAtMixin, Base):
    """M2 자동 분류 정확도. 파일 하나에 대한 분류 제안 1회 = 한 행.

    제안(suggested_*)은 만들 때 기록, 사용자가 확정하면 final_*·accepted·decided_at을 채운다.
    정답 기준은 사용자가 최종 확정한 값(final_*)이다.
    """

    __tablename__ = "classification_events"
    __table_args__ = (
        sa.CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
            name="confidence_range",
        ),
    )

    # 탈퇴해도 측정 기록은 사람 번호만 비워 남도록 SET NULL(11/20 6번 묶음)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    # 파일을 지워도 측정 기록은 남도록 SET NULL
    file_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("files.id", ondelete="SET NULL"), index=True
    )
    suggested_course_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("courses.id", ondelete="SET NULL")
    )
    suggested_week: Mapped[int | None] = mapped_column(sa.Integer)
    method: Mapped[ClassificationMethod] = mapped_column(enum_type(ClassificationMethod))
    confidence: Mapped[float | None] = mapped_column(sa.Float)  # 0~1
    final_course_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("courses.id", ondelete="SET NULL")
    )
    final_week: Mapped[int | None] = mapped_column(sa.Integer)
    accepted: Mapped[bool | None] = mapped_column(sa.Boolean)  # 제안을 고치지 않고 수락했는가
    experiment_tag: Mapped[str | None] = mapped_column(sa.String(64), index=True)  # 예: "m2-2026-11"
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


class SearchEvent(IdMixin, CreatedAtMixin, Base):
    """M3 검색 성공률·소요 시간. 검색 1회(검색어 입력 → 결과 클릭 또는 포기) = 한 행.

    실험 과제에서는 target_*(찾아야 하는 자료)를 미리 채우고, clicked_*와 같으면 성공이다.
    같은 과제 안에서 검색어를 여러 번 바꾸면 session_key로 묶는다.
    구글 드라이브 비교 측정값은 관찰자가 experiment_tag를 달리해 직접 입력한다.
    """

    __tablename__ = "search_events"
    __table_args__ = (sa.Index("ix_search_events_user_started", "user_id", "started_at"),)

    # 탈퇴해도 측정 기록은 사람 번호만 비워 남도록 SET NULL(11/20 6번 묶음). 탈퇴 함수(services/account.py)는 검색어도 비운다
    user_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("users.id", ondelete="SET NULL"))
    session_key: Mapped[str | None] = mapped_column(sa.String(64), index=True)
    query: Mapped[str] = mapped_column(sa.String(500))
    filters: Mapped[dict[str, Any]] = mapped_column(JSONDict, default=dict)  # 학기·과목 필터 등
    result_count: Mapped[int] = mapped_column(sa.Integer, default=0)
    clicked_kind: Mapped[SearchResultKind | None] = mapped_column(enum_type(SearchResultKind))
    clicked_id: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid)  # 여러 테이블을 가리켜 FK 없음
    clicked_rank: Mapped[int | None] = mapped_column(sa.Integer)  # 결과 목록에서 몇 번째(1부터)
    target_kind: Mapped[SearchResultKind | None] = mapped_column(enum_type(SearchResultKind))
    target_id: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid)
    started_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    ended_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    elapsed_ms: Mapped[int | None] = mapped_column(sa.Integer)
    success: Mapped[bool | None] = mapped_column(sa.Boolean)
    experiment_tag: Mapped[str | None] = mapped_column(sa.String(64), index=True)


class AiUsageLog(IdMixin, CreatedAtMixin, Base):
    """M4 AI 호출 비용. LLM을 부를 때마다(실패 포함) 한 행.

    비용(cost_usd)은 호출 시점의 단가로 계산해 저장한다(나중에 단가가 바뀌어도 기록은 그대로).
    프롬프트·응답 원문은 저장하지 않는다.
    """

    __tablename__ = "ai_usage_logs"
    __table_args__ = (
        sa.Index("ix_ai_usage_logs_user_created", "user_id", "created_at"),
        sa.CheckConstraint(
            "input_tokens >= 0 AND output_tokens >= 0 AND cost_usd >= 0", name="non_negative"
        ),
    )

    # 사용자를 지워도 비용 합계는 남도록 SET NULL
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("users.id", ondelete="SET NULL")
    )
    feature: Mapped[str] = mapped_column(sa.String(64), index=True)  # 예: "vocab_quiz", "classify_file"
    provider: Mapped[str] = mapped_column(sa.String(32))
    model: Mapped[str] = mapped_column(sa.String(128))
    input_tokens: Mapped[int] = mapped_column(sa.Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(sa.Integer, default=0)
    # input_tokens 가운데 제공사 캐시에 쓴 것·캐시에서 읽은 것(12/9 슬라이드 해설부터. 그 전 행은 0)
    cache_write_tokens: Mapped[int] = mapped_column(sa.Integer, default=0, server_default="0")
    cache_read_tokens: Mapped[int] = mapped_column(sa.Integer, default=0, server_default="0")
    # NULL = 단가를 모르는 모델(0으로 채우면 M4 비용이 실제보다 적게 보인다). app/domain/services/ai_usage.py
    cost_usd: Mapped[Decimal | None] = mapped_column(sa.Numeric(12, 6))
    latency_ms: Mapped[int | None] = mapped_column(sa.Integer)
    success: Mapped[bool] = mapped_column(sa.Boolean, default=True)
    error: Mapped[str | None] = mapped_column(sa.String(500))  # 오류 종류만(키·프롬프트 금지)
    request_id: Mapped[str | None] = mapped_column(sa.String(128))  # 제공사 청구 내역 대조용


class EventLog(IdMixin, CreatedAtMixin, Base):
    """일반 사용 로그(화면·기능 사용). 지표 외 분석용. props에 개인정보·비밀값을 넣지 말 것."""

    __tablename__ = "event_logs"
    __table_args__ = (sa.Index("ix_event_logs_name_created", "name", "created_at"),)

    user_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    name: Mapped[str] = mapped_column(sa.String(100))  # 예: "artifact.created"
    props: Mapped[dict[str, Any]] = mapped_column(JSONDict, default=dict)
