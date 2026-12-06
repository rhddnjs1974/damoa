"""검색(위쪽 검색창, 11/16). M3 자료 탐색 성공률·시간을 재려고 만든다(인수인계 7절, search_events).

무엇을 찾나(모두 내 것만)
- 내가 올린 파일: 이름과 뽑아 둔 본문. 백업본·이전 버전(유사 파일 정리함)은 빼고 남은 파일만
- eClass 제출물: 이름과 본문(실물은 없어 과목 화면으로 연다)
- eClass 과제: 제목과 설명
- 강의 자료(주차 항목): 제목과 그 모듈 이름
- 과목: 이름과 과목 코드

어떻게 맞추나(외부 라이브러리 없음, data-model 10번 "처음에는 LIKE")
- 검색어를 공백으로 나눈 낱말이 모두 들어 있어야 한다(대소문자 무시, 순서 무관). 띄어쓰기가 다른
  "연결 리스트"와 "연결리스트"는 다르다(한계, docs/search.md).
- 점수: 제목·이름에 든 낱말 5점, 본문에 든 낱말 1.5점, 여러 낱말이 제목에 그대로 붙어 있으면 5점 더.

11/16 검토에서 고친 것
- DB에서 먼저 자를 때(종류마다 PER_KIND_LIMIT) 제목에 든 낱말 수로 정렬한 뒤 자른다. 예전에는 최근 순으로
  잘라 오래된 파일은 이름이 딱 맞아도 결과에서 빠졌다. 전체 수는 따로 센다.
- 파일 본문을 통째로 받아 오지 않는다. 본문에 낱말이 있는지는 DB가 알려 주고, 본문 글은 화면에 보일
  상위 결과의 스니펫에만 받는다.
- HTML 태그 지우기는 과제 설명(HTML)에만. 파일 본문(코드의 i < n 같은 글)을 지우던 문제. 태그·속성에만
  든 낱말(font, http)로 맞은 과제는 버린다. &nbsp; 같은 문자 참조를 푼다.
- 맥에서 올린 파일 이름은 한글이 자모로 풀린 형태(NFD)일 수 있어, 검색어를 NFC와 NFD 두 형태로 찾는다.
"""

from __future__ import annotations

import html
import re
import unicodedata
import uuid
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.domain.models import (
    Assignment,
    Course,
    CourseModule,
    File,
    FileOrigin,
    FileText,
    ModuleItem,
    Term,
)

MAX_TERMS = 8
MAX_QUERY_CHARS = 200
PER_KIND_LIMIT = 200  # 종류마다 DB에서 받아 올 후보 수 상한(제목이 맞는 것부터)
SNIPPET_CHARS = 140
SNIPPET_WINDOW = 600  # 스니펫을 만들 때 낱말 앞뒤로 정리할 원문 범위
KINDS = ("file", "assignment", "module_item", "course")
TITLE_POINTS = 5.0
BODY_POINTS = 1.5

_SPACES = re.compile(r"\s+")
# 문단·줄 태그는 띄어 쓰고, 글자 꾸밈 태그(<b>, <span> 등)는 붙여 쓴다("<b>술어</b>를" → "술어를").
# [^<>]로 '<'를 넘지 않게 해 '<'가 많고 '>'가 없는 글에서도 한 번에 끝난다(되돌아가며 다시 훑지 않음)
_BLOCK_TAGS = re.compile(r"</?(?:p|br|div|li|ul|ol|tr|td|th|table|h[1-6]|section|article)\b[^<>]*>", re.IGNORECASE)
_TAGS = re.compile(r"<[^<>]*>")
_SCRIPT_STYLE = re.compile(r"<(script|style)\b[^<>]*>.*?</\1\s*>", re.IGNORECASE | re.DOTALL)


