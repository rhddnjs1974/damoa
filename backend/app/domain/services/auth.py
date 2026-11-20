"""다모아 자체 로그인 (자체 구현, 표준 라이브러리만).

- 비밀번호: scrypt(hashlib)로 해시해 users.password_hash에 둔다. 원문은 저장하지 않는다.
- 로그인 상태: 서명한 쿠키 값 "<user id>.<만료 시각>.<서명>". 서명은 SECRET_KEY로 만든 HMAC-SHA256.
  서버에 세션 표를 두지 않는다(배포 서버가 요청마다 다른 인스턴스일 수 있으므로).
- 가입: 가입 코드를 아는 사람만. 아이디는 이메일 주소(소문자로 맞춤). SIGNUP_CODE로 가입하면 팀원(cohort=team),
  PILOT_SIGNUP_CODE로 가입하면 파일럿 참가자(cohort=pilot, 11/20 6번 묶음). 파일럿 가입은 개인정보 안내의 문의 연락처가
  있을 때만, 참가자 수가 상한(PILOT_SIGNUP_LIMIT) 아래일 때만 받는다(동시에 가입해도 넘지 않게 잠금).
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
from datetime import datetime, timedelta

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.domain.models import User, UserCohort, utcnow

__all__ = [
    "MIN_SIGNUP_CODE",
    "RESERVED_DISPLAY_NAMES",
    "RESET_CODE_ATTEMPTS",
    "RESET_CODE_CHARS",
    "RESET_CODE_LIFETIME",
    "SEED_DEMO_DISPLAY_NAME",
    "AuthError",
    "LoginThrottle",
    "change_password",
    "check_new_password",
    "code_usable",
    "min_signup_code_chars",
    "pilot_code_problem",
    "issue_reset_code",
    "reset_with_code",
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
MIN_SIGNUP_CODE = 12  # 배포 서버의 가입 코드 최소 길이(짧으면 맞혀 볼 수 있음)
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


def min_signup_code_chars(is_production: bool) -> int:
    """가입 코드 최소 길이. 배포 서버는 MIN_SIGNUP_CODE, 내 PC 개발 서버는 1(가입 API와 파일럿 현황 카드가 같이 쓴다)."""
    return MIN_SIGNUP_CODE if is_production else 1


def code_usable(expected: str | None, min_chars: int) -> bool:
    """설정한 가입 코드를 쓸 수 있는지(비었거나 min_chars보다 짧으면 없는 코드로 본다)."""
    return bool(expected) and len((expected or "").strip()) >= min_chars


def _code_matches(code: str, expected: str | None, min_chars: int) -> bool:
    if not code_usable(expected, min_chars):
        return False
    return hmac.compare_digest((code or "").strip().encode(), (expected or "").strip().encode())


def pilot_code_problem(pilot_code: str | None, team_code: str | None, min_chars: int) -> str | None:
    """파일럿 가입 코드로 파일럿 참가자가 될 수 없는 까닭. 될 수 있으면 None.

    signup과 파일럿 현황 카드(pilot_status.signup_state)가 같이 쓰는 규칙이다. 코드가 없거나 짧으면 쓸 수 없고,
    팀원 코드와 같으면 그 코드로 가입한 사람은 팀원(cohort=team)이 된다.
    """
    if not (pilot_code or "").strip():
        return "파일럿 가입 코드(PILOT_SIGNUP_CODE)가 없습니다"
    if not code_usable(pilot_code, min_chars):
        return f"파일럿 가입 코드가 {min_chars}자보다 짧아 이 서버에서는 쓸 수 없습니다"
    if _code_matches(pilot_code or "", team_code, min_chars):
        return "파일럿 가입 코드가 팀원 가입 코드(SIGNUP_CODE)와 같아 그 코드로 가입하면 팀원이 됩니다"
    return None


_PILOT_SIGNUP_LOCK = 72_017_161  # 파일럿 가입 상한 확인과 행 넣기를 하나씩(PostgreSQL advisory lock 번호)


def _lock_pilot_signup(session: Session) -> None:
    """파일럿 가입 두 건이 동시에 '아직 자리 있음'을 보고 함께 넣어 상한을 넘지 않게 한다. 잠금은 commit·rollback에 풀린다.

    PostgreSQL: 트랜잭션 advisory lock. SQLite: 쓰기 문장 하나로 쓰기 잠금을 잡는다(app/api/files.py _hold_files_write_lock과 같은 꼴).
    """
    dialect = session.get_bind().dialect.name
    if dialect == "postgresql":
        session.execute(sa.text("SELECT pg_advisory_xact_lock(:k)"), {"k": _PILOT_SIGNUP_LOCK})
    elif dialect == "sqlite":
        session.execute(sa.text("UPDATE users SET id = id WHERE 1 = 0"))


def check_new_password(password: str) -> None:
    if not MIN_PASSWORD <= len(password or "") <= MAX_PASSWORD:
        raise AuthError(f"비밀번호는 {MIN_PASSWORD}자 이상이어야 합니다")


def signup(
    session: Session,
    *,
    email: str,
    password: str,
    display_name: str,
    code: str,
    expected_code: str | None,
    min_code_chars: int = 1,
    pilot_code: str | None = None,
    pilot_limit: int = 0,
    pilot_open: bool = False,
    privacy_version: str | None = None,
) -> User:
    """가입 코드를 확인하고 사용자를 만든다(commit은 호출한 쪽에서).

    expected_code(SIGNUP_CODE)와 맞으면 팀원, pilot_code(PILOT_SIGNUP_CODE)와 맞으면 파일럿 참가자. 두 코드가 같으면 팀원으로 본다.
    pilot_open: 파일럿 가입을 받을 준비가 됐는지(개인정보 안내의 문의 연락처가 있음). pilot_limit: 파일럿 참가자 상한.
    privacy_version: 가입 화면에서 동의한 개인정보 안내 판(함께 동의 시각을 남긴다).
    """
    team_ok = _code_matches(code, expected_code, min_code_chars)
    # 팀원 코드와 같은 파일럿 코드는 파일럿 코드로 치지 않는다(같으면 팀원, pilot_code_problem)
    pilot_ok = pilot_code_problem(pilot_code, expected_code, min_code_chars) is None and _code_matches(
        code, pilot_code, min_code_chars
    )
    if not code_usable(expected_code, min_code_chars) and not code_usable(pilot_code, min_code_chars):
        raise AuthError("지금은 가입을 받지 않습니다(관리자가 가입 코드를 정하지 않았거나 너무 짧음)")
    if not team_ok and not pilot_ok:
        raise AuthError("가입 코드가 맞지 않습니다")
    cohort = UserCohort.TEAM if team_ok else UserCohort.PILOT
    if cohort == UserCohort.PILOT and not pilot_open:
        raise AuthError("지금은 참가자 가입을 받지 않습니다(개인정보 안내의 문의 연락처를 아직 적지 않았습니다)")
    email = normalize_email(email)
    if not _EMAIL.match(email):
        raise AuthError("이메일 주소 형식이 아닙니다")
    check_new_password(password)
    name = (display_name or "").strip()[:100]
    if not name:
        raise AuthError("이름을 넣어 주세요")
    if is_reserved_display_name(name):
        raise AuthError("이 이름은 쓸 수 없습니다. 다른 이름을 넣어 주세요")
    if session.scalars(sa.select(User.id).where(User.email == email)).first() is not None:
        raise AuthError("이미 가입한 이메일입니다")
    if cohort == UserCohort.PILOT:
        _lock_pilot_signup(session)
        joined = session.scalar(sa.select(sa.func.count()).select_from(User).where(User.cohort == UserCohort.PILOT)) or 0
        if joined >= max(0, pilot_limit):
            raise AuthError(f"참가자 자리가 다 찼습니다(정원 {max(0, pilot_limit)}명)")
    user = User(
        display_name=name, email=email, password_hash=hash_password(password), cohort=cohort,
        privacy_agreed_at=utcnow() if privacy_version else None, privacy_version=privacy_version,
    )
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


# --- 비밀번호 바꾸기와 재설정 코드(11/20 6번 묶음) ---------------------------------------

# 재설정 코드: 8자리 영숫자(정한 값). 헷갈리는 글자(0과 O, 1과 I와 L)는 뺐다. 31글자 8자리라 어림 8.5 x 10^11가지
RESET_CODE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
RESET_CODE_CHARS = 8
RESET_CODE_LIFETIME = timedelta(hours=1)
# 코드 하나로 틀릴 수 있는 횟수(정한 값). 닿으면 코드를 버리고 관리자가 새로 발급해야 한다(서버 인스턴스와 상관없이 DB에서 셈)
RESET_CODE_ATTEMPTS = 5


def change_password(user: User, current: str, new: str) -> None:
    """지금 비밀번호를 확인하고 바꾼다. 세션 세대를 올려 이 사용자의 다른 로그인 쿠키를 모두 무효로 한다
    (지금 기기는 호출한 쪽이 새 세대로 쿠키를 다시 심는다). commit은 호출한 쪽에서."""
    if not verify_password(current or "", user.password_hash):
        raise AuthError("지금 비밀번호가 맞지 않습니다")
    check_new_password(new)
    if verify_password(new, user.password_hash):
        raise AuthError("새 비밀번호가 지금 비밀번호와 같습니다")
    user.password_hash = hash_password(new)
    user.session_epoch = (user.session_epoch or 0) + 1


def _clean_code(code: str) -> str:
    return re.sub(r"[\s-]", "", code or "").upper()


def issue_reset_code(user: User, now: datetime | None = None) -> str:
    """새 재설정 코드를 만들어 해시만 저장하고 원문을 돌려준다(관리자 화면에 한 번만 보임). 전에 준 코드는 무효가 된다."""
    code = "".join(secrets.choice(RESET_CODE_ALPHABET) for _ in range(RESET_CODE_CHARS))
    user.reset_code_hash = hash_password(code)
    user.reset_code_expires_at = (now or utcnow()) + RESET_CODE_LIFETIME
    user.reset_attempts = 0
    return code


def _clear_reset_code(user: User) -> None:
    user.reset_code_hash = None
    user.reset_code_expires_at = None
    user.reset_attempts = 0


def reset_with_code(session: Session, email: str, code: str, new_password: str, now: datetime | None = None) -> User:
    """이메일과 재설정 코드를 확인하고 비밀번호를 바꾼다. 코드는 한 번 쓰면 버린다. commit은 호출한 쪽에서
    (틀린 횟수도 저장해야 하므로 AuthError가 나도 commit한다).

    없는 이메일, 코드 없음, 만료, 틀림을 같은 문장으로 답한다(어느 이메일에 코드가 있는지 알 수 없게).
    """
    now = now or utcnow()
    check_new_password(new_password)
    user = session.scalars(sa.select(User).where(User.email == normalize_email(email))).first()
    stored = user.reset_code_hash if user is not None and user.reset_code_hash else _dummy_hash()
    ok = verify_password(_clean_code(code), stored)
    wrong = AuthError("이메일이나 재설정 코드가 맞지 않거나 코드가 만료됐습니다. 관리자에게 새 코드를 받아 주세요")
    if user is None or not user.reset_code_hash:
        raise wrong
    expires = user.reset_code_expires_at
    if expires is None or expires <= now or (user.reset_attempts or 0) >= RESET_CODE_ATTEMPTS:
        _clear_reset_code(user)
        raise wrong
    if not ok:
        user.reset_attempts = (user.reset_attempts or 0) + 1
        if user.reset_attempts >= RESET_CODE_ATTEMPTS:
            _clear_reset_code(user)
        raise wrong
    user.password_hash = hash_password(new_password)
    user.session_epoch = (user.session_epoch or 0) + 1  # 잃어버린 기기에 남은 로그인도 끊는다
    _clear_reset_code(user)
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

    def refund(self, key: str) -> None:
        """성공한 시도 한 번을 되돌린다(IP 상한용, 11/21). 같은 IP(학교 와이파이·시연장)에서 여러 사람이 맞게 로그인해도
        1분 20번에 걸리지 않게 하고, 틀린 시도만 쌓이게 한다. 키를 통째로 비우지 않는 것은 틀린 시도 기록을 남기기 위해서다."""
        with self._lock:
            a = self._attempts.get(key)
            if a is not None and a.count > 0:
                a.count -= 1


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
