"""분류 안 된 파일을 묶어 '새 프로젝트로 만들까요?' 제안(11/28 팀 회의 결정). 설명은 docs/classification.md 같은 이름 절.

자동 분류는 이미 있는 과목(eClass 수업 과목, 직접 만든 프로젝트 과목)에만 넣는다. 어느 과목에도 맞지 않는 파일은
'분류 안 됨'에 쌓인다. 여기서는 그 파일 가운데 서로 관련 있어 보이는 것을 묶어 이름 후보·파일 목록·이유 한 줄을 낸다.
사용자가 고르기 전에는 아무것도 만들지 않는다(suggest_groups는 읽기만, 개념이 비어 있는 파일의 개념 채우기만 저장).

- 자체 계산이다. 외부 AI를 부르지 않는다(비용 0, 같은 자료면 늘 같은 결과).
- 관련성 근거(정한 값은 아래 상수):
  1. 파일 이름의 공통 낱말('캡스톤_회의록_1', '캡스톤_발표' → 캡스톤)
  2. 본문 핵심 개념(file_texts.concepts, services/enrich.ensure_concepts) 두 개가 공통(스택·큐)
  3. 같은 때 올림(올린 시각 created_at 사이가 SESSION_GAP 안으로 이어짐) + 개념 하나가 공통
  올린 폴더 경로는 서버가 저장하지 않으므로(uploads.folder_of: 분류 근거로만 쓰고 버림) 쓰지 않는다.
- 흔한 말은 묶음 근거로 쓰지 않는다: 불용어, 파일 이름에 흔한 말(최종, copy, 스캔 등), 이미 있는 과목 이름에 든 낱말,
  이미 분류된 파일에서 GENERIC_COURSES개 이상 과목에 나오는 낱말·개념.
- 고르는 법: 근거 하나(낱말, 개념 두 개, 같은 때+개념 하나)를 공유하는 파일 모음을 후보로 두고, 점수(근거 무게 x 파일 수)가
  큰 후보부터 고른다. 한 파일은 한 묶음에만 든다. 고른 뒤 아직 남은 파일 중 묶음 파일 절반 이상과 관련 있는 파일을 더한다.
- 대상: 내가 올린 파일(USER_UPLOAD) 중 과목 없음, 옛 판 아님(superseded_by_id 없음), 빈 파일 아님, 거르기 규칙
  (services/skip_rules.py)에 걸리지 않음. 지운 파일은 행이 없으므로 저절로 빠진다.

만들기(create_group_project)는 한 트랜잭션이다: 프로젝트(과 그 과목)를 만들고 고른 파일을 옮긴 뒤 한 번 commit한다.
중간에 실패하면 rollback해 프로젝트만 생기는 일이 없다. 파일 옮기기는 화면의 '옮기기'와 같은 길(uploads.apply_correction)이라
분류 기록은 사용자가 정한 값(final_course_id, decided_at)으로 남고, 새 분류 기록을 만들지 않는다(지표 계산은 docs 참고).
"""

from __future__ import annotations

import hashlib
import math
import re
import time
import uuid
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.domain.enrich.terms import GENERIC_CONCEPTS, normalize_term
from app.domain.models import (
    CollectionType,
    Course,
    CourseKind,
    File,
    FileOrigin,
    FileText,
    Project,
    ProjectKind,
    ProjectScope,
    Source,
    User,
)
from app.domain.models.projects import new_project_course
from app.domain.services.metrics import log_event
from app.domain.services.portfolio import TEMPLATES, clean_sections
from app.domain.services.skip_rules import skip_reason
from app.domain.services.uploads import apply_correction

__all__ = [
    "MAX_CREATE_FILES",
    "MIN_GROUP_FILES",
    "GroupProjectError",
    "GroupFile",
    "GroupSuggestion",
    "SuggestionResult",
    "create_group_project",
    "group_key",
    "name_terms",
    "suggest_groups",
]

