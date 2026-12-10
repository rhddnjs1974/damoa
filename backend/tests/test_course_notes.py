"""과목 통합 노트(12/4 단권화, 12/5 자동 정리, docs/course-notes.md). 합성 데이터와 가짜 LLM만.

근거 문단 번호·열쇠·종류·쪽·녹음 시각, 인용 검사(없는 번호 버림, 근거 없음 표시, 근거 없는 단어장·수식 버림), 표시,
학기 노트 하나와 시험 범위, 12/4 중간·기말 노트 옮기기, 묶음 나눠 쓰기와 같은 이름 단원 합치기, 다시 정리에서 고친·붙여 넣은 문단 남기기,
자료 더하기(새 자료가 들어간 단원만 다시 쓰기, 새 단원, 고르기 실패 시 전체 다시 정리), 자동 정리 까닭(지난 학기 제외, 실패 뒤 쉼),
한 곳만 쓰기(자리 잡기), AI와 고치기와 반영, 노트 하루 횟수, 이어지는 단원, 지난 학기 비슷한 자료, AI 꺼짐, 남의 과목·문단 404.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.deps import get_storage_dir
from app.api.enrich import get_enrich_client
from app.config import settings
from app.domain.models import (
    AiUsageLog,
    Course,
    CourseKind,
    CourseNote,
    File,
    FileOrigin,
    FileText,
    LectureHighlight,
    MaterialKind,
    NoteBlock,
    NoteSection,
    ProjectScope,
    Season,
    Source,
    Term,
    User,
    utcnow,
)
from app.domain.services import course_notes as svc
from app.integrations.llm.fake import FakeLlmClient
from app.main import app as fastapi_app

FALL_START = datetime(2026, 9, 1, tzinfo=UTC)


class Replies(FakeLlmClient):
    """부를 때마다 다음 답을 돌려준다(마지막 답은 되풀이)."""

    def __init__(self, *replies: dict[str, Any] | str) -> None:
        texts = [r if isinstance(r, str) else json.dumps(r, ensure_ascii=False) for r in replies]
        super().__init__(reply=texts[0])
        self.replies = texts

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


def _term(session: Session, user: User, ext: str, name: str, year: int, season: Season, sort_key: int,
          start: datetime | None = None, end: datetime | None = None) -> Term:
    t = Term(user_id=user.id, source=Source.CANVAS, external_id=ext, name=name, year=year, season=season, sort_key=sort_key,
             start_at=start, end_at=end)
    session.add(t)
    session.flush()
    return t


@pytest.fixture
def course(session: Session, user: User) -> Course:
    # 이번 학기(오늘이 기간 안): 자동 정리 대상
    now = datetime.now(UTC)
    term = _term(session, user, "t-notes", "2026년 2학기", 2026, Season.FALL, 20263, now - timedelta(days=90),
                 now + timedelta(days=20))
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
    f.created_at = datetime(2026, 9, 1, 3, tzinfo=UTC) + timedelta(days=day)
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
    later = _file(session, user, course, "강의안 11주.pdf", week=11, text="캐시는 지역성을 쓴다. 적중률 = 적중 / 접근", day=20)
    session.commit()
    return {"lec": lec, "hand": hand, "rec": rec, "later": later}


# 근거: E1 강의안 3주, E2 필기 4주(강조), E3 녹음 출제 암시, E4 녹음 본문, E5 강의안 11주
REPLY = {"sections": [
    {"title": "파이프라인", "blocks": [
        {"text": "가장 긴 단계가 클럭 주기를 정한다.", "sources": ["E1", "E3"], "builds_on": []},
        {"text": "실제 속도 향상은 단계 수보다 작다.", "sources": ["E2"], "builds_on": []},
        {"text": "근거 없이 지어낸 문장.", "sources": ["E99"], "builds_on": []},
    ], "terms": [{"name": "파이프라인", "text": "명령어를 단계로 나눠 겹쳐 실행하는 방식.", "sources": ["E1"]},
                 {"name": "지어낸 용어", "text": "근거 없음", "sources": ["E77"]}],
     "formulas": []},
    {"title": "캐시", "blocks": [{"text": "캐시는 지역성을 쓴다.", "sources": ["E5"], "builds_on": ["파이프라인"]}],
     "terms": [], "formulas": [{"name": "적중률", "expr": "적중률 = 적중 / 접근", "text": "접근 가운데 적중 비율.",
                                "sources": ["E5"]}]},
]}


def _run(api: TestClient, course: Course, start: str = "write") -> dict[str, Any]:
    r = api.post(f"/api/courses/{course.id}/notes/{start}")
    assert r.status_code == 200, r.text
    note = r.json()
    for _ in range(30):
        if note["status"] != "writing":
            break
        r = api.post(f"/api/courses/{course.id}/notes/step")
        assert r.status_code == 200, r.text
        note = r.json()
    return note


def _get(api: TestClient, course: Course) -> dict[str, Any]:
    r = api.get(f"/api/courses/{course.id}/notes")
    assert r.status_code == 200, r.text
    return r.json()


def test_evidence_covers_whole_course_with_stable_keys(session: Session, user: User, course: Course,
                                                       materials: dict[str, File]) -> None:
    _file(session, user, course, "주차 모름.pdf", week=None, text="주차 없는 자료", day=21)
    ev, seen = svc.collect_evidence(session, user, course)
    by = {e.eid: e for e in ev}
    assert [e.eid for e in ev] == ["E1", "E2", "E3", "E4", "E5", "E6"]
    assert by["E1"].kind == "lecture" and by["E1"].week == 3 and by["E1"].key == f"{materials['lec'].id}:0"
    assert by["E2"].kind == "note" and by["E2"].page == 1 and by["E2"].emphasis
    assert by["E3"].kind == "recording" and by["E3"].time == "00:10" and by["E3"].key == f"{materials['rec'].id}:c0"
    assert by["E4"].kind == "lecture" and by["E4"].time == "00:10"
    # 12/5 학기 노트 하나: 11주 자료와 주차 없는 자료도 넣는다(주차 없는 자료는 뒤)
    assert by["E5"].week == 11 and by["E6"].week is None and len(seen) == 5


def test_write_checks_citations_badges_terms_and_formulas(api: TestClient, session: Session, course: Course,
                                                          materials: dict[str, File]) -> None:
    llm = Replies(REPLY)
    _use(llm)
    note = _run(api, course)
    assert note["status"] == "done" and note["written_at"] and note["stale"] == 0 and note["files"] == 4
    assert note["ranges"] == {"midterm": [1, 7], "final": [9, 16]} and note["auto"] is None
    pipe, cache = note["sections"]
    assert pipe["title"] == "파이프라인" and (pipe["week_from"], pipe["week_to"]) == (3, 4)
    b0, b1, b2 = pipe["blocks"]
    assert {s["kind"] for s in b0["sources"]} == {"lecture", "recording"}
    assert {"kind": "recording", "importance": "high"} in b0["badges"]
    assert b1["badges"] == [{"kind": "note_emphasis", "weeks": [4]}, {"kind": "note_only", "weeks": [4]}]
    assert b1["sources"][0]["page"] == 1 and b1["sources"][0]["key"] == f"{materials['hand'].id}:0"
    # 오른쪽 출처 칸 인용: 손글씨·강조 표시는 빼고 보인다
    assert b1["sources"][0]["quote"] == "속도 향상은 단계 수보다 작다"
    assert b2["sources"] == [] and b2["badges"] == [{"kind": "no_source"}]
    # 단어장·수식은 근거가 있는 것만, 출처를 붙여 단원에 둔다
    assert [t["name"] for t in pipe["terms"]] == ["파이프라인"] and pipe["terms"][0]["sources"][0]["week"] == 3
    assert cache["formulas"][0]["expr"] == "적중률 = 적중 / 접근" and cache["formulas"][0]["sources"][0]["week"] == 11
    assert cache["blocks"][0]["refs"] == [{"section_id": pipe["id"], "title": "파이프라인", "week_from": 3, "week_to": 4,
                                           "scope": "all"}]
    prompt = llm.calls[0]["prompt"]
    assert '"id": "E3"' in prompt and "녹음 출제 암시" in prompt and '"emphasis": "있음"' in prompt and "formulas" in prompt
    assert note["last_change"]["mode"] == "full"
    assert session.scalar(sa.select(sa.func.count()).select_from(AiUsageLog).where(AiUsageLog.feature == "note.write")) == 1


def test_ranges_are_a_view_filter_and_validated(api: TestClient, course: Course, materials: dict[str, File]) -> None:
    _use(None)
    r = api.put(f"/api/courses/{course.id}/notes/ranges", json={"midterm": [1, 8], "final": [10, 15]})
    assert r.status_code == 200 and r.json()["ranges"] == {"midterm": [1, 8], "final": [10, 15]}
    assert api.put(f"/api/courses/{course.id}/notes/ranges", json={"midterm": [5, 2]}).status_code == 422
    r = api.put(f"/api/courses/{course.id}/notes/ranges", json={"midterm": [1, 7], "final": None})
    assert r.json()["ranges"] == {"midterm": [1, 7]}


def test_groups_split_and_same_title_merges(api: TestClient, session: Session, course: Course,
                                            materials: dict[str, File], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(svc, "CALL_CHARS", 40)
    first = {"sections": [{"title": "파이프라인", "blocks": [{"text": "앞 묶음 문단", "sources": ["E1"], "builds_on": []}],
                           "terms": [], "formulas": []}]}
    second = {"sections": [{"title": "파이 프라인", "blocks": [{"text": "뒤 묶음 문단", "sources": ["E2", "E1"], "builds_on": []}],
                            "terms": [], "formulas": []}]}
    llm = Replies(first, second)
    _use(llm)
    note = _run(api, course)
    assert note["steps_total"] >= 2 and len(llm.calls) == note["steps_total"]
    titles = [s["title"] for s in note["sections"]]
    assert titles.count("파이프라인") == 1
    texts = [b["text"] for b in note["sections"][0]["blocks"]]
    assert texts[:2] == ["앞 묶음 문단", "뒤 묶음 문단"]
    assert [s["kind"] for s in note["sections"][0]["blocks"][1]["sources"]] == ["note"]  # 묶음 밖 번호(E1)는 버린다
    assert "이미 있는 단원 이름" in llm.calls[1]["prompt"]


def test_full_rewrite_keeps_edited_and_pasted_blocks(api: TestClient, session: Session, course: Course,
                                                     materials: dict[str, File]) -> None:
    _use(Replies(REPLY))
    sec = _run(api, course)["sections"][0]
    r = api.patch(f"/api/note-blocks/{sec['blocks'][1]['id']}", json={"text": "내가 고친 문단"})
    assert r.status_code == 200 and r.json()["edited"] is True and r.json()["edit_via"] == "hand"
    r = api.post(f"/api/note-sections/{sec['id']}/blocks", json={"text": "바깥 AI가 준 예시", "origin": "pasted"})
    assert r.status_code == 200 and r.json()["sources"][0]["kind"] == "external_ai"
    renamed = {"sections": [{"title": "클럭 주기", "blocks": [{"text": "새로 쓴 문단", "sources": ["E3"], "builds_on": []}],
                             "terms": [], "formulas": []}]}
    _use(Replies(renamed))
    note = _run(api, course)
    by_title = {s["title"]: s for s in note["sections"]}
    assert [b["text"] for b in by_title["클럭 주기"]["blocks"]] == ["새로 쓴 문단"]
    kept = by_title["파이프라인"]["blocks"]
    assert [b["text"] for b in kept] == ["내가 고친 문단", "바깥 AI가 준 예시"]


def test_adding_material_rewrites_only_the_section_it_goes_into(api: TestClient, session: Session, user: User,
                                                                course: Course, materials: dict[str, File]) -> None:
    """12/5: 새 자료가 들어온 단원만 기존 근거와 새 근거로 다시 쓴다. 다른 단원과 고친 문단은 그대로."""
    _use(Replies(REPLY))
    first = _run(api, course)
    pipe, cache = first["sections"]
    edited = api.patch(f"/api/note-blocks/{pipe['blocks'][1]['id']}", json={"text": "내가 고친 속도 문단"}).json()
    _file(session, user, course, "5주 필기.pdf", week=5, text="분기 예측이 틀리면 파이프라인을 비운다.", day=22)
    got = _get(api, course)["note"]
    assert got["stale"] == 1 and got["auto"] == "add"
    route = {"assign": [{"id": "E5", "section": "S1", "new_title": ""}]}
    rewrite = {"sections": [{"title": "파이프라인", "blocks": [
        {"text": "파이프라인은 다섯 단계로 겹쳐 실행한다.", "sources": ["E1"], "builds_on": []},
        {"text": "분기 예측이 틀리면 비운다.", "sources": ["E5"], "builds_on": ["캐시"]}],
        "terms": [{"name": "분기 예측", "text": "분기 결과를 미리 짐작하는 것.", "sources": ["E5"]}], "formulas": []}]}
    llm = Replies(route, rewrite)
    _use(llm)
    note = _run(api, course, "auto")
    assert note["status"] == "done" and note["stale"] == 0 and note["auto"] is None and len(llm.calls) == 2
    # 고르기에는 새 근거만, 다시 쓰기에는 그 단원의 기존 근거(E1, E2, E3)와 새 근거(E5, 주차 순이라 11주 앞)
    assert '"id": "S1"' in llm.calls[0]["prompt"] and '"id": "E5"' in llm.calls[0]["prompt"]
    assert '"id": "E1"' not in llm.calls[0]["prompt"].split("새 근거 문단")[1]
    w = llm.calls[1]["prompt"]
    assert all(f'"id": "{e}"' in w for e in ("E1", "E2", "E3", "E5")) and '"id": "E6"' not in w
    new_pipe, new_cache = note["sections"]
    assert new_pipe["id"] == pipe["id"] and new_cache == cache  # 캐시 단원은 그대로
    texts = [b["text"] for b in new_pipe["blocks"]]
    assert texts == ["파이프라인은 다섯 단계로 겹쳐 실행한다.", "분기 예측이 틀리면 비운다.", "내가 고친 속도 문단"]
    assert new_pipe["blocks"][2]["id"] == edited["id"]
    assert new_pipe["blocks"][1]["refs"][0]["section_id"] == cache["id"]
    assert (new_pipe["week_from"], new_pipe["week_to"]) == (3, 5) and new_pipe["terms"][0]["name"] == "분기 예측"
    assert note["last_change"]["mode"] == "add" and note["last_change"]["files"] == ["5주 필기.pdf"]
    assert note["last_change"]["sections"] == ["파이프라인"]
    assert session.scalar(sa.select(sa.func.count()).select_from(AiUsageLog).where(AiUsageLog.feature == "note.add")) == 2


def test_adding_material_on_new_topic_makes_new_section_in_week_order(api: TestClient, session: Session, user: User,
                                                                     course: Course, materials: dict[str, File]) -> None:
    _use(Replies(REPLY))
    _run(api, course)
    _file(session, user, course, "7주 강의안.pdf", week=7, text="가상 메모리는 페이지 표로 주소를 바꾼다.", day=23)
    route = {"assign": [{"id": "E5", "section": "", "new_title": "가상 메모리"}]}
    rewrite = {"sections": [{"title": "가상 메모리", "blocks": [{"text": "페이지 표로 주소를 바꾼다.", "sources": ["E5"],
                                                               "builds_on": []}], "terms": [], "formulas": []}]}
    _use(Replies(route, rewrite))
    note = _run(api, course, "auto")
    assert [s["title"] for s in note["sections"]] == ["파이프라인", "가상 메모리", "캐시"]  # 7주는 3~4주와 11주 사이
    assert note["sections"][1]["week_from"] == 7


def test_unreadable_route_falls_back_to_full_rewrite(api: TestClient, session: Session, user: User, course: Course,
                                                     materials: dict[str, File]) -> None:
    _use(Replies(REPLY))
    _run(api, course)
    _file(session, user, course, "6주.pdf", week=6, text="새 내용", day=24)
    llm = Replies("읽을 수 없는 답", REPLY)
    _use(llm)
    note = _run(api, course, "auto")
    assert note["status"] == "done" and note["stale"] == 0 and note["last_change"]["mode"] == "full"
    assert len(llm.calls) == 2


def test_auto_reason_first_past_term_and_failure_pause(api: TestClient, session: Session, user: User, course: Course,
                                                       materials: dict[str, File]) -> None:
    _use(Replies(REPLY))
    assert _get(api, course)["note"]["auto"] == "first"
    r = api.get("/api/notes/pending")
    assert r.status_code == 200 and [(x["course_id"], x["reason"]) for x in r.json()] == [(str(course.id), "first")]
    # 지난 학기 과목은 자동으로 쓰지 않는다
    old_term = _term(session, user, "t-old", "2025년 2학기", 2025, Season.FALL, 20253,
                     datetime(2025, 9, 1, tzinfo=UTC), datetime(2025, 12, 20, tzinfo=UTC))
    old = Course(user_id=user.id, term_id=old_term.id, source=Source.CANVAS, external_id="old", name="논리회로")
    session.add(old)
    session.commit()
    _file(session, user, old, "옛 강의안.pdf", week=2, text="옛 내용", day=1)
    out = _get(api, old)["note"]
    assert out["auto"] is None and out["past"] is True
    assert api.post(f"/api/courses/{old.id}/notes/auto").json()["status"] == "empty"
    assert [x["course_id"] for x in api.get("/api/notes/pending").json()] == [str(course.id)]
    # 지난 학기 과목도 사용자가 '새 자료 더하기'를 누르면(force) 쓴다
    r = api.post(f"/api/courses/{old.id}/notes/auto?force=true")
    assert r.status_code == 200 and r.json()["status"] == "writing"
    for _ in range(10):
        if (n := api.post(f"/api/courses/{old.id}/notes/step").json())["status"] != "writing":
            break
    assert n["status"] == "done" and n["files"] == 1
    # 실패한 뒤 30분은 자동으로 다시 시도하지 않는다
    _use(Replies(REPLY))
    _run(api, course, "auto")
    _file(session, user, course, "8주.pdf", week=8, text="새 내용", day=25)
    note = session.scalar(sa.select(CourseNote).where(CourseNote.course_id == course.id))
    assert note is not None
    note.status = "failed"
    note.error = "AI 호출에 실패했습니다"
    session.commit()
    assert _get(api, course)["note"]["auto"] is None


def test_project_course_note_has_no_ranges(api: TestClient, session: Session, user: User) -> None:
    proj = Course(user_id=user.id, source=Source.MANUAL, external_id=f"p-{uuid.uuid4().hex[:6]}", name="캡스톤",
                  kind=CourseKind.PROJECT, project_scope=ProjectScope.SCHOOL)
    session.add(proj)
    session.commit()
    _use(None)
    note = _get(api, proj)["note"]
    assert note["ranges"] is None and note["past"] is False
    assert api.put(f"/api/courses/{proj.id}/notes/ranges", json={"midterm": [1, 2]}).status_code == 400


def test_old_midterm_and_final_notes_move_into_one(api: TestClient, session: Session, user: User, course: Course,
                                                   materials: dict[str, File]) -> None:
    """12/4에 만든 중간·기말 노트는 처음 열 때 학기 노트 하나로 옮긴다(범위, 단원, 고친 문단, 읽은 파일)."""
    at = utcnow() - timedelta(hours=3)
    mid = CourseNote(user_id=user.id, course_id=course.id, scope="midterm", week_from=1, week_to=8, status="done",
                     written_at=at, source_files=[[str(materials["lec"].id), 30]])
    fin = CourseNote(user_id=user.id, course_id=course.id, scope="final", week_from=10, week_to=16, status="done",
                     written_at=at)
    session.add_all([mid, fin])
    session.flush()
    s1 = NoteSection(note_id=mid.id, position=0, title="파이프라인", week_from=3, week_to=4)
    s2 = NoteSection(note_id=fin.id, position=0, title="캐시", week_from=11, week_to=11)
    session.add_all([s1, s2])
    session.flush()
    session.add(NoteBlock(section_id=s1.id, position=0, text="중간 문단", origin="ai", edited=True, sources=[], badges=[], refs=[]))
    session.add(NoteBlock(section_id=s2.id, position=0, text="기말 문단", origin="ai", edited=False, sources=[], badges=[],
                          refs=[{"section_id": str(s1.id), "title": "파이프라인", "week_from": 3, "week_to": 4,
                                 "scope": "midterm"}]))
    session.commit()
    _use(None)
    note = _get(api, course)["note"]
    assert note["ranges"] == {"midterm": [1, 8], "final": [10, 16]} and note["status"] == "done"
    assert [s["title"] for s in note["sections"]] == ["파이프라인", "캐시"]
    assert note["sections"][1]["blocks"][0]["refs"][0]["scope"] == "all"
    assert session.scalar(sa.select(sa.func.count()).select_from(CourseNote).where(CourseNote.course_id == course.id)) == 1


def test_step_does_nothing_while_another_request_writes(api: TestClient, session: Session, course: Course,
                                                        materials: dict[str, File]) -> None:
    llm = Replies(REPLY)
    _use(llm)
    r = api.post(f"/api/courses/{course.id}/notes/write")
    assert r.json()["status"] == "writing"
    note = session.scalar(sa.select(CourseNote).where(CourseNote.course_id == course.id))
    assert note is not None
    note.busy_until = utcnow() + timedelta(seconds=100)
    session.commit()
    r = api.post(f"/api/courses/{course.id}/notes/step")
    assert r.status_code == 200 and r.json()["status"] == "writing" and r.json()["busy"] is True and llm.calls == []
    note.busy_until = utcnow() - timedelta(seconds=1)  # 자리가 풀리면(멈춘 요청) 이어 쓴다
    session.commit()
    assert _get(api, course)["note"]["auto"] == "resume"
    assert api.post(f"/api/courses/{course.id}/notes/step").json()["status"] == "done"


def test_chat_on_selection_and_apply(api: TestClient, session: Session, course: Course, materials: dict[str, File]) -> None:
    """12/5 드래그 대화: 고른 부분과 그 문단의 근거만 넘긴다. 반영한 글만 문단에 남고, 고친 방법은 chat."""
    _use(Replies(REPLY))
    block = _run(api, course)["sections"][0]["blocks"][0]
    llm = Replies({"reply": "예시를 넣었습니다.", "proposal": "가장 긴 단계가 클럭 주기를 정한다. 예: 5단계 중 3ns가 가장 길면 3ns."})
    _use(llm)
    r = api.post(f"/api/note-blocks/{block['id']}/chat",
                 json={"selection": "클럭 주기", "message": "예시 하나 넣어 줘", "history": [{"role": "user", "text": "앞 질문"},
                                                                                     {"role": "ai", "text": "앞 답"}]})
    assert r.status_code == 200, r.text
    assert r.json()["proposal"].startswith("가장 긴 단계가") and r.json()["reply"] == "예시를 넣었습니다."
    prompt = llm.calls[0]["prompt"]
    assert "클럭 주기" in prompt and '"kind": "녹음 출제 암시"' in prompt and "캐시는 지역성" not in prompt
    assert "학생: 앞 질문" in prompt and "도구: 앞 답" in prompt
    assert session.scalar(sa.select(sa.func.count()).select_from(AiUsageLog).where(AiUsageLog.feature == "note.chat")) == 1
    r = api.patch(f"/api/note-blocks/{block['id']}", json={"text": r.json()["proposal"], "via": "chat"})
    assert r.status_code == 200 and r.json()["edited"] is True and r.json()["edit_via"] == "chat"
    assert api.post(f"/api/note-blocks/{block['id']}/chat", json={"message": ""}).status_code == 422


def test_notes_daily_limit_is_separate_from_file_processing(api: TestClient, session: Session, user: User, course: Course,
                                                            materials: dict[str, File],
                                                            monkeypatch: pytest.MonkeyPatch) -> None:
    # 파일 처리(enrich.*)를 하루치 다 써도 노트는 쓴다
    for _ in range(settings.ENRICH_DAILY):
        session.add(AiUsageLog(user_id=user.id, feature="enrich.handwriting", provider="fake", model="m", input_tokens=1,
                               output_tokens=1, cost_usd=0, success=True))
    session.commit()
    _use(Replies(REPLY))
    assert _run(api, course)["status"] == "done"
    monkeypatch.setattr(settings, "NOTES_DAILY", 1)
    r = api.post(f"/api/courses/{course.id}/notes/write")
    assert r.status_code == 200
    r = api.post(f"/api/courses/{course.id}/notes/step")
    assert r.status_code == 429 and "요약본 정리" in r.json()["detail"]["message"]
    assert _get(api, course)["note"]["status"] == "failed"


def test_ai_off(api: TestClient, course: Course, materials: dict[str, File]) -> None:
    _use(None)
    out = _get(api, course)
    assert out["can_write"] is False and out["note"]["status"] == "empty"
    assert api.post(f"/api/courses/{course.id}/notes/write").status_code == 503
    assert api.post(f"/api/courses/{course.id}/notes/auto?force=true").status_code == 503
    assert api.get("/api/notes/pending").json() == []


def test_other_users_course_and_block_are_404(api: TestClient, session: Session, course: Course,
                                              materials: dict[str, File]) -> None:
    _use(Replies(REPLY))
    sec = _run(api, course)["sections"][0]
    other = User(email=f"o-{uuid.uuid4().hex[:6]}@example.com", display_name="다른 사람")
    session.add(other)
    session.flush()
    theirs = Course(user_id=other.id, source=Source.CANVAS, external_id="x", name="남의 과목")
    session.add(theirs)
    session.commit()
    assert api.get(f"/api/courses/{theirs.id}/notes").status_code == 404
    note = svc.get_or_create(session, other, theirs)
    session.commit()
    their_sec = NoteSection(note_id=note.id, position=0, title="남의 단원")
    session.add(their_sec)
    session.flush()
    their_block = NoteBlock(section_id=their_sec.id, position=0, text="남의 문단", origin="ai", edited=False, sources=[],
                            badges=[], refs=[])
    session.add(their_block)
    session.commit()
    assert api.post(f"/api/note-sections/{their_sec.id}/blocks", json={"text": "x"}).status_code == 404
    assert api.patch(f"/api/note-blocks/{their_block.id}", json={"text": "x"}).status_code == 404
    assert api.post(f"/api/note-blocks/{their_block.id}/chat", json={"message": "x"}).status_code == 404
    assert api.patch(f"/api/note-blocks/{sec['blocks'][0]['id']}", json={"text": "   "}).status_code == 422


def test_scripted_fake_writes_and_adds(api: TestClient, session: Session, user: User, course: Course,
                                       materials: dict[str, File]) -> None:
    """내 PC 화면 시험(LLM_PROVIDER=fake)에서도 노트가 써지고 자료 더하기·AI와 고치기가 돈다."""
    from app.integrations.llm.fake import ScriptedFakeLlmClient

    _use(ScriptedFakeLlmClient())  # type: ignore[arg-type]
    note = _run(api, course, "auto")
    assert note["status"] == "done" and note["sections"]
    blocks = [b for s in note["sections"] for b in s["blocks"]]
    assert blocks and all(b["sources"] and b["text"].startswith("(시험용 예시)") for b in blocks)
    assert all(s["terms"] for s in note["sections"])
    assert any(f["expr"] for s in note["sections"] for f in s["formulas"])  # 11주 근거에 '='가 있다
    first = note["sections"][0]
    _file(session, user, course, "2주 필기.pdf", week=2, text="새로 더한 필기", day=26)
    again = _run(api, course, "auto")
    sec = next(s for s in again["sections"] if s["id"] == first["id"])
    assert any("새로 더한 필기" in b["text"] for b in sec["blocks"])
    r = api.post(f"/api/note-blocks/{sec['blocks'][0]['id']}/chat", json={"message": "쉽게"})
    assert r.status_code == 200 and r.json()["proposal"]


def test_emphasis_badge_shown_for_notes_written_before(api: TestClient, session: Session, course: Course,
                                                       materials: dict[str, File]) -> None:
    _use(Replies(REPLY))
    _run(api, course)
    for b in session.scalars(sa.select(NoteBlock)).all():
        b.badges = [x for x in b.badges or [] if x.get("kind") != "note_emphasis"]
    session.commit()
    b1 = _get(api, course)["note"]["sections"][0]["blocks"][1]
    assert b1["badges"] == [{"kind": "note_emphasis", "weeks": [4]}, {"kind": "note_only", "weeks": [4]}]


def test_earlier_materials_from_past_term_other_course(api: TestClient, session: Session, user: User, course: Course,
                                                       materials: dict[str, File]) -> None:
    past_term = _term(session, user, "t-past", "2025년 2학기", 2025, Season.FALL, 20253)
    later_term = _term(session, user, "t-later", "2027년 1학기", 2027, Season.SPRING, 20271)
    past = Course(user_id=user.id, term_id=past_term.id, source=Source.CANVAS, external_id="cp", name="논리회로")
    later = Course(user_id=user.id, term_id=later_term.id, source=Source.CANVAS, external_id="cl", name="운영체제")
    session.add_all([past, later])
    session.commit()
    body = "파이프라인 명령어 단계 클럭 파이프라인 명령어 단계 클럭"
    old = _file(session, user, past, "논리회로 파이프라인.pdf", week=10, text=body, day=5)
    _file(session, user, later, "운영체제 파이프라인.pdf", week=2, text=body, day=6)
    reply = {"sections": [{"title": "파이프라인", "blocks": [
        {"text": "파이프라인은 명령어를 다섯 단계로 나눠 겹쳐 실행한다.", "sources": ["E1"], "builds_on": []}],
        "terms": [], "formulas": []}]}
    _use(Replies(reply))
    note = _run(api, course)
    r = api.get(f"/api/courses/{course.id}/notes/earlier")
    assert r.status_code == 200, r.text
    got = r.json()
    sec_id = note["sections"][0]["id"]
    assert list(got) == [sec_id]
    [item] = got[sec_id]
    assert item["file_id"] == str(old.id) and item["course_name"] == "논리회로" and item["term_name"] == "2025년 2학기"


def test_assignments_are_not_note_evidence(api: TestClient, session: Session, user: User, course: Course,
                                           materials: dict[str, File]) -> None:
    """12/6 박해용·최재원: 과제물은 노트 근거에서 뺀다(파일 종류가 과제면 읽지 않고 새 자료로도 세지 않는다)."""
    hw = _file(session, user, course, "과제2 보고서.pdf", week=4, text="채점 기준: 보고서는 다섯 쪽 안", day=4)
    hw.material_kind = MaterialKind.ASSIGNMENT
    session.commit()
    ev, seen = svc.collect_evidence(session, user, course)
    assert all(e.file_id != str(hw.id) for e in ev) and str(hw.id) not in {f for f, _ in seen}
    _use(Replies(REPLY))
    note = _run(api, course)
    assert note["files"] == 4 and note["stale"] == 0
    assert "채점 기준" not in json.dumps(note, ensure_ascii=False)


def test_deleted_file_is_taken_out_of_the_note(api: TestClient, session: Session, user: User, course: Course,
                                               materials: dict[str, File]) -> None:
    """12/6 박해용 '자료에서 지웠는데 노트에 남음': 지운 파일을 인용한 단원만 남은 근거로 다시 쓴다(고르기 AI는 부르지 않음).
    근거가 모두 지워진 단원은 AI 문단을 지우고, 고친 문단이 없으면 단원도 지운다."""
    _use(Replies(REPLY))
    first = _run(api, course)
    pipe, cache = first["sections"]
    session.delete(session.get(File, materials["hand"].id))
    session.delete(session.get(File, materials["later"].id))
    session.commit()
    got = _get(api, course)["note"]
    assert got["stale"] == 2 and got["auto"] == "add"
    rewrite = {"sections": [{"title": "파이프라인", "blocks": [
        {"text": "가장 긴 단계가 클럭 주기를 정한다.", "sources": ["E1", "E2"], "builds_on": []}], "terms": [], "formulas": []}]}
    llm = Replies(rewrite)
    _use(llm)
    note = _run(api, course, "auto")
    assert note["status"] == "done" and note["stale"] == 0 and len(llm.calls) == 1  # 다시 쓰기 한 번(고르기 없음)
    assert "필기.jpg" not in llm.calls[0]["prompt"] and "단계 수보다 작다" not in llm.calls[0]["prompt"]
    assert [s["title"] for s in note["sections"]] == ["파이프라인"]  # 캐시 단원은 근거가 모두 지워져 사라짐
    assert [b["text"] for b in note["sections"][0]["blocks"]] == ["가장 긴 단계가 클럭 주기를 정한다."]
    assert note["last_change"]["gone_count"] == 2 and note["last_change"]["files"] == []
    assert set(note["last_change"]["sections"]) == {"파이프라인", "캐시"}
    assert cache["id"] not in {s["id"] for s in note["sections"]}


def test_ai_paragraphs_are_capped_per_section(api: TestClient, course: Course, materials: dict[str, File]) -> None:
    """12/6 '너무 길다': 단원 하나에 AI 문단은 MAX_AI_BLOCKS개까지, 단어장은 MAX_ITEMS개까지."""
    many = {"sections": [{"title": "파이프라인", "blocks": [
        {"text": f"문단 {i}", "sources": ["E1"], "builds_on": []} for i in range(8)],
        "terms": [{"name": f"용어{i}", "text": "뜻", "sources": ["E1"]} for i in range(6)], "formulas": []}]}
    _use(Replies(many))
    note = _run(api, course)
    sec = note["sections"][0]
    assert len(sec["blocks"]) == svc.MAX_AI_BLOCKS and len(sec["terms"]) == svc.MAX_ITEMS
    assert "많아도 4개" in svc._prompt("x", [], [])
