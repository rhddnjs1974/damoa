"""사람 검증 API(11/20 6번 묶음, 결정 9). 팀원(users.cohort = team)만 쓴다. 정의는 docs/verification.md.

- GET  /api/verification/access                         {"allowed": 팀원인지}(메뉴를 보일지. 로그인한 누구나)
- GET  /api/verification/similar/batch?size=20          유사 파일 정답 쌍 한 묶음(시스템이 찾은 쌍과 아닌 쌍을 섞음, 어느 쪽인지 숨김)
- POST /api/verification/similar/labels                 {"file_a_id", "file_b_id", "label": same|version|different}
- GET  /api/verification/ai/artifacts                   채점할 수 있는 내 AI 산출물
- GET  /api/verification/ai/artifacts/{id}              항목마다 글·자료 발췌·내 채점
- POST /api/verification/ai/grades                      {"artifact_id", "key", "grade": correct|partial|wrong}
- GET  /api/metrics/verification                        관리자 지표(수와 비율만, 사람별 목록 없음)

다른 사람의 파일·산출물은 받지 않는다(404). 팀원이 아닌 사용자는 403.
11/26: AI 학습 도구가 꺼져 있으면(AI_TOOLS_ENABLED, 기본) AI 채점 주소 셋은 404다. 지표(/api/metrics/verification)는 그대로.
"""

from __future__ import annotations

import random
import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_ai_tools
from app.api.metrics import require_admin
from app.db import get_session
from app.domain.models import ItemGrade, PairLabel, User, UserCohort
from app.domain.services.verification import (
    DEFAULT_BATCH,
    MAX_BATCH,
    VerificationError,
    gradable_artifacts,
    grading_view,
    label_progress,
    pair_cards,
    sample_pairs,
    save_grade,
    save_label,
    verification_metrics,
)

router = APIRouter(tags=["verification"])


def is_team(user: User) -> bool:
    return user.cohort == UserCohort.TEAM


def require_team(user: User = Depends(get_current_user)) -> User:
    if not is_team(user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail={"message": "팀원만 쓸 수 있습니다"})
    return user


def _fail(exc: VerificationError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail={"message": exc.message})


# 시험에서 뽑기를 고정하려고 바꿔 끼우는 난수(평소에는 매번 새로)
def get_rng() -> random.Random:
    return random.Random()


@router.get("/verification/access")
def access(user: User = Depends(get_current_user)) -> dict[str, bool]:
    return {"allowed": is_team(user)}


@router.get("/verification/similar/batch")
def similar_batch(
    size: int = Query(DEFAULT_BATCH, ge=1, le=MAX_BATCH),
    session: Session = Depends(get_session),
    user: User = Depends(require_team),
    rng: random.Random = Depends(get_rng),
) -> dict[str, Any]:
    keys = sample_pairs(session, user.id, size, rng)
    return {"pairs": pair_cards(session, keys), "progress": label_progress(session, user.id)}


class LabelIn(BaseModel):
    file_a_id: uuid.UUID
    file_b_id: uuid.UUID
    label: Literal["same", "version", "different"]


@router.post("/verification/similar/labels")
def similar_label(
    body: LabelIn, session: Session = Depends(get_session), user: User = Depends(require_team)
) -> dict[str, Any]:
    try:
        save_label(session, user.id, body.file_a_id, body.file_b_id, PairLabel(body.label))
    except VerificationError as exc:
        session.rollback()
        raise _fail(exc) from None
    session.commit()
    return {"saved": True, "progress": label_progress(session, user.id)}


@router.get("/verification/ai/artifacts", dependencies=[Depends(require_ai_tools)])
def ai_artifacts(session: Session = Depends(get_session), user: User = Depends(require_team)) -> dict[str, Any]:
    return {"artifacts": gradable_artifacts(session, user.id)}


@router.get("/verification/ai/artifacts/{artifact_id}", dependencies=[Depends(require_ai_tools)])
def ai_artifact(
    artifact_id: uuid.UUID, session: Session = Depends(get_session), user: User = Depends(require_team)
) -> dict[str, Any]:
    try:
        return grading_view(session, user.id, artifact_id)
    except VerificationError as exc:
        raise _fail(exc) from None


class GradeIn(BaseModel):
    artifact_id: uuid.UUID
    key: str = Field(min_length=1, max_length=64)
    grade: Literal["correct", "partial", "wrong"]


@router.post("/verification/ai/grades", dependencies=[Depends(require_ai_tools)])
def ai_grade(body: GradeIn, session: Session = Depends(get_session), user: User = Depends(require_team)) -> dict[str, bool]:
    try:
        save_grade(session, user.id, body.artifact_id, body.key, ItemGrade(body.grade))
    except VerificationError as exc:
        session.rollback()
        raise _fail(exc) from None
    session.commit()
    return {"saved": True}


@router.get("/metrics/verification")
def verification_metric(session: Session = Depends(get_session), _: User = Depends(require_admin)) -> dict[str, Any]:
    """사람 검증 집계(관리자만). 기간·범위 없이 지금까지 표시·채점한 것 전부(표시·채점은 팀원만 하므로 '파일럿만' 범위와
    상관없다). 형식은 domain/services/verification.py의 similar_label_metrics·ai_grade_metrics."""
    return verification_metrics(session)
