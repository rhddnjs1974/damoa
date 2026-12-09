"""AI 학습 도구(C안): app/domain/services/ai_tools.py, app/api/ai_tools.py. 가짜 LLM(과금 없음), 합성 데이터만."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.ai_tools import get_llm_client
from app.domain.models import (
    AiUsageLog,
    Artifact,
    Assignment,
    Course,
    EventLog,
    File,
    FileOrigin,
    FileText,
    QuizAttempt,
    Season,
    Source,
    Submission,
    SubmissionFile,
    SubmissionState,
    Term,
    User,
)
from app.domain.services.ai_tools import MAX_INPUT_CHARS, TOOLS, _schema
from app.integrations.llm.base import LlmRefusedError
from app.integrations.llm.fake import FakeLlmClient
from app.main import app as fastapi_app

# 11/26부터 AI 학습 도구는 기본 꺼짐. 이 파일의 시험은 켠 상태로 본다
pytestmark = pytest.mark.usefixtures("ai_tools_on")

VOCAB = {"cards": [{"term": "스택", "definition": "나중에 넣은 것을 먼저 꺼내는 자료구조", "example": "함수 호출"},
                   {"term": "큐", "definition": "먼저 넣은 것을 먼저 꺼내는 자료구조", "example": ""}], "note": ""}


@pytest.fixture
def llm() -> Iterator[FakeLlmClient]:
    fake = FakeLlmClient(provider="anthropic", model="claude-opus-5-5", reply=json.dumps(VOCAB, ensure_ascii=False),
                         input_tokens=1000, output_tokens=200)
    fastapi_app.dependency_overrides[get_llm_client] = lambda: fake
    yield fake
    fastapi_app.dependency_overrides.pop(get_llm_client, None)


@pytest.fixture
def course(session: Session, user: User) -> dict[str, Any]:
    term = Term(user_id=user.id, source=Source.CANVAS, external_id="t", name="2026년 2학기", year=2026,
                season=Season.FALL, sort_key=20263, start_at=datetime(2026, 9, 1, tzinfo=UTC))
    session.add(term)
    session.flush()
    c = Course(user_id=user.id, term_id=term.id, source=Source.CANVAS, external_id="ds", name="자료구조 01분반",
               course_code="자료구조 01분반", lms_state="available")
    session.add(c)
    session.flush()
    note = File(user_id=user.id, origin=FileOrigin.USER_UPLOAD, source=Source.MANUAL, filename="3주차 필기.txt",
                course_id=c.id, term_id=term.id, week_no=3, storage_key="uploads/x/a.txt")
    lecture = File(user_id=user.id, origin=FileOrigin.USER_UPLOAD, source=Source.MANUAL, filename="3주차 강의안.pdf",
                   course_id=c.id, term_id=term.id, week_no=3, storage_key="uploads/x/b.pdf")
    late = File(user_id=user.id, origin=FileOrigin.USER_UPLOAD, source=Source.MANUAL, filename="10주차 필기.txt",
                course_id=c.id, term_id=term.id, week_no=10, storage_key="uploads/x/c.txt")
    session.add_all([note, lecture, late])
    session.flush()
    session.add_all([
        FileText(file_id=note.id, method="text", text="스택은 LIFO 구조다. 큐는 FIFO 구조다.", char_count=26),
        FileText(file_id=lecture.id, method="pdf", text="스택, 큐, 덱의 연산과 시간 복잡도", char_count=20),
        FileText(file_id=late.id, method="text", text="그래프 탐색 BFS DFS", char_count=13),
    ])
    a = Assignment(course_id=c.id, source=Source.CANVAS, external_id="a1", title="과제 1",
                   description="<p>스택을 배열로 구현하고 push·pop의 시간 복잡도를 설명하시오.</p>",
                   due_at=datetime(2026, 9, 16, tzinfo=UTC))
    session.add(a)
    session.flush()
    s = Submission(assignment_id=a.id, user_id=user.id, source=Source.CANVAS, external_id="s1",
                   state=SubmissionState.SUBMITTED, submitted_at=datetime(2026, 9, 15, tzinfo=UTC))
    session.add(s)
    session.flush()
    sub_file = File(user_id=user.id, origin=FileOrigin.LMS_SUBMISSION, source=Source.CANVAS, external_id="att",
                    filename="과제1.pdf", course_id=c.id, term_id=term.id)
    session.add(sub_file)
    session.flush()
    session.add_all([SubmissionFile(submission_id=s.id, file_id=sub_file.id),
                     FileText(file_id=sub_file.id, method="pdf", text="배열 기반 스택 구현 보고서", char_count=14)])
    session.commit()
    return {"course": c, "note": note, "lecture": lecture, "late": late, "assignment": a, "sub_file": sub_file}


def test_schemas_are_closed_objects_without_refs() -> None:
    for tool in TOOLS.values():
        schema = _schema(tool.out)
        text = json.dumps(schema)
        assert "$ref" not in text and schema["additionalProperties"] is False
        assert set(schema["required"]) == set(schema["properties"])


def test_needs_login(anon_client: TestClient) -> None:
    for path in ("/api/ai/status", "/api/artifacts"):
        assert anon_client.get(path).status_code == 401


def test_reports_disabled_without_key(client: TestClient, course: dict[str, Any]) -> None:
    st = client.get("/api/ai/status").json()
    assert st["enabled"] is False and st["daily_limit"] == 20 and st["monthly_budget_usd"] == 20.0
    res = client.post("/api/ai/generate", json={"tool": "vocab", "course_id": str(course["course"].id), "source_keys": ["x"]})
    assert res.status_code == 503 and "쓸 수 없는" in res.json()["detail"]["message"]


def test_sources_follow_week_range(client: TestClient, course: dict[str, Any]) -> None:
    cid = course["course"].id
    rows = client.get("/api/ai/sources", params={"course_id": str(cid), "week_from": 2, "week_to": 4}).json()
    by_title = {r["title"]: r for r in rows}
    assert set(by_title) == {"3주차 필기.txt", "3주차 강의안.pdf", "과제1.pdf", "과제 1"}  # 10주차 필기는 범위 밖
    assert by_title["과제1.pdf"]["kind"] == "submission" and by_title["과제1.pdf"]["week_no"] == 3
    assert by_title["과제 1"]["kind"] == "assignment" and by_title["과제 1"]["chars"] > 20
    everything = client.get("/api/ai/sources", params={"course_id": str(cid)}).json()
    assert len(everything) == 5


def test_generate_vocab_saves_artifact_and_logs_cost(
    client: TestClient, session: Session, course: dict[str, Any], llm: FakeLlmClient
) -> None:
    keys = [f"file:{course['note'].id}", f"assignment:{course['assignment'].id}"]
    res = client.post("/api/ai/generate", json={"tool": "vocab", "course_id": str(course["course"].id),
                                                "week_from": 3, "week_to": 3, "source_keys": keys})
    assert res.status_code == 201, res.text
    art = res.json()
    assert art["kind"] == "VOCAB" and art["week_no"] == 3 and art["content"]["data"]["cards"][0]["term"] == "스택"
    assert [s["title"] for s in art["content"]["sources"]] == ["3주차 필기.txt", "과제 1"]
    call = llm.calls[0]
    assert "스택은 LIFO" in call["prompt"] and "push·pop" in call["prompt"] and "<p>" not in call["prompt"]
    assert call["json_schema"]["properties"]["cards"] and call["effort"] == "medium"
    log = session.scalars(sa.select(AiUsageLog)).one()
    assert (log.feature, log.success, log.cost_usd) == ("tool.vocab", True, Decimal("0.008000"))  # 1000×4 + 200×20
    assert session.scalars(sa.select(EventLog.name).where(EventLog.name != "app.active")).all() == ["artifact.created"]
    st = client.get("/api/ai/status").json()
    assert st["used_today"] == 1 and abs(st["spent_month_usd"] - 0.008) < 1e-9


def test_input_over_limit_is_refused_without_calling(
    client: TestClient, session: Session, course: dict[str, Any], llm: FakeLlmClient
) -> None:
    ft = session.scalars(sa.select(FileText).where(FileText.file_id == course["note"].id)).one()
    ft.text = "가" * (MAX_INPUT_CHARS + 1)
    ft.char_count = MAX_INPUT_CHARS + 1
    session.commit()
    res = client.post("/api/ai/generate", json={"tool": "summary", "course_id": str(course["course"].id),
                                                "source_keys": [f"file:{course['note'].id}"]})
    assert res.status_code == 413 and "덜 골라" in res.json()["detail"]["message"]
    assert llm.calls == [] and session.scalar(sa.select(sa.func.count()).select_from(AiUsageLog)) == 0


def test_daily_and_monthly_caps(client: TestClient, session: Session, user: User, course: dict[str, Any], llm: FakeLlmClient) -> None:
    now = datetime.now(UTC)
    for _ in range(20):
        session.add(AiUsageLog(user_id=user.id, feature="tool.vocab", provider="anthropic", model="claude-opus-5-5",
                               input_tokens=1, output_tokens=1, cost_usd=Decimal("0.000001"), success=True, created_at=now))
    session.commit()
    body = {"tool": "vocab", "course_id": str(course["course"].id), "source_keys": [f"file:{course['note'].id}"]}
    res = client.post("/api/ai/generate", json=body)
    assert res.status_code == 429 and "20회" in res.json()["detail"]["message"] and llm.calls == []
    session.execute(sa.delete(AiUsageLog))
    other = User(display_name="남", email="other@example.com")
    session.add(other)
    session.flush()
    # 서비스 전체 이번 달 비용이 예산($20)에 닿음(다른 사용자의 호출도 센다). 단가를 모르는 호출은 가장 비싼 단가로 어림
    session.add(AiUsageLog(user_id=other.id, feature="tool.summary", provider="anthropic", model="claude-opus-5-5",
                           input_tokens=0, output_tokens=0, cost_usd=Decimal("19.9"), success=True, created_at=now))
    session.add(AiUsageLog(user_id=other.id, feature="tool.summary", provider="anthropic", model="unknown",
                           input_tokens=20_000, output_tokens=0, cost_usd=None, success=True, created_at=now))
    session.commit()
    res = client.post("/api/ai/generate", json=body)
    assert res.status_code == 429 and "예산" in res.json()["detail"]["message"]
    # 지난달 기록은 세지 않는다
    session.execute(sa.update(AiUsageLog).values(created_at=now - timedelta(days=40)))
    session.commit()
    assert client.post("/api/ai/generate", json=body).status_code == 201


def test_compare_needs_both_groups_and_marks_them(client: TestClient, course: dict[str, Any], llm: FakeLlmClient) -> None:
    cid = str(course["course"].id)
    llm.reply = json.dumps({"missing": [{"concept": "덱", "lecture_point": "덱의 연산", "why": "시험 범위"}],
                            "covered": [], "emphasis": [], "mismatches": [], "note": ""}, ensure_ascii=False)
    res = client.post("/api/ai/generate", json={"tool": "compare", "course_id": cid, "source_keys": [f"file:{course['lecture'].id}"]})
    assert res.status_code == 400
    res = client.post("/api/ai/generate", json={"tool": "compare", "course_id": cid,
                                                "source_keys": [f"file:{course['lecture'].id}"], "note_keys": [f"file:{course['note'].id}"]})
    assert res.status_code == 201 and res.json()["kind"] == "COMPARE"
    prompt = llm.calls[-1]["prompt"]
    assert "[강의안 자료 1] 3주차 강의안.pdf" in prompt and "[내 필기 자료 1] 3주차 필기.txt" in prompt


def test_bad_output_refusal_and_quiz_cleanup(client: TestClient, session: Session, course: dict[str, Any], llm: FakeLlmClient) -> None:
    body = {"tool": "quiz", "course_id": str(course["course"].id), "source_keys": [f"file:{course['note'].id}"]}
    llm.reply = "{not json"
    res = client.post("/api/ai/generate", json=body)
    assert res.status_code == 502
    assert session.scalars(sa.select(AiUsageLog.success)).all() == [True]  # 호출은 됐고 비용은 기록됨
    assert session.scalar(sa.select(sa.func.count()).select_from(Artifact)) == 0
    llm.reply = json.dumps({"blanks": [{"sentence": "스택은 ____ 구조다", "answer": "LIFO", "explanation": ""},
                                       {"sentence": "빈칸 없음", "answer": "x", "explanation": ""}],
                            "questions": [{"question": "FIFO는?", "choices": ["스택", "큐"], "answer_index": 1, "explanation": ""},
                                          {"question": "잘못된 답 번호", "choices": ["a", "b"], "answer_index": 5, "explanation": ""}],
                            "note": ""}, ensure_ascii=False)
    art = client.post("/api/ai/generate", json=body).json()
    data = art["content"]["data"]
    assert len(data["blanks"]) == 1 and len(data["questions"]) == 1  # 쓸 수 없는 문제는 뺀다
    assert client.post(f"/api/artifacts/{art['id']}/attempts", json={"total": 2, "correct": 1}).status_code == 204
    assert client.post(f"/api/artifacts/{art['id']}/attempts", json={"total": 1, "correct": 2}).status_code == 400
    attempt = session.scalars(sa.select(QuizAttempt)).one()
    assert (str(attempt.method), attempt.total, attempt.correct) == ("ai", 2, 1)
    llm.error = LlmRefusedError("거절")
    assert client.post("/api/ai/generate", json=body).status_code == 422


def test_edit_list_delete_and_ownership(client: TestClient, session: Session, course: dict[str, Any], llm: FakeLlmClient) -> None:
    cid = str(course["course"].id)
    art = client.post("/api/ai/generate", json={"tool": "vocab", "course_id": cid, "source_keys": [f"file:{course['note'].id}"]}).json()
    edited = {"cards": [{"term": "덱", "definition": "양쪽 끝에서 넣고 빼는 자료구조", "example": ""}], "note": ""}
    res = client.patch(f"/api/artifacts/{art['id']}", json={"title": "내 단어장", "data": edited}).json()
    assert res["title"] == "내 단어장" and res["content"]["edited"] is True and res["content"]["data"]["cards"][0]["term"] == "덱"
    assert client.patch(f"/api/artifacts/{art['id']}", json={"data": {"cards": "x"}}).status_code == 400
    assert [a["title"] for a in client.get("/api/artifacts", params={"course_id": cid}).json()] == ["내 단어장"]
    other = User(display_name="남", email="other@example.com")
    session.add(other)
    session.flush()
    theirs = Artifact(user_id=other.id, kind="VOCAB", course_id=course["course"].id, title="남의 것", content={})
    session.add(theirs)
    session.commit()
    assert client.get(f"/api/artifacts/{theirs.id}").status_code == 404
    assert client.post("/api/ai/generate", json={"tool": "vocab", "course_id": str(uuid.uuid4()), "source_keys": ["x"]}).status_code == 404
    assert client.delete(f"/api/artifacts/{art['id']}").status_code == 204


# ---------- 11/16 검토에서 찾은 것 ----------


def test_schema_keeps_every_field_including_title() -> None:
    for tool in TOOLS.values():
        assert set(_schema(tool.out)["properties"]) == set(tool.out.model_fields), tool.key


def test_counts_over_limit_and_same_source_on_both_sides_are_refused(
    client: TestClient, course: dict[str, Any], llm: FakeLlmClient
) -> None:
    cid = str(course["course"].id)
    note = f"file:{course['note'].id}"
    assert client.post("/api/ai/generate", json={"tool": "quiz", "course_id": cid, "source_keys": [note], "count": 25}).status_code == 400
    res = client.post("/api/ai/generate", json={"tool": "compare", "course_id": cid, "source_keys": [note], "note_keys": [note]})
    assert res.status_code == 400 and "함께" in res.json()["detail"]["message"]
    assert llm.calls == []


def test_reservation_is_removed_after_the_call_and_long_lists_are_clipped(
    client: TestClient, session: Session, course: dict[str, Any], llm: FakeLlmClient
) -> None:
    llm.reply = json.dumps({"cards": [{"term": f"용어{i}", "definition": "뜻", "example": ""} for i in range(70)], "note": ""},
                           ensure_ascii=False)
    res = client.post("/api/ai/generate", json={"tool": "vocab", "course_id": str(course["course"].id),
                                                "source_keys": [f"file:{course['note'].id}"]})
    assert res.status_code == 201 and len(res.json()["content"]["data"]["cards"]) == 60  # 꼴 한도에 맞게 자름
    rows = session.scalars(sa.select(AiUsageLog)).all()
    assert [r.error for r in rows] == [None]  # 예약 행은 지워지고 실제 호출 한 줄만


def test_failure_with_unknown_usage_records_null_and_counts_conservatively(
    client: TestClient, session: Session, course: dict[str, Any], llm: FakeLlmClient
) -> None:
    from app.integrations.llm.base import LlmError

    llm.error = LlmError("연결 끊김", usage_known=False)
    body = {"tool": "vocab", "course_id": str(course["course"].id), "source_keys": [f"file:{course['note'].id}"]}
    assert client.post("/api/ai/generate", json=body).status_code == 502
    row = session.scalars(sa.select(AiUsageLog)).one()
    assert row.cost_usd is None and row.success is False
    assert client.get("/api/ai/status").json()["spent_month_usd"] > 0  # 모르는 실패는 최대치로 어림


def test_mindmap_cycles_are_fixed_on_generation_and_refused_on_edit(
    client: TestClient, course: dict[str, Any], llm: FakeLlmClient
) -> None:
    llm.reply = json.dumps({"title": "주제", "nodes": [
        {"id": 1, "parent": 2, "text": "가"}, {"id": 2, "parent": 1, "text": "나"},
        {"id": 2, "parent": 0, "text": "겹친 번호"}, {"id": 0, "parent": 0, "text": "0번"}, {"id": 3, "parent": 9, "text": "없는 위"},
    ], "note": ""}, ensure_ascii=False)
    art = client.post("/api/ai/generate", json={"tool": "mindmap", "course_id": str(course["course"].id),
                                                "source_keys": [f"file:{course['note'].id}"]}).json()
    nodes = art["content"]["data"]["nodes"]
    assert sorted(n["id"] for n in nodes) == [1, 2, 3] and art["title"] == "주제"
    from app.domain.services.ai_tools import _reachable

    assert _reachable(nodes) == {1, 2, 3}  # 모두 가운데에서 닿는다
    bad = {"title": "주제", "nodes": [{"id": 1, "parent": 2, "text": "가"}, {"id": 2, "parent": 1, "text": "나"}], "note": ""}
    res = client.patch(f"/api/artifacts/{art['id']}", json={"data": bad})
    assert res.status_code == 400 and "고리" in res.json()["detail"]["message"]


def test_flowchart_decision_keeps_its_no_branch_and_other_steps_drop_it(
    client: TestClient, course: dict[str, Any], llm: FakeLlmClient
) -> None:
    from app.domain.services.ai_tools import TOOLS, _schema

    step = _schema(TOOLS["flowchart"].out)["properties"]["steps"]["items"]
    assert step["required"] == ["text", "kind", "no"]  # 구조화 출력에서 '아니오' 칸을 늘 받는다
    llm.reply = json.dumps({"title": "곱셈", "steps": [
        {"text": "시작", "kind": "start", "no": "무시될 글"},
        {"text": "크기가 맞는가?", "kind": "decision", "no": "  곱할 수 없다고 하고 끝  "},
        {"text": "끝", "kind": "end", "no": ""},
    ], "note": ""}, ensure_ascii=False)
    art = client.post("/api/ai/generate", json={"tool": "flowchart", "course_id": str(course["course"].id),
                                                "source_keys": [f"file:{course['note'].id}"]}).json()
    assert [s["no"] for s in art["content"]["data"]["steps"]] == ["", "곱할 수 없다고 하고 끝", ""]
    # 예전 저장분(no 칸 없음)도 고쳐 저장할 수 있고, 판단이 아닌 단계의 no는 지워진다
    old = {"title": "곱셈", "steps": [{"text": "시작", "kind": "start"}, {"text": "끝", "kind": "end", "no": "x"}], "note": ""}
    res = client.patch(f"/api/artifacts/{art['id']}", json={"data": old})
    assert res.status_code == 200 and [s["no"] for s in res.json()["content"]["data"]["steps"]] == ["", ""]


def test_quiz_blank_markers_are_normalized(client: TestClient, course: dict[str, Any], llm: FakeLlmClient) -> None:
    llm.reply = json.dumps({"blanks": [{"sentence": "스택은 ___ 구조", "answer": "LIFO", "explanation": ""},
                                       {"sentence": "큐는 ＿＿＿ 구조", "answer": "FIFO", "explanation": ""}],
                            "questions": [], "note": ""}, ensure_ascii=False)
    art = client.post("/api/ai/generate", json={"tool": "quiz", "course_id": str(course["course"].id),
                                                "source_keys": [f"file:{course['note'].id}"]}).json()
    assert [b["sentence"] for b in art["content"]["data"]["blanks"]] == ["스택은 ____ 구조", "큐는 ____ 구조"]
    llm.reply = json.dumps({"blanks": [], "questions": [], "note": ""})
    assert client.post("/api/ai/generate", json={"tool": "quiz", "course_id": str(course["course"].id),
                                                 "source_keys": [f"file:{course['note'].id}"]}).status_code == 502


def test_status_reports_typical_seconds_per_tool_from_successful_calls(
    client: TestClient, session: Session, user: User, llm: FakeLlmClient
) -> None:
    """11/19: 만드는 중 '보통 N초'. 성공한 호출의 중앙값만, 실패·시간 모름·오래된 기록은 빼고, 도구별로."""
    now = datetime.now(UTC)

    def log(feature: str, ms: int | None, *, success: bool = True, days_ago: int = 0) -> None:
        session.add(AiUsageLog(user_id=user.id, feature=feature, provider="anthropic", model="claude-opus-5-5",
                               input_tokens=10, output_tokens=10, cost_usd=Decimal("0.01"), latency_ms=ms,
                               success=success, created_at=now - timedelta(days=days_ago)))

    for ms in (20_000, 30_000, 40_000):
        log("tool.compare", ms)
    log("tool.compare", 900_000, success=False)  # 실패는 빼기
    log("tool.compare", 5_000, days_ago=200)  # 오래된 기록은 빼기
    log("tool.vocab", None)  # 시간 모름은 빼기
    log("tool.summary", 10_000)
    log("tool.summary", 13_000)
    log("classify_file", 1_000)  # 도구가 아닌 호출
    session.commit()

    st = client.get("/api/ai/status").json()
    assert st["typical_seconds"] == {"compare": 30, "summary": 12}
