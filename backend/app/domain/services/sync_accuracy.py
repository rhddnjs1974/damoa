"""M1 동기화 정확도(11/20 6번 묶음). 정의는 docs/data-model.md 6절 M1, 화면 설명은 docs/metrics.md 'M1'.

- 실행 통계: 기간 안에 시작한 동기화 실행(sync_runs)의 상태별 수, 끝난 실행(성공·일부 실패)의 소요 시간 중앙값·평균,
  실행당 과목 수·과제 수 평균. 동기화 범위(이번 학기·전체 학기)마다 따로 낸다(과제 수가 범위에 따라 크게 달라서).
- 일치율: 팀원이 eClass 화면에서 직접 센 과목 수·과제 수(verified_*)를 넣은 실행만. 기간과 상관없이 넣은 실행 전체.
  (가) 개수 일치율 = min(동기화 개수, 사람이 센 개수) / max(...)를 과목·과제 각각(둘 다 0이면 1). 실행마다 내서 평균.
  (나) 과목별 일치율 = verified_details에 있는 과목 중 details의 과제 수가 정확히 같은 과목의 비율(과제 수가 null인 과목은 뺌).
  지금 화면은 (가)의 두 숫자만 받는다. (나)는 과목별로 센 값이 들어온 실행이 있을 때만 나온다.

사람별 목록은 내보내지 않는다(실행 수와 사람 수만). 범위(scope)는 metric_scope와 같다.
"""

from __future__ import annotations

import statistics
import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.domain.models import SyncRun, SyncStatus, utcnow
from app.domain.services.metric_scope import in_scope

FINISHED = (SyncStatus.SUCCEEDED, SyncStatus.PARTIAL)  # 결과가 남은 실행(소요 시간·개수·사람 확인 대상)
MAX_VERIFIED = 5000  # 사람이 넣는 개수 상한(정한 값. 잘못 친 숫자를 막는 정도)
VERIFICATION_NOTE = "팀원이 설정 화면에서 eClass를 보고 직접 셈"


def count_agreement(system: int, verified: int) -> float:
    """(가) 개수 일치율. 둘 다 0이면 같다고 본다."""
    high = max(system, verified)
    return 1.0 if high == 0 else min(system, verified) / high


def course_agreement(details: dict[str, Any] | None, verified_details: dict[str, Any] | None) -> tuple[int, int]:
    """(나) 과목별: (과제 수가 정확히 같은 과목 수, 비교한 과목 수). 시스템 쪽 과제 수가 null(못 받음)이거나 없는 과목은 뺀다."""
    if not isinstance(verified_details, dict):
        return 0, 0
    system: dict[str, Any] = {}
    for c in (details or {}).get("courses") or []:
        if isinstance(c, dict) and c.get("external_id") is not None:
            system[str(c["external_id"])] = c.get("assignment_count")
    matched = compared = 0
    for c in verified_details.get("courses") or []:
        if not isinstance(c, dict) or c.get("assignment_count") is None:
            continue
        mine = system.get(str(c.get("external_id")))
        if mine is None:
            continue
        compared += 1
        matched += int(int(mine) == int(c["assignment_count"]))
    return matched, compared


def _stats(values: list[float]) -> tuple[float | None, float | None]:
    if not values:
        return None, None
    return float(statistics.median(values)), statistics.fmean(values)


def _mean(values: list[int]) -> float | None:
    return statistics.fmean(values) if values else None


def _run_scope(run: SyncRun) -> str:
    return str((run.details or {}).get("scope") or "unknown")


