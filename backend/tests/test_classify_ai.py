"""확신 낮은 파일만 AI로 과목 찾기(11/20 6번 묶음, 후보 23): app/domain/services/classify_ai.py, app/api/classify_ai.py.

가짜 LLM(과금·네트워크 없음), 합성 데이터만.
"""

from __future__ import annotations

import json
import sys
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.classify_ai import get_classify_llm_client
from app.config import settings
from app.domain.models import (
    AiUsageLog,
    ClassificationEvent,
    ClassificationMethod,
    Course,
    CourseModule,
    File,
    FileOrigin,
    FileText,
    Season,
    Source,
    Term,
    User,
    UserCohort,
)
from app.domain.services.ai_tools import quota_state
from app.domain.services.classify_ai import (
    CLASSIFY_FEATURE,
    SEND_CHARS,
    UNKNOWN,
    ClassifyAiError,
    CourseOption,
    build_request,
    evidence_in,
    load_options,
    max_call_chars,
    parse_answer,
)
from app.domain.services.metrics import classification_summary, record_classification
from app.domain.services.service_metrics import classification_metric
from app.integrations.llm.fake import FakeLlmClient
from app.integrations.llm.usage import find_price, load_price_table
from app.main import app as fastapi_app
from tests.conftest import TEST_EMAIL

BODY = "이번 시간에는 스택과 큐를 배운다. 스택은 LIFO 구조이고 push와 pop 연산을 쓴다. " * 3


def _reply(course: str = "C1", week: int = 3, evidence: str = "스택은 LIFO 구조이고") -> str:
    return json.dumps({"course": course, "week": week, "evidence": evidence}, ensure_ascii=False)


@pytest.fixture
def ai() -> Iterator[FakeLlmClient]:
    fake = FakeLlmClient(provider="anthropic", model="claude-haiku-5-5", reply=_reply(), input_tokens=1200, output_tokens=80)
    fastapi_app.dependency_overrides[get_classify_llm_client] = lambda: fake
    yield fake
    fastapi_app.dependency_overrides.pop(get_classify_llm_client, None)


@pytest.fixture
def world(session: Session, user: User) -> dict[str, Any]:
    """이번 학기(2026-2) 과목 둘(자료구조에는 주차 모듈), 지난 학기 과목 하나, 분류 못 한 파일 하나."""
    now = datetime.now(UTC)
    old = Term(user_id=user.id, source=Source.CANVAS, external_id="t1", name="2025년 2학기", year=2025, season=Season.FALL,
               sort_key=20253, start_at=now - timedelta(days=400), end_at=now - timedelta(days=300))
    cur = Term(user_id=user.id, source=Source.CANVAS, external_id="t2", name="2026년 2학기", year=2026, season=Season.FALL,
               sort_key=20263, start_at=now - timedelta(days=30))
    session.add_all([old, cur])
    session.flush()
    ds = Course(user_id=user.id, term_id=cur.id, source=Source.CANVAS, external_id="ds", name="자료구조 01분반",
                course_code="자료구조 01분반", lms_state="available")
    net = Course(user_id=user.id, term_id=cur.id, source=Source.CANVAS, external_id="net", name="컴퓨터네트워크 02분반",
                 course_code="컴퓨터네트워크 02분반", lms_state="available")
    past = Course(user_id=user.id, term_id=old.id, source=Source.CANVAS, external_id="past", name="이산수학 01분반",
                  course_code="이산수학 01분반", lms_state="completed")
    session.add_all([ds, net, past])
    session.flush()
    session.add(CourseModule(course_id=ds.id, name="3주차 스택과 큐", week_no=3, position=3))
    f = File(user_id=user.id, origin=FileOrigin.USER_UPLOAD, source=Source.MANUAL, filename="비밀이름_필기.txt",
             storage_key="uploads/x/a.txt")
    session.add(f)
    session.flush()
    session.add(FileText(file_id=f.id, method="text", text=BODY, char_count=len(BODY)))
    rule = record_classification(session, user_id=user.id, method=ClassificationMethod.RULE_SIMILARITY, file_id=f.id)
    session.commit()
    return {"ds": ds, "net": net, "past": past, "file": f, "rule": rule, "cur": cur}


