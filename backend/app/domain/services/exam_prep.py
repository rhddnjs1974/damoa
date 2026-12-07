"""과목 화면 '시험 대비'(12/4 김민성 시안, 12/7 최재원 '이대로 만들어', docs/course-exam-prep.md).

- 시험 목록(course_exams): 처음 열 때 통합 노트의 시험 범위(course_notes.ranges, 중간·기말)를 옮긴다. 중간·기말을 고치면
  ranges도 같이 고쳐 통합 노트가 같은 범위를 쓴다.
- eClass·달력에서 찾은 시험: 이 과목 달력 일정(직접 넣은 '시험', eClass 일정) 가운데 제목이 시험을 가리키는 것은 날짜를
  넣을 수 있게 알려 주고, eClass 공지는 제목만 근거로 보여 준다. 이름 규칙은 과목 화면 시험 주와 같다(course_weeks.exam_label).
- 사용자가 더한 칸(course_cards): 수식 모음, 플래시카드, 문제·퀴즈, 링크·영상, 단어장. Quizlet·Anki·CSV에서 내보낸 글을
  붙여 넣으면 앞·뒤 짝으로 읽는다(Quizlet은 가져오기 API를 열어 두지 않아 붙여 넣기로 받는다).
- 이전 과목과 연결: 낱말마다 이 과목이 아닌 내 자료(같은 학기 다른 과목과 지난 학기)에서 그 낱말이 나오는 곳. AI를 부르지 않는다.
- 내 요약에서 읽은 키워드: 올린 요약 글에 나오는 노트 단어장·수식 이름과 그 파일의 핵심 개념. AI를 부르지 않는다.
"""

from __future__ import annotations

import csv
import io
import re
import uuid
from dataclasses import dataclass
from datetime import date
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.domain.classify.loader import KST, term_windows
from app.domain.models import (
    CalendarEvent,
    CalendarKind,
    Course,
    CourseCard,
    CourseExam,
    File,
    FileText,
    MaterialKind,
    Term,
    User,
)
from app.domain.services import course_notes
from app.domain.services.course_weeks import exam_label, week_of_moment, week_range, week_start_of

MAX_WEEK = course_notes.MAX_WEEK
MAX_EXAMS = 10
MAX_CARDS = 30
MAX_ITEMS = 500
ITEM_CHARS = 2_000
BODY_CHARS = 20_000
MAX_LINK_WORDS = 60  # 한 번에 연결을 찾는 낱말 수 상한(노트 단어장·수식 이름이면 충분)
LINKS_PER_WORD = 3  # 낱말 하나에 보여 줄 다른 과목 수
SNIPPET_CHARS = 140
SUMMARY_KEYWORDS = 12

KIND_NAME = {"midterm": "중간고사", "final": "기말고사"}
EXAM_KINDS = ("midterm", "final", "other")
CARD_KINDS = ("vocab", "formula", "flashcard", "quiz", "link", "memo")
CARD_SOURCES = ("user", "quizlet", "anki", "csv")


class PrepError(Exception):
    def __init__(self, message: str, status: int = 422) -> None:
        super().__init__(message)
        self.message = message
        self.status = status


# --- 시험 목록 ---------------------------------------------------------------------------------------------------------

def _exams(session: Session, course: Course) -> list[CourseExam]:
    return list(session.scalars(sa.select(CourseExam).where(CourseExam.course_id == course.id)
                                .order_by(CourseExam.position, CourseExam.week_from, CourseExam.created_at)).all())


def list_exams(session: Session, user: User, course: Course) -> list[CourseExam]:
    """과목의 시험 목록. 비어 있으면 통합 노트의 중간·기말 범위를 옮겨 만든다(주차가 없는 과목은 빈 목록)."""
    exams = _exams(session, course)
    if exams or course.is_user_made:
        return exams
    note = course_notes.get_or_create(session, user, course)
    for pos, kind in enumerate(("midterm", "final")):
        r = (note.ranges or {}).get(kind)
        if r:
            session.add(CourseExam(user_id=user.id, course_id=course.id, kind=kind, name=KIND_NAME[kind],
                                   week_from=int(r[0]), week_to=int(r[1]), position=pos))
    session.flush()
    return _exams(session, course)


