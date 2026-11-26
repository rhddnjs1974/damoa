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

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

import sqlalchemy as sa

from app.domain.models import Artifact, EventLog, User
from app.domain.services.ai_quality import (
    DELETED_EVENT,
    GROUNDING_RULE,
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

# 11/26부터 AI 학습 도구는 기본 꺼짐. 이 파일의 시험은 켠 상태로 본다
pytestmark = pytest.mark.usefixtures("ai_tools_on")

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
    assert (g["checked"], g["found"], g["rate"], g["rule"]) == (3, 1, 0.333, GROUNDING_RULE) and GROUNDING_RULE == 2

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
                                                       "moved": 0, "edit_rate": 0.0, "known": True}}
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
    assert res["review"]["edit"] == {"items": 3, "changed": 1, "removed": 1, "added": 0, "moved": 0, "edit_rate": 0.667,
                                     "known": True}

    # 두 번째 저장: 처음 결과는 덮어쓰지 않는다. 앞 카드를 지우면 뒤 카드는 자리만 옮겨도 '그대로'
    second = {"cards": [cards[1], cards[2], {"term": "덱", "definition": "양쪽", "example": ""}], "note": ""}
    res = client.patch(f"/api/artifacts/{art['id']}", json={"data": second}).json()
    assert res["content"]["original"]["data"]["cards"] == cards
    assert res["review"]["origin"] == {"cards.0": "cards.1", "cards.1": "cards.2"}
    assert res["review"]["edit"] == {"items": 3, "changed": 0, "removed": 1, "added": 1, "moved": 0, "edit_rate": 0.333,
                                     "known": True}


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
    assert v == {"artifacts": 3, "deleted_artifacts": 0, "grounded_artifacts": 2, "avg_grounding_rate": 0.75, "grounding_checked": 3,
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


# ---------- 11/19 검토 반영 ----------


def test_rule_2_matches_words_not_letters() -> None:
    """검토 9: 영문은 낱말 단위, 짧은 말의 한 글자 낱말도 맞춤, 공백을 넘는 일치는 한글 낱말 경계에서만."""
    cases = [
        ("ROM", "Data is loaded from disk", False), ("RAM", "This program runs", False),
        ("set", "Press reset now", False), ("tree", "Walk down the street", False),
        ("RAM", "RAM is fast", True),
        ("B-트리", "트리는 자료구조다", False), ("B-트리", "B 트리는 균형 트리다", True),
        ("2-3 트리", "트리는 자료구조다", False), ("A* 탐색", "너비 우선 탐색", False),
        ("힙", "정렬은 데이터 구조를 이용한다", False), ("힙", "힙은 완전 이진 트리다", True),
        ("힙", "힙스터", False),  # 한 글자는 낱말의 머리와 똑같아야
        ("이진 트리", "이 진행 과정에서 트리를 만든다", False),  # 낱말을 넘는 부분 일치 막음
        ("3", "노드가 3개 있다", True),  # 숫자 뒤 한글 단위를 뗌
        ("정렬하다", "배열을 정렬한다", True),
        ("시간복잡도", "시간 복잡도는 O(1)이다.", True), ("자료구조", "이것은 자료 구조의 하나", True),
        ("O(1)", "시간 복잡도는 O(1)이다.", True),
    ]
    for text, source, want in cases:
        assert found_in(text, _Source.of(source)) is want, (text, source)
    assert core_tokens("B-트리", short=True) == ["b", "트리"] and core_tokens("B-트리") == ["트리"]
    # 빈칸 정답 '3'은 자료의 '3개'에서 찾는다
    quiz = {"blanks": [{"sentence": "노드는 ____개", "answer": "3"}], "questions": []}
    assert ground("quiz", quiz, "노드가 3개 있다")["items"] == {"blanks.0": True}


def test_legacy_edited_artifact_never_gets_an_original(
    client: TestClient, session: Session, user: User, course: dict[str, Any]  # noqa: F811
) -> None:
    """검토 7: 11/19 이전에 고친 산출물(edited, original 없음)은 다시 고쳐도 사용자 판을 처음 결과로 보관하지 않는다."""
    cards = [{"term": "스택", "definition": "LIFO", "example": ""}, {"term": "큐", "definition": "FIFO", "example": ""}]
    old = Artifact(user_id=user.id, kind="VOCAB", course_id=course["course"].id, title="예전에 고친 단어장",
                   content={"version": 1, "tool": "vocab", "data": {"cards": cards, "note": ""}, "edited": True,
                            "flags": {"cards.0": "2026-11-19T00:00:00+00:00"}})
    session.add(old)
    session.commit()
    changed = {"cards": [cards[0], {**cards[1], "definition": "선입선출"}], "note": ""}
    res = client.patch(f"/api/artifacts/{old.id}", json={"data": changed}).json()
    assert "original" not in res["content"] and res["content"]["edited"] is True
    assert res["review"]["edit"]["known"] is False and res["review"]["edit"]["changed"] == 0
    assert res["review"]["origin"] == {}  # AI가 만든 항목을 몰라 근거·틀림 버튼을 숨긴다
    url = f"/api/artifacts/{old.id}/flags"
    assert client.post(url, json={"key": "cards.1"}).status_code == 400  # 새 표시는 받지 않음
    assert client.post(url, json={"key": "cards.0", "wrong": False}).json()["content"]["flags"] == {}  # 남은 표시는 지움
    v = ai_quality(session, since=datetime.now(UTC) - timedelta(days=1))["tools"]["vocab"]
    assert (v["artifacts"], v["edited_artifacts"], v["items"]) == (1, 1, 0)  # 항목 수정 계산에서 빠짐


def test_mindmap_moved_children_stay_the_same(
    client: TestClient, course: dict[str, Any], llm: FakeLlmClient  # noqa: F811
) -> None:
    """검토 10: 노드를 빼서 아이가 가운데로 옮겨져도 글이 같으면 그대로(근거·틀림 표시 유지), 옮김은 따로 센다."""
    nodes = [{"id": 1, "parent": 0, "text": "자료구조"}, {"id": 2, "parent": 1, "text": "스택"},
             {"id": 3, "parent": 1, "text": "큐"}, {"id": 4, "parent": 1, "text": "덱"}]
    after = [{**n, "parent": 0} for n in nodes[1:]]  # 화면의 '빼기'와 같은 결과
    al = align("mindmap", {"nodes": nodes}, {"nodes": after})
    assert al.origin == {"nodes.2": "nodes.2", "nodes.3": "nodes.3", "nodes.4": "nodes.4"}
    assert (al.changed, al.removed, al.moved) == ([], ["nodes.1"], ["nodes.2", "nodes.3", "nodes.4"])
    mind = _gen(client, course, llm, "mindmap", {"title": "자료구조", "nodes": nodes, "note": ""})
    res = client.patch(f"/api/artifacts/{mind['id']}", json={"data": {"title": "자료구조", "nodes": after, "note": ""}}).json()
    assert res["review"]["edit"] == {"items": 4, "changed": 0, "removed": 1, "added": 0, "moved": 3, "edit_rate": 0.25,
                                     "known": True}
    assert set(res["review"]["origin"]) == {"nodes.2", "nodes.3", "nodes.4"}
    # 글이 바뀌면 위 노드가 같아도 바뀜
    al = align("mindmap", {"nodes": nodes}, {"nodes": [nodes[0], {**nodes[1], "text": "스택(LIFO)"}, *nodes[2:]]})
    assert al.changed == ["nodes.2"] and al.moved == []


def test_saving_the_same_content_is_not_an_edit(
    client: TestClient, course: dict[str, Any], llm: FakeLlmClient  # noqa: F811
) -> None:
    """검토 11: 정리한 새 data가 지금 data와 같으면 edited·original을 건드리지 않는다."""
    quiz = {"blanks": [{"sentence": "스택은 ____ 구조", "answer": "LIFO", "explanation": ""}],
            "questions": [{"question": "FIFO는?", "choices": ["스택", "큐"], "answer_index": 1, "explanation": ""}], "note": ""}
    art = _gen(client, course, llm, "quiz", quiz)
    res = client.patch(f"/api/artifacts/{art['id']}", json={"data": art["content"]["data"], "title": "새 제목"}).json()
    assert res["title"] == "새 제목" and res["content"]["edited"] is False and "original" not in res["content"]
    steps = [{"text": "시작", "kind": "start", "no": ""}, {"text": "스택에 넣는다", "kind": "process", "no": ""},
             {"text": "끝", "kind": "end", "no": ""}]
    flow = _gen(client, course, llm, "flowchart", {"title": "넣기", "steps": steps, "note": ""})
    same = {**flow["content"]["data"], "steps": [{k: v for k, v in s.items() if k != "no"} for s in steps]}  # 정리하면 같음
    res = client.patch(f"/api/artifacts/{flow['id']}", json={"data": same}).json()
    assert res["content"]["edited"] is False and "original" not in res["content"]
    res = client.patch(f"/api/artifacts/{art['id']}", json={"data": {**quiz, "questions": []}}).json()
    assert res["content"]["edited"] is True and res["content"]["original"]["data"]["questions"] == quiz["questions"]


def test_flags_left_on_edited_items_can_be_cleared(
    client: TestClient, course: dict[str, Any], llm: FakeLlmClient  # noqa: F811
) -> None:
    """검토 12: 틀림 표시를 한 뒤 그 항목을 고치거나 빼도 표시는 처음 키로 남고(집계에 셈), 지울 수 있다."""
    cards = [{"term": t, "definition": d, "example": ""} for t, d in (("스택", "LIFO 구조"), ("큐", "FIFO 구조"), ("힙", "트리"))]
    art = _gen(client, course, llm, "vocab", {"cards": cards, "note": ""})
    url = f"/api/artifacts/{art['id']}/flags"
    client.post(url, json={"key": "cards.1"})
    client.post(url, json={"key": "cards.2"})
    res = client.patch(f"/api/artifacts/{art['id']}",
                       json={"data": {"cards": [cards[0], {**cards[1], "definition": "선입선출"}], "note": ""}}).json()
    assert set(res["content"]["flags"]) == {"cards.1", "cards.2"}
    assert "cards.1" not in res["review"]["origin"].values()  # 화면에서는 항목 옆 버튼이 없어 따로 목록으로 보인다
    res = client.post(url, json={"key": "cards.2", "wrong": False}).json()
    assert set(res["content"]["flags"]) == {"cards.1"}


def test_deleted_artifacts_stay_in_quality_without_people(
    client: TestClient, session: Session, user: User, course: dict[str, Any], llm: FakeLlmClient  # noqa: F811
) -> None:
    """검토 3·13: 지운 산출물은 사람 칸 없는 품질 요약으로 남아 집계에 들고, 지운 수를 따로 보인다."""
    since = datetime.now(UTC) - timedelta(days=1)
    cards = [{"term": "스택", "definition": "LIFO 구조", "example": ""}, {"term": "힙", "definition": "트리", "example": ""}]
    _gen(client, course, llm, "vocab", {"cards": cards, "note": ""})
    gone = _gen(client, course, llm, "vocab", {"cards": cards, "note": ""})
    client.post(f"/api/artifacts/{gone['id']}/flags", json={"key": "cards.1"})
    client.patch(f"/api/artifacts/{gone['id']}", json={"data": {"cards": cards[:1], "note": ""}})
    before = ai_quality(session, since=since)["tools"]["vocab"]
    assert client.delete(f"/api/artifacts/{gone['id']}").status_code == 204
    event = session.scalars(sa.select(EventLog).where(EventLog.name == DELETED_EVENT)).one()
    assert event.user_id is None
    # 11/20 6번 묶음: 사람 번호 대신 구분(cohort)만 함께 남겨 지표 범위로 거른다
    assert set(event.props) == {"tool", "created_at", "grounding", "edited", "edit", "flags", "cohort"}
    assert event.props["cohort"] == "team"
    dumped = json.dumps(event.props, ensure_ascii=False)
    assert gone["title"] not in dumped and "스택" not in dumped and gone["id"] not in dumped and str(user.id) not in dumped
    assert event.props["created_at"].endswith(":00:00+00:00")  # 시 단위
    after = ai_quality(session, since=since)["tools"]["vocab"]
    assert after == {**before, "deleted_artifacts": 1}  # 지워도 숫자가 그대로
    # 범위: 팀원이 지운 것은 '전체'에만 들고 '파일럿만'에서는 빠진다. 구분이 없는 옛 기록은 팀원으로 본다
    assert ai_quality(session, since=since, scope="all")["tools"]["vocab"] == after
    assert ai_quality(session, since=since, scope="pilot")["tools"]["vocab"]["artifacts"] == 0
    old = dict(event.props)
    old.pop("cohort")
    event.props = old
    session.commit()
    assert ai_quality(session, since=since, scope="all")["tools"]["vocab"]["deleted_artifacts"] == 1
    assert ai_quality(session, since=since, scope="pilot")["tools"]["vocab"]["deleted_artifacts"] == 0
    assert (after["artifacts"], after["flagged_items"], after["removed_items"], after["grounded_artifacts"]) == (2, 1, 1, 2)
    # 기간 밖(만든 시각 기준)이면 빠진다
    later = ai_quality(session, since=datetime.now(UTC) + timedelta(hours=2))["tools"]["vocab"]
    assert later["artifacts"] == 0 and later["deleted_artifacts"] == 0
    # 도구 결과가 아닌 산출물은 남기지 않는다
    plain = Artifact(user_id=user.id, kind="VOCAB", course_id=course["course"].id, title="도구 아님", content={})
    session.add(plain)
    session.commit()
    assert client.delete(f"/api/artifacts/{plain.id}").status_code == 204
    assert session.scalar(sa.select(sa.func.count()).select_from(EventLog).where(EventLog.name == DELETED_EVENT)) == 1


def test_quality_skips_synthetic_and_old_rule_results(session: Session, user: User, course: dict[str, Any]) -> None:  # noqa: F811
    """검토 8: 시연 합성 산출물(content.synthetic)은 빼고, 예전 규칙 번호의 근거율은 평균에 넣지 않는다."""
    cards = [{"term": "스택", "definition": "LIFO", "example": ""}]
    session.add_all([
        Artifact(user_id=user.id, kind="VOCAB", course_id=course["course"].id, title="합성",
                 content={"tool": "vocab", "data": {"cards": cards}, "edited": False, "synthetic": True}),
        Artifact(user_id=user.id, kind="VOCAB", course_id=course["course"].id, title="규칙 1",
                 content={"tool": "vocab", "data": {"cards": cards}, "edited": False,
                          "grounding": {"rule": 1, "rate": 1.0, "checked": 1, "found": 1}}),
    ])
    session.commit()
    v = ai_quality(session, since=datetime.now(UTC) - timedelta(days=1))["tools"]["vocab"]
    assert (v["artifacts"], v["grounded_artifacts"], v["avg_grounding_rate"], v["items"]) == (1, 0, None, 1)
