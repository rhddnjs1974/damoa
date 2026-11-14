"""업로드 파일의 과목·주차 자동 분류 (자체 구현, 규칙 + 내용 유사도).

근거(과목마다 점수를 더한다)
1. 파일 이름에 과목명(분반 제외)이 들어 있음 / 일부가 들어 있음
2. 파일 이름의 토큰이 그 과목 eClass 항목 제목의 접두어와 같음(예: 이산수학 항목 "DM_강의01" → "DM")
3. 파일 이름이 그 과목 eClass 항목 제목·과제 제목과 비슷함(바이그램 다이스 계수)
4. 본문이 그 과목 자료와 비슷함(TF-IDF 코사인). 과목 자료 = 과목명·주차·항목·과제 제목과 설명,
   그리고 사용자가 이미 그 과목에 넣어 둔 파일의 본문(쓸수록 좋아진다)
5. 파일 날짜가 그 과목 학기 기간 안 / 그 과목 과제 마감 근처
날짜 신호(5)는 다른 근거가 있을 때만 더한다. 날짜만으로는 같은 학기 과목 여럿을 구분할 수 없다.
6. 같이 올린 파일(classify_batch): 분류 못 한 파일은 같은 묶음에서 확신 있게 넣은 파일을 따른다(조건은 아래)

주차: 파일 이름의 "N주차" → 맞은 eClass 항목의 주차 → 맞은 과제 마감일 → 파일 날짜의 학기 주차 순.
점수가 THRESHOLD보다 낮으면 분류하지 않는다(사용자가 직접 넣는다. 그것도 수정으로 센다).

결과에는 사람이 읽을 근거(reasons)를 담는다. 화면에서 "왜 여기로 갔는지"를 보여 주기 위해서다.
"""

from __future__ import annotations

import re
import uuid
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import PurePath

from app.domain.classify.similarity import TfIdf, compact, longest_common, name_similarity, normalize
from app.domain.normalize import parse_week_no

THRESHOLD = 0.35
MIN_MARGIN = 0.05  # 1위와 2위 차이가 이보다 작으면 넣지 않는다
NAME_FULL = 0.6
NAME_PARTIAL = 0.45
ALIAS = 0.55
ITEM_MATCH_MIN = 0.7  # 0.55는 "design_doc" ~ "c11_design"(0.62) 같은 우연한 일치를 잡았다(11/14 실측)
ITEM_WEIGHT = 0.5
ASSIGNMENT_WEIGHT = 0.4
CONTENT_MIN = 0.05
CONTENT_MAX = 0.5
CONTENT_SCALE = 1.5
DATE_IN_TERM = 0.15
DATE_OTHER_TERM_FACTOR = 0.45  # 0.7이면 2026년 파일이 2021년 과목으로 갔다(11/14 내 파일 dev 실측)
HEAD_NAME = 0.4  # 본문 첫 부분(표지·머리말)에 과목명
HEAD_CHARS = 3000
MIN_NAME_CHARS = 4  # 이보다 짧은 파일 이름('Q1')은 항목·과제 제목 비교에 쓰지 않는다
DUE_NEAR = 0.15
DUE_NEAR_ONLY = 0.3  # 다른 근거는 없지만 마감이 가까운 과목이 하나뿐일 때
DUE_WINDOW_BEFORE = timedelta(days=4)  # 마감 4일 전부터
DUE_WINDOW_AFTER = timedelta(days=1)  # 마감 하루 뒤까지(늦은 제출)
TERM_GRACE = timedelta(days=14)  # 학기 끝난 뒤 2주(기말 과제·정리)까지는 그 학기로 본다
MAX_WEEK = 20
# 같이 올린 파일(한 번에 끌어 놓은 묶음). 11/14 내 파일 dev 실측: 같은 묶음에서 확신 0.5 이상으로 넣은 파일이
# 가리키는 과목은 분류 못 한 동료 파일의 정답과 26쌍 모두 일치. 확신이 낮은 파일까지 쓰면 36:16, 수정 시각
# 10분 이내만으로는 29:17, 파일 이름 골격(Q1 ~ Q11)만으로는 0:9라 쓰지 않는다.
# 다른 과목 파일을 섞어 올린 묶음(다운로드 폴더)에서는 확신 있는 파일 하나가 나머지를 끌어가 틀림이 6% → 36%가
# 됐다. 그래서 확신 있는 파일이 묶음의 절반 이상이거나, 그 파일과 수정 시각이 가까운 파일만 넣는다
BATCH_ANCHOR_CONFIDENCE = 0.5
BATCH_MIN_SHARE = 0.5
BATCH_NEAR = timedelta(minutes=60)
BATCH_CONFIDENCE = 0.4  # 묶음 근거로만 넣은 파일의 확신도(화면에서 확인을 권하는 수준)

