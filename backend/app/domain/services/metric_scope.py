"""관리자 지표의 사용자 범위(11/20 6번 묶음, 결정 11 파일럿 운영).

users.cohort(UserCohort)로 가른다.
- pilot(기본): 파일럿 참가자만(cohort=pilot).
- all: 팀원과 파일럿 참가자(cohort=team, pilot).
시연 합성 데이터 계정(demo)과 시험 자동화 계정(test)은 어느 범위에서도 늘 뺀다.

범위는 사람이 남긴 기록(사용자 번호가 있는 행)에만 적용된다. 탈퇴해 사람 번호가 비워진 기록은 어느 구분인지 알 수 없어
범위 집계에서 빠지고, 서비스 전체 비용 합계처럼 '실제 지출 그대로'인 숫자에만 들어간다. 다만 기록할 때 구분을 행에 복사해 둔
표(feedback.cohort, search_events.filters.cohort)는 그 사본으로 가른다(cohort_in_scope, cohort_column_in_scope).
정의와 표마다 쓰는 규칙은 docs/metrics.md '범위'.
"""

from __future__ import annotations

import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.domain.models import User, UserCohort

SCOPES = ("pilot", "all")
DEFAULT_SCOPE = "pilot"
SCOPE_COHORTS: dict[str, tuple[UserCohort, ...]] = {
    "pilot": (UserCohort.PILOT,),
    "all": (UserCohort.TEAM, UserCohort.PILOT),
}
COHORT_ORDER = (UserCohort.TEAM, UserCohort.PILOT, UserCohort.DEMO, UserCohort.TEST)
SCOPE_MESSAGE = "범위는 pilot(파일럿만)이나 all(전체) 중 하나입니다"


def check_scope(scope: str) -> str:
    if scope not in SCOPES:
        raise ValueError(SCOPE_MESSAGE)
    return scope


def scope_cohorts(scope: str) -> tuple[UserCohort, ...]:
    return SCOPE_COHORTS[check_scope(scope)]


def cohort_in_scope(cohort: str | UserCohort | None, scope: str) -> bool:
    """구분 값 하나(행에 복사해 둔 사본이나 지금 users.cohort)가 범위 안인지. 모르는 구분(None)은 늘 뺀다."""
    if cohort is None:
        return False
    return str(cohort) in {c.value for c in scope_cohorts(scope)}


def cohort_column_in_scope(column: Any, scope: str) -> sa.ColumnElement[bool]:
    """구분을 복사해 둔 칸(예: Feedback.cohort)이 범위 안인지. 사람 번호가 빈 행도 이 칸으로 가른다."""
    return column.in_(list(scope_cohorts(scope)))


def scope_user_select(scope: str) -> sa.Select[tuple[uuid.UUID]]:
    """범위 안 사용자 번호를 고르는 SELECT(다른 질의의 IN 조건에 넣는다. 사용자 수가 늘어도 변수 수 제한에 걸리지 않게)."""
    return sa.select(User.id).where(User.cohort.in_(list(scope_cohorts(scope))))


def in_scope(column: Any, scope: str | None) -> sa.ColumnElement[bool]:
    """column(사용자 번호)이 범위 안인지. scope가 None이면 거르지 않는다(모든 계정, 지표 밖에서 쓰는 옛 호출)."""
    if scope is None:
        return sa.true()
    return column.in_(scope_user_select(scope))


def scope_user_ids(session: Session, scope: str) -> set[uuid.UUID]:
    return set(session.scalars(scope_user_select(scope)).all())


def cohort_counts(session: Session) -> dict[str, int]:
    """구분별 계정 수(네 구분 모두, 없으면 0). 사람별 목록은 없다."""
    rows = session.execute(sa.select(User.cohort, sa.func.count()).group_by(User.cohort)).all()
    found = {str(c): int(n) for c, n in rows}
    return {str(c): found.get(str(c), 0) for c in COHORT_ORDER}


def excluded_counts(session: Session, scope: str) -> dict[str, int]:
    """이 범위에서 뺀 계정 수(구분별). pilot이면 team·demo·test, all이면 demo·test."""
    inside = {str(c) for c in scope_cohorts(scope)}
    return {k: v for k, v in cohort_counts(session).items() if k not in inside}