# ---------------------------------------------------------------------------
# 지시문·결과 꼴·결과 검사(순수 함수)
# ---------------------------------------------------------------------------


def test_request_lists_only_given_courses_and_sends_head_only() -> None:
    a, b = CourseOption(uuid.uuid4(), "자료구조", "2026년 2학기", ((3, "3주차 스택과 큐"),)), CourseOption(uuid.uuid4(), "네트워크")
    head = "가" * SEND_CHARS
    system, prompt, schema, keys = build_request(head, [a, b])
    assert list(keys) == ["C1", "C2"] and keys["C1"] is a
    assert schema["properties"]["course"]["enum"] == ["C1", "C2", UNKNOWN]
    assert schema["properties"]["week"]["enum"][0] == 0 and schema["additionalProperties"] is False
    assert set(schema["required"]) == {"course", "week", "evidence"}
    assert "C1: 자료구조 (2026년 2학기)" in prompt and "3주차: 3주차 스택과 큐" in prompt and head in prompt
    assert UNKNOWN in system and "그대로" in system


def test_parse_answer_filters_out_of_list_and_checks_evidence() -> None:
    a = CourseOption(uuid.uuid4(), "자료구조")
    keys = {"C1": a}
    head = "스택은 LIFO\n구조이고, push와 pop"
    ok = parse_answer(_reply("C1", 3, "스택은 LIFO 구조이고"), keys, head)
    assert (ok.course_id, ok.week_no, ok.evidence_found, ok.unknown) == (a.id, 3, True, False)
    made_up = parse_answer(_reply("C1", 25, "큐는 FIFO 구조"), keys, head)
    assert made_up.course_id == a.id and made_up.week_no is None and made_up.evidence_found is False
    outside = parse_answer(_reply("C9", 3, "스택"), keys, head)
    assert outside.unknown and outside.week_no is None and outside.evidence == ""
    assert parse_answer(_reply(UNKNOWN, 0, ""), keys, head).unknown
    assert not evidence_in("", head) and not evidence_in(" . ", head) and evidence_in("PUSH와 POP", head)
    with pytest.raises(ClassifyAiError):
        parse_answer("형식이 아님", keys, head)


def test_options_are_this_term_courses_with_weeks(session: Session, user: User, world: dict[str, Any]) -> None:
    manual = Course(user_id=user.id, source=Source.MANUAL, name="직접 만든 과목")
    session.add(manual)
    session.commit()
    options = load_options(session, user)
    names = [o.name for o in options]
    assert names == ["자료구조 01분반", "컴퓨터네트워크 02분반", "직접 만든 과목"]  # 이번 학기 먼저, 지난 학기 과목은 빠짐
    assert options[0].weeks == ((3, "3주차 스택과 큐"),) and options[0].term_name == "2026년 2학기"


def test_haiku_price_and_client_without_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    price = find_price(load_price_table(), "anthropic", "claude-haiku-5-5")
    assert price is not None and price.input_usd_per_mtok == Decimal("0.10") and price.output_usd_per_mtok == Decimal("0.50")
    monkeypatch.setattr(settings, "LLM_PROVIDER", "anthropic")
    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "test-key")
    client = get_classify_llm_client()
    assert client is not None and client.model == "claude-haiku-5-5" and client.fallback is False  # type: ignore[attr-defined]
    monkeypatch.setattr(settings, "LLM_PROVIDER", "none")
    assert get_classify_llm_client() is None


