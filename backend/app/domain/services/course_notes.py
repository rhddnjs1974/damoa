"""과목 통합 노트(단권화). 12/4 김범수 교수님 면담과 최재원 선택(docs/meeting-2026-12-04.md 8절),
12/5 팀 회의와 최재원 선택(docs/meeting-2026-12-05.md 5절), 설명 docs/course-notes.md.

과목 하나의 자료를 학기 노트 하나로 합친다. 단원별로 주차와 상관없이 이어지는 글이고, 시험 범위(중간, 기말)는 보기 필터다.

1. 근거 문단 자르기(자체 구현, 비용 없음): 과목 파일의 글(과목 화면·글 내보내기와 같은 파일 범위)을 짧은 문단으로 자르고
   번호(E1, E2, …)와 바뀌지 않는 열쇠(파일 id:문단 번호)를 붙인다. 문단마다 종류(강의 자료·필기·과제·그 밖, 녹음 출제 암시),
   주차, 파일, 쪽(필기 인식 결과만), 녹음 시각, 출제 암시 중요도, 필기 강조 여부를 단다.
2. 처음 쓰기·전체 다시 정리(Claude): 그 번호만 인용해 단원별 문단, 단어장, 수식 모음을 쓰게 한다. 자료가 많으면 주차 묶음으로
   나눠 요청마다 한 묶음씩 쓰고(배포 함수 300초 상한), 같은 이름의 단원은 합친다.
3. 자료를 더할 때(12/5): 새로 들어왔거나 글이 바뀐 파일의 근거만 골라, AI가 기존 단원 가운데 어디에 들어갈지(없으면 새 단원)
   정한다. 그 단원만 기존 근거와 새 근거를 함께 넘겨 다시 쓴다. 다른 단원은 건드리지 않는다.
4. 검사와 표시(자체 구현): 없는 번호는 버린다. 근거가 하나도 남지 않은 문단은 '근거 없음'으로 표시하고, 근거 없는 단어장·수식은
   버린다. '녹음에서 강조', '필기에서 강조', '필기로 더해짐, 강의 자료에 없음'은 서버가 근거로 정한다.

사용자가 고친 문단(직접, AI와 대화)과 붙여 넣은·직접 쓴 문단은 다시 쓸 때 남긴다.
자동 정리: 이번 학기(또는 학기 없는 프로젝트) 과목에 새 자료가 있으면 화면이 auto를 불러 버튼 없이 시작한다. 지난 학기 과목은
자동으로 쓰지 않는다(버튼으로).
"""

from __future__ import annotations

import json
import logging
import math
import re
import uuid
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.domain.enrich.transcript import format_time
from app.domain.models import (
    AiUsageLog,
    Course,
    CourseKind,
    CourseNote,
    File,
    LectureHighlight,
    MaterialKind,
    NoteBlock,
    NoteSection,
    Term,
    User,
    utcnow,
)
from app.domain.normalize import pick_current_term
from app.domain.services.ai_usage import call_llm
from app.domain.services.enrich import _llm_message
from app.domain.services.material_kind import kinds_for
from app.domain.services.text_export import _collect, _describe, _Item
from app.integrations.llm.base import LlmClient, LlmError

logger = logging.getLogger(__name__)

# 하루 횟수는 노트끼리만 센다(12/5 '비용 걱정 덜 하기': 파일 처리 하루 횟수와 따로). 한 달 예산은 같이 쓴다
FEATURE_WRITE = "note.write"  # 처음 쓰기, 전체 다시 정리
FEATURE_ADD = "note.add"  # 자료 더하기(단원 고르기, 단원 다시 쓰기)
FEATURE_CHAT = "note.chat"  # 고른 부분을 AI와 고치기

SCOPE = "all"
OLD_SCOPES = ("midterm", "final")  # 12/4 노트(처음 열 때 학기 노트로 옮김)
RANGE_LABEL = {"midterm": "중간", "final": "기말"}
# 기본 시험 범위: 8주차를 중간고사 주로 보고 앞뒤로 나눈다(정한 값, 사용자가 고친다)
DEFAULT_RANGES = {"midterm": [1, 7], "final": [9, 16]}
MAX_WEEK = 30

PIECE_CHARS = 700  # 근거 문단 하나의 글자 수 상한(정한 값). 인용 단위라 짧게
FILE_CHARS = 12_000  # 파일 하나에서 쓰는 글자 수 상한(정한 값). 큰 강의안 하나가 노트를 채우지 않게
TRANSCRIPT_CHARS = 6_000  # 녹음 전사본 본문에서 쓰는 글자 수(출제 암시 카드는 따로 모두)
CALL_CHARS = 60_000  # 한 번 부를 때 보내는 근거 글자 수 상한(정한 값)
TOTAL_CHARS = 400_000  # 과목 전체 근거 글자 수 상한(정한 값). 학기 노트 하나라 12/4보다 크게
ROUTE_CHARS = 220  # 단원 고르기에서 근거 하나를 보여 주는 글자 수(고르기에는 앞부분이면 된다)
MAX_OUTPUT = 14_000
MAX_SECTIONS = 60
MAX_BLOCK_CHARS = 1_500  # 문단 하나 글자 수 상한(AI·붙여넣기·직접 고침 모두)
MAX_ITEMS = 3  # 단원 하나의 단어장·수식 수 상한(12/6 최재원: 단어장은 중요한 것만)
MAX_AI_BLOCKS = 4  # 단원 하나에 AI가 쓰는 문단 수 상한(12/6 박해용 "모든 ppt를 옮긴 느낌, 너무 길다" → 단원별은 두고 압축)
STEP_LEASE = timedelta(seconds=290)  # 한 요청이 쓰는 동안 잡는 자리(함수 상한 300초 안)
FAILED_PAUSE = timedelta(minutes=30)  # 실패한 뒤 자동으로 다시 시도하지 않는 시간
CHAT_HISTORY = 10  # 대화에서 앞 말을 몇 개까지 다시 넘길지

KIND_OF = {MaterialKind.LECTURE: "lecture", MaterialKind.NOTE: "note", MaterialKind.ASSIGNMENT: "assignment",
           MaterialKind.OTHER: "other", MaterialKind.SUMMARY: "note"}  # 내 요약(12/7)은 필기처럼 근거로 읽는다
KIND_LABEL = {"lecture": "강의 자료", "note": "필기", "assignment": "과제", "other": "그 밖", "recording": "녹음 출제 암시"}
IMPORTANCE = {"high": "높음", "mid": "중간", "low": "낮음"}

_PAGE_MARK = re.compile(r"^---\s*(\d+)쪽\s*---\s*$", re.M)
_EMPH = "⟦강조:"
_MARKS = re.compile(r"⟦(?:손글씨|강조|빈칸)?:?\s?|⟧")
QUOTE_CHARS = 160


class NoteError(Exception):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status = status


@dataclass(frozen=True)
class NoteLimits:
    daily: int
    monthly_budget_usd: float
    reserve_usd: float = 0.0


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
    key: str = ""  # 바뀌지 않는 열쇠: "파일 id:문단 번호"(녹음 출제 암시는 "파일 id:c번호")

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
        if self.key:
            out["key"] = self.key
        quote = " ".join(_MARKS.sub("", self.text).split())
        if quote:
            out["quote"] = quote[:QUOTE_CHARS]  # 오른쪽 출처 칸에 보일 근거 앞부분
        return out


