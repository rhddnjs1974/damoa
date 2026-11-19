"""수상 사진(11/19 5번 묶음, 결정 7). 자체 구현, 새 의존성 없음.

브라우저가 canvas로 긴 변 1600px 이하 JPEG로 다시 그려 올린다(그때 EXIF가 빠진다). 서버는 그 결과를 믿지 않고
한 번 더 본다.
- 형식: 파일 앞부분(매직 바이트)으로 JPEG·PNG·WebP만 받는다. 브라우저가 알려 준 content_type은 쓰지 않는다.
- HEIC·HEIF(아이폰 기본 형식)는 따로 알아보고 바꾸는 방법을 안내한다.
- 메타데이터: JPEG의 APP1(EXIF·XMP)·APP13(IPTC)·주석, PNG의 eXIf·글 조각·tIME, WebP의 EXIF·XMP 조각을 뺀다.
  위치(GPS)는 EXIF·XMP에 들어 있다. 화소 데이터는 건드리지 않는다.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

__all__ = [
    "HEIC_MESSAGE",
    "MAX_PHOTO_BYTES",
    "PhotoError",
    "PhotoKind",
    "clean_photo",
    "sniff_photo",
    "strip_metadata",
]

MAX_PHOTO_BYTES = 10 * 1024 * 1024  # 브라우저가 줄인 뒤라 보통 1MB 안팎. 그대로 올라온 큰 사진을 막는 상한

HEIC_MESSAGE = (
    "아이폰 사진(HEIC)은 받지 않습니다. 설정 > 카메라 > 포맷에서 '높은 호환성'으로 찍거나, "
    "JPG로 바꿔 올려 주세요"
)
UNSUPPORTED_MESSAGE = "수상 사진은 JPG·PNG·WebP만 올릴 수 있습니다"


class PhotoError(ValueError):
    """사진으로 받을 수 없음. 문구는 화면에 그대로 보인다."""


@dataclass(frozen=True)
class PhotoKind:
    ext: str  # 저장 이름 끝(.jpg 등)
    content_type: str


JPEG = PhotoKind(".jpg", "image/jpeg")
PNG = PhotoKind(".png", "image/png")
WEBP = PhotoKind(".webp", "image/webp")

_HEIF_BRANDS = {b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis", b"hevm", b"hevs", b"mif1", b"msf1"}


def sniff_photo(data: bytes) -> PhotoKind:
    """파일 앞부분으로 형식을 정한다. 받을 수 없으면 PhotoError."""
    if data[:3] == b"\xff\xd8\xff":
        return JPEG
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return PNG
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return WEBP
    if data[4:8] == b"ftyp" and data[8:12] in _HEIF_BRANDS:
        raise PhotoError(HEIC_MESSAGE)
    raise PhotoError(UNSUPPORTED_MESSAGE)


# ---------------------------------------------------------------------------
# 메타데이터 빼기
# ---------------------------------------------------------------------------

# JPEG: APP1(EXIF·XMP), APP13(Photoshop·IPTC), COM(주석). APP0(JFIF)·APP2(색 프로필)·APP14(Adobe 색 변환)는 남긴다
_JPEG_DROP = {0xE1, 0xED, 0xFE}
# 길이 없는 표지: TEM, RST0~7
_JPEG_NO_LENGTH = {0x01, *range(0xD0, 0xD8)}


def _strip_jpeg(data: bytes) -> bytes:
    out = bytearray(b"\xff\xd8")
    i = 2
    n = len(data)
    while i < n:
        if data[i] != 0xFF:
            raise PhotoError("사진 파일이 깨져 있습니다. 다시 저장해 올려 주세요")
        while i < n and data[i] == 0xFF:  # 채움 바이트
            i += 1
        if i >= n:
            break
        marker = data[i]
        i += 1
        if marker == 0xD9:  # EOI
            out += b"\xff\xd9"
            return bytes(out)
        if marker in _JPEG_NO_LENGTH:
            out += bytes((0xFF, marker))
            continue
        if i + 2 > n:
            raise PhotoError("사진 파일이 깨져 있습니다. 다시 저장해 올려 주세요")
        (length,) = struct.unpack(">H", data[i:i + 2])
        if length < 2 or i + length > n:
            raise PhotoError("사진 파일이 깨져 있습니다. 다시 저장해 올려 주세요")
        segment = data[i:i + length]
        i += length
        if marker == 0xDA:  # SOS: 여기부터 끝까지는 화소 데이터(그대로 둔다)
            out += bytes((0xFF, marker)) + segment + data[i:]
            return bytes(out)
        if marker not in _JPEG_DROP:
            out += bytes((0xFF, marker)) + segment
    return bytes(out)


_PNG_DROP = {b"eXIf", b"tEXt", b"iTXt", b"zTXt", b"tIME"}


def _strip_png(data: bytes) -> bytes:
    out = bytearray(data[:8])
    i = 8
    n = len(data)
    while i + 12 <= n:
        (length,) = struct.unpack(">I", data[i:i + 4])
        kind = data[i + 4:i + 8]
        end = i + 12 + length
        if end > n:
            raise PhotoError("사진 파일이 깨져 있습니다. 다시 저장해 올려 주세요")
        if kind not in _PNG_DROP:
            out += data[i:end]
        i = end
        if kind == b"IEND":
            break
    return bytes(out)


_WEBP_DROP = {b"EXIF", b"XMP "}
_VP8X_EXIF = 0x08
_VP8X_XMP = 0x04


def _strip_webp(data: bytes) -> bytes:
    chunks = bytearray()
    i = 12
    n = len(data)
    while i + 8 <= n:
        kind = data[i:i + 4]
        (size,) = struct.unpack("<I", data[i + 4:i + 8])
        end = i + 8 + size + (size & 1)  # 홀수 크기 조각은 한 바이트 채움
        if i + 8 + size > n:
            raise PhotoError("사진 파일이 깨져 있습니다. 다시 저장해 올려 주세요")
        chunk = bytearray(data[i:min(end, n)])
        if kind == b"VP8X" and size >= 1:
            chunk[8] &= ~(_VP8X_EXIF | _VP8X_XMP) & 0xFF
        if kind not in _WEBP_DROP:
            chunks += chunk
        i = end
    return b"RIFF" + struct.pack("<I", len(chunks) + 4) + b"WEBP" + bytes(chunks)


def strip_metadata(data: bytes, kind: PhotoKind) -> bytes:
    if kind is JPEG:
        return _strip_jpeg(data)
    if kind is PNG:
        return _strip_png(data)
    return _strip_webp(data)


def clean_photo(data: bytes) -> tuple[PhotoKind, bytes]:
    """형식을 확인하고 메타데이터를 뺀 바이트를 돌려준다."""
    if not data:
        raise PhotoError("빈 파일입니다")
    if len(data) > MAX_PHOTO_BYTES:
        raise PhotoError(f"수상 사진은 {MAX_PHOTO_BYTES // (1024 * 1024)}MB까지 올릴 수 있습니다")
    kind = sniff_photo(data)
    return kind, strip_metadata(data, kind)