@dataclass
class Hit:
    kind: str  # file / assignment / module_item / course
    id: uuid.UUID
    title: str
    score: float
    snippet: str | None = None
    course_id: uuid.UUID | None = None
    course_name: str | None = None
    term_name: str | None = None
    week_no: int | None = None
    when: datetime | None = None  # 정렬 보조(최근 것 먼저)
    has_content: bool = False  # 파일: 원본을 열 수 있는지(eClass 제출물은 이름만)
    origin: str | None = None
    url: str | None = None  # eClass 쪽 주소(강의 자료·과제). 서명 없는 주소만 저장돼 있다


def _nfc(text: str | None) -> str:
    return unicodedata.normalize("NFC", text or "")


def terms_of(query: str) -> list[str]:
    """검색어 → 낱말(NFC, 소문자, 중복 제거, 최대 MAX_TERMS개)."""
    words = _SPACES.split(_nfc(query).strip().lower()[:MAX_QUERY_CHARS])
    out: list[str] = []
    for w in words:
        if w and w not in out:
            out.append(w)
    return out[:MAX_TERMS]


def _like(term: str) -> str:
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


# 11/26 개념 검색: 이번 검색에서 낱말마다 같은 개념의 다른 말(스택 ↔ stack). search()가 정하고 _has가 읽는다
_ALIASES: ContextVar[dict[str, list[str]]] = ContextVar("search_aliases", default={})


def _has(column: sa.ColumnElement[str | None], term: str) -> sa.ColumnElement[bool]:
    """column에 낱말(또는 같은 개념의 다른 말)이 있는가. 한글이 자모로 풀린 형태(NFD)로 저장된 값도 잡는다."""
    words = [term, *_ALIASES.get().get(term, [])]
    forms = {f for w in words for f in (w, unicodedata.normalize("NFD", w))}
    return sa.or_(*[column.ilike(_like(f), escape="\\") for f in forms])


def _all_terms(columns: list[sa.ColumnElement[str | None]], terms: list[str]) -> sa.ColumnElement[bool]:
    """낱말마다 columns 중 하나에 들어 있어야 한다."""
    return sa.and_(*[sa.or_(*[_has(c, t) for c in columns]) for t in terms])


def _rank(column: sa.ColumnElement[str | None], terms: list[str]) -> sa.ColumnElement[int]:
    """column에 든 낱말 수(SQL). DB에서 자르기 전에 이 값으로 먼저 정렬한다."""
    return sum((sa.case((_has(column, t), 1), else_=0) for t in terms), sa.literal(0))


def clean_html(text: str | None) -> str:
    """HTML(과제 설명) → 글. script·style 내용을 빼고, 태그를 지우고, 문자 참조(&nbsp; 등)를 푼다."""
    no_code = _SCRIPT_STYLE.sub(" ", text or "")
    plain = html.unescape(_TAGS.sub("", _BLOCK_TAGS.sub(" ", no_code)))
    return _SPACES.sub(" ", plain).strip()


def _title_score(title: str, terms: list[str], query: str) -> tuple[float, int]:
    low = _nfc(title).lower()
    found = sum(1 for t in terms if t in low)
    score = TITLE_POINTS * found
    phrase = _nfc(query).strip().lower()
    if len(terms) > 1 and phrase and phrase in low:
        score += TITLE_POINTS
    return score, found