# --- 노트 하나 ---------------------------------------------------------------------------------------------------------

def _weeks_of(course: Course) -> bool:
    return not course.is_user_made


def get_or_create(session: Session, user: User, course: Course) -> CourseNote:
    """과목의 학기 노트. 없으면 만들고, 12/4에 만든 중간·기말 노트가 있으면 이 노트로 옮긴다."""
    def find() -> CourseNote | None:
        return session.scalar(sa.select(CourseNote).where(CourseNote.user_id == user.id, CourseNote.course_id == course.id,
                                                          CourseNote.scope == SCOPE))

    note = find()
    if note is None:
        note = CourseNote(user_id=user.id, course_id=course.id, scope=SCOPE, status="empty",
                          ranges={k: list(v) for k, v in DEFAULT_RANGES.items()} if _weeks_of(course) else None)
        # 12/7: 과목을 처음 열면 노트 요청과 시험 목록 요청이 함께 와서 둘 다 만들려 한다. 늦은 쪽은 먼저 만든 노트를 쓴다
        try:
            with session.begin_nested():
                session.add(note)
                session.flush()
        except IntegrityError:
            existing = find()
            if existing is None:
                raise
            return existing
        _absorb_old(session, user, course, note)
    return note


def _absorb_old(session: Session, user: User, course: Course, note: CourseNote) -> None:
    olds = list(session.scalars(sa.select(CourseNote).where(CourseNote.user_id == user.id, CourseNote.course_id == course.id,
                                                            CourseNote.scope.in_(OLD_SCOPES))).all())
    if not olds:
        return
    olds.sort(key=lambda n: OLD_SCOPES.index(n.scope))
    ranges = dict(note.ranges or {})
    seen: dict[str, int] = {}
    pos = 0
    old_ids = {o.id for o in olds}
    for o in olds:
        if o.week_from is not None and o.week_to is not None:
            ranges[o.scope] = [o.week_from, o.week_to]
        for fid, n in o.source_files or []:
            seen[str(fid)] = int(n)
        for sec in session.scalars(sa.select(NoteSection).where(NoteSection.note_id == o.id).order_by(NoteSection.position)):
            sec.note_id = note.id
            sec.position = pos
            pos += 1
        if o.written_at is not None and (note.written_at is None or o.written_at > note.written_at):
            note.written_at = o.written_at
            note.model = o.model
    session.flush()
    secs = session.scalars(sa.select(NoteSection.id).where(NoteSection.note_id == note.id)).all()
    if secs:
        for b in session.scalars(sa.select(NoteBlock).where(NoteBlock.section_id.in_(secs))).all():
            if b.refs:
                b.refs = [{**r, "scope": SCOPE} for r in b.refs]
    note.ranges = ranges if _weeks_of(course) else None
    note.source_files = [[f, n] for f, n in seen.items()]
    note.status = "done" if note.written_at is not None else "empty"
    session.flush()
    session.execute(sa.delete(CourseNote).where(CourseNote.id.in_(old_ids)))
    session.flush()
    _sort_sections(session, note)


def set_ranges(session: Session, note: CourseNote, ranges: dict[str, list[int] | None]) -> CourseNote:
    if note.ranges is None:
        raise NoteError("주차가 없는 과목입니다", 400)
    out: dict[str, list[int]] = {}
    for k, v in ranges.items():
        if k not in RANGE_LABEL:
            raise NoteError("시험 범위 이름이 맞지 않습니다", 422)
        if v is None:
            continue
        lo, hi = int(v[0]), int(v[1])
        if not (1 <= lo <= hi <= MAX_WEEK):
            raise NoteError(f"주차는 1부터 {MAX_WEEK}까지, 시작이 끝보다 늦을 수 없습니다", 422)
        out[k] = [lo, hi]
    note.ranges = out
    session.commit()
    return note


def is_past_course(session: Session, user: User, course: Course) -> bool:
    """지난 학기 과목인지(자동으로 쓰지 않음). 학기 없는 과목(프로젝트·모음)은 지난 과목이 아니다."""
    if course.term_id is None:
        return False
    terms = list(session.scalars(sa.select(Term).where(Term.user_id == user.id)).all())
    current = pick_current_term([(t.id, t.start_at, t.end_at, t.sort_key) for t in terms], datetime.now(UTC))
    if current is None or current == course.term_id:
        return False
    mine = next((t for t in terms if t.id == course.term_id), None)
    cur = next((t for t in terms if t.id == current), None)
    return mine is not None and cur is not None and mine.sort_key < cur.sort_key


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


def _items(session: Session, user: User, course: Course) -> list[_Item]:
    """과목 파일(과목 화면·글 내보내기와 같은 파일 범위). 주차 순(주차 없는 자료는 뒤), 같은 주차는 올린 순서."""
    items = _collect(session, user, course)
    order = {id(it): i for i, it in enumerate(items)}
    return sorted(items, key=lambda it: (it.week_no is None, it.week_no or 0, order[id(it)]))


def included(file: File, kind: MaterialKind | None, course: Course) -> bool:
    """노트(요약)에 넣는 파일인지(12/8 '필요한 자료만 골라 바로 정리', 최재원 선택 '파일마다 칸 하나').

    파일에 직접 고른 값(files.note_include)이 있으면 그 값. 없으면 과제물은 과목의 '과제 포함'(기본 꺼짐)을 따르고
    (12/6 박해용 '과제물이 노트에 불필요한 영향'), 나머지는 넣는다."""
    if file.note_include is not None:
        return bool(file.note_include)
    if kind == MaterialKind.ASSIGNMENT:
        return bool(course.note_assignments)
    return True


def _note_items(session: Session, user: User, course: Course) -> tuple[list[_Item], dict[uuid.UUID, Any]]:
    """노트가 읽는 과목 파일과 그 종류. 사용자가 뺀 파일과(기본값으로는) 과제물은 뺀다(included)."""
    items = _items(session, user, course)
    kinds = kinds_for(session, [it.file for it in items])
    keep = [it for it in items if included(it.file, kinds[it.file.id].kind if it.file.id in kinds else None, course)]
    return keep, kinds


def _fingerprint(items: Sequence[_Item]) -> set[tuple[str, int]]:
    return {(str(it.file.id), it.ft.char_count) for it in items if it.ft is not None and (it.ft.text or "").strip()}


def collect_evidence(session: Session, user: User, course: Course) -> tuple[list[Evidence], list[list[Any]]]:
    """과목 근거 문단과, 읽은 파일 목록([[파일 id, 글자 수]])."""
    items, kinds = _note_items(session, user, course)
    for it in items:
        _describe(it)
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
            for n, h in enumerate(cards.get(f.id, [])):
                sentence = " ".join((h.corrected or h.quote).split())
                if h.concept:
                    sentence += f" (개념: {h.concept})"
                add(kind="recording", text=sentence[:PIECE_CHARS], time=format_time(h.start_sec) or None,
                    importance=h.importance, key=f"{f.id}:c{n}", **base)
            used = 0
            for n, piece in enumerate(_pieces(it.body)):
                if used >= TRANSCRIPT_CHARS:
                    break
                stamp = re.match(r"\s*\[((?:\d{1,2}:)?\d{1,2}:\d{2})", piece)
                add(kind="lecture", text=piece, time=stamp.group(1) if stamp else None, key=f"{f.id}:{n}", **base)
                used += len(piece)
            continue
        used = 0
        n = 0
        for page, chunk in _paged(it.body) if (it.ft is not None and it.ft.enrich_kind == "handwriting") else [(None, it.body)]:
            for piece in _pieces(chunk):
                if used >= FILE_CHARS:
                    break
                add(kind=kind, text=piece, page=page, emphasis=_EMPH in piece, key=f"{f.id}:{n}", **base)
                used += len(piece)
                n += 1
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


