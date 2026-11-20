"""관리자 지표: 파일럿 현황과 M1 동기화 정확도(11/20 6번 묶음). 관리자만, 수만(사람별 목록 없음).

- GET /api/metrics/pilot                          파일럿 현황 카드(받은 의견 수 포함) + 구분별 계정 수(범위 전환 줄에 씀)
- GET /api/metrics/sync?days=7|30|90&scope=pilot|all  M1: 동기화 실행 통계(기간 안)와 사람이 센 값과의 일치율(넣은 실행 전체)

정의는 app/domain/services/pilot_status.py, sync_accuracy.py, docs/metrics.md.
"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.metrics import Scope, check_period, check_scope_param, require_admin
from app.config import settings
from app.db import get_session
from app.domain.models import User
from app.domain.services.metric_scope import DEFAULT_SCOPE, cohort_counts, excluded_counts
from app.domain.services.pilot_status import pilot_status
from app.domain.services.service_metrics import period_bounds
from app.domain.services.sync_accuracy import agreement_stats, run_stats

router = APIRouter(tags=["metrics"])


class PilotStatusOut(BaseModel):
    cohorts: dict[str, int]  # 구분별 계정 수(team·pilot·demo·test)
    pilot_users: int
    signup_limit: int
    signup_open: bool  # 설정으로 본 상태(가입 코드·문의 연락처·상한)
    signup_closed_reason: str | None
    active_7d: int
    eclass_connected: int
    files: int
    file_users: int
    ai_cost_month_usd: float
    ai_calls_month: int
    ai_unknown_cost_calls_month: int
    month_start: datetime
    feedback_7d: int  # 최근 7일 받은 파일럿 의견 수(수만)
    feedback_unseen: int  # 아직 확인하지 않은 파일럿 의견 수(기간 무관)


@router.get("/metrics/pilot", response_model=PilotStatusOut)
def pilot_metric(session: Session = Depends(get_session), _: User = Depends(require_admin)) -> PilotStatusOut:
    s = pilot_status(session, limit=settings.PILOT_SIGNUP_LIMIT, code=settings.PILOT_SIGNUP_CODE,
                     contact=settings.PRIVACY_CONTACT)
    return PilotStatusOut(cohorts=cohort_counts(session), **s.__dict__)


class SyncGroupOut(BaseModel):
    sync_scope: str  # current_term(이번 학기) / all(전체 학기)
    runs: int
    timed_runs: int
    median_seconds: float | None
    mean_seconds: float | None
    mean_courses: float | None
    mean_assignments: float | None


class SyncRunsOut(BaseModel):
    runs: int
    users: int
    by_status: dict[str, int]
    succeeded: int  # 성공 + 일부 실패
    failed: int
    groups: list[SyncGroupOut]


class SyncAgreementOut(BaseModel):
    verified_runs: int
    users: int
    course_runs: int
    course_rate: float | None
    course_exact: int
    assignment_runs: int
    assignment_rate: float | None
    assignment_exact: int
    detail_runs: int
    detail_courses: int
    detail_matched: int
    detail_rate: float | None


class SyncMetricOut(BaseModel):
    days: int
    scope: Scope
    excluded: dict[str, int]
    start: datetime
    end: datetime
    runs: SyncRunsOut
    agreement: SyncAgreementOut


@router.get("/metrics/sync", response_model=SyncMetricOut)
def sync_metric(
    days: int = Query(7),
    scope: str = Query(DEFAULT_SCOPE),
    session: Session = Depends(get_session),
    _: User = Depends(require_admin),
) -> SyncMetricOut:
    check_period(days)
    sc = check_scope_param(scope)
    start, end = period_bounds(days)
    return SyncMetricOut(
        days=days, scope=sc, excluded=excluded_counts(session, sc), start=start, end=end,
        runs=SyncRunsOut(**run_stats(session, start, end, sc)),
        agreement=SyncAgreementOut(**agreement_stats(session, sc)),
    )
