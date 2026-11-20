"""관리자 지표 화면의 서비스 전체 집계: M2 자동 분류 수정률, M3 자료 탐색, M4 비용.

11/16 결정대로 관리자만 보고 서비스 전체를 합친 수치만 낸다. 사람별 목록, 검색어, 파일 이름은 돌려주지 않는다.
각 집계에는 대상 사람 수(users)와 읽은 행 수(rows)를 함께 넣는다. 정의는 docs/metrics.md '관리자 지표 화면'.

- M2: docs/classification.md '지표' 절. 파일당 가장 최근 분류 기록, 분모는 '분류한 파일 전체'와 '확정한 파일만' 둘 다.
  과목 카드에 직접 놓은 파일은 분류 기록을 만들지 않으므로(uploads.py) 저절로 빠진다.
- M3: docs/data-model.md 6절. search_events를 (사용자, session_key) 단위의 찾기 시도로 묶는다. 탐색 실험 기록
  (m3-task 과제, m3-gdrive 관찰값)은 이 표에서 빼고 'M3 실험 비교'(search_experiment.py)에서만 센다.
- M4: ai_usage_logs 비용 합계(예약 행 제외), 활동 사용자(reuse._active_user_ids와 같은 정의), 저장 용량(바이트만).

범위(scope, 11/20 6번 묶음): pilot(파일럿만, 기본)·all(팀원+파일럿). 시연·시험 계정은 늘 뺀다(app/domain/services/metric_scope.py).
M2·M3와 활동 사용자, 1인당 비용은 범위 안 사용자만 센다. 비용 합계(호출 수·도구별 포함)와 저장 용량은 범위와 상관없이
실제 지출·사용량 그대로다(탈퇴해 사람 번호가 비워진 호출과 팀·시연 계정 호출도 들어간다).
"""

from __future__ import annotations

import statistics
import uuid
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.domain.models import AiUsageLog, ClassificationEvent, ClassificationMethod, File, SearchEvent, utcnow
from app.domain.services.metric_scope import SCOPES, check_scope, in_scope, scope_user_ids  # noqa: F401  (SCOPES는 옛 가져오기 자리)
from app.domain.services.reuse import KST, _active_user_ids, kst_day_start
from app.domain.services.search_tasks import GDRIVE_TAG, TASK_TAG

# M3 요약 표에서 빼는 탐색 실험 태그. 과제 시작 행(검색어 빈칸, 0건)과 관리자가 넣은 관찰값(user_id가 관리자)은
# 검색 실행이 아니라서 0건 비율·사람 수를 틀리게 만든다. 'M3 실험 비교'가 filters.cohort로 따로 센다
EXPERIMENT_TAGS = (TASK_TAG, GDRIVE_TAG)
UPLOAD_WAY = "upload"  # experiment_tag가 없는 분류 기록 = 화면에서 올린 파일
RESERVED = "reserved"  # AI 상한 예약 행(ai_tools.py). 호출이 아니라 자리 잡기라 비용·호출 수에서 뺀다
# 클릭 순위 구간(1부터). 마지막은 11위 이상
RANK_BUCKETS: tuple[tuple[str, int, int | None], ...] = (
    ("1", 1, 1), ("2", 2, 2), ("3", 3, 3), ("4-5", 4, 5), ("6-10", 6, 10), ("11+", 11, None),
)


def period_bounds(days: int, now: datetime | None = None) -> tuple[datetime, datetime]:
    """최근 days일(오늘 포함, 한국 날짜). 끝은 내일 0시(한국). 재사용률과 같은 기간."""
    end = kst_day_start(now or utcnow()) + timedelta(days=1)
    return end - timedelta(days=days), end


def month_bounds(now: datetime | None = None) -> tuple[datetime, datetime]:
    """이번 달(한국 날짜) 1일 0시부터 내일 0시까지."""
    now = now or utcnow()
    k = now.astimezone(UTC) + KST
    start = datetime(k.year, k.month, 1, tzinfo=UTC) - KST
    return start, kst_day_start(now) + timedelta(days=1)


def _rate(part: int, whole: int) -> float | None:
    return part / whole if whole else None


