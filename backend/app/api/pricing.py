"""요금 안내 시안과 가격 제시 반응 API(11/20 6번 묶음, 후보 21). 결제는 없다.
정의는 app/domain/services/pricing.py와 docs/feedback.md.

- GET  /api/pricing  요금안 시안과 내 마지막 답
- POST /api/pricing/shown  안내를 봄(where: ai_limit|settings). 같은 자리는 하루 한 번만 남긴다
- POST /api/pricing/response  '이 가격이면 쓰겠다/안 쓰겠다'(plan·answer·where)
- GET  /api/metrics/pricing?days=7|30|90&scope=pilot|all  관리자: 본 사람·응답한 사람·쓰겠다 비율·요금안별 분포(수만)
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.api.metrics import PERIODS, require_admin
from app.db import get_session
from app.domain.models import User
from app.domain.services.pricing import (
    PRICING_SCOPES,
    PriceLimitError,
    last_response,
    price_plans,
    pricing_summary,
    record_response,
    record_shown,
)
from app.domain.services.service_metrics import period_bounds

router = APIRouter(tags=["pricing"])

Where = Literal["ai_limit", "settings"]


class PlanOut(BaseModel):
    key: str
    name: str
    monthly_krw: int
    features: list[str]


class LastAnswerOut(BaseModel):
    plan: str | None
    answer: Literal["yes", "no"] | None
    at: datetime


class PricingOut(BaseModel):
    plans: list[PlanOut]
    last: LastAnswerOut | None


@router.get("/pricing", response_model=PricingOut)
def pricing(session: Session = Depends(get_session), user: User = Depends(get_current_user)) -> PricingOut:
    last = last_response(session, user)
    return PricingOut(
        plans=[PlanOut(key=p.key, name=p.name, monthly_krw=p.monthly_krw, features=list(p.features)) for p in price_plans()],
        last=LastAnswerOut(**last) if last else None,
    )


class ShownIn(BaseModel):
    where: Where


@router.post("/pricing/shown", status_code=status.HTTP_204_NO_CONTENT)
def pricing_shown(body: ShownIn, session: Session = Depends(get_session), user: User = Depends(get_current_user)) -> Response:
    if record_shown(session, user, body.where):
        session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


class ResponseIn(BaseModel):
    plan: str | None = Field(default=None, max_length=32)
    answer: Literal["yes", "no"]
    where: Where


@router.post("/pricing/response", response_model=LastAnswerOut)
def pricing_response(body: ResponseIn, session: Session = Depends(get_session),
                     user: User = Depends(get_current_user)) -> LastAnswerOut:
    try:
        event = record_response(session, user, plan=body.plan, answer=body.answer, where=body.where)
    except PriceLimitError as exc:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail={"message": str(exc)}) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"message": str(exc)}) from exc
    session.commit()
    return LastAnswerOut(plan=body.plan, answer=body.answer, at=event.created_at)


class PlanCountOut(BaseModel):
    plan: str
    name: str | None  # 설정에서 빠진 옛 요금안이면 None
    monthly_krw: int | None
    yes: int
    no: int


class PricingMetricOut(BaseModel):
    days: int
    scope: Literal["pilot", "all"]
    start: datetime
    end: datetime
    shown_users: int
    shown_by_where: dict[str, int]
    responded_users: int
    yes_users: int
    yes_rate: float | None
    by_plan: list[PlanCountOut]
    no_without_plan: int


@router.get("/metrics/pricing", response_model=PricingMetricOut)
def pricing_metric(
    days: int = Query(7),
    scope: str = Query("pilot"),
    session: Session = Depends(get_session),
    _: User = Depends(require_admin),
) -> PricingMetricOut:
    if days not in PERIODS:
        raise HTTPException(status_code=422, detail={"message": "기간은 7·30·90일 중 하나입니다"})
    if scope not in PRICING_SCOPES:
        raise HTTPException(status_code=422, detail={"message": "범위는 pilot(파일럿만) 또는 all(전체)입니다"})
    start, end = period_bounds(days)
    return PricingMetricOut(days=days, **pricing_summary(session, scope=scope, start=start, end=end))
