"""과목 통합 노트(단권화). 12/4 김범수 교수님 면담과 최재원 선택(docs/meeting-2026-12-04.md 8절, docs/course-notes.md).

과목 하나의 시험 범위(중간까지, 기말까지) 자료를 하나의 정리 노트로 합친다.

1. 근거 문단 자르기(자체 구현, 비용 없음): 범위 안 파일의 글(과목 화면·글 내보내기와 같은 파일 범위)을 짧은 문단으로 자르고
   번호(E1, E2, …)를 붙인다. 문단마다 종류(강의 자료·필기·과제·그 밖, 녹음 출제 암시), 주차, 파일, 쪽(필기 인식 결과만),
   녹음 시각, 출제 암시 중요도, 필기 강조 여부를 단다. 녹음 전사본은 출제 암시 카드와 본문 앞부분을 쓴다.
2. 노트 쓰기(Claude): 그 번호만 인용해 단원별 문단을 쓰게 한다. 자료가 많으면 주차 묶음으로 나눠 요청마다 한 묶음씩
   쓰고(배포 함수 300초 상한), 같은 이름의 단원은 합친다.
3. 검사와 표시(자체 구현): 없는 번호는 버린다. 근거가 하나도 남지 않은 문단은 '근거 없음'으로 표시한다.
   '녹음에서 강조'(출제 암시 높음·중간을 인용)와 '필기로 더해짐, 강의 자료에 없음'(필기만 인용)은 서버가 근거로 정한다.

'다시 쓰기'는 사용자가 고친 문단과 붙여 넣은·직접 쓴 문단을 남기고 AI 문단만 새로 쓴다.
"""

from __future__ import annotations

import json
import logging
import math
import re
import uuid
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.domain.enrich.transcript import format_time
from app.domain.models import (
    Course,
    CourseNote,
    LectureHighlight,
    MaterialKind,
    NoteBlock,
    NoteSection,
    Term,
    User,
    utcnow,
)
from app.domain.services.enrich import EnrichError, EnrichLimits, _llm_message, _release, _reserve
from app.domain.services.ai_usage import call_llm
from app.domain.services.material_kind import kinds_for
from app.domain.services.text_export import _collect, _describe, _Item
from app.integrations.llm.base import LlmClient, LlmError

logger = logging.getLogger(__name__)

# 하루 횟수는 파일 처리(enrich.*)와 같이 센다(ENRICH_DAILY)
FEATURE_NOTE = "enrich.note"

SCOPES = ("midterm", "final", "all")
SCOPE_LABEL = {"midterm": "중간까지", "final": "기말까지", "all": "전체"}
# 기본 범위: 8주차를 중간고사 주로 보고 앞뒤로 나눈다(정한 값, 사용자가 고친다)
DEFAULT_RANGE = {"midterm": (1, 7), "final": (9, 16)}
MAX_WEEK = 30

PIECE_CHARS = 700  # 근거 문단 하나의 글자 수 상한(정한 값). 인용 단위라 짧게
FILE_CHARS = 12_000  # 파일 하나에서 쓰는 글자 수 상한(정한 값). 큰 강의안 하나가 노트를 채우지 않게
TRANSCRIPT_CHARS = 6_000  # 녹음 전사본 본문에서 쓰는 글자 수(출제 암시 카드는 따로 모두)
CALL_CHARS = 60_000  # 한 번 부를 때 보내는 근거 글자 수 상한(정한 값)
TOTAL_CHARS = 300_000  # 범위 전체 근거 글자 수 상한(정한 값, 다섯 번 부름까지)
MAX_OUTPUT = 12_000
MAX_SECTIONS = 40
MAX_BLOCK_CHARS = 1_500  # 문단 하나 글자 수 상한(AI·붙여넣기·직접 고침 모두)

KIND_OF = {MaterialKind.LECTURE: "lecture", MaterialKind.NOTE: "note", MaterialKind.ASSIGNMENT: "assignment",
           MaterialKind.OTHER: "other"}
KIND_LABEL = {"lecture": "강의 자료", "note": "필기", "assignment": "과제", "other": "그 밖", "recording": "녹음 출제 암시"}
IMPORTANCE = {"high": "높음", "mid": "중간", "low": "낮음"}

_PAGE_MARK = re.compile(r"^---\s*(\d+)쪽\s*---\s*$", re.M)
_EMPH = "⟦강조:"


