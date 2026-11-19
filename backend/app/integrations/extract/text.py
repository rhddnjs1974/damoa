"""업로드 파일에서 본문 글자를 뽑는다.

- PDF: pypdf(BSD-3-Clause, 외부 라이브러리). 글자 층이 없는 스캔·손글씨 PDF는 빈 글자가 나온다(OCR은 하지 않음).
- PPTX·DOCX·HWPX: zip 안의 XML에서 글자 태그만 읽는다(자체 구현, 표준 라이브러리만).
- TXT·MD·CSV 등 글자 파일: UTF-8(실패하면 CP949)로 읽는다.
- HWP(5.0 바이너리): OLE 복합 파일을 직접 읽어 BodyText 구역의 문단 글자만(hwp.py, 자체 구현, 표준 라이브러리만).
  암호·배포용 문서와 HWP 3.x 이전 형식은 method="none".
- 그 밖(이미지, 압축 파일 등): method="none". 분류는 파일 이름과 날짜만으로 한다.

실패해도 예외를 던지지 않고 error에 예외 종류만 적는다(업로드 자체는 성공해야 하므로).
"""

from __future__ import annotations

import io
import re
import zipfile
from dataclasses import dataclass
from pathlib import PurePath
from xml.etree import ElementTree

from app.integrations.extract.hwp import hwp_text

MAX_CHARS = 200_000  # 저장·비교하는 본문 상한(문서당 10만 자 이하라는 9절 계산의 두 배)
MAX_PDF_PAGES = 60
MAX_XML_BYTES = 30_000_000  # zip 안 XML 합계 상한(압축 폭탄 방지)

_TEXT_SUFFIXES = {".txt", ".md", ".csv", ".tsv", ".json", ".py", ".java", ".c", ".cpp", ".h", ".js", ".ts", ".html", ".tex"}
_ZIP_PARTS = {
    ".pptx": ("pptx", re.compile(r"^ppt/(slides/slide\d+|notesSlides/notesSlide\d+)\.xml$")),
    ".docx": ("docx", re.compile(r"^word/(document|footnotes|endnotes)\.xml$")),
    ".hwpx": ("hwpx", re.compile(r"^Contents/section\d+\.xml$")),
}
# 각 형식에서 글자를 담는 태그의 로컬 이름(네임스페이스 제외)
_TEXT_TAGS = {"pptx": {"t"}, "docx": {"t"}, "hwpx": {"t"}}
# 문단 경계로 볼 태그(줄바꿈을 넣는다)
_BREAK_TAGS = {"p", "br", "tab"}
# 글자 태그 안에 들어가는 구분 요소(HWPX hp:t 안의 hp:tab, hp:lineBreak 등)
_INLINE_BREAKS = {"tab", "lineBreak", "br", "fwSpace", "nbSpace"}


@dataclass(frozen=True)
class ExtractedText:
    method: str  # pdf, pptx, docx, hwpx, hwp, text, none
    text: str
    truncated: bool = False
    error: str | None = None

    @property
    def char_count(self) -> int:
        return len(self.text)


def extract_text(filename: str, data: bytes) -> ExtractedText:
    suffix = PurePath(filename).suffix.lower()
    try:
        if suffix == ".pdf" or data[:5] == b"%PDF-":
            return _finish("pdf", _pdf_text(data))
        if suffix == ".hwp":
            text, cut = hwp_text(data, MAX_CHARS)
            return _finish("hwp", text, cut)
        if suffix in _ZIP_PARTS:
            method, pattern = _ZIP_PARTS[suffix]
            return _finish(method, _zip_xml_text(data, pattern, _TEXT_TAGS[method]))
        if suffix in _TEXT_SUFFIXES:
            return _finish("text", _decode(data))
    except Exception as exc:  # 손상된 파일 등. 메시지에 파일 내용이 섞일 수 있어 종류만 남긴다
        return ExtractedText(method="none", text="", error=type(exc).__name__)
    return ExtractedText(method="none", text="")


def _finish(method: str, text: str, cut: bool = False) -> ExtractedText:
    # NUL(U+0000)은 지운다. PostgreSQL text 열이 받지 않는다(UTF-16 글자 파일, ToUnicode 없는 PDF 글꼴에서 나옴)
    text = text.replace("\x00", "")
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text).strip()
    truncated = cut or len(text) > MAX_CHARS  # cut: 크기 상한 때문에 덜 읽었다(HWP)
    return ExtractedText(method=method, text=text[:MAX_CHARS], truncated=truncated)


def _pdf_text(data: bytes) -> str:
    from pypdf import PdfReader  # 무거운 import를 PDF일 때만

    reader = PdfReader(io.BytesIO(data))
    parts: list[str] = []
    total = 0
    for page in reader.pages[:MAX_PDF_PAGES]:
        chunk = page.extract_text() or ""
        parts.append(chunk)
        total += len(chunk)
        if total > MAX_CHARS:
            break
    return "\n".join(parts)


def _zip_xml_text(data: bytes, pattern: re.Pattern[str], text_tags: set[str]) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        names = sorted((n for n in archive.namelist() if pattern.match(n)), key=_natural_key)
        budget = MAX_XML_BYTES
        parts: list[str] = []
        for name in names:
            info = archive.getinfo(name)
            if info.file_size > budget:
                break
            budget -= info.file_size
            parts.append(_xml_text(archive.read(name), text_tags))
    return "\n".join(parts)


def _xml_text(xml: bytes, text_tags: set[str]) -> str:
    out: list[str] = []
    for element in ElementTree.fromstring(xml).iter():
        local = element.tag.rsplit("}", 1)[-1]
        if local in text_tags:
            # 글자 태그 안에 탭·줄바꿈 같은 자식이 끼어 있으면(HWPX) 그 뒤 글자는 자식의 tail에 있다
            out.append(element.text or "")
            for child in element:
                out.append(" " if child.tag.rsplit("}", 1)[-1] in _INLINE_BREAKS else "")
                out.append(child.tail or "")
        elif local in _BREAK_TAGS:
            out.append("\n")
    return "".join(out)


def _natural_key(name: str) -> list[object]:
    """slide2.xml이 slide10.xml보다 앞에 오도록."""
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", name)]


def _decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "cp949"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")
