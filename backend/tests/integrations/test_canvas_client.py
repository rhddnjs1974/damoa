"""CanvasClient: while(1); 제거, 페이지네이션, 오류 매핑, 시간 초과."""

import httpx
import pytest

from app.integrations.lms.base import (
    LmsAuthError,
    LmsError,
    LmsPermissionError,
    LmsRateLimitError,
    LmsTimeoutError,
)
from app.integrations.lms.canvas.auth import BearerTokenAuth
from app.integrations.lms.canvas.client import CanvasClient, parse_canvas_json, strip_json_prefix
from tests.integrations.canvas_fake import BASE_URL, FAKE_TOKEN, FakeCanvas, link_header, load_fixture

# --- while(1); 제거 -------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('while(1);{"id": 1}', {"id": 1}),
        ('while(1);[1, 2]', [1, 2]),
        ('﻿  while(1);{"a": "b"}', {"a": "b"}),  # BOM·공백 뒤에 붙은 경우
        ('{"id": 1}', {"id": 1}),  # 토큰 인증 응답은 접두어가 없다
        ("[]", []),
        ("", None),
    ],
)
def test_parse_canvas_json_handles_prefix(text, expected):
    assert parse_canvas_json(text) == expected


def test_strip_json_prefix_only_removes_leading_prefix():
    assert strip_json_prefix('{"code": "while(1);"}') == '{"code": "while(1);"}'


@pytest.mark.parametrize("while1", [True, False])
def test_get_json_with_and_without_while1(while1):
    fake = FakeCanvas(while1=while1)
    fake.add_json("/api/v1/users/self", load_fixture("users_self.json"))
    with CanvasClient(BASE_URL, BearerTokenAuth(FAKE_TOKEN), transport=fake.transport) as client:
        data = client.get_json("/api/v1/users/self")
    assert data["id"] == 1001
    assert fake.requests[0].headers["Accept"] == "application/json"


def test_invalid_json_raises_lms_error(fake_canvas, canvas_client):
    fake_canvas.add_text("/api/v1/users/self", "while(1);{not json", headers={"Content-Type": "application/json"})
    with pytest.raises(LmsError):
        canvas_client.get_json("/api/v1/users/self")


def test_html_login_page_is_auth_error(fake_canvas, canvas_client):
    html = "<!DOCTYPE html><html><body><form action='/login/canvas'>login</form></body></html>"
    fake_canvas.add_text("/api/v1/users/self", html, headers={"Content-Type": "text/html"})
    with pytest.raises(LmsAuthError):
        canvas_client.get_json("/api/v1/users/self")


# --- 페이지네이션 -------------------------------------------------------------------


def _add_two_course_pages(fake: FakeCanvas, next_url: str) -> None:
    page1_url = f"{BASE_URL}/api/v1/courses?include%5B%5D=term&page=1&per_page=100"
    fake.add_json(
        "/api/v1/courses",
        load_fixture("courses_page1.json"),
        headers={"Link": link_header(current=page1_url, next=next_url, first=page1_url)},
    )
    fake.add_json(
        "/api/v1/courses",
        load_fixture("courses_page2.json"),
        page="2",
        headers={"Link": link_header(current=next_url, first=page1_url, last=next_url)},
    )


def test_pagination_follows_link_next_until_last_page(fake_canvas, canvas_client):
    next_url = f"{BASE_URL}/api/v1/courses?include%5B%5D=term&page=2&per_page=100"
    _add_two_course_pages(fake_canvas, next_url)

    rows = canvas_client.get_paginated("/api/v1/courses", [("per_page", "100"), ("include[]", "term")])

    assert [row["id"] for row in rows] == [201, 202, 203, 204, 205, 206]
    assert len(fake_canvas.requests) == 2
    second = fake_canvas.requests[1]
    assert second.url.params["page"] == "2"
    # next URL의 쿼리를 그대로 쓰고, 파라미터를 중복으로 붙이지 않는다
    assert second.url.params.get_list("include[]") == ["term"]
    assert second.url.params.get_list("per_page") == ["100"]
    assert second.headers["Authorization"] == f"Bearer {FAKE_TOKEN}"


def test_pagination_upgrades_http_next_link_to_https(fake_canvas, canvas_client):
    # 프록시 뒤 서버가 Link를 http://로 주는 경우에도 https로 이어서 받는다
    _add_two_course_pages(fake_canvas, "http://canvas.test/api/v1/courses?page=2&per_page=100")
    rows = canvas_client.get_paginated("/api/v1/courses")
    assert len(rows) == 6
    assert fake_canvas.requests[1].url.scheme == "https"


def test_pagination_refuses_next_link_to_other_host(fake_canvas, canvas_client):
    _add_two_course_pages(fake_canvas, "https://evil.test/api/v1/courses?page=2")
    with pytest.raises(LmsError):
        canvas_client.get_paginated("/api/v1/courses")
    assert all(r.url.host == "canvas.test" for r in fake_canvas.requests)


def test_paginated_endpoint_must_return_list(fake_canvas, canvas_client):
    fake_canvas.add_json("/api/v1/courses", {"not": "a list"})
    with pytest.raises(LmsError):
        canvas_client.get_paginated("/api/v1/courses")