# --- 정한 값 ----------------------------------------------------------------------------------------------------------
MIN_GROUP_FILES = 3  # 정한 값. 이보다 적게 관련된 파일은 제안하지 않는다(2개는 우연히 겹치기 쉽다)
MAX_GROUP_FILES = 100  # 정한 값. 한 근거가 이보다 많은 파일에 걸리면 너무 넓은 말로 보고 후보에서 뺀다
MAX_GROUPS = 10  # 정한 값. 한 번에 돌려주는 제안 수(화면은 몇 개만 펼치고 나머지는 '더 보기')
SESSION_GAP = timedelta(minutes=10)  # 정한 값. 올린 시각이 이 안으로 이어지면 '같은 때 올림'
GENERIC_COURSES = 2  # 정한 값. 이미 분류된 파일에서 이 수 이상 과목에 나오는 낱말·개념은 흔한 말로 보고 근거에서 뺀다
# 근거 무게(정한 값). 이름 낱말이 가장 확실하고(사람이 붙인 이름), 개념 두 개, 같은 때+개념 하나 순
WEIGHT_NAME = 1.0
WEIGHT_CONCEPTS = 0.8
WEIGHT_SESSION = 0.6
# 더하기 단계의 두 파일 관련 점수(정한 값): 이름 낱말 공통 1.0, 개념 두 개 이상 1.0, 개념 하나 0.5, 같은 때 0.5. 1.0 이상이면 관련
RELATED_SCORE = 1.0
COVER_RATIO = 2 / 3  # 정한 값. 이유 줄에 적는 근거는 묶음 파일의 이 비율 이상이 가진 것만
MAX_NAME_CANDIDATES = 3
MAX_CREATE_FILES = 200  # 만들기 한 번에 옮기는 파일 수 상한(정한 값)
# 제안을 열 때 개념을 새로 뽑아도 되는 본문 글자 합 상한(정한 값). 11/29 실측: 150만 자에 약 1.8초(docs). 넘으면 저장된 개념만 쓴다
CONCEPT_FILL_CHARS = 1_000_000
NAME_CHARS = 60  # 이름 후보 길이 상한

# 파일 이름에 흔하지만 무엇에 대한 파일인지 말해 주지 않는 낱말(정한 값). 본문 불용어(terms._STOP_*)와 GENERIC_CONCEPTS도 함께 뺀다
_NAME_STOP = set(
    """최종 최최종 진짜최종 수정 수정본 복사본 사본 완성 완성본 제출 제출용 초안 버전 파일 문서 새문서 제목 없음 제목없음 사진 이미지 스캔
    캡처 화면 녹음 메모 필기 노트 레포트 리포트 과제물 숙제 중간 기말 퀴즈 카카오톡 받은 다운로드 첨부 양식 서식 백업 임시 기타
    final copy draft img image scan screenshot screen capture photo dsc untitled document doc docx hwp hwpx pptx xlsx pdf png jpg jpeg
    new old ver version rev revised edit edited backup temp tmp kakao kakaotalk talk download report homework assignment quiz exam
    midterm lab memo note notes file files misc etc""".split()
)
_STOP_NAME_ALL: set[str] | None = None


def _name_stop() -> set[str]:
    global _STOP_NAME_ALL
    if _STOP_NAME_ALL is None:
        from app.domain.enrich import terms

        _STOP_NAME_ALL = _NAME_STOP | terms._STOP_KO | terms._STOP_EN | GENERIC_CONCEPTS
    return _STOP_NAME_ALL


# 한글 덩어리, 영어 대문자 약어(CPU), 낱말(capstone, Meeting). 숫자·기호는 나눔표로 본다. CamelCase도 나눈다
_NAME_PART = re.compile(r"[가-힣]+|[A-Z]+(?![a-z])|[A-Z]?[a-z]+")
_SPACE = re.compile(r"\s+")


def _is_ko(word: str) -> bool:
    return "가" <= word[:1] <= "힣"


