"""Vercel Blob(외부: vercel-blob, MIT). 배포 서버에서 올린 파일의 실물이 있는 곳.

11/15 결정: 배포 서버에서는 브라우저가 파일을 Vercel Blob(비공개 저장소)에 바로 올린다(Vercel 함수는 요청 하나에
4.5MB까지만 받으므로). 서버는 올라간 파일을 여기서 읽어 본문을 뽑고 분류한다. 내 PC에서는 쓰지 않는다
(backend/storage/에 저장).

- make_client_token: 브라우저가 Blob에 바로 올릴 때 쓰는 짧게 유효한 업로드 토큰.
  @vercel/blob(Apache-2.0)의 handleUpload / generateClientTokenFromReadWriteToken과 같은 형식으로 만든다
  (그 SDK는 Node 전용이라 백엔드에서 직접 만든다. 11/15 검토에서 Services 구성은 frontend/api 함수를 빌드하지
  않는다는 것을 찾음). 형식: "vercel_blob_client_<저장소 id>_" + base64("<서명 hex>.<설정 base64>"),
  서명 = HMAC-SHA256(키=BLOB_READ_WRITE_TOKEN, 내용=설정 base64).
- delete_blob: 사용자가 내 파일을 지울 때, 등록을 거절할 때 실물을 지운다(11/19 결정 11). 실패하면 BlobReadError(호출하는
  쪽이 기록만 하고 넘어감).
- list_blobs: 고아 실물 정리(하루 1회 작업)가 저장소에 있는 실물 목록을 읽는다(경로, 크기, 올린 시각).
- 읽기·쓰기 토큰이 없으면 지우기·목록은 라이브러리를 부르지 않고 바로 BlobReadError(시험과 내 PC에서 네트워크를 타지 않게).
- 인증은 환경변수(BLOB_READ_WRITE_TOKEN)로만 한다. 값을 로그·응답에 넣지 않는다.
- DB를 건드리지 않는다(integrations 규칙).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
from collections.abc import Iterator
from datetime import datetime

__all__ = [
    "BLOB_KEY_PREFIX",
    "BlobReadError",
    "blob_enabled",
    "blob_size",
    "delete_blob",
    "list_blobs",
    "make_client_token",
    "read_blob",
]

BLOB_KEY_PREFIX = "blob:"  # files.storage_key가 이것으로 시작하면 실물은 Vercel Blob에 있다
CLIENT_TOKEN_SECONDS = 60 * 60


class BlobReadError(Exception):
    """메시지에는 비밀값 없이 원인 종류만."""


def _rw_token() -> str:
    return (os.environ.get("BLOB_READ_WRITE_TOKEN") or "").strip()


def blob_enabled() -> bool:
    """이 서버가 Blob 올리기를 쓸 수 있는지. 업로드 토큰을 만들려면 읽기·쓰기 토큰이 있어야 한다
    (저장소 id만 있는 OIDC 연결로는 토큰을 만들 수 없음. 11/15 검토에서 찾음)."""
    token = _rw_token()
    return token.startswith("vercel_blob_rw_") and len(token.split("_")) >= 4


def make_client_token(pathname: str, *, max_bytes: int, now: float | None = None) -> str:
    """pathname 하나만 올릴 수 있는 1시간짜리 업로드 토큰(무작위 꼬리 붙임, 덮어쓰기 금지)."""
    token = _rw_token()
    store_id = token.split("_")[3] if blob_enabled() else ""
    if not store_id:
        raise BlobReadError("Blob 읽기·쓰기 토큰이 설정되지 않았습니다")
    valid_until = int(((now if now is not None else time.time()) + CLIENT_TOKEN_SECONDS) * 1000)
    options = {
        "maximumSizeInBytes": max_bytes,
        "addRandomSuffix": True,
        "allowOverwrite": False,
        "pathname": pathname,
        "validUntil": valid_until,
    }
    payload = base64.b64encode(json.dumps(options, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).decode("ascii")
    signature = hmac.new(token.encode("utf-8"), payload.encode("ascii"), hashlib.sha256).hexdigest()
    return f"vercel_blob_client_{store_id}_" + base64.b64encode(f"{signature}.{payload}".encode("ascii")).decode("ascii")


def blob_size(pathname: str) -> int | None:
    from vercel.blob.sync import BlobError, head_blob

    try:
        return getattr(head_blob(pathname), "size", None)
    except BlobError as exc:
        raise BlobReadError(f"올린 파일을 읽지 못했습니다({type(exc).__name__})") from None


def read_blob(pathname: str, max_bytes: int) -> bytes:
    """비공개 Blob 하나를 읽는다. max_bytes보다 크면 BlobReadError."""
    from vercel.blob.sync import BlobError, get_blob

    size = blob_size(pathname)
    if size is not None and size > max_bytes:
        raise BlobReadError(f"파일이 {max_bytes // (1024 * 1024)}MB를 넘습니다")
    try:
        result = get_blob(pathname, access="private")
    except BlobError as exc:
        raise BlobReadError(f"올린 파일을 읽지 못했습니다({type(exc).__name__})") from None
    body = result.body
    if len(body) > max_bytes:
        raise BlobReadError(f"파일이 {max_bytes // (1024 * 1024)}MB를 넘습니다")
    return body


def delete_blob(pathnames: list[str]) -> None:
    """비공개 Blob 여러 개를 지운다(한 번에 1000개까지). 실패하면 BlobReadError."""
    from vercel.blob.sync import BlobError
    from vercel.blob.sync import delete_blob as _delete

    targets = [p for p in pathnames if p]
    if not targets:
        return
    if not blob_enabled():
        raise BlobReadError("Blob 읽기·쓰기 토큰이 설정되지 않았습니다")
    for start in range(0, len(targets), 1000):
        try:
            _delete(targets[start:start + 1000])
        except BlobError as exc:
            raise BlobReadError(f"파일 저장소에서 지우지 못했습니다({type(exc).__name__})") from None


def list_blobs(prefix: str) -> Iterator[tuple[str, int, datetime]]:
    """prefix 아래 실물을 (경로, 크기, 올린 시각)으로 하나씩 돌려준다(쪽 넘김은 라이브러리가 따라감). 실패하면 BlobReadError."""
    if not blob_enabled():
        raise BlobReadError("Blob 읽기·쓰기 토큰이 설정되지 않았습니다")
    from vercel.blob.sync import BlobError, query_blobs

    try:
        for item in query_blobs(prefix=prefix, page_size=1000):
            yield item.pathname, int(item.size), item.uploaded_at
    except BlobError as exc:
        raise BlobReadError(f"파일 저장소 목록을 읽지 못했습니다({type(exc).__name__})") from None
