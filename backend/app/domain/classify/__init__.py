"""업로드 파일 자동 분류 (자체 구현). 규칙 + 내용 유사도, 외부 라이브러리·AI 없음."""

from app.domain.classify.classifier import (
    THRESHOLD,
    AssignmentRef,
    CourseCandidate,
    ItemRef,
    Ranked,
    Suggestion,
    classify,
    derive_aliases,
)
from app.domain.classify.loader import load_candidates
from app.domain.classify.similarity import TfIdf, features, name_similarity, normalize

__all__ = [
    "THRESHOLD",
    "AssignmentRef",
    "CourseCandidate",
    "ItemRef",
    "Ranked",
    "Suggestion",
    "TfIdf",
    "classify",
    "derive_aliases",
    "features",
    "load_candidates",
    "name_similarity",
    "normalize",
]