def name_terms(filename: str) -> dict[str, str]:
    """파일 이름의 낱말(정규화 꼴 → 보이는 꼴). 확장자는 뺀다. 한글 2음절 이상, 영어 3자 이상. 흔한 말은 뺀다."""
    stem = filename.rsplit(".", 1)[0] if "." in filename[1:] else filename
    out: dict[str, str] = {}
    stop = _name_stop()
    for m in _NAME_PART.finditer(stem):
        raw = m.group(0)
        if _is_ko(raw):
            if len(raw) < 2:
                continue
            norm = normalize_term(raw)
        else:
            if len(raw) < 3:
                continue
            norm = raw.lower()
        if norm in stop:
            continue
        out.setdefault(norm, norm if _is_ko(raw) else raw)
    return out


def _josa(word: str, with_final: str, without_final: str) -> str:
    """받침에 따라 조사를 고른다(캡스톤이, 스택·큐가). 영어는 끝 글자가 모음 글자면 받침 없음으로 본다."""
    last = word[-1:] if word else ""
    if _is_ko(last):
        return with_final if (ord(last) - 0xAC00) % 28 else without_final
    return without_final if last.lower() in "aeiouy" else with_final


@dataclass
class GroupFile:
    id: uuid.UUID
    filename: str
    created_at: datetime
    modified_at: datetime | None
    why: str  # 이 파일이 왜 들었는지 짧게


@dataclass
class GroupSuggestion:
    key: str  # 파일 id 모음으로 만든 열쇠(화면이 '숨기기'에 쓴다). 같은 파일 묶음이면 늘 같다
    basis: str  # name / concepts / session: 묶음을 처음 만든 근거
    reason: str  # 사람이 읽을 이유 한 줄
    names: list[str]  # 이름 후보(첫째가 기본값)
    files: list[GroupFile]
    score: float


@dataclass
class SuggestionResult:
    groups: list[GroupSuggestion]
    pool: int  # 살펴본 분류 안 된 파일 수
    elapsed_ms: float
    # 개념 상태: ready(이미 다 있음) / filled(이번에 새로 뽑음, 본문을 다 읽어 느림) / skipped(본문이 많아 저장된 개념만 씀)
    concepts: str = "ready"


def group_key(file_ids: Iterable[uuid.UUID]) -> str:
    joined = ",".join(sorted(str(i) for i in file_ids))
    return hashlib.sha256(joined.encode("ascii")).hexdigest()[:20]


@dataclass
class _Item:
    id: uuid.UUID
    filename: str
    created_at: datetime
    modified_at: datetime | None
    names: dict[str, str]  # 정규화 → 보이는 꼴(앞붙이 낱말 포함)
    concepts: list[str]
    session: int = 0


@dataclass
class _Candidate:
    basis: str
    label: tuple[str, ...]
    members: set[int] = field(default_factory=set)


def _aware(when: datetime) -> datetime:
    return when if when.tzinfo is not None else when.replace(tzinfo=UTC)


def _ensure_concepts_if_needed(session: Session, user_id: uuid.UUID) -> str:
    """개념이 비었거나 규칙 판이 옛것인 보이는 파일이 있으면 채운다(연관 자료와 같은 함수, 그 안에서 commit).

    ensure_concepts는 그 사용자 본문 전체를 다시 읽으므로 본문이 길면 느리다(실측은 docs). 본문 합이 CONCEPT_FILL_CHARS를
    넘으면 채우지 않고 이미 저장된 개념만 쓴다(이름·올린 때 근거는 그대로). 돌려주는 값: ready / filled / skipped."""
    from app.domain.services.enrich import CONCEPTS_VERSION, ensure_concepts

    visible = sa.and_(File.user_id == user_id, File.superseded_by_id.is_(None))
    stale = session.scalar(
        sa.select(FileText.id).join(File, File.id == FileText.file_id)
        .where(visible, sa.or_(FileText.concepts_method.is_(None), FileText.concepts_method != CONCEPTS_VERSION))
        .limit(1)
    )
    if stale is None:
        return "ready"
    total = session.scalar(
        sa.select(sa.func.coalesce(sa.func.sum(FileText.char_count), 0)).join(File, File.id == FileText.file_id).where(visible)
    ) or 0
    if total > CONCEPT_FILL_CHARS:
        return "skipped"
    ensure_concepts(session, user_id)
    return "filled"


