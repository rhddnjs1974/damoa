"""파일럿 탐색 실험 API(11/20 6번 묶음, 후보 4). 로직은 app/domain/services/search_tasks.py, search_experiment.py.

참가자(로그인한 누구나, eClass 연결 없어도 됨)
- GET  /api/search-tasks                    지금 묶음의 과제(힌트·남은 시간). 끝난 과제만 정답 파일 이름을 보인다
- POST /api/search-tasks                    새 묶음(3개)을 받고 첫 과제를 시작
- POST /api/search-tasks/{id}/start         묶음의 다음 과제 시작
- POST /api/search-tasks/{id}/give-up       '못 찾겠어요'
- POST /api/search-tasks/stop               그만하기(진행 중은 포기, 시작 안 한 것은 취소)
성공(그 파일을 엶)은 파일 열기·미리 보기·검색 결과 클릭이 기록한다(note_file_opened).

관리자(지표 화면, 집계와 개수만)
- GET    /api/metrics/search-experiments?days=7|30|90&scope=pilot|all   평소 검색·m3-task·m3-gdrive 나란히
- POST   /api/metrics/search-experiments/gdrive                         관찰자가 잰 구글 드라이브 값 넣기(이름 없음)
- GET    /api/metrics/search-experiments/gdrive                         넣은 묶음(시각, 과제 수, 성공 수)
- DELETE /api/metrics/search-experiments/gdrive/{batch}                 잘못 넣은 묶음 지우기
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
from app.domain.models import Course, File, SearchTask, SearchTaskStatus, User, utcnow
from app.domain.services import search_tasks as svc
from app.domain.services.search_experiment import EXPERIMENT_SCOPES, ExperimentGroup, experiment_summary

router = APIRouter(tags=["search-tasks"])

_ENDED = (SearchTaskStatus.FOUND, SearchTaskStatus.GAVE_UP, SearchTaskStatus.TIMEOUT)


class TaskOut(BaseModel):
    id: uuid.UUID
    position: int
    status: Literal["waiting", "active", "found", "gave_up", "timeout", "cancelled"]
    hint: str
    course_name: str | None
    week_no: int | None
    started_at: datetime | None
    deadline_at: datetime | None
    ended_at: datetime | None
    elapsed_ms: int | None
    answer_name: str | None  # 끝난 과제만(진행 중에는 정답을 보이지 않는다)


class TasksOut(BaseModel):
    tasks: list[TaskOut]
    can_start: bool  # 새 묶음을 받을 수 있는가(끝나지 않은 과제가 없음)
    eligible_files: int  # 과제로 쓸 수 있는 내 파일 수
    tasks_per_batch: int
    limit_seconds: int
    server_now: datetime  # 화면 시계를 서버 시각에 맞추려고


def _task_out(session: Session, task: SearchTask) -> TaskOut:
    course = session.get(Course, task.course_id) if task.course_id else None
    answer = None
    if task.status in _ENDED and task.file_id is not None:
        file = session.get(File, task.file_id)
        answer = file.filename if file is not None else None
    elapsed = None
    if task.started_at is not None and task.ended_at is not None:
        elapsed = max(0, round((task.ended_at - task.started_at).total_seconds() * 1000))
    # 시작하지 않은 과제는 힌트를 보이지 않는다(미리 읽고 시작하면 걸린 시간이 짧게 잡힌다)
    hidden = task.status in (SearchTaskStatus.WAITING, SearchTaskStatus.CANCELLED)
    return TaskOut(
        id=task.id, position=task.position, status=task.status.value,  # type: ignore[arg-type]
        hint="" if hidden else task.hint,
        course_name=None if hidden or course is None else course.name, week_no=None if hidden else task.week_no,
        started_at=task.started_at,
        deadline_at=task.deadline_at, ended_at=task.ended_at, elapsed_ms=elapsed, answer_name=answer,
    )


def _state(session: Session, user: User) -> TasksOut:
    now = utcnow()
    tasks = svc.user_tasks(session, user.id, now)
    session.commit()  # 마감이 지난 과제 정리
    return TasksOut(
        tasks=[_task_out(session, t) for t in tasks],
        can_start=not any(t.status in (SearchTaskStatus.WAITING, SearchTaskStatus.ACTIVE) for t in tasks),
        eligible_files=svc.eligible_file_count(session, user.id),
        tasks_per_batch=svc.TASKS_PER_BATCH,
        limit_seconds=int(svc.TASK_LIMIT.total_seconds()),
        server_now=now,
    )


def _conflict(exc: svc.SearchTaskError) -> HTTPException:
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail={"message": str(exc)})


def _not_found() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "과제를 찾을 수 없습니다"})


@router.get("/search-tasks", response_model=TasksOut)
def get_tasks(session: Session = Depends(get_session), user: User = Depends(get_current_user)) -> TasksOut:
    return _state(session, user)


@router.post("/search-tasks", response_model=TasksOut, status_code=status.HTTP_201_CREATED)
def new_batch(session: Session = Depends(get_session), user: User = Depends(get_current_user)) -> TasksOut:
    try:
        svc.start_batch(session, user)
    except svc.SearchTaskError as exc:
        session.rollback()
        raise _conflict(exc) from None
    session.commit()
    return _state(session, user)


@router.post("/search-tasks/stop", response_model=TasksOut)
def stop(session: Session = Depends(get_session), user: User = Depends(get_current_user)) -> TasksOut:
    svc.stop_all(session, user)
    session.commit()
    return _state(session, user)


@router.post("/search-tasks/{task_id}/start", response_model=TasksOut)
def start_task(task_id: uuid.UUID, session: Session = Depends(get_session), user: User = Depends(get_current_user)) -> TasksOut:
    try:
        task = svc.start_next(session, user, task_id)
    except svc.SearchTaskError as exc:
        session.commit()  # 마감 정리는 남긴다
        raise _conflict(exc) from None
    if task is None:
        raise _not_found()
    session.commit()
    return _state(session, user)


@router.post("/search-tasks/{task_id}/give-up", response_model=TasksOut)
def give_up(task_id: uuid.UUID, session: Session = Depends(get_session), user: User = Depends(get_current_user)) -> TasksOut:
    try:
        task = svc.give_up(session, user, task_id)
    except svc.SearchTaskError as exc:
        session.commit()
        raise _conflict(exc) from None
    if task is None:
        raise _not_found()
    session.commit()
    return _state(session, user)


# ---------------------------------------------------------------------------
# 관리자: M3 실험 비교와 구글 드라이브 관찰값
# ---------------------------------------------------------------------------


class ExperimentGroupOut(BaseModel):
    group: Literal["usual", "m3-task", "m3-gdrive"]
    tasks: int
    successes: int
    success_rate: float | None
    timed: int
    median_ms: float | None
    mean_ms: float | None
    success_median_ms: float | None
    success_mean_ms: float | None
    people: int | None
    entries: int | None
    in_progress: int
    outcomes: dict[str, int]


class ExperimentOut(BaseModel):
    days: int
    scope: Literal["pilot", "all"]
    start: datetime
    end: datetime
    groups: list[ExperimentGroupOut]


def _group_out(g: ExperimentGroup) -> ExperimentGroupOut:
    return ExperimentGroupOut(
        group=g.group, tasks=g.tasks, successes=g.successes, success_rate=g.success_rate,  # type: ignore[arg-type]
        timed=g.timed, median_ms=g.median_ms, mean_ms=g.mean_ms, success_median_ms=g.success_median_ms,
        success_mean_ms=g.success_mean_ms, people=g.people, entries=g.entries, in_progress=g.in_progress,
        outcomes=g.outcomes,
    )


@router.get("/metrics/search-experiments", response_model=ExperimentOut)
def experiment_metric(
    days: int = Query(7),
    scope: str = Query("pilot"),
    session: Session = Depends(get_session),
    _: User = Depends(require_admin),
) -> ExperimentOut:
    if days not in PERIODS:
        raise HTTPException(status_code=422, detail={"message": "기간은 7·30·90일 중 하나입니다"})
    if scope not in EXPERIMENT_SCOPES:
        raise HTTPException(status_code=422, detail={"message": "범위는 pilot 또는 all입니다"})
    s = experiment_summary(session, days, scope)
    session.commit()  # 마감이 지난 과제 정리
    return ExperimentOut(days=s.days, scope=s.scope, start=s.start, end=s.end,  # type: ignore[arg-type]
                         groups=[_group_out(g) for g in s.groups])


class GdriveTaskIn(BaseModel):
    success: bool
    seconds: float = Field(gt=0, le=svc.GDRIVE_MAX_SECONDS)


class GdriveIn(BaseModel):
    cohort: Literal["pilot", "team"] = "pilot"
    tasks: list[GdriveTaskIn] = Field(min_length=1, max_length=svc.GDRIVE_MAX_TASKS)


class GdriveBatchOut(BaseModel):
    batch: str
    entered_at: datetime
    cohort: str
    tasks: int
    successes: int


@router.post("/metrics/search-experiments/gdrive", response_model=GdriveBatchOut, status_code=status.HTTP_201_CREATED)
def add_gdrive(body: GdriveIn, session: Session = Depends(get_session), admin: User = Depends(require_admin)) -> GdriveBatchOut:
    now = utcnow()
    batch = svc.add_gdrive(session, admin, body.cohort, [svc.GdriveTask(t.success, t.seconds) for t in body.tasks], now)
    session.commit()
    return GdriveBatchOut(batch=str(batch), entered_at=now, cohort=body.cohort, tasks=len(body.tasks),
                          successes=sum(1 for t in body.tasks if t.success))


@router.get("/metrics/search-experiments/gdrive", response_model=list[GdriveBatchOut])
def list_gdrive(session: Session = Depends(get_session), _: User = Depends(require_admin)) -> list[GdriveBatchOut]:
    return [GdriveBatchOut(batch=b.batch, entered_at=b.entered_at, cohort=b.cohort, tasks=b.tasks, successes=b.successes)
            for b in svc.gdrive_batches(session)]


@router.delete("/metrics/search-experiments/gdrive/{batch}", status_code=status.HTTP_204_NO_CONTENT)
def delete_gdrive(batch: str, session: Session = Depends(get_session), _: User = Depends(require_admin)) -> None:
    if not svc.delete_gdrive(session, batch[:64]):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "입력 묶음을 찾을 수 없습니다"})
    session.commit()