def test_anthropic_client_can_skip_fallback() -> None:
    from tests.test_anthropic_client import _msg, _Sdk

    from app.integrations.llm.anthropic_client import AnthropicLlmClient

    sdk = _Sdk(_msg(model="claude-haiku-5-5"))
    AnthropicLlmClient("key", "claude-haiku-5-5", client=sdk, fallback=False).complete("p", effort="low")
    assert "fallbacks" not in sdk.kwargs and "betas" not in sdk.kwargs and sdk.kwargs["output_config"] == {"effort": "low"}


# ---------------------------------------------------------------------------
# API: 제안, 기록, 확정
# ---------------------------------------------------------------------------


def test_suggest_sends_head_and_courses_records_cost_and_event(
    client: TestClient, session: Session, world: dict[str, Any], ai: FakeLlmClient
) -> None:
    f = world["file"]
    res = client.post(f"/api/files/{f.id}/ai-suggest")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["course_id"] == str(world["ds"].id) and body["course_name"] == "자료구조 01분반" and body["week_no"] == 3
    assert body["evidence_found"] is True and body["unknown"] is False and body["sent_chars"] == len(BODY)
    assert body["used_today"] == 1 and body["daily_limit"] == settings.CLASSIFY_AI_DAILY
    call = ai.calls[0]
    assert call["effort"] == "low" and call["json_schema"]["properties"]["course"]["enum"] == ["C1", "C2", UNKNOWN]
    assert "비밀이름" not in call["prompt"] and "이산수학" not in call["prompt"]  # 파일 이름·지난 학기 과목은 보내지 않음
    logs = session.scalars(sa.select(AiUsageLog)).all()
    assert [(r.feature, r.model, r.success) for r in logs] == [(CLASSIFY_FEATURE, "claude-haiku-5-5", True)]  # 예약 행은 지워짐
    assert logs[0].cost_usd == Decimal("0.000160")  # 1200 x 0.10 + 80 x 0.50 (100만 토큰당)
    session.refresh(f)
    assert f.course_id is None  # 제안일 뿐 자리는 그대로
    ai_event = session.get(ClassificationEvent, uuid.UUID(body["event_id"]))
    assert ai_event is not None and ai_event.method == ClassificationMethod.AI and ai_event.decided_at is None
    assert ai_event.suggested_course_id == world["ds"].id and ai_event.suggested_week == 3


def test_accepting_ai_suggestion_decides_both_records(
    client: TestClient, session: Session, user: User, world: dict[str, Any], ai: FakeLlmClient
) -> None:
    f = world["file"]
    sid = client.post(f"/api/files/{f.id}/ai-suggest").json()["event_id"]
    res = client.patch(f"/api/files/{f.id}", json={"course_id": str(world["ds"].id), "week_no": 3})
    assert res.status_code == 200
    ai_event = session.get(ClassificationEvent, uuid.UUID(sid))
    rule = session.get(ClassificationEvent, world["rule"].id)
    assert ai_event.accepted is True and ai_event.final_course_id == world["ds"].id  # type: ignore[union-attr]
    assert rule.accepted is False and rule.final_course_id == world["ds"].id and rule.decided_at is not None  # type: ignore[union-attr]
    # 규칙 분류 수정률은 규칙 기록만, AI 제안 수정률은 따로
    assert classification_summary(session, user.id)["corrected"] == 1
    ai_summary = classification_summary(session, user.id, ClassificationMethod.AI)
    assert ai_summary["total"] == 1 and ai_summary["confirmed"] == 1 and ai_summary["corrected"] == 0
    now = datetime.now(UTC)
    m2 = classification_metric(session, now - timedelta(days=1), now + timedelta(days=1))
    assert m2.total.files == 1 and m2.total.corrected == 1 and m2.rows == 1


