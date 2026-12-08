"""슬라이드별 보기(12/8, app/domain/services/slides.py, app/api/slides.py). 합성 데이터와 가짜 LLM만."""

from __future__ import annotations

import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.domain.models import AiUsageLog, Course, File, SlideExplanation, User
from tests.test_course_notes import Replies, _use, api, course, materials  # noqa: F401  (픽스처를 같이 쓴다)

REPLY = {"pages": [
    {"page": 1, "text": "파이프라인은 명령어를 다섯 단계로 나눠 겹쳐 실행한다.", "terms": [{"name": "파이프라인", "text": "겹쳐 실행"}]},
    {"page": 2, "text": "가장 긴 단계가 클럭 주기를 정한다.", "terms": []},
    {"page": 99, "text": "보내지 않은 쪽", "terms": []},
]}


def test_course_lists_lecture_pdfs_and_notes_recordings(api: TestClient, materials: dict[str, File], course: Course) -> None:
    _use(Replies(REPLY))
    got = api.get(f"/api/courses/{course.id}/slides").json()
    assert got["can_write"] is True
    assert [d["filename"] for d in got["decks"]] == ["강의안 3주 파이프라인.pdf", "강의안 11주.pdf"]
    kinds = {(c["kind"], c["filename"]) for c in got["companions"]}
    assert ("note", "필기.jpg") in kinds
    assert ("highlight", "4주 녹음 전사본.txt") in kinds and ("transcript", "4주 녹음 전사본.txt") in kinds
    assert all(c["kind"] != "lecture" for c in got["companions"])


def test_explain_writes_only_missing_pages_once(api: TestClient, session: Session, user: User,
                                                materials: dict[str, File]) -> None:
    llm = Replies(REPLY)
    _use(llm)
    lec = materials["lec"]
    body = {"pages": [{"page": 1, "text": "Pipelining overlaps five stages", "hints": ["교수님: 시험에 꼭 냅니다"]},
                      {"page": 2, "text": "The longest stage sets the clock cycle"},
                      {"page": 3, "text": " "}]}
    got = api.post(f"/api/files/{lec.id}/slides/explain", json=body).json()
    assert [(e["page"], e["text"][:6]) for e in got] == [(1, "파이프라인은"), (2, "가장 긴 단"), (3, "")]
    assert got[0]["terms"] == [{"name": "파이프라인", "text": "겹쳐 실행"}]
    assert "교수님: 시험에 꼭 냅니다" in llm.calls[0]["prompt"] and "[3쪽]" not in llm.calls[0]["prompt"]
    # 다시 불러도 이미 쓴 쪽은 AI를 부르지 않는다
    again = api.post(f"/api/files/{lec.id}/slides/explain", json=body).json()
    assert len(again) == 3 and len(llm.calls) == 1
    assert len(api.get(f"/api/files/{lec.id}/slides").json()) == 3
    assert session.scalar(sa.select(sa.func.count()).select_from(SlideExplanation)) == 3
    assert session.scalar(sa.select(sa.func.count()).select_from(AiUsageLog).where(AiUsageLog.feature == "note.slide")) == 1


def test_non_pdf_or_others_file_is_404_and_no_ai_is_503(api: TestClient, materials: dict[str, File]) -> None:
    _use(None)
    assert api.post(f"/api/files/{materials['lec'].id}/slides/explain", json={"pages": []}).status_code == 503
    assert api.get(f"/api/files/{materials['hand'].id}/slides").status_code == 404
    assert api.get(f"/api/files/{materials['lec'].id}/slides").json() == []
