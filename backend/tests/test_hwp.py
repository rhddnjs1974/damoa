"""구형 한글(HWP 5.0 바이너리) 본문 읽기(app/integrations/extract/hwp.py). 실제 HWP 파일 없이, 시험 안에서 CFB를 합성한다."""

from __future__ import annotations

import dataclasses
import struct
import time
import tracemalloc
import zlib
from typing import Any

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.domain.models import File, FileText, LmsConnection, User
from app.domain.services.lms_sync import sync, wants_text
from app.integrations.extract import extract_text
from app.integrations.extract import hwp as hwp_module
from app.integrations.lms.base import LmsAttachment
from tests.test_api_files import api, courses, ms, upload  # noqa: F401  (픽스처 재사용)
from tests.test_lms_sync import TextAdapter, make_dataset, owner  # noqa: F401  (픽스처 재사용)

# ---------------------------------------------------------------------------
# 합성 도구: CFB(OLE 복합 파일) 작성기와 HWP 레코드
# ---------------------------------------------------------------------------

SS = 512  # 섹터 크기(버전 3)
END = 0xFFFFFFFE
FREE = 0xFFFFFFFF
NOSTREAM = 0xFFFFFFFF
Tree = dict[str, "bytes | Tree"]


def make_cfb(tree: Tree) -> bytes:
    """tree(이름 → 바이트 또는 하위 저장소)를 버전 3 CFB로 쓴다. 4096바이트 미만 스트림은 미니 스트림에 둔다.
    형제는 오른쪽으로만 잇는다(읽는 쪽은 균형 나무를 가정하지 않으므로 충분)."""
    entries: list[dict[str, Any]] = [{"name": "Root Entry", "type": 5, "left": NOSTREAM, "right": NOSTREAM,
                                      "child": NOSTREAM, "start": END, "size": 0}]
    big: list[tuple[int, bytes]] = []  # (항목 번호, 데이터): 일반 섹터에 둘 스트림
    mini = bytearray()
    minifat: list[int] = []

    def add(name: str, value: bytes | Tree) -> int:
        index = len(entries)
        entry: dict[str, Any] = {"name": name, "left": NOSTREAM, "right": NOSTREAM, "child": NOSTREAM, "start": END, "size": 0}
        entries.append(entry)
        if isinstance(value, dict):
            entry["type"] = 1
            entry["child"] = link(value)
        else:
            entry["type"] = 2
            entry["size"] = len(value)
            if 0 < len(value) < 4096:
                first = len(mini) // 64
                count = (len(value) + 63) // 64
                minifat.extend(list(range(first + 1, first + count)) + [END])
                mini.extend(value.ljust(count * 64, b"\x00"))
                entry["start"] = first
            elif value:
                big.append((index, value))
        return index

    def link(children: Tree) -> int:
        indices = [add(name, value) for name, value in children.items()]
        for a, b in zip(indices, indices[1:], strict=False):
            entries[a]["right"] = b
        return indices[0] if indices else NOSTREAM

    entries[0]["child"] = link(tree)
    entries[0]["size"] = len(mini)
    while len(entries) % 4:
        entries.append({"name": "", "type": 0, "left": NOSTREAM, "right": NOSTREAM, "child": NOSTREAM, "start": 0, "size": 0})

    def dir_bytes() -> bytes:
        out = bytearray()
        for e in entries:
            name = (e["name"] + "\x00").encode("utf-16-le") if e["name"] else b""
            out += name.ljust(64, b"\x00")
            out += struct.pack("<HBB3I", len(name), e["type"], 1, e["left"], e["right"], e["child"])
            out += b"\x00" * 16 + b"\x00" * 4 + b"\x00" * 16
            out += struct.pack("<IQ", e["start"], e["size"])
        return bytes(out)

    # 일반 섹터에 둘 덩어리: 디렉터리, 미니 FAT, 미니 스트림, 큰 스트림들
    minifat_raw = struct.pack(f"<{len(minifat)}I", *minifat).ljust(((len(minifat) * 4 + SS - 1) // SS) * SS, b"\xff")
    blobs: list[tuple[str, bytes]] = [("dir", dir_bytes()), ("minifat", minifat_raw), ("mini", bytes(mini))]
    blobs += [(f"big{i}", data) for i, data in big]
    sizes = [(len(b) + SS - 1) // SS for _, b in blobs]
    data_sectors = sum(sizes)
    fat_count = 1
    while fat_count * (SS // 4) < fat_count + data_sectors:
        fat_count += 1
    assert fat_count <= 109
    fat = [0xFFFFFFFD] * fat_count
    starts: dict[str, int] = {}
    body = bytearray()
    for (name, blob), count in zip(blobs, sizes, strict=True):
        if count == 0:
            starts[name] = END
            continue
        starts[name] = len(fat)
        fat.extend(list(range(len(fat) + 1, len(fat) + count)) + [END])
        body += blob.ljust(count * SS, b"\x00")
    fat += [FREE] * (fat_count * (SS // 4) - len(fat))
    entries[0]["start"] = starts["mini"]
    for i, _ in big:
        entries[i]["start"] = starts[f"big{i}"]
    # 시작 섹터를 정했으니 디렉터리를 다시 쓴다(크기는 같다)
    body[: len(dir_bytes())] = dir_bytes()

    header = bytearray(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 16)
    header += struct.pack("<HHHHH", 0x3E, 3, 0xFFFE, 9, 6) + b"\x00" * 6
    header += struct.pack("<IIIIIIIII", 0, fat_count, starts["dir"], 0, 4096,
                          starts["minifat"], len(minifat_raw) // SS, END, 0)
    header += struct.pack(f"<{fat_count}I", *range(fat_count)) + b"\xff" * (436 - 4 * fat_count)
    assert len(header) == 512
    return bytes(header) + struct.pack(f"<{len(fat)}I", *fat) + bytes(body)


def record(tag: int, payload: bytes, level: int = 0) -> bytes:
    if len(payload) >= 0xFFF:
        return struct.pack("<II", tag | (level << 10) | (0xFFF << 20), len(payload)) + payload
    return struct.pack("<I", tag | (level << 10) | (len(payload) << 20)) + payload


def u(text: str) -> bytes:
    return text.encode("utf-16-le")


def ctrl(code: int, info: bytes = b"dces") -> bytes:
    """인라인·확장 제어 문자(8글자): 제어 문자, 정보 12바이트, 같은 제어 문자. 정보가 글자로 새면 시험이 잡는다."""
    return struct.pack("<H", code) + info.ljust(12, b"Z") + struct.pack("<H", code)


def para(*parts: bytes, level: int = 0) -> bytes:
    """문단 머리(66)와 문단 글자(67). 문단 끝은 13."""
    return record(66, b"\x00" * 22, level) + record(67, b"".join(parts) + u("\r"), level + 1)


def make_hwp(sections: list[bytes], *, compressed: bool = True, flags: int = 0, names: list[str] | None = None) -> bytes:
    header = b"HWP Document File".ljust(32, b"\x00") + struct.pack("<II", 0x05000300, flags | int(compressed))
    header = header.ljust(256, b"\x00")
    body: Tree = {}
    for i, section in enumerate(sections):
        raw = section
        if compressed:
            packer = zlib.compressobj(9, zlib.DEFLATED, -15)
            raw = packer.compress(section) + packer.flush()
        body[(names or [f"Section{n}" for n in range(len(sections))])[i]] = raw
    return make_cfb({
        "FileHeader": header,
        "DocInfo": b"\x00" * 40,
        "BodyText": body,
        "PrvText": u("미리보기 글자"),
    })


# ---------------------------------------------------------------------------
# 본문 읽기
# ---------------------------------------------------------------------------


def test_compressed_sections_in_number_order_with_controls() -> None:
    first = para(u("술어 논리"), ctrl(9, b"tab "), u("정리")) + para(u("표 앞"), ctrl(11, b" lbt"), u("표 뒤"))
    table_cell = para(u("셀 글자"), level=2)  # 표 안 문단은 같은 스트림에 수준만 깊게 들어 있다
    names = ["Section0", "Section10", "Section2"]
    sections = [first + table_cell, para(u("열째 구역")), para(u("둘째"), u("\n"), u("줄"))]
    out = extract_text("과제.hwp", make_hwp(sections, names=names))
    assert out.method == "hwp" and out.error is None and out.truncated is False
    assert out.text == "술어 논리 정리\n표 앞표 뒤\n셀 글자\n둘째\n줄\n열째 구역"
    assert "dces" not in out.text and "Z" not in out.text and "미리보기" not in out.text


def test_uncompressed_big_section_uses_regular_sectors_and_long_records() -> None:
    long = "고유값과 고유벡터 " * 400  # 문단 하나가 0xFFF바이트를 넘어 긴 크기 머리를 쓴다
    section = para(u(long)) + b"".join(para(u(f"{i}번째 문단")) for i in range(300))
    assert len(section) > 4096  # 미니 스트림이 아니라 일반 섹터(FAT 사슬)로 간다
    out = extract_text("보고서.HWP", make_hwp([section], compressed=False))
    assert out.method == "hwp"
    assert out.text.startswith("고유값과 고유벡터 고유값과")
    assert out.text.endswith("299번째 문단")


def test_char_controls_and_surrogate_pairs() -> None:
    # 0(쓸 수 없음)·24(하이픈)는 지우고, 30·31(묶음·고정폭 빈칸)은 띄어쓰기, 4개 바이트 글자(서로게이트 쌍)는 그대로
    raw = u("가") + struct.pack("<H", 0) + u("나") + struct.pack("<H", 30) + u("다") + struct.pack("<H", 24) + u("𝑥=1")
    out = extract_text("a.hwp", make_hwp([para(raw, ctrl(3, b"dlf%"), u("필드"), ctrl(4, b"dlf%"))]))
    assert out.text == "가나 다𝑥=1필드"


@pytest.mark.parametrize(("flag", "error"), [(2, "HwpEncrypted"), (16, "HwpEncrypted"), (4, "HwpDistribution")])
def test_password_drm_and_distribution_documents_are_not_read(flag: int, error: str) -> None:
    out = extract_text("비밀.hwp", make_hwp([para(u("숨은 본문"))], flags=flag))
    assert (out.method, out.text, out.error) == ("none", "", error)


def test_broken_files_do_not_raise() -> None:
    good = make_hwp([para(u("본문"))])
    # FAT 고리: 디렉터리 첫 섹터(1번)가 자기 자신을 가리킨다
    looped = bytearray(good)
    looped[512 + 4 * 1 : 512 + 4 * 2] = struct.pack("<I", 1)
    # FAT가 범위 밖 섹터를 가리킨다
    outside = bytearray(good)
    outside[512 + 4 * 1 : 512 + 4 * 2] = struct.pack("<I", 0x00FFFFFF)
    cases = {
        "looped": bytes(looped),
        "outside": bytes(outside),
        "hwp3": b"HWP Document File V3.00 \x1a\x01\x02\x03\x04\x05" + b"\x00" * 600,  # 옛 형식(CFB 아님)
        "cut": good[:700],
        "empty": b"",
    }
    for name, data in cases.items():
        out = extract_text(f"{name}.hwp", data)
        assert out.method == "none" and out.text == "", name
        assert out.error in {"CfbError", "HwpError"}, (name, out.error)


def test_not_hwp_inside_cfb() -> None:
    # 다른 OLE 파일(예: 옛 doc)에 .hwp 이름만 붙은 경우
    out = extract_text("가짜.hwp", make_cfb({"WordDocument": b"\x00" * 100}))
    assert (out.method, out.error) == ("none", "HwpError")


def test_inflate_limit_cuts_and_marks_truncated(monkeypatch: pytest.MonkeyPatch) -> None:
    sections = [b"".join(para(u(f"{s}구역 {i}번째 문단")) for i in range(200)) for s in range(3)]
    full = extract_text("a.hwp", make_hwp(sections))
    assert full.truncated is False and "2구역 199번째 문단" in full.text
    monkeypatch.setattr(hwp_module, "MAX_INFLATE_BYTES", len(sections[0]) + 100)
    cut = extract_text("a.hwp", make_hwp(sections))
    assert cut.method == "hwp" and cut.truncated is True
    assert "0구역 199번째 문단" in cut.text and "2구역" not in cut.text


def test_record_count_limit_stops_empty_record_floods(monkeypatch: pytest.MonkeyPatch) -> None:
    # 크기 0인 레코드만 잔뜩 든 구역(압축하면 아주 작다) 뒤에 글자가 있어도, 상한에서 멈추고 덜 읽었다고 표시한다
    flood = b"\x00\x00\x00\x00" * 5000 + para(u("뒤 글자"))
    monkeypatch.setattr(hwp_module, "MAX_RECORDS", 1000)
    out = extract_text("a.hwp", make_hwp([para(u("앞 글자")), flood]))
    assert out.text == "앞 글자" and out.truncated is True


def test_section_count_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hwp_module, "MAX_SECTIONS", 2)
    out = extract_text("a.hwp", make_hwp([para(u(f"구역{i}")) for i in range(4)]))
    assert out.text == "구역0\n구역1" and out.truncated is True


# ---------------------------------------------------------------------------
# 일부러 만든 이상한 파일: 같은 스트림을 여러 구역이 가리킴, FAT·미니 FAT 부풀리기
# ---------------------------------------------------------------------------


def _dir_entry(name: str, kind: int, right: int, child: int, start: int, size: int) -> bytes:
    raw = (name + "\x00").encode("utf-16-le") if name else b""
    return (raw.ljust(64, b"\x00") + struct.pack("<HBB3I", len(raw), kind, 1, NOSTREAM, right, child)
            + b"\x00" * 36 + struct.pack("<IQ", start, size))


def _cfb_header(fat_count: int, dir_start: int, minifat_start: int, difat_start: int, difat: list[int]) -> bytes:
    header = bytearray(512)
    header[:8] = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
    struct.pack_into("<HHHHH", header, 24, 0x3E, 3, 0xFFFE, 9, 6)
    struct.pack_into("<II", header, 44, fat_count, dir_start)
    struct.pack_into("<III", header, 56, 4096, minifat_start, 0)
    struct.pack_into("<I", header, 68, difat_start)
    struct.pack_into("<109I", header, 76, *(difat + [FREE] * (109 - len(difat))))
    return bytes(header)


def shared_stream_hwp(data_sectors: int, stream: bytes, *, sections: int = 512, overlap: bool = False) -> bytes:
    """압축 HWP. 구역 sections개가 모두 data_sectors 섹터짜리 스트림 하나를 가리킨다.
    overlap이면 i번째 구역은 같은 사슬의 i번째 섹터에서 시작한다(시작 섹터는 다르지만 사슬이 겹침)."""
    dir_sectors = ((3 + sections) * 128 + SS - 1) // SS
    head_sectors = 8  # FileHeader 4096바이트(미니 스트림 기준 이상이라 일반 섹터)
    fat_count = 0
    while fat_count * (SS // 4) < fat_count + dir_sectors + head_sectors + data_sectors:
        fat_count += 1
    assert fat_count <= 109
    dir_start = fat_count
    head_start = dir_start + dir_sectors
    data_start = head_start + head_sectors
    fat = [0xFFFFFFFD] * fat_count
    for first, count in ((dir_start, dir_sectors), (head_start, head_sectors), (data_start, data_sectors)):
        fat += list(range(first + 1, first + count)) + [END]
    fat += [FREE] * (fat_count * (SS // 4) - len(fat))
    entries = [_dir_entry("Root Entry", 5, NOSTREAM, 1, END, 0), _dir_entry("FileHeader", 2, 2, NOSTREAM, head_start, 4096),
               _dir_entry("BodyText", 1, NOSTREAM, 3, 0, 0)]
    for i in range(sections):
        shift = i if overlap else 0
        right = 4 + i if i + 1 < sections else NOSTREAM
        entries.append(_dir_entry(f"Section{i}", 2, right, NOSTREAM, data_start + shift, (data_sectors - shift) * SS))
    header = (b"HWP Document File".ljust(32, b"\x00") + struct.pack("<II", 0x05000300, 1)).ljust(4096, b"\x00")
    assert len(stream) <= data_sectors * SS
    return (_cfb_header(fat_count, dir_start, END, END, list(range(fat_count))) + struct.pack(f"<{len(fat)}I", *fat)
            + b"".join(entries).ljust(dir_sectors * SS, b"\x00") + header + stream.ljust(data_sectors * SS, b"\x00"))


def _deflate(raw: bytes) -> bytes:
    packer = zlib.compressobj(9, zlib.DEFLATED, -15)
    return packer.compress(raw) + packer.flush()


def _timed(data: bytes) -> tuple[Any, float]:
    started = time.perf_counter()
    out = extract_text("a.hwp", data)
    return out, time.perf_counter() - started


def test_sections_sharing_one_big_stream_are_read_once() -> None:
    # 지적의 합성 파일: 구역 512개가 6MB 스트림 하나를 함께 가리키고, 스트림은 빈 마지막 deflate 블록(03 00)뿐이다.
    # 고치기 전에는 구역마다 6MB 사슬을 다시 읽어 13.9초 걸렸다(상한에 걸린 표시도 없었다)
    data = shared_stream_hwp(12_000, b"\x03\x00" * (12_000 * SS // 2))
    out, seconds = _timed(data)
    assert seconds < 1.0, seconds
    assert out.method == "hwp" and out.text == ""
    # 글자가 든 스트림이면 같은 글자를 512번 잇지 않고 한 번만 낸다
    out, seconds = _timed(shared_stream_hwp(12_000, _deflate(para(u("한 번만 나오는 본문")))))
    assert seconds < 1.0, seconds
    assert (out.method, out.text, out.truncated) == ("hwp", "한 번만 나오는 본문", False)


def test_overlapping_section_chains_stop_at_raw_read_limit() -> None:
    # 시작 섹터를 하나씩 밀어 '이미 읽은 시작'을 피해도, 원시로 읽은 합계가 파일 크기에 닿으면 멈추고 덜 읽었다고 표시한다
    data = shared_stream_hwp(12_000, b"\x03\x00" * (12_000 * SS // 2), overlap=True)
    out, seconds = _timed(data)
    assert seconds < 1.0, seconds
    assert out.method == "hwp" and out.truncated is True


def test_inflated_fat_count_does_not_blow_up_memory() -> None:
    # 지적의 합성 파일(51MB): 헤더의 FAT 섹터 수를 10만으로 적고 DIFAT 칸이 모두 같은 섹터 0을 가리킨다.
    # 고치기 전에는 1,280만 칸짜리 int 리스트를 만들어 tracemalloc 최대 615MB였다
    count = 100_000
    body = bytearray(count * SS)
    struct.pack_into("<128I", body, 0, *range(0x10000000, 0x10000000 + 128))  # 섹터 0: 범위 밖 번호뿐인 FAT
    difat_sectors = (count - 109 + 126) // 127
    for d in range(difat_sectors):  # 섹터 1부터 DIFAT 사슬. 칸은 모두 0(같은 FAT 섹터)
        struct.pack_into("<I", body, (1 + d) * SS + 508, 2 + d if d < difat_sectors - 1 else END)
    data = _cfb_header(count, 0, END, 1, [0] * 109) + bytes(body)
    tracemalloc.start()
    try:
        out = extract_text("a.hwp", data)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert (out.method, out.error) == ("none", "CfbError")
    assert peak < len(data) // 10, peak


def test_long_minifat_chain_is_read_only_as_far_as_the_mini_stream() -> None:
    # 미니 FAT 사슬이 파일 대부분(6.6MB)을 차지해도, 미니 스트림 크기(64바이트)에 필요한 만큼만 읽는다
    count = 13_000
    fat_count = (count + SS // 4 - 1) // (SS // 4)
    first = fat_count + 1  # FAT 섹터들, 디렉터리 1섹터, 그 뒤가 모두 미니 FAT 사슬
    fat = [0xFFFFFFFD] * fat_count + [END] + list(range(first + 1, count)) + [END]
    fat += [FREE] * (fat_count * (SS // 4) - len(fat))
    directory = _dir_entry("Root Entry", 5, NOSTREAM, NOSTREAM, END, 64).ljust(SS, b"\x00")
    data = (_cfb_header(fat_count, fat_count, first, END, list(range(fat_count))) + struct.pack(f"<{len(fat)}I", *fat)
            + directory + b"\x00" * ((count - first) * SS))
    cfb = hwp_module.Cfb(data)
    assert len(cfb.minifat) == SS // 4  # 사슬 전부(고치기 전 실측 1,650,816칸)가 아니라 섹터 하나
    assert len(cfb.fat) <= (count * 4 // SS + 1) * (SS // 4)
    tracemalloc.start()
    try:
        out = extract_text("a.hwp", data)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert (out.method, out.error) == ("none", "HwpError")
    assert peak < len(data) // 10, peak


def test_fat_count_above_what_the_file_needs_still_reads() -> None:
    # 헤더가 FAT 섹터 수를 실제보다 크게 적어도(파일 밖만 설명하는 칸) 정상 파일은 그대로 읽는다
    good = bytearray(make_hwp([para(u("늘어난 FAT 수"))]))
    sector_count = (len(good) - SS + SS - 1) // SS
    struct.pack_into("<I", good, 44, sector_count)  # 상한(전체 섹터 수)까지 부풀림. DIFAT 칸은 원래 하나뿐
    out = extract_text("a.hwp", bytes(good))
    assert (out.method, out.text) == ("hwp", "늘어난 FAT 수")


# ---------------------------------------------------------------------------
# 쓰이는 곳: 업로드(분류·검색), eClass 제출물 본문
# ---------------------------------------------------------------------------


def test_wants_text_includes_hwp() -> None:
    assert wants_text("과제.hwp", 1000) and wants_text("과제.HWP", None)
    assert not wants_text("과제.hwp", 50 * 1024 * 1024)


def test_uploaded_hwp_body_is_stored_and_searchable(api: TestClient, session: Session) -> None:  # noqa: F811
    data = make_hwp([para(u("다익스트라 최단 경로 증명"))])
    results = upload(api, [("알고리즘 보고서.hwp", data)], [ms(2026, 10, 1)])
    assert results[0]["text_method"] == "hwp"
    stored = session.scalars(sa.select(FileText)).one()
    assert stored.method == "hwp" and stored.text == "다익스트라 최단 경로 증명"
    found = api.get("/api/search", params={"q": "최단 경로"}).json()["results"]
    assert [r["title"] for r in found] == ["알고리즘 보고서.hwp"]


class HwpAdapter(TextAdapter):
    def download_attachment(self, attachment: LmsAttachment) -> bytes:
        self.downloads.append(attachment.external_id)
        return make_hwp([para(u("프로세스 스케줄링 보고서"))])


def test_submitted_hwp_text_is_fetched_by_sync(session: Session, owner: tuple[User, LmsConnection]) -> None:  # noqa: F811
    user, connection = owner
    courses_, assignments, modules = make_dataset()
    first = assignments["101"][0]
    hwp_file = LmsAttachment("9009", "보고서.hwp", size_bytes=4096, download_url="https://example.invalid/files/9009/download")
    assignments["101"][0] = dataclasses.replace(first, submission=dataclasses.replace(first.submission, attachments=(hwp_file,)))
    adapter = HwpAdapter(courses_, assignments, modules)
    sync(session, user, connection, adapter, submission_texts=True)
    assert adapter.downloads == ["9009"]
    text = session.scalars(sa.select(FileText).join(File, File.id == FileText.file_id).where(File.external_id == "9009")).one()
    assert (text.method, text.text) == ("hwp", "프로세스 스케줄링 보고서")