def _expand_prefixes(items: Sequence[_Item]) -> None:
    """붙여 쓴 이름('캡스톤회의록')이 다른 파일의 낱말('캡스톤')로 시작하면 그 낱말도 가진 것으로 본다."""
    vocab: dict[str, str] = {}
    for it in items:
        for norm, shown in it.names.items():
            vocab.setdefault(norm, shown)
    for it in items:
        extra: dict[str, str] = {}
        for norm in it.names:
            min_len = 2 if _is_ko(norm) else 4
            for k in range(min_len, len(norm)):
                head = norm[:k]
                if head in vocab and head not in it.names:
                    extra[head] = vocab[head]
        it.names.update(extra)


def _pair_score(a: _Item, b: _Item, name_ok: set[str], concept_ok: set[str]) -> float:
    score = 0.0
    if any(n in name_ok for n in a.names.keys() & b.names.keys()):
        score += 1.0
    shared = sum(1 for c in set(a.concepts) & set(b.concepts) if c in concept_ok)
    score += 1.0 if shared >= 2 else 0.5 if shared == 1 else 0.0
    if a.session == b.session:
        score += 0.5
    return score


def suggest_groups(session: Session, user_id: uuid.UUID, *, fill_concepts: bool = True) -> SuggestionResult:
    """분류 안 된 파일 묶음 제안. 읽기만 한다(개념이 빈 파일이 있으면 채우는 것만 저장)."""
    started = time.perf_counter()
    filled = _ensure_concepts_if_needed(session, user_id) if fill_concepts else "skipped"
    rows = session.execute(
        sa.select(File.id, File.filename, File.origin, File.course_id, File.created_at, File.modified_at, File.size_bytes,
                  FileText.concepts)
        .outerjoin(FileText, FileText.file_id == File.id)
        .where(File.user_id == user_id, File.superseded_by_id.is_(None))
    ).all()
    course_names = [_SPACE.sub("", n).lower() for n in session.scalars(sa.select(Course.name).where(Course.user_id == user_id))]

    # 이미 분류된 파일로 흔한 말 찾기: 낱말·개념마다 나오는 과목 수
    name_courses: dict[str, set[uuid.UUID]] = defaultdict(set)
    concept_courses: dict[str, set[uuid.UUID]] = defaultdict(set)
    items: list[_Item] = []
    for fid, filename, origin, course_id, created_at, modified_at, size, concepts in rows:
        if course_id is not None:
            for norm in name_terms(filename):
                name_courses[norm].add(course_id)
            for c in concepts or []:
                concept_courses[c].add(course_id)
            continue
        if origin != FileOrigin.USER_UPLOAD or size == 0 or skip_reason(filename) is not None:
            continue
        items.append(_Item(fid, filename, _aware(created_at), modified_at,
                           name_terms(filename), [c for c in (concepts or []) if c not in GENERIC_CONCEPTS]))
    items.sort(key=lambda it: (it.created_at, it.filename, str(it.id)))
    _expand_prefixes(items)
    sess = 0
    for i, it in enumerate(items):
        if i and it.created_at - items[i - 1].created_at > SESSION_GAP:
            sess += 1
        it.session = sess

    def name_usable(norm: str) -> bool:
        if len(name_courses.get(norm, ())) >= GENERIC_COURSES:
            return False
        return not any(norm in cn for cn in course_names)  # 이미 있는 과목 이름에 든 낱말이면 그 과목과 겹친다

    name_ok = {n for it in items for n in it.names if name_usable(n)}
    concept_ok = {c for it in items for c in it.concepts if len(concept_courses.get(c, ())) < GENERIC_COURSES}

    # 후보: 근거 하나를 공유하는 파일 모음
    cands: dict[tuple[str, tuple[str, ...]], _Candidate] = {}

    def add(basis: str, label: tuple[str, ...], idx: int) -> None:
        cands.setdefault((basis, label), _Candidate(basis, label)).members.add(idx)

    session_sizes = Counter(it.session for it in items)
    for idx, it in enumerate(items):
        for n in it.names:
            if n in name_ok:
                add("name", (n,), idx)
        usable = sorted({c for c in it.concepts if c in concept_ok})
        for i in range(len(usable)):
            for j in range(i + 1, len(usable)):
                add("concepts", (usable[i], usable[j]), idx)
        if session_sizes[it.session] >= MIN_GROUP_FILES:
            for c in usable:
                add("session", (str(it.session), c), idx)
    weights = {"name": WEIGHT_NAME, "concepts": WEIGHT_CONCEPTS, "session": WEIGHT_SESSION}
    order = {"name": 0, "concepts": 1, "session": 2}
    live = [c for c in cands.values() if MIN_GROUP_FILES <= len(c.members) <= MAX_GROUP_FILES]

    assigned: set[int] = set()
    chosen: list[tuple[_Candidate, set[int]]] = []
    while len(chosen) < MAX_GROUPS:
        best: tuple[tuple[float, int, int, tuple[str, ...]], _Candidate, set[int]] | None = None
        for c in live:
            members = c.members - assigned
            if len(members) < MIN_GROUP_FILES:
                continue
            # 점수가 크면 먼저, 같으면 이름 근거 → 파일 많은 쪽 → 낱말 순(늘 같은 결과)
            rank = (-weights[c.basis] * len(members), order[c.basis], -len(members), c.label)
            if best is None or rank < best[0]:
                best = (rank, c, members)
        if best is None:
            break
        _, cand, members = best
        chosen.append((cand, set(members)))
        assigned |= members
        live = [c for c in live if len(c.members - assigned) >= MIN_GROUP_FILES]

    # 더하기: 남은 파일 중 묶음 파일 절반 이상과 관련 있는 파일(한 번만 훑고, 더한 파일로 다시 넓히지 않는다)
    extra_why: dict[int, str] = {}
    for cand, members in chosen:
        snapshot = sorted(members)
        need = math.ceil(len(snapshot) / 2)
        for idx, it in enumerate(items):
            if idx in assigned or len(members) >= MAX_GROUP_FILES:
                continue
            hits = [m for m in snapshot if _pair_score(it, items[m], name_ok, concept_ok) >= RELATED_SCORE]
            if len(hits) >= need:
                members.add(idx)
                assigned.add(idx)
                extra_why[idx] = f"묶음 파일 {len(snapshot)}개 중 {len(hits)}개와 이름·개념·올린 때가 겹침"

    groups = [_describe(cand, members, items, name_ok, concept_ok, weights, extra_why) for cand, members in chosen]
    groups.sort(key=lambda g: (-g.score, g.key))
    return SuggestionResult(groups, len(items), round((time.perf_counter() - started) * 1000, 1), filled)