# --- AI 부르기 --------------------------------------------------------------------------------------------------------

def notes_used_today(session: Session, user: User, now: datetime | None = None) -> int:
    from app.domain.services.ai_tools import _kst_day_start

    now = now or datetime.now(UTC)
    return int(session.scalar(
        sa.select(sa.func.count()).select_from(AiUsageLog).where(
            AiUsageLog.user_id == user.id, AiUsageLog.feature.like("note.%"), AiUsageLog.created_at >= _kst_day_start(now)
        )
    ) or 0)


def _reserve(session: Session, user: User, client: LlmClient, feature: str, input_chars: int, limits: NoteLimits) -> AiUsageLog:
    """상한 확인과 자리 잡기(파일 처리와 같은 방식). 하루 횟수는 노트끼리만 센다."""
    from app.domain.services.ai_tools import _RESERVE_LOCK, _worst_prices, quota_state

    if session.get_bind().dialect.name == "postgresql":
        session.execute(sa.text("SELECT pg_advisory_xact_lock(:k)"), {"k": _RESERVE_LOCK})
    if notes_used_today(session, user) >= limits.daily:
        session.rollback()
        raise NoteError(f"오늘 노트 정리 {limits.daily}회를 다 썼습니다. 내일 다시 정리합니다", 429)
    quota = quota_state(session, user, daily_limit=10**9, monthly_budget_usd=limits.monthly_budget_usd,
                        reserve_usd=limits.reserve_usd)
    if quota.blocked_reason:
        session.rollback()
        raise NoteError(quota.blocked_reason, 429)
    worst_in, worst_out = _worst_prices()
    estimate = (Decimal(input_chars + 1_000) * worst_in + Decimal(MAX_OUTPUT) * worst_out) / Decimal(1_000_000)
    row = AiUsageLog(user_id=user.id, feature=feature, provider=client.provider, model=client.model, input_tokens=0,
                     output_tokens=0, cost_usd=estimate.quantize(Decimal("0.000001")), success=False, error="reserved")
    session.add(row)
    session.commit()
    return row


def _release(session: Session, row: AiUsageLog) -> None:
    session.execute(sa.delete(AiUsageLog).where(AiUsageLog.id == row.id))
    session.commit()


def _ask(session: Session, user: User, client: LlmClient, feature: str, prompt: str, schema: dict[str, Any],
         limits: NoteLimits, system: str) -> tuple[dict[str, Any] | None, str | None]:
    """한 번 부른다. 상한·AI 오류는 NoteError. 결과를 읽지 못하면 (None, 모델)."""
    row = _reserve(session, user, client, feature, len(prompt) + len(system), limits)
    try:
        result = call_llm(session, client, feature=feature, user_id=user.id, prompt=prompt, system=system,
                          max_output_tokens=MAX_OUTPUT, json_schema=schema, effort="low")
    except LlmError as exc:
        _release(session, row)
        raise NoteError(_llm_message(exc)[:200], 502) from None
    _release(session, row)
    try:
        got = json.loads(result.text)
        if not isinstance(got, dict):
            raise TypeError
    except (ValueError, TypeError):
        logger.warning("통합 노트 결과를 읽지 못함(%s)", feature)
        return None, result.model
    return got, result.model


# --- 쓰기 지시문 ------------------------------------------------------------------------------------------------------

_SYSTEM = ("너는 대학생이 시험 공부에 쓸 과목 통합 노트를 쓰는 도구다. 주어진 근거 문단에 있는 내용만 쓰고, "
           "근거에 없는 사실을 지어내지 않는다.")

_ITEM = {"type": "object", "properties": {"name": {"type": "string"}, "text": {"type": "string"},
                                          "sources": {"type": "array", "items": {"type": "string"}}},
         "required": ["name", "text", "sources"], "additionalProperties": False}
_FORMULA = {"type": "object", "properties": {"name": {"type": "string"}, "expr": {"type": "string"},
                                             "text": {"type": "string"},
                                             "sources": {"type": "array", "items": {"type": "string"}}},
            "required": ["name", "expr", "text", "sources"], "additionalProperties": False}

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
                                "builds_on": {"type": "array", "items": {"type": "string"}},
                            },
                            "required": ["text", "sources", "builds_on"],
                            "additionalProperties": False,
                        },
                    },
                    "terms": {"type": "array", "items": _ITEM},
                    "formulas": {"type": "array", "items": _FORMULA},
                },
                "required": ["title", "blocks", "terms", "formulas"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["sections"],
    "additionalProperties": False,
}

_ROUTE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "assign": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"id": {"type": "string"}, "section": {"type": "string"}, "new_title": {"type": "string"}},
                "required": ["id", "section", "new_title"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["assign"],
    "additionalProperties": False,
}

_RULES = [
    "- 단원(title)은 개념이나 주제 단위로 짧게(20자 안). 주차 단위로 나누지 않습니다. 여러 주에 걸친 주제는 한 단원입니다.",
    "- 단권화 노트입니다. 강의 자료를 옮겨 적지 말고 시험 공부에 꼭 필요한 핵심만 압축합니다. 슬라이드 목차, 긴 예시, "
    "세부 설명, 되풀이는 뺍니다. 비슷한 주제는 한 단원으로 묶어 단원 수를 줄입니다.",
    "- 단원마다 문단(blocks) 1~3개(많아도 4개). 문단 하나는 2~3문장의 한국어입니다.",
    "- 문단마다 sources에 그 문단의 근거 id(E…)를 하나 이상 적습니다. 근거에 없는 내용은 쓰지 않습니다.",
    "- kind가 '녹음 출제 암시'이고 중요도가 높음·중간인 근거는 반드시 다루고 그 id를 인용합니다.",
    "- kind가 '필기'인 근거에만 있는 내용(강의 자료에 없는 것)도 빠뜨리지 않습니다. 학생이 수업 중에 더 적은 내용입니다.",
    "- ⟦손글씨: …⟧는 손으로 쓴 글, ⟦강조: …⟧는 형광펜·밑줄 등으로 강조한 곳입니다. 노트 본문에는 이 표시를 쓰지 않습니다.",
    "- emphasis가 '있음'인 근거(학생이 필기에 강조 표시한 곳)는 빠뜨리지 않고 다루고 그 id를 인용합니다.",
    "- 수업 안내, 출석, 채점 기준, 인사 같은 내용은 뺍니다.",
    "- terms(단어장)는 그 단원에서 시험에 꼭 알아야 할 핵심 용어만 0~3개, 중요한 것부터 적습니다. 녹음 출제 암시·필기 강조에 "
    "나오거나 여러 근거에 되풀이되는 용어를 먼저 고릅니다. 근거에 정의나 설명이 있는 용어만, text는 한두 문장 정의, "
    "sources에 근거 id를 적습니다.",
    "- formulas(수식 모음)는 근거에 나온 중요한 수식만 0~3개입니다. expr에는 근거의 수식을 바꾸지 않고 옮기고, name은 수식 이름, "
    "text는 기호 뜻이나 쓰임을 한 문장으로, sources에 근거 id를 적습니다. 근거에 수식이 없으면 빈 목록입니다.",
    "- builds_on은 다른 단원에서 설명한 개념을 이어 쓰는 문단일 때 그 단원 이름을 그대로 적고, 없으면 빈 목록입니다. "
    "다른 단원에서 이미 설명한 개념은 길게 되풀이하지 않습니다. 자기 단원 이름은 적지 않습니다.",
]


