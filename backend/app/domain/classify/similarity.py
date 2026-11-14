"""글자 유사도 (자체 구현, 외부 라이브러리 없음).

- normalize: NFKC, 소문자, 기호를 공백으로.
- features: 한글은 글자 2개씩(바이그램), 영문·숫자는 단어 단위. 한국어는 띄어쓰기·조사가 제각각이라
  단어보다 바이그램이 같은 말을 더 잘 잡는다.
- TfIdf: 과목 프로필들로 IDF를 만들고, 파일 본문과 각 프로필의 코사인 유사도를 낸다.
- name_similarity: 짧은 문자열(파일 이름 vs eClass 항목 제목)의 바이그램 다이스 계수.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from collections.abc import Iterable, Mapping

_SEPARATORS = re.compile(r"[\s_\-\.\(\)\[\]{}·,;:!?/\\'\"~+=#&@*<>|`^%$]+")
_HANGUL_RUN = re.compile(r"[가-힣]+")
_WORD = re.compile(r"[a-z][a-z0-9]{1,}|[0-9]{2,}")


def normalize(text: str | None) -> str:
    text = unicodedata.normalize("NFKC", text or "").lower()
    return _SEPARATORS.sub(" ", text).strip()


def compact(text: str | None) -> str:
    """공백까지 없앤 비교용 문자열. 예: "이산 수학_3주차" → "이산수학3주차"."""
    return normalize(text).replace(" ", "")


# 영어 기능어. 과목 프로필 대부분이 한국어라 IDF로는 흔한 말로 잡히지 않는다 → 영어 자료가 많은 과목이
# 모든 영어 강의 PDF를 끌어갔다(11/14 내 파일 dev 실측: 'the', 'is', 'to' 공통으로 COMMUNICATION IN ENGLISH)
_EN_STOPWORDS = frozenset(
    """a about above after again against all also am an and any are as at be because been before being below
    between both but by can could did do does doing down during each few for from further had has have having he
    her here hers him his how if in into is it its itself just let may me might more most must my no nor not now
    of off on once only or other our ours out over own same shall she should so some such than that the their
    theirs them then there these they this those through to too under until up upon us use used uses using very
    via was we were what when where which while who whom why will with within without would you your yours one two
    three first second new get got make made see e g i ie eg etc vs per page pages slide slides figure fig chapter
    ch section lecture example examples note notes""".split()
)


def features(text: str | None) -> Counter[str]:
    norm = normalize(text)
    counts: Counter[str] = Counter()
    for run in _HANGUL_RUN.findall(norm):
        if len(run) == 1:
            counts[run] += 1
        else:
            counts.update(run[i : i + 2] for i in range(len(run) - 1))
    counts.update(w for w in _WORD.findall(norm) if w not in _EN_STOPWORDS and not w.isdigit())
    return counts


def _bigrams(text: str) -> Counter[str]:
    s = compact(text)
    if len(s) < 2:
        return Counter([s]) if s else Counter()
    return Counter(s[i : i + 2] for i in range(len(s) - 1))


_NUMBER = re.compile(r"\d+")
CONTAINMENT_MIN_CHARS = 8  # "report"(6자) 같은 한 단어가 그 말을 담은 긴 제목과 맞지 않게(11/14 실측)
CONTAINMENT_MIN_OF_LONGER = 0.35
CONTAINMENT_WEIGHT = 0.9
NUMBER_MISMATCH_FACTOR = 0.5


def longest_common(a: str, b: str) -> str:
    """a와 b에 공통으로 이어서 들어 있는 가장 긴 부분 문자열."""
    if len(a) > len(b):
        a, b = b, a
    best = ""
    for i in range(len(a)):
        for j in range(i + len(best) + 1, len(a) + 1):
            if a[i:j] in b:
                best = a[i:j]
            else:
                break
    return best


def _numbers(text: str) -> set[int]:
    return {int(n) for n in _NUMBER.findall(text or "")}


def name_similarity(a: str | None, b: str | None) -> float:
    """짧은 이름 두 개의 유사도(0~1).

    - 바이그램 다이스 계수와, 짧은 쪽이 긴 쪽에 얼마나 들어 있는지(포함률 x 0.9) 중 큰 값.
      파일 이름은 항목·과제 제목을 줄여 쓰는 일이 많다("Project02_lighting" ⊂ "Project02 - lighting on a ...").
    - 양쪽에 숫자가 있는데 하나도 겹치지 않으면 절반으로(강의02 vs 강의04). 11/14 실측에서 짧은 제목
      "DM_강의04-수"가 "DM_강의02"와 더 비슷하게 나온 문제.
    """
    x, y = _bigrams(a or ""), _bigrams(b or "")
    if not x or not y:
        return 0.0
    overlap = sum((x & y).values())
    score = 2 * overlap / (sum(x.values()) + sum(y.values()))
    # 포함률은 '이어진' 공통 부분으로 잰다. 바이그램 개수로 재면 긴 제목 여기저기에 흩어진 글자도 잡힌다
    # (11/14: "design_doc" ~ "Design Practice ... Pseudocode")
    ca, cb = compact(a), compact(b)
    shorter = min(len(ca), len(cb))
    if shorter >= CONTAINMENT_MIN_CHARS:
        common = len(longest_common(ca, cb))
        # 긴 쪽에서도 어느 정도는 차지해야 한다. 아니면 'report' 같은 짧은 이름이 그 말을 담은 긴 제목 전부와 맞는다
        if common / max(len(ca), len(cb)) >= CONTAINMENT_MIN_OF_LONGER:
            score = max(score, CONTAINMENT_WEIGHT * common / shorter)
    num_a, num_b = _numbers(a or ""), _numbers(b or "")
    if num_a and num_b and not num_a & num_b:
        score *= NUMBER_MISMATCH_FACTOR
    return score


class TfIdf:
    """문서 묶음(과목 프로필) 위의 TF-IDF 코사인 유사도."""

    def __init__(self, documents: Mapping[str, str]) -> None:
        self._tf = {key: features(text) for key, text in documents.items()}
        df: Counter[str] = Counter()
        for counts in self._tf.values():
            df.update(counts.keys())
        n = max(len(self._tf), 1)
        # 모든 과목에 다 나오는 말("과제", "강의")은 무게가 거의 0이 된다
        self._idf = {term: math.log((n + 1) / (freq + 1)) + 0.01 for term, freq in df.items()}
        self._vectors = {key: self._vector(counts) for key, counts in self._tf.items()}
        # 말 → [(과목, 무게)] 역색인. 파일 본문에 나온 말만 훑으므로 과목이 많아도 빠르다
        self._postings: dict[str, list[tuple[str, float]]] = {}
        for key, vec in self._vectors.items():
            for term, weight in vec.items():
                self._postings.setdefault(term, []).append((key, weight))
        self._query_cache: tuple[str, dict[str, float]] | None = None

    def _vector(self, counts: Counter[str]) -> dict[str, float]:
        vec = {term: (1 + math.log(c)) * self._idf.get(term, 0.0) for term, c in counts.items()}
        norm = math.sqrt(sum(v * v for v in vec.values()))
        return {term: v / norm for term, v in vec.items()} if norm else {}

    def _query(self, text: str) -> dict[str, float]:
        if self._query_cache is None or self._query_cache[0] is not text:
            self._query_cache = (text, self._vector(features(text)))
        return self._query_cache[1]

    def similarities(self, text: str) -> dict[str, float]:
        sims = dict.fromkeys(self._vectors, 0.0)
        for term, weight in self._query(text).items():
            for key, w in self._postings.get(term, ()):
                sims[key] += weight * w
        return sims

    def top_terms(self, text: str, key: str, limit: int = 3) -> list[str]:
        """설명용: 이 파일과 이 과목에 함께 무게가 큰 말. 바이그램은 파일 본문에서 그것을 담은 단어로 보여 준다
        ("람의" 대신 "사람의")."""
        query = self._query(text)
        vec = self._vectors.get(key, {})
        shared = sorted(((query[t] * vec[t], t) for t in query.keys() & vec.keys()), reverse=True)
        words = normalize(text).split()
        out: list[str] = []
        for _, term in shared:
            shown = min((w for w in words if term in w), key=len, default=term)
            if shown not in out:
                out.append(shown)
            if len(out) >= limit:
                break
        return out


def join_texts(parts: Iterable[str | None]) -> str:
    return "\n".join(p for p in parts if p)
