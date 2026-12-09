"""배포 서버의 Blob 올리기 경로(app/api/files.py의 /config, /files/register, Blob 실물 내려받기). 합성 데이터만.

Vercel Blob은 부르지 않는다. read_blob·blob_enabled를 가짜로 바꿔 끼운다.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api import files as files_api
from app.domain.models import Course, File, User
from app.integrations.blob_store import BlobReadError
from tests.test_api_files import api, courses, ms  # noqa: F401  (픽스처 재사용)

STORE: dict[str, bytes] = {}


@pytest.fixture
def blob(monkeypatch: pytest.MonkeyPatch) -> dict[str, bytes]:
    STORE.clear()

    def fake_read(pathname: str, max_bytes: int) -> bytes:
        if pathname not in STORE:
            raise BlobReadError("올린 파일을 읽지 못했습니다(BlobNotFoundError)")
        return STORE[pathname]

    def fake_size(pathname: str) -> int:
        if pathname not in STORE:
            raise BlobReadError("올린 파일을 읽지 못했습니다(BlobNotFoundError)")
        return len(STORE[pathname])

    monkeypatch.setattr(files_api, "blob_enabled", lambda: True)
    monkeypatch.setattr(files_api, "read_blob", fake_read)
    monkeypatch.setattr(files_api, "blob_size", fake_size)
    return STORE


def test_config_says_which_upload_mode(api: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    assert api.get("/api/config").json()["upload_mode"] == "direct"
    monkeypatch.setattr(files_api, "blob_enabled", lambda: True)
    body = api.get("/api/config").json()
    assert body["upload_mode"] == "blob" and body["max_file_bytes"] == 50 * 1024 * 1024


def test_register_reads_blob_classifies_and_serves_it_back(
    api: TestClient, session: Session, user: User, courses: dict[str, Course], blob: dict[str, bytes]  # noqa: F811
) -> None:
    path = f"u/{user.id}/이산수학_3주차_필기-AbC123.txt"
    blob[path] = "귀납법 정리".encode()
    res = api.post(
        "/api/files/register",
        json={"items": [{"pathname": path, "filename": "이산수학_3주차_필기.txt", "content_type": "text/plain",
                         "modified_at": ms(2026, 9, 16), "relative_path": ""}]},
    )
    assert res.status_code == 201, res.text
    [r] = res.json()["results"]
    assert r["file"]["course_id"] == str(courses["dm"].id) and r["file"]["week_no"] == 3
    stored = session.get(File, uuid.UUID(r["file"]["id"]))
    assert stored is not None and stored.storage_key == "blob:" + path
    content = api.get(f"/api/files/{r['file']['id']}/content")
    assert content.status_code == 200 and content.content == "귀납법 정리".encode()


def test_register_rejects_other_users_paths_and_missing_blobs(
    api: TestClient, user: User, courses: dict[str, Course], blob: dict[str, bytes]  # noqa: F811
) -> None:
    blob["u/someone-else/a.txt"] = b"x"
    other = api.post("/api/files/register", json={"items": [{"pathname": "u/someone-else/a.txt", "filename": "a.txt"}]})
    assert other.status_code == 403
    sneaky = api.post("/api/files/register",
                      json={"items": [{"pathname": f"u/{user.id}/../someone-else/a.txt", "filename": "a.txt"}]})
    assert sneaky.status_code == 403
    missing = api.post("/api/files/register", json={"items": [{"pathname": f"u/{user.id}/none.txt", "filename": "none.txt"}]})
    assert missing.status_code == 400 and "none.txt" in missing.json()["detail"]["message"]


def test_register_is_off_without_blob(api: TestClient, user: User) -> None:  # noqa: F811
    res = api.post("/api/files/register", json={"items": [{"pathname": f"u/{user.id}/a.txt", "filename": "a.txt"}]})
    assert res.status_code == 400


def test_direct_upload_is_refused_on_vercel(api: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    # 배포 서버 디스크는 요청 뒤 사라지므로 직접 올리기는 받지 않는다(설정을 받기 전에 올린 화면이 500을 보던 문제)
    monkeypatch.setenv("VERCEL", "1")
    res = api.post("/api/files", files=[("files", ("a.txt", b"hello", "text/plain"))])
    assert res.status_code == 409
    assert "새로 고친" in res.json()["detail"]["message"]


# --- 업로드 토큰(/api/blob-upload) ----------------------------------------------------


def token_body(pathname: str) -> dict[str, object]:
    return {"type": "blob.generate-client-token", "payload": {"pathname": pathname, "multipart": False}}


def test_upload_token_only_for_my_folder(api: TestClient, user: User, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    import base64
    import hashlib
    import hmac
    import json

    secret = "vercel_blob_rw_STORE123_fakesecret"
    monkeypatch.setenv("BLOB_READ_WRITE_TOKEN", secret)
    mine = f"u/{user.id}/{uuid.uuid4().hex}/week3..final.pdf"  # 이름 속 '..'은 괜찮다
    res = api.post("/api/blob-upload", json=token_body(mine))
    assert res.status_code == 200, res.text
    token = res.json()["clientToken"]
    assert token.startswith("vercel_blob_client_STORE123_") and secret not in token
    signature, payload = base64.b64decode(token.split("_", 4)[4]).decode().split(".", 1)
    assert signature == hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()
    options = json.loads(base64.b64decode(payload))
    assert options["pathname"] == mine and options["maximumSizeInBytes"] == 50 * 1024 * 1024
    assert options["addRandomSuffix"] is False and options["allowOverwrite"] is False
    # 11/20 재검토 4번: 옛 꼴(u/<내 id>/<이름>, 무작위 꼬리)은 토큰 하나로 실물을 여러 개 만들 수 있어 받지 않는다
    old = api.post("/api/blob-upload", json=token_body(f"u/{user.id}/a.pdf"))
    assert old.status_code == 400 and "새로 고친" in old.json()["detail"]["message"]
    # 11/20 재검토 4번: 토큰은 15분만 유효
    import time

    assert 0 < options["validUntil"] - time.time() * 1000 <= 15 * 60 * 1000
    # 고유 경로 꼴(u/<내 id>/<32자리 16진수>/<이름>)은 무작위 꼬리 없이 덮어쓰기 금지라 토큰 하나에 실물 하나
    unique = f"u/{user.id}/{uuid.uuid4().hex}/a.pdf"
    body = token_body(unique)
    body["payload"]["clientPayload"] = json.dumps({"size": 1234})  # type: ignore[index]
    res = api.post("/api/blob-upload", json=body)
    assert res.status_code == 200, res.text
    _, payload = base64.b64decode(res.json()["clientToken"].split("_", 4)[4]).decode().split(".", 1)
    options = json.loads(base64.b64decode(payload))
    assert options["pathname"] == unique and options["maximumSizeInBytes"] == 1234
    assert options["addRandomSuffix"] is False and options["allowOverwrite"] is False

    for bad in ["u/other-user/a.pdf", f"u/{user.id}/../other/a.pdf", f"u/{user.id}//a.pdf", f"u/{user.id}/a\\b.pdf",
                f"u/{user.id}/a\x08.pdf"]:
        assert api.post("/api/blob-upload", json=token_body(bad)).status_code == 403, bad
    wrong_type = api.post("/api/blob-upload", json={"type": "blob.upload-completed", "payload": {"pathname": mine}})
    assert wrong_type.status_code == 400


def test_upload_token_needs_login_and_rw_token(anon_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BLOB_READ_WRITE_TOKEN", "vercel_blob_rw_STORE123_fakesecret")
    assert anon_client.post("/api/blob-upload", json=token_body("u/x/a.pdf")).status_code == 401
    monkeypatch.delenv("BLOB_READ_WRITE_TOKEN")
    monkeypatch.setenv("BLOB_STORE_ID", "store_123")  # 저장소 id만 있으면(OIDC) 토큰을 만들 수 없어 Blob 방식을 끈다
    from app.integrations.blob_store import blob_enabled

    assert blob_enabled() is False


def test_register_rejects_too_much_at_once(
    api: TestClient, user: User, blob: dict[str, bytes], monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    monkeypatch.setattr(files_api, "MAX_REGISTER_BYTES", 10)
    blob[f"u/{user.id}/a.txt"] = b"x" * 6
    blob[f"u/{user.id}/b.txt"] = b"y" * 6
    items = [{"pathname": f"u/{user.id}/a.txt", "filename": "a.txt"}, {"pathname": f"u/{user.id}/b.txt", "filename": "b.txt"}]
    assert api.post("/api/files/register", json={"items": items}).status_code == 413


def test_override_token_replaces_the_connected_store(monkeypatch: pytest.MonkeyPatch) -> None:
    """12/10 운영 저장소가 막혔을 때 팀원 저장소로 바꾸는 길: DAMOA_BLOB_TOKEN이 연결된 토큰과 저장소 id보다 앞선다."""
    from app.integrations import blob_store

    monkeypatch.setenv("BLOB_READ_WRITE_TOKEN", "vercel_blob_rw_OLD_x")
    monkeypatch.setenv("BLOB_STORE_ID", "store_OLD")
    monkeypatch.delenv("DAMOA_BLOB_TOKEN", raising=False)
    blob_store.use_override_token()
    assert blob_store._rw_token() == "vercel_blob_rw_OLD_x"

    monkeypatch.setenv("DAMOA_BLOB_TOKEN", " vercel_blob_rw_NEW_y ")
    blob_store.use_override_token()
    assert blob_store._rw_token() == "vercel_blob_rw_NEW_y"
    assert "BLOB_STORE_ID" not in __import__("os").environ