_ALIAS_TOKEN = re.compile(r"^([A-Za-z]{2,6})\d{0,3}$")  # "DM", "MLP", "cg01" → cg
_SPLIT = re.compile(r"[_\-\s\.]+")
# 과목을 가리키지 않는 흔한 말. 11/14 실측에서 지난 과목 항목 제목의 data·design·mid·unit 등이 별칭으로 잡혔다
_ALIAS_STOPWORDS = frozenset(
    "lec lect lecture quiz hw lab week wk unit mid final exam data design essay top bonus ch chap chapter part "
    "project proj report note notes slide slides test intro team ppt pdf doc file print sol solution answer "
    "review syllabus homework assign task day class sample example ex ref nlp".split()
)


@dataclass(frozen=True)
class ItemRef:
    title: str
    week_no: int | None


@dataclass(frozen=True)
class AssignmentRef:
    title: str
    due_at: datetime | None


@dataclass
class CourseCandidate:
    id: uuid.UUID
    name: str  # 원문(분반 포함)
    base_name: str  # 분반을 뗀 이름
    term_name: str | None
    term_start: datetime | None
    term_end: datetime | None
    is_current: bool = False
    items: list[ItemRef] = field(default_factory=list)  # 모듈 이름도 여기에 넣는다(주차 정보 포함)
    assignments: list[AssignmentRef] = field(default_factory=list)
    profile_text: str = ""
    aliases: set[str] = field(default_factory=set)
    week_start: datetime | None = None  # 1주차 월요일 0시. 없으면 term_start

    def contains(self, when: datetime) -> bool:
        if self.term_start is None:
            return False
        end = (self.term_end or self.term_start + timedelta(weeks=17)) + TERM_GRACE
        return self.term_start <= when <= end

    def week_of(self, when: datetime) -> int | None:
        start = self.week_start or self.term_start
        if start is None or when < start:
            return None
        week = (when - start).days // 7 + 1
        return week if week <= MAX_WEEK else None


@dataclass
class Ranked:
    course_id: uuid.UUID
    course_name: str
    score: float


@dataclass
class Suggestion:
    course_id: uuid.UUID | None
    course_name: str | None
    week_no: int | None
    confidence: float
    score: float
    reasons: list[str]
    week_reason: str | None
    ranking: list[Ranked]  # 점수 상위 3개(설명·디버그용)


@dataclass
class _Score:
    value: float = 0.0
    reasons: list[str] = field(default_factory=list)
    item: ItemRef | None = None
    assignment: AssignmentRef | None = None
    name_hit: str | None = None  # 파일 이름에서 맞은 과목명(전체 또는 일부, 비교용)
    name_value: float = 0.0
    content_cos: float | None = None

    @property
    def filename_evidence(self) -> bool:
        return self.name_hit is not None or self.item is not None or self.assignment is not None or any(
            r.startswith("파일 이름의 '") for r in self.reasons
        )


def derive_aliases(candidates: Sequence[CourseCandidate]) -> None:
    """eClass 항목 제목의 영문 접두어(3번 이상 쓰인 것)를 과목 별칭으로. 여러 과목이 같이 쓰면 버린다."""
    per_course: dict[uuid.UUID, set[str]] = {}
    for c in candidates:
        counts: Counter[str] = Counter()
        for item in c.items:
            first = _SPLIT.split(item.title.strip(), maxsplit=1)[0]
            match = _ALIAS_TOKEN.match(first)
            if match:
                counts[match.group(1).lower()] += 1
        per_course[c.id] = {token for token, n in counts.items() if n >= 3 and token not in _ALIAS_STOPWORDS}
    owners: Counter[str] = Counter(t for tokens in per_course.values() for t in tokens)
    for c in candidates:
        c.aliases = {t for t in per_course[c.id] if owners[t] == 1}