def _ev_line(e: Evidence, limit: int | None = None) -> str:
    row: dict[str, Any] = {"id": e.eid, "kind": KIND_LABEL[e.kind], "week": e.week, "file": e.filename}
    if e.page is not None:
        row["page"] = e.page
    if e.time:
        row["time"] = e.time
    if e.importance:
        row["importance"] = IMPORTANCE.get(e.importance, e.importance)
    if e.emphasis:
        row["emphasis"] = "있음"
    row["text"] = e.text if limit is None else e.text[:limit]
    return json.dumps(row, ensure_ascii=False)


def _prompt(course_name: str, evs: Sequence[Evidence], earlier_titles: Sequence[str]) -> str:
    lines = [f"과목 '{course_name}'의 시험 공부용 통합 노트를 씁니다. 아래 근거 문단만 써서 단원별로 정리해 주세요.", *_RULES]
    if earlier_titles:
        lines.append("- 이미 있는 단원 이름(같은 주제면 같은 이름을 씁니다): " + ", ".join(earlier_titles[:80]))
    lines.append("\n근거 문단:")
    lines += [_ev_line(e) for e in evs]
    return "\n".join(lines)


def _route_prompt(course_name: str, sections: Sequence[dict[str, Any]], evs: Sequence[Evidence]) -> str:
    lines = [
        f"과목 '{course_name}' 통합 노트에 새 자료의 근거 문단을 더합니다. 근거 문단마다 들어갈 단원을 골라 주세요.",
        "- 이미 있는 단원과 같은 주제면 section에 그 단원 id(S…)를 적고 new_title은 빈 글자입니다.",
        "- 어느 단원에도 맞지 않는 새 주제면 section은 빈 글자, new_title에 새 단원 이름(개념·주제 단위로 20자 안)을 적습니다. "
        "같은 새 주제인 근거에는 같은 이름을 씁니다.",
        "- 수업 안내, 출석, 인사처럼 시험 공부와 상관없는 근거는 둘 다 빈 글자입니다.",
        "\n이미 있는 단원:",
    ]
    lines += [json.dumps(s, ensure_ascii=False) for s in sections]
    lines.append("\n새 근거 문단(앞부분):")
    lines += [_ev_line(e, ROUTE_CHARS) for e in evs]
    return "\n".join(lines)


def _rewrite_prompt(course_name: str, targets: Sequence[dict[str, Any]], evidence: dict[str, Evidence],
                    other_titles: Sequence[str]) -> str:
    lines = [
        f"과목 '{course_name}' 통합 노트의 단원 몇 개를 씁니다. 새 자료가 들어온 단원은 기존 근거와 새 근거를 합쳐 처음부터 "
        "다시 쓰고, 새 단원은 새로 씁니다.",
        "- sections에는 아래 '쓸 단원'만, 그 이름을 바꾸지 않고 그대로 씁니다.",
        *_RULES[1:],
    ]
    if other_titles:
        lines.append("- 노트의 다른 단원 이름(builds_on에 쓸 수 있음): " + ", ".join(other_titles[:80]))
    for t in targets:
        lines.append(f"\n쓸 단원: {json.dumps(t['title'], ensure_ascii=False)}" + (" (새 단원)" if t.get("section_id") is None else ""))
        lines += [_ev_line(evidence[eid]) for eid in t["eids"] if eid in evidence]
    return "\n".join(lines)


def _clean(text: Any, n: int) -> str:
    return " ".join(str(text or "").split())[:n]


def _parse_section(s: Any, allowed: set[str], before: dict[str, str], title: str | None = None) -> dict[str, Any] | None:
    """AI가 쓴 단원 하나를 검사한다. 없는 번호는 버리고, 자기 단원·없는 단원 이름은 이어지는 단원에서 뺀다."""
    if not isinstance(s, dict):
        return None
    title = title or _clean(s.get("title"), 60) or "기타"
    key = _key(title)
    others = {k: v for k, v in before.items() if k != key}

    def cites(x: Any) -> list[str]:
        return [c for c in dict.fromkeys(str(v).strip() for v in (x or [])) if c in allowed]

    blocks = []
    for b in s.get("blocks") or []:
        if not isinstance(b, dict):
            continue
        text = str(b.get("text") or "").strip()[:MAX_BLOCK_CHARS]
        if not text:
            continue
        prev = [others[k] for k in dict.fromkeys(_key(str(x)) for x in b.get("builds_on") or []) if k in others][:3]
        blocks.append({"text": text, "sources": cites(b.get("sources")), "prev": prev})
        if len(blocks) >= MAX_AI_BLOCKS:
            break
    terms = []
    for t in s.get("terms") or []:
        if isinstance(t, dict) and _clean(t.get("name"), 60) and _clean(t.get("text"), 300) and cites(t.get("sources")):
            terms.append({"name": _clean(t.get("name"), 60), "text": _clean(t.get("text"), 300), "sources": cites(t.get("sources"))})
    formulas = []
    for f in s.get("formulas") or []:
        if isinstance(f, dict) and str(f.get("expr") or "").strip() and cites(f.get("sources")):
            formulas.append({"name": _clean(f.get("name"), 60), "expr": str(f.get("expr")).strip()[:300],
                             "text": _clean(f.get("text"), 300), "sources": cites(f.get("sources"))})
    if not blocks:
        return None
    return {"title": title, "blocks": blocks, "terms": terms[:MAX_ITEMS], "formulas": formulas[:MAX_ITEMS]}


def _merge_items(a: list[dict[str, Any]], b: list[dict[str, Any]], field: str) -> list[dict[str, Any]]:
    seen = {_key(x[field]) for x in a}
    return [*a, *[x for x in b if _key(x[field]) not in seen]][:MAX_ITEMS * 2]


# --- 자리 잡기(한 번에 한 요청만 쓴다) --------------------------------------------------------------------------------------

def _acquire(session: Session, note: CourseNote) -> bool:
    now = utcnow()
    res = session.execute(
        sa.update(CourseNote)
        .where(CourseNote.id == note.id, sa.or_(CourseNote.busy_until.is_(None), CourseNote.busy_until < now))
        .values(busy_until=now + STEP_LEASE)
        .execution_options(synchronize_session=False)
    )
    session.commit()
    session.refresh(note)
    return res.rowcount == 1  # type: ignore[attr-defined]


def _let_go(session: Session, note: CourseNote) -> None:
    note.busy_until = None
    session.commit()


def is_busy(note: CourseNote) -> bool:
    return note.busy_until is not None and note.busy_until > utcnow()


# --- 시작 ------------------------------------------------------------------------------------------------------------

