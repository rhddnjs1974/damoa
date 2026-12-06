"""파일 처리 단계(11/26, docs/enrich.md): 올린 파일을 분석해 돌려준다.

11/25 회의 결정: AI 학습 도구(만들어 주는 기능)를 철회하고, 사용자가 올린 파일을 분석해 돌려주는 쪽으로 간다.
- 손글씨 필기 인식: 사진·스캔 PDF·손글씨가 든 PDF를 Claude가 읽어 인쇄 글자와 손글씨를 합친 본문을 만든다. 손으로 채운 빈칸도
  그 자리에 들어간다. 본문(file_texts.text)이 바뀌므로 분류·검색·유사 파일이 바로 그 글자를 쓴다. 바뀌기 전 본문은 original_text
- 강의 녹음 전사본: 사용자 브라우저가 Whisper로 받아 적은 글자 파일(녹음 원본은 올리지 않음, 11/26 결정). 과목 사전으로 오타를
  고치고, 출제 암시 카드를 만든다(규칙으로 후보, Claude로 판단)
- 빈칸 추측: 비어 있는 빈칸을 AI가 추측(본문에 넣지 않고 따로, 다른 표시)
- 핵심 개념과 연관 자료: 본문 낱말 통계(비용 없음). 다른 과목·지난 학기 파일 중 개념이 겹치는 것

자체 구현: 처리 대상 고르기, PDF 쪽 나누기(pypdf, BSD-3-Clause), 지시문, 결과 검사, 사전 교정, 출제 암시 규칙, 개념·연관 계산.
외부 제공: Claude API(필기 인식·출제 암시 판단·빈칸 추측), 브라우저 Whisper(전사, 서버는 관여하지 않음).

배포 서버 함수는 한 번에 300초까지라 PDF는 쪽 묶음 하나씩 요청마다 처리한다(화면이 다 될 때까지 다시 부름).
비용: 호출마다 ai_usage_logs(call_llm). 하루 횟수는 ENRICH_DAILY(이 기능만), 한 달 예산은 AI_MONTHLY_BUDGET_USD를 같이 쓴다.
"""

from __future__ import annotations

import io
import json
import logging
import math
import re
import uuid
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import PurePath
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.domain.models import (
    AiUsageLog,
    Assignment,
    ClassificationEvent,
    Course,
    CourseKind,
    CourseModule,
    File,
    FileText,
    LectureHighlight,
    MaterialKind,
    ModuleItem,
    Term,
    User,
    utcnow,
)
from app.domain.enrich.terms import (
    bilingual_pairs,
    build_dictionary,
    GENERIC_CONCEPTS,
    concepts_of,
    correct_text,
    tokenize,
)
from app.domain.enrich.transcript import Candidate, find_candidates, format_time, parse_transcript
from app.domain.services.ai_usage import call_llm
from app.integrations.extract import MAX_CHARS
from app.integrations.llm.base import LlmAttachment, LlmClient, LlmError, LlmRefusedError, LlmTruncatedError

__all__ = [
    "FEATURE_BLANKS",
    "FEATURE_HIGHLIGHTS",
    "FEATURE_OCR",
    "EnrichError",
    "EnrichLimits",
    "Related",
    "course_dictionary",
    "ensure_concepts",
    "guess_blanks",
    "mark_transcript",
    "Reader",
    "plan_on_upload",
    "related_files",
    "request_handwriting",
    "revert",
    "run_handwriting_step",
]

logger = logging.getLogger(__name__)

FEATURE_OCR = "enrich.handwriting"
FEATURE_HIGHLIGHTS = "enrich.highlights"
FEATURE_BLANKS = "enrich.blanks"

IMAGE_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp", ".gif": "image/gif"}
HEIC_SUFFIXES = {".heic", ".heif"}
# Claude는 이미지 한 장에 크기 상한이 있다. 원본이 이보다 크면 브라우저가 줄인 사본을 보내야 한다(정한 값, 상한보다 작게)
MAX_IMAGE_BYTES = 3_500_000
SPARSE_CHARS_PER_PAGE = 80  # 쪽당 뽑힌 글자가 이보다 적은 PDF는 스캔·손글씨로 보고 올릴 때 처리 대상으로 둔다(정한 값)
CHUNK_PAGES = 6  # 한 번에 보내는 쪽 수(정한 값). 300초 안에 끝나도록 작게
MAX_CHUNK_BYTES = 18_000_000  # 쪽 묶음 PDF 크기 상한(요청 상한 32MB보다 작게, base64로 늘어나는 것 포함)
OCR_MAX_OUTPUT = 16_000
HIGHLIGHT_MAX_OUTPUT = 8_000
BLANKS_MAX_OUTPUT = 4_000
MAX_BLANKS = 30
HINT_TERMS = 60  # 지시문에 넣는 과목 낱말 수(정한 값)
DICT_SOURCE_CHARS = 400_000  # 과목 사전을 만들 때 읽는 본문 합계 상한(정한 값)
# 개념 뽑기 규칙의 판(file_texts.concepts_method). 규칙을 바꾸면 올려서 저장된 개념을 다시 뽑게 한다
# terms: 11/26 첫 판, terms2: 11/28 흔한 말·서술어 거르기
CONCEPTS_VERSION = "terms2"

# 본문 표시(화면이 이 꼴을 찾아 색을 다르게 보인다)
HAND_OPEN, HAND_CLOSE = "⟦손글씨: ", "⟧"
BLANK_MARK = "⟦빈칸⟧"
UNREADABLE = "⟦판독 불가⟧"
EMPH_OPEN = "⟦강조: "  # 12/2: 형광펜·밑줄·별표·동그라미·상자·화살표로 강조한 곳. 손글씨면 ⟦손글씨: ⟦강조: …⟧⟧(강조 안에는 표시 없는 글만, _flat_emphasis)
_FIGURE_MARK = re.compile(r"\[그림\s*(\d+)\s*:")  # 사진 필기의 그림 자리 [그림 n: 설명]
MAX_FIGURES_PER_PAGE = 12  # 정한 값
MAX_TOPICS = 40  # 정리본 주제 수 상한(정한 값). 넘는 덩어리는 '기타'로
OTHER_TOPIC = "기타"


class EnrichError(Exception):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status = status


@dataclass(frozen=True)
class EnrichLimits:
    daily: int
    monthly_budget_usd: float
    reserve_usd: float = 0.0
    max_pages: int = 40


# --- 올릴 때: 처리 대상 정하기 ---------------------------------------------------------------------------------------

def _pdf_pages(data: bytes) -> int | None:
    try:
        from pypdf import PdfReader

        return len(PdfReader(io.BytesIO(data)).pages)
    except Exception:  # 손상·암호 PDF
        return None


def plan_on_upload(filename: str, method: str, char_count: int, data: bytes, *, max_pages: int = 40) -> dict[str, Any]:
    """올린 파일이 필기 인식 대상인지. file_texts에 넣을 칸 값을 돌려준다(대상이 아니면 빈 dict).

    - 사진(jpg·png·webp·gif): 대상. 글자를 뽑지 못해 지금은 이름·날짜로만 분류되던 파일이다
    - HEIC·HEIF: 아직 읽지 못함(skipped, 이유를 화면에 보임)
    - PDF: 쪽당 글자가 SPARSE_CHARS_PER_PAGE보다 적으면(스캔·손글씨) 대상. 글자가 충분한 PDF는 사용자가 '손글씨까지 읽기'를 누를 때만
    """
    suffix = PurePath(filename).suffix.lower()
    if suffix in IMAGE_TYPES:
        return {"enrich_kind": "handwriting", "enrich_status": "pending", "enrich_pages_total": 1}
    if suffix in HEIC_SUFFIXES:
        return {"enrich_kind": "handwriting", "enrich_status": "skipped",
                "enrich_error": "HEIC 사진은 아직 읽지 못합니다. JPG로 바꿔 올리거나 화면에서 '손글씨까지 읽기'를 눌러 주세요"}
    if method == "pdf" or suffix == ".pdf":
        pages = _pdf_pages(data)
        if pages and char_count < SPARSE_CHARS_PER_PAGE * pages:
            return {"enrich_kind": "handwriting", "enrich_status": "pending", "enrich_pages_total": min(pages, max_pages)}
    return {}


# --- 공통: 실물 읽기, 상한, 사전 ---------------------------------------------------------------------------------------

