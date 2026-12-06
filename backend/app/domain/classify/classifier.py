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
7. 이전에 넣어 둔 내 파일(apply_prior_context): 그래도 못 넣은 파일은 이미 과목에 있는 내 파일 중 이름 꼴이 같거나
   수정 시각이 가까운 파일을 따른다(조건은 아래)

주차: 파일 이름의 "N주차" → 맞은 eClass 항목의 주차 → 맞은 과제 마감일 → 파일 날짜의 학기 주차 순.
점수가 THRESHOLD보다 낮으면 분류하지 않는다(사용자가 직접 넣는다. 그것도 수정으로 센다).

11/26 프로젝트 과목(is_project): 수업 과목과 같은 근거(1, 4, 6, 7과 폴더 이름)로 점수를 낸다. 다른 점은 셋이다.
- 주차를 정하지 않는다(프로젝트에는 주차가 없을 수 있다).
- 날짜(5): 학기 대신 프로젝트 기간을 쓴다. 기간 안이면 더하고, 기간이 있는데 밖이면 깎고, 기간이 없으면 그대로 둔다.
  수업 과목의 '다른 학기 감점'은 수업 과목끼리만 본다(프로젝트 기간 때문에 수업 과목 점수가 바뀌지 않게).
- 과목명이 흔한 말뿐이면("프로젝트", "팀 프로젝트") 이름 근거를 쓰지 않는다. 수업 과목 이름 안에 든 말이라
  수업 과목 파일을 끌어가기 때문이다.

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
# eClass에 제출한 파일과 크기(바이트)·확장자가 같음. 11/15 내 파일 실측: 크기가 같은 파일은 dev 12개·test 9개 모두
# 정답 과목이었다. 이름만 같은 것은 dev 17개 중 5개가 다른 과목('report' 같은 흔한 이름)이라 쓰지 않는다
SUBMISSION_MATCH = 0.9
# 이보다 작은 파일은 크기가 우연히 같을 수 있다(검토에서 찾음: 2KB짜리 다른 소스 파일이 제출물과 크기가 같아 그 과목으로 감)
SUBMISSION_MIN_BYTES = 10_000
# 폴더 이름 근거(폴더를 끌어 놓았을 때). 폴더마다 파일 이름과 같은 방식으로 재고, 가장 높은 폴더 하나에 이 비율을 곱해 더한다
FOLDER_WEIGHT = 0.8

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


@dataclass(frozen=True)
class SubmissionRef:
    """사용자가 eClass에 제출한 첨부 파일(이름·크기만. 동기화로 이미 알고 있음)."""

    filename: str
    size_bytes: int | None
    assignment: AssignmentRef | None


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
    submissions: list[SubmissionRef] = field(default_factory=list)
    profile_text: str = ""
    aliases: set[str] = field(default_factory=set)
    week_start: datetime | None = None  # 1주차 월요일 0시. 없으면 term_start
    # 11/26 프로젝트 과목. term_start·term_end는 프로젝트 기간(끝이 없으면 지금도 진행 중으로 본다), 주차 없음
    is_project: bool = False

    def contains(self, when: datetime) -> bool:
        if self.term_start is None:
            return False
        if self.is_project and self.term_end is None:
            return self.term_start <= when
        end = (self.term_end or self.term_start + timedelta(weeks=17)) + TERM_GRACE
        return self.term_start <= when <= end

    @property
    def name_usable(self) -> bool:
        """과목명을 이름 근거로 쓸 수 있는지. 프로젝트 과목 이름이 흔한 말뿐이면 쓰지 않는다."""
        return not (self.is_project and _is_generic_title(self.base_name))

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
    # 과목 화면에 직접 놓았는데 내용으로는 다른 과목으로 보일 때 그 과목(12/6 박해용, score는 확신 0~1)
    elsewhere: Ranked | None = None
    elsewhere_week: int | None = None  # 그 과목에서 본 주차(옮길 때 같이 넣는다)


