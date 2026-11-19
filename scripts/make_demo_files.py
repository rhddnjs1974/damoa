"""시연용 합성 필기 파일을 만든다(자체 구현, 표준 라이브러리만).

12/11 최종 시연에서 직접 끌어 놓아 자동 분류(B안)를 보여 줄 파일이다. 내용은 Claude가 쓴 일반 교과 내용이고
실제 학생의 필기·제출물이 아니다. 시연 계정(scripts/seed_demo.py)의 이번 학기 과목 네 개로 나뉘어 가도록 썼고,
backend/tests/test_seed_demo.py가 실제 분류 함수에 넣어 확인한다.

- txt: UTF-8 글자 파일
- docx: zipfile로 최소 구조([Content_Types].xml, _rels/.rels, word/document.xml)만 쓴다
- pdf: 글자 층이 있는 최소 PDF를 직접 쓴다. 한글은 Adobe-Korea1 기본 글꼴(HYGoThic-Medium, 넣지 않음)과
  UniKS-UCS2-H 부호화로 적고, 글자 추출(pypdf)이 읽도록 ToUnicode 표를 붙인다

같은 내용이면 늘 같은 바이트가 나오게 만든다(zip 안 시각 고정). 다시 만들기(저장소 루트에서):
  backend\\.venv\\Scripts\\python.exe scripts\\make_demo_files.py
"""

from __future__ import annotations

import io
import sys
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

DEMO_DIR = Path(__file__).resolve().parent / "demo_files"
_ZIP_TIME = (2026, 11, 19, 9, 0, 0)

# ---------------------------------------------------------------------------
# docx
# ---------------------------------------------------------------------------

_CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/word/document.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
    "</Types>"
)
_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" '
    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
    'Target="word/document.xml"/>'
    "</Relationships>"
)


def make_docx(paragraphs: list[str]) -> bytes:
    """문단 목록으로 Word 문서(.docx)를 만든다. 서식은 없다(본문 글자만)."""
    body = "".join(
        f'<w:p><w:r><w:t xml:space="preserve">{escape(p)}</w:t></w:r></w:p>' for p in paragraphs
    )
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}<w:sectPr/></w:body></w:document>"
    )
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, text in (
            ("[Content_Types].xml", _CONTENT_TYPES),
            ("_rels/.rels", _RELS),
            ("word/document.xml", document),
        ):
            info = zipfile.ZipInfo(name, date_time=_ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, text.encode("utf-8"))
    return out.getvalue()


# ---------------------------------------------------------------------------
# pdf
# ---------------------------------------------------------------------------

_PAGE_W, _PAGE_H = 595, 842  # A4(포인트)
_MARGIN = 56
_FONT_SIZE = 11
_LEADING = 17
_WRAP = 38  # 한 줄 글자 수(한글 기준. 영문·숫자는 반 칸이라 넉넉함)


def _wrap(paragraphs: list[str]) -> list[str]:
    lines: list[str] = []
    for p in paragraphs:
        text = p.strip()
        if not text:
            lines.append("")
            continue
        while len(text) > _WRAP:
            cut = text.rfind(" ", 0, _WRAP + 1)
            cut = cut if cut > _WRAP // 2 else _WRAP
            lines.append(text[:cut].rstrip())
            text = text[cut:].lstrip()
        lines.append(text)
        lines.append("")  # 문단 사이 빈 줄
    return lines


def _to_unicode_cmap() -> bytes:
    """부호 = UCS-2 값이므로 그대로 유니코드로 옮기는 표(첫 바이트마다 한 구간, 256구간)."""
    # 대리 쌍 영역(D800~DFFF)은 글자가 아니라 뺀다
    rows = [f"<{hi:02X}00> <{hi:02X}FF> <{hi:02X}00>" for hi in range(256) if not 0xD8 <= hi <= 0xDF]
    # bfrange는 한 블록에 100개까지라 나눠 쓴다
    blocks = []
    for i in range(0, len(rows), 100):
        chunk = rows[i : i + 100]
        blocks.append(f"{len(chunk)} beginbfrange\n" + "\n".join(chunk) + "\nendbfrange")
    return (
        "/CIDInit /ProcSet findresource begin\n12 dict begin\nbegincmap\n"
        "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def\n"
        "/CMapName /Adobe-Identity-UCS def\n/CMapType 2 def\n"
        "1 begincodespacerange\n<0000> <FFFF>\nendcodespacerange\n"
        + "\n".join(blocks)
        + "\nendcmap\nCMapName currentdict /CMap defineresource pop\nend\nend\n"
    ).encode("ascii")


def _hex(line: str) -> str:
    return "<" + "".join(f"{ord(ch):04X}" for ch in line if ord(ch) <= 0xFFFF) + ">"