# 실물 읽기는 API 쪽이 준다(경계 규칙: domain은 저장소 연결 코드를 import하지 않음). (파일, 최대 바이트) → 바이트.
# 읽지 못하면 EnrichError를 던져야 한다(app/api/enrich.py file_reader)
Reader = Callable[[File, int], bytes]


def _kst_day_start(now: datetime) -> datetime:
    kst = timedelta(hours=9)
    k = now.astimezone(UTC) + kst
    return datetime(k.year, k.month, k.day, tzinfo=UTC) - kst


def used_today(session: Session, user: User, now: datetime | None = None) -> int:
    now = now or datetime.now(UTC)
    return int(session.scalar(
        sa.select(sa.func.count()).select_from(AiUsageLog).where(
            AiUsageLog.user_id == user.id, AiUsageLog.feature.like("enrich.%"), AiUsageLog.created_at >= _kst_day_start(now)
        )
    ) or 0)


def _reserve(session: Session, user: User, client: LlmClient, feature: str, input_tokens_max: int, max_output: int,
             limits: EnrichLimits) -> AiUsageLog:
    """상한 확인과 자리 잡기(AI 도구와 같은 방식, domain/services/ai_tools._reserve). 끝나면 _release로 지운다."""
    from app.domain.services.ai_tools import _RESERVE_LOCK, _worst_prices, quota_state

    if session.get_bind().dialect.name == "postgresql":
        session.execute(sa.text("SELECT pg_advisory_xact_lock(:k)"), {"k": _RESERVE_LOCK})
    if used_today(session, user) >= limits.daily:
        session.rollback()
        raise EnrichError(f"오늘 파일 처리 {limits.daily}회를 다 썼습니다. 내일 다시 할 수 있습니다", 429)
    # 하루 횟수는 위에서 따로 셌으므로 AI 도구 하루 횟수에는 걸리지 않게 크게 준다(한 달 예산만 본다)
    quota = quota_state(session, user, daily_limit=10**9, monthly_budget_usd=limits.monthly_budget_usd,
                        reserve_usd=limits.reserve_usd)
    if quota.blocked_reason:
        session.rollback()
        raise EnrichError(quota.blocked_reason, 429)
    worst_in, worst_out = _worst_prices()
    estimate = (Decimal(input_tokens_max) * worst_in + Decimal(max_output) * worst_out) / Decimal(1_000_000)
    row = AiUsageLog(user_id=user.id, feature=feature, provider=client.provider, model=client.model, input_tokens=0,
                     output_tokens=0, cost_usd=estimate.quantize(Decimal("0.000001")), success=False, error="reserved")
    session.add(row)
    session.commit()
    return row


def _release(session: Session, row: AiUsageLog) -> None:
    session.execute(sa.delete(AiUsageLog).where(AiUsageLog.id == row.id))
    session.commit()


def _course_texts(session: Session, user_id: uuid.UUID, course_id: uuid.UUID, exclude: uuid.UUID | None) -> tuple[list[str], list[str]]:
    rows = session.execute(
        sa.select(FileText.text).join(File, File.id == FileText.file_id).where(
            File.user_id == user_id, File.course_id == course_id, File.superseded_by_id.is_(None),
            File.id != exclude if exclude is not None else sa.true(),
        ).order_by(File.created_at.desc())
    ).scalars().all()
    texts: list[str] = []
    total = 0
    for t in rows:
        if not t:
            continue
        texts.append(t)
        total += len(t)
        if total > DICT_SOURCE_CHARS:
            break
    titles = [*session.scalars(sa.select(CourseModule.name).where(CourseModule.course_id == course_id)).all()]
    titles += session.scalars(
        sa.select(ModuleItem.title).join(CourseModule, CourseModule.id == ModuleItem.module_id)
        .where(CourseModule.course_id == course_id)
    ).all()
    titles += session.scalars(sa.select(Assignment.title).where(Assignment.course_id == course_id)).all()
    titles.append(session.scalar(sa.select(Course.name).where(Course.id == course_id)) or "")
    return texts, titles


def course_dictionary(session: Session, user_id: uuid.UUID, course_id: uuid.UUID | None,
                      exclude_file_id: uuid.UUID | None = None) -> dict[str, int]:
    """그 과목에 올린 자료(지금 파일은 빼고)와 eClass 주차 항목·과제 이름으로 만든 단어 사전. 과목이 없으면 빈 사전."""
    if course_id is None:
        return {}
    texts, titles = _course_texts(session, user_id, course_id, exclude_file_id)
    return build_dictionary(texts, titles=titles)


def _hint_terms(dictionary: dict[str, int]) -> str:
    top = sorted(dictionary.items(), key=lambda kv: (-kv[1], kv[0]))[:HINT_TERMS]
    return ", ".join(w for w, _ in top)


def _text_row(session: Session, file: File) -> FileText:
    ft = session.scalar(sa.select(FileText).where(FileText.file_id == file.id))
    if ft is None:
        ft = FileText(file_id=file.id, method="none", text="", char_count=0, truncated=False)
        session.add(ft)
        session.flush()
    return ft


def _set_text(ft: FileText, text: str) -> None:
    """본문을 바꾼다. 처음 바꿀 때만 바뀌기 전 본문을 남긴다. 유사 파일 스케치와 개념은 다시 만들게 비운다."""
    if ft.original_text is None:
        ft.original_text = ft.text or ""
    ft.text = text[:MAX_CHARS]
    ft.char_count = len(ft.text)
    ft.truncated = len(text) > MAX_CHARS
    ft.sketch = None
    ft.concepts = None
    ft.concepts_method = None


def revert(session: Session, file: File) -> FileText:
    """처리 전 본문으로 되돌린다(교정·인식을 모두 버림). 출제 암시 카드는 남긴다."""
    ft = _text_row(session, file)
    if ft.original_text is None:
        raise EnrichError("되돌릴 처리 기록이 없습니다", 409)
    ft.text = ft.original_text
    ft.char_count = len(ft.text)
    ft.original_text = None
    ft.corrections = None
    ft.sketch = None
    ft.concepts = None
    if ft.enrich_kind == "handwriting":
        ft.enrich_status = None
        ft.enrich_kind = None
        ft.enrich_partial = None
        ft.enrich_pages_done = 0
        ft.enrich_layout = None
    session.commit()
    return ft


# --- 필기 인식 --------------------------------------------------------------------------------------------------------

_OCR_SYSTEM = "너는 대학생이 올린 강의 자료와 필기를 글자로 옮겨 적는 도구다. 보이는 것만 적고 지어내지 않는다."

def _ocr_schema(with_figures: bool) -> dict[str, Any]:
    """12/2: 쪽마다 글을 덩어리(blocks)로, 덩어리마다 주제 이름을 받는다(주제별 정리본을 같은 호출에서 만들려고).
    사진이면 그림 자리(figures)도 받는다. 12/2 전 꼴({"page", "text"})도 _parse_pages가 읽는다."""
    block = {
        "type": "object",
        "properties": {"text": {"type": "string"}, "topic": {"type": "string"}},
        "required": ["text", "topic"],
        "additionalProperties": False,
    }
    props: dict[str, Any] = {"page": {"type": "integer"}, "blocks": {"type": "array", "items": block}}
    required = ["page", "blocks"]
    if with_figures:
        props["figures"] = {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"n": {"type": "integer"}, "caption": {"type": "string"}, "x": {"type": "number"},
                               "y": {"type": "number"}, "w": {"type": "number"}, "h": {"type": "number"}},
                "required": ["n", "caption", "x", "y", "w", "h"],
                "additionalProperties": False,
            },
        }
        required.append("figures")
    page = {"type": "object", "properties": props, "required": required, "additionalProperties": False}
    return {"type": "object", "properties": {"pages": {"type": "array", "items": page}}, "required": ["pages"],
            "additionalProperties": False}