@dataclass
class _Score:
    value: float = 0.0
    reasons: list[str] = field(default_factory=list)
    item: ItemRef | None = None
    assignment: AssignmentRef | None = None
    name_hit: str | None = None  # 파일·폴더 이름에서 맞은 과목명(전체 또는 일부, 비교용)
    name_value: float = 0.0
    name_reason: str | None = None
    alias_hit: bool = False
    content_cos: float | None = None

    @property
    def filename_evidence(self) -> bool:
        """파일(또는 폴더) 이름이 이 과목을 가리키는지."""
        return self.name_hit is not None or self.item is not None or self.assignment is not None or self.alias_hit

    def merge_folder(self, folder: _Score) -> None:
        """폴더 이름 근거를 FOLDER_WEIGHT만큼 더한다. 파일 이름에 없던 항목·과제·과목명 근거는 넘겨받는다."""
        self.value += FOLDER_WEIGHT * folder.value
        self.reasons += folder.reasons
        self.alias_hit = self.alias_hit or folder.alias_hit
        self.item = self.item or folder.item
        self.assignment = self.assignment or folder.assignment
        if self.name_hit is None and folder.name_hit is not None:
            self.name_hit, self.name_value = folder.name_hit, FOLDER_WEIGHT * folder.name_value
            self.name_reason = folder.name_reason


def split_folder(folder: str | None) -> tuple[str, ...]:
    """브라우저가 준 상대 경로의 폴더 부분을 이름 목록으로. "proj01/report_images" →("proj01", "report_images")."""
    parts = (folder or "").replace("\\", "/").split("/")
    return tuple(p.strip() for p in parts if p.strip() not in ("", ".", ".."))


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


def _score_filename(stem: str, c: CourseCandidate, label: str = "파일 이름") -> _Score:
    """이름 하나(파일 이름 또는 폴더 이름)로 과목 점수를 낸다. label은 근거 문장의 주어("파일 이름", "폴더 이름(proj01)")."""
    s = _Score()
    fn = compact(stem)
    base = compact(c.base_name) if c.name_usable else ""
    if not base:
        pass
    elif base.isascii():
        # 영문 과목명은 단어로만 맞춘다. 글자로 맞추면 'ACT'가 'practice' 안에서 잡힌다(11/14 내 파일 dev 실측)
        if base and f" {normalize(c.base_name)} " in f" {normalize(stem)} ":
            s.value += NAME_FULL
            s.name_hit, s.name_value = base, NAME_FULL
            s.name_reason = f"{label}에 과목명 '{c.base_name}'"
    elif len(base) >= 2 and base in fn:
        s.value += NAME_FULL
        s.name_hit, s.name_value = base, NAME_FULL
        s.name_reason = f"{label}에 과목명 '{c.base_name}'"
    elif len(base) >= 3:
        common = longest_common(base, fn)
        if len(common) >= 3 and len(common) / len(base) >= 0.5:
            s.value += NAME_PARTIAL * len(common) / len(base)
            s.name_hit, s.name_value = common, NAME_PARTIAL * len(common) / len(base)
            s.name_reason = f"{label}에 과목명 일부 '{common}'"
    if s.name_reason:
        s.reasons.append(s.name_reason)
    tokens: set[str] = set()
    for t in normalize(stem).split():
        tokens.add(t)
        if (m := _ALIAS_TOKEN.match(t)) is not None:
            tokens.add(m.group(1).lower())  # "cg05" → "cg"
    alias_hits = sorted(tokens & c.aliases)
    if alias_hits:
        s.value += ALIAS
        s.alias_hit = True
        s.reasons.append(f"{label}의 '{alias_hits[0].upper()}'가 이 과목 eClass 항목 이름 앞부분과 같음")
    best_item, best_sim = None, 0.0
    if len(fn) < MIN_NAME_CHARS:
        return s
    for item in c.items:
        if _is_generic_title(item.title):
            continue  # "3주차", "중간고사" 같은 제목은 어느 과목에나 있을 수 있어 과목 근거가 못 된다
        sim = name_similarity(stem, item.title)
        if sim > best_sim:
            best_item, best_sim = item, sim
    if best_item is not None and best_sim >= ITEM_MATCH_MIN:
        s.value += ITEM_WEIGHT * best_sim
        s.item = best_item
        s.reasons.append(f"{label}이 eClass 항목 '{best_item.title}'와 비슷함({best_sim:.2f})")
    best_asg, best_asg_sim = None, 0.0
    for asg in c.assignments:
        if _is_generic_title(asg.title):
            continue
        sim = name_similarity(stem, asg.title)
        if sim > best_asg_sim:
            best_asg, best_asg_sim = asg, sim
    if best_asg is not None and best_asg_sim >= ITEM_MATCH_MIN:
        s.value += ASSIGNMENT_WEIGHT * best_asg_sim
        s.assignment = best_asg
        s.reasons.append(f"{label}이 과제 '{best_asg.title}'와 비슷함({best_asg_sim:.2f})")
    return s


