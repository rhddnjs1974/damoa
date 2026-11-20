"""관리자 지표 화면의 서비스 전체 집계(M2 자동 분류 수정률, M3 자료 탐색, M4 비용). 합성 데이터만."""

from __future__ import annotations

import sys
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.deps import get_storage_dir
from app.api.metrics import SEED_DEMO_DISPLAY_NAME, SEED_DEMO_MARK_PREFIX
from app.config import settings
from app.domain.models import (
    AiUsageLog,
    Artifact,
    ClassificationEvent,
    ClassificationMethod,
    Course,
    File,
    FileOrigin,
    Season,
    SimilarKind,
    SimilarPair,
    SimilarResolution,
    SimilarStatus,
    Source,
    SupersedeKind,
    Term,
    User,
    UserCohort,
    utcnow,
)
from app.domain.services.metrics import decide_classification, finish_search, log_event, record_classification, start_search
from app.domain.services import service_metrics
from app.domain.services.service_metrics import month_bounds, period_bounds, service_summary
from app.domain.services.uploads import LOCAL_FOLDER_TAG
from app.main import app as fastapi_app

from .conftest import TEST_EMAIL

# 한국 시각 11/19 12:00. 최근 7일 = 11/13 0시 ~ 11/20 0시(한국), 이번 달 = 11/1 0시(한국)부터
NOW = datetime(2026, 11, 19, 3, 0, tzinfo=UTC)
D = NOW - timedelta(days=1)


def _other_user(session: Session, name: str) -> User:
    u = User(display_name=name, email=f"{name}@example.com", password_hash="x")
    session.add(u)
    session.flush()
    return u


def _course(session: Session, user: User, key: str) -> Course:
    term = Term(user_id=user.id, source=Source.CANVAS, external_id=f"t-{key}", name="2026년 2학기", year=2026,
                season=Season.FALL, sort_key=20263, start_at=datetime(2026, 9, 1, tzinfo=UTC),
                end_at=datetime(2026, 12, 20, tzinfo=UTC))
    session.add(term)
    session.flush()
    c = Course(user_id=user.id, term_id=term.id, source=Source.CANVAS, external_id=key, name=f"과목{key}",
               course_code=f"과목{key}", lms_state="available")
    session.add(c)
    session.flush()
    return c


def _file(session: Session, user: User, name: str, size: int = 100, stored: bool = True) -> File:
    f = File(user_id=user.id, origin=FileOrigin.USER_UPLOAD, source=Source.MANUAL, filename=name, size_bytes=size,
             storage_key=f"k/{uuid.uuid4()}" if stored else None)
    session.add(f)
    session.flush()
    return f


def _classify(session: Session, user: User, file: File | None, at: datetime, *, suggested: Course | None,
              final: Course | None | str = "keep", tag: str | None = None) -> ClassificationEvent:
    """분류 기록 한 줄. final이 "keep"이면 확정하지 않음, 과목이면 그 과목(같으면 확정, 다르면 고침)."""
    e = record_classification(session, user_id=user.id, method=ClassificationMethod.RULE_SIMILARITY,
                              file_id=file.id if file else None, suggested_course_id=suggested.id if suggested else None,
                              suggested_week=3 if suggested else None, experiment_tag=tag)
    e.created_at = at
    if final != "keep":
        assert not isinstance(final, str)
        decide_classification(session, e, final_course_id=final.id if final else None,
                              final_week=3 if final is suggested else 1, decided_at=at)
    session.flush()
    return e


