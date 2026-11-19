"""업로드 파일 자동 분류 (자체 구현). 규칙 + 내용 유사도, 외부 라이브러리·AI 없음."""

from app.domain.classify.classifier import (
    THRESHOLD,
    AssignmentRef,
    BatchFile,
    CourseCandidate,
    ItemRef,
    PriorFile,
    Ranked,
    SubmissionRef,
    Suggestion,
    apply_batch_context,
    apply_prior_context,
    classify,
    classify_batch,
    derive_aliases,
    name_skeleton,
    place_in_course,
)
from app.domain.classify.loader import load_candidates, load_prior_files
from app.domain.classify.similarity import TfIdf, features, name_similarity, normalize

__all__ = [
    "THRESHOLD",
    "AssignmentRef",
    "BatchFile",
    "CourseCandidate",
    "ItemRef",
    "PriorFile",
    "Ranked",
    "SubmissionRef",
    "Suggestion",
    "TfIdf",
    "apply_batch_context",
    "apply_prior_context",
    "classify",
    "classify_batch",
    "derive_aliases",
    "features",
    "load_candidates",
    "load_prior_files",
    "name_similarity",
    "name_skeleton",
    "normalize",
    "place_in_course",
]
