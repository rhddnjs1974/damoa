"""LLM 호출 인터페이스 (외부 제공 기능과 맞닿는 경계).

- LLM 제공사·모델은 아직 미정이다(LLM_PROVIDER=none). 실제 제공사 클라이언트는 이 Protocol만 맞추면 된다.
- 이 패키지는 DB·ORM을 import하지 않는다(경계 규칙). 토큰 수·모델 이름은 여기서 돌려주고,
  ai_usage_logs 저장은 app/domain/services/ai_usage.py의 call_llm()이 한다.
- LLM 기능 코드는 client.complete()를 직접 부르지 말고 반드시 call_llm()을 거친다(기록 누락 방지, M4).
  tests/test_boundaries.py가 이 패키지와 ai_usage.py 밖의 .complete() 호출을 찾아 실패시킨다.
- 프롬프트·응답 원문, API 키는 로그·예외 메시지에 넣지 않는다.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable


def _check_tokens(name: str, value: object) -> int:
    # bool은 int의 하위 타입이라 따로 막는다
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name}는 0 이상의 정수여야 합니다: {value!r}")
    return value


@dataclass(frozen=True)
class LlmResult:
    """LLM 응답 한 번. 토큰 수는 제공사가 응답에 적어 준 값을 그대로 쓴다(추정 금지)."""

    text: str
    input_tokens: int
    output_tokens: int
    model: str  # 실제로 응답한 모델 이름(요청한 이름과 다를 수 있음)
    request_id: str | None = None  # 제공사 요청 id(청구 내역 대조용)

    def __post_init__(self) -> None:
        _check_tokens("input_tokens", self.input_tokens)
        _check_tokens("output_tokens", self.output_tokens)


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
    ) -> None:
        super().__init__(message)
        self.input_tokens = _check_tokens("input_tokens", input_tokens)
        self.output_tokens = _check_tokens("output_tokens", output_tokens)
        self.request_id = request_id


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
    ) -> LlmResult:
        """프롬프트를 보내고 응답과 토큰 수를 돌려준다. 실패하면 LlmError(또는 그 하위)를 던진다."""
        ...