# ---------------------------------------------------------------------------
# M2 자동 분류 수정률(서비스 전체)
# ---------------------------------------------------------------------------


@dataclass
class ClassificationCount:
    files: int = 0  # 분류한 파일(파일당 가장 최근 기록 하나)
    auto_classified: int = 0  # 그중 과목을 제안한 파일
    decided: int = 0  # 사용자가 확정(맞아요 또는 고침)한 파일
    confirmed: int = 0
    corrected: int = 0
    users: int = 0

    @property
    def correction_rate(self) -> float | None:
        """고친 파일 / 분류한 파일 전체(손대지 않은 파일은 고치지 않은 것으로 봄)."""
        return _rate(self.corrected, self.files)

    @property
    def correction_rate_of_decided(self) -> float | None:
        """고친 파일 / 확정한 파일만."""
        return _rate(self.corrected, self.decided)


@dataclass
class ClassificationWay:
    way: str  # "upload"(태그 없음), "local_folder", 그 밖의 태그는 그대로
    count: ClassificationCount


@dataclass
class ClassificationWeek:
    start: datetime
    end: datetime
    count: ClassificationCount


@dataclass
class ClassificationMetric:
    total: ClassificationCount
    rows: int  # 기간 안에 만든 분류 기록 행 수(같은 파일의 이전 기록 포함, 지운 파일 제외)
    ways: list[ClassificationWay]
    weeks: list[ClassificationWeek]


def _latest_per_file(session: Session, scope: str | None = None) -> list[ClassificationEvent]:
    """파일당 가장 최근 분류 기록(범위 안 사용자). 지운 파일(file_id 없음)은 뺀다(사용자별 수정률과 같음)."""
    events = session.scalars(
        sa.select(ClassificationEvent).where(ClassificationEvent.file_id.is_not(None),
                                             in_scope(ClassificationEvent.user_id, scope))
        .where(ClassificationEvent.method != ClassificationMethod.AI)  # AI 제안 기록은 따로 센다(classify_ai.py, 6번 묶음)
    ).all()
    latest: dict[uuid.UUID, ClassificationEvent] = {}
    for e in events:
        assert e.file_id is not None
        cur = latest.get(e.file_id)
        if cur is None or (e.created_at, str(e.id)) > (cur.created_at, str(cur.id)):
            latest[e.file_id] = e
    return list(latest.values())


def _count(events: Iterable[ClassificationEvent]) -> ClassificationCount:
    c = ClassificationCount()
    users: set[uuid.UUID] = set()
    for e in events:
        c.files += 1
        users.add(e.user_id)
        if e.suggested_course_id is not None:
            c.auto_classified += 1
        if e.decided_at is not None:
            c.decided += 1
            if e.accepted is True:
                c.confirmed += 1
            elif e.accepted is False:
                c.corrected += 1
    c.users = len(users)
    return c


def _in(moment: datetime, start: datetime, end: datetime) -> bool:
    return start <= moment < end


def classification_metric(session: Session, start: datetime, end: datetime, weeks: int = 8,
                          scope: str | None = None) -> ClassificationMetric:
    """파일당 가장 최근 분류 기록을, 그 기록을 만든 시각으로 기간에 넣는다. 확정 여부는 지금 상태."""
    latest = _latest_per_file(session, scope)
    in_period = [e for e in latest if _in(e.created_at, start, end)]
    by_way: dict[str, list[ClassificationEvent]] = defaultdict(list)
    for e in in_period:
        by_way[e.experiment_tag or UPLOAD_WAY].append(e)
    order = [UPLOAD_WAY, "local_folder"]
    ways = [ClassificationWay(w, _count(by_way[w])) for w in order]
    ways += [ClassificationWay(w, _count(by_way[w])) for w in sorted(by_way) if w not in order]
    rows = session.scalar(
        sa.select(sa.func.count()).select_from(ClassificationEvent).where(
            ClassificationEvent.file_id.is_not(None),
            ClassificationEvent.created_at >= start, ClassificationEvent.created_at < end,
            in_scope(ClassificationEvent.user_id, scope),
            ClassificationEvent.method != ClassificationMethod.AI,
        )
    ) or 0
    trend = []
    for i in reversed(range(weeks)):
        w_end = end - timedelta(days=7 * i)
        w_start = w_end - timedelta(days=7)
        trend.append(ClassificationWeek(w_start, w_end, _count(e for e in latest if _in(e.created_at, w_start, w_end))))
    return ClassificationMetric(_count(in_period), int(rows), ways, trend)