def _describe(cand: _Candidate, members: set[int], items: Sequence[_Item], name_ok: set[str], concept_ok: set[str],
              weights: dict[str, float], extra_why: dict[int, str]) -> GroupSuggestion:
    group = [items[i] for i in sorted(members, key=lambda i: (items[i].created_at, items[i].filename))]
    n = len(group)
    need = max(2, math.ceil(n * COVER_RATIO))
    name_count: Counter[str] = Counter(t for it in group for t in it.names if t in name_ok)
    shown: dict[str, str] = {}
    for it in group:
        for t, s in it.names.items():
            shown.setdefault(t, s)
    concept_count: Counter[str] = Counter(c for it in group for c in set(it.concepts) if c in concept_ok)

    def top(counter: Counter[str], first: Sequence[str], k: int) -> list[str]:
        picked = [t for t in first if counter.get(t, 0) >= need]
        rest = sorted((t for t, c in counter.items() if c >= need and t not in picked), key=lambda t: (-counter[t], -len(t), t))
        return (picked + rest)[:k]

    main_names = top(name_count, cand.label if cand.basis == "name" else (), 2)
    main_concepts = top(concept_count, cand.label if cand.basis == "concepts" else
                        (cand.label[1:] if cand.basis == "session" else ()), 2)
    # 이름 하나가 다른 이름에 들어 있으면(캡스톤 / 캡스톤회의록) 짧은 쪽만 둔다
    main_names = [t for t in main_names if not any(t != o and t.startswith(o) for o in main_names)]

    def cover(k: int) -> str:
        return "" if k >= n else f"({n}개 중 {k}개)"

    name_part = ""
    if main_names:
        word = shown[main_names[0]]
        name_part = f"파일 이름에 '{word}'{_josa(word, '이', '가')} 공통{cover(name_count[main_names[0]])}"
    concept_part = ""
    # 11/29 이름 근거로 이미 적은 낱말은 개념에서 다시 적지 않는다('캡스톤'이 공통, 개념 캡스톤이 공통)
    shown_words = {normalize_term(shown[t]) for t in main_names}
    main_concepts = [c for c in main_concepts if normalize_term(c) not in shown_words]
    if main_concepts:
        words = "·".join(main_concepts)
        k = min(concept_count[c] for c in main_concepts)
        concept_part = f"개념 {words}{_josa(main_concepts[-1], '이', '가')} 공통{cover(k)}"
    same_session = len({it.session for it in group}) == 1
    session_part = "같은 때 올림" if same_session else ""
    ordered = {"name": [name_part, concept_part, session_part], "concepts": [concept_part, name_part, session_part],
               "session": [session_part, concept_part, name_part]}[cand.basis]
    parts = [p for p in ordered if p]

    names: list[str] = []
    if main_names:
        names.append(shown[main_names[0]])
        if len(main_names) > 1:
            names.append(f"{shown[main_names[0]]} {shown[main_names[1]]}")
    if main_concepts:
        names.append("·".join(main_concepts))
    if not names:
        names.append("새 프로젝트")
    names = [x[:NAME_CHARS] for x in dict.fromkeys(names)][:MAX_NAME_CANDIDATES]

    files: list[GroupFile] = []
    group_index = {id(it): i for i, it in enumerate(items)}
    for it in group:
        bits: list[str] = []
        has_names = [shown[t] for t in main_names if t in it.names]
        if has_names:
            bits.append("이름에 " + "·".join(f"'{w}'" for w in has_names))
        has_concepts = [c for c in main_concepts if c in it.concepts]
        if has_concepts:
            bits.append("개념 " + "·".join(has_concepts))
        why = ", ".join(bits) or extra_why.get(group_index[id(it)], "") or "같은 때 올린 파일과 개념이 겹침"
        files.append(GroupFile(it.id, it.filename, it.created_at, it.modified_at, why))
    return GroupSuggestion(
        key=group_key(f.id for f in files), basis=cand.basis, reason=", ".join(parts), names=names, files=files,
        score=round(weights[cand.basis] * n, 2),
    )


