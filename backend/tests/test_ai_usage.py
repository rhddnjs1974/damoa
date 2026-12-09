"""AI 호출 기록(M4) 테스트: call_llm은 성공·실패 모두 ai_usage_logs에 한 행을 남긴다."""

from __future__ import annotations

import ast
import logging
from decimal import Decimal
from pathlib import Path

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.domain.models import AiUsageLog, User
from app.domain.services.ai_usage import call_llm
from app.integrations.llm.base import LlmClient, LlmError, LlmResult
from app.integrations.llm.fake import FakeLlmClient
from app.integrations.llm.usage import (
    MODEL_PRICES,
    ModelPrice,
    compute_cost,
    estimate_cost,
    load_price_table,
)

# 테스트 전용 단가(실제 가격 아님)
TEST_PRICE = ModelPrice(
    input_usd_per_mtok=Decimal("1.00"),
    output_usd_per_mtok=Decimal("2.00"),
    source="테스트용 가짜 단가",
    checked_on="2026-10-29",
)
TEST_PRICES = load_price_table({("fake", "fake-model"): TEST_PRICE})

SECRET_PROMPT = "비밀 프롬프트 원문 FAKE-PROMPT-123"


@pytest.fixture
def user(session: Session) -> User:
    row = User(display_name="테스트학생")
    session.add(row)
    session.commit()
    return row


def logs(session: Session) -> list[AiUsageLog]:
    session.expire_all()
    return list(session.scalars(sa.select(AiUsageLog).order_by(AiUsageLog.created_at)))


def test_fake_client_matches_protocol() -> None:
    assert isinstance(FakeLlmClient(), LlmClient)


def test_success_writes_row_with_tokens_cost_and_latency(session: Session, user: User) -> None:
    client = FakeLlmClient(reply="답", input_tokens=1000, output_tokens=200, request_id="req-1")

    result = call_llm(session, client, feature="vocab_quiz", user_id=user.id, prompt=SECRET_PROMPT, prices=TEST_PRICES)

    assert result.text == "답"
    [row] = logs(session)
    assert (row.user_id, row.feature, row.provider, row.model) == (user.id, "vocab_quiz", "fake", "fake-model")
    assert (row.input_tokens, row.output_tokens) == (1000, 200)
    # 1000 × $1/1M + 200 × $2/1M = 0.001 + 0.0004
    assert Decimal(str(row.cost_usd)).quantize(Decimal("0.000001")) == Decimal("0.001400")
    assert row.success is True and row.error is None
    assert row.latency_ms is not None and row.latency_ms >= 0
    assert row.request_id == "req-1"
    assert client.calls[0]["prompt"] == SECRET_PROMPT
    # 프롬프트·응답 원문은 저장하지 않는다
    assert SECRET_PROMPT not in repr(
        [tuple(r) for r in session.execute(sa.select(AiUsageLog.__table__))]
    )


def test_failure_writes_row_and_reraises_even_if_caller_rolls_back(session: Session, user: User) -> None:
    client = FakeLlmClient(error=LlmError("제공사 오류", input_tokens=30, request_id="req-err"))

    with pytest.raises(LlmError):
        call_llm(session, client, feature="classify_file", user_id=user.id, prompt=SECRET_PROMPT, prices=TEST_PRICES)
    session.rollback()  # 호출자가 자기 작업을 되돌려도 기록은 남아야 한다

    [row] = logs(session)
    assert row.success is False
    assert row.error == "LlmError"  # 종류만(메시지·프롬프트 없음)
    assert (row.input_tokens, row.output_tokens) == (30, 0)
    assert Decimal(str(row.cost_usd)).quantize(Decimal("0.000001")) == Decimal("0.000030")
    assert row.request_id == "req-err" and row.latency_ms is not None


def test_non_llm_exception_is_also_logged(session: Session, user: User) -> None:
    client = FakeLlmClient(error=TimeoutError("시간 초과"))
    with pytest.raises(TimeoutError):
        call_llm(session, client, feature="vocab_quiz", user_id=None, prompt="p", prices=TEST_PRICES)
    [row] = logs(session)
    assert (row.success, row.error, row.input_tokens, row.user_id) == (False, "TimeoutError", 0, None)


def test_unknown_model_cost_is_null_with_warning(
    session: Session, user: User, caplog: pytest.LogCaptureFixture
) -> None:
    client = FakeLlmClient(model="unpriced-model", input_tokens=500, output_tokens=50)

    with caplog.at_level(logging.WARNING, logger="app.domain.services.ai_usage"):
        call_llm(session, client, feature="vocab_quiz", user_id=user.id, prompt="p", prices=TEST_PRICES)

    [row] = logs(session)
    assert row.cost_usd is None  # 0이나 추정값이 아니다
    assert (row.input_tokens, row.output_tokens, row.success) == (500, 50, True)
    assert any("단가 미확인" in r.getMessage() and "unpriced-model" in r.getMessage() for r in caplog.records)


