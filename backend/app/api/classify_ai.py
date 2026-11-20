"""확신 낮은 파일만 AI로 과목 찾기 API(11/20 6번 묶음, 계획 후보 23). 설명은 docs/classification.md 'AI 단계'.

GET  /api/classify-ai/status          켜져 있는지, 모델, 오늘 쓴 횟수(하루 상한은 AI 도구와 따로), 막힌 까닭, 보내는 글자 수,
                                      고를 과목 수(0이면 화면이 버튼 대신 '과목이 없어 쓸 수 없습니다'를 보인다)
POST /api/files/{file_id}/ai-suggest  본문 앞부분과 이번 학기 과목·주차 목록을 Claude에 보내 제안 하나(파일 자리는 바꾸지 않음).
                                      본문(선택) {"drop_date": "YYYY-MM-DD"}: 날짜 칸에 놓은 날짜. AI가 주차를 모르면 이 날짜로
                                      제안 주차를 채운다(AI에는 보내지 않음)
GET  /api/metrics/classify-ai         관리자만: 호출·비용, 제안을 받은 파일의 확정 결과(전후 수정률), 근거 확인 비율(합계만)

제안을 정하는 것은 기존 PATCH /api/files/{id}·POST /api/files/{id}/confirm이 한다(uploads.correct_file).
"""

from __future__ import annotations

import os
import uuid
from datetime import date, datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.ai_tools import demo_reserve_for
from app.api.deps import get_current_user
from app.api.metrics import PERIODS, require_admin
from app.config import settings
from app.db import get_session
from app.domain.models import File, User
from app.domain.services.classify_ai import (
    SEND_CHARS,
    ClassifyAiError,
    option_count,
    ai_classify_metric,
    blocked_reason,
    classify_quota,
    suggest,
)
from app.domain.services.service_metrics import period_bounds
from app.integrations.llm.base import LlmClient

router = APIRouter(tags=["classify-ai"])

DEFAULT_MODEL = "claude-haiku-5-5"


def get_classify_llm_client() -> LlmClient | None:
    """AI 도구와 같은 켜짐 조건(LLM_PROVIDER=anthropic + API 키), 모델만 CLASSIFY_LLM_MODEL. 시험은 가짜로 바꿔 끼운다.

    Claude Haiku 5.5는 서버 쪽 대체(fallbacks)가 없어 그 칸을 보내지 않는다. LLM_PROVIDER=fake는 내 PC 화면 시험용
    (늘 '모름', 과금 없음)이고 배포 서버에서는 무시한다.
    """
    provider = settings.LLM_PROVIDER.strip().lower()
    model = (settings.CLASSIFY_LLM_MODEL or "").strip() or DEFAULT_MODEL
    if provider == "fake" and not settings.is_production and not os.environ.get("VERCEL"):
        from app.integrations.llm.fake import ScriptedFakeLlmClient

        return ScriptedFakeLlmClient(model=model)
    if provider != "anthropic" or not settings.ANTHROPIC_API_KEY:
        return None
    from app.integrations.llm.anthropic_client import AnthropicLlmClient

    return AnthropicLlmClient(settings.ANTHROPIC_API_KEY, model, fallback=not model.startswith("claude-haiku-5"))


class StatusOut(BaseModel):
    enabled: bool
    model: str | None
    daily_limit: int
    used_today: int
    blocked_reason: str | None
    send_chars: int
    courses: int  # AI에 보일 과목 수(이번 학기 과목과 학기 없는 과목, 상한 30). 0이면 쓸 수 없다


@router.get("/classify-ai/status", response_model=StatusOut)
def classify_ai_status(session: Session = Depends(get_session), user: User = Depends(get_current_user),
                       client: LlmClient | None = Depends(get_classify_llm_client)) -> StatusOut:
    q = classify_quota(session, user, daily_limit=settings.CLASSIFY_AI_DAILY,
                       monthly_budget_usd=settings.AI_MONTHLY_BUDGET_USD, reserve_usd=demo_reserve_for(session, user))
    return StatusOut(enabled=client is not None, model=getattr(client, "model", None), daily_limit=q.daily_limit,
                     used_today=q.used_today, blocked_reason=None if client is None else blocked_reason(q),
                     send_chars=SEND_CHARS, courses=option_count(session, user))