def start(session: Session, user: User, course: Course, note: CourseNote, *, can_call: bool) -> CourseNote:
    """처음 쓰기·전체 다시 정리를 시작한다. 근거를 모아 계획을 세우고, 첫 묶음은 step이 쓴다."""
    if not can_call:
        raise NoteError("AI가 꺼져 있어 노트를 쓸 수 없습니다", 503)
    if note.status == "writing" and note.plan:
        return note  # 이미 쓰는 중이면 이어 쓴다
    evidence, seen = collect_evidence(session, user, course)
    if not evidence:
        raise NoteError("글이 있는 자료가 없습니다. 자료를 올리면 노트를 씁니다", 422)
    groups = plan_groups(evidence)
    note.plan = {"mode": "full", "evidence": [asdict(e) for e in evidence], "groups": groups, "sections": [], "seen": seen}
    note.steps_done = 0
    note.steps_total = len(groups)
    note.status = "writing"
    note.error = None
    session.commit()
    return note


def start_add(session: Session, user: User, course: Course, note: CourseNote, *, can_call: bool) -> CourseNote | None:
    """자료 더하기를 시작한다. 새로 들어왔거나 글이 바뀐 파일이 없으면 None(부를 일 없음)."""
    if not can_call:
        raise NoteError("AI가 꺼져 있어 노트를 쓸 수 없습니다", 503)
    if note.status == "writing" and note.plan:
        return note
    has_sections = session.scalar(sa.select(sa.func.count()).select_from(NoteSection).where(NoteSection.note_id == note.id))
    if note.written_at is None or not has_sections:
        return start(session, user, course, note, can_call=can_call)
    evidence, seen = collect_evidence(session, user, course)
    before = {(str(f), int(n)) for f, n in (note.source_files or [])}
    new_files = {f for f, n in seen if (str(f), int(n)) not in before}
    now_ids = {str(f) for f, _ in seen}
    # 지웠거나 노트에서 빠진 파일, 그리고 글이 바뀐 파일의 옛 근거
    gone = sorted({f for f, _ in before if f not in now_ids} | {f for f in new_files if f in {g for g, _ in before}})
    new = [e.eid for e in evidence if e.file_id in new_files]
    if not new and not gone:
        if {tuple(x) for x in seen} != before:
            note.source_files = seen
            session.commit()
        return None
    names = list(dict.fromkeys(e.filename for e in evidence if e.file_id in new_files))
    note.plan = {"mode": "add", "evidence": [asdict(e) for e in evidence], "new": new, "gone": gone, "seen": seen,
                 "files": names, "targets": None, "groups": None, "written": {}}
    note.steps_done = 0
    note.steps_total = 2  # 단원 고르기 + 쓰기 묶음(고른 뒤 정확한 수로 고친다)
    note.status = "writing"
    note.error = None
    session.commit()
    return note


def auto_reason(session: Session, user: User, course: Course, note: CourseNote, st: NoteState, *,
                force: bool = False) -> str | None:
    """버튼 없이 정리할 까닭: first(처음), add(새 자료), resume(쓰다 멈춤). 없으면 None.
    force: 사용자가 '새 자료 더하기'를 누름(지난 학기 과목, 실패 뒤 쉬는 중에도)."""
    if not force and is_past_course(session, user, course):
        return None
    if note.status == "writing":
        return None if is_busy(note) else "resume"
    if not force and note.status == "failed" and note.updated_at is not None and note.updated_at > utcnow() - FAILED_PAUSE:
        return None
    if note.written_at is None:
        return "first" if st.files > 0 else None
    return "add" if st.stale > 0 else None


def start_auto(session: Session, user: User, course: Course, note: CourseNote, *, can_call: bool,
               force: bool = False) -> CourseNote | None:
    st = state(session, user, course, note)
    reason = auto_reason(session, user, course, note, st, force=force)
    if reason is None or not can_call:
        return None
    if reason == "resume":
        return note
    if reason == "first":
        return start(session, user, course, note, can_call=can_call)
    return start_add(session, user, course, note, can_call=can_call)


# --- 한 걸음 ---------------------------------------------------------------------------------------------------------

def step(session: Session, user: User, course: Course, note: CourseNote, client: LlmClient, *,
         limits: NoteLimits) -> CourseNote:
    """한 걸음 쓴다(묶음 하나, 또는 단원 고르기). 다른 요청이 쓰는 중이면 아무것도 하지 않고 돌려준다."""
    if note.status != "writing" or not note.plan:
        raise NoteError("쓰는 중인 노트가 없습니다", 409)
    if not _acquire(session, note):
        return note
    try:
        if note.plan.get("mode") == "add":
            _step_add(session, user, course, note, client, limits)
        else:
            _step_full(session, user, course, note, client, limits)
    except NoteError as exc:
        session.rollback()
        note = session.get(CourseNote, note.id)  # type: ignore[assignment]
        assert note is not None
        note.status = "failed"
        note.error = exc.message[:200]
        note.busy_until = None
        session.commit()
        raise
    note = session.get(CourseNote, note.id)  # type: ignore[assignment]
    assert note is not None
    _let_go(session, note)
    return note


def _step_full(session: Session, user: User, course: Course, note: CourseNote, client: LlmClient, limits: NoteLimits) -> None:
    plan = dict(note.plan or {})
    evidence = {e["eid"]: Evidence(**e) for e in plan["evidence"]}
    groups: list[list[str]] = plan["groups"]
    done = note.steps_done
    if done < len(groups):
        evs = [evidence[eid] for eid in groups[done] if eid in evidence]
        sections = [dict(s) for s in plan["sections"]]
        prompt = _prompt(course.name, evs, [s["title"] for s in sections])
        got, model = _ask(session, user, client, FEATURE_WRITE, prompt, _SCHEMA, limits, _SYSTEM)
        allowed = set(groups[done])
        for s in (got or {}).get("sections") or []:
            before = {_key(x["title"]): x["title"] for x in sections}
            parsed = _parse_section(s, allowed, before)
            if parsed is None:
                continue
            match = next((x for x in sections if _key(x["title"]) == _key(parsed["title"])), None)
            if match is None and len(sections) < MAX_SECTIONS:
                sections.append(parsed)
            else:
                match = match or next((x for x in sections if x["title"] == "기타"), sections[-1])
                match["blocks"] = [*match["blocks"], *parsed["blocks"]]
                match["terms"] = _merge_items(match.get("terms") or [], parsed["terms"], "name")
                match["formulas"] = _merge_items(match.get("formulas") or [], parsed["formulas"], "expr")
        plan["sections"] = sections
        note = session.get(CourseNote, note.id)  # type: ignore[assignment]
        assert note is not None
        note.plan = plan
        note.steps_done = done + 1
        note.model = model
        session.commit()
        if done + 1 < len(groups):
            return
    _finish_full(session, note, evidence)


def _section_ekeys(sec: NoteSection, blocks: Sequence[NoteBlock], evidence: Sequence[Evidence]) -> list[str]:
    """단원이 덮는 근거 열쇠. 저장된 것이 없으면(12/5 전 노트) 문단 출처의 파일·쪽·시각으로 찾는다."""
    if sec.ekeys:
        return list(sec.ekeys)
    keys: list[str] = []
    for b in blocks:
        for src in b.sources or []:
            if src.get("key"):
                keys.append(src["key"])
                continue
            for e in evidence:
                if (e.file_id == src.get("file_id") and e.kind == src.get("kind") and e.page == src.get("page")
                        and (e.time or None) == (src.get("time") or None)):
                    keys.append(e.key)
    return list(dict.fromkeys(keys))