def _ocr_prompt(first_page: int, last_page: int, hint: str, *, image: bool = False,
                known_topics: Sequence[str] = ()) -> str:
    pages = f"{first_page}쪽" if first_page == last_page else f"{first_page}~{last_page}쪽"
    lines = [
        f"첨부한 자료({pages})의 글자를 빠짐없이 옮겨 적어 주세요.",
        f"- 인쇄된 글자와 손으로 쓴 글자를 모두 적습니다. 손으로 쓴 부분은 {HAND_OPEN}내용{HAND_CLOSE}으로 감쌉니다.",
        f"- 빈칸은 답을 쓰라고 비워 둔 자리(빈 밑줄, 빈 괄호, 빈 상자)입니다. 손으로 채운 답이 있으면 그 자리에 "
        f"{HAND_OPEN}답{HAND_CLOSE}을 넣고, 채워지지 않았으면 {BLANK_MARK}로 둡니다.",
        f"- 강조 표시: 형광펜으로 칠한 곳, 글자 아래에 그은 밑줄(빈칸이 아닌 것), 별표, 동그라미, 네모 상자로 둘러싼 곳, "
        f"화살표로 가리킨 곳은 {EMPH_OPEN}내용{HAND_CLOSE}으로 감쌉니다. 별표나 화살표처럼 표시가 글 옆에 있으면 그 표시가 "
        "가리키는 글을 감쌉니다. 별표 같은 표시 기호는 따로 적지 않습니다.",
        f"- 강조한 글이 손글씨면 {HAND_OPEN}{EMPH_OPEN}내용{HAND_CLOSE}{HAND_CLOSE}처럼 손글씨 안에 강조를 씁니다. "
        "강조 안에는 다른 표시나 또 다른 강조를 넣지 않습니다.",
        f"- 읽을 수 없는 글자는 {UNREADABLE}로 둡니다. 추측해서 채우지 않습니다.",
        "- 표는 줄마다 칸을 | 로 나눕니다. 수식은 보이는 그대로 적습니다.",
    ]
    if image:
        lines += [
            "- 사진·그래프·도표·그림은 그 자리에 [그림 n: 짧은 설명] 한 줄로 적습니다. n은 1부터 차례로 붙입니다.",
            "- figures에는 그림마다 같은 n과 설명, 그 그림이 사진에서 차지하는 대략의 자리를 적습니다. x, y는 왼쪽 위 모서리, "
            "w, h는 너비와 높이이고, 모두 사진 전체 너비·높이에 대한 0~1 비율입니다. 그림 둘레를 조금 넉넉하게 잡습니다. "
            "그림이 없으면 빈 목록입니다.",
        ]
    else:
        lines.append("- 그림과 도표는 [그림: 짧은 설명] 한 줄로만 적습니다.")
    lines += [
        "- blocks: 쪽의 글을 한자리에 모여 있는 덩어리(문단, 여백 메모, 상자 하나 등)로 나눠, 쪽에 놓인 차례(위에서 아래, "
        "왼쪽에서 오른쪽)대로 적습니다. 덩어리 안의 줄은 줄바꿈으로 나눕니다. 덩어리를 차례로 이으면 그 쪽의 글 전체가 됩니다.",
        "- topic: 그 덩어리가 다루는 주제를 짧은 이름으로 적습니다(예: 스택의 push와 pop). 여기저기 흩어져 쓴 글이라도 "
        "같은 주제면 같은 이름을 똑같이 씁니다.",
        f"- page에는 원래 자료의 쪽 번호({first_page}부터)를 적습니다.",
    ]
    if known_topics:
        lines.append("- 앞 쪽에서 쓴 주제 이름입니다. 같은 주제면 이 이름을 그대로 씁니다: " + ", ".join(known_topics))
    if hint:
        lines.append(f"- 이 과목 자료에 자주 나오는 낱말입니다. 맞춤법을 맞출 때만 참고하고, 자료에 없는 말을 넣지 마세요: {hint}")
    return "\n".join(lines)


def request_handwriting(session: Session, file: File, reader: Reader, *, max_pages: int, upload_limit: int) -> FileText:
    """사용자가 '손글씨까지 읽기'를 눌렀을 때. 사진·PDF만. 처음부터 다시 읽게 상태를 pending으로 둔다."""
    suffix = PurePath(file.filename).suffix.lower()
    ft = _text_row(session, file)
    if ft.enrich_kind == "transcript":
        raise EnrichError("녹음 전사본은 필기 인식 대상이 아닙니다", 409)
    if ft.enrich_status == "running":
        return ft
    if suffix in IMAGE_TYPES or suffix in HEIC_SUFFIXES:
        total = 1
    elif suffix == ".pdf" or ft.method == "pdf":
        total = _pdf_pages(reader(file, upload_limit))
        if not total:
            raise EnrichError("PDF를 열지 못했습니다(암호가 걸렸거나 손상된 파일)", 422)
        total = min(total, max_pages)
    else:
        raise EnrichError("사진과 PDF만 손글씨를 읽을 수 있습니다", 422)
    ft.enrich_kind = "handwriting"
    ft.enrich_status = "pending"
    ft.enrich_error = None
    ft.enrich_pages_done = 0
    ft.enrich_pages_total = total
    ft.enrich_partial = None
    ft.enrich_layout = None
    session.commit()
    return ft


