"""11/20 6번 묶음 검토 고침: 지표 범위 규칙을 모든 칸에서 같게, M3 요약 표와 실험 비교 나누기, 끝난 과제가 뒤에
'찾음'으로 바뀌지 않기, 지워진 파일의 과제 힌트 비우기, 과목이 없는 사용자의 'AI로 과목 찾기'. 합성 데이터만.

범위 규칙(app/domain/services/metric_scope.py, docs/metrics.md '범위'): pilot = 파일럿만, all = 팀원+파일럿,
시연(demo)·시험(test)은 늘 뺀다. 사람 번호가 빈(탈퇴) 행은 행에 구분 사본이 있으면 그것으로, 없으면 뺀다.
"""

from __future__ import annotations

import random
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.classify_ai import get_classify_llm_client
from app.domain.models import (
    AiUsageLog,
    ClassificationMethod,
    Course,
    Feedback,
    FeedbackKind,
    FeedbackStatus,
    File,
    FileOrigin,
    FileText,
    SearchEvent,
    SearchTask,
    SearchTaskStatus,
    Source,
    User,
    UserCohort,
)
from app.domain.services import search_tasks as svc
from app.domain.services.classify_ai import CLASSIFY_FEATURE, NO_COURSES, SUGGESTED_EVENT, ai_classify_metric
from app.domain.services.feedback import feedback_summary, submit_feedback
from app.domain.services.metric_scope import cohort_in_scope
from app.domain.services.metrics import finish_search, log_event, record_classification, start_search
from app.domain.services.pricing import pricing_summary, record_response, record_shown
from app.domain.services.search_experiment import experiment_summary
from app.domain.services.service_metrics import period_bounds, search_metric
from app.integrations.llm.fake import FakeLlmClient
from app.main import app as fastapi_app

NOW = datetime(2026, 11, 19, 3, 0, tzinfo=UTC)  # 한국 11/19 12:00
AT = NOW - timedelta(hours=1)
COHORTS = (UserCohort.TEAM, UserCohort.PILOT, UserCohort.DEMO, UserCohort.TEST)
SENTENCES = [
    "스택은 마지막에 넣은 자료를 가장 먼저 꺼내는 구조라서 되돌리기 기능에 알맞다.",
    "큐는 먼저 들어온 손님을 먼저 내보내므로 프린터 대기열을 흉내 내기에 좋다.",
    "이진 탐색 트리는 왼쪽 자식이 작고 오른쪽 자식이 크다는 규칙을 지킨다.",
]


def _people(session: Session) -> dict[UserCohort, User]:
    out = {}
    for c in COHORTS:
        u = User(display_name=f"합성-{c.value}", email=f"{c.value}-{uuid.uuid4().hex[:6]}@example.com", cohort=c)
        session.add(u)
        out[c] = u
    session.flush()
    return out


def _file(session: Session, user: User, text: str = "본문", *, created: datetime = AT) -> File:
    f = File(user_id=user.id, origin=FileOrigin.USER_UPLOAD, source=Source.MANUAL, filename=f"{uuid.uuid4().hex[:6]}.txt",
             size_bytes=len(text.encode()), storage_key=f"k/{uuid.uuid4()}", created_at=created)
    session.add(f)
    session.flush()
    session.add(FileText(file_id=f.id, method="text", text=text, char_count=len(text)))
    session.flush()
    return f


# ---------------------------------------------------------------------------
# 범위 규칙
# ---------------------------------------------------------------------------


def test_cohort_in_scope_follows_the_one_rule() -> None:
    assert cohort_in_scope("pilot", "pilot") and not cohort_in_scope("team", "pilot")
    assert cohort_in_scope("team", "all") and cohort_in_scope(UserCohort.PILOT, "all")
    for scope in ("pilot", "all"):
        assert not cohort_in_scope("demo", scope) and not cohort_in_scope("test", scope)
        assert not cohort_in_scope(None, scope)  # 구분을 모르는 행(탈퇴, 사본 없음)은 뺀다
    with pytest.raises(ValueError):
        cohort_in_scope("pilot", "team")