def test_choosing_other_course_counts_as_ai_correction(
    client: TestClient, session: Session, world: dict[str, Any], ai: FakeLlmClient
) -> None:
    f = world["file"]
    sid = client.post(f"/api/files/{f.id}/ai-suggest").json()["event_id"]
    client.patch(f"/api/files/{f.id}", json={"course_id": str(world["net"].id), "week_no": None})
    assert session.get(ClassificationEvent, uuid.UUID(sid)).accepted is False  # type: ignore[union-attr]


def test_unknown_and_missing_evidence(client: TestClient, world: dict[str, Any], ai: FakeLlmClient) -> None:
    f = world["file"]
    ai.reply = _reply("C2", 0, "라우팅 테이블을 갱신한다")
    body = client.post(f"/api/files/{f.id}/ai-suggest").json()
    assert body["course_id"] == str(world["net"].id) and body["week_no"] is None and body["evidence_found"] is False
    ai.reply = _reply(UNKNOWN, 0, "")
    body = client.post(f"/api/files/{f.id}/ai-suggest").json()
    assert body["unknown"] is True and body["course_id"] is None


def test_only_unclassified_or_low_confidence_files(
    client: TestClient, session: Session, user: User, world: dict[str, Any], ai: FakeLlmClient
) -> None:
    def placed(confidence: float | None, *, text: str = BODY, event: bool = True) -> File:
        g = File(user_id=user.id, origin=FileOrigin.USER_UPLOAD, source=Source.MANUAL, filename="a.txt",
                 course_id=world["ds"].id, storage_key="uploads/x/b.txt")
        session.add(g)
        session.flush()
        session.add(FileText(file_id=g.id, method="text", text=text, char_count=len(text)))
        if event:
            record_classification(session, user_id=user.id, method=ClassificationMethod.RULE_SIMILARITY, file_id=g.id,
                                  suggested_course_id=world["ds"].id, confidence=confidence)
        session.commit()
        return g

    assert client.post(f"/api/files/{placed(0.9).id}/ai-suggest").status_code == 400
    assert client.post(f"/api/files/{placed(None, event=False).id}/ai-suggest").status_code == 400  # 직접 놓은 파일
    assert client.post(f"/api/files/{placed(0.3, text='  ').id}/ai-suggest").status_code == 400  # 본문 없음
    assert client.post(f"/api/files/{placed(0.3).id}/ai-suggest").status_code == 200
    other = User(display_name="남", email="other@example.com")
    session.add(other)
    session.commit()
    world["file"].user_id = other.id
    session.commit()
    assert client.post(f"/api/files/{world['file'].id}/ai-suggest").status_code == 404
    assert len(ai.calls) == 1


def test_daily_limit_is_separate_from_ai_tools(
    client: TestClient, session: Session, user: User, world: dict[str, Any], ai: FakeLlmClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "CLASSIFY_AI_DAILY", 2)
    now = datetime.now(UTC)
    for _ in range(5):  # AI 도구 호출은 이 기능의 하루 횟수에 들어가지 않는다
        session.add(AiUsageLog(user_id=user.id, feature="tool.vocab", provider="anthropic", model="claude-opus-5-5",
                               input_tokens=0, output_tokens=0, cost_usd=Decimal("0"), success=True, created_at=now))
    session.commit()
    f = world["file"]
    assert client.post(f"/api/files/{f.id}/ai-suggest").status_code == 200
    assert client.post(f"/api/files/{f.id}/ai-suggest").status_code == 200
    res = client.post(f"/api/files/{f.id}/ai-suggest")
    assert res.status_code == 429 and "AI 과목 찾기 2회" in res.json()["detail"]["message"] and len(ai.calls) == 2
    st = client.get("/api/classify-ai/status").json()
    assert st["used_today"] == 2 and st["daily_limit"] == 2 and "AI 과목 찾기" in st["blocked_reason"]
    # 거꾸로 AI 도구의 하루 횟수에도 이 기능은 들어가지 않는다
    assert quota_state(session, user, daily_limit=20, monthly_budget_usd=20.0).used_today == 5


