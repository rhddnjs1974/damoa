"""M1 사람 확인 입력(11/20 6번 묶음): 팀원이 eClass 화면에서 직접 센 과목 수·과제 수를 자기 최근 동기화에 넣는다.

- GET    /api/sync/verification  넣을 수 있는지(팀원만)와 내 가장 최근의 끝난 동기화(성공·일부 실패), 이미 넣은 값
- PUT    /api/sync/verification  {run_id, course_count, assignment_count}. run_id는 화면이 보던 실행(그사이 새 동기화가
                                 끝났으면 409로 알려 다시 보게 한다)
- DELETE /api/sync/verification  넣은 값 지우기(가장 최근 실행)

팀원(users.cohort=team)만 넣는다. 파일럿 참가자는 eClass 연결 없이 쓰므로 이 칸이 보이지 않는다.
일치율은 관리자 지표 화면(GET /api/metrics/sync). 정의는 app/domain/services/sync_accuracy.py.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db import get_session
from app.domain.models import SyncRun, User, UserCohort
from app.domain.services.sync_accuracy import (
    MAX_VERIFIED,
    clear_verification,
    latest_finished_run,
    save_verification,
)

router = APIRouter(prefix="/sync", tags=["sync"])


class VerifyRunOut(BaseModel):
    id: uuid.UUID
    status: str
    sync_scope: str | None  # current_term(이번 학기) / all(전체 학기)
    current_term: str | None
    started_at: datetime
    finished_at: datetime | None
    course_count: int
    assignment_count: int
    detail_course_count: int | None  # 과제까지 받은 과목 수(이번 학기 동기화면 이번 학기 과목)
    verified_course_count: int | None
    verified_assignment_count: int | None
    verified_at: datetime | None


class VerificationOut(BaseModel):
    allowed: bool  # 팀원만 true
    run: VerifyRunOut | None


class VerificationIn(BaseModel):
    run_id: uuid.UUID
    course_count: int = Field(ge=0, le=MAX_VERIFIED)
    assignment_count: int = Field(ge=0, le=MAX_VERIFIED)


def _run_out(run: SyncRun) -> VerifyRunOut:
    details = run.details or {}
    return VerifyRunOut(
        id=run.id, status=str(run.status), sync_scope=details.get("scope"), current_term=details.get("current_term"),
        started_at=run.started_at, finished_at=run.finished_at, course_count=run.course_count or 0,
        assignment_count=run.assignment_count or 0, detail_course_count=details.get("detail_course_count"),
        verified_course_count=run.verified_course_count, verified_assignment_count=run.verified_assignment_count,
        verified_at=run.verified_at,
    )


def _team_only(user: User) -> None:
    if user.cohort != UserCohort.TEAM:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail={"message": "팀원만 넣을 수 있습니다"})


@router.get("/verification", response_model=VerificationOut)
def get_verification(session: Session = Depends(get_session), user: User = Depends(get_current_user)) -> VerificationOut:
    if user.cohort != UserCohort.TEAM:
        return VerificationOut(allowed=False, run=None)
    run = latest_finished_run(session, user.id)
    return VerificationOut(allowed=True, run=_run_out(run) if run else None)


@router.put("/verification", response_model=VerificationOut)
def put_verification(body: VerificationIn, session: Session = Depends(get_session),
                     user: User = Depends(get_current_user)) -> VerificationOut:
    _team_only(user)
    run = latest_finished_run(session, user.id)
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail={"message": "끝난 동기화가 없습니다. 먼저 동기화를 해 주세요"})
    if run.id != body.run_id:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail={"message": "그사이 새 동기화가 끝났습니다. 새 결과를 보고 다시 세어 넣어 주세요"})
    save_verification(run, body.course_count, body.assignment_count)
    session.commit()
    return VerificationOut(allowed=True, run=_run_out(run))


@router.delete("/verification", status_code=status.HTTP_204_NO_CONTENT)
def delete_verification(session: Session = Depends(get_session), user: User = Depends(get_current_user)) -> Response:
    _team_only(user)
    run = latest_finished_run(session, user.id)
    if run is not None:
        clear_verification(run)
        session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
