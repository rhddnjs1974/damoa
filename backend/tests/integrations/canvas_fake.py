"""테스트용 가짜 Canvas 서버(httpx.MockTransport). 실제 네트워크는 쓰지 않는다.

픽스처 JSON은 tests/fixtures/canvas/ 의 합성 데이터만 쓴다(실제 응답 복사 금지).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

FIXTURE_DIR = Path(__file__).resolve().parent.parent / "fixtures" / "canvas"
HOST = "canvas.test"
BASE_URL = f"https://{HOST}"
FAKE_TOKEN = "FAKE-TOKEN-do-not-leak"
FAKE_COOKIE = "_normandy_session=FAKE-SESSION-do-not-leak; log_session_id=FAKE"


def load_fixture(name: str) -> Any:
    return json.loads((FIXTURE_DIR / name).read_text(encoding="utf-8"))


def link_header(**rels: str) -> str:
    """link_header(next="https://...", current="https://...") → Link 헤더 문자열."""
    return ", ".join(f'<{url}>; rel="{rel}"' for rel, url in rels.items())


Handler = Callable[[httpx.Request], httpx.Response]


class FakeCanvas:
    """(호스트, 경로, page 파라미터)별로 응답을 등록하고, 받은 요청을 기록한다."""

    def __init__(self, *, while1: bool = True) -> None:
        self.while1 = while1  # True면 세션 쿠키 응답처럼 본문 앞에 while(1); 를 붙인다
        self.requests: list[httpx.Request] = []
        self._routes: dict[tuple[str, str, str | None], Handler] = {}

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def add_json(
        self,
        path: str,
        data: Any,
        *,
        status: int = 200,
        headers: dict[str, str] | None = None,
        page: str | None = None,
        host: str = HOST,
        while1: bool | None = None,
    ) -> None:
        prefix = "while(1);" if (self.while1 if while1 is None else while1) else ""
        body = (prefix + json.dumps(data, ensure_ascii=False)).encode("utf-8")
        all_headers = {"Content-Type": "application/json; charset=utf-8", **(headers or {})}
        self.add(path, lambda request: httpx.Response(status, headers=all_headers, content=body), page=page, host=host)

    def add_text(
        self,
        path: str,
        text: str,
        *,
        status: int = 200,
        headers: dict[str, str] | None = None,
        host: str = HOST,
    ) -> None:
        self.add(path, lambda request: httpx.Response(status, headers=headers or {}, text=text), host=host)

    def add(self, path: str, handler: Handler, *, page: str | None = None, host: str = HOST) -> None:
        self._routes[(host, path, page)] = handler

    def requests_to(self, path: str) -> list[httpx.Request]:
        return [r for r in self.requests if r.url.path == path]

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        key = (request.url.host, request.url.path, request.url.params.get("page"))
        handler = self._routes.get(key)
        if handler is None:
            return httpx.Response(404, json={"errors": [{"message": "The specified resource does not exist."}]})
        return handler(request)