# normalize한 글자에 쓴다("Week_03" -> "week 03"). w3 앞에 글자·숫자가 있으면 주차가 아니다("hw3")
_WEEK_WORDS = re.compile(r"제?\s*\d{1,2}\s*주차?|week\s*\d{1,2}|wk\s*\d{1,2}|(?<![a-z0-9])w\d{1,2}", re.IGNORECASE)
# 주차 범위("1~7주차", "Week 1-8"). 폴더 이름에서 첫 숫자만 주차로 읽으면 전부 1주차가 된다
_WEEK_RANGE = re.compile(r"\d\s*[~\-–]\s*\d")


# 어느 과목에나 있을 수 있는 말. 이 말과 번호만으로 된 eClass 제목("중간고사", "과제 1", "Quiz 2")은 이름 비교에 쓰지 않는다.
# 11/14 내 파일 dev 실측: 폴더 "중간고사", "중간고사이전"이 한 과목에만 있던 항목 "중간고사"와 맞아 7개가 그 과목으로 갔다
_GENERIC_WORDS = frozenset(
    """중간고사 기말고사 중간 기말 시험 퀴즈 과제 레포트 리포트 보고서 공지 공지사항 안내 강의 강의자료 강의노트 자료
    수업 수업자료 실습 실습자료 출석 오리엔테이션 성적 정답 해설 풀이 참고 참고자료 발표 발표자료 팀 팀프로젝트 프로젝트
    제출 기타 및 midterm mid final exam test quiz homework hw assignment assign report notice lecture lec slides slide
    project proj lab practice reference material materials announcement submission team and of""".split()
)
_NUMBERED = re.compile(r"^\d+(차|회|번|장|강)?$")


def _is_generic_title(title: str) -> bool:
    """주차 표기, 흔한 말("중간고사", "과제"), 번호만으로 된 제목인지("3주차", "Week 03", "과제 1", "중간고사")."""
    words = _WEEK_WORDS.sub(" ", normalize(title)).split()
    return all(_NUMBERED.match(w) or w.strip("0123456789") in _GENERIC_WORDS for w in words)


def _near_due(c: CourseCandidate, when: datetime) -> AssignmentRef | None:
    for asg in sorted(c.assignments, key=lambda a: a.due_at or datetime.max.replace(tzinfo=when.tzinfo)):
        if asg.due_at is not None and asg.due_at - DUE_WINDOW_BEFORE <= when <= asg.due_at + DUE_WINDOW_AFTER:
            return asg
    return None


def _drop_shorter_name_hits(scores: dict[uuid.UUID, _Score]) -> None:
    """한 이름에서 맞은 과목명이 다른 과목에서 맞은 더 긴 이름 안에 들어 있으면(일반물리 ⊂ 일반물리실험)
    긴 쪽만 과목명 점수를 받는다."""
    hits = {s.name_hit for s in scores.values() if s.name_hit}
    for s in scores.values():
        if s.name_hit and any(s.name_hit != other and s.name_hit in other for other in hits):
            s.value -= s.name_value
            s.reasons = [r for r in s.reasons if r != s.name_reason]
            s.name_value, s.name_reason = 0.0, None  # name_hit은 남긴다(이름 근거가 있었다는 사실은 그대로)


def _week_from_names(stem: str, folders: Sequence[str]) -> tuple[int | None, str | None]:
    """파일 이름, 그다음 가까운 폴더부터 "N주차"를 찾는다."""
    week = parse_week_no(stem)
    if week is not None:
        return week, f"파일 이름의 {week}주차"
    return _week_from_folders(folders)


def _week_from_folders(folders: Sequence[str]) -> tuple[int | None, str | None]:
    """가까운 폴더부터 "N주차". 범위("1~7주차")인 폴더는 건너뛴다."""
    for name in reversed(folders):
        if _WEEK_RANGE.search(name):
            continue
        week = parse_week_no(name)
        if week is not None:
            return week, f"폴더 이름({name})의 {week}주차"
    return None, None


