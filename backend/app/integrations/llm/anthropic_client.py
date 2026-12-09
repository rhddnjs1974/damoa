"""Claude API 클라이언트(외부 제공 기능, 11/16 결정: Claude Opus 5.5). 공식 SDK `anthropic`(Apache-2.0).

- 스트리밍으로 보내고 다 받은 메시지를 쓴다(긴 출력에서 HTTP 시간 초과를 피함).
- json_schema를 주면 구조화 출력(output_config.format)으로 그 꼴의 JSON만 받는다.
- 안전 기준 거절에 대비해 서버 쪽 대체(fallbacks "default", 베타 server-side-fallback-2026-07-01)를 켠다.
  대체가 일어나면 시도마다 그 모델 단가로 비용을 센다(usage.iterations).
  서버 쪽 대체가 없는 모델(Claude Haiku 5.5, 6번 묶음 AI 분류)은 fallback=False로 만들어 이 칸을 보내지 않는다.
- 프롬프트·응답 원문과 API 키는 로그·예외에 넣지 않는다. 오류는 종류와 상태 코드만.
- DB를 쓰지 않는다(경계 규칙). 기록은 domain/services/ai_usage.call_llm이 한다.
"""

from __future__ import annotations

import base64
import time
from collections.abc import Sequence
from typing import Any

import anthropic

from app.integrations.llm.base import (
    LlmAttachment,
    LlmAttempt,
    LlmError,
    LlmRefusedError,
    LlmResult,
    LlmTruncatedError,
)

__all__ = ["AnthropicLlmClient"]

FALLBACK_BETA = "server-side-fallback-2026-07-01"
DEFAULT_MAX_OUTPUT = 16_000
# 함수 최대 300초(Vercel) 안에서 끝내려는 전체 시간 상한. 넘으면 끊고 실패로 기록(비용은 모름 → NULL)
TOTAL_DEADLINE_SECONDS = 250.0


def _usage_tokens(usage: Any) -> tuple[int, int, int, int]:
    """(입력 전체, 출력, 캐시에 쓴 입력, 캐시에서 읽은 입력). 제공사의 input_tokens는 캐시 밖 입력만이라 셋을 더한다."""
    def n(name: str) -> int:
        return int(getattr(usage, name, 0) or 0)

    write, read = n("cache_creation_input_tokens"), n("cache_read_input_tokens")
    return n("input_tokens") + write + read, n("output_tokens"), write, read


def _content(prompt: str, attachments: Sequence[LlmAttachment],
             cache_prefix: str | None = None) -> str | list[dict[str, Any]]:
    """첨부가 없으면 글자 그대로. 있으면 이미지·문서 블록을 앞에 두고 지시문을 뒤에(공식 문서 권장 순서).
    cache_prefix가 있으면 그 글을 맨 앞 블록으로 두고 캐시 표시를 단다(여러 호출이 같은 앞부분을 다시 읽지 않게)."""
    if not attachments and not cache_prefix:
        return prompt
    blocks: list[dict[str, Any]] = []
    if cache_prefix:
        blocks.append({"type": "text", "text": cache_prefix, "cache_control": {"type": "ephemeral"}})
    for a in attachments:
        data = base64.standard_b64encode(a.data).decode("ascii")
        block_type = "document" if a.kind == "pdf" else "image"
        blocks.append({"type": block_type, "source": {"type": "base64", "media_type": a.media_type, "data": data}})
    blocks.append({"type": "text", "text": prompt})
    return blocks


