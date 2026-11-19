"""지표 화면 API(11/16 결정: 관리자만, 서비스 전체 집계만).

- GET /api/metrics/reuse?days=7|30|90  자료 재사용률(사용자 기준·자료 기준), 행동별 횟수, 최근 8주 추이
- GET /api/metrics/summary?days=7|30|90&scope=all  M2 자동 분류 수정률, M3 자료 탐색, M4 비용(서비스 전체)

관리자는 배포 설정 ADMIN_EMAILS에 적은 이메일. 개인별 목록은 내보내지 않는다(사람 수와 횟수만).
정의는 app/domain/services/reuse.py와 docs/metrics.md.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.auth import is_admin
from app.api.deps import get_current_user
from app.db import get_session
from app.domain.models import User
from app.domain.services.reuse import ReuseWindow, reuse_summary
from app.domain.services.service_metrics import (
    SCOPES,
    ClassificationCount,
    CostWindow,
    SearchGroup,
    service_summary,
)

router = APIRouter(tags=["metrics"])
PERIODS = (7, 30, 90)


def require_admin(user: User = Depends(get_current_user)) -> User:
    if not is_admin(user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail={"message": "관리자만 볼 수 있습니다"})
    return user


class BehaviorOut(BaseModel):
    behavior: Literal["past_material", "artifact_reopen", "quiz_retry", "portfolio_import"]
    events: int
    users: int


class WindowOut(BaseModel):
    start: datetime
    end: datetime
    active_users: int
    reuse_users: int
    user_rate: float | None
    reused_materials: int
    eligible_materials: int
    material_rate: float | None
    behaviors: list[BehaviorOut]


class ReuseMetricOut(BaseModel):
    days: int
    summary: WindowOut
    weeks: list[WindowOut]  # 오래된 주부터, 7일씩(자료 기준은 계산하지 않아 0)


def _out(w: ReuseWindow) -> WindowOut:
    return WindowOut(
        start=w.start, end=w.end, active_users=w.active_users, reuse_users=w.reuse_users, user_rate=w.user_rate,
        reused_materials=w.reused_materials, eligible_materials=w.eligible_materials, material_rate=w.material_rate,
        behaviors=[BehaviorOut(behavior=b.behavior, events=b.events, users=b.users) for b in w.behaviors],  # type: ignore[arg-type]
    )


@router.get("/metrics/reuse", response_model=ReuseMetricOut)
def reuse_metric(
    days: int = Query(7),
    session: Session = Depends(get_session),
    _: User = Depends(require_admin),
) -> ReuseMetricOut:
    if days not in PERIODS:
        raise HTTPException(status_code=422, detail={"message": "기간은 7·30·90일 중 하나입니다"})
    summary, weeks = reuse_summary(session, days)
    return ReuseMetricOut(days=days, summary=_out(summary), weeks=[_out(w) for w in weeks])


# ---------------------------------------------------------------------------
# M2·M3·M4 서비스 전체 집계(11/19, 계획 3번 묶음). 정의는 app/domain/services/service_metrics.py
# ---------------------------------------------------------------------------


class ClassificationCountOut(BaseModel):
    files: int
    auto_classified: int
    decided: int
    confirmed: int
    corrected: int
    users: int
    correction_rate: float | None
    correction_rate_of_decided: float | None


class ClassificationWayOut(BaseModel):
    way: str  # "upload"(올리기), "local_folder"(로컬 폴더), 그 밖의 실험 태그
    count: ClassificationCountOut


class ClassificationWeekOut(BaseModel):
    start: datetime
    end: datetime
    count: ClassificationCountOut


class ClassificationSummaryOut(BaseModel):
    total: ClassificationCountOut
    rows: int
    ways: list[ClassificationWayOut]
    weeks: list[ClassificationWeekOut]


class RankOut(BaseModel):
    rank: str
    clicks: int


class SearchGroupOut(BaseModel):
    tag: str | None  # None = 평소 사용
    attempts: int
    successes: int
    success_rate: float | None
    timed_attempts: int
    median_ms: float | None
    mean_ms: float | None
    success_median_ms: float | None
    success_mean_ms: float | None
    rows: int
    zero_result_rows: int
    zero_result_rate: float | None
    users: int
    ranks: list[RankOut]


class SearchSummaryOut(BaseModel):
    rows: int
    users: int
    groups: list[SearchGroupOut]


class FeatureCostOut(BaseModel):
    feature: str
    calls: int
    cost_usd: float
    unknown_cost_calls: int
    users: int


class CostWindowOut(BaseModel):
    start: datetime
    end: datetime
    calls: int
    failed_calls: int
    cost_usd: float
    unknown_cost_calls: int
    ai_users: int
    active_users: int
    cost_per_active_user: float | None
    features: list[FeatureCostOut]


class StorageOut(BaseModel):
    bytes: int
    files: int
    users: int


class ServiceSummaryOut(BaseModel):
    days: int
    scope: Literal["all"]
    start: datetime
    end: datetime
    classification: ClassificationSummaryOut
    search: SearchSummaryOut
    cost_period: CostWindowOut
    cost_month: CostWindowOut
    storage: StorageOut


def _count_out(c: ClassificationCount) -> ClassificationCountOut:
    return ClassificationCountOut(
        files=c.files, auto_classified=c.auto_classified, decided=c.decided, confirmed=c.confirmed,
        corrected=c.corrected, users=c.users, correction_rate=c.correction_rate,
        correction_rate_of_decided=c.correction_rate_of_decided,
    )


def _group_out(g: SearchGroup) -> SearchGroupOut:
    return SearchGroupOut(
        tag=g.tag, attempts=g.attempts, successes=g.successes, success_rate=g.success_rate,
        timed_attempts=g.timed_attempts, median_ms=g.median_ms, mean_ms=g.mean_ms,
        success_median_ms=g.success_median_ms, success_mean_ms=g.success_mean_ms, rows=g.rows,
        zero_result_rows=g.zero_result_rows, zero_result_rate=g.zero_result_rate, users=g.users,
        ranks=[RankOut(rank=r.rank, clicks=r.clicks) for r in g.ranks],
    )


def _cost_out(w: CostWindow) -> CostWindowOut:
    return CostWindowOut(
        start=w.start, end=w.end, calls=w.calls, failed_calls=w.failed_calls, cost_usd=w.cost_usd,
        unknown_cost_calls=w.unknown_cost_calls, ai_users=w.ai_users, active_users=w.active_users,
        cost_per_active_user=w.cost_per_active_user,
        features=[FeatureCostOut(feature=f.feature, calls=f.calls, cost_usd=f.cost_usd,
                                 unknown_cost_calls=f.unknown_cost_calls, users=f.users) for f in w.features],
    )


@router.get("/metrics/summary", response_model=ServiceSummaryOut)
def summary_metric(
    days: int = Query(7),
    scope: str = Query("all"),
    session: Session = Depends(get_session),
    _: User = Depends(require_admin),
) -> ServiceSummaryOut:
    if days not in PERIODS:
        raise HTTPException(status_code=422, detail={"message": "기간은 7·30·90일 중 하나입니다"})
    if scope not in SCOPES:
        raise HTTPException(status_code=422, detail={"message": "범위는 지금 all만 됩니다"})
    s = service_summary(session, days, scope)
    c = s.classification
    return ServiceSummaryOut(
        days=s.days, scope="all", start=s.start, end=s.end,
        classification=ClassificationSummaryOut(
            total=_count_out(c.total), rows=c.rows,
            ways=[ClassificationWayOut(way=w.way, count=_count_out(w.count)) for w in c.ways],
            weeks=[ClassificationWeekOut(start=w.start, end=w.end, count=_count_out(w.count)) for w in c.weeks],
        ),
        search=SearchSummaryOut(rows=s.search_rows, users=s.search_users,
                                groups=[_group_out(g) for g in s.search_groups]),
        cost_period=_cost_out(s.cost_period),
        cost_month=_cost_out(s.cost_month),
        storage=StorageOut(bytes=s.storage.bytes, files=s.storage.files, users=s.storage.users),
    )
