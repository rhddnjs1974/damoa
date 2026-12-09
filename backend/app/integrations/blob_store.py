"""Vercel Blob(외부: vercel-blob, MIT). 배포 서버에서 올린 파일의 실물이 있는 곳.

11/15 결정: 배포 서버에서는 브라우저가 파일을 Vercel Blob(비공개 저장소)에 바로 올린다(Vercel 함수는 요청 하나에
4.5MB까지만 받으므로). 서버는 올라간 파일을 여기서 읽어 본문을 뽑고 분류한다. 내 PC에서는 쓰지 않는다
(backend/storage/에 저장).

- make_client_token: 브라우저가 Blob에 바로 올릴 때 쓰는 짧게 유효한 업로드 토큰.
  @vercel/blob(Apache-2.0)의 handleUpload / generateClientTokenFromReadWriteToken과 같은 형식으로 만든다
  (그 SDK는 Node 전용이라 백엔드에서 직접 만든다. 11/15 검토에서 Services 구성은 frontend/api 함수를 빌드하지
  않는다는 것을 찾음). 형식: "vercel_blob_client_<저장소 id>_" + base64("<서명 hex>.<설정 base64>"),
  서명 = HMAC-SHA256(키=BLOB_READ_WRITE_TOKEN, 내용=설정 base64).
  토큰의 pathname과 브라우저가 실제로 올리는 경로가 다르면 Blob 서버가 거절한다(@vercel/blob 2.8.2 dist
  chunk-XKVPKJPO.js의 client_token_pathname_mismatch, "does not match the token payload"). 그래서 경로는 브라우저가
  정하고 서버는 확인만 한다. random_suffix=False(무작위 꼬리 없음)와 allowOverwrite=False를 함께 주면 같은 경로에 실물이
  이미 있을 때 두 번째 올리기가 거절되므로(같은 라이브러리 index.d.ts의 allowOverwrite 설명) 토큰 하나로 실물 하나만
  만들 수 있다(11/20 재검토 4번).
- put_blob: 서버가 eClass에서 받은 강의 자료를 올린다(12/6).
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
from collections.abc import Callable, Iterator
from datetime import datetime

__all__ = [
    "BLOB_KEY_PREFIX",
    "BlobReadError",
    "blob_enabled",
    "blob_size",
    "delete_blob",
    "list_blobs",
    "make_client_token",
    "put_blob",
    "server_uploader",
    "read_blob",
]

BLOB_KEY_PREFIX = "blob:"  # files.storage_key가 이것으로 시작하면 실물은 Vercel Blob에 있다
# 업로드 토큰 유효 시간(11/20 재검토 4번: 1시간 → 15분, 정한 값). 무작위 꼬리를 붙이는 토큰은 유효한 동안 몇 번이고 다시 쓸 수
# 있어 이 시간이 곧 한 토큰으로 실물을 늘릴 수 있는 시간이다. 50MB 파일을 느린 망(어림 1Mbps)에서 올려도 7분 남짓이라
# 두 배쯤 여유를 두었다. 고아 정리의 최소 나이(my_files.ORPHAN_MIN_AGE)는 이것보다 길어야 한다
CLIENT_TOKEN_SECONDS = 15 * 60


class BlobReadError(Exception):
    """메시지에는 비밀값 없이 원인 종류만."""


def use_override_token() -> None:
    """DAMOA_BLOB_TOKEN이 있으면 그 저장소를 쓴다(12/10).

    12/10 운영 저장소가 무료 요금제 한도로 24시간 막혀(12/9 22:20~12/10 22:20) 팀원 계정의 저장소로 잠시 바꾸려고 둔다.
    프로젝트에 연결된 BLOB_READ_WRITE_TOKEN은 건드리지 않고, 이 값을 지우고 다시 배포하면 원래 저장소로 돌아간다.
    SDK는 호출할 때마다 환경변수를 읽으므로 앱이 뜰 때 한 번 바꿔 두면 된다.
    """
    override = (os.environ.get("DAMOA_BLOB_TOKEN") or "").strip()
    if override:
        os.environ["BLOB_READ_WRITE_TOKEN"] = override
        os.environ.pop("BLOB_STORE_ID", None)  # SDK는 저장소 id와 OIDC가 있으면 그쪽을 먼저 쓴다


use_override_token()


def _rw_token() -> str:
    return (os.environ.get("BLOB_READ_WRITE_TOKEN") or "").strip()


def blob_enabled() -> bool:
    """이 서버가 Blob 올리기를 쓸 수 있는지. 업로드 토큰을 만들려면 읽기·쓰기 토큰이 있어야 한다
    (저장소 id만 있는 OIDC 연결로는 토큰을 만들 수 없음. 11/15 검토에서 찾음)."""
    token = _rw_token()
    return token.startswith("vercel_blob_rw_") and len(token.split("_")) >= 4


def make_client_token(pathname: str, *, max_bytes: int, now: float | None = None, random_suffix: bool = True) -> str:
    """pathname 하나만 올릴 수 있는 CLIENT_TOKEN_SECONDS짜리 업로드 토큰(덮어쓰기 금지).

    random_suffix=True면 올릴 때마다 무작위 꼬리가 붙어 같은 토큰으로 실물을 여러 개 만들 수 있다(지금 화면의 경로 꼴).
    False면 그 경로 그대로 올라가고 덮어쓰기 금지와 겹쳐 토큰 하나에 실물 하나다(11/20 재검토 4번, 고유 경로 꼴에만 씀).
    """
    token = _rw_token()
    store_id = token.split("_")[3] if blob_enabled() else ""
    if not store_id:
        raise BlobReadError("Blob 읽기·쓰기 토큰이 설정되지 않았습니다")
    valid_until = int(((now if now is not None else time.time()) + CLIENT_TOKEN_SECONDS) * 1000)
    options = {
        "maximumSizeInBytes": max_bytes,
        "addRandomSuffix": random_suffix,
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


def put_blob(pathname: str, data: bytes, content_type: str | None = None) -> None:
    """서버가 받은 실물을 비공개 Blob 하나로 올린다(12/6 eClass 강의 자료). 같은 경로가 있으면 거절(덮어쓰기 금지).

    브라우저가 바로 올리는 길(make_client_token)과 달리 서버가 eClass에서 받은 파일을 넣을 때만 쓴다. 실패하면 BlobReadError.
    """
    if not blob_enabled():
        raise BlobReadError("Blob 읽기·쓰기 토큰이 설정되지 않았습니다")
    from vercel.blob.sync import BlobError
    from vercel.blob.sync import put_blob as _put

    try:
        _put(pathname, data, access="private", content_type=content_type, add_random_suffix=False, allow_overwrite=False)
    except BlobError as exc:
        raise BlobReadError(f"파일 저장소에 올리지 못했습니다({type(exc).__name__})") from None


def server_uploader() -> Callable[[str, bytes, str | None], str] | None:
    """배포 서버(Blob 켜짐)면 '경로·내용·종류 → storage_key'로 올리는 함수, 아니면 None(내 PC 저장 폴더를 쓴다).

    domain은 이 모듈을 import하지 않으므로(tests/test_boundaries.py) API가 이 함수를 넘긴다. 실패는 OSError로 바꿔 준다.
    """
    if not (os.environ.get("VERCEL") and blob_enabled()):
        return None

    def upload(pathname: str, data: bytes, content_type: str | None) -> str:
        try:
            put_blob(pathname, data, content_type)
        except BlobReadError as exc:
            raise OSError(str(exc)) from None
        return BLOB_KEY_PREFIX + pathname

    return upload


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
