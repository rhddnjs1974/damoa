"""다모아 자체 로그인 (자체 구현, 표준 라이브러리만).

- 비밀번호: scrypt(hashlib)로 해시해 users.password_hash에 둔다. 원문은 저장하지 않는다.
- 로그인 상태: 서명한 쿠키 값 "<user id>.<만료 시각>.<서명>". 서명은 SECRET_KEY로 만든 HMAC-SHA256.
  서버에 세션 표를 두지 않는다(배포 서버가 요청마다 다른 인스턴스일 수 있으므로).
- 가입: 가입 코드(SIGNUP_CODE)를 아는 사람만. 아이디는 이메일 주소(소문자로 맞춤).
- 로그인 실패가 짧은 시간에 거듭되면 잠시 막는다(같은 인스턴스 안에서만 세는 간단한 방식).

11/15 결정: 팀원별 로그인, 가입 코드로 가입, 각자 자기 eClass 데이터.
"""

from __future__ import annotations

import base64
import functools
import hashlib
import hmac
import re
import secrets
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import timedelta

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.domain.models import User

__all__ = [
    "AuthError",
    "LoginThrottle",
    "authenticate",
    "hash_password",
    "make_session_token",
    "normalize_email",
    "read_session_token",
    "signup",
    "verify_password",
]

MIN_PASSWORD = 8
MAX_PASSWORD = 200
_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{1,63}$")
# scrypt 매개변수(OWASP 권장 최소값 근처). 바꿔도 예전 해시는 저장된 값으로 검사한다
_N, _R, _P = 2**14, 8, 1


class AuthError(Exception):
    """화면에 그대로 보여 줄 수 있는 문장만 담는다(비밀값 없음)."""


def normalize_email(email: str) -> str:
    return (email or "").strip().lower()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    return f"scrypt${_N}${_R}${_P}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, stored: str | None) -> bool:
    if not stored:
        return False
    try:
        kind, n, r, p, salt, digest = stored.split("$")
        if kind != "scrypt":
            return False
        expected = _unb64(digest)
        got = hashlib.scrypt(
            password.encode("utf-8"), salt=_unb64(salt), n=int(n), r=int(r), p=int(p), dklen=len(expected)
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(got, expected)


# 비밀번호가 맞는지와 상관없이 같은 시간이 걸리게(없는 아이디인지 시간으로 알 수 없게) 쓰는 더미 해시
@functools.cache
def _dummy_hash() -> str:
    return hash_password(secrets.token_urlsafe(16))


def signup(
    session: Session, *, email: str, password: str, display_name: str, code: str, expected_code: str | None
) -> User:
    """가입 코드를 확인하고 사용자를 만든다(commit은 호출한 쪽에서)."""
    if not expected_code:
        raise AuthError("지금은 가입을 받지 않습니다(관리자가 가입 코드를 정하지 않음)")
    if not hmac.compare_digest((code or "").strip().encode(), expected_code.strip().encode()):
        raise AuthError("가입 코드가 맞지 않습니다")
    email = normalize_email(email)
    if not _EMAIL.match(email):
        raise AuthError("이메일 주소 형식이 아닙니다")
    if not MIN_PASSWORD <= len(password or "") <= MAX_PASSWORD:
        raise AuthError(f"비밀번호는 {MIN_PASSWORD}자 이상이어야 합니다")
    name = (display_name or "").strip()[:100]
    if not name:
        raise AuthError("이름을 넣어 주세요")
    if session.scalars(sa.select(User.id).where(User.email == email)).first() is not None:
        raise AuthError("이미 가입한 이메일입니다")
    user = User(display_name=name, email=email, password_hash=hash_password(password))
    session.add(user)
    session.flush()
    return user


def authenticate(session: Session, email: str, password: str) -> User:
    user = session.scalars(sa.select(User).where(User.email == normalize_email(email))).first()
    stored = user.password_hash if user is not None and user.password_hash else _dummy_hash()
    ok = verify_password(password or "", stored) and user is not None and bool(user.password_hash)
    if user is None or not ok:
        raise AuthError("이메일이나 비밀번호가 맞지 않습니다")
    return user


# --- 로그인 쿠키 ---------------------------------------------------------------


def _sign(secret: str, payload: str) -> str:
    mac = hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).digest()
    return _b64(mac)


def make_session_token(user_id: uuid.UUID, secret: str, lifetime: timedelta, now: float | None = None) -> str:
    expires = int((now if now is not None else time.time()) + lifetime.total_seconds())
    payload = f"{user_id.hex}.{expires}"
    return f"{payload}.{_sign(secret, 'session:' + payload)}"


def read_session_token(token: str | None, secret: str, now: float | None = None) -> uuid.UUID | None:
    """서명과 만료를 확인하고 사용자 id를 돌려준다. 틀리면 None."""
    if not token or token.count(".") != 2:
        return None
    user_hex, expires, signature = token.split(".")
    if not hmac.compare_digest(signature, _sign(secret, f"session:{user_hex}.{expires}")):
        return None
    try:
        if int(expires) < (now if now is not None else time.time()):
            return None
        return uuid.UUID(hex=user_hex)
    except ValueError:
        return None


# --- 로그인 실패 제한 -------------------------------------------------------------


@dataclass
class _Failures:
    count: int
    first_at: float


class LoginThrottle:
    """같은 아이디로 WINDOW 안에 LIMIT번 틀리면 WINDOW가 지날 때까지 막는다."""

    LIMIT = 5
    WINDOW = 60.0

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._failures: dict[str, _Failures] = {}

    def blocked(self, key: str, now: float | None = None) -> bool:
        now = now if now is not None else time.time()
        with self._lock:
            f = self._failures.get(key)
            if f is None or now - f.first_at > self.WINDOW:
                self._failures.pop(key, None)
                return False
            return f.count >= self.LIMIT

    def failed(self, key: str, now: float | None = None) -> None:
        now = now if now is not None else time.time()
        with self._lock:
            f = self._failures.get(key)
            if f is None or now - f.first_at > self.WINDOW:
                self._failures[key] = _Failures(1, now)
            else:
                f.count += 1

    def succeeded(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
