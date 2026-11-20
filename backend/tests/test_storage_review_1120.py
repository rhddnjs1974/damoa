"""11/20 재검토(저장·Blob) 1·2·3·4·6번 고침 시험: app/api/files.py, app/api/portfolio.py, app/api/auth.py,
app/domain/services/uploads.py.

1번: 내 PC 저장에서 올리는 쪽이 실물을 쓴 뒤 행을 넣기 전에 지우는 쪽이 끼어들어도 실물이 남는다.
2번: 로그아웃 응답이 브라우저 캐시를 지우게 한다(Clear-Site-Data).
3번: 이름을 바꾼 파일은 같은 If-None-Match로 물어도 200과 새 이름을 받는다.
4번: 업로드 토큰 기록에 바이트 수를 남기고, 고유 경로 꼴 토큰은 아직 등록되지 않은 양을 상한에 넣는다.
6번: 등록을 거절할 때 이미 등록된 내 파일이 쓰는 Blob 실물은 지우지 않는다.

합성 데이터, 임시 저장 폴더. Vercel Blob은 부르지 않는다(가짜로 바꿔 끼움).
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import quote

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from app.api import files as files_api
from app.api import portfolio as portfolio_api
from app.db import Base, make_engine
from app.domain.models import Course, EventLog, File, FileOrigin, Source, User
from app.domain.services import uploads
from app.domain.services.uploads import UploadInput, store_uploads
from tests.test_api_files import api, courses, ms, upload  # noqa: F401  (픽스처 재사용)
from tests.test_my_files import MB, _limit, _row, blob  # noqa: F401  (픽스처 재사용)
from tests.test_profile_photos import jpeg

# ---------------------------------------------------------------------------
# 1번: 내 PC 저장, 실물 쓰기와 행 넣기 사이에 지우기가 끼어드는 순서
# ---------------------------------------------------------------------------


def test_local_blob_comes_back_when_delete_slips_between_write_and_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 연결을 둘로 나눠야 잠금이 실제로 오가므로 파일 SQLite를 따로 만든다(재검토 재현 스크립트와 같은 순서)
    engine = make_engine(f"sqlite:///{tmp_path / 'race.sqlite'}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    storage = tmp_path / "store"
    storage.mkdir()
    data = "겹치는 본문".encode()
    with factory() as s:
        someone = User(display_name="합성", email="race@example.com")
        s.add(someone)
        s.commit()
        uid = someone.id
    key = uploads._storage_key(hashlib.sha256(data).hexdigest(), "a.txt")
    uploads._write_blob(storage, key, data)  # 지우는 쪽 A가 지울 실물(A의 행은 이미 지우고 commit했다고 본다)

    real_write = uploads._write_blob
    seen: dict[str, object] = {}

    def write_then_delete(storage_dir: Path, k: str, d: bytes) -> None:
        real_write(storage_dir, k, d)
        if "failed" in seen:
            return
        # 올리는 쪽 B가 실물만 쓰고 행은 아직 넣지 않았을 때 A가 잠금을 잡고 '쓰는 행 없음'을 보고 지운다
        with factory() as a:
            seen["failed"] = files_api._remove_local(a, storage, [k])
        seen["after_a"] = (storage / k).is_file()

    monkeypatch.setattr(uploads, "_write_blob", write_then_delete)
    try:
        with factory() as b:
            store_uploads(b, b.get(User, uid), [UploadInput("a.txt", "text/plain", data)], storage)
        assert seen == {"failed": 0, "after_a": False}  # 재검토가 말한 순서가 실제로 일어났다
        with factory() as s:
            rows = s.scalars(sa.select(File).where(File.storage_key == key)).all()
        assert len(rows) == 1
        assert (storage / key).read_bytes() == data  # 행을 넣은 뒤 다시 보고 되살렸다
    finally:
        engine.dispose()


# ---------------------------------------------------------------------------
# 2번: 로그아웃이 브라우저 캐시를 지운다
# ---------------------------------------------------------------------------


def test_logout_asks_the_browser_to_clear_its_cache(api: TestClient) -> None:  # noqa: F811
    res = api.post("/api/auth/logout")
    assert res.status_code == 204
    assert res.headers["clear-site-data"] == '"cache"'


# ---------------------------------------------------------------------------
# 3번: 이름을 바꾸면 ETag가 바뀐다
# ---------------------------------------------------------------------------


def test_renamed_file_gets_a_new_etag_and_the_new_name(
    api: TestClient, session: Session, user: User, courses: dict[str, Course]  # noqa: F811
) -> None:
    [r] = upload(api, [("보고서.txt", "본문".encode())], [ms(2026, 9, 16)])
    fid = r["file"]["id"]
    first = api.get(f"/api/files/{fid}/content")
    old_etag = first.headers["etag"]
    assert api.get(f"/api/files/{fid}/content", headers={"If-None-Match": old_etag}).status_code == 304
    file = session.get(File, uuid.UUID(fid))
    file.filename = "보고서_최종.txt"  # 유사 파일 정리의 '둘 다 남기기'가 하는 것과 같은 이름 바꾸기
    session.commit()
    again = api.get(f"/api/files/{fid}/content", headers={"If-None-Match": old_etag})
    assert again.status_code == 200 and again.content == "본문".encode()
    assert again.headers["etag"] != old_etag
    assert quote("보고서_최종.txt") in again.headers["content-disposition"]


# ---------------------------------------------------------------------------
# 4번: 업로드 토큰과 아직 등록되지 않은 양
# ---------------------------------------------------------------------------


def _token_for(api: TestClient, pathname: str, size: int | None = None):  # noqa: ANN202
    payload: dict[str, object] = {"pathname": pathname, "multipart": False}
    if size is not None:
        payload["clientPayload"] = json.dumps({"size": size})
    return api.post("/api/blob-upload", json={"type": "blob.generate-client-token", "payload": payload})


def _unique(user: User, name: str) -> str:
    return f"u/{user.id}/{uuid.uuid4().hex}/{name}"


def test_unique_path_tokens_count_what_is_not_registered_yet(
    api: TestClient, session: Session, user: User, blob: dict[str, object], monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    _limit(10 * MB)
    a, b, c = _unique(user, "a.pdf"), _unique(user, "b.pdf"), _unique(user, "c.pdf")
    assert _token_for(api, a, 6 * MB).status_code == 200
    assert _token_for(api, b, 3 * MB).status_code == 200
    assert blob["tokens"] == [6 * MB, 3 * MB] and blob["suffix"] == [False, False]  # 토큰 하나에 실물 하나
    # 쓴 양 0 + 아직 등록 안 된 9MB라 2MB는 넘는다
    full = _token_for(api, c, 2 * MB)
    assert full.status_code == 413
    message = full.json()["detail"]["message"]
    assert "아직 등록되지 않은 파일 9 MB" in message and "늦어도 30분 뒤" in message
    # a를 등록하면(실제 1MB) 토큰 6MB 대신 등록된 1MB만 센다: 1 + 3 + 2 <= 10
    _row(session, user, "a.pdf", 1 * MB, key=f"blob:{a}")
    session.commit()
    assert _token_for(api, c, 2 * MB).status_code == 200
    # 토큰이 끝나면 내 경로 목록을 한 번 읽어 실물이 없는 토큰은 뺀다(올리지 않았거나 지운 경로)
    for e in session.scalars(sa.select(EventLog).where(EventLog.name == files_api.BLOB_TOKEN_EVENT)).all():
        e.created_at = datetime.now(UTC) - files_api.ABSENT_AFTER - timedelta(minutes=1)
    session.commit()

    def broken(prefix: str):  # noqa: ANN202
        raise files_api.BlobReadError("목록 실패(합성)")

    monkeypatch.setattr(files_api, "list_blobs", broken)
    assert _token_for(api, _unique(user, "d.pdf"), 9 * MB).status_code == 413  # 목록을 못 읽으면 계속 센다
    listed: list[str] = []
    monkeypatch.setattr(files_api, "list_blobs", lambda prefix: listed.append(prefix) or iter(()))
    assert _token_for(api, _unique(user, "d.pdf"), 9 * MB).status_code == 200
    assert listed == [f"u/{user.id}/"]  # 내 경로만 읽는다
    # 기록에는 바이트 수, 경로의 짧은 해시, 처리 표시만 남는다(경로·이름 없음)
    logged = session.scalars(sa.select(EventLog).where(EventLog.name == files_api.BLOB_TOKEN_EVENT)).all()
    assert all({"max_bytes", "path_hash"} <= set(e.props) <= {"max_bytes", "path_hash", "settled"} for e in logged)
    assert all("pdf" not in json.dumps(e.props) and str(user.id) not in json.dumps(e.props) for e in logged)


def test_unique_path_token_refuses_a_declared_size_over_50mb_and_old_paths(
    api: TestClient, session: Session, user: User, blob: dict[str, object]  # noqa: F811
) -> None:
    res = _token_for(api, _unique(user, "big.bin"), 50 * MB + 1)
    assert res.status_code == 413 and "50MB까지" in res.json()["detail"]["message"]
    # 크기를 적지 않은 고유 경로: 50MB와 남은 칸 중 작은 크기
    _limit(10 * MB)
    assert _token_for(api, _unique(user, "x.bin")).status_code == 200
    assert blob["tokens"] == [10 * MB]
    # 옛 꼴(무작위 꼬리)은 토큰 하나로 실물을 여러 개 만들 수 있어 받지 않는다(옛 화면 번들은 새로 고치라고 안내)
    old = _token_for(api, f"u/{user.id}/a.txt")
    assert old.status_code == 400 and "새로 고친" in old.json()["detail"]["message"]
    assert blob["tokens"] == [10 * MB]
    assert not files_api._unique_blob_path(user, f"u/{uuid.uuid4()}/{uuid.uuid4().hex}/a.txt")  # 남의 id
    assert not files_api._unique_blob_path(user, f"u/{user.id}/{uuid.uuid4().hex}/x/a.txt")  # 한 칸 더 깊음


# ---------------------------------------------------------------------------
# 6번: 거절할 때 이미 등록된 경로의 실물은 남긴다
# ---------------------------------------------------------------------------


def test_rejected_register_keeps_the_blob_of_an_already_registered_file(
    api: TestClient, session: Session, user: User, courses: dict[str, Course], blob: dict[str, object],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    photo = f"u/{user.id}/photo-a.jpg"
    store: dict[str, bytes] = blob["store"]  # type: ignore[assignment]
    store[photo] = jpeg()
    deleted: list[str] = []
    monkeypatch.setattr(portfolio_api, "blob_enabled", lambda: True)
    monkeypatch.setattr(portfolio_api, "read_blob", lambda path, limit: store[path])
    monkeypatch.setattr(files_api, "delete_blob", lambda paths: deleted.extend(paths))  # 거절 때 지우기는 files.remove_unused_blobs가 한다
    ok = api.post("/api/profile-photos/register", json={"pathname": photo, "filename": "상장.jpg"})
    assert ok.status_code == 201, ok.text

    # 없는 항목의 증빙으로 같은 경로를 보냄(404), 그 경로를 내 자료로 다시 등록하다 거절(과목 없이 주차, 400)
    missing = api.post(f"/api/profile-items/{uuid.uuid4()}/evidence/register",
                       json={"pathname": photo, "filename": "a.pdf"})
    assert missing.status_code == 404
    again = api.post("/api/files/register", json={"items": [{"pathname": photo, "filename": "a.jpg"}], "week_no": 3})
    assert again.status_code == 400
    # 상한 가까이 쓴 사용자가 같은 경로로 사진을 다시 등록(413)
    _row(session, user, "큰 파일.bin", 200 * MB)
    session.commit()
    over = api.post("/api/profile-photos/register", json={"pathname": photo, "filename": "상장.jpg"})
    assert over.status_code == 413
    assert deleted == [] and blob["deleted"] == [] and photo in store  # 등록된 사진의 실물은 그대로
    assert api.get(f"/api/files/{ok.json()['id']}/content").status_code == 200

    # 어느 행도 쓰지 않는 경로는 예전처럼 지운다
    fresh = f"u/{user.id}/evidence-b.pdf"
    store[fresh] = b"%PDF-1.4 x"
    gone = api.post(f"/api/profile-items/{uuid.uuid4()}/evidence/register", json={"pathname": fresh, "filename": "b.pdf"})
    assert gone.status_code == 404 and deleted == [fresh]


def test_unregistered_uploads_cannot_pile_up_past_the_limit(
    api: TestClient, session: Session, user: User, blob: dict[str, object], monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    """11/20 재검토 4번: 등록하지 않은 실물은 고아로 지울 때까지 셈에 남는다(토큰이 끝났다고 빼면 15분마다 쌓을 수 있었다)."""
    _limit(10 * MB)
    store: dict[str, bytes] = blob["store"]  # type: ignore[assignment]
    a = _unique(user, "a.bin")
    assert _token_for(api, a, 8 * MB).status_code == 200
    store[a] = b"x" * 10  # 올렸지만 등록하지 않음
    uploaded = {a: datetime.now(UTC)}
    monkeypatch.setattr(files_api, "list_blobs",
                        lambda prefix: iter([(p, len(d), uploaded[p]) for p, d in store.items()]))
    for e in session.scalars(sa.select(EventLog).where(EventLog.name == files_api.BLOB_TOKEN_EVENT)).all():
        e.created_at = datetime.now(UTC) - files_api.ABSENT_AFTER - timedelta(minutes=1)
    session.commit()
    # 토큰은 끝났지만 실물이 2시간이 안 됐다(묶음의 다른 파일을 올리는 중일 수 있음): 계속 센다
    assert _token_for(api, _unique(user, "b.bin"), 3 * MB).status_code == 413
    assert a in store
    # 2시간이 지나면 그 실물을 지우고 뺀다
    uploaded[a] = datetime.now(UTC) - timedelta(hours=3)
    assert _token_for(api, _unique(user, "b.bin"), 3 * MB).status_code == 200
    assert a not in store and blob["deleted"] == [a]


def test_delete_and_upload_again_with_a_live_token_is_counted(
    api: TestClient, session: Session, user: User, courses: dict[str, Course], blob: dict[str, object],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """검증 1: 등록, 지우기, 같은 토큰으로 다시 올리기. 토큰이 살아 있는 동안 경로가 비면 다시 센다."""
    _limit(10 * MB)
    store: dict[str, bytes] = blob["store"]  # type: ignore[assignment]
    a = _unique(user, "a.txt")
    assert _token_for(api, a, 6 * MB).status_code == 200
    store[a] = "이산수학 3주차 필기".encode()
    reg = api.post("/api/files/register", json={"items": [{"pathname": a, "filename": "a.txt"}]})
    assert reg.status_code == 201, reg.text
    assert _token_for(api, _unique(user, "b.txt"), 9 * MB).status_code == 200  # 등록돼 있는 동안은 세지 않는다
    fid = reg.json()["results"][0]["file"]["id"]
    assert api.delete(f"/api/files/{fid}").status_code == 200
    # 지운 뒤 a는 비었고 토큰이 살아 있어 다시 올릴 수 있으니 센다(b의 9MB 토큰과 합쳐 15MB)
    res = _token_for(api, _unique(user, "c.txt"), 1 * MB)
    assert res.status_code == 413 and "아직 등록되지 않은 파일 15 MB" in res.json()["detail"]["message"]
    # 토큰이 끝나고 경로에 실물이 없으면 바로 뺀다(지운 뒤 오래 막히지 않음)
    for e in session.scalars(sa.select(EventLog).where(EventLog.name == files_api.BLOB_TOKEN_EVENT)).all():
        e.created_at = datetime.now(UTC) - files_api.ABSENT_AFTER - timedelta(minutes=1)
    session.commit()
    monkeypatch.setattr(files_api, "list_blobs", lambda prefix: iter(()))
    assert _token_for(api, _unique(user, "c.txt"), 9 * MB).status_code == 200


def test_rejected_register_frees_the_room_once_the_tokens_end(
    api: TestClient, session: Session, user: User, blob: dict[str, object], monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    """검증 2: 등록이 거절돼 실물을 지운 묶음은 토큰이 끝나면(최대 15분) 셈에서 빠진다."""
    _limit(130 * MB)
    store: dict[str, bytes] = blob["store"]  # type: ignore[assignment]
    paths = [_unique(user, f"{i}.txt") for i in range(3)]
    for p in paths:
        assert _token_for(api, p, 40 * MB).status_code == 200
        store[p] = b"x" * 10
    bad = api.post("/api/files/register", json={"course_id": str(uuid.uuid4()),
                                                "items": [{"pathname": p, "filename": "a.txt"} for p in paths]})
    assert bad.status_code in (400, 404) and store == {}
    # 토큰이 살아 있는 동안은 같은 경로에 다시 올릴 수 있어 센다(120MB): 40MB를 더 받지 못한다
    monkeypatch.setattr(files_api, "list_blobs", lambda prefix: iter(()))
    for e in session.scalars(sa.select(EventLog).where(EventLog.name == files_api.BLOB_TOKEN_EVENT)).all():
        e.created_at = datetime.now(UTC)
    session.commit()
    assert _token_for(api, _unique(user, "again.txt"), 40 * MB).status_code == 413
    # 토큰이 끝나면 실물이 없는 경로는 바로 빠진다
    for e in session.scalars(sa.select(EventLog).where(EventLog.name == files_api.BLOB_TOKEN_EVENT)).all():
        e.created_at = datetime.now(UTC) - files_api.ABSENT_AFTER - timedelta(minutes=1)
    session.commit()
    for i in range(3):
        assert _token_for(api, _unique(user, f"again-{i}.txt"), 40 * MB).status_code == 200


def test_reject_waits_for_a_register_of_the_same_path_before_removing_the_blob(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """검증 3: 등록 A가 행을 flush하고 commit하기 전에 같은 경로의 거절 B가 실물을 지우면, 행은 있고 실물은 없는 경로가 생겨
    그 경로에 아직 유효한 토큰으로 다시 올린 실물이 상한에서 영영 빠졌다. B는 files 쓰기 잠금으로 A의 commit을 기다린다."""
    import threading
    import time

    engine = make_engine(f"sqlite:///{tmp_path / 'race2.sqlite'}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with factory() as s:
        someone = User(display_name="합성", email="race2@example.com")
        s.add(someone)
        s.commit()
        uid = someone.id
    path = f"u/{uid}/{uuid.uuid4().hex}/a.txt"
    deleted: list[str] = []
    monkeypatch.setattr(files_api, "delete_blob", lambda paths: deleted.extend(paths))
    try:
        a = factory()
        a.add(File(user_id=uid, origin=FileOrigin.USER_UPLOAD, source=Source.MANUAL, filename="a.txt",
                   size_bytes=1, storage_key=f"blob:{path}"))
        a.flush()  # A: 행을 넣었고 아직 commit하지 않음(쓰기 잠금을 쥠)
        result: dict[str, object] = {}

        def reject() -> None:
            with factory() as b:
                result["ok"] = files_api.remove_unused_blobs(b, [path], reason="register_rejected")

        worker = threading.Thread(target=reject)
        worker.start()
        time.sleep(0.5)
        assert worker.is_alive()  # B는 A를 기다린다
        a.commit()
        a.close()
        worker.join(timeout=30)
        assert not worker.is_alive()
        assert result == {"ok": True} and deleted == []  # A의 행을 보고 지우지 않았다
    finally:
        engine.dispose()
