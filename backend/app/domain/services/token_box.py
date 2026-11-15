"""eClass 토큰 암호화 (외부: cryptography의 Fernet, Apache-2.0 OR BSD-3-Clause).

사용자가 화면에 넣은 eClass 액세스 토큰은 lms_connections.token_ciphertext에 암호문으로만 둔다.
키는 SECRET_KEY에서 HKDF로 뽑는다(비밀값을 하나만 관리하도록). SECRET_KEY를 바꾸면 기존 토큰은 풀 수 없어
사용자가 다시 넣어야 한다. 토큰 원문은 응답·로그·예외 메시지에 넣지 않는다.
"""

from __future__ import annotations

import base64

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

__all__ = ["TokenBoxError", "decrypt_token", "encrypt_token"]

_INFO = b"damoa:lms-token:v1"


class TokenBoxError(Exception):
    pass


def _fernet(secret: str) -> Fernet:
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=_INFO).derive(secret.encode("utf-8"))
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt_token(token: str, secret: str) -> str:
    return _fernet(secret).encrypt(token.encode("utf-8")).decode("ascii")


def decrypt_token(ciphertext: str, secret: str) -> str:
    try:
        return _fernet(secret).decrypt(ciphertext.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError):
        # 키가 바뀌었거나 값이 깨짐. 원인 문장에 암호문·키를 넣지 않는다
        raise TokenBoxError("저장된 eClass 토큰을 풀 수 없습니다. 설정에서 토큰을 다시 넣어 주세요") from None
