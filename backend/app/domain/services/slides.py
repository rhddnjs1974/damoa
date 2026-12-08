"""슬라이드별 보기(12/8 최재원). 이해 과목은 강의안 슬라이드를 한 장씩 띄우고, 그 밑에 그 쪽의 AI 설명·내 필기·녹음을 둔다.

- 강의안(덱): 노트가 읽는 과목 파일 중 강의 자료 종류이거나 eClass에서 받은 PDF. 주차·이름 순.
- 곁들일 글: 노트 근거와 같은 문단(course_notes.collect_evidence) 가운데 내 필기, 녹음 전사본, 녹음 출제 암시. 어느 쪽에
  붙일지는 화면이 쪽 글(pdf.js)과 견주어 정한다(음절 2-gram·영어 낱말 겹침, 비용 없음).
- AI 설명(12/9 판 2): 화면이 보는 쪽(먼저 한 쪽, 이어 다음 몇 쪽)의 슬라이드 그림·쪽 글·앞뒤 쪽 글·붙은 녹음을 보내면,
  과외 선생님처럼 마크다운으로 풀어 쓴 설명(도식·수식 읽기, 예, 교수님 강조, 시험 포인트), 한 줄 요약, 핵심 용어를 쓴다.
  한 번 쓴 쪽은 다시 쓰지 않는다. 하루 횟수·한 달 예산은 노트와 같이 쓴다(course_notes._reserve).
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
import uuid
from dataclasses import dataclass
from typing import Any

import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.domain.models import Course, File, FileOrigin, MaterialKind, SlideExplanation, User
from app.domain.services import course_notes as notes
from app.domain.services.ai_usage import call_llm
from app.domain.services.enrich import _llm_message
from app.integrations.llm.base import LlmAttachment, LlmClient, LlmError

logger = logging.getLogger(__name__)

FEATURE = "note.slide"
MAX_PAGES = 3  # 한 번 부를 때 설명하는 쪽 수(정한 값). 12/9 길게 쓰므로 8쪽에서 줄임(보는 쪽은 화면이 한 쪽만 먼저 부름)
PAGE_CHARS = 2_500  # 쪽 글 하나에서 보내는 글자 수 상한(정한 값)
HINT_CHARS = 300  # 쪽에 붙은 녹음·필기 한 줄의 글자 수 상한
MAX_HINTS = 3
BLANK_CHARS = 15  # 이보다 글이 적은 쪽(그림만 있는 쪽)은 AI를 부르지 않는다
TEXT_CHARS = 6_000  # 설명 한 쪽 글자 수 상한(12/9 900에서 늘림)
CONTEXT_CHARS = 400  # 앞·뒤 슬라이드 글에서 보내는 글자 수
MAX_IMAGE_BYTES = 600_000  # 슬라이드 그림 한 장 상한(화면이 너비 1280 JPEG로 보냄)
IMAGE_CHARS = 6_000  # 호출 전 비용 예약에서 그림 한 장을 글자 수로 친 값(정한 값, 약 1,500토큰)
MAX_OUTPUT = 16_000
MAX_TERMS = 3
MAX_COMPANIONS = 800  # 화면에 보내는 곁들일 글 수 상한


@dataclass
class PageIn:
    page: int
    text: str
    hints: list[str]
    image: str | None = None  # 화면이 그린 슬라이드(JPEG, base64)
    before: str = ""  # 앞 슬라이드 글(흐름)
    after: str = ""  # 뒤 슬라이드 글


def is_pdf(f: File) -> bool:
    return (f.filename or "").lower().endswith(".pdf") or (f.content_type or "") == "application/pdf"


def decks(session: Session, user: User, course: Course) -> list[dict[str, Any]]:
    items, kinds = notes._note_items(session, user, course)
    out = []
    for it in items:
        f = it.file
        kind = kinds[f.id].kind if f.id in kinds else None
        if is_pdf(f) and (f.origin == FileOrigin.LMS_MATERIAL or kind == MaterialKind.LECTURE):
            out.append({"file_id": f.id, "filename": f.filename, "week_no": it.week_no})
    out.sort(key=lambda d: (d["week_no"] is None, d["week_no"] or 0, d["filename"].lower()))
    return out


def companions(session: Session, user: User, course: Course) -> list[dict[str, Any]]:
    """슬라이드 밑에 붙일 내 필기·녹음 문단. kind: note | transcript | highlight."""
    evidence, _ = notes.collect_evidence(session, user, course)
    out: list[dict[str, Any]] = []
    for e in evidence:
        if e.kind == "recording":
            kind = "highlight"
        elif e.kind == "note":
            kind = "note"
        elif e.kind == "lecture" and e.time is not None:
            kind = "transcript"  # 녹음 전사본 문단(시각이 붙은 것만. 강의안 문단은 슬라이드 자체라 뺀다)
        else:
            continue
        out.append({"kind": kind, "file_id": e.file_id, "filename": e.filename, "week": e.week, "text": e.text,
                    "time": e.time, "importance": e.importance, "page": e.page, "emphasis": e.emphasis})
        if len(out) >= MAX_COMPANIONS:
            break
    return out


def explanations(session: Session, file: File) -> list[SlideExplanation]:
    return list(session.scalars(sa.select(SlideExplanation).where(SlideExplanation.file_id == file.id)
                                .order_by(SlideExplanation.page)).all())


# 12/9 최재원 'AI 설명이 너무 부실하다. 실제 클로드로 공부할 때처럼'. 처음(12/8)은 슬라이드 글만 보고 2~4문장, 8쪽씩 한 번에 썼다.
# 이제 슬라이드 그림을 함께 보내고(도식·수식을 읽게), 배경 지식으로 풀어 설명하는 과외 선생님처럼 쓴다. 한 번에 몇 쪽만.
VERSION = 2  # 설명 방식 판. 옛 판(1) 설명은 없는 것으로 보고 다시 쓴다

_SYSTEM = (
    "너는 대학 전공 과목을 가르치는 친절하고 실력 있는 과외 선생님이다. 학생이 강의 슬라이드를 한 장씩 넘기며 공부하고 있고, "
    "너는 각 슬라이드를 학생이 Claude에게 '이 슬라이드 설명해 줘'라고 물었을 때처럼 충분히, 깊이 있게, 이해되도록 설명한다. "
    "슬라이드에 적힌 내용은 정확히 따르고, 이해에 필요한 배경·원리·예시·직관은 전공 지식으로 보충한다. "
    "확실하지 않은 사실은 지어내지 않는다. 한국어로 쓰고, 전공 용어는 처음 나올 때 원어를 괄호로 남긴다."
)

_SCHEMA = {
    "type": "object",
    "properties": {"pages": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "page": {"type": "integer"},
            "summary": {"type": "string"},
            "text": {"type": "string"},
            "terms": {"type": "array", "items": {"type": "object", "properties": {
                "name": {"type": "string"}, "text": {"type": "string"}}, "required": ["name", "text"],
                "additionalProperties": False}},
        },
        "required": ["page", "summary", "text", "terms"],
        "additionalProperties": False,
    }}},
    "required": ["pages"],
    "additionalProperties": False,
}

GUIDE = """슬라이드마다 아래처럼 써라.
- summary: 이 슬라이드의 핵심을 한 문장으로.
- text: 마크다운으로 쓴 설명. 다음 순서를 기본으로 하되 슬라이드에 맞게 고른다.
  1. 슬라이드가 말하는 내용을 차근차근 풀어 설명한다. 항목이 여러 개면 항목마다 무엇이고 왜 그런지 쓴다.
  2. 도식·그림·표가 있으면 무엇을 나타내는지, 화살표·단계의 흐름을 순서대로 읽어 준다.
  3. 수식·코드가 있으면 기호와 줄마다 무슨 뜻인지, 왜 그렇게 되는지 풀어 준다.
  4. 이해를 돕는 비유나 구체적인 예를 하나 든다(필요할 때).
  5. '### 교수님 강조'(녹음·필기 줄이 있을 때만): 교수님이 이 슬라이드에서 강조한 점과 그 까닭.
  6. '### 시험 포인트': 시험에 나올 만한 것, 헷갈리기 쉬운 점을 1~3개.
  소제목은 '###', 목록은 '- ', 강조는 '**굵게**', 수식·코드는 '`…`'만 쓴다. 표는 쓰지 않는다.
  제목·목차·인사 슬라이드는 이 강의에서 무엇을 배우는지 두세 문장으로만 쓴다.