def test_feedback_all_scope_drops_demo_and_test_and_keeps_tombstones_by_copy(session: Session) -> None:
    people = _people(session)
    for u in people.values():
        submit_feedback(session, u, kind=FeedbackKind.SUGGESTION, body=f"{u.cohort} 의견", now=AT)
    # 탈퇴해 사람 번호가 빈 글: 보낸 때 구분 사본(pilot, demo)으로 가른다
    for c in (UserCohort.PILOT, UserCohort.DEMO):
        session.add(Feedback(user_id=None, cohort=c, kind=FeedbackKind.BUG, body="탈퇴한 사람 의견",
                             status=FeedbackStatus.NEW, created_at=AT))
    session.commit()
    start, end = period_bounds(7, NOW)

    every = feedback_summary(session, scope="all", start=start, end=end)
    assert every["received"] == 3 and every["unseen"] == 3 and every["users"] == 2
    assert sorted(r["cohort"] for r in every["recent"]) == ["pilot", "pilot", "team"]
    pilot = feedback_summary(session, scope="pilot", start=start, end=end)
    assert pilot["received"] == 2 and pilot["users"] == 1
    assert {r["cohort"] for r in pilot["recent"]} == {"pilot"}


def test_pricing_all_scope_drops_demo_test_and_tombstones(session: Session) -> None:
    people = _people(session)
    for u in people.values():
        record_shown(session, u, "settings", now=AT)
        record_response(session, u, plan="lite", answer="yes", where="settings", now=AT)
    event = log_event(session, "price.response", user_id=None, props={"plan": "lite", "answer": "no", "where": "settings"})
    event.created_at = AT  # 탈퇴 기록: 구분 사본이 없어 범위에서 빠진다
    session.commit()
    start, end = period_bounds(7, NOW)

    every = pricing_summary(session, scope="all", start=start, end=end)
    assert (every["shown_users"], every["responded_users"], every["yes_users"]) == (2, 2, 2)
    pilot = pricing_summary(session, scope="pilot", start=start, end=end)
    assert (pilot["shown_users"], pilot["responded_users"]) == (1, 1)


def test_classify_ai_metric_all_scope_drops_demo_test_and_tombstones(session: Session) -> None:
    people = _people(session)
    for u in [*people.values(), None]:
        session.add(AiUsageLog(user_id=u.id if u else None, feature=CLASSIFY_FEATURE, provider="test", model="m",
                               cost_usd=None, success=True, created_at=AT))
        if u is not None:
            f = _file(session, u)
            e = record_classification(session, user_id=u.id, method=ClassificationMethod.AI, file_id=f.id)
            e.created_at = AT
        log = log_event(session, SUGGESTED_EVENT, user_id=u.id if u else None,
                        props={"unknown": False, "evidence_found": True, "week": True})
        log.created_at = AT
    session.commit()
    start, end = period_bounds(7, NOW)

    every = ai_classify_metric(session, start, end, scope="all")
    assert (every.calls, every.users, every.files, every.suggestions) == (2, 2, 2, 2)
    pilot = ai_classify_metric(session, start, end, scope="pilot")
    assert (pilot.calls, pilot.users, pilot.files, pilot.suggestions) == (1, 1, 1, 1)


def _row(session: Session, user: User | None, *, tag: str | None = None, filters: dict[str, Any] | None = None,
         success: bool = True, key: str | None = None) -> SearchEvent:
    e = SearchEvent(user_id=user.id if user else None, query="", result_count=1, filters=filters or {},
                    experiment_tag=tag, session_key=key, started_at=AT, ended_at=AT + timedelta(seconds=20),
                    elapsed_ms=20000, success=success)
    session.add(e)
    return e


def test_experiment_all_scope_drops_demo_test_and_reads_tombstone_copies(session: Session) -> None:
    people = _people(session)
    for u in people.values():
        _row(session, u)  # 평소 검색
        _row(session, u, tag=svc.TASK_TAG, key=f"m3-task-{u.cohort}",
             filters={"task": "start", "cohort": str(u.cohort), "outcome": "found"})
    # 탈퇴한 사람의 평소 검색: 평소 검색은 지금 users.cohort로만 가르므로 행에 구분이 있어도 뺀다(실제 탈퇴 경로는
    # test_withdraw_experiment_fix6c.py)
    _row(session, None, filters={"cohort": "pilot"})
    _row(session, None, tag=svc.TASK_TAG, key="m3-task-gone",  # 탈퇴한 파일럿의 과제: 사본으로 센다
         filters={"task": "start", "cohort": "pilot", "outcome": "gave_up"}, success=False)
    _row(session, None, tag=svc.TASK_TAG, key="m3-task-gone-demo",
         filters={"task": "start", "cohort": "demo", "outcome": "found"})
    admin = people[UserCohort.TEAM]
    _row(session, admin, tag=svc.GDRIVE_TAG, filters={"observed": True, "cohort": "pilot", "batch": "b1"})
    _row(session, admin, tag=svc.GDRIVE_TAG, filters={"observed": True, "cohort": "demo", "batch": "b2"})
    session.commit()

    every = {g.group: g for g in experiment_summary(session, 7, "all", now=NOW).groups}
    assert (every["usual"].tasks, every["usual"].people) == (2, 2)
    assert (every["m3-task"].tasks, every["m3-task"].successes) == (3, 2)
    assert every["m3-task"].outcomes == {"found": 2, "gave_up": 1, "timeout": 0}
    # 사람 번호도 익명 키(filters.anon)도 없는 탈퇴 과제는 시도 수에는 넣고 사람 수에서는 뺀다
    assert every["m3-task"].people == 2
    assert every["m3-gdrive"].tasks == 1
    pilot = {g.group: g for g in experiment_summary(session, 7, "pilot", now=NOW).groups}
    assert (pilot["usual"].tasks, pilot["m3-task"].tasks, pilot["m3-gdrive"].tasks) == (1, 2, 1)