def _pdf_chunk(data: bytes, start: int, total: int) -> tuple[bytes, int]:
    """start(0부터)쪽부터 최대 CHUNK_PAGES쪽을 떼어 새 PDF로. 너무 크면 쪽 수를 줄인다. (바이트, 쪽 수)."""
    from pypdf import PdfReader, PdfWriter

    reader = PdfReader(io.BytesIO(data))
    count = min(CHUNK_PAGES, total - start)
    while count >= 1:
        writer = PdfWriter()
        for i in range(start, start + count):
            writer.add_page(reader.pages[i])
        buf = io.BytesIO()
        writer.write(buf)
        out = buf.getvalue()
        if len(out) <= MAX_CHUNK_BYTES or count == 1:
            return out, count
        count = max(1, count // 2)
    raise EnrichError("PDF 쪽을 나누지 못했습니다", 422)


@dataclass
class _Page:
    page: int
    blocks: list[tuple[str, str]]  # (글, 주제 이름). 12/2 전 꼴이면 덩어리 하나, 주제 ""
    figures: list[dict[str, Any]]  # {"n", "caption", "box": [x, y, w, h]} 사진만

    @property
    def text(self) -> str:
        return "\n".join(t for t, _ in self.blocks).strip()


def _figures(raw: object) -> list[dict[str, Any]]:
    """그림 자리를 검사한다. 0~1 밖은 잘라 내고, 너무 작으면(2% 미만) 버린다. 0~100(백분율)로 돌려주면 100으로 나눈다."""
    out: list[dict[str, Any]] = []
    seen: set[int] = set()
    for f in raw if isinstance(raw, list) else []:
        if not isinstance(f, dict):
            continue
        try:
            n = int(f["n"])
            x, y, w, h = (float(f[k]) for k in ("x", "y", "w", "h"))
        except (KeyError, TypeError, ValueError):
            continue
        if n in seen or not all(math.isfinite(v) for v in (x, y, w, h)):
            continue
        if max(x, y, w, h) > 1.5:  # 백분율로 돌려준 것
            x, y, w, h = x / 100, y / 100, w / 100, h / 100
        x0, y0 = min(1.0, max(0.0, x)), min(1.0, max(0.0, y))
        x1, y1 = min(1.0, max(0.0, x + w)), min(1.0, max(0.0, y + h))
        if x1 - x0 < 0.02 or y1 - y0 < 0.02:
            continue
        seen.add(n)
        out.append({"n": n, "caption": str(f.get("caption") or "").strip()[:120],
                    "box": [round(x0, 4), round(y0, 4), round(x1 - x0, 4), round(y1 - y0, 4)]})
        if len(out) >= MAX_FIGURES_PER_PAGE:
            break
    return out


def _mark_tree(s: str) -> list[Any]:
    """⟦…⟧ 표시를 나무로. 글은 str, 표시는 (이름, 자식들). 이름: 손글씨, 강조, 그 밖은 원래 글자 그대로(str)."""
    out: list[Any] = []
    i = 0
    buf = ""
    while i < len(s):
        if s[i] == "⟦":
            depth, j = 0, i
            while j < len(s):
                depth += 1 if s[j] == "⟦" else -1 if s[j] == "⟧" else 0
                if depth == 0:
                    break
                j += 1
            if j < len(s):
                inner = s[i + 1:j]
                for name in ("손글씨", "강조"):
                    if inner.startswith(name + ":"):
                        if buf:
                            out.append(buf)
                        buf = ""
                        out.append((name, _mark_tree(inner[len(name) + 1:].lstrip())))
                        break
                else:
                    buf += s[i:j + 1]  # ⟦빈칸⟧·⟦판독 불가⟧·모르는 표시는 글자 그대로
                i = j + 1
                continue
        buf += s[i]
        i += 1
    if buf:
        out.append(buf)
    return out


def _flat_emphasis(text: str) -> str:
    """강조 안에는 표시 없는 글만 남게 고친다(과목 화면 출제 예상 course_focus.py가 ⟦강조: 글⟧ 꼴로 모은다).

    ⟦강조: ⟦손글씨: x⟧⟧ → ⟦손글씨: ⟦강조: x⟧⟧, 강조 안의 강조는 하나로, 강조 안의 ⟦빈칸⟧ 등은 강조 밖으로 나눈다.
    """
    if "⟦강조" not in text:
        return text

    def emit(nodes: list[Any], emph: bool) -> str:
        parts: list[str] = []
        for n in nodes:
            if isinstance(n, str):
                if emph and n.strip() and not n.startswith("⟦"):
                    core = n.strip()
                    lead, trail = n[:len(n) - len(n.lstrip())], n[len(n.rstrip()):]
                    parts.append(f"{lead}{EMPH_OPEN}{core}{HAND_CLOSE}{trail}")
                else:
                    parts.append(n)
            elif n[0] == "손글씨":
                parts.append(f"{HAND_OPEN}{emit(n[1], emph)}{HAND_CLOSE}")
            else:
                parts.append(emit(n[1], True))
        return "".join(parts)

    # 글자 그대로 둔 표시(⟦빈칸⟧ 등)는 앞뒤 글과 한 덩어리라 강조 안에서 따로 떼어 낸다
    def split(nodes: list[Any]) -> list[Any]:
        out: list[Any] = []
        for n in nodes:
            if isinstance(n, str):
                out += [p for p in re.split(r"(⟦[^⟦⟧]*⟧)", n) if p]
            else:
                out.append((n[0], split(n[1])))
        return out

    return emit(split(_mark_tree(text)), False)


def _parse_pages(text: str, *, with_figures: bool = False) -> list[_Page]:
    """인식 결과. 12/2 꼴(blocks·figures)과 그 전 꼴(text 한 칸)을 모두 읽는다."""
    try:
        data = json.loads(text)
        pages = data["pages"]
        if not isinstance(pages, list):
            raise TypeError
        out: list[_Page] = []
        for p in pages:
            if not isinstance(p, dict):
                continue
            if isinstance(p.get("blocks"), list):
                blocks = [(_flat_emphasis(str(b.get("text") or "").strip()), " ".join(str(b.get("topic") or "").split())[:60])
                          for b in p["blocks"] if isinstance(b, dict)]
                blocks = [b for b in blocks if b[0]]
            else:
                blocks = [(_flat_emphasis(str(p["text"]).strip()), "")]
            figures = _figures(p.get("figures")) if with_figures else []
            # 그림 자리는 받았는데 본문에 [그림 n: …] 줄이 없으면 그 쪽 끝에 붙인다(화면이 그 자리에 잘라 보이게)
            marked = {int(m.group(1)) for t, _ in blocks for m in _FIGURE_MARK.finditer(t)}
            for fig in figures:
                if fig["n"] not in marked:
                    line = f"[그림 {fig['n']}: {fig['caption']}]"
                    blocks = [*blocks[:-1], (f"{blocks[-1][0]}\n{line}", blocks[-1][1])] if blocks else [(line, "")]
            out.append(_Page(int(p["page"]), blocks, figures))
        return out
    except (ValueError, KeyError, TypeError):
        raise EnrichError("인식 결과를 읽지 못했습니다. 다시 시도해 주세요", 502) from None


def _topic_key(title: str) -> str:
    return "".join(title.split()).casefold()


def _merge_layout(prev: dict[str, Any] | None, pages: Sequence[_Page]) -> dict[str, Any] | None:
    """쪽 묶음 결과를 정리 정보(그림 자리, 주제별 정리본)에 더한다. 새 dict를 돌려준다(JSON 칸은 제자리 수정을 모름).

    주제가 하나도 없는 결과(12/2 전 꼴)는 정리본을 만들지 않는다. 이름이 같은 주제(띄어쓰기·대소문자 무시)는 한 묶음.
    """
    figures = [dict(f) for f in (prev or {}).get("figures") or []]
    topics = [{"title": t["title"], "parts": [dict(x) for x in t["parts"]]} for t in (prev or {}).get("topics") or []]
    index = {_topic_key(t["title"]): t for t in topics}
    for p in pages:
        figures += [{"page": p.page, **f} for f in p.figures]
        if not any(topic for _, topic in p.blocks):
            continue
        for text, topic in p.blocks:
            title = topic or OTHER_TOPIC
            t = index.get(_topic_key(title))
            if t is None:
                if len(topics) >= MAX_TOPICS:
                    title = OTHER_TOPIC
                    t = index.get(_topic_key(title))
                if t is None:
                    t = {"title": title, "parts": []}
                    topics.append(t)
                    index[_topic_key(title)] = t
            parts = t["parts"]
            if parts and parts[-1]["page"] == p.page:
                parts[-1]["text"] = f"{parts[-1]['text']}\n{text}"
            else:
                parts.append({"page": p.page, "text": text})
    if not figures and not topics:
        return None
    return {"figures": figures, "topics": topics}


def run_handwriting_step(session: Session, user: User, file: File, client: LlmClient, reader: Reader, *,
                         limits: EnrichLimits, upload_limit: int, image_copy: bytes | None = None,
                         now: datetime | None = None) -> FileText:
    """필기 인식을 한 걸음(사진 한 장 또는 PDF 쪽 묶음 하나) 한다. 다 되면 본문을 바꾸고 분류가 열려 있으면 다시 분류한다.

    image_copy: 브라우저가 줄인 사진 사본(JPEG). 원본이 크거나 HEIC여도 이것으로 읽는다.
    """
    now = now or utcnow()
    ft = _text_row(session, file)
    if ft.enrich_kind != "handwriting" or ft.enrich_status not in ("pending", "running", "failed", "skipped"):
        raise EnrichError("필기 인식을 할 차례가 아닙니다", 409)
    suffix = PurePath(file.filename).suffix.lower()
    is_image = suffix in IMAGE_TYPES or suffix in HEIC_SUFFIXES
    if ft.enrich_status in ("failed", "skipped"):
        if ft.enrich_status == "skipped" and not (is_image and image_copy):
            raise EnrichError(ft.enrich_error or "이 파일은 읽지 못합니다", 422)
        ft.enrich_status = "pending"
    dictionary = course_dictionary(session, user.id, file.course_id, file.id)
    hint = _hint_terms(dictionary)

    if is_image:
        if image_copy is not None:
            if len(image_copy) > MAX_IMAGE_BYTES:
                raise EnrichError("줄인 사진도 너무 큽니다", 413)
            attachment = LlmAttachment("image", "image/jpeg", image_copy)
        else:
            if suffix in HEIC_SUFFIXES:
                raise EnrichError("HEIC 사진은 화면에서 줄인 사본이 필요합니다", 422)
            data = reader(file, upload_limit)
            if len(data) > MAX_IMAGE_BYTES:
                raise EnrichError("사진이 커서 화면에서 줄인 사본이 필요합니다", 413)
            attachment = LlmAttachment("image", IMAGE_TYPES[suffix], data)
        first = last = 1
        chunk_pages = 1
        input_max = 6_000
    else:
        data = reader(file, upload_limit)
        total = ft.enrich_pages_total or min(_pdf_pages(data) or 0, limits.max_pages)
        if total <= 0:
            raise EnrichError("PDF를 열지 못했습니다", 422)
        ft.enrich_pages_total = total
        start = ft.enrich_pages_done or 0
        if start >= total:
            return _finish_handwriting(session, user, file, ft, client.model, dictionary, now)
        chunk, chunk_pages = _pdf_chunk(data, start, total)
        attachment = LlmAttachment("pdf", "application/pdf", chunk)
        first, last = start + 1, start + chunk_pages
        input_max = 6_000 * chunk_pages

    row = _reserve(session, user, client, FEATURE_OCR, input_max + len(hint) + 1_000, OCR_MAX_OUTPUT, limits)
    ft = _text_row(session, file)  # 예약 commit 뒤 다시 읽는다
    known = [str(t["title"]) for t in (ft.enrich_layout or {}).get("topics") or []][:MAX_TOPICS]
    prompt = _ocr_prompt(first, last, hint, image=is_image, known_topics=known)
    try:
        result = call_llm(session, client, feature=FEATURE_OCR, user_id=user.id, prompt=prompt,
                          system=_OCR_SYSTEM, max_output_tokens=OCR_MAX_OUTPUT, json_schema=_ocr_schema(is_image),
                          effort="low", attachments=[attachment])
    except LlmError as exc:
        _release(session, row)
        ft = _text_row(session, file)
        ft.enrich_status = "failed"
        ft.enrich_error = _llm_message(exc)
        session.commit()
        raise EnrichError(ft.enrich_error, 502) from None
    _release(session, row)
    ft = _text_row(session, file)
    pages = _parse_pages(result.text, with_figures=is_image)
    if is_image:  # 사진은 한 쪽이다. 쪽 번호를 1로 맞춰야 화면이 그림 자리를 찾는다
        for p in pages:
            p.page = 1
    pages.sort(key=lambda p: p.page)
    body = "\n".join(f"--- {p.page}쪽 ---\n{p.text}" if not is_image else p.text for p in pages)
    ft.enrich_partial = (ft.enrich_partial + "\n" if ft.enrich_partial else "") + body
    ft.enrich_layout = _merge_layout(ft.enrich_layout, pages)
    ft.enrich_pages_done = (ft.enrich_pages_done or 0) + chunk_pages
    ft.enrich_model = result.model
    ft.enrich_status = "running"
    if is_image or ft.enrich_pages_done >= (ft.enrich_pages_total or 0):
        return _finish_handwriting(session, user, file, ft, result.model, dictionary, now)
    session.commit()
    return ft


def _llm_message(exc: LlmError) -> str:
    if isinstance(exc, LlmRefusedError):
        return "AI가 이 파일을 처리하지 않았습니다(안전 기준)"
    if isinstance(exc, LlmTruncatedError):
        return "결과가 너무 길어 잘렸습니다. 쪽을 나눠 다시 시도해 주세요"
    return "AI 호출에 실패했습니다. 잠시 뒤 다시 시도해 주세요"


def _finish_handwriting(session: Session, user: User, file: File, ft: FileText, model: str | None,
                        dictionary: dict[str, int], now: datetime) -> FileText:
    text = ft.enrich_partial or ""
    fixed, corrections = correct_text(text, dictionary) if dictionary else (text, [])
    _set_text(ft, fixed)
    if ft.enrich_layout and dictionary:  # 정리본도 본문과 같은 사전으로 고친다(고친 기록은 본문 것 하나만 남긴다)
        layout = dict(ft.enrich_layout)
        layout["topics"] = [{"title": t["title"], "parts": [{"page": x["page"], "text": correct_text(x["text"], dictionary)[0]}
                                                            for x in t["parts"]]} for t in layout.get("topics") or []]
        ft.enrich_layout = layout
    ft.method = ft.method if ft.method != "none" else "ocr"
    ft.corrections = [c.as_dict() for c in corrections] or None
    ft.enrich_status = "done"
    ft.enrich_error = None
    ft.enrich_partial = None
    ft.enriched_at = now
    ft.enrich_model = model
    session.commit()
    _reclassify_if_open(session, user, file, now)
    return ft


def _reclassify_if_open(session: Session, user: User, file: File, now: datetime) -> None:
    """과목을 못 찾았고 아직 사용자가 판단하지 않은 파일이면, 새 본문으로 다시 분류해 제안을 바꾼다.

    M2: 그 파일의 분류 기록(제안)을 새 제안으로 고친다. 사용자가 아직 판단하지 않았으므로 확정 전 제안이 바뀌는 것뿐이다.
    사용자가 이미 과목에 넣었거나 판단한 파일은 건드리지 않는다.
    """
    if file.course_id is not None:
        return
    event = session.scalars(
        sa.select(ClassificationEvent).where(ClassificationEvent.file_id == file.id)
        .order_by(ClassificationEvent.created_at.desc()).limit(1)
    ).first()
    if event is None or event.decided_at is not None:
        return
    try:
        from app.domain.classify import BatchFile, classify_batch
        from app.domain.classify.loader import load_candidates, load_prior_files

        ft = _text_row(session, file)
        candidates, tfidf = load_candidates(session, user.id, now)
        batch = [BatchFile(file.filename, ft.text, file.modified_at or file.created_at, None, file.size_bytes or 0)]
        prior = load_prior_files(session, user.id, batch)
        suggestion = classify_batch(batch, candidates, tfidf, prior)[0]
    except Exception:  # 다시 분류는 덤이다. 실패해도 인식 결과는 남긴다
        logger.exception("필기 인식 뒤 다시 분류하지 못했습니다")
        session.rollback()
        return
    if suggestion.course_id is None:
        return
    course = session.get(Course, suggestion.course_id)
    if course is None or course.user_id != user.id:
        return
    file.course_id = course.id
    file.term_id = course.term_id
    file.week_no = suggestion.week_no
    event.suggested_course_id = course.id
    event.suggested_week = suggestion.week_no
    event.confidence = suggestion.confidence
    session.commit()


# --- 빈칸 추측 --------------------------------------------------------------------------------------------------------

_BLANK_PATTERN = re.compile(re.escape(BLANK_MARK) + r"|_{3,}|\(\s{2,}\)|\[\s{2,}\]")

_BLANK_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "index": {"type": "integer"},
                    "guess": {"type": "string"},
                    "confidence": {"type": "string", "enum": ["high", "mid", "low"]},
                    "basis": {"type": "string"},
                },
                "required": ["index", "guess", "confidence", "basis"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["items"],
    "additionalProperties": False,
}