def _step_add(session: Session, user: User, course: Course, note: CourseNote, client: LlmClient, limits: NoteLimits) -> None:
    plan = dict(note.plan or {})
    evidence = {e["eid"]: Evidence(**e) for e in plan["evidence"]}
    by_key = {e.key: e.eid for e in evidence.values() if e.key}
    if plan.get("targets") is None:
        secs = list(session.scalars(sa.select(NoteSection).where(NoteSection.note_id == note.id).order_by(NoteSection.position)).all())
        blocks: dict[uuid.UUID, list[NoteBlock]] = {s.id: [] for s in secs}
        for b in session.scalars(sa.select(NoteBlock).where(NoteBlock.section_id.in_(list(blocks))).order_by(NoteBlock.position)):
            blocks[b.section_id].append(b)
        listed = [{"id": f"S{i + 1}", "title": s.title, "weeks": _weeks_label(s.week_from, s.week_to),
                   "gist": (blocks[s.id][0].text[:120] if blocks[s.id] else "")} for i, s in enumerate(secs)]
        new_evs = [evidence[eid] for eid in plan["new"] if eid in evidence]
        model = note.model
        if new_evs:
            got, model = _ask(session, user, client, FEATURE_ADD, _route_prompt(course.name, listed, new_evs), _ROUTE_SCHEMA,
                              limits, _SYSTEM)
        else:
            got = {"assign": []}  # 지운 파일만 있음: 고르기 없이 그 파일을 인용한 단원만 다시 쓴다
        sid = {f"S{i + 1}": s for i, s in enumerate(secs)}
        to_sec: dict[uuid.UUID, list[str]] = {}
        to_new: dict[str, tuple[str, list[str]]] = {}
        new_ids = set(plan["new"])
        for a in (got or {}).get("assign") or []:
            if not isinstance(a, dict) or str(a.get("id")) not in new_ids:
                continue
            eid = str(a["id"])
            sec = sid.get(str(a.get("section") or "").strip())
            title = _clean(a.get("new_title"), 60)
            if sec is not None:
                to_sec.setdefault(sec.id, []).append(eid)
            elif title:
                existing = next((s for s in secs if _key(s.title) == _key(title)), None)
                if existing is not None:
                    to_sec.setdefault(existing.id, []).append(eid)
                else:
                    to_new.setdefault(_key(title), (title, []))[1].append(eid)
        if got is None:
            # 고르기 결과를 읽지 못하면 전체 다시 정리로 돌린다(새 자료를 버리지 않게)
            note = session.get(CourseNote, note.id)  # type: ignore[assignment]
            assert note is not None
            note.plan = {"mode": "full", "evidence": plan["evidence"], "groups": plan_groups(list(evidence.values())),
                         "sections": [], "seen": plan["seen"]}
            note.steps_done = 0
            note.steps_total = len(note.plan["groups"])
            session.commit()
            return
        targets: list[dict[str, Any]] = []
        all_ev = list(evidence.values())
        gone = set(plan.get("gone") or [])
        for sec in secs:
            keys = _section_ekeys(sec, blocks[sec.id], all_ev)
            hit = bool(gone) and (any(k.split(":", 1)[0] in gone for k in keys) or any(
                b.origin == "ai" and not b.edited and any(src.get("file_id") in gone for src in b.sources or [])
                for b in blocks[sec.id]))
            if sec.id not in to_sec and not hit:
                continue
            old = [by_key[k] for k in keys if k in by_key]
            added = to_sec.get(sec.id, [])
            eids = _fit([*old, *added], added, evidence)
            if not eids:
                # 근거가 모두 지워진 단원: AI 문단만 지운다(고친·붙여 넣은 문단은 남김)
                targets.append({"section_id": str(sec.id), "title": sec.title, "eids": [], "added": [], "drop": True})
                continue
            targets.append({"section_id": str(sec.id), "title": sec.title, "eids": eids, "added": added})
        for title, eids in to_new.values():
            targets.append({"section_id": None, "title": title, "eids": _fit(eids, eids, evidence), "added": eids})
        groups: list[list[int]] = []
        size = 0
        for i, t in enumerate(targets):
            if t.get("drop"):
                continue
            n = sum(len(evidence[e].text) for e in t["eids"])
            if groups and size + n <= CALL_CHARS:
                groups[-1].append(i)
                size += n
            else:
                groups.append([i])
                size = n
        plan["targets"] = targets
        plan["groups"] = groups
        note = session.get(CourseNote, note.id)  # type: ignore[assignment]
        assert note is not None
        note.plan = plan
        note.steps_done = 1
        note.steps_total = 1 + len(groups)
        note.model = model
        session.commit()
        if not groups:
            _finish_add(session, note, evidence)
        return
    done = note.steps_done
    groups = plan["groups"]
    targets = plan["targets"]
    if done - 1 < len(groups):
        idx = groups[done - 1]
        these = [targets[i] for i in idx]
        secs = session.scalars(sa.select(NoteSection.title).where(NoteSection.note_id == note.id)).all()
        all_titles = list(dict.fromkeys([*secs, *(t["title"] for t in targets)]))
        prompt = _rewrite_prompt(course.name, these, evidence,
                                 [t for t in all_titles if _key(t) not in {_key(x["title"]) for x in these}])
        got, model = _ask(session, user, client, FEATURE_ADD, prompt, _SCHEMA, limits, _SYSTEM)
        returned = [s for s in (got or {}).get("sections") or [] if isinstance(s, dict)]
        written = dict(plan.get("written") or {})
        before = {_key(t): t for t in all_titles}
        for k, t in zip(idx, these, strict=True):
            s = next((x for x in returned if _key(_clean(x.get("title"), 60)) == _key(t["title"])), None)
            if s is None and len(returned) == len(these):
                s = returned[these.index(t)]  # 이름을 바꿔 돌려준 경우 순서로 맞춘다
            parsed = _parse_section(s, set(t["eids"]), before, title=t["title"]) if s is not None else None
            if parsed is not None:
                written[str(k)] = parsed
        plan["written"] = written
        note = session.get(CourseNote, note.id)  # type: ignore[assignment]
        assert note is not None
        note.plan = plan
        note.steps_done = done + 1
        note.model = model
        session.commit()
        if done < len(groups):
            return
    _finish_add(session, note, evidence)


def _fit(eids: list[str], keep: list[str], evidence: dict[str, Evidence]) -> list[str]:
    """한 단원 근거가 CALL_CHARS를 넘으면 새 근거는 모두 남기고 기존 근거는 뒤(최근)부터 남긴다."""
    eids = list(dict.fromkeys(e for e in eids if e in evidence))
    if sum(len(evidence[e].text) for e in eids) <= CALL_CHARS:
        return eids
    keep_set = set(keep)
    size = sum(len(evidence[e].text) for e in eids if e in keep_set)
    old: list[str] = []
    for e in reversed([x for x in eids if x not in keep_set]):
        if size + len(evidence[e].text) > CALL_CHARS:
            break
        old.insert(0, e)
        size += len(evidence[e].text)
    return [*old, *[e for e in eids if e in keep_set]]


# --- 저장 ------------------------------------------------------------------------------------------------------------

def _key(title: str) -> str:
    return "".join(str(title).split()).casefold()


