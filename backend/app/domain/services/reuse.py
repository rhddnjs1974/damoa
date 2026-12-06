"""자료 재사용률(멘토 권장 지표, 11/16 결정)과 그 바탕 기록.

멘토 정의: 이전 학기 자료나 저장한 AI 결과물을 다시 열거나 활용하는 비율.
11/16 최재원 결정(행동별로 다르게):
- 지난 학기 자료 열기(reuse.open): 지난 학기 과목·파일을 열 때만. 이번 학기·학기 모름은 세지 않는다
- AI 결과물 다시 열기(reuse.artifact_open): 만든 날(한국 날짜) 다음 날 이후에 다시 열면. 학기 무관
- 문제 다시 풀기(reuse.quiz_retry): 같은 결과물을 두 번째 이상 채점하면. 학기 무관
- 포트폴리오에 가져오기(reuse.portfolio_import): 과목에 속한 파일을 프로젝트에 넣으면. 학기 무관
11/26: AI 결과물 다시 열기·문제 다시 풀기는 화면이 숨겨져(AI_TOOLS_ENABLED 기본 꺼짐) 새로 쌓이지 않는다. 기록 코드는 그대로 둔다.
분모는 둘 다 계산(11/16 결정): 사용자 기준(기간 안 활동 사용자 중 재사용한 사용자), 자료 기준(재사용할 수 있는 자료 중
다시 쓰인 자료). 계산은 다모아 DB에서 한다(Amplitude는 기능 사용량용).
11/20 6번 묶음: 관리자 지표는 사용자 범위(scope, app/domain/services/metric_scope.py)를 받는다. 활동 사용자와 재사용 기록 모두
범위 안 사용자만 센다. scope=None은 거르지 않는다(구분 없이 모든 계정).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.domain.models import (
    AiUsageLog,
    Artifact,
    ClassificationEvent,
    EventLog,
    File,
    FileOrigin,
    FileText,
    QuizAttempt,
    SearchEvent,
    Term,
    User,
    utcnow,
)
from app.domain.normalize.term import pick_current_term
from app.domain.services.metric_scope import in_scope
from app.domain.services.metrics import log_event
from app.domain.services.timeline import term_position

KST = timedelta(hours=9)

REUSE_OPEN = "reuse.open"
REUSE_ARTIFACT = "reuse.artifact_open"
REUSE_QUIZ = "reuse.quiz_retry"
REUSE_PORTFOLIO = "reuse.portfolio_import"
# 11/26 AI 학습 도구를 숨기며 새 기능의 다시 열기를 재사용 행동으로 더함(docs/enrich.md '지표')
REUSE_PROCESSED = "reuse.processed_open"  # 처리한 파일(인식한 필기·녹음 전사본과 출제 암시)을 처리한 날 다음 날 이후에 다시 열기
REUSE_RELATED = "reuse.related_open"  # 파일 화면의 '연관 자료'에서 다른 파일을 열기(학기 무관)
REUSE_EVENTS = (REUSE_OPEN, REUSE_ARTIFACT, REUSE_QUIZ, REUSE_PORTFOLIO, REUSE_PROCESSED, REUSE_RELATED)
ACTIVE_EVENT = "app.active"  # 하루(한국 날짜)에 한 번, 로그인한 화면을 연 사용자

BEHAVIOR = {REUSE_OPEN: "past_material", REUSE_ARTIFACT: "artifact_reopen", REUSE_QUIZ: "quiz_retry",
            REUSE_PORTFOLIO: "portfolio_import", REUSE_PROCESSED: "processed_reopen", REUSE_RELATED: "related_open"}


def kst_day_start(now: datetime) -> datetime:
    k = now.astimezone(UTC) + KST
    return datetime(k.year, k.month, k.day, tzinfo=UTC) - KST


def kst_date(moment: datetime) -> date:
    return (moment.astimezone(UTC) + KST).date()


# ---------------------------------------------------------------------------
# 지난 학기 판단(타임라인·과목 화면과 같은 규칙)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PastTerm:
    term: Term
    current: Term
    semesters_ago: int | None


def current_term(terms: Iterable[Term], now: datetime | None = None) -> Term | None:
    terms = list(terms)
    cid = pick_current_term([(t.id, t.start_at, t.end_at, t.sort_key) for t in terms], now or utcnow())
    return next((t for t in terms if t.id == cid), None)


def past_term(terms: Iterable[Term], term_id: uuid.UUID | None, now: datetime | None = None) -> PastTerm | None:
    """term_id가 지금 학기보다 앞선 학기면 그 정보. 이번 학기·학기 모름·지금 학기를 모르면 None."""
    terms = list(terms)
    current = current_term(terms, now)
    term = next((t for t in terms if t.id == term_id), None)
    if term is None or current is None or term.id == current.id or term.sort_key >= current.sort_key:
        return None
    a, b = term_position(term), term_position(current)
    return PastTerm(term, current, None if a is None or b is None else int(b - a))


def user_terms(session: Session, user_id: uuid.UUID) -> list[Term]:
    return list(session.scalars(sa.select(Term).where(Term.user_id == user_id)).all())


# ---------------------------------------------------------------------------
# 활동 기록
# ---------------------------------------------------------------------------


def mark_active(session: Session, user: User, now: datetime | None = None) -> bool:
    """오늘(한국 날짜) 첫 방문이면 app.active 한 줄. 사용자 기준 재사용률의 분모(기간 안에 다모아를 쓴 사용자)."""
    now = now or utcnow()
    exists = session.scalar(
        sa.select(EventLog.id).where(
            EventLog.name == ACTIVE_EVENT, EventLog.user_id == user.id, EventLog.created_at >= kst_day_start(now)
        ).limit(1)
    )
    if exists is not None:
        return False
    log_event(session, ACTIVE_EVENT, user_id=user.id)
    return True


# ---------------------------------------------------------------------------
# 재사용률 계산
# ---------------------------------------------------------------------------


@dataclass
class BehaviorCount:
    behavior: str
    events: int = 0
    users: int = 0


@dataclass
class ReuseWindow:
    start: datetime
    end: datetime
    active_users: int
    reuse_users: int
    reused_materials: int = 0
    eligible_materials: int = 0
    behaviors: list[BehaviorCount] = field(default_factory=list)

    @property
    def user_rate(self) -> float | None:
        return self.reuse_users / self.active_users if self.active_users else None

    @property
    def material_rate(self) -> float | None:
        return self.reused_materials / self.eligible_materials if self.eligible_materials else None


def _active_user_ids(session: Session, start: datetime, end: datetime, scope: str | None = None) -> set[uuid.UUID]:
    """기간 안에 무엇이든 한 사용자. 남이 본 공개 프로필(user_id 없음)과 AI 상한 예약 행은 빼고 센다.

    scope가 있으면 그 범위(metric_scope) 안 사용자만."""
    queries = [
        sa.select(EventLog.user_id).where(EventLog.user_id.is_not(None), EventLog.created_at >= start,
                                          EventLog.created_at < end, in_scope(EventLog.user_id, scope)),
        sa.select(AiUsageLog.user_id).where(AiUsageLog.user_id.is_not(None), AiUsageLog.created_at >= start,
                                            AiUsageLog.created_at < end,
                                            sa.or_(AiUsageLog.error.is_(None), AiUsageLog.error != "reserved"),
                                            in_scope(AiUsageLog.user_id, scope)),
        sa.select(SearchEvent.user_id).where(SearchEvent.started_at >= start, SearchEvent.started_at < end,
                                             in_scope(SearchEvent.user_id, scope),
                                             # 관리자가 넣은 구글 드라이브 관찰값은 그 관리자의 사용이 아니다(11/20 검토)
                                             sa.or_(SearchEvent.experiment_tag.is_(None),
                                                    SearchEvent.experiment_tag != "m3-gdrive")),
        sa.select(QuizAttempt.user_id).where(QuizAttempt.created_at >= start, QuizAttempt.created_at < end,
                                             in_scope(QuizAttempt.user_id, scope)),
        sa.select(ClassificationEvent.user_id).where(ClassificationEvent.created_at >= start,
                                                     ClassificationEvent.created_at < end,
                                                     in_scope(ClassificationEvent.user_id, scope)),
    ]
    out: set[uuid.UUID] = set()
    for q in queries:
        out.update(u for u in session.scalars(q.distinct()).all() if u is not None)
    return out


def _reuse_rows(session: Session, start: datetime, end: datetime,
                scope: str | None = None) -> list[tuple[uuid.UUID, str, dict]]:
    rows = session.execute(
        sa.select(EventLog.user_id, EventLog.name, EventLog.props).where(
            EventLog.name.in_(REUSE_EVENTS), EventLog.user_id.is_not(None),
            EventLog.created_at >= start, EventLog.created_at < end, in_scope(EventLog.user_id, scope),
        )
    ).all()
    return [(u, n, p or {}) for u, n, p in rows]


def _material_key(name: str, props: dict) -> tuple[str, str] | None:
    """다시 쓰인 '자료' 하나. 과목 화면 열기는 자료가 아니라 과목이라 자료 기준에서는 뺀다. 11/16 이전 기록은 ref_id가 없다."""
    ref = props.get("ref_id")
    if not ref:
        return None
    if name == REUSE_OPEN:
        return ("file", str(ref)) if props.get("kind") == "file" else None
    if name in (REUSE_ARTIFACT, REUSE_QUIZ):
        return ("artifact", str(ref))
    if name in (REUSE_PORTFOLIO, REUSE_PROCESSED, REUSE_RELATED):
        return ("file", str(ref))
    return None


def _eligible_materials(session: Session, user_ids: Iterable[uuid.UUID], end: datetime) -> set[tuple[str, str]]:
    """재사용할 수 있는 자료: 그 사용자의 지난 학기 파일(제출물·올린 자료, 옛 판 제외)과, 기간 끝 날짜 전에 만든 AI 결과물."""
    out: set[tuple[str, str]] = set()
    day_end = kst_day_start(end - timedelta(microseconds=1))
    # 지난 학기 판단은 기록을 남길 때와 같게 '지금' 기준(기간 끝은 내일 0시라 내일 시작하는 학기를 이번 학기로 보게 됨, 11/16 검토)
    as_of = min(end, utcnow())
    for uid in user_ids:
        terms = user_terms(session, uid)
        current = current_term(terms, as_of)
        if current is not None:
            past_ids = [t.id for t in terms if t.id != current.id and t.sort_key < current.sort_key]
            if past_ids:
                files = session.scalars(
                    sa.select(File.id).where(
                        File.user_id == uid, File.term_id.in_(past_ids), File.superseded_by_id.is_(None),
                        File.origin.in_([FileOrigin.LMS_SUBMISSION, FileOrigin.USER_UPLOAD, FileOrigin.LMS_MATERIAL]),
                    )
                ).all()
                out.update(("file", str(f)) for f in files)
        arts = session.scalars(
            sa.select(Artifact.id).where(Artifact.user_id == uid, Artifact.created_at < day_end)
        ).all()
        out.update(("artifact", str(a)) for a in arts)
        # 11/26: 처리를 마친 파일(그날 처리한 것 제외)도 다시 쓸 수 있는 자료다
        processed = session.scalars(
            sa.select(FileText.file_id).join(File, File.id == FileText.file_id).where(
                File.user_id == uid, File.superseded_by_id.is_(None), FileText.enrich_status == "done",
                FileText.enriched_at < day_end,
            )
        ).all()
        out.update(("file", str(f)) for f in processed)
    return out


def reuse_window(session: Session, start: datetime, end: datetime, *, with_materials: bool = True,
                 scope: str | None = None) -> ReuseWindow:
    active = _active_user_ids(session, start, end, scope)
    rows = _reuse_rows(session, start, end, scope)
    reusers = {u for u, _, _ in rows}
    by: dict[str, tuple[int, set[uuid.UUID]]] = {}
    for u, name, _ in rows:
        n, users = by.get(name, (0, set()))
        users.add(u)
        by[name] = (n + 1, users)
    behaviors = [BehaviorCount(BEHAVIOR[name], by.get(name, (0, set()))[0], len(by.get(name, (0, set()))[1]))
                 for name in REUSE_EVENTS]
    window = ReuseWindow(start, end, len(active | reusers), len(reusers), behaviors=behaviors)
    if with_materials:
        reused = {k for _, name, props in rows if (k := _material_key(name, props)) is not None}
        eligible = _eligible_materials(session, active | reusers, end)
        window.reused_materials = len(reused)
        window.eligible_materials = len(eligible | reused)  # 학기 무관하게 가져온 이번 학기 파일도 분모에 넣어 비율이 1을 넘지 않게
    return window


def reuse_summary(session: Session, days: int, now: datetime | None = None, weeks: int = 8,
                  scope: str | None = None) -> tuple[ReuseWindow, list[ReuseWindow]]:
    """최근 days일(오늘 포함, 한국 날짜)과, 오늘까지 7일씩 끊은 최근 weeks주(사용자 기준만). scope는 metric_scope."""
    now = now or utcnow()
    end = kst_day_start(now) + timedelta(days=1)
    summary = reuse_window(session, end - timedelta(days=days), end, scope=scope)
    trend = [reuse_window(session, end - timedelta(days=7 * (i + 1)), end - timedelta(days=7 * i), with_materials=False,
                          scope=scope)
             for i in reversed(range(weeks))]
    return summary, trend
