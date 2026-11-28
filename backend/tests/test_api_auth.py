"""로그인·가입·내 eClass 토큰 API 테스트(app/api/auth.py, app/domain/services/auth.py). 합성 데이터만."""

from __future__ import annotations

import time
import uuid
from collections.abc import Iterator
from datetime import timedelta

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api import auth as auth_api
from app.api.deps import SESSION_COOKIE, get_adapter_factory, get_secret
from app.config import settings
from app.domain.models import Course, LmsConnection, Source, User
from app.domain.services.auth import (
    LoginThrottle,
    hash_password,
    make_session_token,
    read_session_token,
    verify_password,
)
from app.domain.services.token_box import TokenBoxError, decrypt_token, encrypt_token
from app.integrations.lms.base import LmsAuthError, LmsError, LmsUser
from app.main import app as fastapi_app
from tests.conftest import TEST_EMAIL, TEST_PASSWORD, TEST_SECRET

CODE = "join-damoa-2026"


@pytest.fixture(autouse=True)
def signup_code(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(settings, "SIGNUP_CODE", CODE)
    auth_api.throttle.__init__()  # 테스트마다 시도 기록을 비운다
    auth_api.ip_throttle.__init__(limit=20)
    yield


def signup(client: TestClient, email: str = "new@example.com", **over: str) -> object:
    body = {"email": email, "password": "password-1234", "display_name": "새 팀원", "signup_code": CODE,
            "privacy_agreed": True, **over}
    return client.post("/api/auth/signup", json=body)


# --- 비밀번호·쿠키·토큰 암호화 ------------------------------------------------------


def test_password_hash_roundtrip_and_no_plaintext() -> None:
    stored = hash_password("password-1234")
    assert "password-1234" not in stored and stored.startswith("scrypt$")
    assert verify_password("password-1234", stored)
    assert not verify_password("password-1235", stored)
    assert not verify_password("x", None) and not verify_password("x", "garbage")


def test_session_token_rejects_tampering_and_expiry() -> None:
    uid = uuid.uuid4()
    token = make_session_token(uid, TEST_SECRET, timedelta(days=1), epoch=3)
    assert read_session_token(token, TEST_SECRET) == (uid, 3)
    assert read_session_token(token[:-1] + "\xe9", TEST_SECRET) is None  # 글자가 아닌 값(500이 아니라 거절)
    assert read_session_token(token, "other-secret-" + "y" * 40) is None
    other = uuid.uuid4().hex
    assert read_session_token(other + token[32:], TEST_SECRET) is None  # 다른 사용자 id로 바꿔치기
    assert read_session_token(token, TEST_SECRET, now=time.time() + 2 * 86400) is None
    assert read_session_token("not-a-token", TEST_SECRET) is None


def test_token_box_roundtrip_and_wrong_key() -> None:
    box = encrypt_token("canvas-token-abc", TEST_SECRET)
    assert "canvas-token-abc" not in box
    assert decrypt_token(box, TEST_SECRET) == "canvas-token-abc"
    with pytest.raises(TokenBoxError):
        decrypt_token(box, "other-secret-" + "y" * 40)


def test_login_throttle_counts_before_checking() -> None:
    t = LoginThrottle()
    assert all(t.take("a", now=100) for _ in range(LoginThrottle.LIMIT))
    assert not t.take("a", now=101)  # 한도를 넘은 시도는 확인 전에 막는다
    assert t.take("a", now=100 + LoginThrottle.WINDOW + 1)
    t.succeeded("a")
    assert t.take("a", now=200)


# --- 가입·로그인 API -----------------------------------------------------------------


def test_signup_needs_the_code_and_logs_in(anon_client: TestClient, session: Session) -> None:
    assert signup(anon_client, signup_code="wrong").status_code == 400
    assert anon_client.get("/api/auth/me").status_code == 401

    res = signup(anon_client, email="  New@Example.com ")
    assert res.status_code == 201
    me = res.json()
    assert me["email"] == "new@example.com" and me["lms"]["token_saved"] is False
    assert anon_client.get("/api/auth/me").json()["id"] == me["id"]  # 쿠키로 로그인 상태
    cookie = res.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie
    stored = session.scalars(sa.select(User).where(User.email == "new@example.com")).one()
    assert stored.password_hash and "password-1234" not in stored.password_hash


@pytest.mark.parametrize(
    ("over", "message"),
    [
        ({"email": "not-an-email"}, "이메일"),
        ({"password": "short"}, "8자"),
        ({"display_name": "  "}, "이름"),
    ],
)
def test_signup_validation(anon_client: TestClient, over: dict[str, str], message: str) -> None:
    res = signup(anon_client, **over)
    assert res.status_code == 400 and message in res.json()["detail"]["message"]


def test_signup_closed_without_code_and_duplicate_rejected(
    anon_client: TestClient, user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert "이미 가입" in signup(anon_client, email=TEST_EMAIL.upper()).json()["detail"]["message"]
    monkeypatch.setattr(settings, "SIGNUP_CODE", None)
    assert "가입을 받지 않습니다" in signup(anon_client).json()["detail"]["message"]


def test_login_logout_and_wrong_password(anon_client: TestClient, user: User) -> None:
    bad = anon_client.post("/api/auth/login", json={"email": TEST_EMAIL, "password": "nope-nope"})
    assert bad.status_code == 401
    unknown = anon_client.post("/api/auth/login", json={"email": "who@example.com", "password": "nope-nope"})
    assert unknown.json()["detail"]["message"] == bad.json()["detail"]["message"]  # 없는 아이디인지 알려 주지 않음

    ok = anon_client.post("/api/auth/login", json={"email": TEST_EMAIL, "password": TEST_PASSWORD})
    assert ok.status_code == 200 and ok.json()["display_name"] == "테스트학생"
    assert anon_client.get("/api/auth/me").status_code == 200

    assert anon_client.post("/api/auth/logout").status_code == 204
    assert anon_client.get("/api/auth/me").status_code == 401


def test_login_is_throttled_per_ip_and_email(anon_client: TestClient, user: User) -> None:
    for _ in range(LoginThrottle.LIMIT):
        anon_client.post("/api/auth/login", json={"email": TEST_EMAIL, "password": "nope-nope"})
    res = anon_client.post("/api/auth/login", json={"email": TEST_EMAIL, "password": TEST_PASSWORD})
    assert res.status_code == 429
    # 다른 곳(IP)에서는 같은 계정으로 로그인할 수 있다(남이 일부러 틀려 내 계정을 막지 못하게)
    other = anon_client.post(
        "/api/auth/login",
        json={"email": TEST_EMAIL, "password": TEST_PASSWORD},
        headers={"x-forwarded-for": "203.0.113.9"},
    )
    assert other.status_code == 200


def test_many_correct_logins_from_one_ip_are_not_blocked(anon_client: TestClient, user: User) -> None:
    """같은 IP(학교 와이파이·시연장)에서 맞게 로그인한 것은 IP 상한(1분 20번)에 쌓이지 않는다. 틀린 시도는 쌓인다(11/21)."""
    for _ in range(30):
        ok = anon_client.post("/api/auth/login", json={"email": TEST_EMAIL, "password": TEST_PASSWORD})
        assert ok.status_code == 200
    # 여러 이메일로 돌려 가며 틀리면 IP 상한에 걸린다
    codes = [anon_client.post("/api/auth/login", json={"email": f"x{i}@example.com", "password": "nope-nope"}).status_code
             for i in range(21)]
    assert codes[:20] == [401] * 20 and codes[20] == 429


def test_signup_is_throttled(anon_client: TestClient) -> None:
    codes = [signup(anon_client, email=f"x{i}@example.com", signup_code="wrong").status_code for i in range(21)]
    assert codes[:20] == [400] * 20 and codes[20] == 429


def test_production_needs_a_long_signup_code(anon_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "APP_ENV", "production")
    monkeypatch.setattr(settings, "SIGNUP_CODE", "short-code")
    assert "가입을 받지 않습니다" in signup(anon_client, signup_code="short-code").json()["detail"]["message"]
    monkeypatch.setattr(settings, "SIGNUP_CODE", "a-long-enough-code")
    assert signup(anon_client, signup_code="a-long-enough-code").status_code == 201


def test_logout_revokes_copied_cookies(anon_client: TestClient, user: User) -> None:
    anon_client.post("/api/auth/login", json={"email": TEST_EMAIL, "password": TEST_PASSWORD})
    copied = anon_client.cookies.get(SESSION_COOKIE)
    assert anon_client.post("/api/auth/logout").status_code == 204
    anon_client.cookies.set(SESSION_COOKIE, copied or "")
    assert anon_client.get("/api/auth/me").status_code == 401
    # 다시 로그인하면 새 쿠키로 들어간다
    anon_client.cookies.clear()
    anon_client.post("/api/auth/login", json={"email": TEST_EMAIL, "password": TEST_PASSWORD})
    assert anon_client.get("/api/auth/me").status_code == 200


def test_non_ascii_cookie_is_401_not_500(anon_client: TestClient) -> None:
    res = anon_client.get("/api/auth/me", headers=[(b"cookie", b"damoa_session=a.b.c.\xe9")])
    assert res.status_code == 401


def test_vercel_counts_as_production(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "APP_ENV", "development")
    monkeypatch.setenv("VERCEL", "1")
    assert settings.is_production


def test_account_without_password_cannot_use_a_cookie(anon_client: TestClient, session: Session) -> None:
    legacy = User(display_name="예전 시연 사용자", email="demo@damoa.local")
    session.add(legacy)
    session.commit()
    anon_client.cookies.set(SESSION_COOKIE, make_session_token(legacy.id, TEST_SECRET, timedelta(days=1)))
    assert anon_client.get("/api/auth/me").status_code == 401


def test_production_requires_a_long_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi import HTTPException

    monkeypatch.setattr(settings, "APP_ENV", "production")
    monkeypatch.setattr(settings, "SECRET_KEY", "short")
    with pytest.raises(HTTPException) as err:
        get_secret()
    assert err.value.status_code == 500
    monkeypatch.setattr(settings, "SECRET_KEY", "z" * 40)
    assert get_secret() == "z" * 40


# --- 내 eClass 토큰 ------------------------------------------------------------------


class ProbeAdapter:
    def __init__(self, result: object) -> None:
        self.result = result

    def __enter__(self) -> ProbeAdapter:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def get_current_user(self) -> LmsUser:
        if isinstance(self.result, Exception):
            raise self.result
        return LmsUser("1", "합성")


def test_pilot_can_save_an_eclass_token(client: TestClient, session: Session) -> None:
    """11/28 회의 결정: 파일럿 참가자도 eClass를 연결한다(11/20~11/28에는 403이었음)."""
    from app.domain.models import UserCohort

    user = session.scalars(sa.select(User)).one()
    user.cohort = UserCohort.PILOT
    session.commit()
    fastapi_app.dependency_overrides[get_adapter_factory] = lambda: (lambda connection: ProbeAdapter(LmsUser("1", "합성")))
    res = client.put("/api/lms/token", json={"token": "canvas-token-abc"})
    assert res.status_code == 200 and res.json()["token_saved"] is True


@pytest.mark.parametrize(
    ("result", "code"),
    [(LmsUser("1", "합성"), 200), (LmsAuthError("401"), 400), (LmsError("timeout"), 502)],
)
def test_save_token_checks_it_with_eclass_first(
    client: TestClient, session: Session, result: object, code: int
) -> None:
    fastapi_app.dependency_overrides[get_adapter_factory] = lambda: (lambda connection: ProbeAdapter(result))
    res = client.put("/api/lms/token", json={"token": "canvas-token-abc"})
    assert res.status_code == code
    assert "canvas-token-abc" not in res.text
    connection = session.scalars(sa.select(LmsConnection)).one()
    if code == 200:
        assert res.json()["token_saved"] is True
        assert decrypt_token(connection.token_ciphertext or "", TEST_SECRET) == "canvas-token-abc"
        assert "canvas-token-abc" not in client.get("/api/auth/me").text
        assert client.delete("/api/lms/token").json()["token_saved"] is False
        session.refresh(connection)
        assert connection.token_ciphertext is None
    else:
        assert connection.token_ciphertext is None


def test_token_with_spaces_is_rejected(client: TestClient) -> None:
    assert client.put("/api/lms/token", json={"token": "abc def"}).status_code == 400


def test_sync_without_token_says_where_to_put_it(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "CANVAS_ACCESS_TOKEN", None)
    res = client.post("/api/sync")
    assert res.status_code == 400 and "설정" in res.json()["detail"]["message"]
    assert client.get("/api/sync").json()["configured"] is False


def test_env_token_fallback_only_in_development(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "CANVAS_ACCESS_TOKEN", "env-token")
    assert client.get("/api/sync").json()["configured"] is True
    monkeypatch.setattr(settings, "APP_ENV", "production")
    fastapi_app.dependency_overrides[get_secret] = lambda: TEST_SECRET
    assert client.get("/api/sync").json()["configured"] is False


# --- 사용자별 데이터 ------------------------------------------------------------------


def test_each_user_sees_only_their_own_courses(client: TestClient, session: Session, user: User) -> None:
    other = User(display_name="다른 팀원", email="other@example.com", password_hash=hash_password("password-9999"))
    session.add(other)
    session.flush()
    mine = Course(user_id=user.id, source=Source.MANUAL, name="내 과목")
    theirs = Course(user_id=other.id, source=Source.MANUAL, name="남의 과목")
    session.add_all([mine, theirs])
    session.commit()

    names = [c["name"] for t in client.get("/api/terms").json()["terms"] for c in t["courses"]]
    assert names == ["내 과목"]
    assert client.get(f"/api/courses/{theirs.id}").status_code == 404