def classify(
    filename: str,
    text: str,
    file_date: datetime,
    candidates: Sequence[CourseCandidate],
    tfidf: TfIdf | None = None,
    folder: str | None = None,
    size: int | None = None,
) -> Suggestion:
    """folder: 폴더를 끌어 놓았을 때 브라우저가 준 상대 경로의 폴더 부분("proj01/report_images"). 없으면 None.
    size: 파일 크기(바이트). eClass에 제출한 파일과 같은 파일인지 볼 때 쓴다."""
    stem = PurePath(filename).stem
    folders = split_folder(folder)
    if not candidates:
        return Suggestion(None, None, _week_from_names(stem, folders)[0], 0.0, 0.0, ["비교할 과목이 없습니다(먼저 eClass 동기화)"], None, [])

    scores = {c.id: _score_filename(stem, c) for c in candidates}
    _drop_shorter_name_hits(scores)

    # 3-1) 폴더 이름. 폴더마다 파일 이름과 같은 방식으로 재고, 과목마다 가장 높은 폴더 하나를 FOLDER_WEIGHT만큼 더한다
    best_folder: dict[uuid.UUID, _Score] = {}
    for name in folders:
        per_course = {c.id: _score_filename(name, c, f"폴더 이름({name})") for c in candidates}
        _drop_shorter_name_hits(per_course)
        for cid, fs in per_course.items():
            if fs.value > 0 and (cid not in best_folder or fs.value > best_folder[cid].value):
                best_folder[cid] = fs
    for cid, fs in best_folder.items():
        scores[cid].merge_folder(fs)

    # 3-2) eClass에 제출한 파일과 같은 파일(크기·확장자). 주차는 그 과제의 마감일로
    if size is not None and size >= SUBMISSION_MIN_BYTES:
        suffix = PurePath(filename).suffix.lower()
        for c in candidates:
            sub = next(
                (x for x in c.submissions if x.size_bytes == size and PurePath(x.filename).suffix.lower() == suffix), None
            )
            if sub is not None:
                s = scores[c.id]
                s.value += SUBMISSION_MATCH
                s.assignment = s.assignment or sub.assignment
                where = f"과제 '{sub.assignment.title}'에 " if sub.assignment is not None else ""
                s.reasons.append(f"eClass {where}제출한 파일 '{sub.filename}'와 크기·형식이 같음")

    # 4-1) 본문 첫 부분에 과목명(보고서 표지, 강의 자료 머리말). 파일 이름에서 이미 과목명을 찾았으면 더하지 않는다
    if text.strip():
        head = text[:HEAD_CHARS]
        head_compact, head_norm = compact(head), f" {normalize(head)} "
        for c in candidates:
            s = scores[c.id]
            base = compact(c.base_name)
            if s.name_hit or len(base) < 2 or not c.name_usable:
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

    # 5) 날짜: 다른 근거가 있는 과목에만 더하거나 깎는다. 수업 과목의 학기 비교는 수업 과목끼리만(프로젝트는 아래)
    in_term = {c.id for c in candidates if not c.is_project and c.contains(file_date)}
    near = {c.id: a for c in candidates if c.id in in_term and (a := _near_due(c, file_date)) is not None}
    date_label = file_date.strftime("%Y-%m-%d")
    for c in candidates:
        s = scores[c.id]
        if c.is_project:
            if s.value > 0 and c.term_start is not None:
                if c.contains(file_date):
                    s.value += DATE_IN_TERM
                    s.reasons.append(f"파일 날짜({date_label})가 프로젝트 기간 안")
                else:
                    s.value *= DATE_OTHER_TERM_FACTOR
            continue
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
        week = _week_from_names(stem, folders)[0]
        reasons = ["확실한 근거를 찾지 못해 분류하지 않았습니다"]
        if top_score > 0:
            reasons.append(f"가장 가까운 과목: {top.name}({top_score:.2f})")
        return Suggestion(None, None, week, 0.0, round(top_score, 3), reasons, None, ranking)
    if top_score - second < MIN_MARGIN:
        # 동점에 가까우면 아무 데나 넣지 않는다(잘못 넣은 파일은 엉뚱한 과목에 숨는다)
        tied = [c.name for c in ranked if top_score - scores[c.id].value < MIN_MARGIN][:3]
        reasons = [f"여러 과목이 같은 근거로 맞아 분류하지 않았습니다({', '.join(tied)})"]
        return Suggestion(None, None, _week_from_names(stem, folders)[0], 0.0, round(top_score, 3), reasons, None, ranking)

    margin = (top_score - second) / top_score
    confidence = round(min(1.0, top_score) * (0.6 + 0.4 * margin), 2)
    win = scores[top.id]
    if win.content_cos is not None and tfidf is not None:
        plain = f"본문이 이 과목 자료와 비슷함({win.content_cos:.2f})"
        shared = ", ".join(tfidf.top_terms(text, str(top.id)))
        if shared:
            win.reasons = [f"본문이 이 과목 자료와 비슷함({win.content_cos:.2f}, 공통어: {shared})" if r == plain else r for r in win.reasons]
    week, week_reason = _pick_week(stem, top, scores[top.id], file_date, folders)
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