def _check(name: str, kind: str, week_from: int, week_to: int) -> str:
    name = " ".join(name.split())
    if not name:
        raise PrepError("시험 이름을 적어 주세요")
    if len(name) > 40:
        raise PrepError("시험 이름은 40자까지 적을 수 있습니다")
    if kind not in EXAM_KINDS:
        raise PrepError("시험 종류가 맞지 않습니다")
    if not (1 <= week_from <= week_to <= MAX_WEEK):
        raise PrepError(f"주차는 1부터 {MAX_WEEK}까지, 시작이 끝보다 늦을 수 없습니다")
    return name


def _sync_ranges(session: Session, user: User, course: Course) -> None:
    """중간·기말 시험의 범위를 통합 노트 ranges에 적는다(종류마다 첫 시험). 없는 종류는 뺀다."""
    note = course_notes.get_or_create(session, user, course)
    if note.ranges is None:
        return
    out: dict[str, list[int]] = {}
    for e in _exams(session, course):
        if e.kind in KIND_NAME and e.kind not in out:
            out[e.kind] = [e.week_from, e.week_to]
    note.ranges = out
    session.flush()


def create_exam(session: Session, user: User, course: Course, *, name: str, kind: str, week_from: int, week_to: int,
                exam_date: date | None) -> CourseExam:
    if course.is_user_made:
        raise PrepError("주차가 없는 과목입니다", 400)
    exams = list_exams(session, user, course)
    if len(exams) >= MAX_EXAMS:
        raise PrepError(f"시험은 과목마다 {MAX_EXAMS}개까지 둘 수 있습니다")
    name = _check(name, kind, week_from, week_to)
    exam = CourseExam(user_id=user.id, course_id=course.id, kind=kind, name=name, week_from=week_from, week_to=week_to,
                      exam_date=exam_date, position=max((e.position for e in exams), default=-1) + 1)
    session.add(exam)
    session.flush()
    _sync_ranges(session, user, course)
    return exam


def update_exam(session: Session, user: User, course: Course, exam: CourseExam, changes: dict[str, Any]) -> CourseExam:
    name = changes.get("name", exam.name)
    kind = changes.get("kind", exam.kind)
    wf = int(changes.get("week_from", exam.week_from))
    wt = int(changes.get("week_to", exam.week_to))
    exam.name = _check(name, kind, wf, wt)
    exam.kind, exam.week_from, exam.week_to = kind, wf, wt
    if "exam_date" in changes:
        exam.exam_date = changes["exam_date"]
    session.flush()
    _sync_ranges(session, user, course)
    return exam


def delete_exam(session: Session, user: User, course: Course, exam: CourseExam) -> None:
    session.delete(exam)
    session.flush()
    _sync_ranges(session, user, course)


@dataclass(frozen=True)
class ExamHint:
    """eClass·달력에서 찾은 시험 근거 하나."""

    kind: str  # midterm | final
    name: str  # 중간고사 | 기말고사
    title: str  # 일정·공지 제목
    source: str  # calendar(직접 넣은 시험) | eclass_event | eclass_notice
    exam_date: date | None  # 일정이면 그 날짜(한국 날짜), 공지면 None
    week: int | None  # 그 날짜의 주차
    url: str | None


def _week_start(session: Session, user: User, course: Course) -> Any:
    if course.term_id is None:
        return None
    terms = list(session.scalars(sa.select(Term).where(Term.user_id == user.id)).all())
    return week_start_of(term_windows(terms).get(course.term_id))