class NoteError(Exception):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status = status


@dataclass
class Evidence:
    eid: str
    kind: str  # lecture | note | assignment | other | recording
    file_id: str
    filename: str
    week: int | None
    text: str
    page: int | None = None
    time: str | None = None
    importance: str | None = None
    emphasis: bool = False

    def source(self) -> dict[str, Any]:
        out: dict[str, Any] = {"kind": self.kind, "file_id": self.file_id, "filename": self.filename, "week": self.week}
        if self.page is not None:
            out["page"] = self.page
        if self.time:
            out["time"] = self.time
        if self.importance:
            out["importance"] = self.importance
        if self.emphasis:
            out["emphasis"] = True
        return out


# --- 범위 ------------------------------------------------------------------------------------------------------------

def scopes_for(course: Course) -> tuple[str, ...]:
    return ("all",) if course.is_user_made else ("midterm", "final")


def get_or_create(session: Session, user: User, course: Course, scope: str) -> CourseNote:
    if scope not in scopes_for(course):
        raise NoteError("이 과목에는 그런 노트 범위가 없습니다", 404)
    note = session.scalar(sa.select(CourseNote).where(CourseNote.user_id == user.id, CourseNote.course_id == course.id,
                                                      CourseNote.scope == scope))
    if note is None:
        lo, hi = DEFAULT_RANGE.get(scope, (None, None))
        note = CourseNote(user_id=user.id, course_id=course.id, scope=scope, week_from=lo, week_to=hi, status="empty")
        session.add(note)
        session.flush()
    return note


def set_range(session: Session, note: CourseNote, week_from: int, week_to: int) -> CourseNote:
    if note.scope == "all":
        raise NoteError("주차가 없는 과목입니다", 400)
    if not (1 <= week_from <= week_to <= MAX_WEEK):
        raise NoteError(f"주차는 1부터 {MAX_WEEK}까지, 시작이 끝보다 늦을 수 없습니다", 422)
    if note.status == "writing":
        raise NoteError("노트를 쓰는 중에는 범위를 바꿀 수 없습니다", 409)
    note.week_from, note.week_to = week_from, week_to
    session.commit()
    return note


def _in_range(note: CourseNote, week: int | None) -> bool:
    if note.scope == "all":
        return True
    if week is None or note.week_from is None or note.week_to is None:
        return False
    return note.week_from <= week <= note.week_to


# --- 근거 문단 자르기 -------------------------------------------------------------------------------------------------

def _pieces(text: str) -> list[str]:
    """빈 줄로 나눈 문단을 PIECE_CHARS 안으로 모으고, 긴 문단은 줄 단위로 끊는다."""
    out: list[str] = []
    buf = ""
    for para in re.split(r"\n\s*\n", text):
        para = para.strip()
        if not para:
            continue
        lines = [para] if len(para) <= PIECE_CHARS else para.splitlines()
        for ln in lines:
            ln = ln.strip()
            while len(ln) > PIECE_CHARS:
                if buf:
                    out.append(buf)
                    buf = ""
                out.append(ln[:PIECE_CHARS])
                ln = ln[PIECE_CHARS:]
            if not ln:
                continue
            if buf and len(buf) + len(ln) + 1 > PIECE_CHARS:
                out.append(buf)
                buf = ""
            buf = f"{buf}\n{ln}" if buf else ln
    if buf:
        out.append(buf)
    return out


def _paged(text: str) -> list[tuple[int | None, str]]:
    """필기 인식 결과의 '--- N쪽 ---'으로 쪽을 나눈다. 표시가 없으면 쪽 없음 하나."""
    marks = list(_PAGE_MARK.finditer(text))
    if not marks:
        return [(None, text)]
    out: list[tuple[int | None, str]] = []
    if text[:marks[0].start()].strip():
        out.append((None, text[:marks[0].start()]))
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        out.append((int(m.group(1)), text[m.end():end]))
    return out


def _range_items(session: Session, user: User, course: Course, note: CourseNote) -> tuple[list[_Item], int]:
    """범위 안 파일(과목 화면·글 내보내기와 같은 파일 범위)과 주차가 없어 넣지 못한 파일 수."""
    items = _collect(session, user, course)
    inside = [it for it in items if _in_range(note, it.week_no)]
    undated = 0 if note.scope == "all" else sum(1 for it in items if it.week_no is None)
    return inside, undated


