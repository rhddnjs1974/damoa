"""Canvas 인증: 토큰/쿠키 헤더, 비밀값 노출 방지, OAuth2 골격, 설정에서 인증 고르기."""

from types import SimpleNamespace

import pytest

from app.integrations.lms.base import LmsAuthError, LmsNotSupportedError
from app.integrations.lms.canvas.auth import BearerTokenAuth, OAuth2Auth, SessionCookieAuth
from app.integrations.lms.canvas.client import CanvasClient
from app.integrations.lms.registry import canvas_auth_from_settings
from tests.integrations.canvas_fake import BASE_URL, FAKE_COOKIE, FAKE_TOKEN, FakeCanvas, load_fixture


def _call_users_self(auth) -> FakeCanvas:
    fake = FakeCanvas()
    fake.add_json("/api/v1/users/self", load_fixture("users_self.json"))
    with CanvasClient(BASE_URL, auth, transport=fake.transport) as client:
        client.get_json("/api/v1/users/self")
    return fake


def test_bearer_token_sets_authorization_header_only():
    fake = _call_users_self(BearerTokenAuth(FAKE_TOKEN))
    request = fake.requests[0]
    assert request.headers["Authorization"] == f"Bearer {FAKE_TOKEN}"
    assert "Cookie" not in request.headers


def test_session_cookie_full_header_is_sent_as_is():
    fake = _call_users_self(SessionCookieAuth(FAKE_COOKIE))
    request = fake.requests[0]
    assert request.headers["Cookie"] == FAKE_COOKIE
    assert "Authorization" not in request.headers


def test_session_cookie_bare_value_uses_cookie_name():
    fake = _call_users_self(SessionCookieAuth("FAKEVALUE"))
    assert fake.requests[0].headers["Cookie"] == "_normandy_session=FAKEVALUE"

    fake = _call_users_self(SessionCookieAuth("FAKEVALUE", cookie_name="canvas_session"))
    assert fake.requests[0].headers["Cookie"] == "canvas_session=FAKEVALUE"


def test_session_cookie_accepts_copied_cookie_prefix():
    fake = _call_users_self(SessionCookieAuth("Cookie: a=1; b=2"))
    assert fake.requests[0].headers["Cookie"] == "a=1; b=2"


@pytest.mark.parametrize("auth", [BearerTokenAuth(FAKE_TOKEN), SessionCookieAuth(FAKE_COOKIE)])
def test_repr_hides_secret(auth):
    assert "do-not-leak" not in repr(auth)
    assert "do-not-leak" not in str(auth)


@pytest.mark.parametrize("bad", ["", "   ", "abc\r\nX-Evil: 1", "abc\ndef"])
def test_empty_or_multiline_secret_rejected_without_echo(bad):
    with pytest.raises(ValueError) as exc_info:
        BearerTokenAuth(bad)
    assert "Evil" not in str(exc_info.value)
    with pytest.raises(ValueError):
        SessionCookieAuth(bad)


def test_surrounding_whitespace_from_copy_paste_is_trimmed():
    fake = _call_users_self(BearerTokenAuth(f"  {FAKE_TOKEN}\n"))
    assert fake.requests[0].headers["Authorization"] == f"Bearer {FAKE_TOKEN}"


def test_oauth2_skeleton_is_not_implemented():
    auth = OAuth2Auth(BASE_URL, "client-id", "FAKE-SECRET", "http://localhost:8000/callback")
    with pytest.raises(LmsNotSupportedError):
        auth.authorization_url(state="xyz")
    with pytest.raises(LmsNotSupportedError):
        auth.exchange_code("code")
    with pytest.raises(LmsNotSupportedError):
        auth.refresh()
    assert "FAKE-SECRET" not in repr(auth)
    # 실제 요청에 쓰려고 해도 조용히 넘어가지 않는다
    fake = FakeCanvas()
    with CanvasClient(BASE_URL, auth, transport=fake.transport) as client, pytest.raises(LmsNotSupportedError):
        client.get_json("/api/v1/users/self")
    assert fake.requests == []


def _settings(token=None, cookie=None):
    return SimpleNamespace(CANVAS_BASE_URL=BASE_URL, CANVAS_ACCESS_TOKEN=token, CANVAS_SESSION_COOKIE=cookie)


def test_settings_prefer_token_over_cookie():
    assert isinstance(canvas_auth_from_settings(_settings(FAKE_TOKEN, FAKE_COOKIE)), BearerTokenAuth)


def test_settings_cookie_when_no_token():
    assert isinstance(canvas_auth_from_settings(_settings(None, FAKE_COOKIE)), SessionCookieAuth)
    assert isinstance(canvas_auth_from_settings(_settings("  ", FAKE_COOKIE)), SessionCookieAuth)


def test_settings_without_credentials_raise_auth_error():
    with pytest.raises(LmsAuthError):
        canvas_auth_from_settings(_settings(None, None))
