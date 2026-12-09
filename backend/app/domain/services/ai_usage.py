"""AI 호출 기록 (M4, 자체 구현): LLM을 부를 때마다 ai_usage_logs에 한 행을 남긴다.

인수인계 7절 "AI 호출마다 토큰 사용량과 비용을 기록"을 지키는 단일 통로다.
LLM을 쓰는 기능은 client.complete()를 직접 부르지 말고 항상 call_llm()을 거친다.
(tests/test_boundaries.py가 app/ 안의 .complete() 직접 호출을 찾아 실패시킨다 — 규칙을 기억에 맡기지 않음)

왜 기록 함수가 integrations/llm이 아니라 여기(domain/services)에 있나
- 기록은 DB 쓰기다. 경계 규칙상 integrations/는 DB·ORM을 import하지 않는다.
- 그래서 역할을 나눴다.
  * integrations/llm/base.py  — LlmClient 인터페이스·LlmResult (외부 LLM과 맞닿는 곳)
  * integrations/llm/usage.py — 단가표·비용 계산(순수 함수, 실제 가격은 지어내지 않음)
  * integrations/llm/fake.py  — 테스트용 가짜 클라이언트
  * 여기                      — 호출을 감싸 시간·토큰·비용을 재고 ai_usage_logs에 저장
- 프롬프트·응답 원문은 저장하지 않는다. 오류는 종류(예외 클래스 이름)만 남긴다.
"""

from __future__ import annotations

import logging
import time
import uuid
from decimal import Decimal

from sqlalchemy.orm import Session

from app.domain.models import AiUsageLog
from typing import Any

from collections.abc import Sequence

from app.integrations.llm.base import LlmAttachment, LlmAttempt, LlmClient, LlmResult
from app.integrations.llm.usage import PriceTable, estimate_cost, load_price_table

__all__ = ["call_llm"]

logger = logging.getLogger(__name__)


def call_llm(
    session: Session,
    client: LlmClient,
    *,
    feature: str,
    user_id: uuid.UUID | None,
    prompt: str,
    system: str | None = None,
    max_output_tokens: int | None = None,
    json_schema: dict[str, Any] | None = None,
    effort: str | None = None,
    prices: PriceTable | None = None,
    commit: bool = True,
    attachments: Sequence[LlmAttachment] = (),
    cache_prefix: str | None = None,
) -> LlmResult:
    """LLM을 한 번 부르고, 성공·실패와 상관없이 ai_usage_logs에 한 행을 남긴다.

    - feature: 어떤 기능이 불렀는지(예: "vocab_quiz", "classify_file"). 기능별 비용 집계에 쓴다.
    - prices: 단가표. 안 주면 app/integrations/llm/usage.py의 MODEL_PRICES.
      단가를 모르는 모델은 cost_usd=NULL로 저장하고 경고를 남긴다(가짜 숫자 금지).
    - commit: 기본 True. 실패한 호출 뒤에 호출자가 rollback해도 기록이 사라지지 않게 바로 commit한다
      (세션에 쌓여 있던 호출자의 다른 변경도 함께 commit된다). 호출자 작업과 한 트랜잭션으로
      묶고 싶으면 False — 그때는 flush만 하므로 commit은 호출자 책임이다.
    - 실패하면 기록한 뒤 원래 예외를 그대로 다시 던진다.
    """
    feature = (feature or "").strip()
    if not feature:
        raise ValueError("feature(어떤 기능이 부르는지)는 비워 둘 수 없습니다")
    table = prices if prices is not None else load_price_table()

    started = time.perf_counter()
    try:
        if cache_prefix:  # 12/9 슬라이드 해설: 여러 호출이 같은 앞부분(계획)을 캐시에서 읽는다
            result = client.complete(prompt, system=system, max_output_tokens=max_output_tokens,
                                     json_schema=json_schema, effort=effort, attachments=attachments,
                                     cache_prefix=cache_prefix)
        elif attachments:
            result = client.complete(prompt, system=system, max_output_tokens=max_output_tokens,
                                     json_schema=json_schema, effort=effort, attachments=attachments)
        else:  # 첨부가 없는 기존 기능은 예전과 같은 인자로 부른다(첨부를 모르는 클라이언트도 그대로 쓰게)
            result = client.complete(prompt, system=system, max_output_tokens=max_output_tokens,
                                     json_schema=json_schema, effort=effort)
    except Exception as exc:
        latency_ms = _elapsed_ms(started)
        try:
            _save(
                session,
                table,
                user_id=user_id,
                feature=feature,
                provider=client.provider,
                model=getattr(client, "model", None) or "unknown",
                input_tokens=_tokens(getattr(exc, "input_tokens", 0)),
                output_tokens=_tokens(getattr(exc, "output_tokens", 0)),
                latency_ms=latency_ms,
                success=False,
                error=type(exc).__name__,
                request_id=getattr(exc, "request_id", None),
                commit=commit,
                attempts=tuple(getattr(exc, "attempts", ()) or ()),
                usage_known=bool(getattr(exc, "usage_known", True)),
            )
        except Exception:
            # 기록 실패가 원래 오류를 가리지 않게 한다
            logger.exception("ai_usage_logs 실패 기록을 저장하지 못했습니다(feature=%s)", feature)
        raise

    _save(
        session,
        table,
        user_id=user_id,
        feature=feature,
        provider=client.provider,
        model=result.model or getattr(client, "model", None) or "unknown",
        input_tokens=result.input_tokens,
        output_tokens=result.output_tokens,
        latency_ms=_elapsed_ms(started),
        success=True,
        error=None,
        request_id=result.request_id,
        commit=commit,
        attempts=result.attempts,
        cache_write_tokens=result.cache_write_tokens,
        cache_read_tokens=result.cache_read_tokens,
    )
    return result


