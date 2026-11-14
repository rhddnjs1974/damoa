"""Canvas REST API용 얇은 httpx 래퍼(동기).

하는 일
- base URL(예: https://eclass3.cau.ac.kr) 기준으로 GET
- 응답 앞의 `while(1);` 제거 후 JSON 파싱(세션 쿠키로 부르면 붙어 옴, 토큰이면 안 붙음)
- Link 헤더 rel="next"를 따라 끝 페이지까지 모음
- HTTP 오류 → LmsError 계층으로 변환(401 인증/권한 구분, 403 요청 한도, 시간 초과)
- 인증 헤더는 Canvas 호스트(같은 origin)에만 보낸다. 다른 호스트 URL은 거부하거나(API) 인증 없이(파일 다운로드) 보낸다.

하지 않는 일: 응답을 DTO로 바꾸기(mapper.py), 어떤 엔드포인트를 부를지 정하기(adapter.py).
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

import httpx

from app.integrations.lms.base import (
    LmsAuthError,
    LmsError,
    LmsPermissionError,
    LmsRateLimitError,
    LmsTimeoutError,
)

WHILE1_PREFIX = "while(1);"
DEFAULT_TIMEOUT = httpx.Timeout(20.0, connect=10.0)
USER_AGENT = "damoa-capstone-prototype/0.1"
MAX_PAGES = 200  # 무한 루프 방지용 상한
MAX_REDIRECTS = 5
MAX_DOWNLOAD_BYTES = 100 * 1024 * 1024  # 첨부 파일 1개 최대 100MB

Params = Sequence[tuple[str, str]] | dict[str, str] | None


def strip_json_prefix(text: str) -> str:
    """Canvas의 JSON 하이재킹 방지 접두어 `while(1);`를 떼어 낸다(없으면 그대로)."""
    body = text.lstrip("﻿").lstrip()
    if body.startswith(WHILE1_PREFIX):
        body = body[len(WHILE1_PREFIX) :]
    return body


def parse_canvas_json(text: str) -> Any:
    """`while(1);` 제거 후 JSON 파싱. 빈 본문은 None. 잘못된 JSON은 ValueError."""
    body = strip_json_prefix(text).strip()
    if body == "":
        return None
    return json.loads(body)


class CanvasClient:
    def __init__(
        self,
        base_url: str,
        auth: httpx.Auth,
        *,
        timeout: httpx.Timeout | float = DEFAULT_TIMEOUT,
        transport: httpx.BaseTransport | None = None,
        max_pages: int = MAX_PAGES,
        max_download_bytes: int = MAX_DOWNLOAD_BYTES,
    ) -> None:
        base = httpx.URL(base_url.strip().rstrip("/"))
        if base.scheme not in ("https", "http") or not base.host:
            raise ValueError("CANVAS_BASE_URL은 https://호스트 형태여야 합니다")
        self.base_url = str(base)
        self._base = base
        self._auth = auth
        self.max_pages = max_pages
        self.max_download_bytes = max_download_bytes
        # 리다이렉트는 직접 처리한다(인증 헤더가 다른 호스트로 새지 않게)
        self._http = httpx.Client(
            timeout=timeout,
            transport=transport,
            follow_redirects=False,
            headers={"User-Agent": USER_AGENT},
        )

    # --- 자원 정리 -----------------------------------------------------------

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> CanvasClient:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    # --- 공개 메서드 -----------------------------------------------------------

    def get_json(self, path_or_url: str, params: Params = None, *, permission_scoped: bool = False) -> Any:
        """GET 한 번 → JSON.

        permission_scoped=True: 이 엔드포인트의 401은 보통 '권한 없음'이다(예: /courses/:id/files).
        응답만으로 인증 실패인지 권한 부족인지 구분이 안 될 때 이 값으로 정한다.
        """
        response = self._get(self._api_url(path_or_url), params, permission_scoped)
        return self._json(response)

    def get_paginated(
        self, path_or_url: str, params: Params = None, *, permission_scoped: bool = False
    ) -> list[Any]:
        """Link 헤더 rel="next"를 따라가며 모든 페이지의 배열을 이어 붙인다."""
        results: list[Any] = []
        url = self._api_url(path_or_url)
        page_params = params
        for _ in range(self.max_pages):
            response = self._get(url, page_params, permission_scoped)
            data = self._json(response)
            if not isinstance(data, list):
                raise LmsError("목록(JSON 배열) 응답을 기대했지만 다른 형식이 왔습니다", path=url.path)
            results.extend(data)
            next_url = response.links.get("next", {}).get("url")
            if not next_url:
                return results
            # next URL에는 이미 쿼리(page, per_page 등)가 들어 있다
            url = self._api_url(next_url)
            page_params = None
        raise LmsError(f"페이지가 {self.max_pages}개를 넘었습니다(중단)", path=url.path)

    def download(self, url: str) -> bytes:
        """파일 다운로드. Canvas 호스트로는 인증을 붙이고, 다른 호스트(파일 서버)로는 붙이지 않는다."""
        current = self._base.join(url)
        for _ in range(MAX_REDIRECTS + 1):
            trusted = self._same_origin(current)
            target = trusted if trusted is not None else current
            if trusted is None and target.scheme != "https":
                raise LmsError("https가 아닌 외부 주소로는 다운로드하지 않습니다", path=target.path)
            auth = self._auth if trusted is not None else None
            try:
                with self._http.stream("GET", target, auth=auth, headers={"Accept": "*/*"}) as response:
                    if response.is_redirect:
                        location = response.headers["location"]
                        if "login" in location.lower():
                            # 세션 만료·인증 실패면 Canvas가 로그인(SSO) 화면으로 보낸다. 따라가면 로그인 HTML을
                            # 파일 내용으로 돌려주게 되므로 API 호출(_raise_for_status)과 똑같이 인증 실패로 본다.
                            raise LmsAuthError(
                                f"로그인 페이지로 이동시킴({response.status_code}) — 세션 만료 또는 인증 정보 확인",
                                status_code=response.status_code,
                                path=target.path,
                            )
                        current = target.join(location)
                        continue
                    if response.status_code >= 300:
                        response.read()
                        self._raise_for_status(response, permission_scoped=True)
                    return self._read_limited(response)
            except httpx.TimeoutException:
                raise LmsTimeoutError("파일 다운로드 시간 초과", path=target.path) from None
            except httpx.TransportError as exc:
                raise LmsError(f"파일 다운로드 중 네트워크 오류({type(exc).__name__})", path=target.path) from None
        raise LmsError("리다이렉트가 너무 많습니다", path=current.path)

    # --- 내부 -----------------------------------------------------------------

    def _same_origin(self, url: httpx.URL) -> httpx.URL | None:
        """Canvas 호스트와 같은 origin이면 그 URL(필요하면 https로 올림), 아니면 None."""
        base = self._base
        if url.host != base.host:
            return None
        if url.scheme == base.scheme and url.port == base.port:
            return url
        # 프록시 뒤 서버가 Link 헤더를 http://로 주는 경우 → https로 올려서 사용(내리는 것은 금지)
        if base.scheme == "https" and url.scheme == "http" and url.port is None and base.port is None:
            return url.copy_with(scheme="https")
        return None

    def _api_url(self, path_or_url: str) -> httpx.URL:
        url = self._base.join(path_or_url)
        trusted = self._same_origin(url)
        if trusted is None:
            # 토큰이 다른 호스트로 새는 것을 막는다
            raise LmsError("Canvas 호스트가 아닌 주소는 호출하지 않습니다", path=url.path)
        return trusted

    def _get(self, url: httpx.URL, params: Params, permission_scoped: bool) -> httpx.Response:
        try:
            response = self._http.get(
                url, params=params, auth=self._auth, headers={"Accept": "application/json"}
            )
        except httpx.TimeoutException:
            raise LmsTimeoutError("Canvas 응답 시간 초과", path=url.path) from None
        except httpx.TransportError as exc:
            # 예외 원문은 숨긴다(요청 URL의 쿼리 등이 섞일 수 있음)
            raise LmsError(f"Canvas 연결 오류({type(exc).__name__})", path=url.path) from None
        self._raise_for_status(response, permission_scoped)
        return response

    def _json(self, response: httpx.Response) -> Any:
        text = response.text
        try:
            return parse_canvas_json(text)
        except ValueError:
            path = response.request.url.path
            head = text.lstrip()[:2000].lower()
            if head.startswith("<") and "login" in head:
                raise LmsAuthError(
                    "JSON 대신 로그인 페이지(HTML)가 왔습니다 — 세션 만료 또는 인증 정보 확인", path=path
                ) from None
            raise LmsError("Canvas 응답을 JSON으로 읽을 수 없습니다", path=path) from None

    def _read_limited(self, response: httpx.Response) -> bytes:
        chunks: list[bytes] = []
        total = 0
        for chunk in response.iter_bytes():
            total += len(chunk)
            if total > self.max_download_bytes:
                raise LmsError(
                    f"파일이 너무 큽니다(최대 {self.max_download_bytes} bytes)", path=response.request.url.path
                )
            chunks.append(chunk)
        return b"".join(chunks)

    def _raise_for_status(self, response: httpx.Response, permission_scoped: bool) -> None:
        status = response.status_code
        if status < 300:
            return
        path = response.request.url.path

        if status < 400:
            location = response.headers.get("location", "").lower()
            if "login" in location:
                raise LmsAuthError(
                    f"로그인 페이지로 이동시킴({status}) — 세션 만료 또는 인증 정보 확인", status_code=status, path=path
                )
            raise LmsError(f"예상하지 못한 리다이렉트({status})", status_code=status, path=path)

        state, messages = _error_detail(response)
        detail = f": {messages[0][:200]}" if messages else ""
        lowered = " ".join(messages).lower()

        if status == 401:
            if _looks_unauthenticated(response, state, lowered):
                raise LmsAuthError(f"Canvas 인증 실패(401) — 토큰/쿠키 없음·오류·만료{detail}", status_code=401, path=path)
            if _looks_forbidden(state, lowered):
                raise LmsPermissionError(f"Canvas 권한 없음(401){detail}", status_code=401, path=path)
            if permission_scoped:
                raise LmsPermissionError(f"Canvas 권한 없음(401){detail}", status_code=401, path=path)
            raise LmsAuthError(f"Canvas 인증 실패(401){detail}", status_code=401, path=path)

        if status == 403:
            if _looks_rate_limited(response):
                raise LmsRateLimitError("Canvas 요청 한도 초과(403) — 잠시 후 다시 시도", status_code=403, path=path)
            raise LmsPermissionError(f"Canvas 접근 거부(403){detail}", status_code=403, path=path)

        if status == 429:
            raise LmsRateLimitError("Canvas 요청 한도 초과(429) — 잠시 후 다시 시도", status_code=429, path=path)
        if status == 404:
            raise LmsError(f"Canvas에서 찾을 수 없음(404){detail}", status_code=404, path=path)
        raise LmsError(f"Canvas 오류({status}){detail}", status_code=status, path=path)


# --- 오류 응답 해석 (Canvas 공개 소스 기준) ---------------------------------------
# 로그인 안 됨:   401 + WWW-Authenticate 헤더, {"status":"unauthenticated", ...} 또는 "Invalid access token."
# 권한 없음:      401 + {"status":"unauthorized","errors":[{"message":"user not authorized to perform that action"}]}
#                (eClass는 메시지가 한국어: "사용자에게 이 동작을 수행할 권한이 없음")
# 요청 한도 초과: 403 + "403 Forbidden (Rate Limit Exceeded)", X-Rate-Limit-Remaining 헤더


def _error_detail(response: httpx.Response) -> tuple[str | None, list[str]]:
    """오류 응답 본문에서 (status 문자열, 메시지 목록)을 뽑는다. 실패하면 (None, [])."""
    try:
        data = parse_canvas_json(response.text)
    except ValueError:
        return None, []
    if not isinstance(data, dict):
        return None, []
    state = data.get("status") if isinstance(data.get("status"), str) else None
    messages: list[str] = []
    errors = data.get("errors")
    if isinstance(errors, list):
        for err in errors:
            if isinstance(err, dict) and isinstance(err.get("message"), str):
                messages.append(err["message"])
            elif isinstance(err, str):
                messages.append(err)
    elif isinstance(errors, dict):
        for value in errors.values():
            if isinstance(value, str):
                messages.append(value)
    if isinstance(data.get("message"), str):
        messages.append(data["message"])
    return state, messages


def _looks_unauthenticated(response: httpx.Response, state: str | None, lowered: str) -> bool:
    if "www-authenticate" in response.headers:
        return True
    if state and state.lower() == "unauthenticated":
        return True
    keywords = ("invalid access token", "authentication required", "authorization required", "expired")
    return any(word in lowered for word in keywords)


def _looks_forbidden(state: str | None, lowered: str) -> bool:
    if state and state.lower() == "unauthorized":
        return True
    keywords = ("not authorized", "권한이 없", "권한 없")
    return any(word in lowered for word in keywords)


def _looks_rate_limited(response: httpx.Response) -> bool:
    if "rate limit" in response.text[:2000].lower():
        return True
    remaining = response.headers.get("x-rate-limit-remaining")
    if remaining is None:
        return False
    try:
        return float(remaining) <= 0
    except ValueError:
        return False