@pytest.fixture
def world(session: Session, user: User) -> dict[str, User]:
    a, b, c = user, _other_user(session, "b"), _other_user(session, "c")
    c1, c2, cb = _course(session, a, "1"), _course(session, a, "2"), _course(session, b, "b")

    # ---- M2 ----
    _classify(session, a, _file(session, a, "f1.pdf"), D, suggested=c1, final=c1)  # 확정
    _classify(session, a, _file(session, a, "f2.pdf"), D, suggested=c1, final=c2)  # 고침
    _classify(session, a, _file(session, a, "f3.pdf"), D, suggested=None)  # 분류 못 함, 손대지 않음
    f4 = _file(session, a, "f4.pdf")
    _classify(session, a, f4, D - timedelta(days=3), suggested=c1, final=c2)  # 이전 기록(고침)
    _classify(session, a, f4, D, suggested=c1, final=c1)  # 가장 최근 기록(확정)만 센다
    _classify(session, a, _file(session, a, "f5.pdf"), D, suggested=c1, final=c2, tag=LOCAL_FOLDER_TAG)
    direct = _file(session, a, "카드에놓음.pdf")  # 과목 카드에 직접 놓은 파일: 분류 기록이 없어 빠진다
    direct.course_id = c1.id
    _classify(session, a, None, D, suggested=c1, final=c2)  # 지운 파일: 빠진다
    _classify(session, a, _file(session, a, "f7.pdf"), NOW - timedelta(days=20), suggested=c1, final=c2)  # 기간 밖
    _classify(session, b, _file(session, b, "g1.pdf", size=50), D, suggested=cb)
    _file(session, b, "eclass.pdf", size=999, stored=False)  # 실물 없는 LMS 첨부: 용량에서 뺀다

    # ---- M3 ----
    def search(u: User, at: datetime, results: int, *, key: str | None = None, click: int | None = None,
               end_after: float | None = None, tag: str | None = None) -> None:
        e = start_search(session, user_id=u.id, query="비밀검색어", result_count=results, session_key=key,
                         experiment_tag=tag, started_at=at)
        if end_after is not None:
            finish_search(session, e, clicked_kind="FILE" if click else None, clicked_id=uuid.uuid4() if click else None,
                          clicked_rank=click, ended_at=at + timedelta(seconds=end_after))

    search(a, D, 0, key="k1", end_after=5)  # 0건, 포기
    search(a, D + timedelta(seconds=10), 3, key="k1", click=1, end_after=20)  # 같은 시도에서 찾음: 30초
    search(a, D, 2, end_after=3)  # 묶음 없음, 포기 3초
    search(a, D, 5)  # 묶음 없음, 끝 기록 없음(떠남)
    search(a, D, 4, click=4, end_after=7)  # 묶음 없음, 찾음 7초
    search(b, D, 1, key="k1", click=12, end_after=60)  # 다른 사람의 같은 session_key는 다른 시도
    search(b, D, 2, click=2, end_after=9, tag="m3-gdrive")  # 탐색 실험 관찰값: 요약 표에서 빠진다(M3 실험 비교에서만)
    search(b, D, 0, key="m3-task-x", tag="m3-task")  # 탐색 실험 과제 시작 행(검색어 빈칸, 0건): 요약 표에서 빠진다
    search(a, NOW - timedelta(days=30), 0)  # 기간 밖

    # ---- M4 ----
    def ai(u: User | None, at: datetime, feature: str, cost: str | None, *, ok: bool = True,
           error: str | None = None) -> None:
        session.add(AiUsageLog(user_id=u.id if u else None, feature=feature, provider="test", model="m",
                               cost_usd=Decimal(cost) if cost is not None else None, success=ok, error=error,
                               created_at=at))

    ai(a, D, "tool.vocab", "0.010000")
    ai(a, D, "tool.vocab", None)  # 단가 모름
    ai(b, D, "tool.cloze", "0.002000", ok=False, error="Timeout")
    ai(a, D, "tool.vocab", "0", ok=False, error="reserved")  # 예약 행: 빠진다
    ai(b, NOW - timedelta(days=14), "tool.cloze", "0.500000")  # 이번 달, 7일 밖
    ai(a, datetime(2026, 10, 25, tzinfo=UTC), "tool.vocab", "1.000000")  # 지난달
    log_event(session, "app.active", user_id=c.id).created_at = D  # AI를 쓰지 않은 활동 사용자
    session.commit()
    return {"a": a, "b": b, "c": c}


def test_bounds_follow_korean_dates() -> None:
    start, end = period_bounds(7, NOW)
    assert (start, end) == (datetime(2026, 11, 12, 15, tzinfo=UTC), datetime(2026, 11, 19, 15, tzinfo=UTC))
    assert month_bounds(NOW)[0] == datetime(2026, 10, 31, 15, tzinfo=UTC)