- terms: 이 슬라이드에서 꼭 알아야 할 용어 0~3개(name: 용어, text: 한두 문장 뜻).
- 앞·뒤 슬라이드 글은 흐름을 잡는 데만 쓰고, 설명은 그 쪽 슬라이드에 집중한다."""


def _prompt(course_name: str, filename: str, pages: list[PageIn], with_images: bool) -> str:
    lines = [f"과목: {course_name}", f"강의안: {filename}", ""]
    if with_images:
        lines += [f"첨부한 이미지는 순서대로 {', '.join(f'{p.page}쪽' for p in pages)} 슬라이드다.", ""]
    lines += [GUIDE, ""]
    for p in pages:
        lines.append(f"[{p.page}쪽]")
        if p.before:
            lines.append(f"(앞 슬라이드 글: {p.before[:CONTEXT_CHARS]})")
        lines.append(p.text[:PAGE_CHARS] or "(글 없음, 이미지를 봐라)")
        if p.after:
            lines.append(f"(뒤 슬라이드 글: {p.after[:CONTEXT_CHARS]})")
        for h in p.hints[:MAX_HINTS]:
            lines.append(f"(녹음·필기: {h[:HINT_CHARS]})")
        lines.append("")
    return "\n".join(lines)


def _clean_md(text: Any, n: int) -> str:
    """마크다운 줄바꿈은 두고, 줄마다 끝 공백과 세 줄 넘는 빈 줄만 정리한다."""
    out: list[str] = []
    for line in str(text or "").replace("\r", "").split("\n"):
        line = line.rstrip()
        if not line and out and not out[-1]:
            continue
        out.append(line)
    return "\n".join(out).strip()[:n]


def _image(p: PageIn) -> LlmAttachment | None:
    if not p.image:
        return None
    try:
        data = base64.b64decode(p.image, validate=True)
    except (ValueError, binascii.Error):
        return None
    if not data or len(data) > MAX_IMAGE_BYTES or not data.startswith(b"\xff\xd8"):
        return None
    return LlmAttachment(kind="image", media_type="image/jpeg", data=data)


def current(rows: list[SlideExplanation]) -> list[SlideExplanation]:
    return [r for r in rows if (r.version or 1) >= VERSION]


def explain(session: Session, user: User, course: Course, file: File, pages: list[PageIn], client: LlmClient,
            limits: notes.NoteLimits) -> list[SlideExplanation]:
    """지금 판 설명이 없는 쪽만 쓴다. 글도 그림도 없는 쪽은 빈 설명으로 남긴다. 상한·AI 오류는 NoteError."""
    old = {e.page: e for e in explanations(session, file)}
    todo = [p for p in pages if p.page not in old or (old[p.page].version or 1) < VERSION][:MAX_PAGES]
    images = {p.page: _image(p) for p in todo}
    blank = [p for p in todo if len(p.text.strip()) < BLANK_CHARS and images[p.page] is None]
    ask = [p for p in todo if p not in blank]
    made: dict[int, dict[str, Any]] = {p.page: {"text": "", "summary": "", "terms": [], "model": None} for p in blank}
    if ask:
        attachments = [a for p in ask if (a := images[p.page]) is not None]
        prompt = _prompt(course.name, file.filename, ask, with_images=len(attachments) == len(ask))
        if len(attachments) != len(ask):
            attachments = []  # 한 쪽이라도 그림이 없으면 순서가 어긋나므로 그림 없이
        row = notes._reserve(session, user, client, FEATURE, len(prompt) + len(_SYSTEM) + IMAGE_CHARS * len(attachments),
                             limits)
        try:
            result = call_llm(session, client, feature=FEATURE, user_id=user.id, prompt=prompt, system=_SYSTEM,
                              max_output_tokens=MAX_OUTPUT, json_schema=_SCHEMA, effort="medium", attachments=attachments)
        except LlmError as exc:
            notes._release(session, row)
            raise notes.NoteError(_llm_message(exc)[:200], 502) from None
        notes._release(session, row)
        try:
            got = json.loads(result.text)
        except ValueError:
            got = None
        if not isinstance(got, dict):
            raise notes.NoteError("AI 설명을 읽지 못했습니다. 잠시 뒤 다시 열어 주세요", 502)
        wanted = {p.page for p in ask}
        for item in got.get("pages", []):
            if not isinstance(item, dict) or item.get("page") not in wanted:
                continue
            wanted.discard(item["page"])
            terms: list[dict[str, str]] = []
            for t in item.get("terms") or []:
                name = notes._clean(t.get("name"), 60) if isinstance(t, dict) else ""
                if name and name.lower() not in {x["name"].lower() for x in terms} and len(terms) < MAX_TERMS:
                    terms.append({"name": name, "text": notes._clean(t.get("text"), 300)})
            made[int(item["page"])] = {"text": _clean_md(item.get("text"), TEXT_CHARS),
                                       "summary": notes._clean(item.get("summary"), 300), "terms": terms,
                                       "model": result.model}
    for page, v in made.items():
        try:
            with session.begin_nested():
                row_ = old.get(page)
                if row_ is None:
                    row_ = SlideExplanation(user_id=user.id, file_id=file.id, page=page)
                    session.add(row_)
                row_.text, row_.summary, row_.terms, row_.model, row_.version = (
                    v["text"], v["summary"], v["terms"], v["model"], VERSION)
        except IntegrityError:
            pass  # 다른 탭이 같은 쪽을 먼저 썼다
    session.commit()
    return current(explanations(session, file))
