"""M3 실험 비교(11/20 6번 묶음, 후보 4): 평소 검색, 다모아 실험 과제(m3-task), 구글 드라이브 관찰값(m3-gdrive)을 나란히.

관리자 지표 화면용. 서비스 전체 합계만 내고 사람별 목록·검색어·힌트·파일 이름은 돌려주지 않는다.

세는 법(docs/metrics.md 'M3 실험 비교')
- 평소 검색(태그 없음): service_metrics.search_metric과 같은 '찾기 시도'((사용자, session_key) 묶음). 시도 안에 성공한
  검색이 하나라도 있으면 성공, 걸린 시간은 첫 시작~마지막 끝. 끝 기록이 없는 시도는 실패이고 시간은 모른다.
- m3-task: 과제 하나 = 한 시도. 과제 시작 행(filters.task='start')을 센다. 성공은 그 파일을 열었는가
  (또는 같은 과제 동안의 검색에서 그 파일을 누름). 과제가 끝난 뒤(포기·시간 초과 뒤) 남은 검색 결과에서 정답을 눌러도
  성공으로 세지 않는다: 검색 행의 끝 시각이 과제의 끝 시각(정리 전 시간 초과는 마감 시각)보다 늦으면 뺀다.
  걸린 시간은 시작~끝(시간 초과는 10분). 아직 진행 중인 과제는 뺀다.
- m3-gdrive: 관찰자가 넣은 과제 하나 = 한 시도. 걸린 시간은 넣은 초.
- 기간: 시도의 시작 시각이 기간(period_bounds, 오늘 포함 한국 날짜 N일) 안이면 넣는다.
- 범위 scope: 다른 지표와 같은 규칙(metric_scope). pilot(기본) = 파일럿 참가자만, all = 팀원과 파일럿 참가자.
  시연(demo)·시험(test)은 어느 범위에서도 뺀다. m3-task 행과 m3-gdrive 행은 기록할 때 남긴 filters.cohort로 가른다
  (탈퇴해 사람 번호가 비어도 남는다). 평소 검색은 M3 요약 표(service_metrics.search_metric)와 같게 지금의 users.cohort로만
  가르므로 탈퇴한 사람의 평소 검색은 두 칸 모두에서 빠진다(행에 cohort가 있어도 보지 않는다). 구분을 모르는 행은 뺀다.
- 사람 수: 사람 번호로 센다. 탈퇴해 사람 번호가 빈 실험 과제 행은 탈퇴 때 account.py가 적은 익명 키(filters.anon,
  사람마다 다른 무작위 값)로 센다. 사람 번호도 익명 키도 없는 행(익명 키를 적기 전에 탈퇴한 기록)은 시도 수에는 넣고
  사람 수에서는 뺀다. 그래서 그런 기록이 있으면 사람 수가 실제보다 적을 수 있다.
"""

from __future__ import annotations

import statistics
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.domain.models import SearchEvent, User, utcnow
from app.domain.services.account import ANON_FILTER_KEY
from app.domain.services.metric_scope import SCOPES, cohort_in_scope
from app.domain.services.search_tasks import GDRIVE_TAG, TASK_LIMIT, TASK_TAG, sweep
from app.domain.services.service_metrics import period_bounds

EXPERIMENT_SCOPES = SCOPES
USUAL = "usual"  # 태그 없는 평소 검색
GROUP_ORDER = (USUAL, TASK_TAG, GDRIVE_TAG)
KEY_CHUNK = 500


@dataclass
class ExperimentGroup:
    group: str  # usual / m3-task / m3-gdrive
    tasks: int = 0  # 과제(찾기 시도) 수
    successes: int = 0
    timed: int = 0  # 걸린 시간을 아는 시도
    median_ms: float | None = None
    mean_ms: float | None = None
    success_median_ms: float | None = None
    success_mean_ms: float | None = None
    people: int | None = None  # 시도한 사람 수(m3-gdrive는 관찰 기록이라 None)
    entries: int | None = None  # m3-gdrive 입력 묶음 수
    in_progress: int = 0  # m3-task: 아직 끝나지 않은 과제(위 수에 넣지 않음)
    outcomes: dict[str, int] = field(default_factory=dict)  # m3-task: found / gave_up / timeout

    @property
    def success_rate(self) -> float | None:
        return self.successes / self.tasks if self.tasks else None


