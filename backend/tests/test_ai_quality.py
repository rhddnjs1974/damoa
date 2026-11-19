"""AI 결과 정확도 검증 1·2층(11/19): app/domain/services/ai_quality.py와 산출물 API. 가짜 LLM, 합성 데이터만.

자료(test_ai_tools.py의 course 픽스처)
- 3주차 필기: "스택은 LIFO 구조다. 큐는 FIFO 구조다."
- 3주차 강의안: "스택, 큐, 덱의 연산과 시간 복잡도"
- 과제 1 설명: "스택을 배열로 구현하고 push·pop의 시간 복잡도를 설명하시오."
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.domain.models import Artifact, User
from app.domain.services.ai_quality import (
    _Source,
    ai_quality,
    align,
    core_tokens,
    edit_stats,
    found_in,
    ground,
    item_keys,
)
from app.integrations.llm.fake import FakeLlmClient
from tests.test_ai_tools import course, llm  # noqa: F401  (픽스처를 함께 쓴다)

NOTE = "스택은 LIFO 구조다. 큐는 FIFO 구조다."
LECTURE = "스택, 큐, 덱의 연산과 시간 복잡도"


def _gen(client: TestClient, course: dict[str, Any], llm: FakeLlmClient, tool: str, reply: dict[str, Any],  # noqa: F811
         *, keys: list[str] | None = None, note_keys: list[str] | None = None) -> dict[str, Any]:
    llm.reply = json.dumps(reply, ensure_ascii=False)
    res = client.post("/api/ai/generate", json={"tool": tool, "course_id": str(course["course"].id),
                                                "source_keys": keys or [f"file:{course['note'].id}"],
                                                "note_keys": note_keys or []})
    assert res.status_code == 201, res.text
    return res.json()


# ---------- 1층 규칙 ----------


def test_matching_rule_ignores_spacing_case_and_particles() -> None:
    src = _Source.of("스택은 LIFO 구조다. 큐는 FIFO 구조다. 시간 복잡도는 O(1)이다.")
    assert found_in("lifo", src) is True  # 대소문자
    assert found_in("시간복잡도", src) is True and found_in("시간 복잡도", src) is True  # 공백
    assert found_in("스택의 구조", src) is True  # 조사를 뗀 핵심어(스택·구조)가 모두 있음
    assert found_in("스택 오버플로", src) is False  # 짧은 말은 핵심어가 모두 있어야
    assert found_in("I", src) is False  # 영문 2자 이하는 낱말이 똑같아야(아무 글자에나 걸리지 않게)
    assert found_in("O(1)", src) is True  # 낱말이 여럿이면 통째로
    assert found_in("시작", src) is None and found_in("", src) is None  # 확인할 글이 없음
    # 긴 글: 핵심어 절반 이상
    assert found_in("스택은 나중에 넣은 것을 먼저 꺼내는 LIFO 구조이다", src) is False  # 스택·lifo·구조 / 7개
    assert found_in("스택과 큐는 각각 LIFO 구조와 FIFO 구조를 따른다", src) is True
    assert core_tokens("스택은 LIFO 구조이다") == ["스택", "lifo", "구조"]


def test_ground_checks_the_key_text_of_each_tool() -> None:
    vocab = {"cards": [{"term": "스택", "definition": "LIFO 구조", "example": ""},
                       {"term": "힙", "definition": "우선순위 큐", "example": ""},
                       {"term": "큐", "definition": "먼저 넣은 것을 먼저 꺼내는 자료구조로 대기열에 쓴다", "example": ""}]}
    g = ground("vocab", vocab, NOTE)
    assert g["items"] == {"cards.0": True, "cards.1": False, "cards.2": False}  # 2: 용어는 있지만 뜻의 핵심어가 없음
    assert (g["checked"], g["found"], g["rate"], g["rule"]) == (3, 1, 0.333, 1)

    flow = {"steps": [{"text": "시작", "kind": "start", "no": ""}, {"text": "스택에 넣는다", "kind": "process", "no": ""},
                      {"text": "끝", "kind": "end", "no": ""}]}
    assert ground("flowchart", flow, NOTE)["items"] == {"steps.1": False}  # '시작'·'끝'은 확인하지 않음

    mind = {"nodes": [{"id": 4, "parent": 0, "text": "큐"}, {"id": 9, "parent": 4, "text": "그래프"}]}
    assert ground("mindmap", mind, NOTE)["items"] == {"nodes.4": True, "nodes.9": False}

    summary = {"sections": [{"heading": "x", "points": ["y"]}], "key_terms": ["LIFO", "해시"]}
    assert ground("summary", summary, NOTE)["items"] == {"key_terms.0": True, "key_terms.1": False}

    quiz = {"blanks": [{"sentence": "스택은 ____ 구조", "answer": "lifo"}, {"sentence": "____", "answer": "해시"}],
            "questions": [{"question": "FIFO는?", "choices": ["스택", "큐"], "answer_index": 1},
                          {"question": "?", "choices": ["트라이", "큐"], "answer_index": 0}]}
    assert ground("quiz", quiz, NOTE)["items"] == {"blanks.0": True, "blanks.1": False, "questions.0": True, "questions.1": False}

    compare = {"missing": [{"concept": "덱"}], "covered": [{"concept": "LIFO"}, {"concept": "덱"}],
               "emphasis": [{"point": "시간 복잡도"}], "mismatches": [{"lecture": "스택", "notes": "그래프"}, {"lecture": "", "notes": ""}]}
    # 강의안에서 찾을 것(빠진 개념·강조점)과 필기에서 찾을 것(잘 정리된 개념)을 나눠 본다
    assert ground("compare", compare, LECTURE, NOTE)["items"] == {
        "missing.0": True, "covered.0": True, "covered.1": False, "emphasis.0": True, "mismatches.0": False}
    assert ground("vocab", {"cards": []}, NOTE)["rate"] is None


def test_generate_stores_grounding_against_the_chosen_sources(
    client: TestClient, course: dict[str, Any], llm: FakeLlmClient  # noqa: F811
) -> None:
    reply = {"cards": [{"term": "스택", "definition": "LIFO 구조", "example": ""},
                       {"term": "push", "definition": "배열 스택", "example": ""}], "note": ""}
    art = _gen(client, course, llm, "vocab", reply)  # 필기만 고름: push는 과제 설명에만 있다
    assert art["content"]["grounding"]["items"] == {"cards.0": True, "cards.1": False}
    assert art["content"]["grounding"]["rate"] == 0.5
    both = _gen(client, course, llm, "vocab", reply,
                keys=[f"file:{course['note'].id}", f"assignment:{course['assignment'].id}"])
    assert both["content"]["grounding"]["items"]["cards.1"] is True
    assert both["review"] == {"origin": None, "edit": {"items": 2, "changed": 0, "removed": 0, "added": 0,
                                                       "edit_rate": 0.0, "known": True}}
    # 교차분석: 강의안 쪽과 필기 쪽을 따로 본다
    cmp_ = _gen(client, course, llm, "compare",
                {"missing": [{"concept": "덱", "lecture_point": "", "why": ""}], "covered": [{"concept": "덱", "note": ""}],
                 "emphasis": [], "mismatches": [], "note": ""},
                keys=[f"file:{course['lecture'].id}"], note_keys=[f"file:{course['note'].id}"])
    assert cmp_["content"]["grounding"]["items"] == {"missing.0": True, "covered.0": False}


# ---------- 2층 사용자 수정·틀림 표시 ----------


def test_first_edit_keeps_the_original_once_and_counts_item_changes(
    client: TestClient, course: dict[str, Any], llm: FakeLlmClient  # noqa: F811
) -> None:
    cards = [{"term": t, "definition": d, "example": ""} for t, d in (("스택", "LIFO 구조"), ("큐", "FIFO 구조"), ("힙", "트리"))]
    art = _gen(client, course, llm, "vocab", {"cards": cards, "note": ""})
    # 제목만 바꾸면 처음 결과를 보관하지 않는다
    assert "original" not in client.patch(f"/api/artifacts/{art['id']}", json={"title": "새 제목"}).json()["content"]

    first = {"cards": [cards[0], {**cards[1], "definition": "먼저 넣은 것을 먼저 꺼냄"}], "note": ""}
    res = client.patch(f"/api/artifacts/{art['id']}", json={"data": first}).json()
    assert res["content"]["original"]["data"]["cards"] == cards and res["content"]["edited"] is True
    assert res["content"]["grounding"] == art["content"]["grounding"]  # 근거 확인은 처음 결과 그대로
    assert res["review"]["origin"] == {"cards.0": "cards.0"}  # 0번만 그대로
    assert res["review"]["edit"] == {"items": 3, "changed": 1, "removed": 1, "added": 0, "edit_rate": 0.667, "known": True}

    # 두 번째 저장: 처음 결과는 덮어쓰지 않는다. 앞 카드를 지우면 뒤 카드는 자리만 옮겨도 '그대로'
    second = {"cards": [cards[1], cards[2], {"term": "덱", "definition": "양쪽", "example": ""}], "note": ""}
    res = client.patch(f"/api/artifacts/{art['id']}", json={"data": second}).json()
    assert res["content"]["original"]["data"]["cards"] == cards
    assert res["review"]["origin"] == {"cards.0": "cards.1", "cards.1": "cards.2"}
    assert res["review"]["edit"] == {"items": 3, "changed": 0, "removed": 1, "added": 1, "edit_rate": 0.333, "known": True}


def test_flowchart_and_mindmap_edits_keep_existing_checks(
    client: TestClient, course: dict[str, Any], llm: FakeLlmClient  # noqa: F811
) -> None:
    steps = [{"text": "시작", "kind": "start", "no": ""}, {"text": "크기가 맞는가?", "kind": "decision", "no": "끝"},
             {"text": "끝", "kind": "end", "no": ""}]
    art = _gen(client, course, llm, "flowchart", {"title": "곱셈", "steps": steps, "note": ""})
    edited = {"title": "곱셈", "steps": [steps[0], {"text": "끝", "kind": "end", "no": "지워질 글"}], "note": ""}
    res = client.patch(f"/api/artifacts/{art['id']}", json={"data": edited}).json()
    assert [s["no"] for s in res["content"]["data"]["steps"]] == ["", ""]  # clean_flow는 그대로
    assert res["content"]["original"]["data"]["steps"][1]["no"] == "끝"
    assert res["review"]["origin"] == {"steps.0": "steps.0", "steps.1": "steps.2"}

    nodes = [{"id": 1, "parent": 0, "text": "스택"}, {"id": 2, "parent": 1, "text": "LIFO"}, {"id": 3, "parent": 0, "text": "큐"}]
    mind = _gen(client, course, llm, "mindmap", {"title": "자료구조", "nodes": nodes, "note": ""})
    bad = {"title": "자료구조", "nodes": [{"id": 1, "parent": 2, "text": "가"}, {"id": 2, "parent": 1, "text": "나"}], "note": ""}
    assert client.patch(f"/api/artifacts/{mind['id']}", json={"data": bad}).status_code == 400
    assert "original" not in client.get(f"/api/artifacts/{mind['id']}").json()["content"]  # 거절된 저장은 보관도 안 함
    ok = {"title": "자료구조", "nodes": [nodes[0], {**nodes[1], "text": "후입선출"}, {"id": 7, "parent": 0, "text": "덱"}], "note": ""}
    res = client.patch(f"/api/artifacts/{mind['id']}", json={"data": ok}).json()
    assert res["review"]["origin"] == {"nodes.1": "nodes.1"}  # 노드 번호로 맞춤
    assert res["review"]["edit"]["changed"] == 1 and res["review"]["edit"]["removed"] == 1 and res["review"]["edit"]["added"] == 1


def test_flags_mark_items_wrong_without_editing(
    client: TestClient, session: Session, course: dict[str, Any], llm: FakeLlmClient  # noqa: F811
) -> None:
    art = _gen(client, course, llm, "quiz", {"blanks": [{"sentence": "스택은 ____ 구조", "answer": "LIFO", "explanation": ""}],
                                             "questions": [{"question": "FIFO는?", "choices": ["스택", "큐"], "answer_index": 0,
                                                            "explanation": ""}], "note": ""})
    url = f"/api/artifacts/{art['id']}/flags"
    res = client.post(url, json={"key": "questions.0"}).json()
    assert list(res["content"]["flags"]) == ["questions.0"] and res["content"]["edited"] is False
    assert client.post(url, json={"key": "questions.5"}).status_code == 400  # 없는 항목
    assert client.post(url, json={"key": "cards.0"}).status_code == 400  # 그 도구의 항목이 아님
    # 고친 뒤에도 틀림 표시는 처음 결과 기준 키로 남고, 지운 항목에도 표시할 수 있다
    client.patch(f"/api/artifacts/{art['id']}", json={"data": {"blanks": art["content"]["data"]["blanks"], "questions": [], "note": ""}})
    res = client.post(url, json={"key": "blanks.0"}).json()
    assert set(res["content"]["flags"]) == {"questions.0", "blanks.0"}
    res = client.post(url, json={"key": "questions.0", "wrong": False}).json()
    assert set(res["content"]["flags"]) == {"blanks.0"}
    other = User(display_name="남", email="other2@example.com")
    session.add(other)
    session.flush()
    theirs = Artifact(user_id=other.id, kind="QUIZ", course_id=course["course"].id, title="남의 것",
                      content={"tool": "quiz", "data": {"blanks": [], "questions": []}})
    session.add(theirs)
    session.commit()
    assert client.post(f"/api/artifacts/{theirs.id}/flags", json={"key": "blanks.0"}).status_code == 404


def test_old_artifacts_without_grounding_still_work(client: TestClient, session: Session, user: User,
                                                    course: dict[str, Any]) -> None:  # noqa: F811
    old = Artifact(user_id=user.id, kind="VOCAB", course_id=course["course"].id, title="예전 단어장",
                   content={"version": 1, "tool": "vocab", "data": {"cards": [{"term": "스택", "definition": "LIFO", "example": ""}],
                                                                    "note": ""}, "edited": False})
    session.add(old)
    session.commit()
    res = client.get(f"/api/artifacts/{old.id}").json()
    assert "grounding" not in res["content"] and res["review"]["edit"]["items"] == 1
    res = client.patch(f"/api/artifacts/{old.id}", json={"data": {"cards": [], "note": ""}})
    assert res.status_code == 400  # 기존 검사(카드 1장 이상)는 그대로
    res = client.patch(f"/api/artifacts/{old.id}", json={"data": {"cards": [{"term": "큐", "definition": "FIFO", "example": ""}], "note": ""}})
    assert res.status_code == 200 and res.json()["content"]["original"]["data"]["cards"][0]["term"] == "스택"


def test_align_and_item_keys_helpers() -> None:
    assert item_keys("summary", {"sections": [{}, {}], "key_terms": ["a"]}) == ["sections.0", "sections.1", "key_terms.0"]
    assert item_keys("mindmap", {"nodes": [{"id": 5}, {"id": 2}]}) == ["nodes.5", "nodes.2"]
    al = align("quiz", {"blanks": [1, 2], "questions": [3]}, {"blanks": [2], "questions": [3, 4]})
    assert al.origin == {"blanks.0": "blanks.1", "questions.0": "questions.0"}
    assert (al.removed, al.added, al.changed, al.total) == (["blanks.0"], ["questions.1"], [], 3)
    # 11/19 이전에 고친 것(처음 결과 없음)은 비교할 수 없다
    assert edit_stats("vocab", {"edited": True, "data": {"cards": [1]}})["known"] is False


# ---------- 집계 ----------


def test_ai_quality_summarizes_per_tool_without_people(
    client: TestClient, session: Session, user: User, course: dict[str, Any], llm: FakeLlmClient  # noqa: F811
) -> None:
    start = datetime.now(UTC) - timedelta(minutes=1)
    cards = [{"term": "스택", "definition": "LIFO 구조", "example": ""}, {"term": "힙", "definition": "트리", "example": ""}]
    a1 = _gen(client, course, llm, "vocab", {"cards": cards, "note": ""})  # 근거율 0.5
    a2 = _gen(client, course, llm, "vocab", {"cards": cards[:1], "note": ""})  # 근거율 1.0
    client.patch(f"/api/artifacts/{a1['id']}", json={"data": {"cards": cards[:1], "note": ""}})  # 1장 지움
    client.post(f"/api/artifacts/{a2['id']}/flags", json={"key": "cards.0"})
    _gen(client, course, llm, "summary", {"title": "요약", "sections": [{"heading": "스택", "points": ["LIFO"]}],
                                          "key_terms": [], "note": ""})  # 확인할 용어 없음 → 근거율 없음
    other = User(display_name="팀", email="team@example.com")
    session.add(other)
    session.flush()
    session.add_all([
        Artifact(user_id=user.id, kind="VOCAB", course_id=course["course"].id, title="예전",  # 예전에 고친 것: 처음 결과 없음
                 content={"tool": "vocab", "edited": True, "data": {"cards": cards}}),
        Artifact(user_id=other.id, kind="VOCAB", course_id=course["course"].id, title="팀 계정",
                 content={"tool": "vocab", "data": {"cards": cards}, "grounding": {"rate": 0.0, "checked": 2, "found": 0}}),
        Artifact(user_id=user.id, kind="VOCAB", course_id=course["course"].id, title="오래된 것", content={"tool": "vocab"},
                 created_at=start - timedelta(days=30)),
        Artifact(user_id=user.id, kind="FLOWCHART", course_id=course["course"].id, title="도구 아님", content={}),
    ])
    session.commit()

    q = ai_quality(session, since=start, exclude_user_ids=[other.id])
    v = q["tools"]["vocab"]
    assert v == {"artifacts": 3, "grounded_artifacts": 2, "avg_grounding_rate": 0.75, "grounding_checked": 3,
                 "grounding_found": 2, "edited_artifacts": 2, "edited_ratio": 0.667, "items": 3, "changed_items": 0,
                 "removed_items": 1, "added_items": 0, "item_edit_rate": 0.333, "flagged_items": 1, "flagged_artifacts": 1}
    assert q["tools"]["summary"]["artifacts"] == 1 and q["tools"]["summary"]["avg_grounding_rate"] is None
    assert q["tools"]["quiz"]["artifacts"] == 0 and q["tools"]["quiz"]["edited_ratio"] is None
    assert q["total"]["artifacts"] == 4 and q["total"]["avg_grounding_rate"] == 0.75
    assert set(q) == {"since", "until", "tools", "total"} and set(q["tools"]) == {
        "vocab", "flowchart", "mindmap", "summary", "quiz", "compare"}
    # 팀 계정을 빼지 않으면 들어간다
    assert ai_quality(session, since=start)["tools"]["vocab"]["artifacts"] == 4
    assert ai_quality(session, since=start, until=start)["total"]["artifacts"] == 0