# ---------------------------------------------------------------------------
# M3 자료 탐색(찾기 시도 단위)
# ---------------------------------------------------------------------------


@dataclass
class RankCount:
    rank: str
    clicks: int


@dataclass
class SearchGroup:
    tag: str | None  # None = 평소 사용
    attempts: int = 0
    successes: int = 0
    timed_attempts: int = 0  # 소요 시간을 아는 시도(끝 기록이 있는 시도)
    median_ms: float | None = None
    mean_ms: float | None = None
    success_median_ms: float | None = None  # 성공한 시도만
    success_mean_ms: float | None = None
    rows: int = 0  # 검색 실행 횟수(search_events 행)
    zero_result_rows: int = 0
    users: int = 0
    ranks: list[RankCount] = field(default_factory=list)

    @property
    def success_rate(self) -> float | None:
        return _rate(self.successes, self.attempts)

    @property
    def zero_result_rate(self) -> float | None:
        return _rate(self.zero_result_rows, self.rows)


def _attempt_ms(rows: list[SearchEvent], grouped: bool) -> int | None:
    """묶인 시도는 max(ended_at) - min(started_at), 묶음이 없는 행은 elapsed_ms(6절)."""
    if not grouped:
        return rows[0].elapsed_ms
    ended = [r.ended_at for r in rows if r.ended_at is not None]
    if not ended:
        return None
    return max(0, round((max(ended) - min(r.started_at for r in rows)).total_seconds() * 1000))


def _stats(values: list[int]) -> tuple[float | None, float | None]:
    if not values:
        return None, None
    return float(statistics.median(values)), statistics.fmean(values)


def _rank_bucket(rank: int) -> str | None:
    for label, low, high in RANK_BUCKETS:
        if rank >= low and (high is None or rank <= high):
            return label
    return None


KEY_CHUNK = 500  # session_key IN 조건 한 번에 넣는 수(SQLite 변수 수 제한 안쪽)


def _not_experiment() -> sa.ColumnElement[bool]:
    return sa.or_(SearchEvent.experiment_tag.is_(None), SearchEvent.experiment_tag.not_in(EXPERIMENT_TAGS))


def _outside_rows_of_attempts(
    session: Session, events: Iterable[SearchEvent], start: datetime, end: datetime
) -> list[SearchEvent]:
    """기간 안 행과 같은 (사용자, session_key)인데 started_at이 기간 밖인 행. 시도를 통째로 보기 위해 읽는다."""
    keys = {(e.user_id, e.session_key) for e in events if e.session_key}
    found: list[SearchEvent] = []
    names = sorted({k for _, k in keys})
    for i in range(0, len(names), KEY_CHUNK):
        found += session.scalars(
            sa.select(SearchEvent).where(
                SearchEvent.session_key.in_(names[i:i + KEY_CHUNK]),
                sa.or_(SearchEvent.started_at < start, SearchEvent.started_at >= end),
                _not_experiment(),
            )
        ).all()
    return [e for e in found if (e.user_id, e.session_key) in keys]


