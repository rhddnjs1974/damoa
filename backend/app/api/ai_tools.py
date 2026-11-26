"""AI 학습 도구 API(C안, 11/16). 설명은 docs/ai-tools.md.

GET  /api/ai/status                 켜져 있는지, 오늘 쓴 횟수, 이번 달 비용(서비스 전체)
GET  /api/ai/sources                과목·주차 범위의 넣을 자료 목록(본문 글자 수)
POST /api/ai/generate               도구 실행 → 산출물 저장(AI 호출 1회, ai_usage_logs에 기록)
GET  /api/artifacts                 내 산출물(과목별로 거를 수 있음)
GET/PATCH/DELETE /api/artifacts/{id}
POST /api/artifacts/{id}/attempts   퀴즈·문제를 푼 결과(규칙 채점, AI 호출 없음)
POST /api/artifacts/{id}/flags      항목 하나에 '틀림' 표시를 하거나 지움(11/19, 정확도 검증 2층)

11/26: AI_TOOLS_ENABLED가 꺼져 있으면(기본) 이 파일의 모든 주소가 404다(deps.require_ai_tools). 만든 산출물은 지우지 않는다.
"""

from __future__ import annotations

import os
import uuid
from datetime import datetime
from typing import Any, Literal

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_ai_tools
from app.config import settings
from app.db import get_session
from app.domain.models import Artifact, Course, QuizAttempt, QuizMethod, Term, User, utcnow
from app.domain.services.ai_quality import (
    DELETED_EVENT,
    align,
    edit_stats,
    item_keys,
    legacy_edited,
    original_data,
    quality_summary,
)
from app.domain.services.ai_tools import (
    MAX_INPUT_CHARS,
    TOOLS,
    AiToolError,
    clean_flow,
    generate,
    list_sources,
    typical_seconds,
    mind_problems,
    quota_state,
)
from app.domain.services.metrics import log_event
from app.domain.services.reuse import REUSE_QUIZ
from app.domain.services.timeline import term_label
from app.integrations.llm.base import LlmClient

# 꺼져 있으면 로그인 확인보다 먼저 404(11/26)
router = APIRouter(tags=["ai-tools"], dependencies=[Depends(require_ai_tools)])

DEFAULT_MODEL = "claude-opus-5-5"


def get_llm_client() -> LlmClient | None:
    """배포 설정에 Claude API 키가 있고 LLM_PROVIDER=anthropic일 때만. 시험은 가짜로 바꿔 끼운다.

    LLM_PROVIDER=fake는 내 PC 화면 시험용(고정 예시 결과, 과금 없음). 배포 서버(VERCEL)에서는 무시한다.
    """
    provider = settings.LLM_PROVIDER.strip().lower()
    if provider == "fake" and not settings.is_production and not os.environ.get("VERCEL"):
        from app.integrations.llm.fake import ScriptedFakeLlmClient

        return ScriptedFakeLlmClient()
    if provider != "anthropic" or not settings.ANTHROPIC_API_KEY:
        return None
    from app.integrations.llm.anthropic_client import AnthropicLlmClient

    return AnthropicLlmClient(settings.ANTHROPIC_API_KEY, settings.LLM_MODEL or DEFAULT_MODEL)


def demo_reserve_for(session: Session, user: User) -> float:
    """이 사용자가 쓸 수 없는 시연 몫(USD, 11/19 결정 11). 관리자(ADMIN_EMAILS)와 시연 계정은 예산 끝까지 쓰므로 0,
    다른 사용자는 AI_DEMO_RESERVE_USD. 시연 계정은 사용자 구분(users.cohort=demo)으로 알아본다(11/20 6번 묶음).
    구분은 시연 합성 데이터 스크립트(scripts/seed_demo.py)와 마이그레이션만 demo로 두고, 가입으로는 정할 수 없다.
    가입에서 시연 표시 이름을 거절하는 것(domain/services/auth.py)은 화면에서 헷갈리지 않게 그대로 둔다."""
    from app.api.auth import is_admin
    from app.api.metrics import is_demo_user

    if is_admin(user) or is_demo_user(user):
        return 0.0
    return max(0.0, float(settings.AI_DEMO_RESERVE_USD))


def _quota(session: Session, user: User):  # noqa: ANN202
    return quota_state(session, user, daily_limit=settings.AI_DAILY_CALLS, monthly_budget_usd=settings.AI_MONTHLY_BUDGET_USD,
                       reserve_usd=demo_reserve_for(session, user))