def collect_evidence(session: Session, user: User, course: Course, note: CourseNote) -> tuple[list[Evidence], list[list[Any]]]:
    """범위 안 근거 문단과, 읽은 파일 목록([[파일 id, 글자 수]]). 순서는 주차, 같은 주차는 올린 순서."""
    items, _ = _range_items(session, user, course, note)
    for it in items:
        _describe(it)
    kinds = kinds_for(session, [it.file for it in items])
    cards: dict[uuid.UUID, list[LectureHighlight]] = {}
    t_ids = [it.file.id for it in items if it.ft is not None and it.ft.enrich_kind == "transcript"]
    if t_ids:
        for h in session.scalars(sa.select(LectureHighlight).where(LectureHighlight.file_id.in_(t_ids))
                                 .order_by(LectureHighlight.position)).all():
            if h.verdict != "disagree":
                cards.setdefault(h.file_id, []).append(h)
    out: list[Evidence] = []
    seen: list[list[Any]] = []
    total = 0

    def add(**kw: Any) -> None:
        nonlocal total
        out.append(Evidence(eid=f"E{len(out) + 1}", **kw))
        total += len(kw["text"])

    for it in items:
        if not it.body:
            continue
        f = it.file
        seen.append([str(f.id), it.ft.char_count if it.ft is not None else 0])
        if total >= TOTAL_CHARS:
            continue
        base = {"file_id": str(f.id), "filename": f.filename, "week": it.week_no}
        kind = KIND_OF.get(kinds[f.id].kind, "other") if f.id in kinds else "other"
        if it.ft is not None and it.ft.enrich_kind == "transcript":
            for h in cards.get(f.id, []):
                sentence = " ".join((h.corrected or h.quote).split())
                if h.concept:
                    sentence += f" (개념: {h.concept})"
                add(kind="recording", text=sentence[:PIECE_CHARS], time=format_time(h.start_sec) or None,
                    importance=h.importance, **base)
            used = 0
            for piece in _pieces(it.body):
                if used >= TRANSCRIPT_CHARS:
                    break
                stamp = re.match(r"\s*\[((?:\d{1,2}:)?\d{1,2}:\d{2})", piece)
                add(kind="lecture", text=piece, time=stamp.group(1) if stamp else None, **base)
                used += len(piece)
            continue
        used = 0
        for page, chunk in _paged(it.body) if (it.ft is not None and it.ft.enrich_kind == "handwriting") else [(None, it.body)]:
            for piece in _pieces(chunk):
                if used >= FILE_CHARS:
                    break
                add(kind=kind, text=piece, page=page, emphasis=_EMPH in piece, **base)
                used += len(piece)
    return out, seen


def plan_groups(evidence: Sequence[Evidence]) -> list[list[str]]:
    """주차 단위로 모아 CALL_CHARS 안의 묶음으로 나눈다. 한 주차가 넘치면 그 주차를 쪼갠다."""
    by_week: list[tuple[int | None, list[Evidence]]] = []
    for e in evidence:
        if by_week and by_week[-1][0] == e.week:
            by_week[-1][1].append(e)
        else:
            by_week.append((e.week, [e]))
    groups: list[list[str]] = []
    cur: list[str] = []
    size = 0
    for _, evs in by_week:
        week_size = sum(len(e.text) for e in evs)
        if cur and size + week_size > CALL_CHARS:
            groups.append(cur)
            cur, size = [], 0
        for e in evs:
            if cur and size + len(e.text) > CALL_CHARS:
                groups.append(cur)
                cur, size = [], 0
            cur.append(e.eid)
            size += len(e.text)
    if cur:
        groups.append(cur)
    return groups


# --- 쓰기 ------------------------------------------------------------------------------------------------------------

_SYSTEM = ("너는 대학생이 시험 공부에 쓸 과목 통합 노트를 쓰는 도구다. 주어진 근거 문단에 있는 내용만 쓰고, "
           "근거에 없는 사실을 지어내지 않는다.")

_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "sections": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "blocks": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "text": {"type": "string"},
                                "sources": {"type": "array", "items": {"type": "string"}},
                                "see_also": {"type": "array", "items": {"type": "string"}},
                                "builds_on": {"type": "array", "items": {"type": "string"}},
                            },
                            "required": ["text", "sources", "see_also", "builds_on"],
                            "additionalProperties": False,
                        },
                    },
                },
                "required": ["title", "blocks"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["sections"],
    "additionalProperties": False,
}