def make_pdf(paragraphs: list[str], title: str = "") -> bytes:
    """문단 목록으로 글자 층이 있는 PDF를 만든다(그림·서식 없음, 쪽이 넘치면 나눔)."""
    lines = _wrap(paragraphs)
    per_page = (_PAGE_H - 2 * _MARGIN) // _LEADING
    pages = [lines[i : i + per_page] for i in range(0, len(lines), per_page)] or [[]]

    objects: list[bytes] = []  # 1번부터

    def add(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    catalog = add(b"")  # 나중에 채움
    pages_obj = add(b"")
    cmap_data = _to_unicode_cmap()
    to_unicode = add(b"<< /Length %d >>\nstream\n" % len(cmap_data) + cmap_data + b"\nendstream")
    descriptor = add(
        b"<< /Type /FontDescriptor /FontName /HYGoThic-Medium /Flags 6 /FontBBox [-6 -145 1003 880] "
        b"/ItalicAngle 0 /Ascent 880 /Descent -120 /CapHeight 880 /StemV 93 >>"
    )
    cid_font = add(
        b"<< /Type /Font /Subtype /CIDFontType0 /BaseFont /HYGoThic-Medium "
        b"/CIDSystemInfo << /Registry (Adobe) /Ordering (Korea1) /Supplement 1 >> "
        b"/FontDescriptor %d 0 R /DW 1000 /W [1 95 500] >>" % descriptor
    )
    font = add(
        b"<< /Type /Font /Subtype /Type0 /BaseFont /HYGoThic-Medium /Encoding /UniKS-UCS2-H "
        b"/DescendantFonts [%d 0 R] /ToUnicode %d 0 R >>" % (cid_font, to_unicode)
    )
    page_ids: list[int] = []
    for page_lines in pages:
        ops = [f"BT /F1 {_FONT_SIZE} Tf {_LEADING} TL {_MARGIN} {_PAGE_H - _MARGIN} Td"]
        for line in page_lines:
            ops.append(f"{_hex(line)} Tj T*" if line else "T*")
        ops.append("ET")
        stream = "\n".join(ops).encode("ascii")
        content = add(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
        page_ids.append(
            add(
                b"<< /Type /Page /Parent %d 0 R /MediaBox [0 0 %d %d] "
                b"/Resources << /Font << /F1 %d 0 R >> >> /Contents %d 0 R >>"
                % (pages_obj, _PAGE_W, _PAGE_H, font, content)
            )
        )
    kids = b" ".join(b"%d 0 R" % i for i in page_ids)
    objects[pages_obj - 1] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (kids, len(page_ids))
    objects[catalog - 1] = b"<< /Type /Catalog /Pages %d 0 R >>" % pages_obj
    # 문서 정보의 글자는 UTF-16BE이고 앞에 BOM(FEFF)을 붙여야 한다
    title_hex = "<FEFF" + _hex(title)[1:]
    info = add(b"<< /Title " + title_hex.encode("ascii") + b" /Producer (damoa make_demo_files) >>") if title else None

    out = io.BytesIO()
    out.write(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(out.tell())
        out.write(b"%d 0 obj\n" % number + body + b"\nendobj\n")
    xref = out.tell()
    out.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1))
    for off in offsets:
        out.write(b"%010d 00000 n \n" % off)
    trailer = b"<< /Size %d /Root %d 0 R" % (len(objects) + 1, catalog)
    if info is not None:
        trailer += b" /Info %d 0 R" % info
    out.write(b"trailer\n" + trailer + b" >>\nstartxref\n%d\n%%%%EOF\n" % xref)
    return out.getvalue()


# ---------------------------------------------------------------------------
# 시연 때 끌어 놓을 파일(이번 학기 과목 네 개: 알고리즘, 수치해석, 데이터베이스시스템, 머신러닝)
# ---------------------------------------------------------------------------

# 파일 이름 → (기대하는 과목 이름, 기대하는 주차, 형식, 문단들). 주차는 파일 이름의 주차 표기(week12, 9주차, W3)로 정해진다
DEMO_FILES: dict[str, tuple[str, int, str, list[str]]] = {
    "week12_그래프탐색_필기.txt": ("알고리즘 01분반", 12, "txt", [
        "12주차 필기 - 그래프 표현과 탐색",
        "그래프는 정점 집합 V와 간선 집합 E로 이루어진다. 표현 방법은 인접 행렬과 인접 리스트 두 가지다.",
        "인접 행렬은 간선 확인이 O(1)이지만 공간이 O(V^2)이고, 인접 리스트는 공간이 O(V+E)라 희소 그래프에 알맞다.",
        "너비 우선 탐색(BFS): 시작 정점에서 가까운 정점부터 큐를 써서 방문한다. 간선 가중치가 없을 때 최단 경로 길이를 구한다.",
        "BFS 의사코드: 시작 정점을 큐에 넣고 방문 표시 -> 큐에서 꺼낸 정점의 인접 정점 중 방문하지 않은 것을 큐에 넣는다 -> 큐가 빌 때까지 반복.",
        "깊이 우선 탐색(DFS): 스택(또는 재귀)으로 한 경로를 끝까지 따라간 뒤 되돌아온다. 발견 시각과 종료 시각을 기록한다.",
        "DFS 간선 분류: 트리 간선, 역방향 간선, 순방향 간선, 교차 간선. 역방향 간선이 있으면 사이클이 있다.",
        "위상 정렬: 방향 비순환 그래프(DAG)에서 DFS 종료 시각의 역순으로 정점을 나열한다.",
        "강연결 요소: DFS를 두 번(원래 그래프, 전치 그래프) 돌려 구한다. 시간 복잡도는 둘 다 O(V+E).",
        "교수님 강조: 시험에 BFS와 DFS의 방문 순서를 직접 그려 보는 문제가 나온다.",
    ]),
    "09주차_허프만부호_풀이.docx": ("알고리즘 01분반", 9, "docx", [
        "탐욕 알고리즘 - 허프만 부호 연습 풀이",
        "문제: 문자 a, b, c, d, e, f의 빈도가 45, 13, 12, 16, 9, 5일 때 허프만 부호를 구하라.",
        "탐욕 선택: 빈도가 가장 작은 두 노드를 꺼내 합친 노드를 우선순위 큐(최소 힙)에 다시 넣는다.",
        "1단계: f(5)와 e(9)를 합쳐 14. 2단계: c(12)와 b(13)를 합쳐 25. 3단계: 14와 d(16)를 합쳐 30.",
        "4단계: 25와 30을 합쳐 55. 5단계: a(45)와 55를 합쳐 100. 트리에서 왼쪽은 0, 오른쪽은 1.",
        "결과 부호: a=0, c=100, b=101, f=1100, e=1101, d=111. 접두어 부호라서 구분자 없이 해독된다.",
        "총 비트 수는 빈도 x 부호 길이의 합 = 224비트. 고정 길이 3비트 부호(300비트)보다 짧다.",
        "탐욕 알고리즘의 정당성: 탐욕 선택 속성과 최적 부분 구조를 보이면 된다.",
        "활동 선택 문제도 같은 방식이다: 끝나는 시각이 가장 빠른 활동부터 고른다.",
        "시간 복잡도: 힙 연산 n번으로 O(n log n).",
    ]),
    "5주차_뉴턴랩슨법_정리.docx": ("수치해석 01분반", 5, "docx", [
        "비선형 방정식의 근 - 뉴턴-랩슨법 정리",
        "목표: f(x)=0을 만족하는 근 x*를 반복 계산으로 찾는다.",
        "뉴턴-랩슨법 반복식: x(k+1) = x(k) - f(x(k)) / f'(x(k)). 접선이 x축과 만나는 점을 다음 근사값으로 쓴다.",
        "수렴 속도: 단순근 근처에서 2차 수렴(오차가 매 반복마다 제곱으로 줄어듦). 이분법은 1차 수렴.",
        "주의: 도함수 f'(x)가 0에 가까우면 발산하거나 다른 근으로 튄다. 초기값 선택이 중요하다.",
        "할선법: 도함수 대신 두 점을 잇는 할선의 기울기를 쓴다. 수렴 차수는 약 1.618.",
        "예: f(x) = x^2 - 2, 초기값 1에서 시작하면 1.5, 1.41667, 1.41422로 빠르게 루트2에 가까워진다.",
        "종료 조건: |x(k+1) - x(k)| < 허용 오차 또는 |f(x(k))| < 허용 오차, 최대 반복 횟수 제한.",
        "이분법과 비교: 이분법은 구간 [a, b]에서 f(a)f(b) < 0이면 반드시 수렴하지만 느리다.",
        "고정점 반복법 x = g(x)는 |g'(x)| < 1일 때 수렴한다.",
    ]),
    "13주차_트랜잭션_동시성제어_요약.pdf": ("데이터베이스시스템 01분반", 13, "pdf", [
        "데이터베이스시스템 13주차 - 트랜잭션과 동시성 제어 요약",
        "트랜잭션의 ACID 성질: 원자성(Atomicity), 일관성(Consistency), 고립성(Isolation), 지속성(Durability).",
        "원자성은 회복 관리자가 로그로, 고립성은 동시성 제어가 잠금으로 보장한다.",
        "스케줄과 직렬 가능성: 동시에 실행한 결과가 어떤 직렬 스케줄과 같으면 충돌 직렬 가능하다. 선행 그래프에 사이클이 없는지로 판별한다.",
        "갱신 분실, 오손 판독(dirty read), 반복 불가능 판독이 동시성 문제의 예다.",
        "2단계 잠금 규약(2PL): 확장 단계에서 잠금만 얻고 축소 단계에서 잠금만 푼다. 2PL을 지키면 충돌 직렬 가능하다.",
        "엄격한 2PL: 배타 잠금을 커밋할 때까지 쥔다. 연쇄 복귀를 막는다.",
        "교착 상태: 대기 그래프에 사이클이 생기면 희생자 트랜잭션을 골라 철회한다. 타임스탬프 기반 wait-die, wound-wait 기법.",
        "격리 수준: READ UNCOMMITTED, READ COMMITTED, REPEATABLE READ, SERIALIZABLE.",
        "회복: 로그 선행 기록(WAL), 체크포인트, UNDO와 REDO.",
    ]),
    "9주차_정규화_연습문제_풀이.txt": ("데이터베이스시스템 01분반", 9, "txt", [
        "함수 종속성과 정규화 연습문제 풀이",
        "릴레이션 수강(학번, 과목번호, 교수, 강의실)에서 함수 종속성: 과목번호 -> 교수, 교수 -> 강의실.",
        "후보 키는 (학번, 과목번호). 교수는 키의 일부인 과목번호에 종속되므로 부분 함수 종속이다.",
        "제2정규형(2NF)으로 분해: 수강(학번, 과목번호), 과목(과목번호, 교수, 강의실).",
        "과목 릴레이션에서 과목번호 -> 교수 -> 강의실 이행적 종속이 남는다. 제3정규형(3NF)으로 분해: 과목(과목번호, 교수), 교수(교수, 강의실).",
        "BCNF: 모든 결정자가 후보 키여야 한다. 3NF이지만 BCNF가 아닌 예를 하나씩 찾아 보기.",
        "분해할 때 확인할 것: 무손실 조인(공통 속성이 한쪽의 키), 종속성 보존.",
        "암스트롱 공리: 반사, 첨가, 이행 규칙으로 폐포(closure)를 구한다.",
        "이상 현상: 삽입 이상, 삭제 이상, 갱신 이상이 정규화로 줄어든다.",
    ]),
    "W3_경사하강법_실습노트.pdf": ("머신러닝 01분반", 3, "pdf", [
        "경사 하강법 실습 노트",
        "선형 회귀 가설 h(x) = w x + b, 비용 함수는 평균 제곱 오차 J(w, b) = (1/2m) 합 (h(x_i) - y_i)^2.",
        "경사 하강법: 비용 함수의 기울기(gradient) 반대 방향으로 파라미터를 조금씩 옮긴다. w := w - 학습률 x dJ/dw.",
        "학습률(learning rate)이 너무 크면 비용이 발산하고, 너무 작으면 학습이 느리다. 실습에서는 0.01과 0.1을 비교했다.",
        "배치 경사 하강법은 전체 데이터로, 확률적 경사 하강법(SGD)은 표본 하나로, 미니배치는 그 사이로 기울기를 구한다.",
        "특성 스케일링(표준화)을 하면 등고선이 둥글어져 더 빨리 수렴한다.",
        "에폭마다 학습 손실과 검증 손실을 그려 과적합을 확인한다. 검증 손실이 다시 오르면 조기 종료.",
        "로지스틱 회귀에도 같은 방식을 쓴다. 비용 함수만 교차 엔트로피로 바뀐다.",
        "실습 과제: 학습률별 손실 곡선을 그리고 수렴한 에폭 수를 표로 정리할 것.",
    ]),
}


def render(name: str, kind: str, paragraphs: list[str]) -> bytes:
    if kind == "txt":
        return ("\n".join(paragraphs) + "\n").encode("utf-8")
    if kind == "docx":
        return make_docx(paragraphs)
    if kind == "pdf":
        return make_pdf(paragraphs, title=paragraphs[0] if paragraphs else name)
    raise ValueError(kind)


def demo_file_bytes() -> dict[str, bytes]:
    return {name: render(name, kind, paras) for name, (_, _, kind, paras) in DEMO_FILES.items()}


def main() -> int:
    DEMO_DIR.mkdir(exist_ok=True)
    for name, data in demo_file_bytes().items():
        (DEMO_DIR / name).write_bytes(data)
        print(f"{name}: {len(data):,}바이트")
    return 0


if __name__ == "__main__":
    sys.exit(main())
