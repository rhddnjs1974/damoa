"""수상 사진 갤러리(11/19 결정 7)와 프로필 카드(후보 22). 합성 데이터만(실제 사진·위치 없음)."""

from __future__ import annotations

import base64
import struct
import uuid
import zlib
from collections.abc import Iterator
from pathlib import Path

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api import portfolio as portfolio_api
from app.api.deps import SESSION_COOKIE, get_storage_dir, session_lifetime
from app.domain.models import EventLog, File, ProfileItem, ProfileItemKind, Project, PublicProfile, User
from app.domain.services.auth import hash_password, make_session_token
from app.domain.services.portfolio import TagError, clean_tags, tag_suggestions
from app.domain.services.profile_photos import (
    HEIC_MESSAGE,
    PhotoError,
    clean_photo,
    sniff_photo,
    strip_metadata,
)
from app.main import app as fastapi_app
from tests.conftest import TEST_SECRET

GPS = b"GPS 37.5,126.9 fake"  # 합성 '위치' 표시. 저장된 실물에 이 바이트가 남으면 안 된다


def jpeg(*, exif: bool = False, comment: bool = False) -> bytes:
    """구조만 맞춘 합성 JPEG: SOI, APP0(JFIF), [APP1 Exif], [COM], SOS, 화소 조각, EOI."""
    parts = [b"\xff\xd8", b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"]
    if exif:
        payload = b"Exif\x00\x00" + GPS
        parts.append(b"\xff\xe1" + struct.pack(">H", len(payload) + 2) + payload)
    if comment:
        parts.append(b"\xff\xfe" + struct.pack(">H", 9) + b"comment")
    parts.append(b"\xff\xda" + struct.pack(">H", 8) + b"\x01\x01\x00\x00\x3f\x00")
    parts.append(b"\x12\x34\xff\x00\x56")  # 화소 데이터(FF 00 채움 포함)
    parts.append(b"\xff\xd9")
    return b"".join(parts)


# Apple ImageIO(맥·아이폰 Safari의 canvas.toBlob)가 내는 것으로 알려진 JPEG 머리: APP0 JFIF(72dpi), APP1 Exif(색 공간과
# 가로세로 화소 수만, GPS 없음), APP13 Photoshop 3.0. 널리 보이는 base64 시작부를 그대로 옮겼다(실제 Safari로 만든 표본은 아님)
SAFARI_HEAD = base64.b64decode(
    "/9j/4AAQSkZJRgABAQAASABIAAD/4QBMRXhpZgAATU0AKgAAAAgAAYdpAAQAAAABAAAAGgAAAAAAA6ABAAMAAAABAAEAAKACAAQAAAABAAAAAqADAAQAAAABAAAAAgAAAAD/"
    "7QA4UGhvdG9zaG9wIDMuMAA4QklNBAQAAAAAAAA4QklNBCUAAAAAABDUHYzZjwCyBOmACZjs+EJ+"
)
_JPEG_BODY = b"\xff\xdb\x00\x43\x00" + bytes(64) + b"\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00\x12\x34\xff\x00\x56\xff\xd9"


def safari_jpeg(*, browser_stripped: bool) -> bytes:
    """browser_stripped=True는 화면(photo.ts stripJpegMetadata)이 APP0 말고 APPn·주석을 지운 뒤 보내는 꼴."""
    head = SAFARI_HEAD[:20] if browser_stripped else SAFARI_HEAD  # SOI(2) + APP0(18)
    return head + _JPEG_BODY


def _png_chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def png(*, exif: bool = False) -> bytes:
    out = b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
    if exif:
        out += _png_chunk(b"eXIf", GPS) + _png_chunk(b"tEXt", b"Comment\x00hello")
    return out + _png_chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00")) + _png_chunk(b"IEND", b"")


def _webp_chunk(kind: bytes, data: bytes) -> bytes:
    return kind + struct.pack("<I", len(data)) + data + (b"\x00" if len(data) % 2 else b"")


def webp(*, exif: bool = False) -> bytes:
    flags = 0x08 if exif else 0
    chunks = _webp_chunk(b"VP8X", bytes([flags, 0, 0, 0]) + b"\x00\x00\x00\x00\x00\x00")
    chunks += _webp_chunk(b"VP8L", b"\x2f\x00\x00\x00\x00")
    if exif:
        chunks += _webp_chunk(b"EXIF", GPS)
    return b"RIFF" + struct.pack("<I", len(chunks) + 4) + b"WEBP" + chunks


HEIC = b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00mif1heic" + b"\x00" * 16


@pytest.fixture
def api(client: TestClient, tmp_path: Path) -> Iterator[TestClient]:
    fastapi_app.dependency_overrides[get_storage_dir] = lambda: tmp_path
    yield client


def _upload(api: TestClient, data: bytes, name: str = "상장.jpg", ctype: str = "image/jpeg"):  # type: ignore[no-untyped-def]
    return api.post("/api/profile-photos", files={"file": (name, data, ctype)})


def _award(api: TestClient, title: str = "경진대회 우수상", **extra: object):  # type: ignore[no-untyped-def]
    return api.post("/api/profile-items", json={"kind": "AWARD", "title": title, **extra})


# ---------------------------------------------------------------------------
# 형식·메타데이터(서비스)
# ---------------------------------------------------------------------------


def test_sniff_accepts_jpeg_png_webp_and_explains_heic() -> None:
    assert sniff_photo(jpeg()).content_type == "image/jpeg"
    assert sniff_photo(png()).content_type == "image/png"
    assert sniff_photo(webp()).content_type == "image/webp"
    with pytest.raises(PhotoError) as heic:
        sniff_photo(HEIC)
    assert str(heic.value) == HEIC_MESSAGE and "높은 호환성" in HEIC_MESSAGE
    for bad in (b"%PDF-1.4 fake", b"GIF89a....", b"<svg xmlns='http://www.w3.org/2000/svg'/>"):
        with pytest.raises(PhotoError, match="JPG·PNG·WebP"):
            sniff_photo(bad)
    with pytest.raises(PhotoError):
        clean_photo(b"")


def test_strip_removes_exif_but_keeps_pixels() -> None:
    raw = jpeg(exif=True, comment=True)
    kind, clean = clean_photo(raw)
    assert GPS not in clean and b"comment" not in clean
    assert clean == jpeg()  # APP0·SOS·화소·EOI는 그대로
    assert strip_metadata(jpeg(), kind) == jpeg()  # 이미 깨끗하면 바뀌지 않음

    kind, clean = clean_photo(png(exif=True))
    assert GPS not in clean and b"tEXt" not in clean and clean == png()

    kind, clean = clean_photo(webp(exif=True))
    assert GPS not in clean and b"EXIF" not in clean
    assert clean[20] & 0x08 == 0  # VP8X의 EXIF 표시도 끔
    assert struct.unpack("<I", clean[4:8])[0] == len(clean) - 8  # RIFF 크기를 다시 맞춤

    with pytest.raises(PhotoError, match="깨져"):
        clean_photo(b"\xff\xd8\xff\xe1\x00\xff" + b"x" * 4)


# ---------------------------------------------------------------------------
# 올리기·등록·권한
# ---------------------------------------------------------------------------


def test_new_award_needs_a_photo_and_stored_photo_has_no_location(api: TestClient, session: Session) -> None:
    res = _award(api)
    assert res.status_code == 400 and "사진" in res.json()["detail"]["message"]

    up = _upload(api, jpeg(exif=True), name="IMG_0001.jpeg")
    assert up.status_code == 201
    photo = up.json()
    assert photo["content_type"] == "image/jpeg" and photo["filename"] == "IMG_0001.jpg"
    content = api.get(f"/api/files/{photo['id']}/content")
    assert content.status_code == 200 and GPS not in content.content and content.content == jpeg()
    assert content.headers["cache-control"].startswith("private")

    item = _award(api, photo_file_id=photo["id"]).json()
    assert item["photo"]["id"] == photo["id"] and item["photo"]["has_content"] is True
    assert api.get("/api/profile-items").json()[0]["photo"]["id"] == photo["id"]
    log = session.scalars(sa.select(EventLog).where(EventLog.name == "portfolio.profile_item_created")).one()
    assert log.props == {"kind": "AWARD", "with_photo": True}

    # 사진은 수상에만
    cert = api.post("/api/profile-items", json={"kind": "CERTIFICATION", "title": "자격", "photo_file_id": photo["id"]})
    assert cert.status_code == 400
    plain = api.post("/api/profile-items", json={"kind": "CERTIFICATION", "title": "자격"}).json()
    assert plain["photo"] is None
    assert api.put(f"/api/profile-items/{plain['id']}/photo", json={"photo_file_id": photo["id"]}).status_code == 400


def test_photo_formats_rejected_with_korean_messages(api: TestClient, session: Session) -> None:
    heic = _upload(api, HEIC, name="IMG_0002.HEIC", ctype="image/heic")
    assert heic.status_code == 415 and "높은 호환성" in heic.json()["detail"]["message"]
    pdf = _upload(api, b"%PDF-1.4 fake", name="상장.jpg", ctype="image/jpeg")  # 이름·형식을 속여도 내용으로 거절
    assert pdf.status_code == 415 and "JPG·PNG·WebP" in pdf.json()["detail"]["message"]
    big = _upload(api, jpeg() + b"\x00" * (10 * 1024 * 1024))
    assert big.status_code == 413
    assert session.scalar(sa.select(sa.func.count()).select_from(File)) == 0
    assert _upload(api, png(exif=True), name="상장.png", ctype="image/png").json()["content_type"] == "image/png"
    assert _upload(api, webp(), name="상장.webp", ctype="image/webp").json()["content_type"] == "image/webp"


def test_only_my_own_photo_can_be_used(api: TestClient, anon_client: TestClient, session: Session, user: User) -> None:
    other = User(display_name="남", email="other@example.com", password_hash=hash_password("other-password-1"))
    session.add(other)
    session.commit()
    mine = _upload(api, jpeg()).json()["id"]
    # 증빙 파일(사진이 아님)과 내 학습 자료는 사진으로 쓸 수 없다
    item = api.post("/api/profile-items", json={"kind": "CERTIFICATION", "title": "자격"}).json()
    ev = api.post(f"/api/profile-items/{item['id']}/evidence", files={"file": ("합격증.pdf", b"%PDF-1.4", "application/pdf")})
    assert _award(api, "증빙으로", photo_file_id=ev.json()["evidence"]["id"]).status_code == 400
    assert _award(api, "없는 사진", photo_file_id=str(uuid.uuid4())).status_code == 400
    award = _award(api, photo_file_id=mine).json()

    # 다른 사람: 내 사진을 자기 수상에 쓰거나, 내 수상 사진을 바꾸거나, 실물을 열 수 없다
    anon_client.cookies.set(SESSION_COOKIE, make_session_token(other.id, TEST_SECRET, session_lifetime()))
    assert anon_client.post("/api/profile-items", json={"kind": "AWARD", "title": "훔친 상", "photo_file_id": mine}).status_code == 400
    theirs = anon_client.post("/api/profile-photos", files={"file": ("x.jpg", jpeg(), "image/jpeg")}).json()["id"]
    assert anon_client.put(f"/api/profile-items/{award['id']}/photo", json={"photo_file_id": theirs}).status_code == 404
    assert anon_client.get(f"/api/files/{mine}/content").status_code == 404
    # 로그인하지 않으면 올릴 수 없다
    anon_client.cookies.clear()
    assert anon_client.post("/api/profile-photos", files={"file": ("x.jpg", jpeg(), "image/jpeg")}).status_code == 401


def test_existing_award_without_photo_stays_and_can_get_one(api: TestClient, session: Session, user: User) -> None:
    old = ProfileItem(user_id=user.id, kind=ProfileItemKind.AWARD, title="예전 상", is_public=True)
    session.add(old)
    session.commit()
    listed = api.get("/api/profile-items").json()
    assert listed[0]["photo"] is None  # 화면은 '사진 올리기' 카드로 보인다
    assert api.patch(f"/api/profile-items/{old.id}", json={"issuer": "학과"}).status_code == 200  # 사진 없이도 고칠 수 있다
    first = _upload(api, jpeg()).json()["id"]
    assert api.put(f"/api/profile-items/{old.id}/photo", json={"photo_file_id": first}).json()["photo"]["id"] == first
    second = _upload(api, png(), name="새.png", ctype="image/png").json()["id"]
    assert api.put(f"/api/profile-items/{old.id}/photo", json={"photo_file_id": second}).json()["photo"]["id"] == second
    assert session.get(File, uuid.UUID(first)) is not None  # 바꿔도 옛 사진 파일은 남는다


def test_photos_are_hidden_from_files_search_similar_and_courses(api: TestClient, session: Session) -> None:
    photo = _upload(api, jpeg(), name="수상사진검색어.jpg").json()
    _award(api, photo_file_id=photo["id"])
    row = session.get(File, uuid.UUID(photo["id"]))
    assert row is not None and str(row.origin) == "PROFILE_EVIDENCE" and row.course_id is None and row.term_id is None
    assert api.get("/api/files").json() == []
    assert api.get("/api/files?unclassified=true").json() == []
    assert api.get("/api/search", params={"q": "수상사진검색어"}).json()["total"] == 0
    similar = api.get("/api/similar").json()
    assert similar["pairs"] == [] and similar["backup_count"] == 0
    assert api.get("/api/timeline").status_code == 200


def test_public_profile_never_shows_photos(api: TestClient, anon_client: TestClient) -> None:
    photo = _upload(api, jpeg(), name="공개안됨사진.jpg").json()
    _award(api, "공개 상", photo_file_id=photo["id"], is_public=True)
    api.put("/api/public-profile", json={"slug": "photo-test", "is_enabled": True})
    anon_client.cookies.clear()
    res = anon_client.get("/api/public/photo-test")
    assert res.status_code == 200 and [i["title"] for i in res.json()["items"]] == ["공개 상"]
    assert photo["id"] not in res.text and "공개안됨사진" not in res.text and "photo" not in res.json()["items"][0]


def test_blob_register_rejects_photos_with_metadata(
    api: TestClient, monkeypatch: pytest.MonkeyPatch, user: User, session: Session
) -> None:
    blobs = {f"u/{user.id}/photo-a.jpg": jpeg(), f"u/{user.id}/photo-b.jpg": jpeg(exif=True), f"u/{user.id}/photo-c.heic": HEIC}
    monkeypatch.setattr(portfolio_api, "blob_enabled", lambda: True)
    monkeypatch.setattr(portfolio_api, "read_blob", lambda path, limit: blobs[path])
    ok = api.post("/api/profile-photos/register", json={"pathname": f"u/{user.id}/photo-a.jpg", "filename": "상장.jpg"})
    assert ok.status_code == 201
    row = session.get(File, uuid.UUID(ok.json()["id"]))
    assert row is not None and row.storage_key == f"blob:u/{user.id}/photo-a.jpg"
    meta = api.post("/api/profile-photos/register", json={"pathname": f"u/{user.id}/photo-b.jpg", "filename": "b.jpg"})
    assert meta.status_code == 400 and "촬영 정보" in meta.json()["detail"]["message"]
    heic = api.post("/api/profile-photos/register", json={"pathname": f"u/{user.id}/photo-c.heic", "filename": "c.heic"})
    assert heic.status_code == 415
    other = api.post("/api/profile-photos/register", json={"pathname": f"u/{uuid.uuid4()}/photo-a.jpg", "filename": "a.jpg"})
    assert other.status_code == 403


def test_safari_canvas_jpeg_passes_once_the_browser_strips_app_segments(
    api: TestClient, monkeypatch: pytest.MonkeyPatch, user: User
) -> None:
    """11/19 검토 7: Safari canvas JPEG는 위치가 없어도 APP1·APP13이 붙는다. 서버 검사는 그대로(그대로 오면 거절),
    화면이 APP0 말고 APPn·주석을 지워 보내면 서버가 지울 것이 없어 통과한다."""
    raw, stripped = safari_jpeg(browser_stripped=False), safari_jpeg(browser_stripped=True)
    assert raw[20:22] == b"\xff\xe1" and b"Photoshop 3.0" in raw  # 표본이 APP1·APP13을 가졌는지
    assert clean_photo(raw)[1] == stripped  # 서버가 지우는 것과 화면이 지우는 것이 같다
    assert clean_photo(stripped)[1] == stripped
    blobs = {f"u/{user.id}/photo-raw.jpg": raw, f"u/{user.id}/photo-ok.jpg": stripped}
    monkeypatch.setattr(portfolio_api, "blob_enabled", lambda: True)
    monkeypatch.setattr(portfolio_api, "read_blob", lambda path, limit: blobs[path])
    res = api.post("/api/profile-photos/register", json={"pathname": f"u/{user.id}/photo-raw.jpg", "filename": "a.jpg"})
    assert res.status_code == 400 and "촬영 정보" in res.json()["detail"]["message"]
    assert api.post("/api/profile-photos/register", json={"pathname": f"u/{user.id}/photo-ok.jpg", "filename": "a.jpg"}).status_code == 201


# ---------------------------------------------------------------------------
# 프로필 카드
# ---------------------------------------------------------------------------


def test_clean_tags_and_suggestions() -> None:
    assert clean_tags([" #React ", "react", "", "- Spring Boot", "FastAPI"]) == ["React", "Spring Boot", "FastAPI"]
    with pytest.raises(TagError):
        clean_tags(["x" * 31])
    with pytest.raises(TagError):
        clean_tags([f"t{i}" for i in range(21)])
    a = Project(title="A", sections=[{"key": "tech", "body": "React, TypeScript / FastAPI"}])
    b = Project(title="B", sections=[{"key": "tech", "body": "- FastAPI\n- PostgreSQL\n이 프로젝트에서는 서버를 직접 만들어 배포까지 해 보았습니다"}])
    c = Project(title="C", sections=[{"key": "overview", "body": "Java"}])  # '사용 기술'이 아닌 칸은 보지 않는다
    assert tag_suggestions([a, b, c], ["typescript"]) == ["FastAPI", "React", "PostgreSQL"]


def test_profile_card_saves_and_counts(api: TestClient, session: Session, user: User) -> None:
    empty = api.get("/api/profile-card").json()
    assert empty["name"] == user.display_name and empty["skill_tags"] == [] and empty["desired_role"] is None
    assert empty["counts"] == {"awards": 0, "certifications": 0, "languages": 0, "projects": 0} and empty["is_public"] is False

    pid = api.post("/api/projects", json={"template_key": "team_project_v1", "title": "다모아"}).json()["id"]
    api.patch(f"/api/projects/{pid}", json={"sections": [{"key": "tech", "body": "React, FastAPI, PostgreSQL"}]})
    archived = api.post("/api/projects", json={"template_key": "personal_project_v1", "title": "옛것"}).json()["id"]
    api.patch(f"/api/projects/{archived}", json={"status": "ARCHIVED"})
    _award(api, photo_file_id=_upload(api, jpeg()).json()["id"])
    api.post("/api/profile-items", json={"kind": "CERTIFICATION", "title": "정보처리기사"})
    api.post("/api/profile-items", json={"kind": "LANGUAGE_SCORE", "title": "TOEIC", "acquired_on": "2025-03-09", "score": "900"})

    card = api.get("/api/profile-card").json()
    assert card["counts"] == {"awards": 1, "certifications": 1, "languages": 1, "projects": 1}  # 보관 프로젝트는 빼고
    assert card["tag_suggestions"] == ["React", "FastAPI", "PostgreSQL"]

    saved = api.put("/api/profile-card", json={"desired_role": " 백엔드 개발자 ", "headline": "서버를 공부합니다",
                                               "skill_tags": ["React", "react", "Docker"]}).json()
    assert (saved["desired_role"], saved["headline"], saved["skill_tags"]) == ("백엔드 개발자", "서버를 공부합니다", ["React", "Docker"])
    assert saved["tag_suggestions"] == ["FastAPI", "PostgreSQL"]  # 이미 넣은 태그는 제안에서 빠짐
    # 공개 프로필 설정이 없던 사용자는 꺼진 설정이 생긴다(주소는 무작위)
    profile = session.scalars(sa.select(PublicProfile).where(PublicProfile.user_id == user.id)).one()
    assert profile.is_enabled is False and profile.slug
    settings = api.get("/api/public-profile").json()
    assert settings["headline"] == "서버를 공부합니다" and settings["is_enabled"] is False

    # 보낸 칸만 고친다
    only_role = api.put("/api/profile-card", json={"desired_role": ""}).json()
    assert only_role["desired_role"] is None and only_role["skill_tags"] == ["React", "Docker"] and only_role["headline"] == "서버를 공부합니다"
    assert api.put("/api/profile-card", json={"skill_tags": ["x" * 31]}).status_code == 400
    assert api.put("/api/profile-card", json={"desired_role": "x" * 101}).status_code == 422
    # 공개 설정 저장(주소·이름 등)은 희망 직무·태그를 지우지 않는다
    api.put("/api/public-profile", json={"slug": profile.slug, "is_enabled": False, "headline": "바꾼 소개"})
    after = api.get("/api/profile-card").json()
    assert after["skill_tags"] == ["React", "Docker"] and after["headline"] == "바꾼 소개"


def test_public_header_shows_card_fields_only_when_enabled(api: TestClient, anon_client: TestClient) -> None:
    api.put("/api/public-profile", json={"slug": "card-test", "is_enabled": False})
    api.put("/api/profile-card", json={"desired_role": "프론트엔드 개발자", "headline": "화면을 만듭니다", "skill_tags": ["React", "CSS"]})
    # client와 anon_client는 같은 객체라 쿠키를 잠깐 비웠다가 되돌린다
    owner = api.cookies.get(SESSION_COOKIE)
    assert owner is not None
    anon_client.cookies.clear()
    assert anon_client.get("/api/public/card-test").status_code == 404  # 꺼져 있으면 아무것도 안 보임
    api.cookies.set(SESSION_COOKIE, owner)
    api.put("/api/public-profile", json={"slug": "card-test", "is_enabled": True, "headline": "화면을 만듭니다"})
    anon_client.cookies.clear()
    body = anon_client.get("/api/public/card-test").json()
    assert (body["desired_role"], body["headline"], body["skill_tags"]) == ("프론트엔드 개발자", "화면을 만듭니다", ["React", "CSS"])


def test_profile_card_needs_login(anon_client: TestClient) -> None:
    assert anon_client.get("/api/profile-card").status_code == 401
    assert anon_client.put("/api/profile-card", json={"desired_role": "x"}).status_code == 401


def test_photo_and_evidence_count_toward_the_storage_limit(
    api: TestClient, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """11/19 합친 뒤: 수상 사진·증빙도 1인 저장 상한(결정 11)에 든다. 넘으면 413과 한국어 안내."""
    from app.config import settings

    monkeypatch.setattr(settings, "STORAGE_LIMIT_BYTES", 10)
    res = _upload(api, jpeg())
    assert res.status_code == 413 and "저장 공간" in res.json()["detail"]["message"]
    assert session.scalar(sa.select(sa.func.count()).select_from(File)) == 0


def test_public_settings_change_only_the_fields_sent(api: TestClient) -> None:
    """11/19 검토 10: 한 줄 소개는 카드와 공개 설정 두 곳에서 고친다. 공개 설정 저장이 보내지 않은 칸을 지우거나
    옛 값으로 덮어쓰지 않는다."""
    api.put("/api/public-profile", json={"slug": "two-forms", "is_enabled": False, "headline": "A", "public_name": "별명", "affiliation": "학과"})
    api.put("/api/profile-card", json={"headline": "B"})
    after = api.put("/api/public-profile", json={"slug": "two-forms", "is_enabled": False, "affiliation": "다른 학과"}).json()
    assert (after["headline"], after["public_name"], after["affiliation"]) == ("B", "별명", "다른 학과")
    assert api.get("/api/profile-card").json()["headline"] == "B"
    cleared = api.put("/api/public-profile", json={"slug": "two-forms", "is_enabled": False, "headline": None, "public_name": ""}).json()
    assert (cleared["headline"], cleared["public_name"], cleared["affiliation"]) == (None, None, "다른 학과")


def test_turning_on_after_card_save_uses_the_typed_slug_and_name(api: TestClient, anon_client: TestClient, user: User) -> None:
    """11/19 검토 8: 카드 저장이 무작위 주소로 꺼진 설정을 먼저 만들어도, 켤 때 보낸 주소·공개 이름이 쓰인다
    (화면은 고치던 칸이 있으면 스위치를 켤 때 그 값을 보낸다). 실명(가입 이름)은 나가지 않는다."""
    api.put("/api/profile-card", json={"desired_role": "백엔드 개발자"})
    made = api.get("/api/public-profile").json()
    assert made["slug"] and made["is_enabled"] is False and made["public_name"] is None
    on = api.put("/api/public-profile", json={"slug": "my-nick", "is_enabled": True, "public_name": "별명"}).json()
    assert (on["slug"], on["public_name"], on["is_enabled"]) == ("my-nick", "별명", True)
    owner = api.cookies.get(SESSION_COOKIE)
    assert owner is not None
    anon_client.cookies.clear()
    body = anon_client.get("/api/public/my-nick").json()
    assert body["name"] == "별명" and user.display_name not in anon_client.get("/api/public/my-nick").text
    assert anon_client.get(f"/api/public/{made['slug']}").status_code == 404  # 무작위 주소는 더 쓰지 않음
    api.cookies.set(SESSION_COOKIE, owner)