def test_monthly_budget_is_shared(client: TestClient, session: Session, world: dict[str, Any], ai: FakeLlmClient) -> None:
    other = User(display_name="다른 학생", email="spender@example.com")
    session.add(other)
    session.flush()
    session.add(AiUsageLog(user_id=other.id, feature="tool.summary", provider="anthropic", model="claude-opus-5-5",
                           input_tokens=0, output_tokens=0, cost_usd=Decimal("15.0"), success=True,
                           created_at=datetime.now(UTC)))
    session.commit()
    res = client.post(f"/api/files/{world['file'].id}/ai-suggest")
    assert res.status_code == 429 and "사용량을 다 썼습니다" in res.json()["detail"]["message"] and ai.calls == []


def test_disabled_and_failure(client: TestClient, session: Session, world: dict[str, Any], ai: FakeLlmClient) -> None:
    from app.integrations.llm.base import LlmError

    ai.error = LlmError("연결 실패", usage_known=False)
    res = client.post(f"/api/files/{world['file'].id}/ai-suggest")
    assert res.status_code == 502
    rows = session.scalars(sa.select(AiUsageLog)).all()
    assert [(r.feature, r.success) for r in rows] == [(CLASSIFY_FEATURE, False)]  # 실패도 기록, 예약 행은 지움
    assert session.scalar(sa.select(sa.func.count()).select_from(ClassificationEvent).where(
        ClassificationEvent.method == ClassificationMethod.AI)) == 0
    fastapi_app.dependency_overrides[get_classify_llm_client] = lambda: None
    assert client.post(f"/api/files/{world['file'].id}/ai-suggest").status_code == 503
    assert client.get("/api/classify-ai/status").json()["enabled"] is False