def _ev_line(e: Evidence) -> str:
    row: dict[str, Any] = {"id": e.eid, "kind": KIND_LABEL[e.kind], "week": e.week, "file": e.filename}
    if e.page is not None:
        row["page"] = e.page
    if e.time:
        row["time"] = e.time
    if e.importance:
        row["importance"] = IMPORTANCE.get(e.importance, e.importance)
    if e.emphasis:
        row["emphasis"] = "있음"
    row["text"] = e.text
    return json.dumps(row, ensure_ascii=False)


def _prompt(note: CourseNote, course_name: str, evs: Sequence[Evidence], earlier_titles: Sequence[str],
            prior: Sequence[dict[str, Any]]) -> str:
    scope = SCOPE_LABEL.get(note.scope, note.scope)
    span = f" {note.week_from}~{note.week_to}주" if note.week_from is not None else ""
    lines = [
        f"과목 '{course_name}'의 '{scope}{span}' 시험 공부용 통합 노트를 씁니다. 아래 근거 문단만 써서 단원별로 정리해 주세요.",
        "- 단원(title)은 개념이나 주제 단위로 짧게(20자 안). 주차 단위로 나누지 않습니다. 여러 주에 걸친 주제는 한 단원입니다.",
        "- 단원마다 문단(blocks) 1~6개. 문단 하나는 2~4문장의 한국어로, 시험 공부에 필요한 핵심을 정리합니다.",
        "- 문단마다 sources에 그 문단의 근거 id(E…)를 하나 이상 적습니다. 근거에 없는 내용은 쓰지 않습니다.",
        "- kind가 '녹음 출제 암시'이고 중요도가 높음·중간인 근거는 반드시 다루고 그 id를 인용합니다.",
        "- kind가 '필기'인 근거에만 있는 내용(강의 자료에 없는 것)도 빠뜨리지 않습니다. 학생이 수업 중에 더 적은 내용입니다.",
        "- ⟦손글씨: …⟧는 손으로 쓴 글, ⟦강조: …⟧는 형광펜·밑줄 등으로 강조한 곳입니다. 노트 본문에는 이 표시를 쓰지 않습니다.",
        "- emphasis가 '있음'인 근거(학생이 필기에 강조 표시한 곳)는 빠뜨리지 않고 다루고 그 id를 인용합니다.",
        "- 과제 자료는 개념 이해에 도움이 될 때만 씁니다. 수업 안내, 출석, 인사 같은 내용은 뺍니다.",
        "- see_also는 아래 '앞 범위 노트 단원'과 이어지는 내용일 때 그 id(M…)를 적고, 없으면 빈 목록입니다.",
        "- builds_on은 이 노트에서 앞에 나온 단원(앞 묶음에서 쓴 단원 포함)에서 설명한 개념을 이어 쓰는 문단일 때 그 단원 이름을 "
        "그대로 적고, 없으면 빈 목록입니다. 앞 단원에서 이미 설명한 개념은 길게 되풀이하지 않습니다. 자기 단원 이름은 적지 않습니다.",
    ]
    if earlier_titles:
        lines.append("- 앞 묶음에서 이미 쓴 단원 이름(같은 주제면 같은 이름을 씁니다): " + ", ".join(earlier_titles[:60]))
    if prior:
        lines.append("\n앞 범위 노트 단원:")
        lines += [json.dumps(p, ensure_ascii=False) for p in prior]
    lines.append("\n근거 문단:")
    lines += [_ev_line(e) for e in evs]
    return "\n".join(lines)


def _prior_sections(session: Session, note: CourseNote) -> list[dict[str, Any]]:
    """기말 노트가 가리킬 수 있는 중간 노트 단원(M1, M2, …)."""
    if note.scope != "final":
        return []
    mid = session.scalar(sa.select(CourseNote).where(CourseNote.user_id == note.user_id, CourseNote.course_id == note.course_id,
                                                     CourseNote.scope == "midterm"))
    if mid is None:
        return []
    rows = session.scalars(sa.select(NoteSection).where(NoteSection.note_id == mid.id).order_by(NoteSection.position)).all()
    out = []
    for i, s in enumerate(rows[:MAX_SECTIONS]):
        weeks = f"{s.week_from}~{s.week_to}주" if s.week_from is not None and s.week_to != s.week_from else (
            f"{s.week_from}주" if s.week_from is not None else "")
        out.append({"id": f"M{i + 1}", "title": s.title, "weeks": weeks, "section_id": str(s.id),
                    "week_from": s.week_from, "week_to": s.week_to})
    return out


