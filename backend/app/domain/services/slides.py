"""슬라이드별 보기(12/8 최재원). 이해 과목은 강의안 슬라이드를 한 장씩 띄우고, 그 밑에 그 쪽의 AI 설명·내 필기·녹음을 둔다.

- 강의안(덱): 노트가 읽는 과목 파일 중 강의 자료 종류이거나 eClass에서 받은 PDF. 주차·이름 순.
- 곁들일 글: 노트 근거와 같은 문단(course_notes.collect_evidence) 가운데 내 필기, 녹음 전사본, 녹음 출제 암시. 어느 쪽에
  붙일지는 화면이 쪽 글(pdf.js)과 견주어 정한다(음절 2-gram·영어 낱말 겹침, 비용 없음).
- AI 설명: 화면이 보는 쪽 근처(한 번에 MAX_PAGES쪽)의 쪽 글을 보내면 그 쪽 글에 있는 내용만으로 2~4문장 설명과 핵심 용어를
  쓴다. 한 번 쓴 쪽은 다시 쓰지 않는다. 하루 횟수·한 달 예산은 노트와 같이 쓴다(course_notes._ask).
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from typing import Any

import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.domain.models import Course, File, FileOrigin, MaterialKind, SlideExplanation, User
from app.domain.services import course_notes as notes
from app.integrations.llm.base import LlmClient

logger = logging.getLogger(__name__)

FEATURE = "note.slide"
MAX_PAGES = 8  # 한 번 부를 때 설명하는 쪽 수(정한 값). 보는 쪽부터 앞으로 8쪽
PAGE_CHARS = 2_500  # 쪽 글 하나에서 보내는 글자 수 상한(정한 값)
HINT_CHARS = 300  # 쪽에 붙은 녹음·필기 한 줄의 글자 수 상한
MAX_HINTS = 3
BLANK_CHARS = 15  # 이보다 글이 적은 쪽(그림만 있는 쪽)은 AI를 부르지 않는다
TEXT_CHARS = 900  # 설명 한 쪽 글자 수 상한
MAX_TERMS = 3
MAX_COMPANIONS = 800  # 화면에 보내는 곁들일 글 수 상한


@dataclass
class PageIn:
    page: int
    text: str
    hints: list[str]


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


_SYSTEM = ("너는 대학생이 강의 슬라이드를 한 장씩 넘기며 공부하도록 돕는 도구다. 각 슬라이드에 적힌 내용을 한국어로 풀어 "
           "설명한다. 슬라이드 글과 함께 준 녹음·필기 줄에 있는 내용만 쓰고, 없는 사실을 지어내지 않는다.")

_SCHEMA = {
    "type": "object",
    "properties": {"pages": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "page": {"type": "integer"},
            "text": {"type": "string"},
            "terms": {"type": "array", "items": {"type": "object", "properties": {
                "name": {"type": "string"}, "text": {"type": "string"}}, "required": ["name", "text"],
                "additionalProperties": False}},
        },
        "required": ["page", "text", "terms"],
        "additionalProperties": False,
    }}},
    "required": ["pages"],
    "additionalProperties": False,
}


def _prompt(course_name: str, filename: str, pages: list[PageIn]) -> str:
    lines = [f"과목: {course_name}", f"강의안: {filename}", "",
             "아래 슬라이드마다 설명을 써라.",
             "- text: 이 슬라이드가 말하는 것을 2~4문장으로 풀어 쓴다. 제목·목차뿐인 슬라이드는 한 문장.",
             "  슬라이드의 순서·예시·수식이 무엇을 뜻하는지 이해되게 쓰고, 영어 전공 용어는 처음에 원어를 괄호로 남긴다.",
             "  녹음 줄이 있으면 교수님이 그 슬라이드에서 강조한 점을 한 문장으로 덧붙인다.",
             f"- terms: 이 슬라이드에서 꼭 알아야 할 용어만 0~{MAX_TERMS}개(name: 용어, text: 한 줄 뜻).",
             "- 슬라이드 글이 깨졌거나 거의 없으면 text에 읽을 수 있는 만큼만 쓴다.", ""]
    for p in pages:
        lines.append(f"[{p.page}쪽]")
        lines.append(p.text[:PAGE_CHARS])
        for h in p.hints[:MAX_HINTS]:
            lines.append(f"(녹음·필기: {h[:HINT_CHARS]})")
        lines.append("")
    return "\n".join(lines)


def explain(session: Session, user: User, course: Course, file: File, pages: list[PageIn], client: LlmClient,
            limits: notes.NoteLimits) -> list[SlideExplanation]:
    """아직 설명이 없는 쪽만 쓴다. 글이 거의 없는 쪽은 빈 설명으로 남긴다(다시 부르지 않게). 상한·AI 오류는 NoteError."""
    have = {e.page for e in explanations(session, file)}
    todo = [p for p in pages if p.page not in have][:MAX_PAGES]
    blank = [p for p in todo if len(p.text.strip()) < BLANK_CHARS]
    ask = [p for p in todo if len(p.text.strip()) >= BLANK_CHARS]
    rows: list[SlideExplanation] = [SlideExplanation(user_id=user.id, file_id=file.id, page=p.page, text="", terms=[])
                                    for p in blank]
    if ask:
        got, model = notes._ask(session, user, client, FEATURE, _prompt(course.name, file.filename, ask), _SCHEMA,
                                limits, _SYSTEM)
        wanted = {p.page for p in ask}
        for item in (got or {}).get("pages", []):
            if not isinstance(item, dict) or item.get("page") not in wanted:
                continue
            wanted.discard(item["page"])
            terms: list[dict[str, str]] = []
            for t in item.get("terms") or []:
                name = notes._clean(t.get("name"), 60) if isinstance(t, dict) else ""
                if name and name.lower() not in {x["name"].lower() for x in terms} and len(terms) < MAX_TERMS:
                    terms.append({"name": name, "text": notes._clean(t.get("text"), 200)})
            rows.append(SlideExplanation(user_id=user.id, file_id=file.id, page=int(item["page"]),
                                         text=notes._clean(item.get("text"), TEXT_CHARS), terms=terms, model=model))
        if got is None:
            raise notes.NoteError("AI 설명을 읽지 못했습니다. 잠시 뒤 다시 열어 주세요", 502)
    for row in rows:
        try:
            with session.begin_nested():
                session.add(row)
        except IntegrityError:
            pass  # 다른 탭이 같은 쪽을 먼저 썼다
    session.commit()
    return explanations(session, file)
