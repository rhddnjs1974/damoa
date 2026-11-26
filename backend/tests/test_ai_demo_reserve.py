"""시연 몫 AI 예산(11/19 결정 11): 한 달 예산 중 AI_DEMO_RESERVE_USD는 관리자와 시연 계정만 쓴다.

가짜 LLM(과금 없음), 합성 데이터만.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.metrics import SEED_DEMO_DISPLAY_NAME
from app.config import settings
from app.domain.models import AiUsageLog, Source, Term, User, UserCohort
from app.domain.services.ai_tools import QuotaState, quota_state
from app.integrations.llm.fake import FakeLlmClient
from tests.conftest import TEST_EMAIL
from tests.test_ai_tools import course, llm  # noqa: F401  (픽스처 재사용)

# 11/26부터 AI 학습 도구는 기본 꺼짐. 이 파일의 시험은 켠 상태로 본다
pytestmark = pytest.mark.usefixtures("ai_tools_on")


def _spend(session: Session, usd: str) -> None:
    other = User(display_name="다른 학생", email=f"spender-{uuid.uuid4().hex[:8]}@example.com")
    session.add(other)
    session.flush()
    session.add(AiUsageLog(user_id=other.id, feature="tool.summary", provider="anthropic", model="claude-opus-5-5",
                           input_tokens=0, output_tokens=0, cost_usd=Decimal(usd), success=True, created_at=datetime.now(UTC)))
    session.commit()


def _body(course: dict[str, Any]) -> dict[str, Any]:  # noqa: F811
    return {"tool": "vocab", "course_id": str(course["course"].id), "source_keys": [f"file:{course['note'].id}"]}


def test_quota_state_reserve_math() -> None:
    q = QuotaState(daily_limit=20, used_today=0, monthly_budget_usd=20.0, spent_month_usd=15.0, unknown_cost_calls=0,
                   reserve_usd=5.0)
    assert q.budget_for_user_usd == 15.0
    assert q.blocked_reason == "이번 달 AI 사용 예산을 다 썼습니다(남은 $5는 시연 몫입니다). 다음 달에 다시 쓸 수 있습니다"
    full = QuotaState(20, 0, 20.0, 15.0, 0, 0.0)
    assert full.budget_for_user_usd == 20.0 and full.blocked_reason is None
    over = QuotaState(20, 0, 20.0, 20.0, 0, 0.0)
    assert over.blocked_reason == "이번 달 AI 사용 예산을 다 썼습니다. 다음 달에 다시 쓸 수 있습니다"
    assert QuotaState(20, 0, 3.0, 0.0, 0, 5.0).budget_for_user_usd == 0.0  # 예산보다 큰 시연 몫이면 일반 사용자는 못 씀


def test_regular_user_stops_at_budget_minus_reserve(
    client: TestClient, session: Session, user: User, course: dict[str, Any], llm: FakeLlmClient  # noqa: F811
) -> None:
    _spend(session, "15.0")
    res = client.post("/api/ai/generate", json=_body(course))
    assert res.status_code == 429 and "시연 몫" in res.json()["detail"]["message"] and llm.calls == []
    st = client.get("/api/ai/status").json()
    assert st["monthly_budget_usd"] == 20.0 and st["budget_for_user_usd"] == 15.0 and st["demo_reserve_usd"] == 5.0
    assert "시연 몫" in st["blocked_reason"]


def test_regular_user_below_cut_still_works(
    client: TestClient, session: Session, course: dict[str, Any], llm: FakeLlmClient  # noqa: F811
) -> None:
    _spend(session, "14.9")
    assert client.post("/api/ai/generate", json=_body(course)).status_code == 201


@pytest.mark.parametrize("who", ["admin", "demo"])
def test_admin_and_demo_account_use_the_reserve(
    who: str, client: TestClient, session: Session, user: User, course: dict[str, Any], llm: FakeLlmClient,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if who == "admin":
        monkeypatch.setattr(settings, "ADMIN_EMAILS", TEST_EMAIL)
    else:
        # 11/20 6번 묶음부터 시연 계정은 사용자 구분(cohort=demo)으로 본다. 표시 이름만 같아서는 시연 몫을 쓰지 못한다
        user.display_name = SEED_DEMO_DISPLAY_NAME
        session.add(Term(user_id=user.id, source=Source.CANVAS, external_id="demo-t2026-2", name="2026년 2학기", sort_key=20263))
        session.commit()
        assert client.get("/api/ai/status").json()["demo_reserve_usd"] == 5.0
        user.cohort = UserCohort.DEMO
        session.commit()
    _spend(session, "15.0")
    st = client.get("/api/ai/status").json()
    assert st["budget_for_user_usd"] == 20.0 and st["demo_reserve_usd"] == 0.0 and st["blocked_reason"] is None
    assert client.post("/api/ai/generate", json=_body(course)).status_code == 201
    # 예산 끝($20)에서는 그 둘도 멈춘다
    _spend(session, "5.0")
    res = client.post("/api/ai/generate", json=_body(course))
    assert res.status_code == 429 and "시연 몫" not in res.json()["detail"]["message"]


def test_reserve_setting_zero_means_everyone_uses_full_budget(
    client: TestClient, session: Session, user: User, course: dict[str, Any], llm: FakeLlmClient,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "AI_DEMO_RESERVE_USD", 0.0)
    _spend(session, "15.0")
    assert client.post("/api/ai/generate", json=_body(course)).status_code == 201
    q = quota_state(session, user, daily_limit=20, monthly_budget_usd=20.0)
    assert q.reserve_usd == 0.0  # 기본값은 시연 몫 없음(도메인은 설정을 읽지 않음)