def run_stats(session: Session, start: datetime, end: datetime, scope: str | None) -> dict[str, Any]:
    runs = session.scalars(
        sa.select(SyncRun).where(SyncRun.started_at >= start, SyncRun.started_at < end, in_scope(SyncRun.user_id, scope))
    ).all()
    by_status = {str(s): 0 for s in SyncStatus}
    for r in runs:
        by_status[str(r.status)] += 1
    groups: dict[str, list[SyncRun]] = {}
    for r in runs:
        if r.status in FINISHED:
            groups.setdefault(_run_scope(r), []).append(r)
    order = ["current_term", "all"]
    out_groups = []
    for key in [*[k for k in order if k in groups], *sorted(k for k in groups if k not in order)]:
        items = groups[key]
        secs = [(r.finished_at - r.started_at).total_seconds() for r in items
                if r.finished_at is not None and r.finished_at >= r.started_at]
        median_s, mean_s = _stats(secs)
        out_groups.append({
            "sync_scope": key,  # current_term(이번 학기) / all(전체 학기)
            "runs": len(items),
            "timed_runs": len(secs),
            "median_seconds": median_s,
            "mean_seconds": mean_s,
            "mean_courses": _mean([r.course_count or 0 for r in items]),
            "mean_assignments": _mean([r.assignment_count or 0 for r in items]),
        })
    return {
        "runs": len(runs),
        "users": len({r.user_id for r in runs}),
        "by_status": by_status,  # RUNNING·SUCCEEDED·PARTIAL·FAILED 모두(없으면 0)
        "succeeded": by_status[str(SyncStatus.SUCCEEDED)] + by_status[str(SyncStatus.PARTIAL)],
        "failed": by_status[str(SyncStatus.FAILED)],
        "groups": out_groups,
    }


def agreement_stats(session: Session, scope: str | None) -> dict[str, Any]:
    runs = session.scalars(
        sa.select(SyncRun).where(
            # verified_details는 JSON이라 SQL NULL과 JSON null이 섞일 수 있어 조건에 쓰지 않는다(센 시각 verified_at으로 고름)
            sa.or_(SyncRun.verified_course_count.is_not(None), SyncRun.verified_assignment_count.is_not(None),
                   SyncRun.verified_at.is_not(None)),
            in_scope(SyncRun.user_id, scope),
        )
    ).all()
    course_rates = [count_agreement(r.course_count or 0, r.verified_course_count)
                    for r in runs if r.verified_course_count is not None]
    assignment_rates = [count_agreement(r.assignment_count or 0, r.verified_assignment_count)
                        for r in runs if r.verified_assignment_count is not None]
    matched = compared = with_details = 0
    for r in runs:
        m, c = course_agreement(r.details, r.verified_details)
        if c:
            with_details += 1
            matched, compared = matched + m, compared + c
    return {
        "verified_runs": len(runs),
        "users": len({r.user_id for r in runs}),
        "course_runs": len(course_rates),
        "course_rate": statistics.fmean(course_rates) if course_rates else None,
        "course_exact": sum(1 for x in course_rates if x == 1.0),
        "assignment_runs": len(assignment_rates),
        "assignment_rate": statistics.fmean(assignment_rates) if assignment_rates else None,
        "assignment_exact": sum(1 for x in assignment_rates if x == 1.0),
        "detail_runs": with_details,
        "detail_courses": compared,
        "detail_matched": matched,
        "detail_rate": matched / compared if compared else None,
    }


# ---------------------------------------------------------------------------
# 팀원 입력(설정 화면 eClass 칸)
# ---------------------------------------------------------------------------


def latest_finished_run(session: Session, user_id: uuid.UUID) -> SyncRun | None:
    """내 가장 최근의 끝난 동기화(성공·일부 실패). 실패한 실행은 비교할 개수가 없어 뺀다."""
    return session.scalars(
        sa.select(SyncRun).where(SyncRun.user_id == user_id, SyncRun.status.in_(FINISHED))
        .order_by(SyncRun.started_at.desc(), SyncRun.id.desc()).limit(1)
    ).first()


def save_verification(run: SyncRun, course_count: int, assignment_count: int, now: datetime | None = None) -> None:
    run.verified_course_count = course_count
    run.verified_assignment_count = assignment_count
    run.verified_at = now or utcnow()
    run.verification_note = VERIFICATION_NOTE


def clear_verification(run: SyncRun) -> None:
    run.verified_course_count = None
    run.verified_assignment_count = None
    run.verified_at = None
    run.verification_note = None