def exam_hints(session: Session, user: User, course: Course) -> list[ExamHint]:
    """이 과목 달력 일정 가운데 시험을 가리키는 것. 같은 종류는 일정(날짜 있음)을 공지보다 먼저, 최근 것을 먼저."""
    rows = session.scalars(sa.select(CalendarEvent).where(CalendarEvent.user_id == user.id,
                                                          CalendarEvent.course_id == course.id)).all()
    first = _week_start(session, user, course)
    out: list[tuple[int, Any, ExamHint]] = []
    for ev in rows:
        label = exam_label(ev.title)
        if ev.kind == CalendarKind.EXAM and label is None:
            label = "기말고사" if "기말" in ev.title or "final" in ev.title.casefold() else None
        if label is None:
            continue
        kind = "midterm" if label == KIND_NAME["midterm"] else "final"
        if ev.kind == CalendarKind.LMS_ANNOUNCEMENT:
            source, day = "eclass_notice", None
        else:
            source = "calendar" if ev.kind == CalendarKind.EXAM else "eclass_event"
            day = ev.start_at.astimezone(KST).date() if ev.start_at.tzinfo else ev.start_at.date()
        week = week_of_moment(first, ev.start_at) if day is not None else None
        rank = 0 if day is not None else 1
        out.append((rank, ev.start_at, ExamHint(kind=kind, name=label, title=ev.title[:120], source=source,
                                                exam_date=day, week=week, url=ev.html_url)))
    out.sort(key=lambda x: (x[0], -x[1].timestamp()))
    seen: set[tuple[str, str]] = set()
    hints: list[ExamHint] = []
    for _, _, h in out:
        key = (h.kind, "dated" if h.exam_date else "notice")
        if key in seen:
            continue
        seen.add(key)
        hints.append(h)
    return hints


def week_dates(session: Session, user: User, course: Course, week: int) -> tuple[date, date] | None:
    span = week_range(_week_start(session, user, course), week)
    return (span.start, span.end) if span else None


# --- 사용자가 더한 칸 --------------------------------------------------------------------------------------------------

def list_cards(session: Session, course: Course) -> list[CourseCard]:
    return list(session.scalars(sa.select(CourseCard).where(CourseCard.course_id == course.id)
                                .order_by(CourseCard.position, CourseCard.created_at)).all())


def _clean_items(items: Any) -> list[dict[str, str]]:
    if not isinstance(items, list):
        raise PrepError("항목 형식이 맞지 않습니다")
    if len(items) > MAX_ITEMS:
        raise PrepError(f"항목은 칸마다 {MAX_ITEMS}개까지 넣을 수 있습니다")
    out = []
    for it in items:
        if not isinstance(it, dict):
            raise PrepError("항목 형식이 맞지 않습니다")
        front = str(it.get("front") or "").strip()
        back = str(it.get("back") or "").strip()
        if not front and not back:
            continue
        if len(front) > ITEM_CHARS or len(back) > ITEM_CHARS:
            raise PrepError(f"항목 한 칸은 {ITEM_CHARS}자까지 넣을 수 있습니다")
        out.append({"front": front, "back": back})
    return out


def _card_fields(title: str, kind: str, body: str, source: str) -> str:
    title = " ".join(title.split())
    if not title:
        raise PrepError("칸 이름을 적어 주세요")
    if len(title) > 80:
        raise PrepError("칸 이름은 80자까지 적을 수 있습니다")
    if kind not in CARD_KINDS:
        raise PrepError("칸 종류가 맞지 않습니다")
    if source not in CARD_SOURCES:
        raise PrepError("가져온 곳이 맞지 않습니다")
    if len(body) > BODY_CHARS:
        raise PrepError(f"글은 {BODY_CHARS:,}자까지 넣을 수 있습니다")
    return title


def create_card(session: Session, user: User, course: Course, *, kind: str, title: str, body: str = "",
                items: Any = None, source: str = "user") -> CourseCard:
    cards = list_cards(session, course)
    if len(cards) >= MAX_CARDS:
        raise PrepError(f"칸은 과목마다 {MAX_CARDS}개까지 더할 수 있습니다")
    title = _card_fields(title, kind, body, source)
    card = CourseCard(user_id=user.id, course_id=course.id, kind=kind, title=title, body=body.strip(),
                      items=_clean_items(items or []), source=source,
                      position=max((c.position for c in cards), default=-1) + 1)
    session.add(card)
    session.flush()
    return card


