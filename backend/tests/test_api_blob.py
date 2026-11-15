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

    monkeypatch.setattr(files_api, "blob_enabled", lambda: True)
    monkeypatch.setattr(files_api, "read_blob", fake_read)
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