def start(session: Session, user: User, course: Course, note: CourseNote, *, can_call: bool) -> CourseNote:
    """쓰기(또는 다시 쓰기)를 시작한다. 근거를 모아 계획을 세우고, 첫 묶음은 step이 쓴다."""
    if not can_call:
        raise NoteError("AI가 꺼져 있어 노트를 쓸 수 없습니다", 503)
    if note.status == "writing" and note.plan:
        return note  # 이미 쓰는 중이면 이어 쓴다
    evidence, seen = collect_evidence(session, user, course, note)
    if not evidence:
        raise NoteError("이 범위에 글이 있는 자료가 없습니다. 자료를 올리거나 범위를 넓혀 주세요", 422)
    groups = plan_groups(evidence)
    note.plan = {"evidence": [asdict(e) for e in evidence], "groups": groups, "sections": [], "seen": seen}
    note.steps_done = 0
    note.steps_total = len(groups)
    note.status = "writing"
    note.error = None
    session.commit()
    return note


def step(session: Session, user: User, course: Course, note: CourseNote, client: LlmClient, *,
         limits: EnrichLimits) -> CourseNote:
    """묶음 하나를 쓴다. 마지막 묶음이면 단원을 합쳐 저장한다."""
    if note.status != "writing" or not note.plan:
        raise NoteError("쓰는 중인 노트가 없습니다", 409)
    plan = dict(note.plan)
    evidence = {e["eid"]: Evidence(**e) for e in plan["evidence"]}
    groups: list[list[str]] = plan["groups"]
    done = note.steps_done
    if done < len(groups):
        evs = [evidence[eid] for eid in groups[done] if eid in evidence]
        earlier = [s["title"] for s in plan["sections"]]
        prior = _prior_sections(session, note)
        prompt = _prompt(note, course.name, evs, earlier, [{k: p[k] for k in ("id", "title", "weeks")} for p in prior])
        try:
            row = _reserve(session, user, client, FEATURE_NOTE, len(prompt) + 1_000, MAX_OUTPUT, limits)
        except EnrichError as exc:
            note.status = "failed"
            note.error = exc.message[:200]
            session.commit()
            raise NoteError(exc.message, exc.status) from None
        try:
            result = call_llm(session, client, feature=FEATURE_NOTE, user_id=user.id, prompt=prompt, system=_SYSTEM,
                              max_output_tokens=MAX_OUTPUT, json_schema=_SCHEMA, effort="low")
        except LlmError as exc:
            _release(session, row)
            note = session.get(CourseNote, note.id)
            assert note is not None
            note.status = "failed"
            note.error = _llm_message(exc)[:200]
            session.commit()
            raise NoteError(note.error, 502) from None
        _release(session, row)
        try:
            got = json.loads(result.text)["sections"]
            if not isinstance(got, list):
                raise TypeError
        except (ValueError, KeyError, TypeError):
            got = []
            logger.warning("통합 노트 결과를 읽지 못함(묶음 %d)", done + 1)
        allowed = set(groups[done])
        prior_ids = {p["id"]: p for p in prior}
        sections = [dict(s) for s in plan["sections"]]
        for s in got:
            if not isinstance(s, dict):
                continue
            title = " ".join(str(s.get("title") or "").split())[:60] or "기타"
            key = _key(title)
            # 12/5 같은 노트 안 앞 단원 참고: 이 단원보다 앞에 생긴 단원 이름만 받는다(자기 단원 제외)
            before = {_key(x["title"]): x["title"] for x in sections if _key(x["title"]) != key}
            blocks = []
            for b in s.get("blocks") or []:
                if not isinstance(b, dict):
                    continue
                text = str(b.get("text") or "").strip()[:MAX_BLOCK_CHARS]
                if not text:
                    continue
                cites = [c for c in dict.fromkeys(str(x).strip() for x in b.get("sources") or []) if c in allowed]
                see = [prior_ids[str(x).strip()] for x in b.get("see_also") or [] if str(x).strip() in prior_ids]
                prev = [before[k] for k in dict.fromkeys(_key(str(x)) for x in b.get("builds_on") or []) if k in before][:3]
                blocks.append({"text": text, "sources": cites, "prev": prev,
                               "refs": [{**{k: p[k] for k in ("section_id", "title", "week_from", "week_to")},
                                         "scope": "midterm"} for p in see]})
            if not blocks:
                continue
            match = next((x for x in sections if _key(x["title"]) == key), None)
            if match is None and len(sections) < MAX_SECTIONS:
                sections.append({"title": title, "blocks": blocks})
            elif match is not None:
                match["blocks"] = [*match["blocks"], *blocks]
            else:
                other = next((x for x in sections if x["title"] == "기타"), None)
                if other is None:
                    sections[-1]["blocks"] = [*sections[-1]["blocks"], *blocks]
                else:
                    other["blocks"] = [*other["blocks"], *blocks]
        plan["sections"] = sections
        note = session.get(CourseNote, note.id)
        assert note is not None
        note.plan = plan
        note.steps_done = done + 1
        note.model = result.model
        session.commit()
        if done + 1 < len(groups):
            return note
    _finish(session, note, evidence)
    return note


