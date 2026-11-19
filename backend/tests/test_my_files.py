"""1인 저장 상한과 내 파일 지우기(11/19 결정 11): app/domain/services/my_files.py, app/api/files.py.

합성 데이터, 임시 저장 폴더. Vercel Blob은 부르지 않는다(가짜로 바꿔 끼움).
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api import files as files_api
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

    def fake_token(pathname: str, *, max_bytes: int, now: float | None = None) -> str:
        state["tokens"].append(max_bytes)  # type: ignore[attr-defined]
        return "vercel_blob_client_test_token"

    monkeypatch.setattr(files_api, "blob_enabled", lambda: True)
    monkeypatch.setattr(files_api, "read_blob", fake_read)
    monkeypatch.setattr(files_api, "blob_size", lambda p: len(store[p]))
    monkeypatch.setattr(files_api, "delete_blob", fake_delete)
    monkeypatch.setattr(files_api, "make_client_token", fake_token)
    return state


def _token(api: TestClient, user: User):  # noqa: ANN202
    return api.post("/api/blob-upload", json={"type": "blob.generate-client-token",
                                               "payload": {"pathname": f"u/{user.id}/a.txt"}})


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