@dataclass
class ExperimentSummary:
    days: int
    scope: str
    start: datetime
    end: datetime
    groups: list[ExperimentGroup]


def _stats(values: list[int]) -> tuple[float | None, float | None]:
    if not values:
        return None, None
    return float(statistics.median(values)), statistics.fmean(values)


def _fill(g: ExperimentGroup, attempts: list[tuple[bool, int | None]]) -> None:
    g.tasks = len(attempts)
    g.successes = sum(1 for ok, _ in attempts if ok)
    all_ms = [ms for _, ms in attempts if ms is not None]
    ok_ms = [ms for ok, ms in attempts if ok and ms is not None]
    g.timed = len(all_ms)
    g.median_ms, g.mean_ms = _stats(all_ms)
    g.success_median_ms, g.success_mean_ms = _stats(ok_ms)


def _cohort_of(event: SearchEvent, cohorts: dict[uuid.UUID, str]) -> str | None:
    """실험 행은 행에 남긴 구분 사본으로, 평소 검색은 지금 users.cohort로만(M3 요약 표와 같게)."""
    saved = (event.filters or {}).get("cohort") if event.experiment_tag is not None else None
    if saved:
        return str(saved)
    return cohorts.get(event.user_id) if event.user_id is not None else None


def _person(event: SearchEvent) -> object | None:
    """사람 수를 셀 때 쓰는 키. 사람 번호, 없으면 탈퇴 때 적은 익명 키. 둘 다 없으면 None(사람 수에서 뺀다)."""
    if event.user_id is not None:
        return event.user_id
    anon = (event.filters or {}).get(ANON_FILTER_KEY)
    return f"anon:{anon}" if anon else None


def _in_scope(event: SearchEvent, scope: str, cohorts: dict[uuid.UUID, str]) -> bool:
    return cohort_in_scope(_cohort_of(event, cohorts), scope)


def _rows_of_keys(session: Session, tag: str | None, keys: set[str]) -> list[SearchEvent]:
    names = sorted(keys)
    found: list[SearchEvent] = []
    for i in range(0, len(names), KEY_CHUNK):
        q = sa.select(SearchEvent).where(SearchEvent.session_key.in_(names[i:i + KEY_CHUNK]))
        q = q.where(SearchEvent.experiment_tag.is_(None) if tag is None else SearchEvent.experiment_tag == tag)
        found += session.scalars(q).all()
    return found


def _usual(session: Session, rows: list[SearchEvent], start: datetime, end: datetime) -> ExperimentGroup:
    g = ExperimentGroup(USUAL)
    keyed = {r.session_key for r in rows if r.session_key}
    by: dict[tuple[object, bool, str], list[SearchEvent]] = defaultdict(list)
    seen: set[uuid.UUID] = set()
    for r in [*rows, *_rows_of_keys(session, None, keyed)]:
        if r.id in seen:
            continue
        seen.add(r.id)
        key = (r.user_id, True, r.session_key) if r.session_key else (r.user_id, False, str(r.id))
        by[key].append(r)
    in_period_keys = {((r.user_id, True, r.session_key) if r.session_key else (r.user_id, False, str(r.id))) for r in rows}
    attempts: list[tuple[bool, int | None]] = []
    for key, items in by.items():
        if key not in in_period_keys or not start <= min(i.started_at for i in items) < end:
            continue
        ok = any(i.success is True for i in items)
        if key[1]:
            ended = [i.ended_at for i in items if i.ended_at is not None]
            ms = max(0, round((max(ended) - min(i.started_at for i in items)).total_seconds() * 1000)) if ended else None
        else:
            ms = items[0].elapsed_ms
        attempts.append((ok, ms))
    _fill(g, attempts)
    g.people = len({_person(r) for r in rows} - {None})
    return g


