"""지표 화면 API(11/16 결정: 관리자만, 서비스 전체 집계만).

- GET /api/metrics/reuse?days=7|30|90  자료 재사용률(사용자 기준·자료 기준), 행동별 횟수, 최근 8주 추이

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
