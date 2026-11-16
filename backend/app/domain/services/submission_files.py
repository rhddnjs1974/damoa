"""eClass 제출 파일 미리보기·내려받기(11/16 결정 "섞어 쓰기"). 자체 구현.

원본은 저장하지 않는다(동기화도 본문 글자만 뽑고 버림). 보는 방법은 셋을 섞는다.
1. 저장된 본문 글자가 있으면 그것(PDF·Word·PPT·HWPX·텍스트). eClass를 부르지 않는다.
2. 코드·텍스트 같은 작은 글 파일(1MB 이하)과 압축 파일 목록(20MB 이하)은 열 때 eClass에서 받아 보여 주고 버린다.
3. 내려받기와 사진은 그때 eClass에서 새 주소를 받아 브라우저를 그 주소로 보낸다(주소는 저장하지 않음).

새 주소: eClass 첨부 주소는 서명이 붙은 단기 주소라 동기화 때 저장하지 않았다. 그래서 그 과목의 과제 목록
(동기화가 쓰는 것과 같은 요청, GET /courses/:id/assignments?include[]=submission)을 다시 받아 같은 첨부 id를 찾는다.
"""

from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass, field
from pathlib import PurePath

from app.integrations.lms.base import LmsAdapter, LmsAttachment, LmsError

__all__ = [
    "CODE_SUFFIXES",
    "IMAGE_SUFFIXES",
    "MAX_TEXT_FETCH_BYTES",
    "MAX_ZIP_FETCH_BYTES",
    "AttachmentGone",
    "ZipEntry",
    "decode_text",
    "find_attachment",
    "list_zip",
    "preview_kind",
]

MAX_TEXT_FETCH_BYTES = 1 * 1024 * 1024
MAX_ZIP_FETCH_BYTES = 20 * 1024 * 1024
MAX_PREVIEW_CHARS = 60_000
MAX_ZIP_ENTRIES = 300

CODE_SUFFIXES = frozenset(
    ".c .h .cc .cpp .cxx .hpp .hh .py .java .kt .kts .js .jsx .ts .tsx .go .rs .cs .rb .php .swift .m .r .sql .sh "
    ".bat .ps1 .asm .s .v .sv .vhd .vhdl .ml .hs .scala .lua .pl .csv .tsv .json .xml .yml .yaml .html "
    ".htm .css .ipynb .ini .cfg .toml .tex".split()
)
TEXT_SUFFIXES = frozenset({".txt", ".md"})
IMAGE_SUFFIXES = frozenset(".jpg .jpeg .png .gif .webp .bmp".split())
ZIP_SUFFIXES = frozenset({".zip"})


def _suffix(filename: str) -> str:
    return PurePath(filename or "").suffix.lower()


def preview_kind(filename: str) -> str:
    """'text' | 'code' | 'image' | 'zip' | 'other' (저장된 본문이 없을 때 무엇을 할지). text·code는 받아서 글로 보인다."""
    suffix = _suffix(filename)
    if suffix in TEXT_SUFFIXES:
        return "text"
    if suffix in CODE_SUFFIXES:
        return "code"
    if suffix in IMAGE_SUFFIXES:
        return "image"
    if suffix in ZIP_SUFFIXES:
        return "zip"
    return "other"


class AttachmentGone(LmsError):
    """eClass 과제 목록에 그 첨부가 더 없음(교수가 과제를 지웠거나 다시 제출함)."""


def find_attachment(adapter: LmsAdapter, course_external_id: str, attachment_id: str) -> LmsAttachment:
    """그 과목 과제 목록을 다시 받아 같은 첨부를 찾는다(새 서명 주소가 붙어 있음)."""
    for assignment in adapter.list_assignments(course_external_id):
        if assignment.submission is None:
            continue
        for att in assignment.submission.attachments:
            if str(att.external_id).strip() == attachment_id and att.download_url:
                return att
    raise AttachmentGone("eClass에서 이 제출 파일을 찾지 못했습니다(과제가 지워졌거나 다시 제출됨)")


def decode_text(data: bytes) -> tuple[str, bool]:
    """(글, 잘렸는지). UTF-8(BOM 포함) → CP949(한글 윈도우) 순서로 풀고, 안 되면 깨진 글자를 바꿔 넣는다."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):  # 메모장 '유니코드'(UTF-16) 저장
        text = data.decode("utf-16", errors="replace")
    else:
        for encoding in ("utf-8-sig", "cp949"):
            try:
                text = data.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        else:
            text = data.decode("utf-8", errors="replace")
    text = text.replace("\r\n", "\n").replace("\x00", "")
    if len(text) > MAX_PREVIEW_CHARS:
        return text[:MAX_PREVIEW_CHARS], True
    return text, False


@dataclass
class ZipEntry:
    name: str
    size: int
    is_dir: bool


@dataclass
class ZipListing:
    entries: list[ZipEntry] = field(default_factory=list)
    total: int = 0
    error: str | None = None


def _zip_name(info: zipfile.ZipInfo) -> str:
    # 한글 윈도우에서 만든 zip은 이름이 CP949인데 UTF-8 표시(0x800)가 없어 cp437로 풀린다
    if info.flag_bits & 0x800:
        return info.filename
    try:
        return info.filename.encode("cp437").decode("cp949")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return info.filename


def list_zip(data: bytes) -> ZipListing:
    """압축을 풀지 않고 파일 목록만(이름·크기). 깨진 파일이면 error."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            infos = zf.infolist()
    except (zipfile.BadZipFile, OSError, ValueError) as exc:
        return ZipListing(error=type(exc).__name__)
    entries = [ZipEntry(_zip_name(i), i.file_size, i.is_dir()) for i in infos[:MAX_ZIP_ENTRIES]]
    return ZipListing(entries=entries, total=len(infos))