def blank_contexts(text: str, limit: int = MAX_BLANKS) -> list[str]:
    out: list[str] = []
    for m in _BLANK_PATTERN.finditer(text):
        a, b = max(0, m.start() - 90), min(len(text), m.end() + 90)
        out.append(text[a:m.start()] + "【?】" + text[m.end():b])
        if len(out) >= limit:
            break
    return out


def guess_blanks(session: Session, user: User, file: File, client: LlmClient, *, limits: EnrichLimits) -> list[dict[str, object]]:
    """비어 있는 빈칸을 AI가 추측한다. 결과는 blank_guesses에만 두고 본문은 바꾸지 않는다(11/26 기본값)."""
    ft = _text_row(session, file)
    contexts = blank_contexts(ft.text or "")
    if not contexts:
        raise EnrichError("비어 있는 빈칸을 찾지 못했습니다", 422)
    dictionary = course_dictionary(session, user.id, file.course_id, file.id)
    numbered = "\n".join(f"[{i}] {c}" for i, c in enumerate(contexts))
    # 11/28 스테이징 실측: "확신이 없으면 비워 두라"고 하자 쉬운 빈칸(원형 큐에서 배열 끝 다음)도 비워 돌려줬다.
    # 늘 가장 그럴듯한 답을 내게 하고 확신 정도를 따로 받아 화면에 함께 보인다
    prompt = (
        "아래는 대학 강의 자료에서 비어 있는 빈칸이 든 부분입니다. 【?】 자리에 들어갈 가장 그럴듯한 말을 하나씩 적어 주세요.\n"
        "- index에는 대괄호 안 번호를 그대로 적습니다. guess는 빈칸에 들어갈 말만 짧게 적습니다.\n"
        "- confidence: 자료의 앞뒤 내용으로 거의 확실하면 high, 일반적인 전공 지식으로 추측했으면 mid, 근거가 약하면 low\n"
        "- basis: 왜 그렇게 봤는지 한 문장. ⟦손글씨: …⟧는 학생이 손으로 쓴 부분입니다.\n"
        f"- 이 과목 자료에 자주 나오는 낱말: {_hint_terms(dictionary)}\n\n"
        f"자료 앞부분(참고):\n{(ft.text or '')[:1500]}\n\n빈칸:\n{numbered}"
    )
    row = _reserve(session, user, client, FEATURE_BLANKS, len(prompt) + 500, BLANKS_MAX_OUTPUT, limits)
    try:
        result = call_llm(session, client, feature=FEATURE_BLANKS, user_id=user.id, prompt=prompt,
                          max_output_tokens=BLANKS_MAX_OUTPUT, json_schema=_BLANK_SCHEMA, effort="low")
    except LlmError as exc:
        _release(session, row)
        raise EnrichError(_llm_message(exc), 502) from None
    _release(session, row)
    try:
        items = json.loads(result.text)["items"]
    except (ValueError, KeyError, TypeError):
        raise EnrichError("추측 결과를 읽지 못했습니다", 502) from None
    guesses: list[dict[str, object]] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        i = it.get("index")
        guess = str(it.get("guess") or "").strip()[:80]
        confidence = it.get("confidence") if it.get("confidence") in ("high", "mid", "low") else "low"
        if isinstance(i, int) and 0 <= i < len(contexts) and guess:
            guesses.append({"context": contexts[i], "guess": guess, "confidence": confidence,
                            "basis": str(it.get("basis") or "")[:200]})
    ft = _text_row(session, file)
    ft.blank_guesses = guesses
    session.commit()
    if not guesses:
        logger.warning("빈칸 추측 결과가 비었습니다(빈칸 %d곳, 응답 항목 %d개)", len(contexts), len(items))
    return guesses