def _weeks_label(a: int | None, b: int | None) -> str:
    if a is None:
        return ""
    return f"{a}주" if b is None or a == b else f"{a}~{b}주"


def _same_ref(sec: NoteSection) -> dict[str, Any]:
    return {"section_id": str(sec.id), "title": sec.title, "week_from": sec.week_from, "week_to": sec.week_to, "scope": SCOPE}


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


def _resolved(items: Sequence[dict[str, Any]], evidence: dict[str, Evidence]) -> list[dict[str, Any]]:
    return [{**{k: v for k, v in x.items() if k != "sources"},
             "sources": [evidence[c].source() for c in x["sources"] if c in evidence]} for x in items]


def _fill_section(session: Session, sec: NoteSection, parsed: dict[str, Any], evidence: dict[str, Evidence],
                  titles: dict[str, NoteSection], range_has_lecture: bool, start_pos: int = 0,
                  extra_keys: Sequence[str] = ()) -> int:
    """단원에 AI 문단과 단어장·수식을 넣는다. 넣은 문단 수."""
    weeks: list[int] = []
    keys: list[str] = list(extra_keys)
    for i, b in enumerate(parsed["blocks"]):
        sources = [evidence[c].source() for c in b["sources"] if c in evidence]
        weeks += [x["week"] for x in sources if x.get("week") is not None]
        keys += [evidence[c].key for c in b["sources"] if c in evidence]
        same = [_same_ref(titles[_key(t)]) for t in b.get("prev") or []
                if _key(t) in titles and titles[_key(t)].id != sec.id]
        session.add(NoteBlock(section_id=sec.id, position=start_pos + i, text=b["text"], origin="ai", edited=False,
                              sources=sources, badges=badges_for(sources, range_has_lecture=range_has_lecture), refs=same))
    for x in [*(parsed.get("terms") or []), *(parsed.get("formulas") or [])]:
        keys += [evidence[c].key for c in x["sources"] if c in evidence]
    sec.terms = _resolved(parsed.get("terms") or [], evidence)
    sec.formulas = _resolved(parsed.get("formulas") or [], evidence)
    sec.ekeys = list(dict.fromkeys(k for k in keys if k))
    if weeks:
        sec.week_from, sec.week_to = min(weeks), max(weeks)
    return len(parsed["blocks"])


def _sort_sections(session: Session, note: CourseNote) -> None:
    """단원을 첫 주차 순으로(주차 없는 단원은 뒤, 같은 주차는 지금 순서)."""
    secs = list(session.scalars(sa.select(NoteSection).where(NoteSection.note_id == note.id).order_by(NoteSection.position)))
    order = {s.id: i for i, s in enumerate(secs)}
    for pos, s in enumerate(sorted(secs, key=lambda s: (s.week_from is None, s.week_from or 0, order[s.id]))):
        s.position = pos
    session.flush()


def _finish_full(session: Session, note: CourseNote, evidence: dict[str, Evidence]) -> None:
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
    parsed_list = plan.get("sections") or []
    for pos, s in enumerate(parsed_list):
        sec = NoteSection(note_id=note.id, position=pos, title=s["title"])
        session.add(sec)
        session.flush()
        new_sections[_key(s["title"])] = sec
    for s in parsed_list:
        sec = new_sections[_key(s["title"])]
        counts[sec.id] = _fill_section(session, sec, s, evidence, new_sections, range_has_lecture)
    for title, b in kept:
        sec = new_sections.get(_key(title))
        if sec is None:
            sec = NoteSection(note_id=note.id, position=len(new_sections), title=title)
            session.add(sec)
            session.flush()
            new_sections[_key(title)] = sec
            counts[sec.id] = 0
        _move_refs(b, new_sections, sec)
        b.section_id = sec.id
        b.position = counts[sec.id]
        counts[sec.id] += 1
    session.flush()
    if old_ids:
        keep_ids = [b.id for _, b in kept]
        session.execute(sa.delete(NoteBlock).where(NoteBlock.section_id.in_(old_ids),
                                                   NoteBlock.id.notin_(keep_ids) if keep_ids else sa.true()))
        session.execute(sa.delete(NoteSection).where(NoteSection.id.in_(old_ids)))
    _sort_sections(session, note)
    note.last_change = {"at": utcnow().isoformat(), "mode": "full", "files": [], "file_count": len(plan.get("seen") or []),
                        "sections": [s["title"] for s in parsed_list][:5]}
    _done(session, note, plan)


def _move_refs(b: NoteBlock, sections: dict[str, NoteSection], sec: NoteSection) -> None:
    """남긴 문단의 '이어지는 단원'은 옛 단원을 가리키므로 같은 이름의 새 단원으로 옮긴다(없으면 뺀다)."""
    if not b.refs:
        return
    moved = []
    for r in b.refs:
        target = sections.get(_key(str(r.get("title") or "")))
        if target is not None and target.id != sec.id:
            moved.append(_same_ref(target))
    b.refs = moved


def _finish_add(session: Session, note: CourseNote, evidence: dict[str, Evidence]) -> None:
    """고른 단원만 바꾼다. 다시 쓴 단원은 AI 문단(고치지 않은 것)을 새로 쓴 문단으로 바꾸고 고친·붙여 넣은 문단은 뒤에 남긴다."""
    plan = note.plan or {}
    range_has_lecture = any(e.kind in ("lecture", "recording") for e in evidence.values())
    targets = plan.get("targets") or []
    written = plan.get("written") or {}
    secs = list(session.scalars(sa.select(NoteSection).where(NoteSection.note_id == note.id).order_by(NoteSection.position)))
    titles = {_key(s.title): s for s in secs}
    created: list[tuple[NoteSection, dict[str, Any], dict[str, Any]]] = []
    changed: list[str] = []
    dropped: list[str] = []
    for t in targets:
        if not t.get("drop"):
            continue
        sec = next((s for s in secs if str(s.id) == t["section_id"]), None)  # type: ignore[assignment]
        if sec is None:
            continue
        session.execute(sa.delete(NoteBlock).where(NoteBlock.section_id == sec.id, NoteBlock.origin == "ai",
                                                   NoteBlock.edited.is_(False)))
        left = session.scalar(sa.select(sa.func.count()).select_from(NoteBlock).where(NoteBlock.section_id == sec.id))
        if not left:
            session.delete(sec)
            titles.pop(_key(sec.title), None)
        else:
            sec.ekeys, sec.terms, sec.formulas = [], [], []
        dropped.append(sec.title)
    for k, t in enumerate(targets):
        parsed = written.get(str(k))
        if parsed is None or t.get("drop"):
            continue
        if t.get("section_id") is None:
            sec = NoteSection(note_id=note.id, position=len(titles), title=t["title"])
            session.add(sec)
            session.flush()
            titles[_key(t["title"])] = sec
        else:
            sec = next((s for s in secs if str(s.id) == t["section_id"]), None)  # type: ignore[assignment]
            if sec is None:
                continue
        created.append((sec, parsed, t))
    for sec, parsed, t in created:
        old = list(session.scalars(sa.select(NoteBlock).where(NoteBlock.section_id == sec.id).order_by(NoteBlock.position)))
        drop = [b.id for b in old if b.origin == "ai" and not b.edited]
        kept = [b for b in old if b.id not in drop]
        if drop:
            session.execute(sa.delete(NoteBlock).where(NoteBlock.id.in_(drop)))
        # 고르기로 이 단원에 들어온 근거는 인용되지 않았어도 단원 근거로 남긴다(다음에 다시 쓸 때 넘긴다)
        extra = [evidence[e].key for e in t["eids"] if e in evidence]
        n = _fill_section(session, sec, parsed, evidence, titles, range_has_lecture, extra_keys=extra)
        for i, b in enumerate(kept):
            _move_refs(b, titles, sec)
            b.position = n + i
        changed.append(sec.title)
    session.flush()
    _sort_sections(session, note)
    files = plan.get("files") or []
    note.last_change = {"at": utcnow().isoformat(), "mode": "add", "files": files[:5], "file_count": len(files),
                        "sections": [*changed, *dropped][:5], "gone_count": len(plan.get("gone") or [])}
    _done(session, note, plan)


