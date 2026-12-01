"""과목 단어 사전, 사전 교정, 핵심 개념(11/26, docs/enrich.md). 자체 구현, 표준 라이브러리만. DB 없음(순수 함수).

11/25 회의(최재원 제안): 전사·필기 인식 오타를 AI에게 통째로 맡기면 토큰이 많이 드니, 단어 사전으로 먼저 고친다.
사전은 외부 용어집이 아니라 **사용자가 그 과목에 올린 자료의 낱말**에서 만든다(위키류는 크롤링 금지이고 라이선스가
CC BY-SA 계열이라 교수님 기준에 걸림). 형태소 분석기 없이 쓰므로 낱말 끝의 흔한 조사·어미만 떼어 낸다.

- tokenize: 영어 낱말(3자 이상)과 한글 낱말(2음절 이상, 끝의 조사 하나를 뗌)
- build_dictionary: 여러 본문에서 낱말 빈도. 자주 나오는 낱말만 사전에 둔다
- bilingual_pairs: "스택(Stack)", "Stack(스택)" 꼴에서 한글·영어 짝을 찾는다(강의 자료에 흔함). 개념 검색이 두 말을 같이 본다
- correct_text: 사전에 없는 낱말 중 사전 낱말과 자모 하나(영어는 글자 하나)만 다른 것을 사전 낱말로 바꾼다. 보수적으로:
  3음절(영어 5자) 이상, 사전 쪽 빈도 MIN_TERM_COUNT 이상, 후보가 하나일 때만. 바꾼 것은 기록해 되돌릴 수 있게 한다
- concepts_of: 한 파일 본문에서 그 사용자 자료 전체에 비해 두드러진 낱말(tf-idf) 상위 몇 개
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

__all__ = [
    "GENERIC_CONCEPTS",
    "MIN_TERM_COUNT",
    "Correction",
    "bilingual_pairs",
    "build_dictionary",
    "concepts_of",
    "correct_text",
    "jamo",
    "normalize_term",
    "tokenize",
]

MIN_TERM_COUNT = 3  # 사전에 넣는 최소 빈도(정한 값). 한두 번 나온 낱말은 오타일 수 있어 교정 기준으로 쓰지 않는다
MAX_CONCEPTS = 8

_EN = re.compile(r"[A-Za-z][A-Za-z0-9+#]{2,30}")
_KO = re.compile(r"[가-힣]{2,12}")
# 끝에서 떼어 내는 조사·어미(긴 것부터). 형태소 분석이 아니라 흔한 꼴만
_PARTICLES = sorted(
    """은 는 이 가 을 를 의 에 에서 에게 으로 로 와 과 도 만 까지 부터 보다 처럼 이라 라고 이고 이며 이나 나 이다 입니다 합니다
    하는 하고 하면 해서 했다 한다 된다 되는 되고 에는 에도 으로는 로는 들은 들이 들을 들의 이란 란 이라는 라는""".split(),
    key=len,
    reverse=True,
)
_STOP_KO = set(
    """그리고 그러면 그래서 하지만 그런데 그러니까 이제 이거 이것 그거 그것 저거 우리 여러분 지금 오늘 내일 다음 이번 저번 지난
    여기 거기 이렇게 그렇게 저렇게 어떻게 무엇 뭔가 이런 그런 저런 어떤 모든 각각 경우 때문 정도 하나 두번 하면 있는 없는
    있다 없다 같은 같이 대한 대해 위해 통해 따라 관련 사용 방법 내용 부분 문제 정리 과제 수업 강의 교수님 학생 시간 생각
    사실 진짜 그냥 약간 일단 아마 한번 이번주 다음주 페이지 슬라이드 예를 예시 참고 확인 중요 시험 반드시 나온다""".split()
)
# 11/28: 어느 과목 자료에나 나오는 말이라 '연관 자료'의 겹치는 개념으로 쓰면 엉뚱한 자료를 잇는 낱말(스테이징·내 PC 확인에서
# '구조'로 필기와 녹음이 이어짐). 교정 사전에는 남기고 개념에서만 뺀다
GENERIC_CONCEPTS = set(
    """구조 방법 정의 개념 설명 결과 과정 처음 마지막 기본 종류 특징 성질 원리 목적 이유 차이 비교 관계 형태 단계 순서
    다음 이전 위치 부분 전체 경우 조건 상태 값을 사용 이용 구현 적용 처리 계산 표현 변환 연산 함수 변수 데이터 자료 정보 시스템
    문제 풀이 답안 정답 보기 참고 요약 정리 학습 공부 주차 장 절 그림 표 식 예제 연습 실습 과제 보고서 발표 팀 프로젝트
    정리하면 시간 공간 먼저 모두 직접 하나 손글씨 빈칸 판독 불가 그림 강조""".split()
)
_STOP_EN = set(
    """the and for with that this from are was were has have had not but you your our they them their what when where which who
    will would can could should may might must into onto over under than then there here been being also such each other
    more most some any all one two three use used using example page slide week chapter lecture note notes file pdf ppt""".split()
)


def normalize_term(word: str) -> str:
    """영어는 소문자로, 한글은 끝의 조사·어미를 하나 뗀다(남는 게 2음절 미만이면 그대로)."""
    if word[:1].isascii():
        return word.lower()
    for p in _PARTICLES:
        if word.endswith(p) and len(word) - len(p) >= 2:
            return word[: -len(p)]
    return word


def tokenize(text: str) -> list[str]:
    """본문의 낱말(정규화한 꼴). 불용어는 뺀다."""
    out: list[str] = []
    for m in re.finditer(f"{_EN.pattern}|{_KO.pattern}", text):
        t = normalize_term(m.group(0))
        if len(t) < 2 or t in _STOP_KO or t in _STOP_EN:
            continue
        out.append(t)
    return out


def build_dictionary(texts: Iterable[str], *, min_count: int = MIN_TERM_COUNT, titles: Iterable[str] = ()) -> dict[str, int]:
    """낱말 → 빈도. min_count번 이상 나온 낱말과, 제목(주차 항목·과제 이름)에 나온 낱말은 모두 넣는다."""
    counts: Counter[str] = Counter()
    for t in texts:
        counts.update(tokenize(t))
    title_terms: Counter[str] = Counter()
    for t in titles:
        title_terms.update(tokenize(t))
    out = {w: c for w, c in counts.items() if c >= min_count}
    for w in title_terms:
        # 제목 낱말은 교정 기준으로 믿을 만하다(교수님이 적은 이름). 본문 빈도와 상관없이 min_count로 둔다
        out[w] = max(out.get(w, 0), min_count, counts.get(w, 0))
    return out


_PAIR_KO_EN = re.compile(r"([가-힣]{1,12})\s*\(\s*([A-Za-z][A-Za-z0-9 \-+#]{1,40}?)\s*\)")
_PAIR_EN_KO = re.compile(r"([A-Za-z][A-Za-z0-9\-+#]{1,30})\s*\(\s*([가-힣]{1,12})\s*\)")


def bilingual_pairs(texts: Iterable[str]) -> dict[str, str]:
    """영어 낱말(소문자) → 한글 낱말. 같은 영어에 한글이 여럿이면 가장 많이 나온 것."""
    seen: dict[str, Counter[str]] = {}
    for text in texts:
        for ko, en in _PAIR_KO_EN.findall(text):
            seen.setdefault(en.strip().lower(), Counter())[normalize_term(ko)] += 1
        for en, ko in _PAIR_EN_KO.findall(text):
            seen.setdefault(en.strip().lower(), Counter())[normalize_term(ko)] += 1
    return {en: c.most_common(1)[0][0] for en, c in seen.items() if en and c}


# --- 자모 ---------------------------------------------------------------------------------------------------------

def jamo(word: str) -> str:
    """한글 음절을 초성·중성·종성 자모 번호 꼴의 글자로 푼다(편집 거리 계산용). 한글이 아닌 글자는 그대로."""
    out: list[str] = []
    for ch in word:
        code = ord(ch) - 0xAC00
        if 0 <= code < 11172:
            cho, rest = divmod(code, 21 * 28)
            jung, jong = divmod(rest, 28)
            out.append(chr(0x1100 + cho))
            out.append(chr(0x1161 + jung))
            if jong:
                out.append(chr(0x11A7 + jong))
        else:
            out.append(ch)
    return "".join(out)


def _within_one(a: str, b: str) -> bool:
    """편집 거리가 정확히 1인가(바꾸기·넣기·빼기 하나)."""
    if a == b:
        return False
    la, lb = len(a), len(b)
    if abs(la - lb) > 1:
        return False
    if la == lb:
        return sum(x != y for x, y in zip(a, b, strict=True)) == 1
    if la > lb:
        a, b = b, a
    # a가 한 글자 짧다: b에서 한 글자를 빼면 a가 되는가
    i = 0
    while i < len(a) and a[i] == b[i]:
        i += 1
    return a[i:] == b[i + 1 :]


@dataclass(frozen=True)
class Correction:
    before: str
    after: str
    count: int

    def as_dict(self) -> dict[str, object]:
        return {"from": self.before, "to": self.after, "count": self.count}


def _candidate(word: str, dictionary: Mapping[str, int], by_len: Mapping[int, list[str]]) -> str | None:
    if word in dictionary:
        return None
    if word[:1].isascii():
        if len(word) < 5:
            return None
        key = word.lower()
        pool = [w for n in (len(key) - 1, len(key), len(key) + 1) for w in by_len.get(-n, [])]
        hits = [w for w in pool if dictionary.get(w, 0) >= MIN_TERM_COUNT and _within_one(key, w)]
    else:
        if len(word) < 3:
            return None
        jw = jamo(word)
        pool = [w for n in (len(word) - 1, len(word), len(word) + 1) for w in by_len.get(n, [])]
        hits = [w for w in pool if dictionary.get(w, 0) >= MIN_TERM_COUNT and _within_one(jw, jamo(w))]
    return hits[0] if len(hits) == 1 else None


def correct_text(text: str, dictionary: Mapping[str, int]) -> tuple[str, list[Correction]]:
    """사전으로 오타를 고친다. 한글은 낱말의 앞부분(조사를 뗀 꼴)만 바꾸고 조사는 그대로 둔다."""
    if not dictionary:
        return text, []
    by_len: dict[int, list[str]] = {}
    for w in dictionary:
        # 영어는 음수 길이로 따로 묶는다(한글 음절 수와 섞이지 않게)
        by_len.setdefault(-len(w) if w[:1].isascii() else len(w), []).append(w)
    memo: dict[str, str | None] = {}
    counts: Counter[tuple[str, str]] = Counter()

    def fix(m: re.Match[str]) -> str:
        raw = m.group(0)
        stem = normalize_term(raw) if not raw[:1].isascii() else raw
        tail = raw[len(stem):] if not raw[:1].isascii() and raw.startswith(stem) else ""
        if stem not in memo:
            memo[stem] = _candidate(stem, dictionary, by_len)
        to = memo[stem]
        if to is None:
            return raw
        if raw[:1].isascii():
            # 원래 대소문자 꼴을 따른다(첫 글자 대문자면 대문자)
            to = to[:1].upper() + to[1:] if raw[:1].isupper() else to
            counts[(raw, to)] += 1
            return to
        counts[(stem, to)] += 1
        return to + tail

    fixed = re.sub(f"{_EN.pattern}|{_KO.pattern}", fix, text)
    return fixed, [Correction(a, b, n) for (a, b), n in counts.most_common()]


def concepts_of(text: str, doc_freq: Mapping[str, int], n_docs: int, *, pairs: Mapping[str, str] | None = None,
                limit: int = MAX_CONCEPTS) -> list[str]:
    """두드러진 낱말 상위 limit개. 영어 낱말에 한글 짝이 있으면 한글로 모은다(스택·stack을 한 개념으로)."""
    pairs = pairs or {}
    tf: Counter[str] = Counter(pairs.get(t, t) for t in tokenize(text))
    if not tf:
        return []
    min_tf = 2 if sum(tf.values()) >= 80 else 1
    scored: list[tuple[float, str]] = []
    for term, n in tf.items():
        if n < min_tf or term in GENERIC_CONCEPTS or _is_predicate(term):
            continue
        df = doc_freq.get(term, 0)
        idf = math.log((1 + n_docs) / (1 + df)) + 1.0
        scored.append(((1 + math.log(n)) * idf, term))
    scored.sort(key=lambda x: (-x[0], x[1]))
    return [t for _, t in scored[:limit]]


# 11/28 시연 데이터 확인에서 찾음: 전사본은 말투가 그대로라 '나옵니다·됩니다·두세요' 같은 서술어가 개념 상위를 채워
# 정작 '스택'이 밀려났다. 형태소 분석 없이 흔한 서술어 끝만 보고 개념에서 뺀다(사전·교정에는 남김)
_PREDICATE_ENDINGS = ("니다", "세요", "어요", "아요", "해요", "에요", "예요", "다", "죠", "네요", "게요", "는데", "지만", "면서")


def _is_predicate(term: str) -> bool:
    return not term[:1].isascii() and term.endswith(_PREDICATE_ENDINGS)
