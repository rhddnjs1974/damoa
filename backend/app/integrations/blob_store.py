"""Vercel Blob(외부: vercel-blob, MIT) 읽기. 배포 서버에서 올린 파일의 실물이 있는 곳.

11/15 결정: 배포 서버에서는 브라우저가 파일을 Vercel Blob(비공개 저장소)에 바로 올린다(Vercel 함수는 요청 하나에
4.5MB까지만 받으므로). 서버는 올라간 파일을 여기서 읽어 본문을 뽑고 분류한다. 내 PC에서는 쓰지 않는다
(backend/storage/에 저장).

- 인증은 SDK가 환경변수에서 읽는다(Vercel: VERCEL_OIDC_TOKEN + BLOB_STORE_ID, 또는 BLOB_READ_WRITE_TOKEN).
  값을 로그·응답에 넣지 않는다.
- DB를 건드리지 않는다(integrations 규칙).
"""

from __future__ import annotations

import os

__all__ = ["BLOB_KEY_PREFIX", "BlobReadError", "blob_enabled", "read_blob"]

BLOB_KEY_PREFIX = "blob:"  # files.storage_key가 이것으로 시작하면 실물은 Vercel Blob에 있다


class BlobReadError(Exception):
    """메시지에는 비밀값 없이 원인 종류만."""


def blob_enabled() -> bool:
    """이 서버가 Vercel Blob을 쓸 수 있는지(저장소가 프로젝트에 연결돼 있음)."""
    return bool(os.environ.get("BLOB_STORE_ID") or os.environ.get("BLOB_READ_WRITE_TOKEN"))


def read_blob(pathname: str, max_bytes: int) -> bytes:
    """비공개 Blob 하나를 읽는다. max_bytes보다 크면 BlobReadError."""
    from vercel.blob.sync import BlobError, get_blob, head_blob

    try:
        head = head_blob(pathname)
        size = getattr(head, "size", None)
        if size is not None and size > max_bytes:
            raise BlobReadError(f"파일이 {max_bytes // (1024 * 1024)}MB를 넘습니다")
        result = get_blob(pathname, access="private")
    except BlobError as exc:
        raise BlobReadError(f"올린 파일을 읽지 못했습니다({type(exc).__name__})") from None
    body = result.body
    if len(body) > max_bytes:
        raise BlobReadError(f"파일이 {max_bytes // (1024 * 1024)}MB를 넘습니다")
    return body