def _done(session: Session, note: CourseNote, plan: dict[str, Any]) -> None:
    note.source_files = plan.get("seen") or []
    note.plan = None
    note.status = "done"
    note.error = None
    note.written_at = utcnow()
    note.busy_until = None
    session.commit()


# --- 고치기 ----------------------------------------------------------------------------------------------------------

def edit_block(session: Session, block: NoteBlock, text: str, via: str = "hand") -> NoteBlock:
    text = text.strip()
    if not text:
        raise NoteError("빈 문단은 저장할 수 없습니다. 지우려면 지우기를 눌러 주세요", 422)
    block.text = text[:MAX_BLOCK_CHARS]
    if block.origin == "ai":
        block.edited = True
    block.edit_via = "chat" if via == "chat" else "hand"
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


# --- 고른 부분을 AI와 고치기(12/5) ---------------------------------------------------------------------------------------

_CHAT_SYSTEM = ("너는 대학생의 시험 공부용 통합 노트 문단을 같이 고치는 도구다. 주어진 문단과 그 근거에 있는 내용만 쓰고, "
                "근거에 없는 사실은 지어내지 않는다. 근거로 답할 수 없으면 그렇다고 말한다.")

_CHAT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"reply": {"type": "string"}, "proposal": {"type": "string"}},
    "required": ["reply", "proposal"],
    "additionalProperties": False,
}


@dataclass(frozen=True)
class ChatAnswer:
    reply: str
    proposal: str | None


def chat(session: Session, user: User, course: Course, block: NoteBlock, client: LlmClient, *, selection: str,
         message: str, history: Sequence[dict[str, str]], limits: NoteLimits) -> ChatAnswer:
    """문단에서 고른 부분을 두고 AI와 이야기한다. 고친 안(proposal)은 문단 전체 글이고, 반영은 사용자가 한다."""
    message = message.strip()
    if not message:
        raise NoteError("물어볼 말을 적어 주세요", 422)
    evidence, _ = collect_evidence(session, user, course)
    want = {s.get("key") for s in block.sources or [] if s.get("key")}
    files = {s.get("file_id") for s in block.sources or [] if s.get("file_id")}
    picked = [e for e in evidence if e.key in want] or [e for e in evidence if e.file_id in files][:12]
    lines = [
        "통합 노트 문단 하나를 학생과 함께 고칩니다.",
        "- reply에는 학생에게 하는 답을 한국어 2~5문장으로 씁니다.",
        "- 학생이 문단을 바꿔 달라고 하면 proposal에 바뀐 문단 전체를 씁니다(1,500자 안, 노트 문단처럼 2~6문장). "
        "고른 부분 밖의 문장은 필요할 때만 바꿉니다. 바꿀 것이 없거나 질문만 했으면 proposal은 빈 글자입니다.",
        "- 근거에 없는 내용을 더해 달라고 하면 근거에 없다고 답하고 proposal은 빈 글자입니다.",
        f"\n문단: {json.dumps(block.text, ensure_ascii=False)}",
        f"고른 부분: {json.dumps(selection.strip()[:MAX_BLOCK_CHARS], ensure_ascii=False)}",
        "\n근거 문단:",
        *[_ev_line(e) for e in picked],
    ]
    if history:
        lines.append("\n앞선 대화:")
        for h in list(history)[-CHAT_HISTORY:]:
            who = "학생" if h.get("role") == "user" else "도구"
            lines.append(f"{who}: {str(h.get('text') or '')[:1_000]}")
    lines.append(f"\n학생: {message[:2_000]}")
    got, _ = _ask(session, user, client, FEATURE_CHAT, "\n".join(lines), _CHAT_SCHEMA, limits, _CHAT_SYSTEM)
    if got is None:
        raise NoteError("AI 답을 읽지 못했습니다. 다시 물어봐 주세요", 502)
    reply = str(got.get("reply") or "").strip()[:2_000] or "답을 만들지 못했습니다."
    proposal = str(got.get("proposal") or "").strip()[:MAX_BLOCK_CHARS] or None
    if proposal == block.text.strip():
        proposal = None
    return ChatAnswer(reply=reply, proposal=proposal)


# --- 읽기 ------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class NoteState:
    note: CourseNote
    sections: list[tuple[NoteSection, list[NoteBlock]]]
    files: int  # 글이 있는 과목 파일 수
    stale: int  # 쓴 뒤로 새로 들어왔거나 글이 바뀌었거나 지워진 파일 수(쓴 적이 없으면 0)


def state(session: Session, user: User, course: Course, note: CourseNote) -> NoteState:
    current = _fingerprint(_note_items(session, user, course)[0])
    stale = 0
    if note.written_at is not None:
        before = {(str(f), int(n)) for f, n in (note.source_files or [])}
        # 새로 들어왔거나 글이 바뀐 파일 + 지웠거나 노트에서 빠진 파일(12/6)
        stale = len({f for f, _ in current - before} | ({f for f, _ in before} - {f for f, _ in current}))
    secs = list(session.scalars(sa.select(NoteSection).where(NoteSection.note_id == note.id).order_by(NoteSection.position)).all())
    blocks: dict[uuid.UUID, list[NoteBlock]] = {s.id: [] for s in secs}
    if secs:
        for b in session.scalars(sa.select(NoteBlock).where(NoteBlock.section_id.in_(list(blocks)))
                                 .order_by(NoteBlock.position, NoteBlock.created_at)).all():
            blocks[b.section_id].append(b)
    return NoteState(note=note, sections=[(s, blocks[s.id]) for s in secs], files=len(current), stale=stale)


def pending_courses(session: Session, user: User) -> list[tuple[Course, str]]:
    """버튼 없이 정리할 과목(이번 학기 수업 과목과 프로젝트 과목. 모음과 지난 학기는 뺀다)과 까닭."""
    out: list[tuple[Course, str]] = []
    courses = session.scalars(sa.select(Course).where(Course.user_id == user.id,
                                                      Course.kind.in_([CourseKind.LECTURE, CourseKind.PROJECT]))).all()
    for c in courses:
        if is_past_course(session, user, c):
            continue
        note = session.scalar(sa.select(CourseNote).where(CourseNote.user_id == user.id, CourseNote.course_id == c.id,
                                                          CourseNote.scope == SCOPE))
        if note is None:
            if not _fingerprint(_note_items(session, user, c)[0]):
                continue
            note = get_or_create(session, user, c)
            session.commit()
        reason = auto_reason(session, user, c, note, state(session, user, c, note))
        if reason is not None:
            out.append((c, reason))
    return out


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