class StatusOut(BaseModel):
    enabled: bool
    model: str | None
    daily_limit: int
    used_today: int
    monthly_budget_usd: float
    spent_month_usd: float
    # 이 사용자가 멈추는 서비스 전체 비용(예산 - 시연 몫). 관리자·시연 계정은 monthly_budget_usd와 같다(11/19 결정 11)
    budget_for_user_usd: float
    demo_reserve_usd: float  # 이 사용자에게 적용한 시연 몫(관리자·시연 계정은 0)
    blocked_reason: str | None
    max_input_chars: int
    typical_seconds: dict[str, int]  # 도구별 보통 걸리는 시간(서비스 전체 성공 호출의 중앙값, 기록 없으면 빠짐)


@router.get("/ai/status", response_model=StatusOut)
def ai_status(session: Session = Depends(get_session), user: User = Depends(get_current_user),
              client: LlmClient | None = Depends(get_llm_client)) -> StatusOut:
    q = _quota(session, user)
    return StatusOut(
        enabled=client is not None, model=getattr(client, "model", None), daily_limit=q.daily_limit, used_today=q.used_today,
        monthly_budget_usd=q.monthly_budget_usd, spent_month_usd=round(q.spent_month_usd, 4),
        budget_for_user_usd=q.budget_for_user_usd, demo_reserve_usd=q.reserve_usd,
        blocked_reason=None if client is None else q.blocked_reason, max_input_chars=MAX_INPUT_CHARS,
        typical_seconds=typical_seconds(session),
    )


def _own_course(session: Session, user: User, course_id: uuid.UUID) -> Course:
    course = session.get(Course, course_id)
    if course is None or course.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "과목이 없습니다"})
    return course


class SourceOut(BaseModel):
    key: str
    kind: str
    title: str
    week_no: int | None
    chars: int
    detail: str


@router.get("/ai/sources", response_model=list[SourceOut])
def ai_sources(course_id: uuid.UUID, week_from: int | None = None, week_to: int | None = None,
               session: Session = Depends(get_session), user: User = Depends(get_current_user)) -> list[SourceOut]:
    course = _own_course(session, user, course_id)
    return [SourceOut(key=s.key, kind=s.kind, title=s.title, week_no=s.week_no, chars=s.chars, detail=s.detail)
            for s in list_sources(session, user, course, week_from, week_to)]


class GenerateIn(BaseModel):
    tool: Literal["vocab", "flowchart", "mindmap", "summary", "quiz", "compare"]
    course_id: uuid.UUID
    week_from: int | None = Field(default=None, ge=1, le=20)
    week_to: int | None = Field(default=None, ge=1, le=20)
    source_keys: list[str] = Field(default_factory=list, max_length=60)
    note_keys: list[str] = Field(default_factory=list, max_length=60)  # 교차분석의 '내 필기'
    count: int | None = Field(default=None, ge=1, le=40)


class ArtifactOut(BaseModel):
    id: uuid.UUID
    kind: str
    tool: str | None
    title: str
    course_id: uuid.UUID | None
    course_name: str | None
    term_label: str | None
    week_no: int | None
    content: dict[str, Any]
    created_at: datetime
    updated_at: datetime
    attempts: list[dict[str, Any]] = []
    # 정확도 검증(11/19): origin = 지금 항목 키 → 그대로 남은 처음 항목 키(고친 적이 없으면 None, 키가 같음.
    # 11/19 이전에 고친 산출물은 AI가 만든 항목을 몰라 빈 사전), edit = 처음 결과와 비교한 수정 정도
    # (ai_quality.edit_stats). 근거 확인·틀림 표시는 처음 항목 키 기준
    review: dict[str, Any] = {}


def _review(a: Artifact) -> dict[str, Any]:
    content = a.content or {}
    tool = content.get("tool")
    if tool not in TOOLS:
        return {}
    origin = None
    if isinstance(content.get("original"), dict):
        origin = align(tool, original_data(content), content.get("data")).origin
    elif legacy_edited(content):
        origin = {}  # 처음 결과가 없어 지금 항목 중 어느 것이 AI 결과인지 모른다(근거·틀림 버튼을 숨김)
    return {"origin": origin, "edit": edit_stats(tool, content)}


def _artifact_out(session: Session, a: Artifact, *, with_attempts: bool = False) -> ArtifactOut:
    course = session.get(Course, a.course_id) if a.course_id else None
    term = session.get(Term, course.term_id) if course is not None and course.term_id else None
    attempts: list[dict[str, Any]] = []
    if with_attempts:
        rows = session.scalars(sa.select(QuizAttempt).where(QuizAttempt.artifact_id == a.id)
                               .order_by(QuizAttempt.started_at.desc()).limit(10)).all()
        attempts = [{"total": r.total, "correct": r.correct, "at": r.started_at.isoformat()} for r in rows]
    return ArtifactOut(
        id=a.id, kind=str(a.kind), tool=(a.content or {}).get("tool"), title=a.title, course_id=a.course_id,
        course_name=course.name if course else None, term_label=term_label(term) if course else None,
        week_no=a.week_no, content=a.content or {}, created_at=a.created_at, updated_at=a.updated_at, attempts=attempts,
        review=_review(a),
    )