# --- 녹음 전사본과 출제 암시 -------------------------------------------------------------------------------------------

_HIGHLIGHT_SYSTEM = ("너는 대학 강의 녹음 전사본에서 교수님이 시험이나 중요성을 강조한 곳을 가려내는 도구다. "
                     "전사본에 없는 내용을 지어내지 않는다.")

_HIGHLIGHT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "integer"},
                    "importance": {"type": "string", "enum": ["high", "mid", "low", "skip"]},
                    "corrected": {"type": "string"},
                    "reason": {"type": "string"},
                    "concept": {"type": "string"},
                },
                "required": ["id", "importance", "corrected", "reason", "concept"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["items"],
    "additionalProperties": False,
}


def _rule_reason(c: Candidate) -> str:
    parts: list[str] = []
    if c.cues:
        parts.append("교수님이 " + ", ".join(f"'{q}'" for q in c.cues[:3]) + " 라고 말한 곳")
    if c.repeated:
        parts.append("강의 중 자주 반복된 " + ", ".join(c.repeated[:3]))
    return " / ".join(parts) or "강조 표현"


def _highlight_prompt(cands: Sequence[Candidate], hint: str) -> str:
    rows = "\n".join(
        json.dumps({"id": i, "time": format_time(c.start_sec), "text": c.context, "cues": c.cues}, ensure_ascii=False)
        for i, c in enumerate(cands)
    )
    return (
        "아래는 강의 녹음 전사본에서 강조 표현으로 고른 구간입니다. 구간마다 판단해 주세요.\n"
        "- importance: 시험에 나올 가능성이 높다고 교수님이 말했으면 high, 중요하다고 했으면 mid, "
        "시험에 안 나오거나 참고만 하라고 했으면 low, 강조가 아니면 skip\n"
        "- corrected: 그 구간의 핵심 문장을 전사 오타만 고쳐 적습니다(내용을 더하지 않음)\n"
        "- reason: 왜 그렇게 봤는지 한 문장. 교수님 말을 근거로\n"
        "- concept: 다루는 개념 이름 하나(짧게)\n"
        f"- 이 과목 자료에 자주 나오는 낱말(오타 교정 참고용): {hint}\n\n{rows}"
    )


def mark_transcript(session: Session, user: User, file: File, *, media_name: str | None, media_seconds: float | None,
                    client: LlmClient | None, limits: EnrichLimits, now: datetime | None = None) -> tuple[FileText, list[LectureHighlight], str | None]:
    """올린 글자 파일을 강의 녹음 전사본으로 표시하고, 사전 교정과 출제 암시 카드를 만든다.

    client가 없거나 상한에 걸리면 규칙 카드만 만들고 그 이유를 돌려준다(세 번째 값).
    """
    now = now or utcnow()
    ft = _text_row(session, file)
    if not (ft.text or "").strip():
        raise EnrichError("글자가 없는 파일입니다", 422)
    ft.enrich_kind = "transcript"
    ft.enrich_status = "done"
    ft.enrich_error = None
    ft.enriched_at = now
    if media_name:
        ft.media_name = media_name.strip()[:255]
    if media_seconds is not None and media_seconds >= 0:
        ft.media_seconds = float(media_seconds)
    dictionary = course_dictionary(session, user.id, file.course_id, file.id)
    if dictionary and ft.corrections is None:
        fixed, corrections = correct_text(ft.text, dictionary)
        if corrections:
            _set_text(ft, fixed)
            ft.corrections = [c.as_dict() for c in corrections]
    if client is not None:
        # 11/28 최재원 결정: 본문 전체를 AI로 한 번 더 고친다(짧은 전공 낱말 오타). 조각마다 화면이 /transcript/step을 부르고,
        # 다 고치면 출제 암시 카드를 AI로 다시 만든다. 그동안은 규칙 카드를 먼저 보인다
        chunks = transcript_chunks(ft.text or "")
        ft.enrich_status = "pending"
        ft.enrich_pages_done = 0
        ft.enrich_pages_total = len(chunks)
        ft.enrich_partial = None
        session.commit()
        cards, _ = build_highlights(session, user, file, None, limits=limits, dictionary=dictionary)
        return _text_row(session, file), cards, "AI가 전사본 오타를 고치는 중입니다. 다 고치면 출제 암시 카드를 다시 만듭니다"
    session.commit()
    cards, note = build_highlights(session, user, file, client, limits=limits, dictionary=dictionary)
    return _text_row(session, file), cards, note


# --- 전사본 본문 AI 교정(11/28 최재원 결정) ------------------------------------------------------------------------

FEATURE_TRANSCRIPT = "enrich.transcript"
TRANSCRIPT_CHUNK_CHARS = 3_000  # 한 번에 고치는 글자 수(정한 값). 출력도 비슷한 길이라 300초 안에 넉넉히 끝나게
TRANSCRIPT_MAX_OUTPUT = 8_000
_STAMP = re.compile(r"^\s*\[(?:\d{1,2}:)?\d{1,2}:\d{2}(?:\.\d+)?\]\s*")

_TRANSCRIPT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "lines": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"i": {"type": "integer"}, "text": {"type": "string"}},
                "required": ["i", "text"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["lines"],
    "additionalProperties": False,
}


def transcript_chunks(text: str, size: int | None = None) -> list[list[str]]:
    """줄을 나누지 않고 size(기본 TRANSCRIPT_CHUNK_CHARS) 글자 안팎으로 묶는다. 빈 전사본도 조각 하나."""
    size = size or TRANSCRIPT_CHUNK_CHARS
    chunks: list[list[str]] = [[]]
    count = 0
    for line in text.splitlines():
        if chunks[-1] and count + len(line) > size:
            chunks.append([])
            count = 0
        chunks[-1].append(line)
        count += len(line) + 1
    return chunks


def _fix_line(original: str, proposed: str) -> str:
    """AI가 고친 줄을 받아들일지. 시각 표시는 늘 원래 것을 쓰고, 길이가 크게 달라지면(내용을 더하거나 뺐다고 봄) 원래 줄."""
    stamp = _STAMP.match(original)
    head = stamp.group(0) if stamp else ""
    body = original[len(head):]
    new = _STAMP.sub("", proposed.strip()) if head else proposed.strip()
    if not new or not body.strip():
        return original
    if not 0.6 <= len(new) / max(1, len(body)) <= 1.5:
        return original
    return head + new


def _word_changes(before: str, after: str) -> list[tuple[str, str]]:
    import difflib

    a, b = before.split(), after.split()
    out: list[tuple[str, str]] = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes():
        if op == "replace" and i2 - i1 <= 3 and j2 - j1 <= 3:
            out.append((" ".join(a[i1:i2]), " ".join(b[j1:j2])))
    return out


