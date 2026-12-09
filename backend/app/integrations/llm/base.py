"""LLM 호출 인터페이스 (외부 제공 기능과 맞닿는 경계).

- 11/16 결정: Claude API(claude-opus-5-5). 클라이언트는 anthropic_client.py. 다른 제공사도 이 Protocol만 맞추면 된다.
- 이 패키지는 DB·ORM을 import하지 않는다(경계 규칙). 토큰 수·모델 이름은 여기서 돌려주고,
  ai_usage_logs 저장은 app/domain/services/ai_usage.py의 call_llm()이 한다.
- LLM 기능 코드는 client.complete()를 직접 부르지 말고 반드시 call_llm()을 거친다(기록 누락 방지, M4).
  tests/test_boundaries.py가 이 패키지와 ai_usage.py 밖의 .complete() 호출을 찾아 실패시킨다.
- 프롬프트·응답 원문, API 키는 로그·예외 메시지에 넣지 않는다.
"""

from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Sequence
from typing import Any, Protocol, runtime_checkable


def _check_tokens(name: str, value: object) -> int:
    # bool은 int의 하위 타입이라 따로 막는다
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name}는 0 이상의 정수여야 합니다: {value!r}")
    return value


@dataclass(frozen=True)
class LlmAttempt:
    """한 호출 안의 시도 하나(거절 뒤 다른 모델이 이어 받으면 시도가 둘 이상). 비용은 시도마다 그 모델 단가로 센다."""

    model: str
    input_tokens: int  # 입력 전체(캐시에 쓴 것·캐시에서 읽은 것 포함)
    output_tokens: int
    cache_write_tokens: int = 0  # 입력 가운데 캐시에 새로 쓴 것(단가 1.25배)
    cache_read_tokens: int = 0  # 입력 가운데 캐시에서 읽은 것(단가가 훨씬 쌈)

    def __post_init__(self) -> None:
        _check_tokens("input_tokens", self.input_tokens)
        _check_tokens("output_tokens", self.output_tokens)
        _check_tokens("cache_write_tokens", self.cache_write_tokens)
        _check_tokens("cache_read_tokens", self.cache_read_tokens)
        if self.cache_write_tokens + self.cache_read_tokens > self.input_tokens:
            raise ValueError("캐시 토큰은 입력 전체보다 많을 수 없습니다")


@dataclass(frozen=True)
class LlmResult:
    """LLM 응답 한 번. 토큰 수는 제공사가 응답에 적어 준 값을 그대로 쓴다(추정 금지)."""

    text: str
    input_tokens: int
    output_tokens: int
    model: str  # 실제로 응답한 모델 이름(요청한 이름과 다를 수 있음)
    request_id: str | None = None  # 제공사 요청 id(청구 내역 대조용)
    attempts: tuple[LlmAttempt, ...] = ()  # 비어 있으면 시도 하나(model·토큰 그대로)
    cache_write_tokens: int = 0  # input_tokens 가운데 캐시에 새로 쓴 것
    cache_read_tokens: int = 0  # input_tokens 가운데 캐시에서 읽은 것

    def __post_init__(self) -> None:
        _check_tokens("input_tokens", self.input_tokens)
        _check_tokens("output_tokens", self.output_tokens)
        _check_tokens("cache_write_tokens", self.cache_write_tokens)
        _check_tokens("cache_read_tokens", self.cache_read_tokens)


class LlmError(Exception):
    """LLM 호출 실패. 실패한 호출에도 제공사가 토큰을 셌다면 그 값을 담는다(모르면 0).

    메시지에 프롬프트·API 키를 넣지 말 것.
    """

    def __init__(
        self,
        message: str,
        *,
        input_tokens: int = 0,
        output_tokens: int = 0,
        request_id: str | None = None,
        attempts: tuple[LlmAttempt, ...] = (),
        usage_known: bool = True,
    ) -> None:
        super().__init__(message)
        self.input_tokens = _check_tokens("input_tokens", input_tokens)
        self.output_tokens = _check_tokens("output_tokens", output_tokens)
        self.request_id = request_id
        self.attempts = attempts  # 거절·잘림처럼 응답을 받은 실패는 시도별 토큰이 있다
        # 연결 끊김·시간 초과·스트림 중간 오류처럼 제공사가 센 토큰을 모르는 실패면 False → 비용 NULL(0으로 적지 않음)
        self.usage_known = usage_known


@dataclass(frozen=True)
class LlmAttachment:
    """프롬프트 앞에 붙여 보내는 파일 하나(11/26 필기 인식). kind: image 또는 pdf.

    media_type 예: image/jpeg, image/png, image/webp, image/gif, application/pdf. 원문 바이트는 로그에 넣지 않는다.
    """

    kind: str
    media_type: str
    data: bytes

    def __post_init__(self) -> None:
        if self.kind not in ("image", "pdf"):
            raise ValueError(f"첨부 종류는 image 또는 pdf여야 합니다: {self.kind!r}")
        if not self.data:
            raise ValueError("빈 첨부는 보낼 수 없습니다")


class LlmRefusedError(LlmError):
    """모델이 안전 기준으로 응답을 거절함(대체 모델도 거절)."""


class LlmTruncatedError(LlmError):
    """출력 한도에 걸려 응답이 잘림(형식이 깨져 쓸 수 없음)."""


@runtime_checkable
class LlmClient(Protocol):
    """모든 LLM 클라이언트가 맞추는 모양(동기 방식)."""

    provider: str  # 예: "fake". ai_usage_logs.provider에 들어간다
    model: str  # 기본으로 부르는 모델 이름. 실패한 호출의 ai_usage_logs.model에 들어간다

    def complete(
        self,
        prompt: str,
        *,
        system: str | None = None,
        max_output_tokens: int | None = None,
        json_schema: dict[str, Any] | None = None,
        effort: str | None = None,
        attachments: Sequence[LlmAttachment] = (),
        cache_prefix: str | None = None,
    ) -> LlmResult:
        """cache_prefix: 여러 호출이 똑같이 앞에 보내는 글(12/9 슬라이드 해설). 첨부·prompt보다 앞에 두고 제공사 캐시에 올린다.
        attachments: 프롬프트 앞에 붙일 이미지·PDF(11/26 필기 인식). json_schema를 주면 그 꼴의 JSON 글을 돌려준다. effort: low/medium/high(제공사가 지원할 때).

        프롬프트를 보내고 응답과 토큰 수를 돌려준다. 실패하면 LlmError(또는 그 하위)를 던진다."""
        ...
