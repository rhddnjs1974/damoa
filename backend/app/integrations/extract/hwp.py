"""구형 한글(HWP 5.0 바이너리) 본문 읽기. 표준 라이브러리만 쓰는 자체 구현(olefile·pyhwp 등 외부 라이브러리 없음).

HWP 5.0 파일은 OLE 복합 파일(CFB)이다. 그 안에서 두 가지만 읽는다.
- FileHeader 스트림: 압축·암호·배포용 여부(속성 비트)
- BodyText 저장소의 Section0, Section1, ... 스트림: 압축이면 원시 deflate(zlib wbits=-15)로 풀고,
  레코드 중 문단 글자(HWPTAG_PARA_TEXT = 67)만 UTF-16LE로 읽는다. 표·각주·머리말 안 문단도 같은 스트림에 있다.

암호를 건 문서와 배포용 문서(본문이 ViewText에 암호화돼 있음)는 읽지 않는다(예외로 알리면 extract_text가 method none으로 둔다).
이상한 파일에 멈추지 않게 파일 크기, 디렉터리 항목 수, 구역 수, 압축 해제 크기, 섹터 사슬 길이,
구역 원시 읽기 합계, FAT·미니 FAT 크기에 상한을 둔다. FAT·미니 FAT는 파이썬 int 리스트 대신 array('I')에 담는다.
"""

from __future__ import annotations

import re
import struct
import sys
import zlib
from array import array
from collections.abc import Callable, Sequence

CFB_SIGNATURE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
HWP_SIGNATURE = b"HWP Document File"

MAX_HWP_BYTES = 64 * 1024 * 1024  # 이보다 큰 파일은 읽지 않는다(업로드 상한보다 넉넉)
MAX_DIR_ENTRIES = 10_000  # 디렉터리 항목(저장소·스트림) 수 상한
MAX_SECTIONS = 512  # 읽는 구역(Section) 수 상한
MAX_INFLATE_BYTES = 30_000_000  # 한 파일에서 풀어 읽는 구역 합계 상한(text.py MAX_XML_BYTES와 같은 크기)
# 한 파일에서 훑는 레코드 수 상한. 크기 0인 레코드로 채운 파일이 수 초씩 붙잡지 않게
# (합성 압축 폭탄 실측: 상한 없이 5.6초). 보통 문서는 문단 하나에 레코드 서너 개라 넉넉하다
MAX_RECORDS = 500_000
_U32 = struct.Struct("<I")
_U32_CODE = "I" if array("I").itemsize == 4 else "L"  # 4바이트 부호 없는 정수 배열 형식

# CFB 섹터 번호의 특수 값
_ENDOFCHAIN = 0xFFFFFFFE
_FREESECT = 0xFFFFFFFF
_MAXREGSECT = 0xFFFFFFFA
_NOSTREAM = 0xFFFFFFFF

# FileHeader 속성 비트(HWP 5.0 규격 '파일 인식 정보')
_FLAG_COMPRESSED = 1 << 0
_FLAG_PASSWORD = 1 << 1
_FLAG_DISTRIBUTION = 1 << 2
_FLAG_DRM = 1 << 4
_FLAG_CERT_ENCRYPTED = 1 << 8
_FLAG_CERT_DRM = 1 << 10

HWPTAG_PARA_TEXT = 67  # HWPTAG_BEGIN(0x10) + 51

# 문단 글자 안의 제어 문자(0~31). 규격 표 '제어 문자'의 형식별로 차지하는 길이가 다르다.
# 문자 제어(char): 한 글자. 인라인·확장 제어(inline, extended): 제어 문자 + 정보 6글자 + 같은 제어 문자 = 8글자
_CTRL_EIGHT = frozenset({1, 2, 3, 4, 5, 6, 7, 8, 9, 11, 12, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23})
_CTRL_NEWLINE = frozenset({10, 13})  # 줄 나눔, 문단 나눔
_CTRL_SPACE = frozenset({9, 30, 31})  # 탭(인라인), 묶음 빈칸, 고정폭 빈칸


class CfbError(ValueError):
    """OLE 복합 파일 구조가 아니거나 깨졌다(HWP 3.x 같은 옛 형식도 여기)."""


class HwpError(ValueError):
    """HWP 5.0 구조(FileHeader, BodyText)가 없거나 깨졌다."""


class HwpEncrypted(ValueError):
    """암호·보안(DRM) 문서라 본문을 읽지 않는다."""


class HwpDistribution(ValueError):
    """배포용 문서라 본문을 읽지 않는다(본문이 암호화된 ViewText에 있음)."""