def _pick_week(
    stem: str, c: CourseCandidate, s: _Score, file_date: datetime, folders: Sequence[str] = ()
) -> tuple[int | None, str | None]:
    if c.is_project:
        return None, None  # 프로젝트 과목은 주차를 정하지 않는다(11/26)
    week = parse_week_no(stem)
    if week is not None:
        return week, f"파일 이름의 {week}주차"
    if s.item is not None and s.item.week_no is not None:
        return s.item.week_no, f"eClass 항목 '{s.item.title}'의 주차"
    week, reason = _week_from_folders(folders)
    if week is not None:
        return week, reason
    if s.assignment is not None and s.assignment.due_at is not None:
        week = c.week_of(s.assignment.due_at)
        if week is not None:
            return week, f"과제 '{s.assignment.title}' 마감일 기준 학기 {week}주차"
    if c.contains(file_date):
        week = c.week_of(file_date)
        if week is not None:
            return week, f"파일 날짜 기준 학기 {week}주차"
    return None, None


def place_in_course(
    filename: str, file_date: datetime, course: CourseCandidate, folder: str | None = None
) -> Suggestion:
    """사용자가 과목을 직접 고른 파일(과목 카드에 놓음). 과목은 그대로 두고 주차만 찾는다."""
    week, week_reason = _pick_week(PurePath(filename).stem, course, _Score(), file_date, split_folder(folder))
    return Suggestion(
        course_id=course.id,
        course_name=course.name,
        week_no=week,
        confidence=1.0,
        score=0.0,
        reasons=[f"{course.name} 카드에 직접 놓았습니다"],
        week_reason=week_reason,
        ranking=[],
    )


@dataclass(frozen=True)
class BatchFile:
    filename: str
    text: str
    file_date: datetime
    folder: str | None = None  # 폴더를 끌어 놓았을 때 상대 경로의 폴더 부분
    size: int | None = None  # 파일 크기(바이트)


@dataclass(frozen=True)
class PriorFile:
    """이미 과목에 들어 있는 내 파일(이전 요청에서 올린 것). 폴더 경로는 저장하지 않으므로 이름과 수정 시각만 쓴다."""

    filename: str
    file_date: datetime | None  # 브라우저가 알려 준 수정 시각. 모르면 None(시각 근거에 쓰지 않음)
    course_id: uuid.UUID
    # False: 자동 분류만 되고 사용자가 손대지 않은 확신 낮은 파일. 넣는 근거로는 쓰지 않고, 과목이 갈렸는지 볼 때만 쓴다
    trusted: bool = True


def classify_batch(
    files: Sequence[BatchFile],
    candidates: Sequence[CourseCandidate],
    tfidf: TfIdf | None = None,
    prior: Sequence[PriorFile] = (),
) -> list[Suggestion]:
    """한 번에 올린 파일 묶음을 분류한다. 먼저 하나씩 분류하고, 묶음 근거를 더한 뒤, 이전에 넣어 둔 내 파일 근거를 더한다."""
    results = [classify(f.filename, f.text, f.file_date, candidates, tfidf, f.folder, f.size) for f in files]
    results = apply_batch_context(files, results, candidates)
    return apply_prior_context(files, results, candidates, prior) if prior else results


