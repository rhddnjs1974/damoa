"""지표 화면 API(11/16 결정: 관리자만, 서비스 전체 집계만).

- GET /api/metrics/reuse?days=7|30|90&scope=pilot|all  자료 재사용률(사용자 기준·자료 기준), 행동별 횟수, 최근 8주 추이
- GET /api/metrics/summary?days=7|30|90&scope=pilot|all  M2 자동 분류 수정률, M3 자료 탐색, M4 비용
- GET /api/metrics/quality?days=7|30|90&scope=pilot|all  유사 파일 판별 품질(오탐률)과 AI 결과 품질(근거율·수정률·틀림 표시).
  기간은 재사용률·summary와 같다(period_bounds: 오늘 포함 한국 날짜 N일)

범위(scope, 11/20 6번 묶음, app/domain/services/metric_scope.py): pilot(기본, 파일럿 참가자만)·all(팀원+파일럿).
시연(demo)·시험(test) 계정은 늘 뺀다. 응답마다 scope와 뺀 계정 수(구분별 개수, excluded)를 싣는다.
파일럿 현황과 M1 동기화 정확도는 app/api/metrics_pilot.py.

관리자는 배포 설정 ADMIN_EMAILS에 적은 이메일. 개인별 목록은 내보내지 않는다(사람 수와 횟수만).
정의는 app/domain/services/reuse.py와 docs/metrics.md.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.auth import is_admin
from app.api.deps import get_current_user
from app.db import get_session
from app.domain.models import User, UserCohort
from app.domain.services.ai_quality import ai_quality
from app.domain.services.enrich_metrics import enrich_quality
from app.domain.services.auth import SEED_DEMO_DISPLAY_NAME  # noqa: F401  (시연 계정 표시 이름. 시험이 여기서 가져다 쓴다)
from app.domain.services.metric_scope import DEFAULT_SCOPE, SCOPE_MESSAGE, SCOPES, excluded_counts
from app.domain.services.reuse import ReuseWindow, reuse_summary
from app.domain.services.similar_files import similar_quality
from app.domain.services.service_metrics import (
    ClassificationCount,
    CostWindow,
    SearchGroup,
    period_bounds,
    service_summary,
)

router = APIRouter(tags=["metrics"])
PERIODS = (7, 30, 90)
Scope = Literal["pilot", "all"]


def require_admin(user: User = Depends(get_current_user)) -> User:
    if not is_admin(user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail={"message": "관리자만 볼 수 있습니다"})
    return user


def check_period(days: int) -> None:
    if days not in PERIODS:
        raise HTTPException(status_code=422, detail={"message": "기간은 7·30·90일 중 하나입니다"})


def check_scope_param(scope: str) -> Scope:
    if scope not in SCOPES:
        raise HTTPException(status_code=422, detail={"message": SCOPE_MESSAGE})
    return scope  # type: ignore[return-value]


class BehaviorOut(BaseModel):
    behavior: Literal["past_material", "artifact_reopen", "quiz_retry", "portfolio_import", "processed_reopen", "related_open"]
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
    scope: Scope
    excluded: dict[str, int]  # 이 범위에서 뺀 계정 수(구분별: team·demo·test)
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
    scope: str = Query(DEFAULT_SCOPE),
    session: Session = Depends(get_session),
    _: User = Depends(require_admin),
) -> ReuseMetricOut:
    check_period(days)
    sc = check_scope_param(scope)
    summary, weeks = reuse_summary(session, days, scope=sc)
    return ReuseMetricOut(days=days, scope=sc, excluded=excluded_counts(session, sc), summary=_out(summary),
                          weeks=[_out(w) for w in weeks])


# ---------------------------------------------------------------------------
# M2·M3·M4 집계(11/19, 계획 3번 묶음). 정의는 app/domain/services/service_metrics.py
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
    calls: int  # 실제 호출 전체(범위와 상관없음)
    failed_calls: int
    cost_usd: float  # 실제 지출 합계(범위와 상관없음)
    unknown_cost_calls: int
    ai_users: int  # 범위 안
    active_users: int  # 범위 안
    cost_per_active_user: float | None  # 범위 안 비용 / 범위 안 활동 사용자
    features: list[FeatureCostOut]  # 실제 지출 전체
    scope_calls: int  # 범위 안 사용자의 호출
    scope_cost_usd: float
    scope_unknown_cost_calls: int


class StorageOut(BaseModel):
    bytes: int
    files: int
    users: int


class ServiceSummaryOut(BaseModel):
    days: int
    scope: Scope
    excluded: dict[str, int]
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
        scope_calls=w.scope_calls, scope_cost_usd=w.scope_cost_usd, scope_unknown_cost_calls=w.scope_unknown_cost_calls,
    )


@router.get("/metrics/summary", response_model=ServiceSummaryOut)
def summary_metric(
    days: int = Query(7),
    scope: str = Query(DEFAULT_SCOPE),
    session: Session = Depends(get_session),
    _: User = Depends(require_admin),
) -> ServiceSummaryOut:
    check_period(days)
    sc = check_scope_param(scope)
    s = service_summary(session, days, sc)
    c = s.classification
    return ServiceSummaryOut(
        days=s.days, scope=sc, excluded=excluded_counts(session, sc), start=s.start, end=s.end,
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


# 시연 합성 데이터 계정(scripts/seed_demo.py가 만듦). 11/20 6번 묶음부터 사용자 구분(users.cohort=demo)으로 알아본다.
# 구분은 시드 스크립트와 마이그레이션(d1e2f3a4b5c6: 표시 이름과 학기 표시가 모두 맞는 옛 계정을 demo로 바꿈)만 정하고, 가입으로는
# 정할 수 없다. 가입에서 시연 표시 이름을 거절하는 것(domain/services/auth.py)은 그대로 둔다.
# 시드가 학기 external_id에 붙이는 머리말. 판정에는 더 쓰지 않지만 마이그레이션과 시드가 같은 값을 쓰는지 시험이 확인한다
SEED_DEMO_MARK_PREFIX = "demo-"


def is_demo_user(user: User) -> bool:
    """시연 합성 데이터 계정인지(AI 시연 몫 판정, app/api/ai_tools.py demo_reserve_for)."""
    return user.cohort == UserCohort.DEMO


def demo_user_ids(session: Session) -> list[uuid.UUID]:
    return list(session.scalars(sa.select(User.id).where(User.cohort == UserCohort.DEMO)))


# 옛 이름(11/19). 다른 곳에서 부르던 것을 위해 남긴다. 판정은 cohort로 바뀌었다
def is_seed_demo_user(session: Session, user: User) -> bool:  # noqa: ARG001
    return is_demo_user(user)


seed_demo_user_ids = demo_user_ids


@router.get("/metrics/quality")
def quality_metric(
    days: int = Query(7),
    scope: str = Query(DEFAULT_SCOPE),
    session: Session = Depends(get_session),
    _: User = Depends(require_admin),
) -> dict[str, Any]:
    """판별·생성 품질(11/19 3번 묶음). 형식은 similar_files.similar_quality, ai_quality.ai_quality 설명 그대로.

    둘 다 범위 안 사용자의 합계이고 사람별 목록·파일 이름은 없다. 기간(start~end)은 재사용률·summary와 같은
    period_bounds(오늘 포함 한국 날짜 N일, 끝은 내일 0시(한국)). 유사 파일의 open만 기간과 상관없이 지금 열린 쌍이다.
    시연·시험 계정은 범위에서 늘 빠진다(합성 산출물이 고치지 않은 결과로 섞이지 않게).
    """
    check_period(days)
    sc = check_scope_param(scope)
    start, end = period_bounds(days)
    return {
        "days": days,
        "scope": sc,
        "excluded": excluded_counts(session, sc),
        "start": start.isoformat(),
        "end": end.isoformat(),
        "similar": similar_quality(session, since=start, until=end, scope=sc),
        "ai": ai_quality(session, since=start, until=end, scope=sc),
        # 11/28 파일 처리 단계(필기 인식·녹음 전사본·출제 암시 맞아요 비율·처리 AI 비용)
        "enrich": enrich_quality(session, since=start, until=end, scope=sc),
    }
