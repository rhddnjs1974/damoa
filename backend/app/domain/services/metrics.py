"""지표 기록 도우미 (M2 분류, M3 검색, 일반 사용 로그). 자체 구현.

- 행을 추가하고 flush만 한다(id가 생김). commit은 호출자(라우터·서비스)가 한다.
- 계산 방법은 docs/data-model.md 6절. M1은 lms_sync.py, M4는 ai_usage.py가 기록한다.
- 로그에 토큰·쿠키·비밀번호를 넣지 않는다(log_event는 의심스러운 키를 거부한다).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.domain.models import (
    ClassificationEvent,
    ClassificationMethod,
    Course,
    EventLog,
    File,
    SearchEvent,
    SearchResultKind,
    utcnow,
)

__all__ = [
    "classification_summary",
    "decide_classification",
    "finish_search",
    "log_event",
    "record_classification",
    "start_search",
]

# event_logs.props에 들어가면 안 되는 키(부분 일치, 소문자)
_FORBIDDEN_PROP_KEYS = ("token", "cookie", "password", "secret", "authorization", "api_key", "apikey")


# ---------- M2 자동 분류 ----------


def record_classification(
    session: Session,
    *,
    user_id: uuid.UUID,
    method: ClassificationMethod | str,
    file_id: uuid.UUID | None = None,
    suggested_course_id: uuid.UUID | None = None,
    suggested_week: int | None = None,
    confidence: float | None = None,
    experiment_tag: str | None = None,
) -> ClassificationEvent:
    """파일 분류를 제안할 때 한 행. 사용자가 확정하면 decide_classification()."""
    event = ClassificationEvent(
        user_id=user_id,
        file_id=file_id,
        method=ClassificationMethod(method),
        suggested_course_id=suggested_course_id,
        suggested_week=suggested_week,
        confidence=confidence,
        experiment_tag=experiment_tag,
    )
    session.add(event)
    session.flush()
    return event


def decide_classification(
    session: Session,
    event: ClassificationEvent,
    *,
    final_course_id: uuid.UUID | None,
    final_week: int | None,
    decided_at: datetime | None = None,
    update_file: bool = True,
) -> ClassificationEvent:
    """사용자가 과목·주차를 확정(수락 또는 수정). 정답 = 확정값. 파일의 현재 분류도 같이 바꾼다.

    과목을 정하면 파일의 학기(term_id)도 그 과목의 학기로 맞춘다. 다른 학기 과목으로 옮겼는데
    term_id가 옛 학기로 남으면 학기별 화면에서 엉뚱한 학기에 보이기 때문이다.
    과목을 비우면(None) term_id는 그대로 둔다(과목 없이 학기만 아는 경우).
    """
    course = session.get(Course, final_course_id) if final_course_id is not None else None
    if final_course_id is not None and course is None:
        raise ValueError("확정한 과목(final_course_id)을 찾을 수 없습니다")
    event.final_course_id = final_course_id
    event.final_week = final_week
    event.accepted = final_course_id == event.suggested_course_id and final_week == event.suggested_week
    event.decided_at = decided_at or utcnow()
    if update_file and event.file_id is not None:
        file = session.get(File, event.file_id)
        if file is not None:
            file.course_id = final_course_id
            file.week_no = final_week
            if course is not None:
                file.term_id = course.term_id
    session.flush()
    return event


def classification_summary(session: Session, user_id: uuid.UUID, method: ClassificationMethod | None = None) -> dict[str, Any]:
    """자동 분류 수정률(멘토 11/6 제안 지표). 파일당 가장 최근 분류 기록만 센다.

    corrected: 사용자가 확정한 값이 제안과 다름(분류를 못 해 사용자가 넣은 경우 포함)
    correction_rate = corrected / total. 아직 사용자가 손대지 않은 파일은 수정하지 않은 것으로 본다
    (분류가 맞으면 사용자는 보통 아무것도 하지 않는다). decided 기준 비율도 함께 준다.
    """
    latest = (
        sa.select(ClassificationEvent.file_id, sa.func.max(ClassificationEvent.created_at).label("at"))
        .where(ClassificationEvent.user_id == user_id, ClassificationEvent.file_id.is_not(None))
        # AI 제안 기록(6번 묶음, classify_ai.py)은 method=ai로 물을 때만 센다. 기본은 규칙 분류 수정률
        .where(ClassificationEvent.method == ClassificationMethod.AI if method == ClassificationMethod.AI
               else ClassificationEvent.method != ClassificationMethod.AI)
        .group_by(ClassificationEvent.file_id)
        .subquery()
    )
    query = sa.select(ClassificationEvent).join(
        latest,
        sa.and_(ClassificationEvent.file_id == latest.c.file_id, ClassificationEvent.created_at == latest.c.at),
    )
    if method is not None:
        query = query.where(ClassificationEvent.method == ClassificationMethod(method))
    events = session.scalars(query).all()
    total = len(events)
    suggested = sum(1 for e in events if e.suggested_course_id is not None)
    decided = [e for e in events if e.decided_at is not None]
    corrected = sum(1 for e in decided if e.accepted is False)
    return {
        "total": total,
        "auto_classified": suggested,
        "decided": len(decided),
        "confirmed": sum(1 for e in decided if e.accepted is True),
        "corrected": corrected,
        "correction_rate": corrected / total if total else None,
        "correction_rate_of_decided": corrected / len(decided) if decided else None,
    }


# ---------- M3 검색 ----------


def start_search(
    session: Session,
    *,
    user_id: uuid.UUID,
    query: str,
    result_count: int,
    filters: dict[str, Any] | None = None,
    session_key: str | None = None,
    target_kind: SearchResultKind | str | None = None,
    target_id: uuid.UUID | None = None,
    experiment_tag: str | None = None,
    started_at: datetime | None = None,
) -> SearchEvent:
    """검색을 실행할 때 한 행. 실험 과제면 target_*(찾아야 하는 자료)를 미리 넣는다."""
    event = SearchEvent(
        user_id=user_id,
        query=query[:500],
        result_count=result_count,
        filters=dict(filters or {}),
        session_key=session_key,
        target_kind=SearchResultKind(target_kind) if target_kind is not None else None,
        target_id=target_id,
        experiment_tag=experiment_tag,
        started_at=started_at or utcnow(),
    )
    session.add(event)
    session.flush()
    return event


def finish_search(
    session: Session,
    event: SearchEvent,
    *,
    clicked_kind: SearchResultKind | str | None = None,
    clicked_id: uuid.UUID | None = None,
    clicked_rank: int | None = None,
    ended_at: datetime | None = None,
) -> SearchEvent:
    """결과를 클릭했거나(clicked_*) 포기했을 때(clicked 없음) 호출. 소요 시간·성공 여부를 채운다.

    성공 판정: target이 있으면 클릭한 것이 target과 같을 때만, 없으면 무언가를 클릭했으면 성공.
    """
    kind = SearchResultKind(clicked_kind) if clicked_kind is not None else None
    ended = ended_at or utcnow()
    event.clicked_kind = kind
    event.clicked_id = clicked_id
    event.clicked_rank = clicked_rank
    event.ended_at = ended
    event.elapsed_ms = max(0, round((ended - event.started_at).total_seconds() * 1000))
    if event.target_id is not None:
        event.success = clicked_id == event.target_id and (
            event.target_kind is None or kind == event.target_kind
        )
    else:
        event.success = clicked_id is not None
    session.flush()
    return event


# ---------- 일반 사용 로그 ----------


def log_event(
    session: Session,
    name: str,
    *,
    user_id: uuid.UUID | None = None,
    props: dict[str, Any] | None = None,
) -> EventLog:
    """화면·기능 사용 로그 한 행. 예: log_event(s, "artifact.created", user_id=u, props={"kind": "VOCAB"})."""
    props = dict(props or {})
    for key in props:
        lowered = str(key).lower()
        if any(word in lowered for word in _FORBIDDEN_PROP_KEYS):
            raise ValueError(f"event_logs.props에 비밀값으로 보이는 키를 넣을 수 없습니다: {key}")
    event = EventLog(user_id=user_id, name=name[:100], props=props)
    session.add(event)
    session.flush()
    return event