def apply_batch_context(
    files: Sequence[BatchFile],
    results: Sequence[Suggestion],
    candidates: Sequence[CourseCandidate],
) -> list[Suggestion]:
    """같이 올린 파일 중 확신 있게 넣은 파일이 모두 한 과목을 가리키면, 분류 못 한 파일도 그 과목에 넣는다.

    사진·압축 파일처럼 본문이 없는 파일은 혼자서는 근거가 없지만, 같은 폴더에서 함께 끌어 놓은 강의 자료가
    있으면 같은 과목일 가능성이 높다. 다만 다음 중 하나일 때만 넣는다.
    - 확신 있는 파일이 그 범위의 절반 이상(한 과목 폴더를 통째로 끌어 놓은 경우)
    - 확신 있는 파일과 수정 시각이 BATCH_NEAR 이내(같은 때 만든·받은 파일)
    확신 있는 파일들이 서로 다른 과목을 가리키면(여러 과목을 섞어 올림) 아무것도 바꾸지 않는다.

    범위: 폴더 경로가 있으면 파일이 든 폴더부터 위로 올라가며, 확신 있는 파일이 처음 나오는 폴더(그 아래 전부)를
    본다. 경로가 없으면 묶음 전체.
    단, 놓은 폴더 바로 아래(깊이 1 이하)까지 올라가면 옆 하위 폴더의 파일은 쓰지 않고, 이 파일이 든 폴더의 위쪽
    폴더에 바로 들어 있는 파일만 쓴다. 학기 폴더를 통째로 놓으면 옆 하위 폴더가 다른 과목 폴더이기 때문이다
    (검토에서 찾음: 확신 있는 파일이 없는 과목 폴더의 사진이 학기 폴더까지 올라가 옆 과목으로 갔다).
    """
    out = list(results)
    parts = [split_folder(f.folder) for f in files]
    anchors = {i for i, r in enumerate(results) if r.course_id is not None and r.confidence >= BATCH_ANCHOR_CONFIDENCE}
    by_id = {c.id: c for c in candidates}
    for i, (f, r) in enumerate(zip(files, results, strict=True)):
        if r.course_id is not None or not anchors:
            continue
        for depth in range(len(parts[i]), -1, -1):
            prefix = parts[i][:depth]
            scope = [j for j in range(len(files)) if parts[j][:depth] == prefix]
            if depth <= 1 and parts[i]:
                # 놓은 폴더 맨 위: 이 파일의 위쪽 폴더에 바로 든 파일만(옆 하위 폴더는 다른 과목일 수 있다)
                scope = [j for j in scope if parts[j] == parts[i][: len(parts[j])]]
            scope_anchors = [j for j in scope if j in anchors]
            if scope_anchors:
                break
        course_ids = {results[j].course_id for j in scope_anchors}
        if len(course_ids) != 1:
            continue
        course = by_id[next(iter(course_ids))]
        near = [j for j in scope_anchors if abs(files[j].file_date - f.file_date) <= BATCH_NEAR]
        whole = len(scope_anchors) / len(scope) >= BATCH_MIN_SHARE
        if not (whole or near):
            continue
        where = f"폴더 '{'/'.join(prefix)}'" if prefix else "같이 올린 파일"
        if whole:
            whose = f"{where}의 파일" if prefix else where
            reason = f"{whose} {len(scope)}개 중 {len(scope_anchors)}개가 {course.name}(으)로 분류되어 함께 넣었습니다"
        else:
            among = f"{where}에서" if prefix else f"{where} 중"
            reason = f"{among} 수정 시각이 가까운 '{files[near[0]].filename}'이(가) {course.name}(으)로 분류되어 함께 넣었습니다"
        week, week_reason = _pick_week(PurePath(f.filename).stem, course, _Score(), f.file_date, parts[i])
        out[i] = Suggestion(
            course_id=course.id,
            course_name=course.name,
            week_no=week,
            confidence=BATCH_CONFIDENCE,
            score=r.score,
            reasons=[reason],
            week_reason=week_reason,
            ranking=r.ranking,
        )
    return out