def update_card(session: Session, card: CourseCard, changes: dict[str, Any]) -> CourseCard:
    title = _card_fields(changes.get("title", card.title), card.kind, changes.get("body", card.body) or "", card.source)
    card.title = title
    if "body" in changes:
        card.body = (changes["body"] or "").strip()
    if "items" in changes:
        card.items = _clean_items(changes["items"])
    session.flush()
    return card


_TAG = re.compile(r"<[^>]+>")


def _field(text: str) -> str:
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)  # Anki 내보내기는 줄바꿈을 <br>로 둔다
    text = _TAG.sub("", text).replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
    return text.strip()


_HEADERS = {("front", "back"), ("term", "definition"), ("낱말", "뜻"), ("단어", "뜻"), ("앞", "뒤"), ("이름", "식"),
            ("문제", "답")}


def parse_pairs(text: str) -> list[dict[str, str]]:
    """Quizlet·Anki·CSV에서 내보낸 글을 앞·뒤 짝으로 읽는다.

    - 탭이 있으면 줄마다 첫 탭으로 나눈다(Quizlet 기본 내보내기, Anki '메모를 일반 텍스트로')
    - 탭이 없고 쉼표가 있으면 CSV로 읽는다(다모아 템플릿, 표 프로그램)
    - 둘 다 없으면 ' - ' 또는 ':'로 나눈다
    '#'으로 시작하는 줄(Anki 머리말)과 빈 줄은 건너뛰고, 첫 줄이 열 이름이면 뺀다.
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n").lstrip("﻿")
    lines = [ln for ln in text.split("\n") if ln.strip() and not ln.lstrip().startswith("#")]
    rows: list[tuple[str, str]] = []
    if any("\t" in ln for ln in lines):
        for ln in lines:
            a, _, b = ln.partition("\t")
            rows.append((a, b.split("\t")[0] if "\t" in b else b))
    elif any("," in ln for ln in lines):
        for rec in csv.reader(io.StringIO("\n".join(lines))):
            if rec:
                rows.append((rec[0], rec[1] if len(rec) > 1 else ""))
    else:
        for ln in lines:
            for sep in (" - ", ":", "="):
                if sep in ln:
                    a, _, b = ln.partition(sep)
                    rows.append((a, b))
                    break
            else:
                rows.append((ln, ""))
    out = [{"front": _field(a), "back": _field(b)} for a, b in rows]
    out = [r for r in out if r["front"] or r["back"]]
    if out and (out[0]["front"].casefold(), out[0]["back"].casefold()) in _HEADERS:
        out = out[1:]
    return out


def import_card(session: Session, user: User, course: Course, *, kind: str, title: str, text: str,
                source: str) -> CourseCard:
    items = parse_pairs(text)
    if not items:
        raise PrepError("붙여 넣은 글에서 항목을 찾지 못했습니다. 한 줄에 '앞(탭)뒤' 또는 '앞,뒤' 꼴로 넣어 주세요")
    return create_card(session, user, course, kind=kind, title=title, items=items[:MAX_ITEMS], source=source)


# --- 이전 과목과 연결 ------------------------------------------------------------------------------------------------

def _snippet(text: str, at: int, n: int) -> str:
    start = max(0, at - SNIPPET_CHARS // 3)
    piece = " ".join(text[start:at + n + SNIPPET_CHARS].split())
    if len(piece) > SNIPPET_CHARS:
        piece = piece[:SNIPPET_CHARS].rstrip() + "…"
    return ("…" if start > 0 else "") + piece


def term_links(session: Session, user: User, course: Course, words: list[str]) -> dict[str, list[dict[str, Any]]]:
    """낱말마다, 이 과목이 아닌 내 과목(같은 학기·지난 학기) 자료 가운데 그 낱말이 나오는 곳(과목마다 하나, 최근 학기 먼저).

    지금 학기보다 뒤 학기 자료는 보지 않는다. 대소문자는 가리지 않는다. 두 글자보다 짧은 낱말은 건너뛴다.
    """
    from app.domain.services.enrich import _corpus
    from app.domain.services.material_kind import LABEL, kinds_for

    wanted = []
    for w in words:
        w = " ".join(str(w).split())
        if len(w) >= 2 and w.casefold() not in {x.casefold() for x in wanted}:
            wanted.append(w)
    wanted = wanted[:MAX_LINK_WORDS]
    if not wanted:
        return {}
    terms = {t.id: t for t in session.scalars(sa.select(Term).where(Term.user_id == user.id)).all()}
    mine = terms.get(course.term_id) if course.term_id else None
    courses = {c.id: c for c in session.scalars(sa.select(Course).where(Course.user_id == user.id)).all()}
    rows = []
    for f, ft in _corpus(session, user.id):
        if f.course_id is None or f.course_id == course.id or f.course_id not in courses or not (ft.text or "").strip():
            continue
        t = terms.get(f.term_id) if f.term_id else None
        if mine is not None and t is not None and t.sort_key > mine.sort_key:
            continue
        rows.append((-(t.sort_key if t is not None else -1), f.filename, f, ft.text or ""))
    rows.sort(key=lambda x: (x[0], x[1]))
    folded = [(f, text, text.casefold()) for _, _, f, text in rows]
    found: dict[str, list[tuple[File, str]]] = {}
    for w in wanted:
        key = w.casefold()
        hits: list[tuple[File, str]] = []
        seen_courses: set[uuid.UUID] = set()
        for f, text, low in folded:
            if f.course_id in seen_courses:
                continue
            at = low.find(key)
            if at < 0:
                continue
            seen_courses.add(f.course_id)  # type: ignore[arg-type]
            hits.append((f, _snippet(text, at, len(key))))
            if len(hits) >= LINKS_PER_WORD:
                break
        if hits:
            found[w] = hits
    kinds = kinds_for(session, [f for hs in found.values() for f, _ in hs])
    out: dict[str, list[dict[str, Any]]] = {}
    for w, hs in found.items():
        out[w] = []
        for f, snip in hs:
            c = courses[f.course_id]  # type: ignore[index]
            t = terms.get(f.term_id) if f.term_id else None
            k = kinds.get(f.id)
            out[w].append({"file_id": f.id, "filename": f.filename, "course_id": c.id, "course_name": c.name,
                           "term_name": t.name if t is not None else None,
                           "same_term": t is not None and mine is not None and t.id == mine.id,
                           "kind": LABEL.get(k.kind, "자료") if k else "자료", "snippet": snip})
    return out


# --- 내 요약 ---------------------------------------------------------------------------------------------------------

def summaries(session: Session, course: Course) -> list[tuple[File, FileText | None]]:
    return list(session.execute(
        sa.select(File, FileText).outerjoin(FileText, FileText.file_id == File.id)
        .where(File.course_id == course.id, File.material_kind == MaterialKind.SUMMARY, File.superseded_by_id.is_(None))
        .order_by(File.created_at.desc())
    ).all())


def note_words(session: Session, user: User, course: Course) -> list[str]:
    """통합 노트의 단어장 낱말과 수식 이름(나온 차례)."""
    note = course_notes.get_or_create(session, user, course)
    from app.domain.models import NoteSection

    out: list[str] = []
    for sec in session.scalars(sa.select(NoteSection).where(NoteSection.note_id == note.id).order_by(NoteSection.position)):
        for it in [*(sec.terms or []), *(sec.formulas or [])]:
            name = str((it or {}).get("name") or "").strip()
            if name and name not in out:
                out.append(name)
    return out


def summary_keywords(session: Session, user: User, course: Course, file: File, text: str) -> list[str]:
    """올린 요약에서 읽은 키워드: 노트 단어장·수식 이름 가운데 요약에 나오는 것, 그다음 그 파일의 핵심 개념."""
    from app.domain.services.enrich import GENERIC_CONCEPTS, ensure_concepts

    low = text.casefold()
    words = [w for w in note_words(session, user, course) if len(w) >= 2 and w.casefold() in low]
    concepts, _, _ = ensure_concepts(session, user.id)
    for c in concepts.get(file.id, []):
        if c in GENERIC_CONCEPTS or len(c) < 2 or c.casefold() in {w.casefold() for w in words}:
            continue
        words.append(c)
    return words[:SUMMARY_KEYWORDS]
