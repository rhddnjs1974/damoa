"""테스트·시연용 가짜 LLM 클라이언트. 네트워크·과금 없음.

토큰 수를 직접 정하지 않으면 공백으로 나눈 단어 수를 토큰 수처럼 돌려준다(실제 토크나이저 아님).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.integrations.llm.base import LlmResult


@dataclass
class FakeLlmClient:
    provider: str = "fake"
    model: str = "fake-model"
    reply: str = "가짜 응답입니다."
    input_tokens: int | None = None  # None이면 프롬프트 단어 수
    output_tokens: int | None = None  # None이면 reply 단어 수
    request_id: str | None = "fake-request"
    error: Exception | None = None  # 넣으면 complete()가 이 예외를 던진다
    calls: list[dict[str, object]] = field(default_factory=list)  # 받은 호출(테스트 확인용)

    def complete(
        self,
        prompt: str,
        *,
        system: str | None = None,
        max_output_tokens: int | None = None,
    ) -> LlmResult:
        self.calls.append({"prompt": prompt, "system": system, "max_output_tokens": max_output_tokens})
        if self.error is not None:
            raise self.error
        input_tokens = self.input_tokens
        if input_tokens is None:
            input_tokens = len(prompt.split()) + len((system or "").split())
        output_tokens = self.output_tokens if self.output_tokens is not None else len(self.reply.split())
        return LlmResult(
            text=self.reply,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            model=self.model,
            request_id=self.request_id,
        )