def search_metric(session: Session, start: datetime, end: datetime,
                  scope: str | None = None) -> tuple[list[SearchGroup], int, int]:
    """experiment_tag별 묶음(평소 사용이 먼저). 함께 전체 행 수와 사람 수를 돌려준다.
    탐색 실험 기록(EXPERIMENT_TAGS)은 행·시도·사람 수 모두에서 뺀다('M3 실험 비교'에서만 센다).

    성공: 시도 안에 success=true인 행이 하나라도 있으면. 끝 기록이 없는 시도(결과를 누르지 않고 떠남)는 실패로 센다.
    결과 0건 비율과 클릭 순위는 검색 실행(행) 단위.

    기간 경계(docs/metrics.md M3): 시도는 첫 started_at이 기간 안일 때만 넣는다. 그 시도의 행은 기간 밖(시작 전이나
    끝 뒤)에 있어도 함께 읽어 시간·성공을 계산한다. 기간 시작 전에 시작한 시도는 그 앞 기간의 시도라 뺀다.
    행 단위 수(rows, 결과 0건, 클릭 순위, 사람 수)는 started_at이 기간 안인 행만 센다.
    """
    events = session.scalars(
        sa.select(SearchEvent).where(SearchEvent.started_at >= start, SearchEvent.started_at < end,
                                     in_scope(SearchEvent.user_id, scope), _not_experiment())
    ).all()
    by_tag: dict[str | None, list[SearchEvent]] = defaultdict(list)
    for e in events:
        by_tag[e.experiment_tag].append(e)
    extra_by_tag: dict[str | None, list[SearchEvent]] = defaultdict(list)
    for e in _outside_rows_of_attempts(session, events, start, end):
        extra_by_tag[e.experiment_tag].append(e)
    groups: list[SearchGroup] = []
    for tag in sorted(by_tag, key=lambda t: (t is not None, t or "")):
        rows = by_tag[tag]
        # (사용자, 묶였는지, session_key 또는 행 번호). session_key는 화면이 만든 값이라 사용자와 함께 묶는다
        attempts: dict[tuple[uuid.UUID, bool, str], list[SearchEvent]] = defaultdict(list)
        for r in [*rows, *extra_by_tag[tag]]:
            key = (r.user_id, True, r.session_key) if r.session_key else (r.user_id, False, str(r.id))
            attempts[key].append(r)
        g = SearchGroup(tag=tag, rows=len(rows), users=len({r.user_id for r in rows}))
        g.zero_result_rows = sum(1 for r in rows if r.result_count == 0)
        all_ms: list[int] = []
        ok_ms: list[int] = []
        for (_, grouped, _), items in attempts.items():
            if not _in(min(r.started_at for r in items), start, end):
                continue  # 기간 시작 전에 시작한 시도
            g.attempts += 1
            ok = any(r.success is True for r in items)
            g.successes += ok
            ms = _attempt_ms(items, grouped=grouped)
            if ms is not None:
                all_ms.append(ms)
                if ok:
                    ok_ms.append(ms)
        g.timed_attempts = len(all_ms)
        g.median_ms, g.mean_ms = _stats(all_ms)
        g.success_median_ms, g.success_mean_ms = _stats(ok_ms)
        counts: dict[str, int] = defaultdict(int)
        for r in rows:
            if r.clicked_rank is not None and (label := _rank_bucket(r.clicked_rank)) is not None:
                counts[label] += 1
        g.ranks = [RankCount(label, counts[label]) for label, _, _ in RANK_BUCKETS]
        groups.append(g)
    if not any(g.tag is None for g in groups):
        groups.insert(0, SearchGroup(tag=None, ranks=[RankCount(label, 0) for label, _, _ in RANK_BUCKETS]))
    return groups, len(events), len({e.user_id for e in events})


# ---------------------------------------------------------------------------
# M4 비용
# ---------------------------------------------------------------------------


@dataclass
class FeatureCost:
    feature: str
    calls: int
    cost_usd: float
    unknown_cost_calls: int  # 단가를 몰라 비용이 비어 있는 호출(합계에 넣지 못함)
    users: int


@dataclass
class CostWindow:
    start: datetime
    end: datetime
    calls: int  # 예약 행을 뺀 호출 수(실패 포함). 범위와 상관없이 실제 호출 전체
    failed_calls: int
    cost_usd: float  # 실제 지출 합계(범위와 상관없음)
    unknown_cost_calls: int
    ai_users: int  # AI를 부른 사람(범위 안)
    active_users: int  # 기간 안에 다모아를 쓴 사람(범위 안, 재사용률 분모와 같은 정의)
    features: list[FeatureCost]  # 도구별(실제 지출 전체)
    # 범위 안 사용자의 몫(11/20 6번 묶음). scope=None이면 위 합계와 같다
    scope_calls: int = 0
    scope_cost_usd: float = 0.0
    scope_unknown_cost_calls: int = 0

    @property
    def cost_per_active_user(self) -> float | None:
        """1인당 = 범위 안 사용자의 비용 / 범위 안 활동 사용자."""
        return self.scope_cost_usd / self.active_users if self.active_users else None