# 이전에 넣어 둔 내 파일(다른 요청에서 올려 이미 과목이 정해진 파일). 같은 요청 안의 묶음 근거로도 못 넣은 파일에만 쓴다.
# 11/19 내 파일 dev 실측(쓰면서, 246개, 이전 정답 120·틀림 12): 수정 시각 근거를 가까운 파일 1개로도 쓰면 5·10·30·60분
# 모두 틀림 13(같은 학기 다른 과목 파일이 3분 차이로 있었음). 2개 이상이 모두 한 과목일 때만 쓰면 60분에서 정답 171·틀림 12.
# 180분은 정답 180·틀림 12였지만, 평가는 과목당 40개만 뽑아 실제보다 파일이 성기므로 같은 요청 안 묶음 근거(BATCH_NEAR)와 같은 60분으로 둔다
PRIOR_NEAR = BATCH_NEAR
PRIOR_MIN_NEAR = 2
PRIOR_CONFIDENCE = BATCH_CONFIDENCE
PRIOR_SKELETON_MIN_LETTERS = 3  # 이름 꼴에서 숫자를 뺀 글자가 이보다 적으면('Q1' → 'q') 꼴로 보지 않는다
# 이름 꼴 근거는 같은 꼴 파일이 이만큼 있거나, 그 과목 학기(끝난 뒤 2주까지)에 만든 새 파일일 때만 쓴다.
# 검토에서 찾음: 몇 학기 전 과목의 파일 1개로 이번 파일의 과목이 정해졌다(수정 시각 근거는 2개를 요구한다)
PRIOR_MIN_SHAPE = 2
# 카메라·캡처·메신저가 붙이는 이름. 어느 과목 파일이든 이 꼴이라 과목 근거가 못 된다
_SKELETON_STOPWORDS = frozenset(
    "img image dsc dscn pxl photo pic picture scan scanned screenshot screen shot capture kakaotalk mov vid video "
    "스크린샷 캡처 사진 제목 없음 새 문서 untitled document copy 복사본".split()
)
# 어느 과목에서나 번호만 바꿔 붙이는 말. 이 말(과 _GENERIC_WORDS, 위 목록)과 번호만 남는 꼴은 과목 근거가 못 된다.
# 검토에서 찾음: 'Chapter 3', '연습문제 2', 'data1', '회의록 3'이 꼴로 잡혀 다른 과목 파일 하나를 따라갔다
_SKELETON_NEUTRAL = frozenset(
    """download downloads file files chapter chap ch part section sec page pages note notes memo sample samples
    example examples ex exercise exercises problem problems question questions answer answers solution solutions sol
    data dataset main output out input result results test tmp temp new draft ver version rev doc docs handout
    summary week wk unit day 다운로드 파일 장 절 쪽 교재 연습문제 연습 문제 문항 예제 예시 회의록 슬라이드 노트 필기 메모
    요약 정리 결과 최종 수정 초안 샘플 데이터 출력 입력 버전 주 주차 차 회 번 강""".split()
)
# 브라우저·탐색기가 이름 겹침을 피하려 끝에 붙이는 번호("download (1)", "notes [2]"). 연작 번호가 아니다
_COPY_NUMBER = re.compile(r"(?:\s*[(\[]\s*\d{1,3}\s*[)\]])+\s*$")


def name_skeleton(filename: str) -> str | None:
    """번호만 바뀌는 연작 파일의 이름 꼴. "Lab3_clustering.ipynb" → "lab# clustering".

    끝에 괄호로 붙은 번호("download (1)")는 먼저 지운다. 숫자가 없거나, 숫자를 뺀 글자가 짧거나,
    흔한 말과 번호뿐인 이름("HW3", "3주차", "과제 1", "Chapter 3", "연습문제 2")이나
    카메라·캡처 이름("IMG_1234")이면 None. 어느 과목에나 있을 수 있는 꼴이라서다.
    """
    stem = normalize(_COPY_NUMBER.sub("", PurePath(filename).stem))
    if not re.search(r"\d", stem) or _is_generic_title(stem):
        return None
    words = stem.split()
    letters = [re.sub(r"\d+", "", w) for w in words]
    if sum(len(w) for w in letters) < PRIOR_SKELETON_MIN_LETTERS:
        return None
    if all(not w or w in _SKELETON_STOPWORDS or w in _SKELETON_NEUTRAL or w in _GENERIC_WORDS for w in letters):
        return None
    return " ".join(re.sub(r"\d+", "#", w) for w in words)