def _u16(buf: bytes, offset: int) -> int:
    return int.from_bytes(buf[offset : offset + 2], "little")


def _u32(buf: bytes, offset: int) -> int:
    return int.from_bytes(buf[offset : offset + 4], "little")


class _Entry:
    __slots__ = ("name", "kind", "left", "right", "child", "start", "size")

    def __init__(self, name: str, kind: int, left: int, right: int, child: int, start: int, size: int) -> None:
        self.name = name
        self.kind = kind  # 1 저장소, 2 스트림, 5 루트
        self.left = left
        self.right = right
        self.child = child
        self.start = start
        self.size = size


class Cfb:
    """OLE 복합 파일(CFB) 최소 읽기: 헤더, DIFAT, FAT, 미니 FAT, 디렉터리, 스트림."""

    def __init__(self, data: bytes) -> None:
        if len(data) < 512 or data[:8] != CFB_SIGNATURE:
            raise CfbError("signature")
        major = _u16(data, 26)
        shift = _u16(data, 30)
        mini_shift = _u16(data, 32)
        if major not in (3, 4) or shift not in (9, 12) or mini_shift != 6:
            raise CfbError("header")
        self.data = data
        self.sector_size = 1 << shift
        self.mini_size = 1 << mini_shift
        self.cutoff = _u32(data, 56)
        # 마지막 섹터가 덜 채워진 파일도 있어 올림으로 센다
        self.sector_count = max(0, (len(data) - self.sector_size + self.sector_size - 1) // self.sector_size)
        self.major = major

        self.fat = self._read_fat(_u32(data, 44), _u32(data, 68))
        dir_bytes = self._chain_bytes(_u32(data, 48), self.fat, self.sector_size, self._sector, MAX_DIR_ENTRIES * 128)
        self.entries = self._read_entries(dir_bytes)
        if not self.entries or self.entries[0].kind != 5:
            raise CfbError("root")
        root = self.entries[0]
        # 미니 FAT는 미니 스트림(루트 크기)의 64바이트 칸 수만큼만 쓸모가 있다. 그 뒤는 읽지 않는다(파일 전체를 미니 FAT
        # 사슬로 만든 파일이 메모리를 키우지 않게). 정상 파일은 미니 FAT가 이보다 짧아 그대로 다 읽는다
        minifat_limit = max(self.sector_size, -(-min(root.size, len(data)) // self.mini_size) * 4)
        minifat_bytes = self._chain_bytes(_u32(data, 60), self.fat, self.sector_size, self._sector, minifat_limit)
        self.minifat = _u32_array(minifat_bytes)
        self.ministream = b""
        if root.start != _ENDOFCHAIN and root.size > 0:
            self.ministream = self._chain_bytes(root.start, self.fat, self.sector_size, self._sector, root.size)[: root.size]

    def _sector(self, index: int) -> bytes:
        if index >= self.sector_count:
            raise CfbError("sector")
        offset = (index + 1) * self.sector_size
        chunk = self.data[offset : offset + self.sector_size]
        return chunk.ljust(self.sector_size, b"\x00")

    def _read_fat(self, fat_count: int, difat_start: int) -> array[int]:
        if fat_count > self.sector_count:
            raise CfbError("fat count")
        # 정상 파일의 FAT는 파일 안 섹터 수만큼의 칸이면 된다(FAT 섹터 하나에 sector_size/4칸). 헤더가 이보다 크게 적어도
        # 그 뒤 FAT 섹터는 파일 밖 섹터만 설명하므로 읽지 않는다. DIFAT가 같은 섹터를 수만 번 가리키게 만든 파일이
        # FAT를 파일 크기의 몇 배로 부풀리지 못하게 한다(합성 51MB 파일 tracemalloc 실측: 최대 615MB에서 0.9MB로)
        fat_count = min(fat_count, -(-self.sector_count * 4 // self.sector_size) + 1)
        fat_sectors = [s for s in _u32_list(self.data[76:512]) if s <= _MAXREGSECT]
        per = self.sector_size // 4 - 1
        seen: set[int] = set()
        sector = difat_start
        while sector <= _MAXREGSECT and len(fat_sectors) < fat_count:
            if sector in seen:
                raise CfbError("difat loop")  # 고리. 고리가 없으면 섹터 수만큼만 돈다(_sector가 범위를 막음)
            seen.add(sector)
            values = _u32_list(self._sector(sector))
            fat_sectors.extend(s for s in values[:per] if s <= _MAXREGSECT)
            sector = values[per]
        fat_sectors = fat_sectors[:fat_count]
        if not fat_sectors:
            raise CfbError("no fat")
        return _u32_array(b"".join(self._sector(s) for s in fat_sectors))

    @staticmethod
    def _chain_bytes(start: int, table: Sequence[int], size: int, read: Callable[[int], bytes], limit: int | None) -> bytes:
        """start에서 table(FAT 또는 미니 FAT)을 따라 이어 읽는다. 고리·범위 밖 번호는 깨진 파일로 본다."""
        parts: list[bytes] = []
        total = 0
        seen: set[int] = set()
        sector = start
        while sector != _ENDOFCHAIN:
            if sector == _FREESECT and not parts:
                break  # 비어 있는 사슬(미니 FAT가 없는 파일 등)
            if sector > _MAXREGSECT or sector >= len(table) or sector in seen:
                raise CfbError("chain")
            seen.add(sector)
            parts.append(read(sector))
            total += size
            if limit is not None and total >= limit:
                break
            sector = table[sector]
        return b"".join(parts)

    def _mini_sector(self, index: int) -> bytes:
        offset = index * self.mini_size
        if offset + self.mini_size > len(self.ministream):
            raise CfbError("mini sector")
        return self.ministream[offset : offset + self.mini_size]

    def _read_entries(self, raw: bytes) -> list[_Entry]:
        entries: list[_Entry] = []
        for offset in range(0, min(len(raw), MAX_DIR_ENTRIES * 128) - 127, 128):
            kind = raw[offset + 66]
            name_len = min(_u16(raw, offset + 64), 64)
            name = raw[offset : offset + max(name_len - 2, 0)].decode("utf-16-le", errors="ignore")
            size = int.from_bytes(raw[offset + 120 : offset + 128], "little")
            if self.major == 3:
                size &= 0xFFFFFFFF  # 버전 3은 위 4바이트가 쓰레기일 수 있다(규격)
            entries.append(
                _Entry(name, kind, _u32(raw, offset + 68), _u32(raw, offset + 72), _u32(raw, offset + 76),
                       _u32(raw, offset + 116), size)
            )
        return entries

    def children(self, index: int) -> dict[str, int]:
        """저장소 index 바로 아래 항목의 이름(대문자) → 항목 번호. 형제 나무를 고리 없이 훑는다."""
        out: dict[str, int] = {}
        stack = [self.entries[index].child]
        seen: set[int] = set()
        while stack:
            i = stack.pop()
            if i == _NOSTREAM or i >= len(self.entries) or i in seen:
                continue
            seen.add(i)
            entry = self.entries[i]
            if entry.kind in (1, 2):
                out.setdefault(entry.name.upper(), i)
            stack.append(entry.left)
            stack.append(entry.right)
        return out

    def stream(self, index: int, limit: int | None = None) -> bytes:
        entry = self.entries[index]
        if entry.kind != 2:
            raise CfbError("not a stream")
        size = entry.size if limit is None else min(entry.size, limit)
        if size == 0:
            return b""
        if entry.size < self.cutoff:
            raw = self._chain_bytes(entry.start, self.minifat, self.mini_size, self._mini_sector, size)
        else:
            if entry.size > len(self.data):
                raise CfbError("stream size")
            raw = self._chain_bytes(entry.start, self.fat, self.sector_size, self._sector, size)
        if len(raw) < size:
            raise CfbError("short stream")
        return raw[:size]


def _u32_list(raw: bytes) -> list[int]:
    count = len(raw) // 4
    return list(struct.unpack_from(f"<{count}I", raw)) if count else []


def _u32_array(raw: bytes) -> array[int]:
    """리틀 엔디언 u32 열을 array로. 칸마다 파이썬 int 객체를 만들지 않아 큰 FAT도 원시 크기만큼만 쓴다."""
    out = array(_U32_CODE)
    out.frombytes(memoryview(raw)[: len(raw) // 4 * 4])
    if sys.byteorder == "big":
        out.byteswap()
    return out


def _section_number(name: str) -> int:
    return int(name[7:])


def hwp_text(data: bytes, budget: int) -> tuple[str, bool]:
    """HWP 5.0 파일의 본문 글자와 '상한 때문에 덜 읽었는지'. budget자를 넘기면 멈춘다."""
    if len(data) > MAX_HWP_BYTES:
        raise HwpError("too large")
    cfb = Cfb(data)
    top = cfb.children(0)
    if "FILEHEADER" not in top:
        raise HwpError("no FileHeader")
    header = cfb.stream(top["FILEHEADER"], 256)
    if len(header) < 40 or not header.startswith(HWP_SIGNATURE):
        raise HwpError("signature")
    flags = _u32(header, 36)
    if flags & (_FLAG_PASSWORD | _FLAG_DRM | _FLAG_CERT_ENCRYPTED | _FLAG_CERT_DRM):
        raise HwpEncrypted()
    if flags & _FLAG_DISTRIBUTION:
        raise HwpDistribution()
    compressed = bool(flags & _FLAG_COMPRESSED)
    if "BODYTEXT" not in top or cfb.entries[top["BODYTEXT"]].kind != 1:
        raise HwpError("no BodyText")
    sections = sorted(
        ((name, i) for name, i in cfb.children(top["BODYTEXT"]).items() if re.fullmatch(r"SECTION\d{1,6}", name)),
        key=lambda item: _section_number(item[0]),
    )
    out: list[str] = []
    chars = 0
    left = MAX_INFLATE_BYTES
    records_left = MAX_RECORDS
    # 구역 원시 읽기 합계 상한. 정상 파일은 구역마다 다른 섹터에 있어 합이 파일 크기를 넘지 못한다.
    # 구역 여러 개가 같은 큰 스트림을 가리키면 풀린 글자가 0이어도 읽기만으로 수십 초가 걸리던 것을 막는다
    raw_left = len(data)
    read_starts: set[tuple[bool, int]] = set()
    cut = len(sections) > MAX_SECTIONS
    for _, index in sections[:MAX_SECTIONS]:
        if chars >= budget or left <= 0 or records_left <= 0 or raw_left <= 0:
            cut = True
            break
        entry = cfb.entries[index]
        start = (entry.size < cfb.cutoff, entry.start)  # 미니 스트림과 일반 섹터는 번호 공간이 따로다
        if entry.size > 0 and start in read_starts:
            continue  # 이미 읽은 시작 섹터를 다시 가리키는 구역(정상 파일에는 없다)
        read_starts.add(start)
        limit = raw_left if compressed else min(left, raw_left)
        raw = cfb.stream(index, limit)
        raw_left -= len(raw)
        if entry.size > limit:
            cut = True  # 원시 읽기 상한까지만 읽었다
        if compressed:
            inflater = zlib.decompressobj(-15)
            body = inflater.decompress(raw, left)
            if inflater.unconsumed_tail:
                cut = True  # 상한까지만 풀었다(남은 레코드는 버림)
        else:
            body = raw
        left -= len(body)
        text, used = section_text(body, budget - chars, records_left)
        records_left -= used
        out.append(text)
        chars += len(text)
    return "\n".join(out), cut or chars >= budget or records_left <= 0


def section_text(body: bytes, budget: int, max_records: int = MAX_RECORDS) -> tuple[str, int]:
    """구역 스트림(풀린 레코드 열)에서 문단 글자와 훑은 레코드 수.
    레코드 머리: 태그 10비트, 수준 10비트, 크기 12비트(0xFFF면 다음 4바이트)."""
    out: list[str] = []
    chars = 0
    pos = 0
    end = len(body)
    records = 0
    read_u32 = _U32.unpack_from
    while pos + 4 <= end and chars < budget and records < max_records:
        records += 1
        (head,) = read_u32(body, pos)
        pos += 4
        tag = head & 0x3FF
        size = head >> 20
        if size == 0xFFF:
            if pos + 4 > end:
                break
            (size,) = read_u32(body, pos)
            pos += 4
        if pos + size > end:
            break  # 잘린 레코드(상한까지만 풀었거나 깨진 파일)
        if tag == HWPTAG_PARA_TEXT:
            text = para_text(body[pos : pos + size])
            out.append(text)
            chars += len(text)
        pos += size
    return "".join(out), records


def para_text(raw: bytes) -> str:
    """문단 글자 레코드(UTF-16LE). 제어 문자는 규격의 길이만큼 건너뛰고 줄바꿈·빈칸만 남긴다."""
    count = len(raw) // 2
    units = struct.unpack_from(f"<{count}H", raw) if count else ()
    out: list[str] = []
    start = 0
    i = 0
    while i < count:
        code = units[i]
        if code >= 32:
            i += 1
            continue
        if i > start:
            out.append(raw[start * 2 : i * 2].decode("utf-16-le", errors="ignore"))
        if code in _CTRL_NEWLINE:
            out.append("\n")
        elif code in _CTRL_SPACE:
            out.append(" ")
        i += 8 if code in _CTRL_EIGHT else 1
        start = i
    if start < count:
        out.append(raw[start * 2 : count * 2].decode("utf-16-le", errors="ignore"))
    text = "".join(out)
    return text if text.endswith("\n") else text + "\n"