def _key(title: str) -> str:
    return "".join(title.split()).casefold()


def _same_ref(sec: NoteSection, scope: str) -> dict[str, Any]:
    return {"section_id": str(sec.id), "title": sec.title, "week_from": sec.week_from, "week_to": sec.week_to, "scope": scope}


def emphasis_badges(sources: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """12/5 '필기에서 강조': 필기 인식이 형광펜·밑줄 등을 ⟦강조⟧로 표시한 근거를 인용한 문단(서버가 근거로 정함)."""
    marked = [s for s in sources if s.get("emphasis")]
    if not marked:
        return []
    return [{"kind": "note_emphasis", "weeks": sorted({s["week"] for s in marked if s.get("week") is not None})}]


def shown_badges(block: NoteBlock) -> list[dict[str, Any]]:
    """저장된 표시에 '필기에서 강조'가 없으면 출처로 더한다(12/5 전에 쓴 노트도 다시 쓰지 않고 보이게)."""
    badges = list(block.badges or [])
    if block.origin == "ai" and not any(b.get("kind") == "note_emphasis" for b in badges):
        extra = emphasis_badges(block.sources or [])
        if extra:
            at = 1 if badges and badges[0].get("kind") == "recording" else 0
            badges[at:at] = extra
    return badges


def badges_for(sources: Sequence[dict[str, Any]], *, range_has_lecture: bool) -> list[dict[str, Any]]:
    kinds = {s.get("kind") for s in sources}
    out: list[dict[str, Any]] = []
    rec = [s.get("importance") for s in sources if s.get("kind") == "recording" and s.get("importance") in ("high", "mid")]
    if rec:
        out.append({"kind": "recording", "importance": "high" if "high" in rec else "mid"})
    out += emphasis_badges(sources)
    if "note" in kinds and not kinds & {"lecture", "recording"} and range_has_lecture:
        weeks = sorted({s["week"] for s in sources if s.get("kind") == "note" and s.get("week") is not None})
        out.append({"kind": "note_only", "weeks": weeks})
    if not sources:
        out.append({"kind": "no_source"})
    return out


def _finish(session: Session, note: CourseNote, evidence: dict[str, Evidence]) -> None:
    """받은 단원을 저장한다. 고친·붙여 넣은·직접 쓴 문단은 같은 이름의 새 단원으로 옮기고 나머지 옛 문단은 지운다."""
    plan = note.plan or {}
    range_has_lecture = any(e.kind in ("lecture", "recording") for e in evidence.values())
    old_sections = list(session.scalars(sa.select(NoteSection).where(NoteSection.note_id == note.id)
                                        .order_by(NoteSection.position)).all())
    old_ids = [s.id for s in old_sections]
    kept: list[tuple[str, NoteBlock]] = []
    if old_ids:
        title_of = {s.id: s.title for s in old_sections}
        for b in session.scalars(sa.select(NoteBlock).where(NoteBlock.section_id.in_(old_ids))
                                 .order_by(NoteBlock.position)).all():
            if b.origin != "ai" or b.edited:
                kept.append((title_of[b.section_id], b))
    new_sections: dict[str, NoteSection] = {}
    counts: dict[uuid.UUID, int] = {}
    for pos, s in enumerate(plan.get("sections") or []):
        sec = NoteSection(note_id=note.id, position=pos, title=s["title"])
        session.add(sec)
        session.flush()
        new_sections[_key(s["title"])] = sec
        weeks: list[int] = []
        for i, b in enumerate(s["blocks"]):
            sources = [evidence[c].source() for c in b["sources"] if c in evidence]
            weeks += [x["week"] for x in sources if x.get("week") is not None]
            same = [_same_ref(new_sections[_key(t)], note.scope) for t in b.get("prev") or []
                    if _key(t) in new_sections and new_sections[_key(t)].id != sec.id]
            session.add(NoteBlock(section_id=sec.id, position=i, text=b["text"], origin="ai", edited=False,
                                  sources=sources, badges=badges_for(sources, range_has_lecture=range_has_lecture),
                                  refs=[*(b.get("refs") or []), *same]))
        counts[sec.id] = len(s["blocks"])
        if weeks:
            sec.week_from, sec.week_to = min(weeks), max(weeks)
    for title, b in kept:
        sec = new_sections.get(_key(title))
        if sec is None:
            sec = NoteSection(note_id=note.id, position=len(new_sections), title=title)
            session.add(sec)
            session.flush()
            new_sections[_key(title)] = sec
            counts[sec.id] = 0
        # 남긴 문단의 같은 노트 참고는 옛 단원을 가리키므로 같은 이름의 새 단원으로 옮긴다(없으면 뺀다)
        if any(r.get("scope") == note.scope for r in b.refs or []):
            moved = [r for r in b.refs or [] if r.get("scope") != note.scope]
            for r in b.refs or []:
                target = new_sections.get(_key(str(r.get("title") or ""))) if r.get("scope") == note.scope else None
                if target is not None and target.id != sec.id:
                    moved.append(_same_ref(target, note.scope))
            b.refs = moved
        b.section_id = sec.id
        b.position = counts[sec.id]
        counts[sec.id] += 1
    session.flush()
    if old_ids:
        keep_ids = [b.id for _, b in kept]
        session.execute(sa.delete(NoteBlock).where(NoteBlock.section_id.in_(old_ids),
                                                   NoteBlock.id.notin_(keep_ids) if keep_ids else sa.true()))
        session.execute(sa.delete(NoteSection).where(NoteSection.id.in_(old_ids)))
    note.source_files = plan.get("seen") or []
    note.plan = None
    note.status = "done"
    note.error = None
    note.written_at = utcnow()
    session.commit()


# --- 고치기 ----------------------------------------------------------------------------------------------------------

def edit_block(session: Session, block: NoteBlock, text: str) -> NoteBlock:
    text = text.strip()
    if not text:
        raise NoteError("빈 문단은 저장할 수 없습니다. 지우려면 지우기를 눌러 주세요", 422)
    block.text = text[:MAX_BLOCK_CHARS]
    if block.origin == "ai":
        block.edited = True
    session.commit()
    return block


def add_block(session: Session, section: NoteSection, text: str, origin: str, now: datetime | None = None) -> NoteBlock:
    text = text.strip()
    if not text:
        raise NoteError("붙여 넣을 글이 비어 있습니다", 422)
    if origin not in ("pasted", "user"):
        raise NoteError("문단 종류가 맞지 않습니다", 422)
    now = now or utcnow()
    pos = (session.scalar(sa.select(sa.func.max(NoteBlock.position)).where(NoteBlock.section_id == section.id)) or -1) + 1
    sources = [{"kind": "external_ai", "at": now.date().isoformat()}] if origin == "pasted" else []
    block = NoteBlock(section_id=section.id, position=pos, text=text[:MAX_BLOCK_CHARS], origin=origin, edited=False,
                      sources=sources, badges=[], refs=[])
    session.add(block)
    session.commit()
    return block


def delete_block(session: Session, block: NoteBlock) -> None:
    session.delete(block)
    session.commit()


# --- 읽기 ------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class NoteState:
    note: CourseNote
    sections: list[tuple[NoteSection, list[NoteBlock]]]
    files_in_range: int  # 글이 있는 범위 안 파일 수
    stale: int  # 쓴 뒤로 새로 들어왔거나 글이 바뀐 범위 안 파일 수(쓴 적이 없으면 0)
    undated: int  # 주차가 없어 넣지 못한 파일 수


def state(session: Session, user: User, course: Course, note: CourseNote) -> NoteState:
    items, undated = _range_items(session, user, course, note)
    current = {(str(it.file.id), it.ft.char_count) for it in items if it.ft is not None and (it.ft.text or "").strip()}
    stale = 0
    if note.written_at is not None:
        before = {(str(f), int(n)) for f, n in (note.source_files or [])}
        stale = len(current - before)
    secs = list(session.scalars(sa.select(NoteSection).where(NoteSection.note_id == note.id).order_by(NoteSection.position)).all())
    blocks: dict[uuid.UUID, list[NoteBlock]] = {s.id: [] for s in secs}
    if secs:
        for b in session.scalars(sa.select(NoteBlock).where(NoteBlock.section_id.in_(list(blocks)))
                                 .order_by(NoteBlock.position, NoteBlock.created_at)).all():
            blocks[b.section_id].append(b)
    return NoteState(note=note, sections=[(s, blocks[s.id]) for s in secs], files_in_range=len(current), stale=stale,
                     undated=undated)


# --- 지난 학기 비슷한 자료(12/5 박해용 의견: 노트에는 넣지 않고 단원 옆에 작게) ------------------------------------------

EARLIER_PER_SECTION = 2


def earlier_materials(session: Session, user: User, course: Course, st: NoteState) -> dict[str, list[dict[str, Any]]]:
    """단원마다, 앞선 학기 다른 과목 자료 가운데 그 단원과 개념이 겹치는 것(파일 연관 자료와 같은 개념 뽑기, 비용 없음).

    단원의 개념 = 단원 문단이 인용한 파일의 핵심 개념 가운데 단원 글에 실제로 나오는 것. 한 파일은 노트 전체에서 한 번만 보인다.
    """
    from app.domain.services.enrich import GENERIC_CONCEPTS, _corpus, ensure_concepts

    term = session.get(Term, course.term_id) if course.term_id else None
    if term is None or not st.sections:
        return {}
    concepts, concept_df, _ = ensure_concepts(session, user.id)
    n = max(1, len(concepts))
    terms = {t.id: t for t in session.scalars(sa.select(Term).where(Term.user_id == user.id)).all()}
    names = {c.id: c.name for c in session.scalars(sa.select(Course).where(Course.user_id == user.id)).all()}
    past = [f for f, _ in _corpus(session, user.id)
            if f.course_id is not None and f.course_id != course.id and f.term_id in terms
            and terms[f.term_id].sort_key < term.sort_key and concepts.get(f.id)]
    if not past:
        return {}
    shown: set[uuid.UUID] = set()
    out: dict[str, list[dict[str, Any]]] = {}
    for sec, blocks in st.sections:
        text = " ".join([sec.title, *(b.text for b in blocks)]).casefold()
        cited: list[uuid.UUID] = []
        for b in blocks:
            for src in b.sources or []:
                try:
                    fid = uuid.UUID(str(src.get("file_id")))
                except ValueError:
                    continue
                if fid not in cited:
                    cited.append(fid)
        mine = {c for fid in cited for c in concepts.get(fid, []) if c not in GENERIC_CONCEPTS and c.casefold() in text}
        if not mine:
            continue
        scored = []
        for f in past:
            if f.id in shown:
                continue
            shared = sorted(mine & set(concepts[f.id]), key=lambda c: concept_df.get(c, 0))
            if not shared or (len(shared) < 2 and concept_df.get(shared[0], 0) > 3):
                continue  # 흔한 개념 하나만 겹치면 연관이라 하기 어렵다(파일 연관 자료와 같은 규칙)
            score = sum(math.log((1 + n) / (1 + concept_df.get(c, 0))) + 1.0 for c in shared)
            scored.append((score, f, shared))
        scored.sort(key=lambda x: (-x[0], x[1].filename))
        picks = []
        for _, f, shared in scored[:EARLIER_PER_SECTION]:
            shown.add(f.id)
            picks.append({"file_id": str(f.id), "filename": f.filename, "course_name": names.get(f.course_id),
                          "term_name": terms[f.term_id].name, "shared": shared[:3], "from_file_id": str(cited[0])})
        if picks:
            out[str(sec.id)] = picks
    return out