def test_classification_correction_rate_over_the_service(session: Session, world: dict[str, User]) -> None:
    m = service_summary(session, 7, now=NOW).classification
    t = m.total
    # f1 f2 f3 f4 f5 g1. 직접 놓은 파일, 지운 파일, 기간 밖 f7은 빠진다. f4는 가장 최근 기록 하나
    assert (t.files, t.auto_classified, t.decided, t.confirmed, t.corrected, t.users) == (6, 5, 4, 2, 2, 2)
    assert t.correction_rate == pytest.approx(2 / 6)
    assert t.correction_rate_of_decided == pytest.approx(2 / 4)
    assert m.rows == 7  # f4의 이전 기록까지, 지운 파일 기록은 빼고
    ways = {w.way: w.count for w in m.ways}
    assert (ways["upload"].files, ways["upload"].decided, ways["upload"].corrected) == (5, 3, 1)
    assert (ways["local_folder"].files, ways["local_folder"].corrected) == (1, 1)
    assert len(m.weeks) == 8 and m.weeks[-1].count.files == 6
    assert [w.count.files for w in m.weeks] == [0, 0, 0, 0, 0, 1, 0, 6]  # f7은 3주 전 주
    assert m.weeks[5].count.correction_rate == 1.0


def test_classification_empty_rates_are_none(session: Session, user: User) -> None:
    t = service_summary(session, 30, now=NOW).classification.total
    assert t.files == 0 and t.correction_rate is None and t.correction_rate_of_decided is None


def test_search_attempts_success_time_zero_results_and_ranks(session: Session, world: dict[str, User]) -> None:
    s = service_summary(session, 7, now=NOW)
    assert (s.search_rows, s.search_users) == (6, 2)
    # 11/20: 탐색 실험 기록(m3-task·m3-gdrive)은 요약 표에 넣지 않는다
    (usual,) = s.search_groups
    assert usual.tag is None
    # 시도: a의 k1, 묶음 없는 3행, b의 k1 = 5. 성공: a의 k1, 7초 행, b의 k1
    assert (usual.attempts, usual.successes, usual.rows, usual.users) == (5, 3, 6, 2)
    assert usual.success_rate == pytest.approx(0.6)
    assert usual.zero_result_rows == 1 and usual.zero_result_rate == pytest.approx(1 / 6)
    assert usual.timed_attempts == 4  # 끝 기록이 없는 행은 시간을 모름
    assert usual.median_ms == 18500 and usual.mean_ms == pytest.approx(25000)  # 30000 3000 7000 60000
    assert usual.success_median_ms == 30000 and usual.success_mean_ms == pytest.approx(97000 / 3)
    assert {r.rank: r.clicks for r in usual.ranks} == {"1": 1, "2": 0, "3": 0, "4-5": 1, "6-10": 0, "11+": 1}


def test_search_without_usual_rows_still_has_a_usual_group(session: Session, user: User) -> None:
    groups = service_summary(session, 7, now=NOW).search_groups
    assert [g.tag for g in groups] == [None] and groups[0].success_rate is None and groups[0].median_ms is None


def test_search_attempt_belongs_to_the_period_its_first_search_started_in(session: Session, user: User) -> None:
    """시도는 첫 검색이 기간 안일 때만 넣고, 그 시도의 기간 밖 행까지 읽어 시간·성공을 잰다(docs/metrics.md M3)."""
    start, end = period_bounds(7, NOW)
    other = _other_user(session, "b")

    def search(u: User, at: datetime, key: str, *, click: int | None = None, end_after: float) -> None:
        e = start_search(session, user_id=u.id, query="q", result_count=3, session_key=key, started_at=at)
        finish_search(session, e, clicked_kind="FILE" if click else None, clicked_id=uuid.uuid4() if click else None,
                      clicked_rank=click, ended_at=at + timedelta(seconds=end_after))

    # 기간 시작(한국 0시) 3분 전에 시작해 시작 1분 뒤에 찾은 시도: 앞 기간의 시도
    search(user, start - timedelta(minutes=3), "early", end_after=5)
    search(user, start + timedelta(minutes=1), "early", click=1, end_after=60)
    # 기간 끝 1분 전에 시작해 끝 1분 뒤에 찾은 시도: 이 기간의 시도, 끝 뒤 행까지 읽는다
    search(user, end - timedelta(minutes=1), "late", end_after=5)
    search(user, end + timedelta(minutes=1), "late", click=2, end_after=60)
    # 다른 사람의 같은 session_key(기간 밖)는 남의 시도라 끌어오지 않는다
    search(other, end + timedelta(minutes=5), "late", click=1, end_after=600)
    session.commit()

    s = service_summary(session, 7, now=NOW)
    usual = s.search_groups[0]
    # 행 단위 수는 기간 안 행만(early 둘째 행, late 첫 행)
    assert (s.search_rows, usual.rows, usual.users) == (2, 2, 1)
    assert (usual.attempts, usual.successes, usual.timed_attempts) == (1, 1, 1)
    assert usual.median_ms == 180000  # late: 끝 1분 전 시작 ~ 끝 2분 뒤
    assert {r.rank: r.clicks for r in usual.ranks}["1"] == 1  # 클릭 순위도 행 단위(early 둘째 행)

    # 앞 기간에서는 early가 통째로 들어간다: 시작 3분 전 ~ 시작 2분 뒤
    before = service_summary(session, 7, now=NOW - timedelta(days=7)).search_groups[0]
    assert (before.attempts, before.successes, before.median_ms, before.rows) == (1, 1, 300000, 1)