# ---------------------------------------------------------------------------
# M3 요약 표는 탐색 실험 기록을 세지 않는다
# ---------------------------------------------------------------------------


def test_summary_m3_table_leaves_experiment_rows_to_the_comparison(session: Session) -> None:
    people = _people(session)
    admin, pilot = people[UserCohort.TEAM], people[UserCohort.PILOT]
    svc.add_gdrive(session, admin, "pilot", [svc.GdriveTask(True, 30), svc.GdriveTask(False, 90)], now=AT)
    _row(session, pilot, tag=svc.TASK_TAG, key="m3-task-p", filters={"task": "start", "cohort": "pilot"})
    _row(session, pilot)
    session.commit()
    start, end = period_bounds(7, NOW)
    for scope in ("pilot", "all"):
        groups, rows, users = search_metric(session, start, end, scope)
        assert [g.tag for g in groups] == [None]
        assert (rows, users, groups[0].rows, groups[0].zero_result_rows) == (1, 1, 1, 0)
    # 실험 비교는 같은 기록을 filters.cohort로 센다
    compare = {g.group: g for g in experiment_summary(session, 7, "pilot", now=NOW).groups}
    assert compare["m3-gdrive"].tasks == 2 and compare["m3-task"].tasks == 1


# ---------------------------------------------------------------------------
# 끝난 과제는 뒤에 '찾음'으로 바뀌지 않는다
# ---------------------------------------------------------------------------


def _batch(session: Session, user: User) -> list[SearchTask]:
    for s in SENTENCES:
        _file(session, user, s + "\n" + s, created=NOW - timedelta(days=3))
    session.commit()
    return svc.start_batch(session, user, NOW, random.Random(1))


def _task_search(session: Session, user: User, at: datetime) -> SearchEvent:
    tags = svc.search_tags(session, user.id, None)
    return start_search(session, user_id=user.id, query="스택", result_count=3, started_at=at, **tags)  # type: ignore[arg-type]


def test_click_after_give_up_does_not_turn_the_task_into_found(session: Session, user: User) -> None:
    user.cohort = UserCohort.PILOT
    tasks = _batch(session, user)
    first = tasks[0]
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(svc, "utcnow", lambda: NOW + timedelta(seconds=10))
        row = _task_search(session, user, NOW + timedelta(seconds=10))
    assert row.experiment_tag == svc.TASK_TAG and row.target_id == first.file_id
    svc.give_up(session, user, first.id, NOW + timedelta(minutes=2))
    session.commit()
    # 과제가 끝나면 누르지 않은 과제 검색도 같은 시각에 닫힌다. 검색 결과 클릭(click_result)은 끝난 행을 다시 채우지 않는다
    assert row.ended_at == NOW + timedelta(minutes=2) and row.success is False
    assert svc.note_file_opened(session, user.id, first.file_id, NOW + timedelta(minutes=3)) is False

    # 고치기 전 기록(포기 뒤 클릭으로 검색 행이 성공이 된 것)도 집계에서 찾음으로 세지 않는다
    finish_search(session, row, clicked_kind="FILE", clicked_id=first.file_id, ended_at=NOW + timedelta(minutes=3))
    session.commit()
    assert row.success is True
    g = {x.group: x for x in experiment_summary(session, 7, "pilot", now=NOW + timedelta(minutes=4)).groups}["m3-task"]
    assert (g.tasks, g.successes) == (1, 0)
    assert g.outcomes == {"found": 0, "gave_up": 1, "timeout": 0}
    assert g.success_median_ms is None