class AnthropicLlmClient:
    provider = "anthropic"

    def __init__(self, api_key: str, model: str, *, client: Any | None = None,
                 deadline_seconds: float = TOTAL_DEADLINE_SECONDS, fallback: bool = True) -> None:
        self.model = model
        self.deadline_seconds = deadline_seconds
        self.fallback = fallback
        # 읽기가 60초 멈추면 끊고, 재시도는 하지 않는다(재시도까지 하면 300초를 넘을 수 있음)
        self._client = client or anthropic.Anthropic(
            api_key=api_key, timeout=anthropic.Timeout(60.0, connect=10.0), max_retries=0
        )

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
        output_config: dict[str, Any] = {"effort": effort or "medium"}
        if json_schema is not None:
            output_config["format"] = {"type": "json_schema", "schema": json_schema}
        kwargs: dict[str, Any] = {
            "model": self.model,
            "max_tokens": max_output_tokens or DEFAULT_MAX_OUTPUT,
            "messages": [{"role": "user", "content": _content(prompt, attachments, cache_prefix)}],
            "output_config": output_config,
        }
        if self.fallback:
            kwargs["betas"] = [FALLBACK_BETA]
            kwargs["fallbacks"] = "default"
        if system:
            kwargs["system"] = system
        deadline = time.monotonic() + self.deadline_seconds
        stream_request_id: str | None = None
        try:
            with self._client.beta.messages.stream(**kwargs) as stream:
                # 스트리밍에서는 요청 ID가 최종 메시지가 아니라 응답 헤더에 있다(11/16 실제 호출에서 비어 있던 것)
                stream_request_id = getattr(stream, "request_id", None)
                for _event in stream:
                    if time.monotonic() > deadline:
                        raise LlmError("Claude API 응답이 너무 오래 걸려 끊었습니다", request_id=stream_request_id,
                                       usage_known=False)
                message = stream.get_final_message()
        except anthropic.APIStatusError as exc:
            # 스트림 중간 오류도 여기로 온다. 제공사가 센 토큰을 모르므로 비용은 NULL
            raise LlmError(f"Claude API 오류 {exc.status_code} ({type(exc).__name__})",
                           request_id=getattr(exc, "request_id", None), usage_known=False) from None
        except anthropic.APIConnectionError as exc:
            raise LlmError(f"Claude API 연결 실패 ({type(exc).__name__})", usage_known=False) from None

        attempts = self._attempts(message)
        input_tokens = sum(a.input_tokens for a in attempts)
        output_tokens = sum(a.output_tokens for a in attempts)
        cache_write = sum(a.cache_write_tokens for a in attempts)
        cache_read = sum(a.cache_read_tokens for a in attempts)
        request_id = getattr(message, "_request_id", None) or stream_request_id
        if message.stop_reason == "refusal":
            raise LlmRefusedError("모델이 요청을 거절했습니다", input_tokens=input_tokens,
                                  output_tokens=output_tokens, request_id=request_id, attempts=attempts)
        if message.stop_reason == "max_tokens":
            raise LlmTruncatedError("출력 한도에 걸려 응답이 잘렸습니다", input_tokens=input_tokens,
                                    output_tokens=output_tokens, request_id=request_id, attempts=attempts)
        text = "".join(block.text for block in message.content if getattr(block, "type", "") == "text")
        return LlmResult(
            text=text, input_tokens=input_tokens, output_tokens=output_tokens, model=message.model,
            request_id=request_id, attempts=attempts, cache_write_tokens=cache_write, cache_read_tokens=cache_read,
        )

    def _attempts(self, message: Any) -> tuple[LlmAttempt, ...]:
        """시도별 토큰. usage.iterations가 시도마다의 기준이고, 없으면 최상위 usage 하나."""
        usage = getattr(message, "usage", None)
        iterations = getattr(usage, "iterations", None) or []
        out: list[LlmAttempt] = []
        for entry in iterations:
            model = getattr(entry, "model", None)
            if not model:
                # 대체 모델이 낸 시도는 최종 응답 모델, 그 앞의(거절된) 시도는 요청한 모델
                model = message.model if getattr(entry, "type", "") == "fallback_message" else self.model
            i, o, w, r = _usage_tokens(entry)
            out.append(LlmAttempt(model=str(model), input_tokens=i, output_tokens=o, cache_write_tokens=w,
                                  cache_read_tokens=r))
        if not out:
            i, o, w, r = _usage_tokens(usage)
            out.append(LlmAttempt(model=str(getattr(message, "model", self.model)), input_tokens=i, output_tokens=o,
                                  cache_write_tokens=w, cache_read_tokens=r))
        return tuple(out)