def test_cost_excludes_reservations_and_counts_unknown_prices(session: Session, world: dict[str, User]) -> None:
    s = service_summary(session, 7, now=NOW)
    p = s.cost_period
    assert (p.calls, p.failed_calls, p.unknown_cost_calls, p.ai_users) == (3, 1, 1, 2)
    assert p.cost_usd == pytest.approx(0.012)
    assert p.active_users == 3  # AI를 쓰지 않은 c도 활동 사용자
    assert p.cost_per_active_user == pytest.approx(0.004)
    assert [(f.feature, f.calls, f.unknown_cost_calls, f.users) for f in p.features] == [
        ("tool.vocab", 2, 1, 1), ("tool.cloze", 1, 0, 1)
    ]
    m = s.cost_month
    assert (m.calls, m.active_users) == (4, 3) and m.cost_usd == pytest.approx(0.512)
    assert m.features[0].feature == "tool.cloze"  # 비용이 큰 도구부터
    # 실물이 있는 파일만: a의 파일 7개(f1~f5, f7, 카드에 놓은 파일) 100바이트씩 + b의 50바이트
    assert (s.storage.bytes, s.storage.files, s.storage.users) == (750, 8, 2)


def test_scope_is_pilot_or_all(session: Session, world: dict[str, User]) -> None:
    """11/20 6번 묶음: pilot이면 파일럿 참가자만. 비용 합계는 범위와 상관없이 실제 지출 그대로, 1인당만 범위를 따른다."""
    with pytest.raises(ValueError):
        service_summary(session, 7, scope="team", now=NOW)
    empty = service_summary(session, 7, scope="pilot", now=NOW)
    assert empty.classification.total.files == 0 and empty.search_rows == 0
    p = empty.cost_period
    assert (p.calls, p.active_users, p.ai_users, p.scope_calls, p.cost_per_active_user) == (3, 0, 0, 0, None)
    assert p.cost_usd == pytest.approx(0.012)

    world["b"].cohort = UserCohort.PILOT
    session.commit()
    s = service_summary(session, 7, scope="pilot", now=NOW)
    assert (s.classification.total.files, s.classification.total.users) == (1, 1)
    assert (s.search_rows, s.search_users) == (1, 1)  # b의 평소 검색 한 행(실험 기록 둘은 빠짐)
    p = s.cost_period
    assert p.cost_usd == pytest.approx(0.012) and p.calls == 3  # 실제 지출 전체
    assert (p.scope_calls, p.ai_users, p.active_users) == (1, 1, 1)
    assert p.scope_cost_usd == pytest.approx(0.002) and p.cost_per_active_user == pytest.approx(0.002)
    assert s.cost_month.scope_cost_usd == pytest.approx(0.502)