def test_default_price_table_has_only_sourced_prices(session: Session, user: User) -> None:
    # 11/16: 공식 가격표에서 옮긴 Claude 단가만 있고, 모두 출처와 확인 날짜가 있다. 표에 없는 모델은 NULL
    assert MODEL_PRICES and all(
        price is not None and price.source.startswith("https://platform.claude.com/") and price.checked_on
        for price in MODEL_PRICES.values()
    )
    assert {model for provider, model in MODEL_PRICES if provider == "anthropic"} >= {"claude-opus-5-5"}
    call_llm(session, FakeLlmClient(), feature="vocab_quiz", user_id=user.id, prompt="안녕 하세요")
    [row] = logs(session)
    assert row.cost_usd is None and row.input_tokens == 2


def test_fallback_attempts_are_priced_per_model(session: Session, user: User) -> None:
    from decimal import Decimal

    from app.integrations.llm.base import LlmAttempt

    attempts = (LlmAttempt("claude-opus-5-5", 1000, 0), LlmAttempt("claude-opus-4-8", 1000, 200))
    client = FakeLlmClient(provider="anthropic", model="claude-opus-4-8", input_tokens=2000, output_tokens=200, attempts=attempts)
    call_llm(session, client, feature="tool.vocab", user_id=user.id, prompt="p")
    [row] = logs(session)
    # 1000×$4/M + (1000×$5 + 200×$25)/M = 0.004 + 0.010
    assert row.cost_usd == Decimal("0.014000")


def test_commit_false_only_flushes(session: Session, user: User) -> None:
    call_llm(session, FakeLlmClient(), feature="vocab_quiz", user_id=user.id, prompt="p",
             prices=TEST_PRICES, commit=False)
    session.rollback()
    assert logs(session) == []  # 호출자가 commit하지 않으면 남지 않는다(문서화된 동작)


def test_feature_is_required(session: Session, user: User) -> None:
    client = FakeLlmClient()
    with pytest.raises(ValueError):
        call_llm(session, client, feature="  ", user_id=user.id, prompt="p")
    assert client.calls == []


def test_cost_math_and_validation() -> None:
    assert compute_cost(TEST_PRICE, 0, 0) == Decimal("0.000000")
    assert compute_cost(TEST_PRICE, 1_000_000, 1_000_000) == Decimal("3.000000")
    assert compute_cost(TEST_PRICE, 1, 0) == Decimal("0.000001")  # 반올림(0.000001)
    assert estimate_cost(TEST_PRICES, "fake", "other", 10, 10) is None
    with pytest.raises(ValueError):
        ModelPrice(Decimal("1"), Decimal("1"), source="", checked_on="2026-10-29")  # 출처 필수
    with pytest.raises(ValueError):
        LlmResult(text="x", input_tokens=-1, output_tokens=0, model="m")


def test_llm_integration_package_does_not_touch_db() -> None:
    """경계 규칙: integrations/llm은 DB·ORM·domain을 import하지 않는다."""
    package = Path(__file__).resolve().parent.parent / "app" / "integrations" / "llm"
    for path in package.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            for name in names:
                assert not name.startswith(("sqlalchemy", "app.db", "app.domain")), f"{path.name}: {name}"


def test_cache_tokens_are_priced_and_logged(session: Session, user: User) -> None:
    from app.integrations.llm.base import LlmAttempt

    # 12/9 슬라이드 해설 캐시: 입력 10,000 가운데 캐시에 씀 4,000, 캐시에서 읽음 5,000
    attempts = (LlmAttempt("claude-opus-5-5", 10_000, 1_000, cache_write_tokens=4_000, cache_read_tokens=5_000),)
    client = FakeLlmClient(provider="anthropic", model="claude-opus-5-5", input_tokens=10_000, output_tokens=1_000,
                           attempts=attempts)
    call_llm(session, client, feature="note.slide", user_id=user.id, prompt="p", cache_prefix="같은 앞부분")
    [row] = logs(session)
    # 1,000×$4 + 4,000×$4×1.25 + 5,000×$0.20 + 1,000×$20 (100만 토큰당) = 0.004 + 0.020 + 0.001 + 0.020
    assert row.cost_usd == Decimal("0.045000")
    assert (row.input_tokens, row.cache_write_tokens, row.cache_read_tokens) == (10_000, 4_000, 5_000)
    assert client.calls[0]["cache_prefix"] == "같은 앞부분"


def test_cache_read_without_known_price_is_null() -> None:
    assert estimate_cost(TEST_PRICES, "fake", "fake-model", 100, 0, 0, 50) is None  # 캐시 읽기 단가를 모름
    assert compute_cost(TEST_PRICE, 100, 0, 100, 0) == Decimal("0.000125")  # 캐시 쓰기는 입력 단가 × 1.25
    with pytest.raises(ValueError):
        compute_cost(TEST_PRICE, 10, 0, 8, 8)  # 캐시 토큰이 입력 전체보다 많음