@router.post("/ai/generate", response_model=ArtifactOut, status_code=status.HTTP_201_CREATED)
def ai_generate(body: GenerateIn, session: Session = Depends(get_session), user: User = Depends(get_current_user),
                client: LlmClient | None = Depends(get_llm_client)) -> ArtifactOut:
    if client is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail={"message": "AI가 아직 연결되지 않았습니다(서버에 Claude API 키가 없음)"})
    if body.week_from and body.week_to and body.week_from > body.week_to:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"message": "주차 범위가 거꾸로입니다"})
    course = _own_course(session, user, body.course_id)
    try:
        result = generate(
            session, user, client, tool_key=body.tool, course=course, week_from=body.week_from, week_to=body.week_to,
            source_keys=body.source_keys, note_keys=body.note_keys, count=body.count,
            daily_limit=settings.AI_DAILY_CALLS, monthly_budget_usd=settings.AI_MONTHLY_BUDGET_USD,
            reserve_usd=demo_reserve_for(session, user),
        )
    except AiToolError as exc:
        session.rollback()
        raise HTTPException(status_code=exc.status, detail={"message": exc.message}) from None
    log_event(session, "artifact.created", user_id=user.id, props={"tool": body.tool, "sources": len(body.source_keys) + len(body.note_keys)})
    session.commit()
    return _artifact_out(session, result.artifact)


@router.get("/artifacts", response_model=list[ArtifactOut])
def list_artifacts(course_id: uuid.UUID | None = None, session: Session = Depends(get_session),
                   user: User = Depends(get_current_user)) -> list[ArtifactOut]:
    q = sa.select(Artifact).where(Artifact.user_id == user.id)
    if course_id is not None:
        q = q.where(Artifact.course_id == course_id)
    rows = session.scalars(q.order_by(Artifact.created_at.desc()).limit(200)).all()
    return [_artifact_out(session, a) for a in rows]


def _own_artifact(session: Session, user: User, artifact_id: uuid.UUID) -> Artifact:
    a = session.get(Artifact, artifact_id)
    if a is None or a.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "산출물이 없습니다"})
    return a


@router.get("/artifacts/{artifact_id}", response_model=ArtifactOut)
def get_artifact(artifact_id: uuid.UUID, session: Session = Depends(get_session),
                 user: User = Depends(get_current_user)) -> ArtifactOut:
    return _artifact_out(session, _own_artifact(session, user, artifact_id), with_attempts=True)


class ArtifactPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    data: dict[str, Any] | None = None  # 사용자가 고친 결과(도구의 결과 꼴과 같아야 함)


def _normalized(tool: Any, data: Any) -> dict[str, Any] | None:
    """저장된 data를 PATCH와 같은 방식으로 정리한 것(같은 내용인지 견줄 때). 형식이 맞지 않으면 None."""
    if not isinstance(data, dict):
        return None
    try:
        out = tool.out.model_validate(data).model_dump()
    except ValidationError:
        return None
    if tool.key == "flowchart":
        out["steps"] = clean_flow(out["steps"])
    return out


@router.patch("/artifacts/{artifact_id}", response_model=ArtifactOut)
def patch_artifact(artifact_id: uuid.UUID, body: ArtifactPatch, session: Session = Depends(get_session),
                   user: User = Depends(get_current_user)) -> ArtifactOut:
    a = _own_artifact(session, user, artifact_id)
    content = dict(a.content or {})
    if body.title is not None:
        if not body.title.strip():
            raise HTTPException(status_code=400, detail={"message": "제목을 적어 주세요"})
        a.title = body.title.strip()
    if body.data is not None:
        tool = TOOLS.get(content.get("tool") or "")
        if tool is None:
            raise HTTPException(status_code=400, detail={"message": "고칠 수 없는 산출물입니다"})
        try:
            data = tool.out.model_validate(body.data).model_dump()
        except ValidationError:
            raise HTTPException(status_code=400, detail={"message": "고친 내용의 형식이 맞지 않습니다"}) from None
        if tool.key == "mindmap" and (problems := mind_problems(data["nodes"])):
            raise HTTPException(status_code=400, detail={"message": "마인드맵을 저장할 수 없습니다: " + ", ".join(problems)})
        if tool.key == "flowchart":
            data["steps"] = clean_flow(data["steps"])
        if data != _normalized(tool, content.get("data")):
            # 내용이 같은 저장(체크를 그대로 두고 저장 등)은 고친 것으로 치지 않는다(edited·original 그대로)
            if "original" not in content and not content.get("edited") and isinstance(content.get("data"), dict):
                # 처음 고쳐 저장할 때 AI가 만든 결과를 한 번만 보관(정확도 검증 2층: 항목별로 바뀐·지운 비율).
                # 11/19 이전에 이미 고친 산출물(edited, original 없음)은 지금 data가 사용자 판이라 보관하지 않는다
                content["original"] = {"data": content["data"], "saved_at": utcnow().isoformat()}
            content["data"] = data
            content["edited"] = True
            a.content = content
    session.commit()
    return _artifact_out(session, a, with_attempts=True)