def _tasks(session: Session, rows: list[SearchEvent], now: datetime) -> ExperimentGroup:
    g = ExperimentGroup(TASK_TAG, outcomes={"found": 0, "gave_up": 0, "timeout": 0})
    starts = [r for r in rows if (r.filters or {}).get("task") == "start"]
    others = _rows_of_keys(session, TASK_TAG, {r.session_key for r in starts if r.session_key})
    # 과제 동안의 검색에서 정답을 누른 시각(같은 과제에 여럿이면 가장 이른 것)
    clicked_at: dict[tuple[object, str | None], datetime] = {}
    for o in others:
        if o.success is True and o.ended_at is not None and (o.filters or {}).get("task") != "start":
            key = (o.user_id, o.session_key)
            if key not in clicked_at or o.ended_at < clicked_at[key]:
                clicked_at[key] = o.ended_at
    limit_ms = round(TASK_LIMIT.total_seconds() * 1000)
    attempts: list[tuple[bool, int | None]] = []
    people: set[object] = set()
    for r in starts:
        outcome = (r.filters or {}).get("outcome")
        if r.ended_at is None:
            if r.started_at + TASK_LIMIT > now:
                g.in_progress += 1
                continue
            outcome, ms = "timeout", limit_ms  # 아직 정리되지 않은 시간 초과
            closed_at = r.started_at + TASK_LIMIT
        else:
            ms = r.elapsed_ms
            closed_at = r.ended_at
        # 과제가 끝난 뒤에 누른 정답은 세지 않는다(포기·시간 초과 뒤 남은 검색 결과를 누른 경우)
        hit = clicked_at.get((r.user_id, r.session_key))
        ok = r.success is True or (hit is not None and hit <= closed_at)
        if ok:
            outcome = "found"
        if outcome in g.outcomes:
            g.outcomes[str(outcome)] += 1
        attempts.append((ok, ms))
        people.add(_person(r))
    _fill(g, attempts)
    g.people = len(people - {None})
    return g


def _gdrive(rows: list[SearchEvent]) -> ExperimentGroup:
    g = ExperimentGroup(GDRIVE_TAG)
    _fill(g, [(r.success is True, r.elapsed_ms) for r in rows])
    g.entries = len({str((r.filters or {}).get("batch") or r.id) for r in rows})
    return g


def experiment_summary(session: Session, days: int, scope: str = "pilot", now: datetime | None = None) -> ExperimentSummary:
    """세 묶음을 같은 기간·범위로. 읽기 전에 마감이 지난 과제를 시간 초과로 정리한다(호출자가 commit)."""
    if scope not in EXPERIMENT_SCOPES:
        raise ValueError("범위는 pilot 또는 all입니다")
    now = now or utcnow()
    sweep(session, None, now)
    start, end = period_bounds(days, now)
    rows = session.scalars(
        sa.select(SearchEvent).where(
            SearchEvent.started_at >= start, SearchEvent.started_at < end,
            sa.or_(SearchEvent.experiment_tag.is_(None), SearchEvent.experiment_tag.in_([TASK_TAG, GDRIVE_TAG])),
        )
    ).all()
    user_ids = {r.user_id for r in rows if r.user_id is not None}
    cohorts: dict[uuid.UUID, str] = {}
    ids = sorted(user_ids, key=str)
    for i in range(0, len(ids), KEY_CHUNK):
        for uid, cohort in session.execute(sa.select(User.id, User.cohort).where(User.id.in_(ids[i:i + KEY_CHUNK]))):
            cohorts[uid] = str(cohort)
    scoped = [r for r in rows if _in_scope(r, scope, cohorts)]
    by_tag: dict[str | None, list[SearchEvent]] = defaultdict(list)
    for r in scoped:
        by_tag[r.experiment_tag].append(r)
    groups = [
        _usual(session, by_tag[None], start, end),
        _tasks(session, by_tag[TASK_TAG], now),
        _gdrive(by_tag[GDRIVE_TAG]),
    ]
    return ExperimentSummary(days=days, scope=scope, start=start, end=end, groups=groups)
