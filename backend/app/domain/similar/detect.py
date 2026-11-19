"""유사 파일 찾기(자체 구현, 외부 라이브러리 없음). 인수인계 9절 "중복·버전 처리"(11/4 회의: AI 없이 알고리즘).

두 파일이 같은 문서의 다른 판(초안·최종, docx·pdf로 각각 저장 등)인지 본다.

- same: 내용이 바이트까지 같다(sha256).
- similar: 본문 글자 8개 조각(공백·기호 뺀 글자 기준)의 겹침(자카드)이 높다. 11/16 실측(내 파일 484개 중 본문
  있는 307개): 과목 판별에 쓰는 바이그램 코사인은 같은 과목의 연속 강의(2장·3장)도 0.8~0.9로 높게 나와
  판(版)을 가르지 못했다. 8글자 조각 자카드는 초안·최종 쌍이 0.69~0.91, 연속 강의는 0.22 이하로 갈렸다.
  이름이 거의 같으면(0.8 이상) 겹침이 조금 낮아도(0.25) 판으로 본다(부록을 붙인 판 등).
- name: 본문을 읽을 수 없는 파일(그림, 지원하지 않는 형식)은 이름(확장자 포함)이 같을 때만 묶는다.

조각 전체를 매번 비교하면 느리므로, 파일마다 조각 해시 중 가장 작은 SKETCH_SIZE개만 저장해 두고
(bottom-k 스케치) 그것으로 자카드를 추정한다. 오차는 대략 ±0.03(k=256).
"""

from __future__ import annotations

import heapq
import os
import re
import zlib
from dataclasses import dataclass

from app.domain.classify.similarity import compact, name_similarity

SHINGLE_CHARS = 8
SKETCH_SIZE = 256
SKETCH_MAX_CHARS = 60_000  # 글자 상한(공백 제외). 긴 문서도 앞부분이면 판을 가르기에 충분하고 계산이 빨라진다
MIN_CHARS = 200  # 이보다 짧은 본문은 겹침이 우연에 좌우돼 쓰지 않는다
SIMILAR_JACCARD = 0.45
SIMILAR_JACCARD_WITH_NAME = 0.25
NAME_FOR_LOW_JACCARD = 0.8


def sketch(text: str | None) -> list[int] | None:
    """본문의 bottom-k 스케치(오름차순 해시 목록). 본문이 짧으면 None."""
    chars = compact(text)[:SKETCH_MAX_CHARS]
    if len(chars) < MIN_CHARS:
        return None
    hashes = {zlib.crc32(chars[i : i + SHINGLE_CHARS].encode("utf-8")) for i in range(len(chars) - SHINGLE_CHARS + 1)}
    return sorted(heapq.nsmallest(SKETCH_SIZE, hashes))


def jaccard(a: list[int], b: list[int]) -> float:
    """두 스케치로 추정한 자카드 유사도(0~1). 조각이 SKETCH_SIZE개보다 적은 문서는 스케치가 곧 전체 집합이라 정확하다."""
    set_a, set_b = set(a), set(b)
    union = sorted(set_a | set_b)
    k = len(union)
    # 잘린 스케치(상한까지 찬 것)는 자기 최댓값보다 큰 해시가 있는지 모른다. 양쪽 모두 아는 범위까지만 센다
    if len(a) >= SKETCH_SIZE:
        k = min(k, len(a))
    if len(b) >= SKETCH_SIZE:
        k = min(k, len(b))
    if k == 0:
        return 0.0
    top = union[:k]
    return sum(1 for h in top if h in set_a and h in set_b) / k


@dataclass(frozen=True)
class Candidate:
    filename: str
    sha256: str | None
    sketch: list[int] | None
    has_text: bool = False  # 본문을 조금이라도 읽었는지(짧아서 스케치가 없어도 True)


def name_key(filename: str) -> tuple[str, str]:
    """'이름이 같음'을 가르는 열쇠: (공백·기호를 뺀 이름, 확장자)."""
    stem, ext = os.path.splitext(filename or "")
    return compact(stem), ext.lower()


def _numbers(stem: str) -> set[int]:
    return {int(n) for n in re.findall(r"\d+", stem)}


def _stem_ext(filename: str) -> tuple[str, str]:
    stem, ext = os.path.splitext(filename or "")
    return stem, ext.lower()


def compare(a: Candidate, b: Candidate, *, threshold: float = SIMILAR_JACCARD) -> tuple[str, float] | None:
    """(종류, 점수) 또는 None. 종류: same / similar / name.

    threshold: 겹침만으로 판으로 보는 기준. 앱은 늘 SIMILAR_JACCARD를 쓰고, 다른 값은 오프라인 평가
    (scripts/eval_similar.py)가 기준을 바꿔 가며 정밀도·재현율을 잴 때만 넘긴다.
    """
    if a.sha256 and a.sha256 == b.sha256:
        return "same", 1.0
    stem_a, ext_a = _stem_ext(a.filename)
    stem_b, ext_b = _stem_ext(b.filename)
    if a.sketch and b.sketch:
        score = jaccard(a.sketch, b.sketch)
        if score >= threshold:
            return "similar", score
        if (
            score >= SIMILAR_JACCARD_WITH_NAME
            and _numbers(stem_a) == _numbers(stem_b)  # Proj1 vs Proj2 양식처럼 번호가 다르면 다른 문서(11/16 실측)
            and name_similarity(stem_a, stem_b) >= NAME_FOR_LOW_JACCARD
        ):
            return "similar", score
        return None
    if a.sketch or b.sketch:
        return None  # 한쪽만 본문이 있으면 다른 형식(예: 그림과 문서)이라 판으로 보지 않는다
    if a.has_text or b.has_text:
        # 짧은 글 파일(main.py, 메모)은 이름이 같아도 내용이 다를 수 있다. 이름 규칙은 본문을 못 읽는 파일만
        # (11/16 검토에서 찾음). 바이트가 같으면 위의 same에서 이미 잡힌다
        return None
    if ext_a == ext_b and compact(stem_a) and compact(stem_a) == compact(stem_b):
        return "name", 1.0
    return None