def _elapsed_ms(started: float) -> int:
    return max(0, round((time.perf_counter() - started) * 1000))


def _tokens(value: object) -> int:
    """예외에 담긴 토큰 수 정리. 이상한 값이면 0(모름)."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return 0
    return value


def _save(
    session: Session,
    table: PriceTable,
    *,
    user_id: uuid.UUID | None,
    feature: str,
    provider: str,
    model: str,
    input_tokens: int,
    output_tokens: int,
    latency_ms: int,
    success: bool,
    error: str | None,
    request_id: str | None,
    commit: bool,
    attempts: tuple[LlmAttempt, ...] = (),
    usage_known: bool = True,
    cache_write_tokens: int = 0,
    cache_read_tokens: int = 0,
) -> AiUsageLog:
    if attempts:  # 시도별 캐시 토큰의 합(실패한 호출은 결과가 없어 시도에만 있다)
        cache_write_tokens = sum(a.cache_write_tokens for a in attempts)
        cache_read_tokens = sum(a.cache_read_tokens for a in attempts)
    if not usage_known:
        cost: Decimal | None = None  # 제공사가 센 토큰을 모름(0으로 적으면 M4가 실제보다 적게 보임)
    elif attempts:
        # 거절 뒤 다른 모델이 이어 받았으면 시도마다 그 모델 단가로(하나라도 단가를 모르면 NULL)
        parts = [estimate_cost(table, provider, a.model, a.input_tokens, a.output_tokens, a.cache_write_tokens,
                               a.cache_read_tokens) for a in attempts]
        cost = None if any(p is None for p in parts) else sum(parts, Decimal("0"))  # type: ignore[arg-type]
    else:
        cost = estimate_cost(table, provider, model, input_tokens, output_tokens, cache_write_tokens, cache_read_tokens)
    if cost is None and usage_known:
        logger.warning(
            "LLM 단가 미확인(provider=%s, model=%s): cost_usd를 NULL로 기록합니다. "
            "app/integrations/llm/usage.py의 MODEL_PRICES를 공식 가격표에서 채우세요.",
            provider,
            model,
        )
    row = AiUsageLog(
        user_id=user_id,
        feature=feature[:64],
        provider=str(provider)[:32],
        model=str(model)[:128],
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cache_write_tokens=cache_write_tokens,
        cache_read_tokens=cache_read_tokens,
        cost_usd=cost,
        latency_ms=latency_ms,
        success=success,
        error=error[:500] if error else None,
        request_id=str(request_id)[:128] if request_id else None,
    )
    session.add(row)
    if commit:
        session.commit()
    else:
        session.flush()
    return row