class SuggestIn(BaseModel):
    drop_date: date | None = None  # 달력 날짜 칸에 놓은 날짜(올리기 응답의 suggestion.drop_date)


class SuggestOut(BaseModel):
    event_id: uuid.UUID
    course_id: uuid.UUID | None  # None = AI도 모름
    course_name: str | None
    week_no: int | None  # 제안 주차(AI가 모르고 날짜 칸으로 올린 파일이면 놓은 날짜의 주차)
    week_from_date: bool = False  # week_no를 놓은 날짜로 채웠는가
    evidence: str  # AI가 적은 근거 구절
    evidence_found: bool  # 그 구절이 보낸 본문에 실제로 있는가(없으면 화면에 '근거 없음')
    unknown: bool
    sent_chars: int  # 보낸 본문 글자 수
    model: str
    used_today: int
    daily_limit: int


@router.post("/files/{file_id}/ai-suggest", response_model=SuggestOut)
def ai_suggest(file_id: uuid.UUID, body: SuggestIn | None = None, session: Session = Depends(get_session),
               user: User = Depends(get_current_user),
               client: LlmClient | None = Depends(get_classify_llm_client)) -> SuggestOut:
    if client is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail={"message": "AI가 아직 연결되지 않았습니다(서버에 Claude API 키가 없음)"})
    file = session.get(File, file_id)
    if file is None or file.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "파일이 없습니다"})
    try:
        s = suggest(session, user, client, file, daily_limit=settings.CLASSIFY_AI_DAILY,
                    monthly_budget_usd=settings.AI_MONTHLY_BUDGET_USD, reserve_usd=demo_reserve_for(session, user),
                    drop_date=body.drop_date if body is not None else None)
    except ClassifyAiError as exc:
        session.rollback()
        raise HTTPException(status_code=exc.status, detail={"message": exc.message}) from None
    q = classify_quota(session, user, daily_limit=settings.CLASSIFY_AI_DAILY,
                       monthly_budget_usd=settings.AI_MONTHLY_BUDGET_USD)
    a = s.answer
    return SuggestOut(event_id=s.event.id, course_id=a.course_id, course_name=a.course_name, week_no=s.week_no,
                      week_from_date=s.week_from_date,
                      evidence=a.evidence, evidence_found=a.evidence_found, unknown=a.unknown, sent_chars=s.sent_chars,
                      model=s.model, used_today=q.used_today, daily_limit=q.daily_limit)


class MetricOut(BaseModel):
    days: int
    scope: Literal["pilot", "all"]
    start: datetime
    end: datetime
    calls: int
    failed_calls: int
    cost_usd: float
    unknown_cost_calls: int
    users: int
    files: int
    unknown: int
    decided: int
    accepted: int
    corrected: int
    rule_corrected: int
    correction_rate_of_decided: float | None  # 후: AI 제안 기준
    rule_correction_rate_of_decided: float | None  # 전: 같은 파일의 규칙 분류 제안 기준
    suggestions: int
    evidence_checked: int
    evidence_found: int
    evidence_rate: float | None


@router.get("/metrics/classify-ai", response_model=MetricOut)
def classify_ai_metric(days: int = Query(default=7), scope: Literal["pilot", "all"] = Query(default="pilot"),
                       session: Session = Depends(get_session), _: User = Depends(require_admin)) -> MetricOut:
    if days not in PERIODS:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"message": "기간은 7·30·90일 중 하나입니다"})
    start, end = period_bounds(days)
    m = ai_classify_metric(session, start, end, scope=scope)
    return MetricOut(
        days=days, scope=scope, start=start, end=end, calls=m.calls, failed_calls=m.failed_calls,
        cost_usd=round(m.cost_usd, 6), unknown_cost_calls=m.unknown_cost_calls, users=m.users, files=m.files,
        unknown=m.unknown, decided=m.decided, accepted=m.accepted, corrected=m.corrected, rule_corrected=m.rule_corrected,
        correction_rate_of_decided=m.correction_rate_of_decided,
        rule_correction_rate_of_decided=m.rule_correction_rate_of_decided, suggestions=m.suggestions,
        evidence_checked=m.evidence_checked, evidence_found=m.evidence_found, evidence_rate=m.evidence_rate,
    )
