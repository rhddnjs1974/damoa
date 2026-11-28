"""이미 정리된 폴더 올리기의 짝 맞추기(11/28 팀 회의 결정). 자체 구현, 외부 라이브러리 없음.

사용자가 과목별 폴더로 정리해 둔 자료(예: "2026-2학기/자료구조/1주차.pdf")를 올릴 때, 폴더 이름을 내 과목(수업 과목과
직접 만든 프로젝트 과목)에 짝지어 화면에 보인다. 사용자가 짝을 확인·고친 뒤 한 번에 넣는다(uploads.store_uploads의 assigned).
여기서는 짝만 찾고 아무것도 저장하지 않는다. 폴더 이름은 짝을 찾는 데만 쓰고 남기지 않는다.

규칙(docs/classification.md '이미 정리된 폴더 올리기')
1. 폴더 경로를 이름 목록으로 나눈다("정리/2026-2학기/자료구조/3주차" → 정리, 2026-2학기, 자료구조, 3주차).
2. 학기 폴더("2026-2학기", "2026년 2학기", "26-2", "2026 fall", "3-2", "2학기", "2026")는 과목으로 보지 않고 건너뛴다.
   연도·학기를 알면 같은 이름 과목이 여럿일 때 가르는 데 쓰고, 과목 학기와 다르면 짝을 짓지 않는다.
3. 주차 폴더("3주차", "week3", "W03", "제3주")는 과목으로 보지 않는다. 과목 폴더 아래 가까운 폴더부터 주차를 찾는다
   (분류기의 폴더 주차 규칙 그대로, 범위 "1~7주차"는 건너뜀). 과목 폴더 이름에 주차가 붙어 있으면("자료구조 3주차") 그것도 쓴다.
4. 위에서부터 학기 폴더가 아닌 이름을 과목 이름과 맞춰, 처음 짝이 되는 폴더를 과목 폴더로 본다. 주차 폴더를 만나면 멈춘다.
   (가) 같은 이름: 분반 떼기, 전각→반각, 공백·괄호·기호 빼기, 소문자로 바꾼 이름이 같다(timeline.course_key와 같은 방식).
   (나) 느슨하게 같은 이름: (가)에 더해 괄호 안 글자, 앞의 순번("01_", "1. "), 학기·주차 표기까지 뺀 이름이 같다.
   (가)에서 찾으면 (나)는 보지 않는다. 같은 단계에서 과목이 둘 이상이면 위의 학기 폴더로 가르고, 그래도 둘 이상이면
   '같은 이름 과목 여럿'으로 두고 사용자가 고르게 한다.
5. 짝이 되는 폴더가 없으면 학기 폴더를 건너뛴 첫 폴더를 과목 폴더로 보고 '짝 없음'으로 둔다. 이름이 한쪽을 품거나(3자 이상)
   비슷한 과목은 후보로만 보인다(자동으로 짝짓지 않는다).
6. 모든 폴더가 같은 맨 위 폴더 아래이고(폴더 하나를 놓음) 그 맨 위 폴더가 과목과 짝이 안 되는데, 그 아래 어딘가에 짝이 되는
   폴더가 있으면 맨 위 폴더는 담는 폴더로 보고 건너뛴다("내 자료/자료구조", "내 자료/운영체제"). 아래에도 짝이 없으면 맨 위 폴더
   하나를 과목 폴더로 본다(이름이 다른 과목 폴더 하나를 놓은 경우).
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.domain.classify.classifier import _week_from_folders  # 분류기의 폴더 주차 규칙을 그대로 쓴다
from app.domain.classify.similarity import name_similarity
from app.domain.models import Course, CourseKind, Project, ProjectStatus, Season, Term
from app.domain.normalize import parse_term_name, parse_week_no, split_section
from app.domain.services.timeline import course_key

__all__ = [
    "MAX_MATCH_FOLDERS",
    "CourseRef",
    "FolderPlace",
    "GroupMatch",
    "MatchPlan",
    "TermHint",
    "exact_key",
    "load_course_refs",
    "loose_key",
    "match_folders",
    "split_path",
    "term_of_folder",
]

MAX_MATCH_FOLDERS = 1000  # 한 번에 받는 폴더 경로 수(화면은 파일 500개까지 읽으므로 폴더도 그보다 적다)
MAX_SEGMENT = 100  # 폴더 이름 하나에서 보는 글자 수(uploads.MAX_FOLDER_NAME과 같음)
MIN_KEY = 2  # 이보다 짧은 이름은 짝을 짓지 않는다(빈 이름, 'A' 같은 것)
MIN_CONTAIN = 3  # 이름이 한쪽을 품는 후보는 이 글자 수 이상일 때만(정한 값. '영어'가 '영어회화'를 끌지 않게)
CANDIDATE_SIMILARITY = 0.5  # 이보다 비슷한 과목은 짝 없는 폴더의 후보로 보인다(정한 값)
MAX_CANDIDATES = 3

MATCHED = "matched"
AMBIGUOUS = "ambiguous"
NONE = "none"

_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_NON_WORD = re.compile(r"[\W_]+")
# 괄호 묶음: "(01)", "[CSE2010]", "【영어강의】", "<실습>"
_BRACKETED = re.compile(r"[(\[{<（［【〈《][^)\]}>）］】〉》]*[)\]}>）］】〉》]")
# 앞의 순번: "01_", "1. ", "3) ", "02 - "
_LEADING_ORDER = re.compile(r"^\s*\d{1,3}\s*[._\-)]\s*|^\s*\d{1,3}\s+(?=\D)")
# 이름 속 학기 표기: "2026-2", "2026년 2학기", "26-2학기", "2학기", "2026 fall"
_TERM_IN_NAME = re.compile(
    r"(?:19|20)\d{2}\s*(?:년도?|학년도)?\s*[-_.]?\s*[12]\s*학기|(?:19|20)\d{2}\s*[-_.]\s*[12](?!\d)|"
    r"(?<!\d)\d{2}\s*[-_.]\s*[12]\s*학기|(?<!\d)[12]\s*학기|"
    r"(?:19|20)\d{2}\s*[-_.]?\s*(?:spring|fall|autumn|summer|winter)|(?:spring|fall|autumn|summer|winter)\s*[-_.]?\s*(?:19|20)\d{2}",
    re.IGNORECASE,
)
# 이름 속 주차 표기("3주차", "week 3", "W03", "제3주")
_WEEK_IN_NAME = re.compile(
    r"(?:(?<![가-힣])제\s*)?(?<!\d)\d{1,2}\s*주차?(?![가-힣])|(?<![a-z])week\s*[-_.:#]?\s*\d{1,2}(?!\d)|(?<![a-z0-9])w\d{1,2}(?!\d)",
    re.IGNORECASE,
)

# 학기 폴더(이름 전체가 학기 표기일 때만). 연도·학기는 parse_term_name으로 읽는다
_TERM_FOLDER = [
    re.compile(r"(?:19|20)\d{2}\s*(?:년도?|학년도)?\s*[-_. ]?\s*[12]\s*(?:학기|semester|sem)?"),  # 2026-2, 2026년 2학기
    re.compile(r"\d{2}\s*[-_.]\s*[12]\s*(?:학기)?|\d{2}\s*년\s*[12]\s*학기"),  # 26-2, 26년 2학기
    re.compile(r"(?:19|20)\d{2}\s*(?:년도?|학년도)?\s*[-_. ]?\s*(?:여름|하계|겨울|동계)\s*(?:계절)?\s*(?:학기)?"),
    re.compile(r"(?:19|20)\d{2}\s*[-_. ]?\s*(?:spring|fall|autumn|summer|winter)(?:\s*semester)?"),
    re.compile(r"(?:spring|fall|autumn|summer|winter)(?:\s*semester)?\s*[-_. ]?\s*(?:19|20)\d{2}"),
    re.compile(r"[12]\s*학기|(?:여름|하계|겨울|동계)\s*(?:계절)?\s*학기"),  # 2학기(연도 모름)
    re.compile(r"(?:19|20)\d{2}\s*(?:년도?|학년도)?"),  # 2026, 2026년(학기 모름)
]
# 학년-학기("3-2", "3학년 2학기"). 연도를 모르므로 같은 이름 과목을 가르는 데는 쓰지 않는다
_GRADE_TERM = re.compile(r"[1-6]\s*(?:학년)?\s*[-_.]\s*[12]\s*(?:학기)?|[1-6]\s*학년\s*[12]\s*학기")
_TERM_FOLDER.append(_GRADE_TERM)


@dataclass(frozen=True)
class TermHint:
    """학기 폴더에서 읽은 학기. year·season을 모르면 None."""

    name: str  # 폴더 이름 그대로(화면 표시용)
    year: int | None
    season: Season | None


@dataclass(frozen=True)
class CourseRef:
    id: uuid.UUID
    name: str
    is_project: bool
    term_name: str | None = None
    term_year: int | None = None
    term_season: Season | None = None


@dataclass
class GroupMatch:
    """과목 폴더 하나(그 아래 파일 전부)의 짝."""

    key: str  # 과목 폴더 경로(맨 위부터 "/"로 이음). 폴더에 들지 않은 파일은 ""
    status: str  # matched / ambiguous / none
    course: CourseRef | None
    reason: str
    candidates: list[CourseRef] = field(default_factory=list)
    term_hint: str | None = None  # 위의 학기 폴더 이름(있으면)


@dataclass(frozen=True)
class FolderPlace:
    """받은 폴더 경로 하나가 어느 과목 폴더에 들고 몇 주차인지."""

    path: str  # 받은 그대로(화면이 파일과 다시 잇는 열쇠)
    group: str
    week_no: int | None
    week_reason: str | None


@dataclass
class MatchPlan:
    groups: list[GroupMatch]
    folders: list[FolderPlace]


# ---------- 이름 정규화 ----------


def _nfkc(text: str | None) -> str:
    return unicodedata.normalize("NFKC", text or "")


def exact_key(name: str | None) -> str:
    """(가) 같은 이름 비교용: 분반 떼기, 전각→반각, 공백·괄호·기호 빼기, 소문자. "자료구조 (01분반)" → "자료구조"."""
    return _NON_WORD.sub("", course_key(name))


def loose_key(name: str | None) -> str:
    """(나) 느슨한 비교용: (가)에 더해 괄호 안 글자, 앞의 순번, 학기·주차 표기를 뺀다.

    "01_자료구조[2026-2]" → "자료구조", "캡스톤디자인(1)" → "캡스톤디자인", "2026-2 운영체제" → "운영체제".
    """
    text = split_section(_nfkc(name))[0]
    text = _BRACKETED.sub(" ", text)
    text = _TERM_IN_NAME.sub(" ", text)
    text = _WEEK_IN_NAME.sub(" ", text)
    text = _LEADING_ORDER.sub("", text)
    return exact_key(text)


def split_path(path: str | None) -> list[str]:
    """폴더 경로를 이름 목록으로. 제어 문자·빈 이름·'.'·'..'은 버린다(uploads.folder_of와 같은 정리)."""
    parts = [_CONTROL.sub("", p).strip()[:MAX_SEGMENT] for p in (path or "").replace("\\", "/").split("/")]
    return [p for p in parts if p not in ("", ".", "..")]


def term_of_folder(name: str) -> TermHint | None:
    """이름 전체가 학기 표기면 그 학기, 아니면 None. "2026-2학기" → (2026, 가을), "3-2" → (모름, 모름)."""
    text = " ".join(_nfkc(name).lower().split()).strip(" ()[]{}【】_-.")
    if not any(p.fullmatch(text) for p in _TERM_FOLDER):
        return None
    if _GRADE_TERM.fullmatch(text):
        return TermHint(name, None, None)  # 학년-학기("3-2"): 연도를 모른다
    lead = re.match(r"\d+", text)
    if lead is not None and len(lead.group(0)) == 2:
        text = "20" + text  # 두 자리 연도: "26-2" → "2026-2"
    text = re.sub(r"((?:19|20)\d{2})\s*[_ ]\s*([12])(?![\d학])", r"\1-\2", text)  # "2026_2" → "2026-2"(학기 읽기 규칙이 '-'만 봄)
    parsed = parse_term_name(text)
    season = parsed.season if parsed.season != Season.OTHER else None
    return TermHint(name, parsed.year, season)


def _is_week_folder(name: str) -> bool:
    return parse_week_no(name) is not None


# ---------- 과목 목록 ----------


def load_course_refs(session: Session, user_id: uuid.UUID) -> list[CourseRef]:
    """짝을 지을 내 과목: 과목 고르기(CourseSelect)에 보이는 수업 과목, 보관하지 않은 프로젝트 과목, 모음(11/29).

    모음은 프로젝트처럼 학기가 없고 주차를 넣지 않는다(is_project=True)."""
    terms = {t.id: t for t in session.scalars(sa.select(Term).where(Term.user_id == user_id)).all()}
    refs: list[CourseRef] = []
    lectures = session.scalars(
        sa.select(Course).where(
            Course.user_id == user_id,
            Course.kind == CourseKind.LECTURE,
            sa.or_(Course.lms_state.is_not(None), Course.course_code.is_not(None)),
        )
    ).all()
    for c in lectures:
        term = terms.get(c.term_id) if c.term_id is not None else None
        season = term.season if term is not None and term.season != Season.OTHER else None
        refs.append(CourseRef(c.id, c.name, False, term.name if term else None, term.year if term else None, season))
    projects = session.execute(
        sa.select(Course)
        .join(Project, Project.course_id == Course.id)
        .where(Course.user_id == user_id, Course.kind == CourseKind.PROJECT, Project.status != ProjectStatus.ARCHIVED)
    ).scalars().all()
    refs += [CourseRef(c.id, c.name, True) for c in projects]
    collections = session.scalars(
        sa.select(Course).where(Course.user_id == user_id, Course.kind == CourseKind.COLLECTION)
    ).all()
    refs += [CourseRef(c.id, c.name, True) for c in collections]
    return sorted(refs, key=lambda r: (r.is_project, r.name))


# ---------- 짝 맞추기 ----------


@dataclass(frozen=True)
class _Found:
    status: str
    course: CourseRef | None
    reason: str
    candidates: tuple[CourseRef, ...] = ()
    named: bool = False  # 이름이 어느 과목과 같다(학기가 달라 짝을 못 지어도 이 폴더가 과목 폴더다)


def _same_term(course: CourseRef, hint: TermHint) -> bool | None:
    """과목 학기가 학기 폴더와 같은지. 어느 한쪽을 모르면 None."""
    if hint.year is None or course.term_year is None or course.is_project:
        return None
    if course.term_year != hint.year:
        return False
    if hint.season is None or course.term_season is None:
        return None
    return course.term_season == hint.season


def _settle(hits: list[CourseRef], hint: TermHint | None, reason: str) -> _Found:
    """같은 단계에서 찾은 과목들을 학기 폴더로 가른다."""
    several = "같은 이름 과목이 여럿입니다. 하나를 골라 주세요"
    if hint is None or hint.year is None:
        if len(hits) == 1:
            return _Found(MATCHED, hits[0], reason, named=True)
        return _Found(AMBIGUOUS, None, several, tuple(hits), named=True)
    same = [c for c in hits if _same_term(c, hint) is True]
    pool = same or [c for c in hits if _same_term(c, hint) is None]
    if len(pool) == 1:
        return _Found(MATCHED, pool[0], reason + (f", 학기 폴더({hint.name})와 학기가 같음" if same else ""), named=True)
    if len(pool) > 1:
        return _Found(AMBIGUOUS, None, several, tuple(pool), named=True)
    return _Found(NONE, None, f"이름은 같지만 학기 폴더({hint.name})와 과목 학기가 다릅니다", tuple(hits), named=True)


def _with(word: str) -> str:
    """받침에 따라 '과'·'와'(11/29: '과(와)' 대신). 한글이 아니면 끝 글자가 모음 글자일 때 '와'."""
    last = word.strip()[-1:] if word.strip() else ""
    if "가" <= last <= "힣":
        return "과" if (ord(last) - 0xAC00) % 28 else "와"
    return "와" if last.lower() in "aeiouy" else "과"


def _match(name: str, hint: TermHint | None, courses: Sequence[CourseRef]) -> _Found:
    ek, lk = exact_key(name), loose_key(name)
    if len(ek) >= MIN_KEY:
        exact = [c for c in courses if exact_key(c.name) == ek]
        if exact:
            return _settle(exact, hint, f"폴더 이름 '{name}'{_with(name)} 과목 이름이 같음")
    if len(lk) >= MIN_KEY:
        loose = [c for c in courses if loose_key(c.name) == lk]
        if loose:
            return _settle(loose, hint, f"폴더 이름 '{name}'에서 괄호·분반·순번·학기 표기를 빼면 과목 이름과 같음")
    return _Found(NONE, None, "이름이 같은 과목을 찾지 못했습니다", tuple(_candidates(name, courses)))


def _candidates(name: str, courses: Sequence[CourseRef]) -> list[CourseRef]:
    """짝 없는 폴더에 보일 후보(자동으로 짝짓지 않는다). 이름이 한쪽을 품거나 비슷한 과목, 비슷한 순."""
    lk = loose_key(name)
    if len(lk) < MIN_KEY:
        return []
    scored: list[tuple[float, CourseRef]] = []
    for c in courses:
        ck = loose_key(c.name)
        if len(ck) < MIN_KEY:
            continue
        contain = (len(ck) >= MIN_CONTAIN and ck in lk) or (len(lk) >= MIN_CONTAIN and lk in ck)
        score = name_similarity(lk, ck)
        if contain or score >= CANDIDATE_SIMILARITY:
            scored.append((max(score, CANDIDATE_SIMILARITY if contain else 0.0), c))
    scored.sort(key=lambda sc: (-sc[0], sc[1].name))
    return [c for _, c in scored[:MAX_CANDIDATES]]


_LOOSE_FILES = _Found(NONE, None, "과목 폴더에 들지 않은 파일입니다")


@dataclass(frozen=True)
class _Walk:
    """폴더 하나를 위에서부터 읽은 결과."""

    level: int | None  # 과목 폴더의 자리(segments 번호). 없으면 None
    found: _Found  # 과목 폴더의 짝(과목 폴더가 없으면 _LOOSE_FILES)
    hint: TermHint | None  # 과목 폴더 위의 학기 폴더(가장 가까운 것)
    after: int  # 과목 폴더 다음 자리(과목 폴더가 없으면 멈춘 자리). 주차는 여기부터 찾는다


def _walk(segments: Sequence[str], start: int, courses: Sequence[CourseRef]) -> _Walk:
    """규칙 2~5. 위에서부터 학기 폴더는 건너뛰고, 처음 이름이 과목과 같은 폴더를 과목 폴더로 본다."""
    hint: TermHint | None = None
    first: tuple[int, _Found, TermHint | None] | None = None  # 학기 폴더를 건너뛴 첫 폴더(규칙 5)
    i = start
    while i < len(segments):
        name = segments[i]
        term = term_of_folder(name)
        if term is not None:
            hint = term
            i += 1
            continue
        found = _match(name, hint, courses)
        if found.named:
            return _Walk(i, found, hint, i + 1)
        if _is_week_folder(name):
            break  # 주차 폴더 위에 과목 폴더가 없다
        if first is None:
            first = (i, found, hint)
        i += 1
    if first is not None:
        level, found, above = first
        return _Walk(level, found, above, level + 1)
    return _Walk(None, _LOOSE_FILES, hint, i)


def _shared_root(paths: Sequence[list[str]], courses: Sequence[CourseRef]) -> bool:
    """규칙 6: 맨 위 폴더가 모두 같고 과목과 짝이 안 되는데 그 아래에 짝이 되는 폴더가 있으면 True(건너뛴다)."""
    if not paths or any(not p for p in paths):
        return False  # 폴더에 들지 않은 파일이 있으면 여러 항목을 놓은 것이다
    root = paths[0][0]
    if any(p[0] != root for p in paths) or term_of_folder(root) is not None:
        return False
    if _match(root, None, courses).named:
        return False
    return any(_walk(p, 1, courses).found.named for p in paths if len(p) > 1)


def _week(segments: Sequence[str], w: _Walk) -> tuple[int | None, str | None]:
    """과목 폴더 아래 가까운 폴더부터 주차. 없으면 과목 폴더 이름에 붙은 주차("자료구조 3주차")."""
    week, reason = _week_from_folders(list(segments[w.after:]))
    if week is not None or w.level is None:
        return week, reason
    course = w.found.course
    if course is not None and parse_week_no(course.name) is not None:
        return None, None  # 과목 이름 자체에 주차 꼴이 있으면 폴더 이름의 주차로 보지 않는다
    return _week_from_folders([segments[w.level]])


def match_folders(folders: Sequence[str], courses: Sequence[CourseRef]) -> MatchPlan:
    """폴더 경로들(파일마다 폴더 부분, 폴더에 들지 않은 파일은 "")을 과목 폴더로 묶고 과목과 짝짓는다."""
    unique = list(dict.fromkeys(folders))
    split = [split_path(f) for f in unique]
    start = 1 if _shared_root(split, courses) else 0
    groups: dict[str, GroupMatch] = {}
    places: list[FolderPlace] = []
    for raw, segments in zip(unique, split, strict=True):
        w = _walk(segments, start, courses)
        key = "/".join(segments[: w.level + 1] if w.level is not None else segments[: w.after])
        if key not in groups:
            f = w.found
            groups[key] = GroupMatch(key, f.status, f.course, f.reason, list(f.candidates), w.hint.name if w.hint else None)
        week, week_reason = _week(segments, w)
        places.append(FolderPlace(raw, key, week, week_reason))
    ordered = sorted(groups.values(), key=lambda g: (g.key == "", g.key))
    return MatchPlan(ordered, places)