@dataclass
class StorageUse:
    bytes: int
    files: int
    users: int


def cost_window(session: Session, start: datetime, end: datetime, scope: str | None = None) -> CostWindow:
    """비용 합계는 실제 지출 그대로(범위와 상관없음), 사람 수·1인당은 범위 안 사용자만."""
    rows = session.execute(
        sa.select(AiUsageLog.user_id, AiUsageLog.feature, AiUsageLog.cost_usd, AiUsageLog.success).where(
            AiUsageLog.created_at >= start, AiUsageLog.created_at < end,
            sa.or_(AiUsageLog.error.is_(None), AiUsageLog.error != RESERVED),
        )
    ).all()
    total = Decimal(0)
    unknown = 0
    per: dict[str, list[tuple[uuid.UUID | None, Decimal | None]]] = defaultdict(list)
    for user_id, feature, cost, _ in rows:
        per[feature].append((user_id, cost))
        if cost is None:
            unknown += 1
        else:
            total += cost
    features = [
        FeatureCost(
            feature=f,
            calls=len(items),
            cost_usd=float(sum((c for _, c in items if c is not None), Decimal(0))),
            unknown_cost_calls=sum(1 for _, c in items if c is None),
            users=len({u for u, _ in items if u is not None}),
        )
        for f, items in per.items()
    ]
    features.sort(key=lambda x: (-x.cost_usd, -x.calls, x.feature))
    if scope is None:
        mine = list(rows)
    else:
        inside = scope_user_ids(session, scope)
        mine = [r for r in rows if r[0] is not None and r[0] in inside]
    return CostWindow(
        start=start, end=end, calls=len(rows), failed_calls=sum(1 for r in rows if not r[3]),
        cost_usd=float(total), unknown_cost_calls=unknown,
        ai_users=len({r[0] for r in mine if r[0] is not None}),
        active_users=len(_active_user_ids(session, start, end, scope)), features=features,
        scope_calls=len(mine),
        scope_cost_usd=float(sum((r[2] for r in mine if r[2] is not None), Decimal(0))),
        scope_unknown_cost_calls=sum(1 for r in mine if r[2] is None),
    )


def storage_use(session: Session) -> StorageUse:
    """지금 저장소에 실물이 있는 파일(storage_key 있음)의 size_bytes 합계. 옛 판도 실물이 남아 있어 넣는다."""
    files, total, users = session.execute(
        sa.select(sa.func.count(), sa.func.coalesce(sa.func.sum(File.size_bytes), 0),
                  sa.func.count(sa.distinct(File.user_id))).where(File.storage_key.is_not(None))
    ).one()
    return StorageUse(bytes=int(total), files=int(files), users=int(users))


# ---------------------------------------------------------------------------
# 묶음
# ---------------------------------------------------------------------------


@dataclass
class ServiceSummary:
    days: int
    scope: str
    start: datetime
    end: datetime
    classification: ClassificationMetric
    search_groups: list[SearchGroup]
    search_rows: int
    search_users: int
    cost_period: CostWindow
    cost_month: CostWindow
    storage: StorageUse


def service_summary(session: Session, days: int, scope: str = "all", now: datetime | None = None) -> ServiceSummary:
    check_scope(scope)
    now = now or utcnow()
    start, end = period_bounds(days, now)
    groups, search_rows, search_users = search_metric(session, start, end, scope)
    m_start, m_end = month_bounds(now)
    return ServiceSummary(
        days=days, scope=scope, start=start, end=end,
        classification=classification_metric(session, start, end, scope=scope),
        search_groups=groups, search_rows=search_rows, search_users=search_users,
        cost_period=cost_window(session, start, end, scope),
        cost_month=cost_window(session, m_start, m_end, scope),
        storage=storage_use(session),
    )
