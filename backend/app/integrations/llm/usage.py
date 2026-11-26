"""LLM 토큰 단가표와 비용 계산 (순수 함수, DB 없음).

- 단가는 "100만 토큰당 USD"로 적는다(제공사 가격표의 일반적인 표기).
- **실제 가격을 지어내 넣지 않는다.** 모델이 정해지면 그 제공사의 공식 가격표에서 값을 옮기고,
  출처 URL과 확인 날짜를 함께 적는다(교수님 피드백: 근거 없는 수치 금지).
- 단가를 모르는 모델(표에 없거나 값이 None)의 비용은 None → ai_usage_logs.cost_usd = NULL.
  0이나 추정값으로 채우면 M4 비용이 실제보다 적게 보이므로 절대 채우지 않는다.
- 비용은 호출 시점 단가로 계산해 저장한다. 단가가 바뀌면 이 표만 고친다(지난 기록은 그대로).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

# ai_usage_logs.cost_usd = NUMERIC(12, 6)
COST_QUANTUM = Decimal("0.000001")
TOKENS_PER_UNIT = Decimal(1_000_000)


@dataclass(frozen=True)
class ModelPrice:
    """모델 하나의 단가(100만 토큰당 USD)."""

    input_usd_per_mtok: Decimal
    output_usd_per_mtok: Decimal
    source: str  # 가격표 주소(공식 페이지)
    checked_on: str  # 가격을 확인한 날짜 YYYY-MM-DD

    def __post_init__(self) -> None:
        for name in ("input_usd_per_mtok", "output_usd_per_mtok"):
            value = getattr(self, name)
            if not isinstance(value, Decimal) or value < 0:
                raise ValueError(f"{name}는 0 이상의 Decimal이어야 합니다")
        if not self.source.strip() or not self.checked_on.strip():
            raise ValueError("단가에는 출처(source)와 확인 날짜(checked_on)를 꼭 적어야 합니다")


# (provider, model) → 단가. None = 자리만 잡아 둔 항목(단가 미확인 → 비용 NULL + 경고).
PriceTable = Mapping[tuple[str, str], ModelPrice | None]

_PRICING_PAGE = "https://platform.claude.com/docs/en/about-claude/pricing"

MODEL_PRICES: dict[tuple[str, str], ModelPrice | None] = {
    # 11/16 결정: Claude Opus 5.5. 기본 입력·출력 단가(캐시·빠른 모드·배치는 쓰지 않음). 공식 가격표에서 옮김
    ("anthropic", "claude-opus-5-5"): ModelPrice(
        input_usd_per_mtok=Decimal("4"), output_usd_per_mtok=Decimal("20"), source=_PRICING_PAGE, checked_on="2026-11-16"),
    # 거절 시 서버가 넘겨주는 대체 모델(fallbacks "default"의 대상, 같은 가격표)
    ("anthropic", "claude-opus-5"): ModelPrice(
        input_usd_per_mtok=Decimal("5"), output_usd_per_mtok=Decimal("25"), source=_PRICING_PAGE, checked_on="2026-11-16"),
    ("anthropic", "claude-opus-4-8"): ModelPrice(
        input_usd_per_mtok=Decimal("5"), output_usd_per_mtok=Decimal("25"), source=_PRICING_PAGE, checked_on="2026-11-16"),
    # 11/20 6번 묶음: 확신 낮은 파일 AI 분류(CLASSIFY_LLM_MODEL 기본값). 요청이 10만 토큰 이하일 때 단가.
    # 10만 토큰을 넘는 요청은 $0.50 / $2.50인데, 이 기능은 본문 3천 자와 과목 목록만 보내 넘지 않는다.
    # Anthropic 가격표(2026-11-03 기준 사본)에서 옮김. 공식 페이지에서 한 번 더 확인할 것.
    # 호출 전 상한 계산(예약)은 이 값이 아니라 표에서 가장 비싼 단가로 한다(ai_tools._worst_prices)
    # 11/26 파일 처리 모델 비교 후보(ENRICH_LLM_MODEL). Claude API 문서의 모델 표(2026-11-03 기준 사본)에서 옮김.
    # 공식 가격 페이지에서 한 번 더 확인할 것
    ("anthropic", "claude-sonnet-5-5"): ModelPrice(
        input_usd_per_mtok=Decimal("2"), output_usd_per_mtok=Decimal("10"), source=_PRICING_PAGE, checked_on="2026-11-03"),
    # Sonnet 5.5가 거절할 때 서버가 넘겨줄 수 있는 대체 모델(같은 표)
    ("anthropic", "claude-sonnet-5"): ModelPrice(
        input_usd_per_mtok=Decimal("2"), output_usd_per_mtok=Decimal("10"), source=_PRICING_PAGE, checked_on="2026-11-03"),
    ("anthropic", "claude-haiku-5-5"): ModelPrice(
        input_usd_per_mtok=Decimal("0.10"), output_usd_per_mtok=Decimal("0.50"), source=_PRICING_PAGE,
        checked_on="2026-11-03"),
}


def load_price_table(overrides: PriceTable | None = None) -> dict[tuple[str, str], ModelPrice | None]:
    """기본 단가표(MODEL_PRICES)에 overrides를 덮어쓴 사본. 테스트·실험에서 단가를 바꿔 넣을 때 쓴다."""
    table: dict[tuple[str, str], ModelPrice | None] = dict(MODEL_PRICES)
    if overrides:
        table.update(overrides)
    return table


def find_price(table: PriceTable, provider: str, model: str) -> ModelPrice | None:
    """단가 찾기. 없거나 자리 표시(None)면 None."""
    return table.get((provider, model))


def compute_cost(price: ModelPrice, input_tokens: int, output_tokens: int) -> Decimal:
    """비용(USD) = 입력 토큰 × 입력 단가 + 출력 토큰 × 출력 단가. 소수 6자리 반올림."""
    if input_tokens < 0 or output_tokens < 0:
        raise ValueError("토큰 수는 0 이상이어야 합니다")
    cost = (
        Decimal(input_tokens) * price.input_usd_per_mtok
        + Decimal(output_tokens) * price.output_usd_per_mtok
    ) / TOKENS_PER_UNIT
    return cost.quantize(COST_QUANTUM, rounding=ROUND_HALF_UP)


def estimate_cost(
    table: PriceTable, provider: str, model: str, input_tokens: int, output_tokens: int
) -> Decimal | None:
    """단가를 알면 비용, 모르면 None(가짜 숫자를 만들지 않는다)."""
    price = find_price(table, provider, model)
    if price is None:
        return None
    return compute_cost(price, input_tokens, output_tokens)