def test_all_scope_leaves_out_demo_and_test_accounts(session: Session, world: dict[str, User]) -> None:
    world["b"].cohort = UserCohort.DEMO
    world["c"].cohort = UserCohort.TEST
    session.commit()
    s = service_summary(session, 7, scope="all", now=NOW)
    assert s.classification.total.users == 1 and s.search_users == 1
    p = s.cost_period
    assert (p.active_users, p.ai_users, p.calls) == (1, 1, 3)
    assert p.scope_cost_usd == pytest.approx(0.010) and p.cost_usd == pytest.approx(0.012)


# ---------- API ----------


@pytest.fixture
def api(client: TestClient, tmp_path: Path) -> Iterator[TestClient]:
    fastapi_app.dependency_overrides[get_storage_dir] = lambda: tmp_path
    yield client


def test_summary_api_is_admin_only_and_has_no_personal_rows(
    api: TestClient, anon_client: TestClient, session: Session, user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    course = _course(session, user, "x")
    session.commit()
    assert api.get("/api/metrics/summary").status_code == 403
    monkeypatch.setattr(settings, "ADMIN_EMAILS", TEST_EMAIL)

    # 실제 올리기 경로: 자동 분류 1개, 과목 카드에 직접 놓은 1개(분류 기록 없음)
    for i, extra in enumerate(({}, {"course_id": str(course.id)})):
        content = f"서로 다른 내용 {i}".encode()
        res = api.post("/api/files", files=[("files", (f"비밀필기{i}.txt", content, "text/plain"))], data=extra)
        assert res.status_code == 201, res.text
    api.get("/api/search", params={"q": "비밀검색어", "session_key": "s-1"})

    res = api.get("/api/metrics/summary", params={"days": 30, "scope": "all"})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["days"] == 30 and body["scope"] == "all"
    assert body["classification"]["total"]["files"] == 1 and body["classification"]["total"]["users"] == 1
    assert body["search"]["rows"] == 1 and body["search"]["groups"][0]["attempts"] == 1
    assert body["storage"]["files"] == 2 and body["cost_period"]["active_users"] == 1
    # 사람별 목록·검색어·파일 이름·사용자 번호는 내보내지 않는다
    for secret in ("비밀필기", "비밀검색어", str(user.id), TEST_EMAIL, "s-1"):
        assert secret not in res.text

    assert api.get("/api/metrics/summary?days=5").status_code == 422
    assert api.get("/api/metrics/summary?scope=team").status_code == 422
    # 기본 범위는 파일럿만(11/20 6번 묶음): 팀원인 테스트 사용자의 기록은 빠지고, 뺀 계정 수가 함께 온다
    pilot = api.get("/api/metrics/summary", params={"days": 30}).json()
    assert pilot["scope"] == "pilot" and pilot["excluded"] == {"team": 1, "demo": 0, "test": 0}
    assert pilot["classification"]["total"]["files"] == 0 and pilot["cost_period"]["active_users"] == 0
    assert pilot["storage"]["files"] == 2  # 저장 용량은 범위와 상관없이 실제 사용량
    anon_client.cookies.clear()
    assert anon_client.get("/api/metrics/summary").status_code == 401


def test_summary_counts_reserved_rows_out_of_active_users(session: Session, user: User) -> None:
    """예약 행만 있는 사람은 활동 사용자도 아니다(재사용률 분모와 같은 정의)."""
    session.add(AiUsageLog(user_id=user.id, feature="tool.vocab", provider="t", model="m", cost_usd=Decimal(0),
                           success=False, error="reserved", created_at=utcnow()))
    session.commit()
    p = service_summary(session, 7).cost_period
    assert (p.calls, p.active_users, p.cost_per_active_user) == (0, 0, None)


def test_quality_api_is_admin_only_and_combines_similar_and_ai(
    api: TestClient, anon_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """11/19: 유사 파일 판별 품질과 AI 결과 품질을 한 번에(서비스 전체, 사람별 목록 없음)."""
    assert api.get("/api/metrics/quality").status_code == 403
    monkeypatch.setattr(settings, "ADMIN_EMAILS", TEST_EMAIL)
    body = api.get("/api/metrics/quality", params={"days": 30}).json()
    assert body["days"] == 30
    assert body["similar"]["resolved"] == 0 and body["similar"]["not_similar_rate"] is None
    assert set(body["ai"]["tools"]) == {"vocab", "flowchart", "mindmap", "summary", "quiz", "compare"}
    assert body["ai"]["total"]["artifacts"] == 0
    assert api.get("/api/metrics/quality?days=5").status_code == 422
    anon_client.cookies.clear()
    assert anon_client.get("/api/metrics/quality").status_code == 401


def test_quality_api_uses_the_korean_date_period_and_leaves_out_the_demo_account(
    api: TestClient, session: Session, user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """품질도 재사용률·summary와 같은 기간(오늘 포함 한국 날짜 N일). AI 결과 품질은 시연 계정을 뺀다."""
    monkeypatch.setattr(settings, "ADMIN_EMAILS", TEST_EMAIL)
    monkeypatch.setattr(service_metrics, "utcnow", lambda: NOW)
    start, end = period_bounds(7, NOW)
    assert start == datetime(2026, 11, 12, 15, tzinfo=UTC)  # 한국 11/13 0시
    eve, midnight = start - timedelta(minutes=1), start  # 한국 11/12 23:59, 11/13 00:00
    demo = _other_user(session, "demo")
    demo.display_name = SEED_DEMO_DISPLAY_NAME
    demo.cohort = UserCohort.DEMO  # 11/20 6번 묶음부터 시연 계정은 구분으로 본다
    # 시드가 남기는 표시(external_id가 'demo-'로 시작하는 학기)까지 있어야 시연 계정으로 본다(11/19 검토 3번)
    session.add(Term(user_id=demo.id, source=Source.CANVAS, external_id="demo-t2026-2", name="2026년 2학기", sort_key=20263))
    mine, theirs = _course(session, user, "q"), _course(session, demo, "d")

    def artifact(u: User, course: Course, at: datetime) -> None:
        session.add(Artifact(user_id=u.id, kind="VOCAB", course_id=course.id, title="t", content={"tool": "vocab"},
                             created_at=at))

    artifact(user, mine, eve)  # 전날 23:59(한국): 빠진다
    artifact(user, mine, midnight)  # 당일 0시(한국): 들어간다
    artifact(demo, theirs, midnight + timedelta(hours=1))  # 시연 계정: 빠진다

    f = [_file(session, user, f"쌍{i}.txt") for i in range(8)]

    def pair(a: File, b: File, **kw: object) -> None:
        session.add(SimilarPair(user_id=user.id, file_a_id=a.id, file_b_id=b.id, kind=SimilarKind.SIMILAR, score=0.5,
                                **kw))

    done = {"status": SimilarStatus.RESOLVED, "resolution": SimilarResolution.NOT_SIMILAR}
    pair(f[0], f[1], resolved_at=eve, **done)  # 전날 23:59에 처리: 빠진다
    pair(f[2], f[3], resolved_at=midnight, **done)  # 당일 0시에 처리: 들어간다
    pair(f[4], f[5], created_at=NOW - timedelta(days=60))  # 기간 전에 생겨 지금 열린 쌍: open에 든다
    f[7].superseded_by_id, f[7].supersede_kind = f[6].id, SupersedeKind.BACKUP
    pair(f[6], f[7])  # 한쪽이 백업본이라 정리함에 안 보이는 쌍: open에서 빠진다
    session.commit()

    body = api.get("/api/metrics/quality", params={"days": 7, "scope": "all"}).json()
    assert (body["start"], body["end"]) == (start.isoformat(), end.isoformat())
    assert body["scope"] == "all" and body["excluded"] == {"demo": 1, "test": 0}
    assert body["similar"]["resolved"] == 1 and body["similar"]["open"] == 1
    assert body["ai"]["total"]["artifacts"] == 1
    assert (body["ai"]["since"], body["ai"]["until"]) == (start.isoformat(), end.isoformat())


def test_seed_demo_display_name_matches_the_backend_copy() -> None:
    """백엔드는 scripts를 가져올 수 없어 시연 계정 표시 이름을 따로 둔다. 둘이 같아야 시연 계정이 빠진다."""
    scripts = Path(__file__).resolve().parents[2] / "scripts"
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    import seed_demo

    assert seed_demo.DEMO_DISPLAY_NAME == SEED_DEMO_DISPLAY_NAME
    assert seed_demo.EXT == SEED_DEMO_MARK_PREFIX  # 시드가 학기 external_id에 붙이는 머리말(시연 계정 판정에 씀)