def test_classify_failures_count_at_the_classify_ceiling_not_the_tool_ceiling(
    client: TestClient, session: Session, user: User, world: dict[str, Any], ai: FakeLlmClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """11/20 2차 검토: 비용을 모르는 과목 찾기 실패를 AI 도구 한 번의 최대치($0.80)로 세어, 장애 중 19번 실패하면
    시연 몫 밖의 예산($15)을 넘어 AI 학습 도구까지 막혔다. 지금은 과목 찾기 한 번의 최대치로 센다."""
    from app.domain.services.ai_tools import MAX_INPUT_CHARS, _worst_prices
    from app.domain.services.classify_ai import MAX_OUTPUT, max_call_cost
    from app.integrations.llm.base import LlmError

    monkeypatch.setattr(settings, "CLASSIFY_AI_DAILY", 30)
    monkeypatch.setattr(settings, "AI_MONTHLY_BUDGET_USD", 20.0)
    monkeypatch.setattr(settings, "AI_DEMO_RESERVE_USD", 5.0)
    ai.error = LlmError("과부하", usage_known=False)
    f = world["file"]
    for _ in range(30):  # 하루 상한까지 모두 실패
        assert client.post(f"/api/files/{f.id}/ai-suggest").status_code == 502
    res = client.post(f"/api/files/{f.id}/ai-suggest")
    assert res.status_code == 429 and "AI 과목 찾기 30회" in res.json()["detail"]["message"]  # 예산이 아니라 하루 횟수
    rows = session.scalars(sa.select(AiUsageLog)).all()
    assert len(rows) == 30 and all(r.cost_usd is None and r.feature == CLASSIFY_FEATURE for r in rows)
    worst_in, worst_out = _worst_prices()
    one = max_call_cost(worst_in, worst_out)
    tool_one = (Decimal(MAX_INPUT_CHARS) * worst_in + Decimal(20_000) * worst_out) / Decimal(1_000_000)
    assert one < tool_one
    assert one == (Decimal(max_call_chars()) * worst_in + Decimal(MAX_OUTPUT) * worst_out) / Decimal(1_000_000)
    q = quota_state(session, user, daily_limit=20, monthly_budget_usd=20.0, reserve_usd=5.0)
    assert q.spent_month_usd == pytest.approx(float(one * 30)) and q.unknown_cost_calls == 30
    assert q.blocked_reason is None  # AI 학습 도구는 막히지 않는다
    # 평가 스크립트 기록(classify.eval)도 같은 어림, AI 도구의 모르는 실패는 그대로 도구 최대치
    now = datetime.now(UTC)
    for feature in ("classify.eval", "tool.vocab"):
        session.add(AiUsageLog(user_id=None, feature=feature, provider="anthropic", model="m", input_tokens=0,
                               output_tokens=0, cost_usd=None, success=False, error="LlmError", created_at=now))
    session.commit()
    q2 = quota_state(session, user, daily_limit=20, monthly_budget_usd=20.0, reserve_usd=5.0)
    assert q2.spent_month_usd == pytest.approx(float(one * 31 + tool_one))


def test_max_call_chars_bounds_the_widest_real_list(session: Session, user: User) -> None:
    """한 호출의 최대 글자 수는 칸 길이 상한을 넘는 이름, 많은 과목·주차를 넣어도 실제 지시문보다 작지 않다."""
    long_term = Term(user_id=user.id, source=Source.CANVAS, external_id="tl", name="학" * 300, year=2026,
                     season=Season.FALL, sort_key=20263, start_at=datetime.now(UTC) - timedelta(days=10))
    session.add(long_term)
    session.flush()
    for n in range(40):
        c = Course(user_id=user.id, term_id=long_term.id, source=Source.CANVAS, external_id=f"c{n}", name="과" * 400,
                   course_code=f"c{n}", lms_state="available")
        session.add(c)
        session.flush()
        for w in range(25):
            session.add(CourseModule(course_id=c.id, name="주" * 200, week_no=w + 1, position=w))
    session.commit()
    options = load_options(session, user)
    system, prompt, _, _ = build_request("가" * SEND_CHARS, options)
    assert len(options) == 30 and len(system) + len(prompt) <= max_call_chars()


def test_drop_date_file_ai_week_from_the_date_counts_as_accepted(
    client: TestClient, session: Session, user: User, world: dict[str, Any], ai: FakeLlmClient
) -> None:
    """11/20 2차 검토: 날짜 칸으로 올린 파일에서 AI가 주차를 모르면, 놓은 날짜의 주차를 제안 주차로 적어
    '이 제안으로 넣기'가 AI 제안 수정률에 그대로 확정으로 남는다(전에는 확정할 때 날짜로 채워 '고침'으로 셌다)."""
    from app.domain.services.classify_ai import ai_classify_metric
    from app.domain.services.uploads import DROP_DATE_TAG, _week_of_course_on

    f = world["file"]
    world["rule"].experiment_tag = DROP_DATE_TAG
    session.commit()
    day = (datetime.now(UTC) + timedelta(hours=9)).date()
    expected = _week_of_course_on(session, world["ds"], day)
    assert expected is not None
    ai.reply = _reply("C1", 0, "스택은 LIFO 구조이고")
    res = client.post(f"/api/files/{f.id}/ai-suggest", json={"drop_date": day.isoformat()})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["week_no"] == expected and body["week_from_date"] is True
    assert day.isoformat() not in ai.calls[0]["prompt"]  # 날짜는 AI에 보내지 않는다
    ai_event = session.get(ClassificationEvent, uuid.UUID(body["event_id"]))
    assert ai_event.suggested_week == expected and ai_event.experiment_tag == DROP_DATE_TAG  # type: ignore[union-attr]
    # 화면의 '이 제안으로 넣기': 제안 과목·주차 그대로
    res = client.patch(f"/api/files/{f.id}", json={"course_id": str(world["ds"].id), "week_no": body["week_no"]})
    assert res.status_code == 200, res.text
    session.refresh(ai_event)
    assert ai_event.accepted is True and ai_event.final_week == expected  # type: ignore[union-attr]
    now = datetime.now(UTC)
    m = ai_classify_metric(session, now - timedelta(days=1), now + timedelta(days=1), scope="all")
    assert (m.decided, m.accepted, m.corrected) == (1, 1, 0)
    ai_summary = classification_summary(session, user.id, ClassificationMethod.AI)
    assert ai_summary["confirmed"] == 1 and ai_summary["corrected"] == 0


def test_drop_date_is_used_only_for_drop_date_files_and_checked(
    client: TestClient, session: Session, world: dict[str, Any], ai: FakeLlmClient
) -> None:
    f = world["file"]
    day = (datetime.now(UTC) + timedelta(hours=9)).date().isoformat()
    ai.reply = _reply("C1", 0, "스택은 LIFO 구조이고")
    body = client.post(f"/api/files/{f.id}/ai-suggest", json={"drop_date": day}).json()
    assert body["week_no"] is None and body["week_from_date"] is False  # 날짜 칸으로 올린 파일이 아님
    ai.reply = _reply("C1", 4, "스택은 LIFO 구조이고")
    world["rule"].experiment_tag = "drop_date"
    session.commit()
    body = client.post(f"/api/files/{f.id}/ai-suggest", json={"drop_date": day}).json()
    assert body["week_no"] == 4 and body["week_from_date"] is False  # AI가 답한 주차가 앞선다
    calls = len(ai.calls)
    assert client.post(f"/api/files/{f.id}/ai-suggest", json={"drop_date": "1999-12-31"}).status_code == 400
    assert len(ai.calls) == calls  # 날짜가 맞지 않으면 부르지 않는다
    assert client.post(f"/api/files/{f.id}/ai-suggest").status_code == 200  # 본문 없이도 그대로


# ---------------------------------------------------------------------------
# 관리자 지표
# ---------------------------------------------------------------------------


def test_admin_metric_scope_and_before_after(
    client: TestClient, session: Session, user: User, world: dict[str, Any], ai: FakeLlmClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    f = world["file"]
    client.post(f"/api/files/{f.id}/ai-suggest")
    client.patch(f"/api/files/{f.id}", json={"course_id": str(world["ds"].id), "week_no": 3})
    assert client.get("/api/metrics/classify-ai").status_code == 403
    monkeypatch.setattr(settings, "ADMIN_EMAILS", TEST_EMAIL)
    pilot = client.get("/api/metrics/classify-ai").json()  # 기본은 파일럿만, 테스트 사용자는 팀
    assert pilot["scope"] == "pilot" and pilot["calls"] == 0 and pilot["files"] == 0
    every = client.get("/api/metrics/classify-ai?scope=all&days=30").json()
    assert every["calls"] == 1 and every["users"] == 1 and every["files"] == 1 and every["decided"] == 1
    assert every["accepted"] == 1 and every["corrected"] == 0 and every["rule_corrected"] == 1
    assert every["correction_rate_of_decided"] == 0.0 and every["rule_correction_rate_of_decided"] == 1.0
    assert every["suggestions"] == 1 and every["evidence_found"] == 1 and every["evidence_rate"] == 1.0
    assert every["cost_usd"] > 0
    assert "자료구조" not in json.dumps(every, ensure_ascii=False) and TEST_EMAIL not in json.dumps(every)  # 합계만
    user.cohort = UserCohort.PILOT
    session.commit()
    assert client.get("/api/metrics/classify-ai").json()["calls"] == 1
    assert client.get("/api/metrics/classify-ai?days=5").status_code == 400


# ---------------------------------------------------------------------------
# 평가 스크립트 --ai(실제 호출 없음)
# ---------------------------------------------------------------------------


def _eval_module() -> Any:
    scripts = Path(__file__).resolve().parents[2] / "scripts"
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    import eval_folder_classification

    return eval_folder_classification


def test_eval_ai_targets_and_table() -> None:
    ev = _eval_module()
    a, b = uuid.uuid4(), uuid.uuid4()
    samples = [{"truth": a}, {"truth": a}, {"truth": b}, {"truth": b}]
    records = [
        (0, SimpleNamespace(course_id=a, confidence=0.9)),  # 규칙이 맞힘(확신 높음, AI 안 부름)
        (1, SimpleNamespace(course_id=None, confidence=0.0)),  # 분류 못 함
        (2, SimpleNamespace(course_id=a, confidence=0.3)),  # 확신 낮게 틀림
        (3, SimpleNamespace(course_id=None, confidence=0.0)),  # 분류 못 함
    ]
    assert ev.ai_targets(records, 0.5) == [1, 2, 3]
    answers = {1: SimpleNamespace(course_id=a), 2: SimpleNamespace(course_id=b), 3: SimpleNamespace(course_id=None)}
    before, after = ev.tally(samples, records, None), ev.tally(samples, records, answers)
    assert dict(before) == {"correct": 1, "unclassified": 2, "wrong": 1}
    assert dict(after) == {"correct": 3, "unclassified": 1}  # 모름이면 규칙 결과 그대로
    # 다른 방식(처음 쓰는 날)에서 받은 답이 있어도, 이 방식에서 확신이 높은 파일(0)은 바꾸지 않는다(11/20 2차 검토)
    shared = {**answers, 0: SimpleNamespace(course_id=b)}
    assert dict(ev.tally(samples, records, shared)) == {"correct": 3, "unclassified": 1}
    assert dict(ev.tally(samples, records, shared, set(ev.ai_targets(records, 0.5)))) == {"correct": 3, "unclassified": 1}
    assert dict(ev.tally(samples, records, shared, {0, 1, 2, 3})) == {"correct": 2, "wrong": 1, "unclassified": 1}
    table = ev.ai_table(before, after)
    assert table[2].startswith("| 규칙만 | 1 (25.0%)") and table[3].endswith("| 25.0% |")
    calls, chars, usd, known = ev.preview_cost(["가" * 1000, "나" * 1000], "claude-haiku-5-5")
    assert calls == 2 and chars > 2000 and known and 0 < usd < 0.01
    assert ev.preview_cost(["가"], "모르는-모델")[3] is False


def test_eval_confidence_bands() -> None:
    """--bands(11/28): 과목을 고른 파일만 확신도 구간에 넣고, '확신 X 이상만 자동 적용'의 적용 수·틀림 수를 센다."""
    ev = _eval_module()
    a, b = uuid.uuid4(), uuid.uuid4()
    samples = [{"idx": i, "truth": a} for i in range(5)]
    records = [
        (0, SimpleNamespace(course_id=a, confidence=1.0)),  # 맨 위 구간은 1.0을 포함
        (1, SimpleNamespace(course_id=a, confidence=0.85)),  # 경계값은 위 구간
        (2, SimpleNamespace(course_id=b, confidence=0.84)),  # 틀림
        (3, SimpleNamespace(course_id=b, confidence=0.3)),  # 틀림
        (4, SimpleNamespace(course_id=None, confidence=0.0)),  # 분류 안 함: 구간에 넣지 않음
    ]
    bands, above = ev.band_counts(samples, records)
    by_name = {name: (ok, bad) for name, ok, bad in bands}
    assert by_name["0.95~1.00"] == (1, 0)
    assert by_name["0.85~0.90 미만"] == (1, 0)
    assert by_name["0.80~0.85 미만"] == (0, 1)
    assert by_name["0.00~0.40 미만"] == (0, 1)
    assert sum(ok + bad for _, ok, bad in bands) == 4
    rows = {t: (cnt, bad) for t, cnt, bad in above}
    assert rows[0.85] == (2, 0)
    assert rows[0.8] == (3, 1)
    assert rows[0.95] == (1, 0)
