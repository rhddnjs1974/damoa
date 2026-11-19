"""다모아 자체 로그인 (자체 구현, 표준 라이브러리만).

- 비밀번호: scrypt(hashlib)로 해시해 users.password_hash에 둔다. 원문은 저장하지 않는다.
- 로그인 상태: 서명한 쿠키 값 "<user id>.<만료 시각>.<서명>". 서명은 SECRET_KEY로 만든 HMAC-SHA256.
  서버에 세션 표를 두지 않는다(배포 서버가 요청마다 다른 인스턴스일 수 있으므로).
- 가입: 가입 코드(SIGNUP_CODE)를 아는 사람만. 아이디는 이메일 주소(소문자로 맞춤).
  시연 계정 표시 이름(SEED_DEMO_DISPLAY_NAME)은 가입으로 쓸 수 없다(11/19 검토 3번: 그 이름이 시연 몫 AI 예산과 지표 제외의
  판정에 쓰이므로). 띄어쓰기만 다른 이름도 막는다.
- 로그인 실패가 짧은 시간에 거듭되면 잠시 막는다(같은 인스턴스 안에서만 세는 간단한 방식).

11/15 결정: 팀원별 로그인, 가입 코드로 가입, 각자 자기 eClass 데이터.
"""

from __future__ import annotations

import base64
import functools
import unicodedata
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
    "RESERVED_DISPLAY_NAMES",
    "SEED_DEMO_DISPLAY_NAME",
    "AuthError",
    "LoginThrottle",
    "is_reserved_display_name",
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

# scripts/seed_demo.py의 DEMO_DISPLAY_NAME과 같아야 한다(tests/test_metrics_summary.py가 확인). 시드가 만드는 시연 계정의
# 표시 이름이고, app/api/metrics.py가 시연 계정을 알아볼 때 쓴다. 가입으로는 이 이름을 쓸 수 없다
SEED_DEMO_DISPLAY_NAME = "시연(합성 데이터)"
RESERVED_DISPLAY_NAMES = (SEED_DEMO_DISPLAY_NAME,)


def _name_key(name: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", name or "")).casefold()


def is_reserved_display_name(name: str) -> bool:
    """가입으로 쓸 수 없는 표시 이름인지(띄어쓰기·전각 문자·대소문자 차이는 같은 이름으로 본다)."""
    key = _name_key(name)
    return any(key == _name_key(reserved) for reserved in RESERVED_DISPLAY_NAMES)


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
    session: Session,
    *,
    email: str,
    password: str,
    display_name: str,
    code: str,
    expected_code: str | None,
    min_code_chars: int = 1,
) -> User:
    """가입 코드를 확인하고 사용자를 만든다(commit은 호출한 쪽에서)."""
    if not expected_code or len(expected_code.strip()) < min_code_chars:
        raise AuthError("지금은 가입을 받지 않습니다(관리자가 가입 코드를 정하지 않았거나 너무 짧음)")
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
    if is_reserved_display_name(name):
        raise AuthError("이 이름은 쓸 수 없습니다. 다른 이름을 넣어 주세요")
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


def make_session_token(
    user_id: uuid.UUID, secret: str, lifetime: timedelta, now: float | None = None, epoch: int = 0
) -> str:
    """epoch: 사용자의 세션 세대(users.session_epoch). 로그아웃하면 올라가 그 전 쿠키가 모두 무효가 된다."""
    expires = int((now if now is not None else time.time()) + lifetime.total_seconds())
    payload = f"{user_id.hex}.{expires}.{epoch}"
    return f"{payload}.{_sign(secret, 'session:' + payload)}"


def read_session_token(token: str | None, secret: str, now: float | None = None) -> tuple[uuid.UUID, int] | None:
    """서명과 만료를 확인하고 (사용자 id, 세션 세대)를 돌려준다. 틀리면 None."""
    if not token or not token.isascii() or token.count(".") != 3:
        return None
    user_hex, expires, epoch, signature = token.split(".")
    if not hmac.compare_digest(signature, _sign(secret, f"session:{user_hex}.{expires}.{epoch}")):
        return None
    try:
        if int(expires) < (now if now is not None else time.time()):
            return None
        return uuid.UUID(hex=user_hex), int(epoch)
    except ValueError:
        return None


# --- 로그인 실패 제한 -------------------------------------------------------------


@dataclass
class _Attempts:
    count: int
    first_at: float


class LoginThrottle:
    """같은 키로 WINDOW 안에 LIMIT번까지만 시도를 받는다(성공하면 그 키는 비운다).

    시도를 확인하기 전에 먼저 센다(take). 확인한 뒤에 세면 동시에 보낸 요청이 모두 확인 전 검사를 통과한다
    (검토에서 찾음: 40개를 동시에 보내면 40번 맞춰 볼 수 있었음). 키는 호출하는 쪽이 정한다
    (로그인: IP + 이메일, IP만. 가입: IP). 이메일만으로 세면 남이 일부러 틀려 내 계정을 막을 수 있다.
    한계: 서버 인스턴스마다 따로 센다(배포 서버가 여러 개 뜨면 그만큼 느슨해짐). 그래서 가입 코드와 비밀번호를
    충분히 길게 둔다(배포 서버의 가입 코드는 12자 이상만 받음).
    """

    LIMIT = 5
    WINDOW = 60.0
    MAX_KEYS = 10_000

    def __init__(self, limit: int | None = None) -> None:
        self._lock = threading.Lock()
        self._attempts: dict[str, _Attempts] = {}
        self.limit = limit or self.LIMIT

    def take(self, key: str, now: float | None = None) -> bool:
        """시도 한 번을 센다. 한도를 넘었으면 False(이번 시도는 막음)."""
        now = now if now is not None else time.time()
        with self._lock:
            if len(self._attempts) > self.MAX_KEYS:
                self._attempts = {k: a for k, a in self._attempts.items() if now - a.first_at <= self.WINDOW}
            a = self._attempts.get(key)
            if a is None or now - a.first_at > self.WINDOW:
                self._attempts[key] = _Attempts(1, now)
                return True
            if a.count >= self.limit:
                return False
            a.count += 1
            return True

    def succeeded(self, key: str) -> None:
        with self._lock:
            self._attempts.pop(key, None)


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