def _score_filename(stem: str, c: CourseCandidate) -> _Score:
    s = _Score()
    fn = compact(stem)
    base = compact(c.base_name)
    if base.isascii():
        # 영문 과목명은 단어로만 맞춘다. 글자로 맞추면 'ACT'가 'practice' 안에서 잡힌다(11/14 내 파일 dev 실측)
        if base and f" {normalize(c.base_name)} " in f" {normalize(stem)} ":
            s.value += NAME_FULL
            s.name_hit, s.name_value = base, NAME_FULL
            s.reasons.append(f"파일 이름에 과목명 '{c.base_name}'")
    elif len(base) >= 2 and base in fn:
        s.value += NAME_FULL
        s.name_hit, s.name_value = base, NAME_FULL
        s.reasons.append(f"파일 이름에 과목명 '{c.base_name}'")
    elif len(base) >= 3:
        common = longest_common(base, fn)
        if len(common) >= 3 and len(common) / len(base) >= 0.5:
            s.value += NAME_PARTIAL * len(common) / len(base)
            s.name_hit, s.name_value = common, NAME_PARTIAL * len(common) / len(base)
            s.reasons.append(f"파일 이름에 과목명 일부 '{common}'")
    tokens: set[str] = set()
    for t in normalize(stem).split():
        tokens.add(t)
        if (m := _ALIAS_TOKEN.match(t)) is not None:
            tokens.add(m.group(1).lower())  # "cg05" → "cg"
    alias_hits = sorted(tokens & c.aliases)
    if alias_hits:
        s.value += ALIAS
        s.reasons.append(f"파일 이름의 '{alias_hits[0].upper()}'가 이 과목 eClass 항목 이름 앞부분과 같음")
    best_item, best_sim = None, 0.0
    if len(fn) < MIN_NAME_CHARS:
        return s
    for item in c.items:
        if _is_generic_title(item.title):
            continue  # "3주차" 같은 모듈 이름은 모든 과목에 있어 과목 근거가 못 된다(동점의 원인)
        sim = name_similarity(stem, item.title)
        if sim > best_sim:
            best_item, best_sim = item, sim
    if best_item is not None and best_sim >= ITEM_MATCH_MIN:
        s.value += ITEM_WEIGHT * best_sim
        s.item = best_item
        s.reasons.append(f"파일 이름이 eClass 항목 '{best_item.title}'와 비슷함({best_sim:.2f})")
    best_asg, best_asg_sim = None, 0.0
    for asg in c.assignments:
        sim = name_similarity(stem, asg.title)
        if sim > best_asg_sim:
            best_asg, best_asg_sim = asg, sim
    if best_asg is not None and best_asg_sim >= ITEM_MATCH_MIN:
        s.value += ASSIGNMENT_WEIGHT * best_asg_sim
        s.assignment = best_asg
        s.reasons.append(f"파일 이름이 과제 '{best_asg.title}'와 비슷함({best_asg_sim:.2f})")
    return s


_WEEK_WORDS = re.compile(r"제?\s*\d{1,2}\s*주차?|week\s*\d{1,2}|wk\s*\d{1,2}|w\d{1,2}", re.IGNORECASE)


def _is_generic_title(title: str) -> bool:
    """주차 표기만 있는 제목("3주차", "Week 03")인지."""
    return parse_week_no(title) is not None and not _WEEK_WORDS.sub("", normalize(title)).strip()


def _near_due(c: CourseCandidate, when: datetime) -> AssignmentRef | None:
    for asg in sorted(c.assignments, key=lambda a: a.due_at or datetime.max.replace(tzinfo=when.tzinfo)):
        if asg.due_at is not None and asg.due_at - DUE_WINDOW_BEFORE <= when <= asg.due_at + DUE_WINDOW_AFTER:
            return asg
    return None