def test_click_during_the_task_still_counts_as_found(session: Session, user: User) -> None:
    user.cohort = UserCohort.PILOT
    tasks = _batch(session, user)
    first, second = tasks[0], tasks[1]
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(svc, "utcnow", lambda: NOW + timedelta(seconds=5))
        other = _task_search(session, user, NOW + timedelta(seconds=5))
        hit = _task_search(session, user, NOW + timedelta(seconds=10))
    finish_search(session, hit, clicked_kind="FILE", clicked_id=first.file_id, ended_at=NOW + timedelta(seconds=30))
    session.commit()
    assert svc.note_file_opened(session, user.id, first.file_id, NOW + timedelta(seconds=30)) is True
    assert first.status == SearchTaskStatus.FOUND
    assert other.ended_at == NOW + timedelta(seconds=30) and other.success is False  # 누르지 않은 검색은 닫힘
    assert second.status == SearchTaskStatus.WAITING
    g = {x.group: x for x in experiment_summary(session, 7, "pilot", now=NOW + timedelta(minutes=1)).groups}["m3-task"]
    assert (g.tasks, g.successes, g.outcomes["found"]) == (1, 1, 1)


def test_timeout_then_click_is_not_found(session: Session, user: User) -> None:
    user.cohort = UserCohort.PILOT
    first = _batch(session, user)[0]
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(svc, "utcnow", lambda: NOW + timedelta(seconds=10))
        row = _task_search(session, user, NOW + timedelta(seconds=10))
    session.commit()
    later = NOW + svc.TASK_LIMIT + timedelta(minutes=1)
    svc.sweep(session, user.id, later)  # 시간 초과로 정리하면서 과제 검색도 마감 시각에 닫힌다
    assert first.status == SearchTaskStatus.TIMEOUT and row.ended_at == NOW + svc.TASK_LIMIT and row.success is False
    g = {x.group: x for x in experiment_summary(session, 7, "pilot", now=later).groups}["m3-task"]
    assert (g.tasks, g.successes, g.outcomes["timeout"]) == (1, 0, 1)


def test_task_whose_file_was_deleted_loses_its_hint(session: Session, user: User) -> None:
    tasks = _batch(session, user)
    first, second = tasks[0], tasks[1]
    assert second.hint
    svc.note_file_opened(session, user.id, first.file_id, NOW + timedelta(seconds=20))  # 찾음으로 끝난 과제
    assert first.status == SearchTaskStatus.FOUND and first.hint
    # 파일을 지우면 과제의 파일 번호가 비워진다(외래 키 SET NULL과 같은 상태)
    first.file_id = None
    second.file_id = None
    session.commit()
    svc.sweep(session, user.id, NOW + timedelta(minutes=1))
    session.commit()
    assert second.status == SearchTaskStatus.CANCELLED and second.hint == ""
    assert first.status == SearchTaskStatus.FOUND and first.hint == ""  # 이미 끝난 과제도 힌트를 남기지 않는다
    assert tasks[2].hint  # 파일이 남은 과제는 그대로


# ---------------------------------------------------------------------------
# 과목이 없는 사용자의 'AI로 과목 찾기'
# ---------------------------------------------------------------------------


@pytest.fixture
def fake_ai() -> Iterator[FakeLlmClient]:
    fake = FakeLlmClient(provider="anthropic", model="claude-haiku-5-5",
                         reply='{"course": "모름", "week": 0, "evidence": ""}', input_tokens=10, output_tokens=5)
    fastapi_app.dependency_overrides[get_classify_llm_client] = lambda: fake
    yield fake
    fastapi_app.dependency_overrides.pop(get_classify_llm_client, None)


def test_status_says_how_many_courses_and_no_course_user_gets_a_plain_message(
    client: TestClient, session: Session, user: User, fake_ai: FakeLlmClient,
) -> None:
    body = "이번 시간에는 스택과 큐를 배운다. 스택은 LIFO 구조이고 push와 pop 연산을 쓴다."
    f = _file(session, user, body)
    session.commit()
    status = client.get("/api/classify-ai/status").json()
    assert status["enabled"] is True and status["courses"] == 0
    res = client.post(f"/api/files/{f.id}/ai-suggest")
    assert res.status_code == 400 and res.json()["detail"]["message"] == NO_COURSES
    assert "추가해" not in NO_COURSES  # 과목을 직접 만드는 화면이 없으니 따를 수 없는 안내는 하지 않는다
    assert fake_ai.calls == []
    assert session.scalar(sa.select(sa.func.count()).select_from(AiUsageLog)) == 0  # 호출·예약 없음

    session.add(Course(user_id=user.id, source=Source.MANUAL, name="직접 만든 과목"))
    session.commit()
    assert client.get("/api/classify-ai/status").json()["courses"] == 1