# --- 만들기 ------------------------------------------------------------------------------------------------------------


class GroupProjectError(ValueError):
    """만들기를 받을 수 없음. status: 404(내 파일이 아님·없음) 또는 409(이미 과목에 든 파일 등)."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


def create_group_project(
    session: Session,
    user: User,
    title: str,
    file_ids: Sequence[uuid.UUID],
    *,
    kind: ProjectKind | None = None,
    scope: ProjectScope | None = None,
    removed_count: int | None = None,
) -> tuple[Project, int]:
    """프로젝트 과목을 만들고 파일을 옮긴다. 한 번만 commit한다(중간에 실패하면 아무것도 남지 않음). (프로젝트, 옮긴 수)."""
    clean, ids, files = _check_create(session, user, title, file_ids, "프로젝트")

    kind = kind or ProjectKind.TEAM_PROJECT
    template = next(t for t in TEMPLATES.values() if t.kind == kind)
    try:
        project = Project(user_id=user.id, kind=template.kind, title=clean[:255], template_key=template.key,
                          related_course_id=None, sections=clean_sections(template, []), is_public=False)
        project.course = new_project_course(project, scope)  # 학교 안·밖은 고르지 않으면 기본 규칙(default_scope)
        session.add(project)
        session.flush()
        by_id = {f.id: f for f in files}
        for fid in ids:
            apply_correction(session, user, by_id[fid], project.course.id, None)
        log_event(session, "classify.group_project_created", user_id=user.id, props={
            "files": len(ids), "removed": max(0, int(removed_count or 0)), "scope": str(project.course.project_scope),
        })
        session.commit()
    except Exception:
        session.rollback()
        raise
    return project, len(ids)


def _check_create(
    session: Session, user: User, title: str, file_ids: Sequence[uuid.UUID], what: str
) -> tuple[str, list[uuid.UUID], list[File]]:
    """만들기 요청 검사(프로젝트·모음 같게). (다듬은 이름, 겹침 없앤 id, 파일)."""
    clean = " ".join((title or "").split())
    if not clean:
        raise GroupProjectError(f"{what} 이름을 적어 주세요")
    ids = list(dict.fromkeys(file_ids))
    if not ids:
        raise GroupProjectError("옮길 파일을 하나 이상 남겨 주세요")
    if len(ids) > MAX_CREATE_FILES:
        raise GroupProjectError(f"한 번에 {MAX_CREATE_FILES}개까지 옮길 수 있습니다")
    files = list(session.scalars(sa.select(File).where(File.id.in_(ids), File.user_id == user.id)).all())
    if len(files) != len(ids):
        raise GroupProjectError("파일을 찾을 수 없습니다", 404)  # 남의 파일인지 없는 파일인지 알리지 않는다
    if any(f.course_id is not None or f.superseded_by_id is not None or f.origin != FileOrigin.USER_UPLOAD for f in files):
        raise GroupProjectError("이미 과목에 들어갔거나 옮길 수 없는 파일이 있습니다. 화면을 새로 고친 뒤 다시 해 주세요", 409)
    return clean, ids, files


def create_group_collection(
    session: Session,
    user: User,
    title: str,
    file_ids: Sequence[uuid.UUID],
    *,
    collection_type: CollectionType = CollectionType.OTHER,
    removed_count: int | None = None,
) -> tuple[Course, int]:
    """11/29 묶음으로 모음을 만들고 파일을 옮긴다(회의 '프로젝트로 만들지 않은 분류'). 프로젝트 만들기와 같은 검사·기록,
    한 번만 commit. 같은 이름의 모음이 이미 있으면 400(모음 API와 같은 규칙). (모음 과목, 옮긴 수)."""
    clean, ids, files = _check_create(session, user, title, file_ids, "모음")
    same = session.scalar(
        sa.select(Course.id).where(
            Course.user_id == user.id, Course.kind == CourseKind.COLLECTION, sa.func.lower(Course.name) == clean.lower()
        ).limit(1)
    )
    if same is not None:
        raise GroupProjectError("같은 이름의 모음이 이미 있습니다. 다른 이름을 적어 주세요")
    try:
        course = Course(user_id=user.id, source=Source.MANUAL, kind=CourseKind.COLLECTION,
                        collection_type=collection_type, name=clean[:255])
        session.add(course)
        session.flush()
        by_id = {f.id: f for f in files}
        for fid in ids:
            apply_correction(session, user, by_id[fid], course.id, None)
        log_event(session, "classify.group_collection_created", user_id=user.id, props={
            "files": len(ids), "removed": max(0, int(removed_count or 0)), "type": str(collection_type),
        })
        session.commit()
    except Exception:
        session.rollback()
        raise
    return course, len(ids)