def run_transcript_step(session: Session, user: User, file: File, client: LlmClient, *, limits: EnrichLimits,
                        now: datetime | None = None) -> tuple[FileText, list[LectureHighlight], str | None]:
    """전사본 본문 AI 교정 한 걸음(조각 하나). 다 되면 본문을 바꾸고 출제 암시 카드를 AI로 다시 만든다."""
    now = now or utcnow()
    ft = _text_row(session, file)
    if ft.enrich_kind != "transcript" or ft.enrich_status not in ("pending", "running", "failed"):
        raise EnrichError("전사본을 고칠 차례가 아닙니다", 409)
    chunks = transcript_chunks(ft.text or "")
    total = len(chunks)
    done = min(ft.enrich_pages_done or 0, total)
    if ft.enrich_status == "failed":
        done = 0
        ft.enrich_partial = None
    ft.enrich_pages_total = total
    if done < total:
        lines = chunks[done]
        dictionary = course_dictionary(session, user.id, file.course_id, file.id)
        numbered = "\n".join(json.dumps({"i": i, "text": ln}, ensure_ascii=False) for i, ln in enumerate(lines))
        prompt = (
            "아래는 대학 강의 녹음을 기계가 자동으로 받아 적은 글의 일부입니다. 줄마다 받아 적기 오타만 고쳐 주세요.\n"
            "- 잘못 들은 전공 낱말을 바로잡습니다(예: 스탭 → 스택, 귤 → 큐, '오 일' → O(1)). 띄어쓰기도 고칩니다.\n"
            "- 내용을 더하거나 빼거나 요약하지 않습니다. 말투도 그대로 둡니다. 줄 번호 i와 줄 수를 바꾸지 않습니다.\n"
            "- [mm:ss] 같은 시각 표시는 그대로 둡니다. 고칠 것이 없으면 원래 줄을 그대로 돌려줍니다.\n"
            f"- 이 과목 자료에 자주 나오는 낱말: {_hint_terms(dictionary)}\n\n{numbered}"
        )
        row = _reserve(session, user, client, FEATURE_TRANSCRIPT, len(prompt) + 500, TRANSCRIPT_MAX_OUTPUT, limits)
        try:
            result = call_llm(session, client, feature=FEATURE_TRANSCRIPT, user_id=user.id, prompt=prompt,
                              max_output_tokens=TRANSCRIPT_MAX_OUTPUT, json_schema=_TRANSCRIPT_SCHEMA, effort="low")
        except LlmError as exc:
            _release(session, row)
            ft = _text_row(session, file)
            ft.enrich_status = "failed"
            ft.enrich_error = _llm_message(exc)
            session.commit()
            raise EnrichError(ft.enrich_error, 502) from None
        _release(session, row)
        try:
            proposed = {int(x["i"]): str(x["text"]) for x in json.loads(result.text)["lines"] if isinstance(x, dict)}
        except (ValueError, KeyError, TypeError):
            proposed = {}  # 읽지 못하면 이 조각은 원래대로 둔다(돈을 낸 다른 조각까지 버리지 않게)
        fixed = [_fix_line(ln, proposed[i]) if i in proposed else ln for i, ln in enumerate(lines)]
        ft = _text_row(session, file)
        piece = "\n".join(fixed)
        ft.enrich_partial = piece if ft.enrich_partial is None else f"{ft.enrich_partial}\n{piece}"
        ft.enrich_pages_done = done + 1
        ft.enrich_model = result.model
        ft.enrich_status = "running"
        session.commit()
        if done + 1 < total:
            return ft, [], None
    # 다 고침: 본문을 바꾸고(처음 본문은 original_text에 남아 있음) 바뀐 낱말을 교정 기록에 더한 뒤 카드를 다시 만든다
    ft = _text_row(session, file)
    before = ft.text or ""
    after = ft.enrich_partial if ft.enrich_partial is not None else before
    changes: dict[tuple[str, str], int] = {}
    for b_line, a_line in zip(before.splitlines(), after.splitlines(), strict=False):
        for pair in _word_changes(b_line, a_line):
            changes[pair] = changes.get(pair, 0) + 1
    if after != before:
        keep = ft.corrections or []
        _set_text(ft, after)
        ft.corrections = keep + [{"from": a, "to": b, "count": n, "by": "ai"} for (a, b), n in
                                 sorted(changes.items(), key=lambda kv: -kv[1])[:80]]
    ft.enrich_status = "done"
    ft.enrich_error = None
    ft.enrich_partial = None
    ft.enriched_at = now
    session.commit()
    cards, note = build_highlights(session, user, file, client, limits=limits)
    return _text_row(session, file), cards, note


def build_highlights(session: Session, user: User, file: File, client: LlmClient | None, *, limits: EnrichLimits,
                     dictionary: dict[str, int] | None = None) -> tuple[list[LectureHighlight], str | None]:
    ft = _text_row(session, file)
    if dictionary is None:
        dictionary = course_dictionary(session, user.id, file.course_id, file.id)
    sentences = parse_transcript(ft.text or "")
    cands = find_candidates(sentences, dictionary=dictionary)
    decided: dict[int, dict[str, Any]] = {}
    method = "rule"
    note: str | None = None
    if cands and client is not None:
        hint = _hint_terms(dictionary)
        prompt = _highlight_prompt(cands, hint)
        try:
            row = _reserve(session, user, client, FEATURE_HIGHLIGHTS, len(prompt) + 1_000, HIGHLIGHT_MAX_OUTPUT, limits)
        except EnrichError as exc:
            note = f"{exc.message}. 강조 표현 규칙으로만 골랐습니다"
        else:
            try:
                result = call_llm(session, client, feature=FEATURE_HIGHLIGHTS, user_id=user.id, prompt=prompt,
                                  system=_HIGHLIGHT_SYSTEM, max_output_tokens=HIGHLIGHT_MAX_OUTPUT,
                                  json_schema=_HIGHLIGHT_SCHEMA, effort="low")
                for it in json.loads(result.text).get("items", []):
                    if isinstance(it, dict) and isinstance(it.get("id"), int) and 0 <= it["id"] < len(cands):
                        decided[it["id"]] = it
                if decided:
                    method = "ai"
                else:  # 답이 비면 후보를 모두 버리지 않고 규칙 카드를 남긴다
                    note = "AI가 판단을 돌려주지 않아 강조 표현 규칙으로만 골랐습니다"
            except LlmError as exc:
                note = f"{_llm_message(exc)}. 강조 표현 규칙으로만 골랐습니다"
            except (ValueError, TypeError, AttributeError):
                note = "AI 결과를 읽지 못해 강조 표현 규칙으로만 골랐습니다"
            finally:
                _release(session, row)
    elif client is None:
        note = "AI가 꺼져 있어 강조 표현 규칙으로만 골랐습니다"
    session.execute(sa.delete(LectureHighlight).where(LectureHighlight.file_id == file.id))
    cards: list[LectureHighlight] = []
    for i, c in enumerate(cands):
        it = decided.get(i) if method == "ai" else None
        if method == "ai" and it is None:
            continue  # AI가 답하지 않은 후보는 뺀다(강조가 아니라고 본 것과 같음)
        importance = str(it["importance"]) if it else c.importance
        if importance == "skip":
            continue
        if importance not in ("high", "mid", "low"):
            importance = c.importance
        card = LectureHighlight(
            user_id=user.id, file_id=file.id, position=c.position, start_sec=c.start_sec, importance=importance,
            quote=c.quote, corrected=(str(it["corrected"]).strip()[:400] or None) if it else None,
            reason=(str(it["reason"]).strip()[:300] if it and str(it["reason"]).strip() else _rule_reason(c)),
            concept=(str(it["concept"]).strip()[:120] or None) if it else (c.repeated[0] if c.repeated else None),
            cues=list(c.cues), method=method,
        )
        session.add(card)
        cards.append(card)
    session.commit()
    return cards, note


# --- 개념과 연관 자료 -------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Related:
    file_id: uuid.UUID
    filename: str
    course_id: uuid.UUID | None
    course_name: str | None
    term_name: str | None
    week_no: int | None
    shared: list[str]
    score: float
    earlier: bool  # 지금 파일보다 앞선 학기의 자료인가


def _corpus(session: Session, user_id: uuid.UUID) -> list[tuple[File, FileText]]:
    return list(session.execute(
        sa.select(File, FileText).join(FileText, FileText.file_id == File.id)
        .where(File.user_id == user_id, File.superseded_by_id.is_(None))
    ).all())


def ensure_concepts(session: Session, user_id: uuid.UUID) -> tuple[dict[uuid.UUID, list[str]], dict[str, int], dict[str, str]]:
    """그 사용자의 파일마다 핵심 개념을 채운다(비어 있는 것만). (파일 → 개념, 개념 → 파일 수, 영어 → 한글 짝)."""
    rows = _corpus(session, user_id)
    pairs = bilingual_pairs(ft.text or "" for _, ft in rows)
    doc_freq: Counter[str] = Counter()
    for _, ft in rows:
        doc_freq.update({pairs.get(t, t) for t in tokenize(ft.text or "")})
    n = len(rows)
    changed = False
    out: dict[uuid.UUID, list[str]] = {}
    for f, ft in rows:
        if ft.concepts is None or ft.concepts_method != CONCEPTS_VERSION:  # 규칙이 바뀌면 다시 뽑는다
            ft.concepts = concepts_of(ft.text or "", doc_freq, n, pairs=pairs) if (ft.text or "").strip() else []
            ft.concepts_method = CONCEPTS_VERSION
            changed = True
        out[f.id] = list(ft.concepts or [])
    if changed:
        session.commit()
    concept_df: Counter[str] = Counter(c for cs in out.values() for c in set(cs))
    return out, dict(concept_df), pairs


