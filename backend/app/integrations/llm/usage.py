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
# 캐시에 쓰는 입력(5분 캐시)은 기본 입력 단가의 1.25배(Anthropic 가격표·프롬프트 캐시 문서)
CACHE_WRITE_RATE = Decimal("1.25")


@dataclass(frozen=True)
class ModelPrice:
    """모델 하나의 단가(100만 토큰당 USD)."""

    input_usd_per_mtok: Decimal
    output_usd_per_mtok: Decimal
    source: str  # 가격표 주소(공식 페이지)
    checked_on: str  # 가격을 확인한 날짜 YYYY-MM-DD
    # 캐시에서 읽은 입력 단가. None = 모름(캐시 읽기가 있는 호출의 비용은 NULL). 캐시에 쓰는 입력은 입력 단가 × CACHE_WRITE_RATE
    cache_read_usd_per_mtok: Decimal | None = None

    def __post_init__(self) -> None:
        for name in ("input_usd_per_mtok", "output_usd_per_mtok"):
            value = getattr(self, name)
            if not isinstance(value, Decimal) or value < 0:
                raise ValueError(f"{name}는 0 이상의 Decimal이어야 합니다")
        if self.cache_read_usd_per_mtok is not None and (
                not isinstance(self.cache_read_usd_per_mtok, Decimal) or self.cache_read_usd_per_mtok < 0):
            raise ValueError("cache_read_usd_per_mtok는 0 이상의 Decimal이어야 합니다")
        if not self.source.strip() or not self.checked_on.strip():
            raise ValueError("단가에는 출처(source)와 확인 날짜(checked_on)를 꼭 적어야 합니다")


# (provider, model) → 단가. None = 자리만 잡아 둔 항목(단가 미확인 → 비용 NULL + 경고).
PriceTable = Mapping[tuple[str, str], ModelPrice | None]

_PRICING_PAGE = "https://platform.claude.com/docs/en/about-claude/pricing"

MODEL_PRICES: dict[tuple[str, str], ModelPrice | None] = {
    # 11/16 결정: Claude Opus 5.5. 기본 입력·출력 단가(빠른 모드·배치는 쓰지 않음). 공식 가격표에서 옮김.
    # 12/9 슬라이드 해설에 프롬프트 캐시를 쓰며 캐시 읽기 단가를 더함. Claude API 프롬프트 캐시 문서(사본): Opus 5.5·Sonnet 5.5는
    # 입력의 0.05배($0.20·$0.10), 따로 적힌 모델이 아니면 입력의 약 0.1배. 공식 가격 페이지에서 한 번 더 확인할 것
    ("anthropic", "claude-opus-5-5"): ModelPrice(
        input_usd_per_mtok=Decimal("4"), output_usd_per_mtok=Decimal("20"), source=_PRICING_PAGE, checked_on="2026-11-16",
        cache_read_usd_per_mtok=Decimal("0.20")),
    # 거절 시 서버가 넘겨주는 대체 모델(fallbacks "default"의 대상, 같은 가격표)
    ("anthropic", "claude-opus-5"): ModelPrice(
        input_usd_per_mtok=Decimal("5"), output_usd_per_mtok=Decimal("25"), source=_PRICING_PAGE, checked_on="2026-11-16",
        cache_read_usd_per_mtok=Decimal("0.50")),
    ("anthropic", "claude-opus-4-8"): ModelPrice(
        input_usd_per_mtok=Decimal("5"), output_usd_per_mtok=Decimal("25"), source=_PRICING_PAGE, checked_on="2026-11-16",
        cache_read_usd_per_mtok=Decimal("0.50")),
    # 11/20 6번 묶음: 확신 낮은 파일 AI 분류(CLASSIFY_LLM_MODEL 기본값). 요청이 10만 토큰 이하일 때 단가.
    # 10만 토큰을 넘는 요청은 $0.50 / $2.50인데, 이 기능은 본문 3천 자와 과목 목록만 보내 넘지 않는다.
    # Anthropic 가격표(2026-11-03 기준 사본)에서 옮김. 공식 페이지에서 한 번 더 확인할 것.
    # 호출 전 상한 계산(예약)은 이 값이 아니라 표에서 가장 비싼 단가로 한다(ai_tools._worst_prices)
    # 11/26 파일 처리 모델 비교 후보(ENRICH_LLM_MODEL). Claude API 문서의 모델 표(2026-11-03 기준 사본)에서 옮김.
    # 공식 가격 페이지에서 한 번 더 확인할 것
    ("anthropic", "claude-sonnet-5-5"): ModelPrice(
        input_usd_per_mtok=Decimal("2"), output_usd_per_mtok=Decimal("10"), source=_PRICING_PAGE, checked_on="2026-11-03",
        cache_read_usd_per_mtok=Decimal("0.10")),
    # Sonnet 5.5가 거절할 때 서버가 넘겨줄 수 있는 대체 모델(같은 표)
    ("anthropic", "claude-sonnet-5"): ModelPrice(
        input_usd_per_mtok=Decimal("2"), output_usd_per_mtok=Decimal("10"), source=_PRICING_PAGE, checked_on="2026-11-03",
        cache_read_usd_per_mtok=Decimal("0.20")),
    ("anthropic", "claude-haiku-5-5"): ModelPrice(
        input_usd_per_mtok=Decimal("0.10"), output_usd_per_mtok=Decimal("0.50"), source=_PRICING_PAGE,
        checked_on="2026-11-03", cache_read_usd_per_mtok=Decimal("0.01")),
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


def compute_cost(price: ModelPrice, input_tokens: int, output_tokens: int, cache_write_tokens: int = 0,
                 cache_read_tokens: int = 0) -> Decimal:
    """비용(USD) = 캐시 밖 입력 × 입력 단가 + 캐시에 쓴 입력 × 입력 단가 × 1.25 + 캐시에서 읽은 입력 × 캐시 읽기 단가
    + 출력 × 출력 단가. input_tokens는 캐시 둘을 포함한 입력 전체. 소수 6자리 반올림."""
    if min(input_tokens, output_tokens, cache_write_tokens, cache_read_tokens) < 0:
        raise ValueError("토큰 수는 0 이상이어야 합니다")
    plain = input_tokens - cache_write_tokens - cache_read_tokens
    if plain < 0:
        raise ValueError("캐시 토큰은 입력 전체보다 많을 수 없습니다")
    if cache_read_tokens and price.cache_read_usd_per_mtok is None:
        raise ValueError("캐시 읽기 단가를 모릅니다")
    cost = (
        Decimal(plain) * price.input_usd_per_mtok
        + Decimal(cache_write_tokens) * price.input_usd_per_mtok * CACHE_WRITE_RATE
        + Decimal(cache_read_tokens) * (price.cache_read_usd_per_mtok or Decimal(0))
        + Decimal(output_tokens) * price.output_usd_per_mtok
    ) / TOKENS_PER_UNIT
    return cost.quantize(COST_QUANTUM, rounding=ROUND_HALF_UP)


def estimate_cost(
    table: PriceTable, provider: str, model: str, input_tokens: int, output_tokens: int,
    cache_write_tokens: int = 0, cache_read_tokens: int = 0,
) -> Decimal | None:
    """단가를 알면 비용, 모르면 None(가짜 숫자를 만들지 않는다). 캐시 읽기가 있는데 그 단가를 모르면 None."""
    price = find_price(table, provider, model)
    if price is None or (cache_read_tokens and price.cache_read_usd_per_mtok is None):
        return None
    return compute_cost(price, input_tokens, output_tokens, cache_write_tokens, cache_read_tokens)