def test_absolute_api_url_to_other_host_is_refused(fake_canvas, canvas_client):
    with pytest.raises(LmsError):
        canvas_client.get_json("https://evil.test/api/v1/users/self")
    assert fake_canvas.requests == []


# --- 오류 매핑 -----------------------------------------------------------------------


def test_401_invalid_token_is_auth_error(fake_canvas, canvas_client):
    fake_canvas.add_json(
        "/api/v1/users/self",
        load_fixture("error_invalid_token.json"),
        status=401,
        headers={"WWW-Authenticate": 'Bearer realm="canvas-lms"'},
    )
    with pytest.raises(LmsAuthError) as exc_info:
        canvas_client.get_json("/api/v1/users/self")
    assert exc_info.value.status_code == 401
    assert exc_info.value.path == "/api/v1/users/self"
    assert FAKE_TOKEN not in str(exc_info.value)


def test_401_unauthorized_action_is_permission_error(fake_canvas, canvas_client):
    fake_canvas.add_json("/api/v1/courses/201/files", load_fixture("error_unauthorized_action.json"), status=401)
    with pytest.raises(LmsPermissionError) as exc_info:
        canvas_client.get_paginated("/api/v1/courses/201/files")
    assert "권한" in str(exc_info.value)


def test_401_localized_message_only_is_permission_error(fake_canvas, canvas_client):
    # status 값이 없거나 번역돼 있어도 메시지로 '권한 없음'을 알아본다
    body = {"errors": [{"message": "사용자에게 이 동작을 수행할 권한이 없음"}]}
    fake_canvas.add_json("/api/v1/courses/201/folders", body, status=401)
    with pytest.raises(LmsPermissionError):
        canvas_client.get_json("/api/v1/courses/201/folders")


@pytest.mark.parametrize(("permission_scoped", "expected"), [(True, LmsPermissionError), (False, LmsAuthError)])
def test_401_ambiguous_body_uses_endpoint_hint(fake_canvas, canvas_client, permission_scoped, expected):
    fake_canvas.add_text("/api/v1/courses/201/files", "", status=401)
    with pytest.raises(expected):
        canvas_client.get_json("/api/v1/courses/201/files", permission_scoped=permission_scoped)


def test_403_rate_limit_is_rate_limit_error(fake_canvas, canvas_client):
    fake_canvas.add_text(
        "/api/v1/courses",
        "403 Forbidden (Rate Limit Exceeded)",
        status=403,
        headers={"X-Rate-Limit-Remaining": "0.0"},
    )
    with pytest.raises(LmsRateLimitError):
        canvas_client.get_paginated("/api/v1/courses")


def test_403_other_is_permission_error(fake_canvas, canvas_client):
    fake_canvas.add_json("/api/v1/courses", {"errors": [{"message": "forbidden"}]}, status=403)
    with pytest.raises(LmsPermissionError):
        canvas_client.get_paginated("/api/v1/courses")


def test_redirect_to_login_is_auth_error(fake_canvas, canvas_client):
    fake_canvas.add(
        "/api/v1/users/self",
        lambda request: httpx.Response(302, headers={"Location": f"{BASE_URL}/learningx/login"}),
    )
    with pytest.raises(LmsAuthError):
        canvas_client.get_json("/api/v1/users/self")


@pytest.mark.parametrize(("status", "expected"), [(404, LmsError), (500, LmsError), (429, LmsRateLimitError)])
def test_other_status_codes(fake_canvas, canvas_client, status, expected):
    fake_canvas.add_json("/api/v1/users/self", {"errors": [{"message": "x"}]}, status=status)
    with pytest.raises(expected) as exc_info:
        canvas_client.get_json("/api/v1/users/self")
    assert exc_info.value.status_code == status


def test_timeout_is_timeout_error(fake_canvas, canvas_client):
    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    fake_canvas.add("/api/v1/users/self", slow)
    with pytest.raises(LmsTimeoutError):
        canvas_client.get_json("/api/v1/users/self")


def test_network_error_is_lms_error(fake_canvas, canvas_client):
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    fake_canvas.add("/api/v1/users/self", down)
    with pytest.raises(LmsError):
        canvas_client.get_json("/api/v1/users/self")


def test_error_messages_never_contain_secret_or_query(fake_canvas, canvas_client):
    fake_canvas.add_json(
        "/files/9001/download",
        {"errors": [{"message": "Invalid access token."}]},
        status=401,
        headers={"WWW-Authenticate": 'Bearer realm="canvas-lms"'},
    )
    with pytest.raises(LmsAuthError) as exc_info:
        canvas_client.download(f"{BASE_URL}/files/9001/download?download_frd=1&verifier=FAKE")
    text = f"{exc_info.value} {exc_info.value.path}"
    assert FAKE_TOKEN not in text
    assert "verifier" not in text


def test_invalid_base_url_rejected():
    with pytest.raises(ValueError):
        CanvasClient("eclass3.cau.ac.kr", BearerTokenAuth(FAKE_TOKEN))