def snippet(body: str, terms: list[str], *, is_html: bool = False) -> str | None:
    """본문에서 낱말이 처음 나오는 곳 앞뒤 글자(공백은 하나로). 원문 전체가 아니라 그 주변만 정리한다."""
    if not body:
        return None
    raw = _nfc(body)
    low = raw.lower()
    hits = [p for p in (low.find(t) for t in terms) if p >= 0]
    if not hits:
        return None
    lo = max(0, min(hits) - SNIPPET_WINDOW // 3)
    hi = min(len(raw), lo + SNIPPET_WINDOW)
    piece = raw[lo:hi]
    text = clean_html(piece) if is_html else _SPACES.sub(" ", piece).strip()
    tl = text.lower()
    found = [p for p in (tl.find(t) for t in terms) if p >= 0]
    if not found:
        return None
    start = max(0, min(found) - SNIPPET_CHARS // 3)
    end = min(len(text), start + SNIPPET_CHARS)
    return ("…" if lo > 0 or start > 0 else "") + text[start:end] + ("…" if hi < len(raw) or end < len(text) else "")


def _count(session: Session, query: sa.Select[tuple[object, ...]]) -> int:
    return int(session.scalar(sa.select(sa.func.count()).select_from(query.order_by(None).limit(None).subquery())) or 0)


def _term_name(course: Course, term: Term | None) -> str | None:
    """결과에 붙일 학기 이름. 직접 만든 프로젝트 과목(11/26)은 학기 대신 '프로젝트', 모음(11/29)은 '모음'."""
    if course.is_project:
        return "프로젝트"
    if course.is_user_made:
        return "모음"
    return term.name if term else None


def _courses(session: Session, user_id: uuid.UUID, term_id: uuid.UUID | None) -> dict[uuid.UUID, tuple[Course, Term | None]]:
    query = sa.select(Course, Term).outerjoin(Term, Term.id == Course.term_id).where(Course.user_id == user_id)
    if term_id is not None:
        query = query.where(Course.term_id == term_id)
    return {c.id: (c, t) for c, t in session.execute(query).all()}


def search(
    session: Session,
    user_id: uuid.UUID,
    query: str,
    *,
    kinds: tuple[str, ...] = KINDS,
    term_id: uuid.UUID | None = None,
    limit: int = 50,
) -> tuple[list[Hit], int]:
    """(점수순 결과 상위 limit개, 맞은 전체 수)."""
    terms = terms_of(query)
    if not terms:
        return [], 0
    # 11/26: 사용자 자료의 '한글(영어)' 꼴에서 찾은 짝으로 같은 개념의 다른 말도 찾는다(app/domain/services/enrich.py)
    from app.domain.services.enrich import expand_query_terms

    aliases = {k: [a.lower() for a in v] for k, v in expand_query_terms(session, user_id, terms).items()}
    token = _ALIASES.set(aliases)
    try:
        return _search(session, user_id, query, terms, aliases, kinds=kinds, term_id=term_id, limit=limit)
    finally:
        _ALIASES.reset(token)


def _search(session: Session, user_id: uuid.UUID, query: str, terms: list[str], aliases: dict[str, list[str]], *,
            kinds: tuple[str, ...], term_id: uuid.UUID | None, limit: int) -> tuple[list[Hit], int]:
    courses = _courses(session, user_id, term_id)
    course_ids = list(courses)
    hits: list[Hit] = []
    total = 0

    def course_meta(course_id: uuid.UUID | None) -> dict[str, object]:
        pair = courses.get(course_id) if course_id is not None else None
        if pair is None:
            return {"course_id": None, "course_name": None, "term_name": None}
        course, term = pair
        return {"course_id": course.id, "course_name": course.name, "term_name": _term_name(course, term)}

    if "file" in kinds:
        body_flags = [sa.case((_has(FileText.text, t), 1), else_=0) for t in terms]
        q = (
            sa.select(File, *body_flags)
            .outerjoin(FileText, FileText.file_id == File.id)
            .where(
                File.user_id == user_id,
                File.origin.in_([FileOrigin.USER_UPLOAD, FileOrigin.LMS_SUBMISSION, FileOrigin.LMS_MATERIAL]),
                File.superseded_by_id.is_(None),
                _all_terms([File.filename, FileText.text], terms),
            )
        )
        if term_id is not None:
            q = q.where(File.course_id.in_(course_ids))
        total += _count(session, q)
        q = q.order_by(_rank(File.filename, terms).desc(), File.created_at.desc(), File.id).limit(PER_KIND_LIMIT)
        for file, *flags in session.execute(q).all():
            title_score, _ = _title_score(file.filename, terms, query)
            hits.append(
                Hit(
                    kind="file",
                    id=file.id,
                    title=file.filename,
                    score=title_score + BODY_POINTS * sum(flags),
                    week_no=file.week_no,
                    when=file.modified_at or file.created_at,
                    has_content=file.storage_key is not None,
                    origin=str(file.origin),
                    **course_meta(file.course_id),  # type: ignore[arg-type]
                )
            )

    if "assignment" in kinds and course_ids:
        q = sa.select(Assignment).where(
            Assignment.course_id.in_(course_ids), _all_terms([Assignment.title, Assignment.description], terms)
        )
        q = q.order_by(_rank(Assignment.title, terms).desc(), Assignment.due_at.desc().nulls_last(), Assignment.id)
        matched = 0
        for a in session.scalars(q.limit(PER_KIND_LIMIT)).all():
            body = clean_html(a.description)
            hay = f"{_nfc(a.title)} {_nfc(body)}".lower()
            if not all(t in hay for t in terms):
                continue  # 태그·속성(font, http)이나 문자 참조(nbsp)에만 든 낱말로 맞은 것
            matched += 1
            title_score, _ = _title_score(a.title, terms, query)
            body_hits = sum(1 for t in terms if t in _nfc(body).lower())
            hits.append(
                Hit(
                    kind="assignment",
                    id=a.id,
                    title=a.title,
                    score=title_score + BODY_POINTS * body_hits,
                    snippet=snippet(body, terms),
                    when=a.due_at,
                    url=a.html_url,
                    **course_meta(a.course_id),  # type: ignore[arg-type]
                )
            )
        total += matched

    if "module_item" in kinds and course_ids:
        q = (
            sa.select(ModuleItem, CourseModule)
            .join(CourseModule, CourseModule.id == ModuleItem.module_id)
            .where(CourseModule.course_id.in_(course_ids), _all_terms([ModuleItem.title, CourseModule.name], terms))
        )
        total += _count(session, q)
        q = q.order_by(_rank(ModuleItem.title, terms).desc(), ModuleItem.id).limit(PER_KIND_LIMIT)
        for item, module in session.execute(q).all():
            title_score, _ = _title_score(item.title, terms, query)
            module_hits = sum(1 for t in terms if t in _nfc(module.name).lower())
            hits.append(
                Hit(
                    kind="module_item",
                    id=item.id,
                    title=item.title,
                    score=title_score + BODY_POINTS * module_hits,
                    snippet=module.name,
                    week_no=item.week_no if item.week_no is not None else module.week_no,
                    url=item.html_url or item.external_url,
                    **course_meta(module.course_id),  # type: ignore[arg-type]
                )
            )

    if "course" in kinds:
        for course, term in courses.values():
            name = _nfc(f"{course.name} {course.course_code or ''}").lower()
            if all(t in name for t in terms):
                total += 1
                title_score, _ = _title_score(course.name, terms, query)
                hits.append(
                    Hit(
                        kind="course",
                        id=course.id,
                        title=course.name,
                        score=title_score + 2.0,
                        course_id=course.id,
                        course_name=course.name,
                        term_name=_term_name(course, term),
                        when=term.start_at if term else None,
                    )
                )

    # 같은 점수면 최근 것 먼저(날짜 없는 것은 맨 뒤). naive datetime.timestamp()는 윈도우에서 1970년에 OSError가 나서 0을 쓴다
    hits.sort(key=lambda h: (-h.score, -(h.when.timestamp() if h.when else 0.0), h.title))
    top = hits[:limit]
    _fill_file_snippets(session, top, terms + [a for v in aliases.values() for a in v])
    return top, total


def _fill_file_snippets(session: Session, top: list[Hit], terms: list[str]) -> None:
    """화면에 보일 파일 결과에만 본문을 받아 스니펫을 만든다(본문은 HTML이 아니므로 태그를 지우지 않는다)."""
    ids = [h.id for h in top if h.kind == "file"]
    if not ids:
        return
    texts = dict(session.execute(sa.select(FileText.file_id, FileText.text).where(FileText.file_id.in_(ids))).all())
    for h in top:
        if h.kind == "file":
            h.snippet = snippet(texts.get(h.id) or "", terms)