def classify(
    filename: str,
    text: str,
    file_date: datetime,
    candidates: Sequence[CourseCandidate],
    tfidf: TfIdf | None = None,
) -> Suggestion:
    stem = PurePath(filename).stem
    if not candidates:
        return Suggestion(None, None, parse_week_no(stem), 0.0, 0.0, ["비교할 과목이 없습니다(먼저 eClass 동기화)"], None, [])

    scores = {c.id: _score_filename(stem, c) for c in candidates}

    # 파일 이름에서 맞은 과목명이 다른 과목에서 맞은 더 긴 이름 안에 들어 있으면(일반물리 ⊂ 일반물리실험)
    # 긴 쪽만 과목명 점수를 받는다
    hits = {s.name_hit for s in scores.values() if s.name_hit}
    for c in candidates:
        s = scores[c.id]
        if s.name_hit and any(s.name_hit != other and s.name_hit in other for other in hits):
            s.value -= s.name_value
            s.reasons = [r for r in s.reasons if not r.startswith("파일 이름에 과목명")]

    # 4-1) 본문 첫 부분에 과목명(보고서 표지, 강의 자료 머리말). 파일 이름에서 이미 과목명을 찾았으면 더하지 않는다
    if text.strip():
        head = text[:HEAD_CHARS]
        head_compact, head_norm = compact(head), f" {normalize(head)} "
        for c in candidates:
            s = scores[c.id]
            base = compact(c.base_name)
            if s.name_hit or len(base) < 2:
                continue
            found = f" {normalize(c.base_name)} " in head_norm if base.isascii() else (len(base) >= 3 and base in head_compact)
            if found:
                s.value += HEAD_NAME
                s.name_hit, s.name_value = base, HEAD_NAME
                s.reasons.append(f"본문 첫 부분에 과목명 '{c.base_name}'")

    # 4) 본문 유사도
    if text.strip() and tfidf is not None:
        sims = tfidf.similarities(text)
        for c in candidates:
            cos = sims.get(str(c.id), 0.0)
            if cos >= CONTENT_MIN:
                scores[c.id].value += min(CONTENT_MAX, cos * CONTENT_SCALE)
                # 공통어 설명은 비싸서(본문 단어 훑기) 최종 1위 과목에만 붙인다(아래)
                scores[c.id].reasons.append(f"본문이 이 과목 자료와 비슷함({cos:.2f})")
                scores[c.id].content_cos = cos

    # 5) 날짜: 다른 근거가 있는 과목에만 더하거나 깎는다
    in_term = {c.id for c in candidates if c.contains(file_date)}
    near = {c.id: a for c in candidates if c.id in in_term and (a := _near_due(c, file_date)) is not None}
    date_label = file_date.strftime("%Y-%m-%d")
    for c in candidates:
        s = scores[c.id]
        if s.value > 0:
            if c.id in in_term:
                s.value += DATE_IN_TERM
                s.reasons.append(f"파일 날짜({date_label})가 {c.term_name} 기간 안")
            elif in_term:
                s.value *= DATE_OTHER_TERM_FACTOR
            # 한 학기 과목이 여럿이면 거의 모든 날이 어느 과목 마감 근처다 → 파일 이름이 이 과목을 가리킬 때만
            if c.id in near and s.filename_evidence:
                s.value += DUE_NEAR
                s.reasons.append(f"파일 날짜가 과제 '{near[c.id].title}' 마감 근처")
                s.assignment = s.assignment or near[c.id]
        elif len(near) == 1 and c.id in near:
            s.value += DUE_NEAR_ONLY
            s.assignment = near[c.id]
            s.reasons.append(f"이 학기에 파일 날짜({date_label}) 근처 마감 과제가 있는 과목은 이것뿐('{near[c.id].title}')")

    ranked = sorted(candidates, key=lambda c: scores[c.id].value, reverse=True)
    ranking = [Ranked(c.id, c.name, round(scores[c.id].value, 3)) for c in ranked[:3]]
    top = ranked[0]
    top_score = scores[top.id].value
    second = scores[ranked[1].id].value if len(ranked) > 1 else 0.0
    # 11/14 dev 실측: 문턱을 낮추고 1·2위 차이로 보완하는 규칙은 정답 +4%p, 틀림 +4%p라 넣지 않았다
    if top_score < THRESHOLD:
        week = parse_week_no(stem)
        reasons = ["확실한 근거를 찾지 못해 분류하지 않았습니다"]
        if top_score > 0:
            reasons.append(f"가장 가까운 과목: {top.name}({top_score:.2f})")
        return Suggestion(None, None, week, 0.0, round(top_score, 3), reasons, None, ranking)
    if top_score - second < MIN_MARGIN:
        # 동점에 가까우면 아무 데나 넣지 않는다(잘못 넣은 파일은 엉뚱한 과목에 숨는다)
        tied = [c.name for c in ranked if top_score - scores[c.id].value < MIN_MARGIN][:3]
        reasons = [f"여러 과목이 같은 근거로 맞아 분류하지 않았습니다({', '.join(tied)})"]
        return Suggestion(None, None, parse_week_no(stem), 0.0, round(top_score, 3), reasons, None, ranking)

    margin = (top_score - second) / top_score
    confidence = round(min(1.0, top_score) * (0.6 + 0.4 * margin), 2)
    win = scores[top.id]
    if win.content_cos is not None and tfidf is not None:
        plain = f"본문이 이 과목 자료와 비슷함({win.content_cos:.2f})"
        shared = ", ".join(tfidf.top_terms(text, str(top.id)))
        if shared:
            win.reasons = [f"본문이 이 과목 자료와 비슷함({win.content_cos:.2f}, 공통어: {shared})" if r == plain else r for r in win.reasons]
    week, week_reason = _pick_week(stem, top, scores[top.id], file_date)
    return Suggestion(
        course_id=top.id,
        course_name=top.name,
        week_no=week,
        confidence=confidence,
        score=round(top_score, 3),
        reasons=scores[top.id].reasons,
        week_reason=week_reason,
        ranking=ranking,
    )