def apply_prior_context(
    files: Sequence[BatchFile],
    results: Sequence[Suggestion],
    candidates: Sequence[CourseCandidate],
    prior: Sequence[PriorFile],
) -> list[Suggestion]:
    """분류 못 한 파일을 이전에 넣어 둔 내 파일 근거로 넣는다(같은 요청 밖, 이미 과목이 정해진 파일).

    - 이름 꼴이 같은 내 파일(번호만 다른 연작: "Lab3_clustering" ~ "Lab5_clustering")이 모두 한 과목이고,
      그런 파일이 PRIOR_MIN_SHAPE개 이상이거나 새 파일 날짜가 그 과목 학기 안이면 그 과목
    - 수정 시각이 PRIOR_NEAR 이내인 내 파일이 PRIOR_MIN_NEAR개 이상이고 모두 한 과목이면 그 과목
    두 근거가 서로 다른 과목을 가리키거나, 한 근거 안에서 과목이 갈리면 넣지 않는다.
    넣는 근거는 신뢰하는 파일(trusted)이면서 후보에 있는 과목의 파일만 센다. 갈렸는지는 받은 파일 전부로 본다.
    신뢰하지 못한 파일이나 종료되어 후보에서 빠진 과목의 파일도 "이 시간대·이 꼴은 다른 과목에도 있다"는 반대 근거다
    (검토에서 찾음: 이런 파일을 아예 버리면 두 과목이 섞인 시간대의 사진이 한 과목으로 갔다).
    폴더 경로는 저장하지 않으므로(docs/classification.md 흐름 1) 이전 파일과의 폴더 비교는 하지 않는다.
    """
    by_id = {c.id: c for c in candidates}
    if not any(p.trusted and p.course_id in by_id for p in prior):
        return list(results)
    skeletons = [name_skeleton(p.filename) for p in prior]
    out = list(results)
    for i, (f, r) in enumerate(zip(files, results, strict=True)):
        if r.course_id is not None:
            continue
        key = name_skeleton(f.filename)
        shape_all = [p for p, k in zip(prior, skeletons, strict=True) if key is not None and k == key]
        near_all = [p for p in prior if p.file_date is not None and abs(p.file_date - f.file_date) <= PRIOR_NEAR]
        if len(near_all) < PRIOR_MIN_NEAR:
            near_all = []  # 가까운 파일 하나는 근거도 반대 근거도 아니다(dev 실측: 3분 차이 다른 과목 파일)
        courses = {p.course_id for p in shape_all + near_all}
        if len(courses) != 1:
            continue  # 근거가 없거나, 과목이 갈린다
        course = by_id.get(next(iter(courses)))
        if course is None:
            continue  # 후보에 없는 과목(종료 과목 등)
        same_shape = [p for p in shape_all if p.trusted]
        if len(same_shape) < PRIOR_MIN_SHAPE and not course.contains(f.file_date):
            same_shape = []
        near = [p for p in near_all if p.trusted]
        if len(near) < PRIOR_MIN_NEAR:
            near = []
        if not (same_shape or near):
            continue
        reasons: list[str] = []
        if same_shape:
            more = f" 등 {len(same_shape)}개" if len(same_shape) > 1 else ""
            reasons.append(f"이름 꼴이 같은 내 파일 '{same_shape[0].filename}'{more}이(가) {course.name}에 있어 함께 넣었습니다")
        if near:
            closest = min(near, key=lambda p: abs(p.file_date - f.file_date))  # type: ignore[operator]
            gap = round(abs(closest.file_date - f.file_date).total_seconds() / 60)  # type: ignore[operator]
            more = f" 등 {len(near)}개" if len(near) > 1 else ""
            when = f"수정 시각이 {gap}분 차이인" if gap else "수정 시각이 같은"
            reasons.append(f"{when} 내 파일 '{closest.filename}'{more}이(가) {course.name}에 있어 함께 넣었습니다")
        week, week_reason = _pick_week(PurePath(f.filename).stem, course, _Score(), f.file_date, split_folder(f.folder))
        out[i] = Suggestion(
            course_id=course.id,
            course_name=course.name,
            week_no=week,
            confidence=PRIOR_CONFIDENCE,
            score=r.score,
            reasons=reasons,
            week_reason=week_reason,
            ranking=r.ranking,
        )
    return out
