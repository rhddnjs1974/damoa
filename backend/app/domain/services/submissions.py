"""'낸 과제'인지 판단하는 규칙 하나(홈 대시보드, 학기 타임라인, 과목 화면, 연관 과목이 같이 쓴다).

채점만 되고 낸 적은 없는 과제(미제출 0점 처리, 종이로 낸 시험 점수 입력 등)는 eClass 상태가 '채점됨'이어도
제출로 보지 않는다. 제출 시각이 있거나 상태가 제출·검토 중이고, 미제출 표시가 없을 때만 낸 과제다.
"""

from __future__ import annotations

import sqlalchemy as sa

from app.domain.models import Submission, SubmissionState

__all__ = ["is_submitted", "submitted_clause"]

_HANDED_IN = (SubmissionState.SUBMITTED, SubmissionState.PENDING_REVIEW)


def is_submitted(sub: Submission | None) -> bool:
    return sub is not None and not sub.missing and (sub.submitted_at is not None or sub.state in _HANDED_IN)


def submitted_clause() -> sa.ColumnElement[bool]:
    """SQL에서 같은 규칙(Submission과 join한 쿼리에 쓴다)."""
    return sa.and_(
        sa.func.coalesce(Submission.missing, False).is_(False),
        sa.or_(Submission.submitted_at.is_not(None), Submission.state.in_(_HANDED_IN)),
    )