def _pick_week(stem: str, c: CourseCandidate, s: _Score, file_date: datetime) -> tuple[int | None, str | None]:
    week = parse_week_no(stem)
    if week is not None:
        return week, f"파일 이름의 {week}주차"
    if s.item is not None and s.item.week_no is not None:
        return s.item.week_no, f"eClass 항목 '{s.item.title}'의 주차"
    if s.assignment is not None and s.assignment.due_at is not None:
        week = c.week_of(s.assignment.due_at)
        if week is not None:
            return week, f"과제 '{s.assignment.title}' 마감일 기준 학기 {week}주차"
    if c.contains(file_date):
        week = c.week_of(file_date)
        if week is not None:
            return week, f"파일 날짜 기준 학기 {week}주차"
    return None, None


@dataclass(frozen=True)
class BatchFile:
    filename: str
    text: str
    file_date: datetime


def classify_batch(
    files: Sequence[BatchFile],
    candidates: Sequence[CourseCandidate],
    tfidf: TfIdf | None = None,
) -> list[Suggestion]:
    """한 번에 올린 파일 묶음을 분류한다. 먼저 하나씩 분류하고, 묶음 근거를 더한다."""
    results = [classify(f.filename, f.text, f.file_date, candidates, tfidf) for f in files]
    return apply_batch_context(files, results, candidates)


def apply_batch_context(
    files: Sequence[BatchFile],
    results: Sequence[Suggestion],
    candidates: Sequence[CourseCandidate],
) -> list[Suggestion]:
    """같이 올린 파일 중 확신 있게 넣은 파일이 모두 한 과목을 가리키면, 분류 못 한 파일도 그 과목에 넣는다.

    사진·압축 파일처럼 본문이 없는 파일은 혼자서는 근거가 없지만, 같은 폴더에서 함께 끌어 놓은 강의 자료가
    있으면 같은 과목일 가능성이 높다. 다만 다음 중 하나일 때만 넣는다.
    - 확신 있는 파일이 묶음의 절반 이상(한 과목 폴더를 통째로 끌어 놓은 경우)
    - 확신 있는 파일과 수정 시각이 BATCH_NEAR 이내(같은 때 만든·받은 파일)
    확신 있는 파일들이 서로 다른 과목을 가리키면(여러 과목을 섞어 올림) 아무것도 바꾸지 않는다.
    """
    out = list(results)
    anchor_idx = [i for i, r in enumerate(results) if r.course_id is not None and r.confidence >= BATCH_ANCHOR_CONFIDENCE]
    if not anchor_idx or len({results[i].course_id for i in anchor_idx}) != 1:
        return out
    course = next(c for c in candidates if c.id == results[anchor_idx[0]].course_id)
    whole_batch = len(anchor_idx) / len(results) >= BATCH_MIN_SHARE
    for i, (f, r) in enumerate(zip(files, results, strict=True)):
        if r.course_id is not None:
            continue
        near = [j for j in anchor_idx if abs(files[j].file_date - f.file_date) <= BATCH_NEAR]
        if not (whole_batch or near):
            continue
        stem = PurePath(f.filename).stem
        week, week_reason = _pick_week(stem, course, _Score(), f.file_date)
        if whole_batch:
            reason = f"같이 올린 파일 {len(results)}개 중 {len(anchor_idx)}개가 {course.name}(으)로 분류되어 함께 넣었습니다"
        else:
            reason = f"같이 올린 파일 중 수정 시각이 가까운 '{files[near[0]].filename}'이(가) {course.name}(으)로 분류되어 함께 넣었습니다"
        reasons = [reason]
        out[i] = Suggestion(
            course_id=course.id,
            course_name=course.name,
            week_no=week,
            confidence=BATCH_CONFIDENCE,
            score=r.score,
            reasons=reasons,
            week_reason=week_reason,
            ranking=r.ranking,
        )
    return out
