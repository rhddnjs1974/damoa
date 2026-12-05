"""과목 통합 노트(12/4, docs/course-notes.md). 합성 데이터와 가짜 LLM만.

근거 문단 번호·종류·쪽·녹음 시각, 인용 검사(없는 번호 버림, 근거 없음 표시), 녹음 강조·필기에서 강조·필기로 더해짐 표시,
범위와 주차 미정, 새 자료 수, 묶음 나눠 쓰기와 같은 이름 단원 합치기, 다시 쓰기에서 고친·붙여 넣은 문단 남기기,
기말 노트의 중간 노트 참고, 같은 노트 안 앞 단원 참고(12/5), 지난 학기 비슷한 자료(12/5), AI 꺼짐, 남의 과목·문단 404.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.deps import get_storage_dir
from app.api.enrich import get_enrich_client
from app.domain.models import (
    AiUsageLog,
    Course,
    CourseKind,
    File,
    FileOrigin,
    FileText,
    LectureHighlight,
    ProjectScope,
    Season,
    Source,
    Term,
    User,
)
from app.domain.services import course_notes as svc
from app.integrations.llm.fake import FakeLlmClient
from app.main import app as fastapi_app

FALL_START = datetime(2026, 9, 1, tzinfo=UTC)


class Replies(FakeLlmClient):
    """부를 때마다 다음 답을 돌려준다(마지막 답은 되풀이)."""

    def __init__(self, *replies: dict[str, Any]) -> None:
        super().__init__(reply=json.dumps(replies[0], ensure_ascii=False))
        self.replies = [json.dumps(r, ensure_ascii=False) for r in replies]

    def complete(self, prompt: str, **kw: Any):  # type: ignore[override]
        self.reply = self.replies[min(len(self.calls), len(self.replies) - 1)]
        return super().complete(prompt, **kw)


@pytest.fixture
def api(client: TestClient, tmp_path: Path) -> Iterator[TestClient]:
    fastapi_app.dependency_overrides[get_storage_dir] = lambda: tmp_path
    yield client
    fastapi_app.dependency_overrides.pop(get_enrich_client, None)


def _use(llm: FakeLlmClient | None) -> None:
    fastapi_app.dependency_overrides[get_enrich_client] = lambda: llm


@pytest.fixture
def course(session: Session, user: User) -> Course:
    term = Term(user_id=user.id, source=Source.CANVAS, external_id="t-notes", name="2026년 2학기", year=2026,
                season=Season.FALL, sort_key=20263, start_at=FALL_START, end_at=datetime(2026, 12, 20, tzinfo=UTC))
    session.add(term)
    session.flush()
    c = Course(user_id=user.id, term_id=term.id, source=Source.CANVAS, external_id="ca", name="컴퓨터구조",
               course_code="컴퓨터구조", lms_state="available")
    session.add(c)
    session.commit()
    return c


_n = iter(range(1, 10_000))


def _file(session: Session, user: User, course: Course, name: str, *, week: int | None, text: str, day: int,
          **ft: object) -> File:
    f = File(user_id=user.id, origin=FileOrigin.USER_UPLOAD, filename=name, course_id=course.id, term_id=course.term_id,
             week_no=week, storage_key=f"k/{next(_n)}", size_bytes=10)
    session.add(f)
    session.flush()
    f.created_at = datetime(2026, 9, day, 3, tzinfo=UTC)
    session.add(FileText(file_id=f.id, method="pdf", text=text, char_count=len(text), truncated=False, **ft))
    session.commit()
    return f


@pytest.fixture
def materials(session: Session, user: User, course: Course) -> dict[str, File]:
    lec = _file(session, user, course, "강의안 3주 파이프라인.pdf", week=3, text="파이프라인은 명령어를 다섯 단계로 나눠 겹쳐 실행한다.", day=1)
    hand = _file(session, user, course, "필기.jpg", week=4, day=2, enrich_kind="handwriting", enrich_status="done",
                 text="--- 1쪽 ---\n⟦손글씨: ⟦강조: 속도 향상은 단계 수보다 작다⟧⟧")
    rec = _file(session, user, course, "4주 녹음 전사본.txt", week=4, day=3, enrich_kind="transcript", enrich_status="done",
                text="[00:10] 가장 긴 단계가 클럭 주기를 정합니다 이건 시험에 꼭 냅니다")
    session.add(LectureHighlight(user_id=user.id, file_id=rec.id, position=0, start_sec=10.0, importance="high",
                                 quote="가장 긴 단계가 클럭 주기를 정합니다 이건 시험에 꼭 냅니다", corrected=None,
                                 reason="시험에 꼭", concept="클럭 주기", cues=["시험에"], method="rule"))
    later = _file(session, user, course, "강의안 11주.pdf", week=11, text="캐시는 지역성을 쓴다.", day=20)
    undated = _file(session, user, course, "주차 모름.pdf", week=None, text="주차 없는 자료", day=21)
    session.commit()
    return {"lec": lec, "hand": hand, "rec": rec, "later": later, "undated": undated}


REPLY = {"sections": [{"title": "파이프라인", "blocks": [
    {"text": "가장 긴 단계가 클럭 주기를 정한다.", "sources": ["E1", "E3"], "see_also": []},
    {"text": "실제 속도 향상은 단계 수보다 작다.", "sources": ["E2"], "see_also": []},
    {"text": "근거 없이 지어낸 문장.", "sources": ["E99"], "see_also": []},
]}]}


def _write(api: TestClient, course: Course, scope: str = "midterm") -> dict[str, Any]:
    r = api.post(f"/api/courses/{course.id}/notes/{scope}/write")
    assert r.status_code == 200, r.text
    note = r.json()
    while note["status"] == "writing":
        r = api.post(f"/api/courses/{course.id}/notes/{scope}/step")
        assert r.status_code == 200, r.text
        note = r.json()
    return note


def _get(api: TestClient, course: Course) -> dict[str, Any]:
    r = api.get(f"/api/courses/{course.id}/notes")
    assert r.status_code == 200, r.text
    return r.json()


def test_evidence_numbers_kinds_pages_and_times(session: Session, user: User, course: Course,
                                                materials: dict[str, File]) -> None:
    note = svc.get_or_create(session, user, course, "midterm")
    ev, seen = svc.collect_evidence(session, user, course, note)
    by = {e.eid: e for e in ev}
    assert [e.eid for e in ev] == ["E1", "E2", "E3", "E4"]
    assert by["E1"].kind == "lecture" and by["E1"].week == 3
    assert by["E2"].kind == "note" and by["E2"].page == 1 and by["E2"].emphasis
    assert by["E3"].kind == "recording" and by["E3"].time == "00:10" and by["E3"].importance == "high"
    assert "클럭 주기" in by["E3"].text
    assert by["E4"].kind == "lecture" and by["E4"].time == "00:10"  # 전사본 본문(교수님 말)
    # 범위 밖(11주)과 주차 미정은 근거에 없다
    assert {e.filename for e in ev} == {"강의안 3주 파이프라인.pdf", "필기.jpg", "4주 녹음 전사본.txt"}
    assert len(seen) == 3


def test_write_checks_citations_and_sets_badges(api: TestClient, session: Session, course: Course,
                                                materials: dict[str, File]) -> None:
    llm = Replies(REPLY)
    _use(llm)
    note = _write(api, course)
    assert note["status"] == "done" and note["written_at"] and note["stale"] == 0
    assert note["files_in_range"] == 3 and note["undated"] == 1
    [sec] = note["sections"]
    assert sec["title"] == "파이프라인" and (sec["week_from"], sec["week_to"]) == (3, 4)
    b0, b1, b2 = sec["blocks"]
    assert {s["kind"] for s in b0["sources"]} == {"lecture", "recording"}
    assert {"kind": "recording", "importance": "high"} in b0["badges"]
    assert b1["badges"] == [{"kind": "note_emphasis", "weeks": [4]}, {"kind": "note_only", "weeks": [4]}]
    assert b1["sources"][0]["page"] == 1 and b1["sources"][0]["emphasis"] is True
    assert b2["sources"] == [] and b2["badges"] == [{"kind": "no_source"}]
    # 지시문에는 근거 번호와 종류가 들어가고, 범위 밖 자료는 들어가지 않는다
    prompt = llm.calls[0]["prompt"]
    assert '"id": "E3"' in prompt and "녹음 출제 암시" in prompt and "캐시는 지역성" not in prompt
    assert '"emphasis": "있음"' in prompt  # 12/5 필기 강조 근거는 표시해 넘긴다
    assert session.scalar(sa.select(sa.func.count()).select_from(AiUsageLog).where(AiUsageLog.feature == "enrich.note")) == 1


def test_stale_count_and_range_change(api: TestClient, session: Session, user: User, course: Course,
                                      materials: dict[str, File]) -> None:
    _use(Replies(REPLY))
    _write(api, course)
    _file(session, user, course, "5주 필기.pdf", week=5, text="새로 올린 필기", day=22)
    mid = _get(api, course)["notes"][0]
    assert mid["scope"] == "midterm" and mid["stale"] == 1
    r = api.put(f"/api/courses/{course.id}/notes/midterm/range", json={"week_from": 1, "week_to": 3})
    assert r.status_code == 200 and r.json()["files_in_range"] == 1
    assert api.put(f"/api/courses/{course.id}/notes/midterm/range", json={"week_from": 5, "week_to": 2}).status_code == 422


def test_groups_split_and_same_title_merges(api: TestClient, session: Session, course: Course,
                                            materials: dict[str, File], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(svc, "CALL_CHARS", 40)
    first = {"sections": [{"title": "파이프라인", "blocks": [{"text": "앞 묶음 문단", "sources": ["E1"], "see_also": []}]}]}
    second = {"sections": [{"title": "파이 프라인", "blocks": [{"text": "뒤 묶음 문단", "sources": ["E2", "E1"], "see_also": []}]},
                           {"title": "클럭", "blocks": [{"text": "클럭 문단", "sources": ["E3"], "see_also": []}]}]}
    llm = Replies(first, second)
    _use(llm)
    note = _write(api, course)
    assert note["steps_total"] >= 2 and len(llm.calls) == note["steps_total"]
    titles = [s["title"] for s in note["sections"]]
    assert titles[0] == "파이프라인" and titles.count("파이프라인") == 1
    texts = [b["text"] for b in note["sections"][0]["blocks"]]
    assert texts[:2] == ["앞 묶음 문단", "뒤 묶음 문단"]
    # 묶음 밖 번호(뒤 묶음의 E1)는 버린다
    assert [s["kind"] for s in note["sections"][0]["blocks"][1]["sources"]] == ["note"]
    assert "앞 묶음에서 이미 쓴 단원 이름" in llm.calls[1]["prompt"]


def test_rewrite_keeps_edited_and_pasted_blocks(api: TestClient, session: Session, course: Course,
                                                materials: dict[str, File]) -> None:
    _use(Replies(REPLY))
    sec = _write(api, course)["sections"][0]
    r = api.patch(f"/api/note-blocks/{sec['blocks'][1]['id']}", json={"text": "내가 고친 문단"})
    assert r.status_code == 200 and r.json()["edited"] is True
    r = api.post(f"/api/note-sections/{sec['id']}/blocks", json={"text": "바깥 AI가 준 예시", "origin": "pasted"})
    assert r.status_code == 200 and r.json()["sources"][0]["kind"] == "external_ai"
    assert api.delete(f"/api/note-blocks/{sec['blocks'][2]['id']}").status_code == 204
    renamed = {"sections": [{"title": "클럭 주기", "blocks": [{"text": "새로 쓴 문단", "sources": ["E3"], "see_also": []}]}]}
    _use(Replies(renamed))
    note = _write(api, course)
    by_title = {s["title"]: s for s in note["sections"]}
    assert [b["text"] for b in by_title["클럭 주기"]["blocks"]] == ["새로 쓴 문단"]
    # 옛 단원 이름이 새 노트에 없으면 그 이름의 단원을 만들어 남긴다. 고치지 않은 AI 문단은 지워진다
    kept = by_title["파이프라인"]["blocks"]
    assert [b["text"] for b in kept] == ["내가 고친 문단", "바깥 AI가 준 예시"]
    assert [b["origin"] for b in kept] == ["ai", "pasted"]


def test_final_note_refers_to_midterm_sections(api: TestClient, session: Session, course: Course,
                                               materials: dict[str, File]) -> None:
    _use(Replies(REPLY))
    mid = _write(api, course)
    final_reply = {"sections": [{"title": "캐시", "blocks": [{"text": "캐시는 지역성을 쓴다.", "sources": ["E1"],
                                                              "see_also": ["M1", "M9"]}]}]}
    llm = Replies(final_reply)
    _use(llm)
    final = _write(api, course, "final")
    [block] = final["sections"][0]["blocks"]
    assert block["refs"] == [{"section_id": mid["sections"][0]["id"], "title": "파이프라인", "week_from": 3, "week_to": 4,
                              "scope": "midterm"}]
    assert '"id": "M1"' in llm.calls[0]["prompt"] and "강의안 11주.pdf" in llm.calls[0]["prompt"]
    assert block["sources"][0]["week"] == 11


def test_ai_off_and_empty_range(api: TestClient, session: Session, course: Course, materials: dict[str, File]) -> None:
    _use(None)
    out = _get(api, course)
    assert out["can_write"] is False and [n["scope"] for n in out["notes"]] == ["midterm", "final"]
    assert api.post(f"/api/courses/{course.id}/notes/midterm/write").status_code == 503
    _use(Replies(REPLY))
    api.put(f"/api/courses/{course.id}/notes/midterm/range", json={"week_from": 20, "week_to": 22})
    r = api.post(f"/api/courses/{course.id}/notes/midterm/write")
    assert r.status_code == 422 and "자료가 없습니다" in r.json()["detail"]["message"]


def test_project_course_has_single_all_scope(api: TestClient, session: Session, user: User) -> None:
    proj = Course(user_id=user.id, source=Source.MANUAL, external_id=f"p-{uuid.uuid4().hex[:6]}", name="캡스톤",
                  kind=CourseKind.PROJECT, project_scope=ProjectScope.SCHOOL)
    session.add(proj)
    session.commit()
    _use(None)
    out = _get(api, proj)
    assert [n["scope"] for n in out["notes"]] == ["all"] and out["notes"][0]["week_from"] is None
    assert api.post(f"/api/courses/{proj.id}/notes/midterm/write").status_code == 404


def test_other_users_course_and_block_are_404(api: TestClient, session: Session, course: Course,
                                              materials: dict[str, File]) -> None:
    _use(Replies(REPLY))
    sec = _write(api, course)["sections"][0]
    other = User(email=f"o-{uuid.uuid4().hex[:6]}@example.com", display_name="다른 사람")
    session.add(other)
    session.flush()
    theirs = Course(user_id=other.id, source=Source.CANVAS, external_id="x", name="남의 과목")
    session.add(theirs)
    session.commit()
    assert api.get(f"/api/courses/{theirs.id}/notes").status_code == 404
    note = svc.get_or_create(session, other, theirs, "midterm")
    session.commit()
    their_sec = svc.NoteSection(note_id=note.id, position=0, title="남의 단원")
    session.add(their_sec)
    session.commit()
    assert api.post(f"/api/note-sections/{their_sec.id}/blocks", json={"text": "x"}).status_code == 404
    assert api.patch(f"/api/note-blocks/{uuid.uuid4()}", json={"text": "x"}).status_code == 404
    assert api.patch(f"/api/note-blocks/{sec['blocks'][0]['id']}", json={"text": "   "}).status_code == 422


def test_scripted_fake_writes_note_from_prompt_evidence(api: TestClient, course: Course,
                                                        materials: dict[str, File]) -> None:
    """내 PC 화면 시험(LLM_PROVIDER=fake)에서도 노트가 써지도록, 가짜 응답이 지시문의 근거 번호를 인용한다."""
    from app.integrations.llm.fake import ScriptedFakeLlmClient

    _use(ScriptedFakeLlmClient())  # type: ignore[arg-type]
    note = _write(api, course)
    assert note["status"] == "done" and note["sections"]
    blocks = [b for s in note["sections"] for b in s["blocks"]]
    assert blocks and all(b["sources"] and b["text"].startswith("(시험용 예시)") for b in blocks)
    if len(note["sections"]) > 1:
        assert note["sections"][1]["blocks"][0]["refs"][0]["section_id"] == note["sections"][0]["id"]


def test_same_note_refers_to_earlier_section_and_survives_rewrite(api: TestClient, session: Session, course: Course,
                                                                   materials: dict[str, File]) -> None:
    """12/5: 뒤 단원 문단이 앞 단원을 가리킨다. 자기 단원·없는 단원·뒤 단원 이름은 버린다. 남긴 문단의 참고는 새 단원으로 옮긴다."""
    reply = {"sections": [
        {"title": "파이프라인", "blocks": [{"text": "다섯 단계로 겹쳐 실행한다.", "sources": ["E1"], "see_also": [],
                                         "builds_on": ["클럭"]}]},
        {"title": "클럭", "blocks": [{"text": "가장 긴 단계가 클럭 주기를 정한다.", "sources": ["E3"], "see_also": [],
                                    "builds_on": ["파이 프라인", "클럭", "없는 단원"]}]},
    ]}
    llm = Replies(reply)
    _use(llm)
    note = _write(api, course)
    first, second = note["sections"]
    assert first["blocks"][0]["refs"] == []  # 뒤 단원은 가리키지 않는다
    assert second["blocks"][0]["refs"] == [{"section_id": first["id"], "title": "파이프라인", "week_from": 3, "week_to": 3,
                                            "scope": "midterm"}]
    assert "builds_on" in llm.calls[0]["prompt"]
    assert api.patch(f"/api/note-blocks/{second['blocks'][0]['id']}", json={"text": "내가 고친 클럭 문단"}).status_code == 200
    _use(Replies(reply))
    again = _write(api, course)
    new_first, new_second = again["sections"]
    assert new_first["id"] != first["id"]
    kept = next(b for b in new_second["blocks"] if b["text"] == "내가 고친 클럭 문단")
    assert [r["section_id"] for r in kept["refs"]] == [new_first["id"]]


def test_emphasis_badge_shown_for_notes_written_before(api: TestClient, session: Session, course: Course,
                                                       materials: dict[str, File]) -> None:
    """12/5 전에 쓴 노트(저장된 표시에 '필기에서 강조'가 없음)도 출처의 강조로 표시가 보인다."""
    _use(Replies(REPLY))
    _write(api, course)
    for b in session.scalars(sa.select(svc.NoteBlock)).all():
        b.badges = [x for x in b.badges or [] if x.get("kind") != "note_emphasis"]
    session.commit()
    b1 = _get(api, course)["notes"][0]["sections"][0]["blocks"][1]
    assert b1["badges"] == [{"kind": "note_emphasis", "weeks": [4]}, {"kind": "note_only", "weeks": [4]}]


def test_earlier_materials_from_past_term_other_course(api: TestClient, session: Session, user: User, course: Course,
                                                       materials: dict[str, File]) -> None:
    """12/5: 단원 글에 나오는 개념이 겹치는 앞선 학기 다른 과목 자료만, 단원 옆에 보일 목록으로."""
    past_term = Term(user_id=user.id, source=Source.CANVAS, external_id="t-past", name="2025년 2학기", year=2025,
                     season=Season.FALL, sort_key=20253)
    later_term = Term(user_id=user.id, source=Source.CANVAS, external_id="t-later", name="2027년 1학기", year=2027,
                      season=Season.SPRING, sort_key=20271)
    session.add_all([past_term, later_term])
    session.flush()
    past = Course(user_id=user.id, term_id=past_term.id, source=Source.CANVAS, external_id="cp", name="논리회로")
    later = Course(user_id=user.id, term_id=later_term.id, source=Source.CANVAS, external_id="cl", name="운영체제")
    session.add_all([past, later])
    session.commit()
    body = "파이프라인 명령어 단계 클럭 파이프라인 명령어 단계 클럭"
    old = _file(session, user, past, "논리회로 파이프라인.pdf", week=10, text=body, day=5)
    _file(session, user, later, "운영체제 파이프라인.pdf", week=2, text=body, day=6)
    reply = {"sections": [{"title": "파이프라인", "blocks": [
        {"text": "파이프라인은 명령어를 다섯 단계로 나눠 겹쳐 실행한다.", "sources": ["E1"], "see_also": [], "builds_on": []}]}]}
    _use(Replies(reply))
    note = _write(api, course)
    r = api.get(f"/api/courses/{course.id}/notes/midterm/earlier")
    assert r.status_code == 200, r.text
    got = r.json()
    sec_id = note["sections"][0]["id"]
    assert list(got) == [sec_id]
    [item] = got[sec_id]
    assert item["file_id"] == str(old.id) and item["course_name"] == "논리회로" and item["term_name"] == "2025년 2학기"
    assert item["shared"] and item["from_file_id"] == str(materials["lec"].id)
