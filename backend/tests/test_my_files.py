"""1인 저장 상한과 내 파일 지우기(11/19 결정 11): app/domain/services/my_files.py, app/api/files.py.

11/19 검토 반영: 목록의 쓰임 표시(1번), 등록 거절 때 실물 지우기·토큰 시간당 상한·고아 실물 정리(2번),
원본 열기 캐시(5번), 내 PC 저장에서 지우기와 같은 내용 올리기가 겹칠 때(6번).

합성 데이터, 임시 저장 폴더. Vercel Blob은 부르지 않는다(가짜로 바꿔 끼움).
"""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api import cron as cron_api
from app.api import files as files_api
from app.api import portfolio as portfolio_api
from app.domain.models import (
    Artifact,
    ArtifactKind,
    Assignment,
    AssignmentFile,
    ClassificationEvent,
    Course,
    EventLog,
    File,
    FileOrigin,
    FileText,
    ProfileItem,
    ProfileItemKind,
    Project,
    ProjectFile,
    ProjectKind,
    SimilarKind,
    SimilarPair,
    Source,
    SupersedeKind,
    User,
)
from app.domain.services.my_files import full_message, mb_text, storage_used
from app.main import app as fastapi_app
from tests.test_api_files import api, courses, ms, upload  # noqa: F401  (픽스처 재사용)
from tests.test_profile_photos import jpeg

MB = 1024 * 1024


def _limit(value: int) -> None:
    fastapi_app.dependency_overrides[files_api.get_storage_limit] = lambda: value


def _row(session: Session, user: User, name: str, size: int, *, key: str | None = "", origin: FileOrigin = FileOrigin.USER_UPLOAD,
         **extra: object) -> File:
    f = File(user_id=user.id, origin=origin, source=Source.MANUAL if origin != FileOrigin.LMS_SUBMISSION else Source.CANVAS,
             filename=name, size_bytes=size, storage_key=(f"uploads/zz/{uuid.uuid4().hex}.txt" if key == "" else key), **extra)
    session.add(f)
    session.flush()
    return f


# ---------------------------------------------------------------------------
# 내가 쓴 용량과 저장 상한
# ---------------------------------------------------------------------------


def test_message_format() -> None:
    assert mb_text(200 * MB) == "200" and mb_text(int(12.34 * MB)) == "12.3" and mb_text(0) == "0"
    assert full_message(int(150.5 * MB), 200 * MB) == (
        "저장 공간 200MB 중 150.5 MB를 쓰고 있어 이 파일을 올릴 수 없습니다. 설정에서 안 쓰는 파일을 지워 주세요"
    )


def test_used_counts_my_stored_files_including_old_versions_but_not_submissions(
    api: TestClient, session: Session, user: User, courses: dict[str, Course]  # noqa: F811
) -> None:
    keeper = _row(session, user, "보고서_v2.txt", 300, course_id=courses["dm"].id)
    _row(session, user, "보고서_v1.txt", 200, superseded_by_id=keeper.id, supersede_kind=SupersedeKind.VERSION)
    _row(session, user, "과제1.pdf", 5000, key=None, origin=FileOrigin.LMS_SUBMISSION, external_id="att1")
    _row(session, user, "증빙.png", 100, origin=FileOrigin.PROFILE_EVIDENCE)
    other = User(display_name="남", email="other@example.com")
    session.add(other)
    session.flush()
    _row(session, other, "남의 파일.txt", 9999)
    session.commit()
    assert storage_used(session, user.id) == 600

    body = api.get("/api/storage").json()
    assert body["used_bytes"] == 600 and body["limit_bytes"] == 200 * MB
    assert [f["filename"] for f in body["files"]] == ["보고서_v2.txt", "보고서_v1.txt", "증빙.png"]  # 큰 순, 제출 파일 없음
    top = body["files"][0]
    assert top["course_name"] == "이산수학 01분반" and top["version_count"] == 1 and top["old_version"] is False
    assert body["files"][1]["old_version"] is True and body["files"][1]["version_count"] == 0


def test_storage_list_keeps_twenty_biggest(api: TestClient, session: Session, user: User) -> None:  # noqa: F811
    for i in range(25):
        _row(session, user, f"f{i:02d}.txt", 1000 + i)
    session.commit()
    files = api.get("/api/storage").json()["files"]
    assert len(files) == 20 and files[0]["filename"] == "f24.txt" and files[-1]["filename"] == "f05.txt"