def related_files(session: Session, user: User, file: File, *, limit: int = 6) -> list[Related]:
    """개념이 겹치는 다른 파일. 다른 과목·앞선 학기 자료에 가중치를 더 준다(지난 학기 자료를 꺼내 보는 것이 목적)."""
    concepts, concept_df, _ = ensure_concepts(session, user.id)
    mine = {c for c in concepts.get(file.id, []) if c not in GENERIC_CONCEPTS}  # 11/28 전에 저장된 개념에도 흔한 말 거르기 적용
    if not mine:
        return []
    n = max(1, len(concepts))
    files = {f.id: f for f, _ in _corpus(session, user.id)}
    courses = {c.id: c for c in session.scalars(sa.select(Course).where(Course.user_id == user.id)).all()}
    terms = {t.id: t for t in session.scalars(sa.select(Term).where(Term.user_id == user.id)).all()}
    my_term = terms.get(file.term_id) if file.term_id else None
    kinds = _assignment_ids(session, files.values())
    scored: list[Related] = []
    for fid, cs in concepts.items():
        if fid == file.id or fid not in files:
            continue
        other = files[fid]
        shared = _shared_concepts(mine, cs, concept_df)
        if shared is None:
            continue
        other_course = other.course_id is not None and other.course_id != file.course_id
        if other_course and file.id in kinds and fid in kinds and len(shared) < 3:
            # 다른 과목 과제물끼리는 양식 낱말(보고서·제출·결과 등)만 겹치는 일이 많다(12/6 김민성: CAD와 운영체제 과제물이 이어짐)
            continue
        score = sum(math.log((1 + n) / (1 + concept_df.get(c, 0))) + 1.0 for c in shared)
        if other.course_id is not None and other.course_id == file.course_id:
            score *= 0.6  # 같은 과목 자료는 과목 화면에서 이미 보인다
        other_term = terms.get(other.term_id) if other.term_id else None
        earlier = bool(my_term and other_term and other_term.sort_key < my_term.sort_key)
        if earlier:
            score *= 1.3
        course = courses.get(other.course_id) if other.course_id else None
        scored.append(Related(fid, other.filename, other.course_id, course.name if course else None,
                              other_term.name if other_term else None, other.week_no, shared[:5], round(score, 3), earlier))
    scored.sort(key=lambda r: (-r.score, r.filename))
    return scored[:limit]


def _shared_concepts(mine: set[str], theirs: Sequence[str], concept_df: dict[str, int]) -> list[str] | None:
    """두 파일이 연관이라 할 만큼 겹치는 개념(드문 것부터). 흔한 개념 하나만 겹치면 None."""
    shared = sorted(mine & set(theirs), key=lambda c: (concept_df.get(c, 0), c))
    if not shared:
        return None
    if len(shared) < 2 and concept_df.get(shared[0], 0) > 3:
        return None  # 흔한 개념 하나만 겹치면 연관이라 하기 어렵다
    return shared


def _assignment_ids(session: Session, files: Iterable[File]) -> set[uuid.UUID]:
    from app.domain.services.material_kind import kinds_for

    return {fid for fid, k in kinds_for(session, files).items() if k.kind == MaterialKind.ASSIGNMENT}


@dataclass
class CourseOverlap:
    course_id: uuid.UUID
    course_name: str
    term_id: uuid.UUID | None
    shared: list[str]  # 여러 자료 쌍에서 겹친 개념(자주 겹친 것부터 5개)
    pair_count: int  # 개념이 겹치는 자료 쌍 수
    examples: list[tuple[uuid.UUID, str, uuid.UUID, str]]  # (이 과목 자료, 이름, 상대 과목 자료, 이름) 2개까지


COURSE_OVERLAP_MIN_PAIRS = 2  # 자료 한 쌍만 겹치면 우연일 수 있다


def course_overlaps(session: Session, user: User, course: Course, *, exclude: Iterable[uuid.UUID] = (),
                    limit: int = 4) -> list[CourseOverlap]:
    """이 과목 강의 자료와 개념이 겹치는 다른 강의 과목(12/6 김민성: 이번 학기 과목끼리도 잇기).

    교육과정표에 없는 관계(3차원 기계지능과 컴퓨터그래픽스처럼)를 자료 내용으로 찾는다. 과제물은 양식 낱말이 겹쳐
    잘못 잇기 쉬워 양쪽 모두 뺀다. 파일 쌍마다 related_files와 같은 기준으로 겹침을 보고, 쌍이 2개 이상인 과목만 낸다.
    """
    concepts, concept_df, _ = ensure_concepts(session, user.id)
    files = {f.id: f for f, _ in _corpus(session, user.id)}
    skip = set(exclude) | {course.id}
    others = {c.id: c for c in session.scalars(
        sa.select(Course).where(Course.user_id == user.id, Course.kind == CourseKind.LECTURE)).all() if c.id not in skip}
    assignments = _assignment_ids(session, files.values())

    def usable(f: File) -> list[str]:
        if f.id in assignments:
            return []
        return [c for c in concepts.get(f.id, []) if c not in GENERIC_CONCEPTS]

    mine = [(f, set(cs)) for f in files.values() if f.course_id == course.id and (cs := usable(f))]
    if not mine:
        return []
    found: dict[uuid.UUID, list[tuple[float, File, File, list[str]]]] = {}
    n = max(1, len(concepts))
    for other in files.values():
        if other.course_id not in others:
            continue
        theirs = usable(other)
        if not theirs:
            continue
        for f, cs in mine:
            shared = _shared_concepts(cs, theirs, concept_df)
            if shared is None:
                continue
            score = sum(math.log((1 + n) / (1 + concept_df.get(c, 0))) + 1.0 for c in shared)
            found.setdefault(other.course_id, []).append((score, f, other, shared))
    out: list[tuple[float, CourseOverlap]] = []
    for cid, pairs in found.items():
        if len(pairs) < COURSE_OVERLAP_MIN_PAIRS:
            continue
        pairs.sort(key=lambda p: (-p[0], p[1].filename, p[2].filename))
        counts: Counter[str] = Counter(c for _, _, _, shared in pairs for c in shared)
        shared = [c for c, _ in sorted(counts.items(), key=lambda kv: (-kv[1], concept_df.get(kv[0], 0), kv[0]))[:5]]
        examples: list[tuple[uuid.UUID, str, uuid.UUID, str]] = []
        used: set[uuid.UUID] = set()
        for _, a, b, _ in pairs:  # 예시는 서로 다른 자료로
            if a.id in used or b.id in used:
                continue
            examples.append((a.id, a.filename, b.id, b.filename))
            used |= {a.id, b.id}
            if len(examples) == 2:
                break
        c = others[cid]
        out.append((sum(p[0] for p in pairs), CourseOverlap(cid, c.name, c.term_id, shared, len(pairs), examples)))
    out.sort(key=lambda x: (-x[0], x[1].course_name))
    return [o for _, o in out[:limit]]


def expand_query_terms(session: Session, user_id: uuid.UUID, words: Sequence[str]) -> dict[str, list[str]]:
    """검색 낱말마다 같은 개념의 다른 말(스택 ↔ stack). 그 사용자 자료의 '한글(영어)' 꼴에서 찾은 짝만 쓴다."""
    rows = session.execute(
        sa.select(FileText.text).join(File, File.id == FileText.file_id)
        .where(File.user_id == user_id, File.superseded_by_id.is_(None))
    ).scalars().all()
    pairs = bilingual_pairs(t or "" for t in rows)
    reverse: dict[str, list[str]] = {}
    for en, ko in pairs.items():
        reverse.setdefault(ko, []).append(en)
    out: dict[str, list[str]] = {}
    for w in words:
        key = w.lower()
        alts = ([pairs[key]] if key in pairs else []) + reverse.get(w, [])
        alts = [a for a in dict.fromkeys(alts) if a.lower() != key]
        if alts:
            out[w] = alts
    return out
