"""Claude API 클라이언트(app/integrations/llm/anthropic_client.py)의 요청 꼴과 응답 읽기. 네트워크 없음(SDK 자리에 가짜)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.integrations.llm.anthropic_client import FALLBACK_BETA, AnthropicLlmClient
from app.integrations.llm.base import LlmRefusedError, LlmTruncatedError


class _Stream:
    def __init__(self, message: Any):
        self.message = message

    def __enter__(self) -> _Stream:
        return self

    def __exit__(self, *a: object) -> None:
        return None

    def __iter__(self):  # noqa: ANN204  (스트림 이벤트, 시험에서는 없음)
        return iter(())

    def get_final_message(self) -> Any:
        return self.message


class _Sdk:
    def __init__(self, message: Any):
        self.kwargs: dict[str, Any] = {}
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self._stream))
        self.message = message

    def _stream(self, **kwargs: Any) -> _Stream:
        self.kwargs = kwargs
        return _Stream(self.message)


def _msg(stop: str = "end_turn", iterations: list[Any] | None = None, model: str = "claude-opus-5-5") -> Any:
    return SimpleNamespace(
        stop_reason=stop, model=model, _request_id="req_1",
        content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text='{"a": 1}')],
        usage=SimpleNamespace(input_tokens=100, output_tokens=20, iterations=iterations),
    )


def test_request_uses_structured_output_effort_and_default_fallback() -> None:
    sdk = _Sdk(_msg())
    client = AnthropicLlmClient("key", "claude-opus-5-5", client=sdk)
    result = client.complete("자료", system="도우미", json_schema={"type": "object"}, effort="medium", max_output_tokens=8000)
    kw = sdk.kwargs
    assert kw["model"] == "claude-opus-5-5" and kw["max_tokens"] == 8000 and kw["system"] == "도우미"
    assert kw["output_config"] == {"effort": "medium", "format": {"type": "json_schema", "schema": {"type": "object"}}}
    assert kw["fallbacks"] == "default" and kw["betas"] == [FALLBACK_BETA] and "thinking" not in kw
    assert result.text == '{"a": 1}' and (result.input_tokens, result.output_tokens) == (100, 20)
    assert [(a.model, a.input_tokens) for a in result.attempts] == [("claude-opus-5-5", 100)]


def test_fallback_iterations_are_kept_per_model() -> None:
    its = [SimpleNamespace(type="message", model="claude-opus-5-5", input_tokens=100, output_tokens=0),
           SimpleNamespace(type="fallback_message", model="claude-opus-4-8", input_tokens=100, output_tokens=30)]
    result = AnthropicLlmClient("key", "claude-opus-5-5", client=_Sdk(_msg(iterations=its, model="claude-opus-4-8"))).complete("p")
    assert [(a.model, a.output_tokens) for a in result.attempts] == [("claude-opus-5-5", 0), ("claude-opus-4-8", 30)]
    assert (result.input_tokens, result.output_tokens, result.model) == (200, 30, "claude-opus-4-8")


@pytest.mark.parametrize(("stop", "error"), [("refusal", LlmRefusedError), ("max_tokens", LlmTruncatedError)])
def test_refusal_and_truncation_raise_with_tokens(stop: str, error: type[Exception]) -> None:
    with pytest.raises(error) as exc:
        AnthropicLlmClient("key", "claude-opus-5-5", client=_Sdk(_msg(stop=stop))).complete("p")
    assert exc.value.input_tokens == 100 and exc.value.request_id == "req_1"  # type: ignore[attr-defined]


def test_request_id_comes_from_the_stream_when_the_message_has_none() -> None:
    class WithId(_Stream):
        request_id = "req_stream"

    msg = _msg()
    msg._request_id = None
    sdk = _Sdk(msg)
    sdk.beta.messages.stream = lambda **kw: WithId(sdk.message)
    result = AnthropicLlmClient("key", "claude-opus-5-5", client=sdk).complete("p")
    assert result.request_id == "req_stream"


def test_overall_deadline_stops_a_slow_stream_and_marks_usage_unknown() -> None:
    from app.integrations.llm.base import LlmError

    class Slow(_Stream):
        def __iter__(self):  # noqa: ANN204
            import time as t

            for _ in range(3):
                t.sleep(0.02)
                yield object()

    sdk = _Sdk(_msg())
    sdk.beta.messages.stream = lambda **kw: Slow(sdk.message)
    with pytest.raises(LlmError) as exc:
        AnthropicLlmClient("key", "claude-opus-5-5", client=sdk, deadline_seconds=0.01).complete("p")
    assert exc.value.usage_known is False


def test_cache_prefix_goes_first_with_cache_mark_and_cache_tokens_are_read() -> None:
    from app.integrations.llm.base import LlmAttachment

    msg = _msg()
    msg.usage = SimpleNamespace(input_tokens=300, output_tokens=20, cache_creation_input_tokens=0,
                                cache_read_input_tokens=9_000, iterations=None)
    sdk = _Sdk(msg)
    client = AnthropicLlmClient("key", "claude-opus-5-5", client=sdk)
    image = LlmAttachment(kind="image", media_type="image/jpeg", data=b"\xff\xd8x")
    result = client.complete("이 묶음 쪽 글", attachments=[image], cache_prefix="계획 전체")
    blocks = sdk.kwargs["messages"][0]["content"]
    assert [b["type"] for b in blocks] == ["text", "image", "text"]
    assert blocks[0] == {"type": "text", "text": "계획 전체", "cache_control": {"type": "ephemeral"}}
    assert blocks[2]["text"] == "이 묶음 쪽 글"
    # 제공사 input_tokens는 캐시 밖 입력만이라 캐시 읽은 것을 더해 입력 전체로 센다
    assert (result.input_tokens, result.cache_read_tokens, result.cache_write_tokens) == (9_300, 9_000, 0)
    assert result.attempts[0].cache_read_tokens == 9_000