def test_direct_upload_over_limit_is_refused_in_korean(
    api: TestClient, session: Session, user: User, courses: dict[str, Course]  # noqa: F811
) -> None:
    _row(session, user, "큰 파일.bin", 900)
    session.commit()
    _limit(1000)
    ok = api.post("/api/files", files=[("files", ("a.txt", b"x" * 100, "text/plain"))])
    assert ok.status_code == 201  # 900 + 100 = 1000(상한과 같으면 받음)
    res = api.post("/api/files", files=[("files", ("b.txt", b"y", "text/plain"))])
    assert res.status_code == 413
    message = res.json()["detail"]["message"]
    assert "저장 공간" in message and "설정에서 안 쓰는 파일을 지워 주세요" in message
    assert session.scalar(sa.select(sa.func.count()).select_from(File).where(File.filename == "b.txt")) == 0


@pytest.fixture
def blob(monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    store: dict[str, bytes] = {}
    state: dict[str, object] = {"store": store, "deleted": [], "tokens": [], "fail_delete": False}

    def fake_read(pathname: str, max_bytes: int) -> bytes:
        return store[pathname]

    def fake_delete(pathnames: list[str]) -> None:
        if state["fail_delete"]:
            raise RuntimeError("저장소 오류(합성)")
        for p in pathnames:
            store.pop(p, None)
        state["deleted"].extend(pathnames)  # type: ignore[attr-defined]

    def fake_token(pathname: str, *, max_bytes: int, now: float | None = None, random_suffix: bool = True) -> str:
        state["tokens"].append(max_bytes)  # type: ignore[attr-defined]
        state.setdefault("suffix", []).append(random_suffix)  # type: ignore[union-attr]
        return "vercel_blob_client_test_token"

    monkeypatch.setattr(files_api, "blob_enabled", lambda: True)
    monkeypatch.setattr(files_api, "read_blob", fake_read)
    monkeypatch.setattr(files_api, "blob_size", lambda p: len(store[p]))
    monkeypatch.setattr(files_api, "delete_blob", fake_delete)
    monkeypatch.setattr(files_api, "make_client_token", fake_token)
    return state


def _token(api: TestClient, user: User):  # noqa: ANN202
    return api.post("/api/blob-upload", json={"type": "blob.generate-client-token",
                                               "payload": {"pathname": f"u/{user.id}/{uuid.uuid4().hex}/a.txt"}})


def test_blob_token_is_refused_when_full_and_shrinks_to_room_left(
    api: TestClient, session: Session, user: User, blob: dict[str, object]  # noqa: F811
) -> None:
    _limit(10 * MB)
    _row(session, user, "있던 파일.bin", 4 * MB)
    session.commit()
    assert _token(api, user).status_code == 200
    assert blob["tokens"] == [6 * MB]  # 50MB가 아니라 남은 칸까지만 올릴 수 있는 토큰
    _row(session, user, "더 큰 파일.bin", 6 * MB)
    session.commit()
    res = _token(api, user)
    assert res.status_code == 413 and "저장 공간 10MB 중 10 MB를 쓰고 있어" in res.json()["detail"]["message"]


def test_blob_register_over_limit_removes_uploaded_blobs(
    api: TestClient, session: Session, user: User, courses: dict[str, Course], blob: dict[str, object]  # noqa: F811
) -> None:
    _limit(1000)
    _row(session, user, "있던 파일.bin", 900)
    session.commit()
    store: dict[str, bytes] = blob["store"]  # type: ignore[assignment]
    paths = [f"u/{user.id}/a-1.txt", f"u/{user.id}/b-2.txt"]
    store[paths[0]] = b"a" * 60
    store[paths[1]] = b"b" * 60
    res = api.post("/api/files/register", json={"items": [{"pathname": p, "filename": p.split("/")[-1]} for p in paths]})
    assert res.status_code == 413 and "저장 공간" in res.json()["detail"]["message"]
    assert blob["deleted"] == paths and store == {}
    assert session.scalar(sa.select(sa.func.count()).select_from(File)) == 1
    # 칸이 남으면 그대로 등록된다
    store[paths[0]] = b"a" * 100
    ok = api.post("/api/files/register", json={"items": [{"pathname": paths[0], "filename": "a.txt"}]})
    assert ok.status_code == 201, ok.text


# ---------------------------------------------------------------------------
# 내 파일 지우기
# ---------------------------------------------------------------------------


def test_delete_my_upload_cleans_links_and_keeps_classification_log(
    api: TestClient, session: Session, user: User, courses: dict[str, Course], tmp_path: Path  # noqa: F811
) -> None:
    [r] = upload(api, [("이산수학_3주차_필기.txt", "귀납법 정리 노트".encode())], [ms(2026, 9, 16)])
    fid = uuid.UUID(r["file"]["id"])
    file = session.get(File, fid)
    assert file is not None and (tmp_path / file.storage_key).is_file()
    other = _row(session, user, "다른 필기.txt", 10)
    a, b = sorted([fid, other.id], key=str)
    session.add(SimilarPair(user_id=user.id, file_a_id=a, file_b_id=b, kind=SimilarKind.SIMILAR, score=0.9))
    assignment = Assignment(course_id=courses["dm"].id, source=Source.MANUAL, title="과제 1")
    project = Project(user_id=user.id, kind=ProjectKind.PERSONAL_PROJECT, title="프로젝트", template_key="personal_v1")
    session.add_all([assignment, project])
    session.flush()
    session.add_all([
        AssignmentFile(user_id=user.id, assignment_id=assignment.id, file_id=fid),
        ProjectFile(project_id=project.id, file_id=fid),
        ProfileItem(user_id=user.id, kind=ProfileItemKind.AWARD, title="상", evidence_file_id=fid),
        Artifact(user_id=user.id, kind=ArtifactKind.VOCAB, title="단어장", course_id=courses["dm"].id,
                 content={"sources": [{"key": f"file:{fid}", "title": "이산수학_3주차_필기.txt"},
                                      {"key": f"file:{other.id}", "title": "다른 필기.txt"}]}),
    ])
    session.commit()
    events_before = session.scalar(sa.select(sa.func.count()).select_from(ClassificationEvent))
    assert events_before == 1

    res = api.delete(f"/api/files/{fid}")
    assert res.status_code == 200, res.text
    assert res.json() == {"deleted": 1, "old_versions": 0, "freed_bytes": len("귀납법 정리 노트".encode()), "used_bytes": 10}
    session.expire_all()
    assert session.get(File, fid) is None
    assert not (tmp_path / file.storage_key).exists()  # 실물도 지움
    event = session.scalars(sa.select(ClassificationEvent)).one()
    assert event.file_id is None and event.user_id == user.id  # 분류 기록은 user_id만 남김
    for model in (SimilarPair, AssignmentFile, ProjectFile):
        assert session.scalar(sa.select(sa.func.count()).select_from(model)) == 0
    assert session.scalar(sa.select(sa.func.count()).select_from(FileText).where(FileText.file_id == fid)) == 0
    assert session.scalars(sa.select(ProfileItem)).one().evidence_file_id is None
    sources = session.scalars(sa.select(Artifact)).one().content["sources"]
    assert sources[0]["title"] == "이산수학_3주차_필기.txt" and sources[0]["deleted"] is True
    assert not sources[0]["key"].startswith("file:") and sources[1]["key"] == f"file:{other.id}"
    logged = session.scalars(sa.select(EventLog).where(EventLog.name == "file.deleted")).one()
    assert logged.props["files"] == 1 and logged.props["local_failed"] == 0
    assert api.get(f"/api/files/{fid}/content").status_code == 404


def test_deleting_the_keeper_takes_its_old_versions(
    api: TestClient, session: Session, user: User, tmp_path: Path  # noqa: F811
) -> None:
    keeper = _row(session, user, "보고서_v3.txt", 300)
    _row(session, user, "보고서_v2.txt", 200, superseded_by_id=keeper.id, supersede_kind=SupersedeKind.VERSION)
    _row(session, user, "보고서_백업.txt", 100, superseded_by_id=keeper.id, supersede_kind=SupersedeKind.BACKUP)
    stay = _row(session, user, "다른 자료.txt", 50)
    session.commit()
    body = api.get("/api/storage").json()
    assert {f["filename"]: f["version_count"] for f in body["files"]}["보고서_v3.txt"] == 2
    res = api.delete(f"/api/files/{keeper.id}")
    assert res.status_code == 200 and res.json()["deleted"] == 3 and res.json()["old_versions"] == 2
    assert res.json()["freed_bytes"] == 600 and res.json()["used_bytes"] == 50
    session.expire_all()
    assert {f.id for f in session.scalars(sa.select(File)).all()} == {stay.id}


def test_deleting_an_old_version_alone_keeps_the_keeper(api: TestClient, session: Session, user: User) -> None:  # noqa: F811
    keeper = _row(session, user, "보고서_v2.txt", 300)
    old = _row(session, user, "보고서_v1.txt", 200, superseded_by_id=keeper.id, supersede_kind=SupersedeKind.VERSION)
    session.commit()
    res = api.delete(f"/api/files/{old.id}")
    assert res.status_code == 200 and res.json()["deleted"] == 1
    session.expire_all()
    assert session.get(File, keeper.id) is not None and session.get(File, old.id) is None


def test_shared_local_blob_stays_while_another_row_uses_it(
    api: TestClient, session: Session, user: User, courses: dict[str, Course], tmp_path: Path  # noqa: F811
) -> None:
    first = upload(api, [("같은내용.txt", "똑같은 본문".encode())], [ms(2026, 9, 16)])[0]["file"]["id"]
    second = upload(api, [("같은내용 사본.txt", "똑같은 본문".encode())], [ms(2026, 9, 16)])[0]["file"]["id"]
    key = session.get(File, uuid.UUID(first)).storage_key
    assert key == session.get(File, uuid.UUID(second)).storage_key
    assert api.delete(f"/api/files/{first}").status_code == 200
    assert (tmp_path / key).is_file()  # 내 PC 저장은 같은 내용을 한 실물로 두므로 남은 행이 쓰는 동안 둔다
    assert api.delete(f"/api/files/{second}").status_code == 200
    assert not (tmp_path / key).exists()


def test_cannot_delete_submissions_or_other_users_files(api: TestClient, session: Session, user: User) -> None:  # noqa: F811
    sub = _row(session, user, "과제1.pdf", 0, key=None, origin=FileOrigin.LMS_SUBMISSION, external_id="att1")
    other = User(display_name="남", email="other@example.com")
    session.add(other)
    session.flush()
    theirs = _row(session, other, "남의 파일.txt", 10)
    session.commit()
    res = api.delete(f"/api/files/{sub.id}")
    assert res.status_code == 400 and "eClass 제출 파일" in res.json()["detail"]["message"]
    assert api.delete(f"/api/files/{theirs.id}").status_code == 404
    session.expire_all()
    assert session.get(File, sub.id) is not None and session.get(File, theirs.id) is not None


def test_blob_file_is_deleted_from_store_and_failure_still_removes_the_row(
    api: TestClient, session: Session, user: User, blob: dict[str, object]  # noqa: F811
) -> None:
    store: dict[str, bytes] = blob["store"]  # type: ignore[assignment]
    store[f"u/{user.id}/a.txt"] = b"a"
    a = _row(session, user, "a.txt", 1, key=f"blob:u/{user.id}/a.txt")
    b = _row(session, user, "b.txt", 1, key=f"blob:u/{user.id}/b.txt")
    session.commit()
    assert api.delete(f"/api/files/{a.id}").status_code == 200
    assert blob["deleted"] == [f"u/{user.id}/a.txt"]
    blob["fail_delete"] = True
    res = api.delete(f"/api/files/{b.id}")
    assert res.status_code == 200  # 실물을 지우지 못해도 행은 지움
    session.expire_all()
    assert session.get(File, b.id) is None
    logged = session.scalars(sa.select(EventLog).where(EventLog.name == "file.deleted").order_by(EventLog.created_at)).all()
    assert [e.props["blob_failed"] for e in logged] == [0, 1]


def test_delete_needs_login(anon_client: TestClient) -> None:
    assert anon_client.delete(f"/api/files/{uuid.uuid4()}").status_code == 401
    assert anon_client.get("/api/storage").status_code == 401



# ---------------------------------------------------------------------------
# 목록의 쓰임 표시(11/19 검토 1번)
# ---------------------------------------------------------------------------


def test_storage_list_says_which_award_or_item_uses_a_photo_or_evidence(
    api: TestClient, session: Session, user: User  # noqa: F811
) -> None:
    now_photo = _row(session, user, "IMG_1.jpg", 500, origin=FileOrigin.PROFILE_EVIDENCE, content_type="image/jpeg")
    _row(session, user, "IMG_0.jpg", 400, origin=FileOrigin.PROFILE_EVIDENCE, content_type="image/jpeg")
    evidence = _row(session, user, "합격증.pdf", 300, origin=FileOrigin.PROFILE_EVIDENCE, content_type="application/pdf")
    _row(session, user, "떨어진 증빙.pdf", 200, origin=FileOrigin.PROFILE_EVIDENCE, content_type="application/pdf")
    _row(session, user, "필기.txt", 100)
    session.add_all([
        ProfileItem(user_id=user.id, kind=ProfileItemKind.AWARD, title="해커톤 대상", photo_file_id=now_photo.id),
        ProfileItem(user_id=user.id, kind=ProfileItemKind.CERTIFICATION, title="정보처리기사", evidence_file_id=evidence.id),
    ])
    session.commit()
    files = {f["filename"]: f["uses"] for f in api.get("/api/storage").json()["files"]}
    assert files["IMG_1.jpg"] == [{"kind": "award_photo", "title": "해커톤 대상"}]
    assert files["IMG_0.jpg"] == [{"kind": "unused_photo", "title": None}]  # 사진 바꾸기로 밀려난 옛 사진
    assert files["합격증.pdf"] == [{"kind": "evidence", "title": "정보처리기사"}]
    assert files["떨어진 증빙.pdf"] == [{"kind": "unused_evidence", "title": None}]
    assert files["필기.txt"] == []  # 내가 올린 자료는 쓰임 표시 없음


# ---------------------------------------------------------------------------
# 등록 거절 때 실물 지우기, 토큰 시간당 상한, 고아 실물 정리(11/19 검토 2번)
# ---------------------------------------------------------------------------


def test_every_register_rejection_removes_the_uploaded_blob(
    api: TestClient, session: Session, user: User, courses: dict[str, Course], blob: dict[str, object]  # noqa: F811
) -> None:
    store: dict[str, bytes] = blob["store"]  # type: ignore[assignment]
    path = f"u/{user.id}/a-1.txt"
    store[path] = b"hello"
    # 과목 없이 주차만 줌(store_uploads의 ValueError): 400이고 실물을 지운다
    bad = api.post("/api/files/register", json={"items": [{"pathname": path, "filename": "a.txt"}], "week_no": 3})
    assert bad.status_code == 400 and blob["deleted"] == [path] and store == {}
    # 남의 경로가 섞이면 403이고 아무것도 지우지 않는다
    store[path] = b"hello"
    mixed = api.post("/api/files/register", json={"items": [{"pathname": path, "filename": "a.txt"},
                                                            {"pathname": f"u/{uuid.uuid4()}/b.txt", "filename": "b.txt"}]})
    assert mixed.status_code == 403 and blob["deleted"] == [path] and path in store
    # 한 번에 등록할 수 있는 크기를 넘음(413)도 지운다
    big = f"u/{user.id}/big-1.bin"
    store[big] = b"x"
    real_size = files_api.blob_size
    files_api.blob_size = lambda p: files_api.MAX_REGISTER_BYTES + 1  # type: ignore[assignment]
    try:
        over = api.post("/api/files/register", json={"items": [{"pathname": big, "filename": "big.bin"}]})
    finally:
        files_api.blob_size = real_size  # type: ignore[assignment]
    assert over.status_code == 413 and blob["deleted"] == [path, big]
    assert session.scalar(sa.select(sa.func.count()).select_from(File)) == 0


def test_photo_and_evidence_register_rejections_remove_the_blob(
    api: TestClient, session: Session, user: User, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    deleted: list[str] = []
    blobs = {f"u/{user.id}/photo-a.jpg": jpeg(exif=True), f"u/{user.id}/evidence-a.pdf": b"%PDF-1.4 x"}
    monkeypatch.setattr(portfolio_api, "blob_enabled", lambda: True)
    monkeypatch.setattr(portfolio_api, "read_blob", lambda path, limit: blobs[path])
    monkeypatch.setattr(files_api, "delete_blob", lambda paths: deleted.extend(paths))  # 거절 때 지우기는 files.remove_unused_blobs가 한다
    meta = api.post("/api/profile-photos/register", json={"pathname": f"u/{user.id}/photo-a.jpg", "filename": "상장.jpg"})
    assert meta.status_code == 400 and deleted == [f"u/{user.id}/photo-a.jpg"]
    # 없는 항목에 증빙 등록(404)도 받은 실물을 지운다
    missing = api.post(f"/api/profile-items/{uuid.uuid4()}/evidence/register",
                       json={"pathname": f"u/{user.id}/evidence-a.pdf", "filename": "a.pdf"})
    assert missing.status_code == 404 and deleted[-1] == f"u/{user.id}/evidence-a.pdf"
    # 남의 경로는 지우지 않는다
    other = api.post("/api/profile-photos/register", json={"pathname": f"u/{uuid.uuid4()}/p.jpg", "filename": "p.jpg"})
    assert other.status_code == 403 and len(deleted) == 2
    assert session.scalar(sa.select(sa.func.count()).select_from(File)) == 0


def test_upload_tokens_are_capped_per_user_per_hour(
    api: TestClient, session: Session, user: User, blob: dict[str, object], monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    monkeypatch.setattr(files_api, "BLOB_TOKENS_PER_HOUR", 3)
    for _ in range(3):
        assert _token(api, user).status_code == 200
    res = _token(api, user)
    assert res.status_code == 429 and "한 시간에 파일 3개까지" in res.json()["detail"]["message"]
    assert len(blob["tokens"]) == 3  # type: ignore[arg-type]
    # 한 시간이 지난 발급은 세지 않는다. 다른 사용자의 발급도 세지 않는다
    for e in session.scalars(sa.select(EventLog).where(EventLog.name == files_api.BLOB_TOKEN_EVENT)).all():
        e.created_at = datetime.now(UTC) - timedelta(hours=1, minutes=1)
    other = User(display_name="남", email="other@example.com")
    session.add(other)
    session.flush()
    session.add_all([EventLog(user_id=other.id, name=files_api.BLOB_TOKEN_EVENT, props={}) for _ in range(5)])
    session.commit()
    assert _token(api, user).status_code == 200
    logged = session.scalars(sa.select(EventLog).where(EventLog.name == files_api.BLOB_TOKEN_EVENT,
                                                       EventLog.user_id == user.id)).all()
    # 경로·파일 이름은 남기지 않는다. 바이트 수와 경로의 짧은 해시만(11/20 재검토 4번)
    assert len(logged) == 4 and all(set(e.props) == {"max_bytes", "path_hash"} for e in logged)
    assert all(e.props["max_bytes"] == 50 * MB and "a.txt" not in str(e.props) for e in logged)


def test_orphan_sweep_removes_only_old_unregistered_blobs(session: Session, user: User) -> None:
    now = datetime(2026, 11, 20, 20, 0, tzinfo=UTC)
    day_old = now - timedelta(hours=2, minutes=1)  # ORPHAN_MIN_AGE(11/20 재검토 4번: 2시간)보다 오래됨
    fresh = now - timedelta(hours=1, minutes=50)
    assert files_api.ORPHAN_MIN_AGE == timedelta(hours=2)
    registered = f"u/{user.id}/kept-1.txt"
    _row(session, user, "kept.txt", 10, key=f"blob:{registered}")
    session.commit()
    gone_user = uuid.uuid4()  # 탈퇴한 사용자 경로에 남은 실물도 걸린다
    listing = [
        (registered, 10, day_old),
        (f"u/{user.id}/orphan-1.txt", 20, day_old),
        (f"u/{gone_user}/left-1.txt", 30, day_old.replace(tzinfo=None)),  # 시간대 없는 값도 UTC로 본다
        (f"u/{user.id}/just-uploaded.txt", 40, fresh),  # 올리고 등록하기 전일 수 있다
        ("u/not-a-user/x.txt", 50, day_old),  # 사용자 경로 꼴이 아님
    ]
    calls: list[list[str]] = []
    prefixes: list[str] = []

    def lister(prefix: str):  # noqa: ANN202
        prefixes.append(prefix)
        return iter(listing)

    result = files_api.sweep_orphan_blobs(session, now=now, lister=lister, deleter=calls.append)
    assert prefixes == ["u/"]
    assert calls == [[f"u/{user.id}/orphan-1.txt", f"u/{gone_user}/left-1.txt"]]
    assert result == {"listed": 5, "orphans": 2, "removed": 2}

    def broken(paths: list[str]) -> None:
        raise RuntimeError("저장소 오류(합성)")

    assert files_api.sweep_orphan_blobs(session, now=now, lister=lister, deleter=broken)["removed"] == 0


def test_daily_cron_runs_the_orphan_sweep_only_with_blob(session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    @contextmanager
    def factory():  # noqa: ANN202
        yield session

    seen: list[object] = []

    def fake_sweep(s: Session) -> dict[str, int]:
        seen.append(s)
        return {"listed": 3, "orphans": 1, "removed": 1}

    monkeypatch.setattr(cron_api, "sweep_orphan_blobs", fake_sweep)
    monkeypatch.setattr(cron_api, "blob_enabled", lambda: False)
    assert cron_api._sweep_orphans(factory) == 0 and seen == []
    monkeypatch.setattr(cron_api, "blob_enabled", lambda: True)
    assert cron_api._sweep_orphans(factory) == 1 and seen == [session]

    def boom(s: Session) -> dict[str, int]:
        raise RuntimeError("목록 오류(합성)")

    monkeypatch.setattr(cron_api, "sweep_orphan_blobs", boom)
    assert cron_api._sweep_orphans(factory) == 0  # 정리 실패는 동기화 결과를 망치지 않는다


# ---------------------------------------------------------------------------
# 원본 열기 캐시(11/19 검토 5번)
# ---------------------------------------------------------------------------


def test_content_is_revalidated_every_time_with_an_etag(
    api: TestClient, session: Session, user: User, courses: dict[str, Course]  # noqa: F811
) -> None:
    [r] = upload(api, [("캐시시험.txt", "본문".encode())], [ms(2026, 9, 16)])
    fid = r["file"]["id"]
    first = api.get(f"/api/files/{fid}/content")
    assert first.status_code == 200 and first.headers["cache-control"] == "private, no-cache"
    etag = first.headers["etag"]
    assert etag.startswith(f'"{uuid.UUID(fid).hex}-') and len(etag) == 2 + 32 + 1 + 12
    again = api.get(f"/api/files/{fid}/content", headers={"If-None-Match": etag})
    assert again.status_code == 304 and again.content == b"" and again.headers["etag"] == etag
    assert again.headers["cache-control"] == "private, no-cache"
    assert api.get(f"/api/files/{fid}/content", headers={"If-None-Match": f"W/{etag}"}).status_code == 304
    assert api.get(f"/api/files/{fid}/content", headers={"If-None-Match": '"other"'}).status_code == 200
    # 지운 파일은 같은 ETag로 물어도 404(브라우저 캐시를 다시 쓰지 못함)
    assert api.delete(f"/api/files/{fid}").status_code == 200
    assert api.get(f"/api/files/{fid}/content", headers={"If-None-Match": etag}).status_code == 404


def test_logged_out_browser_cannot_revalidate(anon_client: TestClient, session: Session, user: User) -> None:
    f = _row(session, user, "남의 눈.txt", 3)
    session.commit()
    res = anon_client.get(f"/api/files/{f.id}/content", headers={"If-None-Match": f'"{f.id.hex}"'})
    assert res.status_code == 401


# ---------------------------------------------------------------------------
# 내 PC 저장: 지우기와 같은 내용 올리기가 겹칠 때(11/19 검토 6번)
# ---------------------------------------------------------------------------


def test_local_blob_stays_when_a_same_content_row_appears_while_deleting(
    api: TestClient, session: Session, user: User, courses: dict[str, Course], tmp_path: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    [r] = upload(api, [("같은내용.txt", "겹치는 본문".encode())], [ms(2026, 9, 16)])
    fid = uuid.UUID(r["file"]["id"])
    key = session.get(File, fid).storage_key
    assert key is not None and (tmp_path / key).is_file()
    real_lock = files_api._hold_files_write_lock

    def racing_upload(s: Session) -> None:
        # 지우는 쪽이 DB를 저장한 뒤 실물을 지우기 전에, 다른 요청이 같은 내용을 올려 같은 키의 행을 저장한 경우
        s.add(File(user_id=user.id, origin=FileOrigin.USER_UPLOAD, source=Source.MANUAL, filename="다른 탭.txt",
                   size_bytes=5, storage_key=key))
        s.commit()
        real_lock(s)

    monkeypatch.setattr(files_api, "_hold_files_write_lock", racing_upload)
    assert api.delete(f"/api/files/{fid}").status_code == 200
    assert (tmp_path / key).is_file()  # 새 행이 쓰는 실물은 남는다
    monkeypatch.setattr(files_api, "_hold_files_write_lock", real_lock)
    other = session.scalars(sa.select(File).where(File.storage_key == key)).one()
    assert api.get(f"/api/files/{other.id}/content").status_code == 200
    assert api.delete(f"/api/files/{other.id}").status_code == 200
    assert not (tmp_path / key).exists()