@router.delete("/artifacts/{artifact_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_artifact(artifact_id: uuid.UUID, session: Session = Depends(get_session),
                    user: User = Depends(get_current_user)) -> Response:
    a = _own_artifact(session, user, artifact_id)
    # 지운 산출물도 품질 집계에 남게 품질 요약만 남긴다(사람 칸·제목·내용 없음, 만든 시각은 시 단위). ai_quality 참고
    summary = quality_summary(a.content, a.created_at)
    if summary is not None:
        # 지표 범위(11/20 6번 묶음)로 거를 수 있게 사람 번호 대신 구분(team·pilot 등)만 함께 남긴다
        log_event(session, DELETED_EVENT, user_id=None, props={**summary, "cohort": str(user.cohort)})
    session.delete(a)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


class FlagIn(BaseModel):
    key: str = Field(min_length=1, max_length=40)  # 처음 결과 기준 항목 키(예: cards.3, nodes.12)
    wrong: bool = True  # False면 표시를 지운다


@router.post("/artifacts/{artifact_id}/flags", response_model=ArtifactOut)
def flag_item(artifact_id: uuid.UUID, body: FlagIn, session: Session = Depends(get_session),
              user: User = Depends(get_current_user)) -> ArtifactOut:
    """AI가 만든 항목 하나에 '틀림' 표시(정확도 검증 2층). 내용은 바꾸지 않고 고친 표시(edited)도 남기지 않는다.

    이미 있는 표시를 지우는 것(wrong=False)은 늘 된다(고치거나 뺀 항목에 남은 표시도 화면에서 지울 수 있게).
    11/19 이전에 고친 산출물은 AI가 만든 항목을 몰라 새 표시를 받지 않는다.
    """
    a = _own_artifact(session, user, artifact_id)
    content = dict(a.content or {})
    tool = content.get("tool")
    flags = dict(content.get("flags") or {})
    clearing = not body.wrong and body.key in flags
    if not clearing and (tool not in TOOLS or legacy_edited(content)
                         or body.key not in item_keys(tool, original_data(content))):
        raise HTTPException(status_code=400, detail={"message": "표시할 항목이 없습니다"})
    if body.wrong:
        flags.setdefault(body.key, utcnow().isoformat())
    else:
        flags.pop(body.key, None)
    content["flags"] = flags
    a.content = content
    session.commit()
    return _artifact_out(session, a, with_attempts=True)


class AttemptIn(BaseModel):
    total: int = Field(ge=1, le=200)
    correct: int = Field(ge=0, le=200)
    details: list[dict[str, Any]] = Field(default_factory=list, max_length=200)


@router.post("/artifacts/{artifact_id}/attempts", status_code=status.HTTP_204_NO_CONTENT)
def record_attempt(artifact_id: uuid.UUID, body: AttemptIn, session: Session = Depends(get_session),
                   user: User = Depends(get_current_user)) -> Response:
    """풀이 결과(화면이 규칙으로 채점, 이때 AI를 부르지 않음)."""
    a = _own_artifact(session, user, artifact_id)
    if body.correct > body.total:
        raise HTTPException(status_code=400, detail={"message": "맞힌 수가 문제 수보다 많습니다"})
    now = utcnow()
    # 문제를 AI가 만든 산출물(빈칸·예상문제)은 method=ai(비용은 만들 때 기록), 단어장 카드로 낸 퀴즈는 rule
    method = QuizMethod.AI if str(a.kind) == "QUIZ" else QuizMethod.RULE
    before = session.scalar(sa.select(sa.func.count()).select_from(QuizAttempt).where(
        QuizAttempt.artifact_id == a.id, QuizAttempt.user_id == user.id)) or 0
    session.add(QuizAttempt(artifact_id=a.id, user_id=user.id, method=method, total=body.total,
                            correct=body.correct, started_at=now, finished_at=now, details=body.details))
    if before >= 1:
        # 같은 결과물을 두 번째 이상 풀면 재사용(11/16 결정). 결과물을 지워도 지표가 남게 따로 한 줄
        content = a.content if isinstance(a.content, dict) else {}
        log_event(session, REUSE_QUIZ, user_id=user.id,
                  props={"tool": content.get("tool"), "nth": before + 1, "ref_id": str(a.id)})
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
