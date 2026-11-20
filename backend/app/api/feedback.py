"""앱 안 의견 보내기 API(11/20 6번 묶음, 후보 19). 정의는 app/domain/services/feedback.py와 docs/feedback.md.

- POST /api/feedback  의견 보내기(로그인한 사용자). 종류·글·화면 경로·브라우저만 받는다. 하루 상한을 넘으면 429
- GET  /api/metrics/feedback?days=7|30|90&scope=pilot|all  관리자: 받은 수와 최근 목록(이름·이메일 없이)
- POST /api/metrics/feedback/{id}/seen  관리자: '확인함' 표시
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.api.metrics import PERIODS, require_admin
from app.db import get_session
from app.domain.models import FeedbackKind, User
from app.domain.models.feedback import FEEDBACK_BODY_MAX
from app.domain.services.feedback import (
    FEEDBACK_SCOPES,
    FeedbackLimitError,
    feedback_summary,
    mark_seen,
    submit_feedback,
)
from app.domain.services.service_metrics import period_bounds

router = APIRouter(tags=["feedback"])

KindLiteral = Literal["inconvenience", "bug", "suggestion"]


class FeedbackIn(BaseModel):
    kind: KindLiteral
    body: str = Field(min_length=1, max_length=FEEDBACK_BODY_MAX)
    # 화면이 자동으로 붙이는 값. 서버가 다시 자른다(경로의 ?·# 뒤, 브라우저 글자)
    path: str | None = Field(default=None, max_length=2000)
    browser: str | None = Field(default=None, max_length=200)


class FeedbackSentOut(BaseModel):
    id: uuid.UUID
    created_at: datetime


@router.post("/feedback", response_model=FeedbackSentOut, status_code=status.HTTP_201_CREATED)
def send_feedback(
    body: FeedbackIn,
    session: Session = Depends(get_session),
    user: User = Depends(get_current_user),
) -> FeedbackSentOut:
    try:
        row = submit_feedback(session, user, kind=FeedbackKind(body.kind), body=body.body, path=body.path,
                              browser=body.browser)
    except FeedbackLimitError as exc:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail={"message": str(exc)}) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"message": str(exc)}) from exc
    session.commit()
    return FeedbackSentOut(id=row.id, created_at=row.created_at)


class FeedbackItemOut(BaseModel):
    id: uuid.UUID
    kind: KindLiteral
    body: str
    path: str | None
    browser: str | None
    cohort: str
    status: Literal["new", "seen"]
    created_at: datetime


class FeedbackMetricOut(BaseModel):
    days: int
    scope: Literal["pilot", "all"]
    start: datetime
    end: datetime
    received: int
    by_kind: dict[str, int]
    users: int
    unseen: int
    daily_limit: int
    recent: list[FeedbackItemOut]


def _check(days: int, scope: str) -> None:
    if days not in PERIODS:
        raise HTTPException(status_code=422, detail={"message": "기간은 7·30·90일 중 하나입니다"})
    if scope not in FEEDBACK_SCOPES:
        raise HTTPException(status_code=422, detail={"message": "범위는 pilot(파일럿만) 또는 all(전체)입니다"})


@router.get("/metrics/feedback", response_model=FeedbackMetricOut)
def feedback_metric(
    days: int = Query(7),
    scope: str = Query("pilot"),
    session: Session = Depends(get_session),
    _: User = Depends(require_admin),
) -> FeedbackMetricOut:
    _check(days, scope)
    start, end = period_bounds(days)
    s = feedback_summary(session, scope=scope, start=start, end=end)
    return FeedbackMetricOut(days=days, **s)


@router.post("/metrics/feedback/{feedback_id}/seen", response_model=FeedbackItemOut)
def feedback_seen(
    feedback_id: uuid.UUID,
    session: Session = Depends(get_session),
    _: User = Depends(require_admin),
) -> FeedbackItemOut:
    row = mark_seen(session, feedback_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "의견이 없습니다"})
    session.commit()
    return FeedbackItemOut(id=row.id, kind=row.kind.value, body=row.body, path=row.path, browser=row.browser,  # type: ignore[arg-type]
                           cohort=row.cohort.value, status=row.status.value, created_at=row.created_at)  # type: ignore[arg-type]
