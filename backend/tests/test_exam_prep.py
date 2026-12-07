"""과목 화면 '시험 대비'(12/4 김민성 시안, 12/7 최재원 '이대로 만들어', docs/course-exam-prep.md). 합성 데이터만.

시험 목록(통합 노트 중간·기말 범위 옮기기, 고치면 노트 범위도 고침, 더하기·지우기, 범위 검사), eClass·달력에서 찾은 시험,
오른쪽 열 칸(만들기·고치기·지우기, Quizlet·Anki·CSV 붙여 넣기 읽기), 이전 과목과 연결(다른 과목만, 뒤 학기 제외, 과목마다 하나),
내 요약 키워드, 자료 종류 '내 요약', 남의 과목·시험·칸 404.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.domain.models import (
    CalendarEvent,
    CalendarKind,
    Course,
    CourseCard,
    CourseExam,
    CourseNote,
    File,
    FileOrigin,
    FileText,
    NoteSection,
    Season,
    Source,
    Term,
    User,
)
from app.domain.services.exam_prep import parse_pairs

_n = iter(range(1, 10_000))


def _term(session: Session, user: User, name: str, sort_key: int, start: datetime, end: datetime) -> Term:
    t = Term(user_id=user.id, source=Source.CANVAS, external_id=f"t{next(_n)}", name=name, year=start.year,
             season=Season.FALL if start.month >= 8 else Season.SPRING, sort_key=sort_key, start_at=start, end_at=end)
    session.add(t)
    session.flush()
    return t


def _course(session: Session, user: User, term: Term, name: str) -> Course:
    c = Course(user_id=user.id, term_id=term.id, source=Source.CANVAS, external_id=f"c{next(_n)}", name=name,
               course_code=name, lms_state="available")
    session.add(c)
    session.commit()
    return c


@pytest.fixture
def now_term(session: Session, user: User) -> Term:
    now = datetime.now(UTC)
    return _term(session, user, "2026년 2학기", 20263, now - timedelta(days=90), now + timedelta(days=20))


@pytest.fixture
def course(session: Session, user: User, now_term: Term) -> Course:
    return _course(session, user, now_term, "3차원 기계지능")


def _file(session: Session, user: User, course: Course, name: str, text: str, **kw: object) -> File:
    f = File(user_id=user.id, origin=FileOrigin.USER_UPLOAD, filename=name, course_id=course.id, term_id=course.term_id,
             storage_key=f"k/{next(_n)}", size_bytes=10, **kw)
    session.add(f)
    session.flush()
    session.add(FileText(file_id=f.id, method="pdf", text=text, char_count=len(text), truncated=False))
    session.commit()
    return f


# --- 시험 목록 ----------------------------------------------------------------------------------------------------------

def test_exams_come_from_note_ranges_and_edits_flow_back(client: TestClient, session: Session, course: Course) -> None:
    r = client.get(f"/api/courses/{course.id}/exams")
    assert r.status_code == 200
    body = r.json()
    assert body["has_weeks"] is True
    assert [(e["kind"], e["name"], e["week_from"], e["week_to"]) for e in body["exams"]] == [
        ("midterm", "중간고사", 1, 7), ("final", "기말고사", 9, 16)]
    assert body["exams"][0]["range_start"] is not None  # 학기 기간을 알면 범위 날짜가 붙는다
    # 두 번 열어도 다시 만들지 않는다
    assert len(client.get(f"/api/courses/{course.id}/exams").json()["exams"]) == 2

    final = body["exams"][1]
    r = client.patch(f"/api/exams/{final['id']}", json={"week_from": 13, "week_to": 15, "exam_date": "2026-12-16"})
    assert r.status_code == 200
    got = next(e for e in r.json()["exams"] if e["kind"] == "final")
    assert (got["week_from"], got["week_to"], got["exam_date"]) == (13, 15, "2026-12-16")
    assert got["exam_week"] is not None
    note = session.scalar(sa.select(CourseNote).where(CourseNote.course_id == course.id))
    session.refresh(note)
    assert note.ranges == {"midterm": [1, 7], "final": [13, 15]}  # 통합 노트도 같은 범위를 쓴다
    assert client.get(f"/api/courses/{course.id}/notes").json()["note"]["ranges"]["final"] == [13, 15]

    # 날짜 지우기
    r = client.patch(f"/api/exams/{final['id']}", json={"exam_date": None})
    assert next(e for e in r.json()["exams"] if e["kind"] == "final")["exam_date"] is None


def test_add_and_delete_exams(client: TestClient, session: Session, course: Course) -> None:
    exams = client.get(f"/api/courses/{course.id}/exams").json()["exams"]
    r = client.post(f"/api/courses/{course.id}/exams", json={"name": "  퀴즈   2 ", "kind": "other", "week_from": 10,
                                                             "week_to": 11})
    assert r.status_code == 201
    names = [e["name"] for e in r.json()["exams"]]
    assert names == ["중간고사", "기말고사", "퀴즈 2"]
    # 범위 검사
    bad = client.post(f"/api/courses/{course.id}/exams", json={"name": "x", "kind": "other", "week_from": 5, "week_to": 3})
    assert bad.status_code == 422
    assert "시작이 끝보다" in bad.json()["detail"]["message"]
    # 중간고사를 지우면 노트 범위에서도 빠진다
    mid = exams[0]
    r = client.delete(f"/api/exams/{mid['id']}")
    assert r.status_code == 200
    assert [e["name"] for e in r.json()["exams"]] == ["기말고사", "퀴즈 2"]
    note = session.scalar(sa.select(CourseNote).where(CourseNote.course_id == course.id))
    session.refresh(note)
    assert note.ranges == {"final": [9, 16]}


def test_user_made_course_has_no_exams(client: TestClient, session: Session, user: User) -> None:
    from app.domain.models import CourseKind, ProjectScope

    c = Course(user_id=user.id, source=Source.MANUAL, external_id=None, name="캡스톤 프로젝트", course_code="p",
               kind=CourseKind.PROJECT, project_scope=ProjectScope.SCHOOL)
    session.add(c)
    session.commit()
    body = client.get(f"/api/courses/{c.id}/exams").json()
    assert body == {"has_weeks": False, "exams": [], "hints": []}
    r = client.post(f"/api/courses/{c.id}/exams", json={"name": "발표", "kind": "other", "week_from": 1, "week_to": 2})
    assert r.status_code == 400


def test_exam_hints_from_calendar_and_notices(client: TestClient, session: Session, user: User, course: Course) -> None:
    exam_at = datetime(2026, 12, 16, 1, tzinfo=UTC)  # 한국 12/16 10시
    session.add_all([
        CalendarEvent(user_id=user.id, kind=CalendarKind.LMS_ANNOUNCEMENT, title="[Final Exam] Scope and Format (30%)",
                      start_at=datetime(2026, 12, 1, tzinfo=UTC), course_id=course.id, source=Source.CANVAS,
                      external_id="announcement:1"),
        CalendarEvent(user_id=user.id, kind=CalendarKind.LMS_EVENT, title="기말고사(대면)", start_at=exam_at,
                      course_id=course.id, source=Source.CANVAS, external_id="event:1"),
        CalendarEvent(user_id=user.id, kind=CalendarKind.LMS_ANNOUNCEMENT, title="Final project 안내",
                      start_at=datetime(2026, 12, 2, tzinfo=UTC), course_id=course.id, source=Source.CANVAS,
                      external_id="announcement:2"),
    ])
    session.commit()
    hints = client.get(f"/api/courses/{course.id}/exams").json()["hints"]
    assert [(h["kind"], h["source"], h["exam_date"]) for h in hints] == [
        ("final", "eclass_event", "2026-12-16"), ("final", "eclass_notice", None)]
    assert hints[1]["title"] == "[Final Exam] Scope and Format (30%)"
    assert hints[0]["week"] is not None


# --- 칸 ----------------------------------------------------------------------------------------------------------------

def test_cards_create_edit_delete(client: TestClient, session: Session, course: Course) -> None:
    r = client.post(f"/api/courses/{course.id}/cards", json={
        "kind": "formula", "title": "수식 모음", "items": [{"front": "T", "back": "[R t; 0 1]"}, {"front": "", "back": ""}]})
    assert r.status_code == 201
    card = r.json()
    assert card["items"] == [{"front": "T", "back": "[R t; 0 1]"}]  # 빈 항목은 뺀다
    r = client.patch(f"/api/cards/{card['id']}", json={"title": "로봇 수식", "items": [{"front": "Δθ", "back": "J⁺ Δx"}]})
    assert r.json()["title"] == "로봇 수식"
    assert r.json()["items"] == [{"front": "Δθ", "back": "J⁺ Δx"}]
    client.post(f"/api/courses/{course.id}/cards", json={"kind": "link", "title": "링크·영상",
                                                         "body": "https://example.com/lecture"})
    assert [c["title"] for c in client.get(f"/api/courses/{course.id}/cards").json()] == ["로봇 수식", "링크·영상"]
    assert client.delete(f"/api/cards/{card['id']}").status_code == 204
    assert len(client.get(f"/api/courses/{course.id}/cards").json()) == 1
    bad = client.post(f"/api/courses/{course.id}/cards", json={"kind": "nope", "title": "x"})
    assert bad.status_code == 422


def test_import_quizlet_text(client: TestClient, course: Course) -> None:
    text = "NeRF\t색·밀도를 내는 신경망\n회전 행렬\t3×3 직교행렬, det = 1\n\n"
    r = client.post(f"/api/courses/{course.id}/cards/import",
                    json={"kind": "vocab", "title": "Quizlet 단어장", "text": text, "source": "quizlet"})
    assert r.status_code == 201
    assert r.json()["source"] == "quizlet"
    assert r.json()["items"] == [{"front": "NeRF", "back": "색·밀도를 내는 신경망"},
                                 {"front": "회전 행렬", "back": "3×3 직교행렬, det = 1"}]
    empty = client.post(f"/api/courses/{course.id}/cards/import",
                        json={"kind": "vocab", "title": "빈 것", "text": "#separator:tab\n\n", "source": "anki"})
    assert empty.status_code == 422


def test_parse_pairs_formats() -> None:
    anki = "#separator:tab\n#html:true\n쿼터니언\t4개 수로 회전<br>짐벌 락 없음\n"
    assert parse_pairs(anki) == [{"front": "쿼터니언", "back": "4개 수로 회전\n짐벌 락 없음"}]
    csv_text = "﻿낱말,뜻\n\"벨만 방정식\",\"지금 가치 = 보상 + 다음 가치\"\n동차 변환,회전+이동\n"
    assert parse_pairs(csv_text) == [{"front": "벨만 방정식", "back": "지금 가치 = 보상 + 다음 가치"},
                                     {"front": "동차 변환", "back": "회전+이동"}]
    assert parse_pairs("MDP - 상태와 행동\nQ: 가치") == [{"front": "MDP", "back": "상태와 행동"},
                                                    {"front": "Q", "back": "가치"}]
    assert parse_pairs("MDP - 상태와 행동\n자코비안") == [{"front": "MDP", "back": "상태와 행동"},
                                                       {"front": "자코비안", "back": ""}]


# --- 이전 과목과 연결 --------------------------------------------------------------------------------------------------

def test_links_find_other_courses_only(client: TestClient, session: Session, user: User, course: Course,
                                       now_term: Term) -> None:
    spring = _term(session, user, "2026년 1학기", 20261, datetime(2026, 3, 1, tzinfo=UTC), datetime(2026, 6, 20, tzinfo=UTC))
    later = _term(session, user, "2027년 1학기", 20271, datetime(2027, 3, 1, tzinfo=UTC), datetime(2027, 6, 20, tzinfo=UTC))
    ai = _course(session, user, spring, "인공지능")
    ml = _course(session, user, now_term, "머신러닝프로젝트")
    future = _course(session, user, later, "강화학습 심화")
    _file(session, user, ai, "인공지능_필기.pdf", "강화학습 정리. 벨만 방정식 V(s) = max [R(s,a) + γ Σ P(s'|s,a) V(s')]")
    _file(session, user, ai, "인공지능_필기2.pdf", "벨만 방정식 다시")  # 같은 과목은 하나만
    _file(session, user, ml, "Lab12.pdf", "Q-learning: 벨만 방정식으로 Q를 갱신한다")
    _file(session, user, future, "미래.pdf", "벨만 방정식")  # 뒤 학기는 보지 않는다
    _file(session, user, course, "이 과목.pdf", "벨만 방정식")  # 이 과목은 보지 않는다
    r = client.post(f"/api/courses/{course.id}/links", json={"words": ["벨만 방정식", "없는 낱말", "x", "벨만 방정식"]})
    assert r.status_code == 200
    got = r.json()
    assert list(got) == ["벨만 방정식"]
    hits = got["벨만 방정식"]
    assert [(h["course_name"], h["same_term"]) for h in hits] == [("머신러닝프로젝트", True), ("인공지능", False)]
    assert "벨만 방정식" in hits[1]["snippet"]
    assert hits[1]["term_name"] == "2026년 1학기"


# --- 내 요약 -----------------------------------------------------------------------------------------------------------

def test_summary_keywords_and_kind(client: TestClient, session: Session, user: User, course: Course) -> None:
    spring = _term(session, user, "2026년 1학기", 20261, datetime(2026, 3, 1, tzinfo=UTC), datetime(2026, 6, 20, tzinfo=UTC))
    cg = _course(session, user, spring, "컴퓨터그래픽스")
    _file(session, user, cg, "cg_rotation.pdf", "회전 행렬은 직교 행렬이다")
    client.get(f"/api/courses/{course.id}/notes")  # 노트를 만든다
    note = session.scalar(sa.select(CourseNote).where(CourseNote.course_id == course.id))
    session.add(NoteSection(note_id=note.id, position=0, title="로봇 기구학", week_from=14, week_to=14,
                            terms=[{"name": "회전 행렬", "text": "3×3", "sources": []},
                                   {"name": "쿼터니언", "text": "4개 수", "sources": []}],
                            formulas=[{"name": "벨만 방정식", "expr": "Q", "sources": []}]))
    session.commit()
    f = _file(session, user, course, "GoodNotes 요약.pdf", "기말 요약: 회전 행렬과 쿼터니언, NeRF 렌더링")
    r = client.put(f"/api/files/{f.id}/material-kind", json={"kind": "SUMMARY"})
    assert r.status_code == 200
    assert r.json()["material_kind"] == "SUMMARY"
    rows = client.get(f"/api/courses/{course.id}/summaries").json()
    assert len(rows) == 1
    words = {k["word"]: k["links"] for k in rows[0]["keywords"]}
    assert list(words)[:2] == ["회전 행렬", "쿼터니언"]  # 노트 낱말이 먼저, 벨만 방정식은 요약에 없어 빠짐
    assert "벨만 방정식" not in words
    assert [x["course_name"] for x in words["회전 행렬"]] == ["컴퓨터그래픽스"]
    assert words["쿼터니언"] == []  # 처음 나온 개념
    assert rows[0]["has_text"] is True


def test_other_users_things_are_404(client: TestClient, session: Session, course: Course) -> None:
    other = User(email=f"o-{uuid.uuid4().hex[:6]}@example.com", display_name="다른 사람")
    session.add(other)
    session.flush()
    t = _term(session, other, "2026년 2학기", 20263, datetime(2026, 9, 1, tzinfo=UTC), datetime(2026, 12, 20, tzinfo=UTC))
    theirs = _course(session, other, t, "남의 과목")
    exam = CourseExam(user_id=other.id, course_id=theirs.id, kind="final", name="기말고사", week_from=9, week_to=16)
    card = CourseCard(user_id=other.id, course_id=theirs.id, kind="memo", title="메모", body="", items=[])
    session.add_all([exam, card])
    session.commit()
    assert client.get(f"/api/courses/{theirs.id}/exams").status_code == 404
    assert client.get(f"/api/courses/{theirs.id}/cards").status_code == 404
    assert client.post(f"/api/courses/{theirs.id}/links", json={"words": ["a"]}).status_code == 404
    assert client.get(f"/api/courses/{theirs.id}/summaries").status_code == 404
    assert client.patch(f"/api/exams/{exam.id}", json={"name": "x"}).status_code == 404
    assert client.delete(f"/api/exams/{exam.id}").status_code == 404
    assert client.patch(f"/api/cards/{card.id}", json={"title": "x"}).status_code == 404
    assert client.delete(f"/api/cards/{card.id}").status_code == 404
    _ = date.today()


def test_note_created_twice_at_once_uses_first(engine, session: Session, user: User, now_term: Term) -> None:
    """과목을 처음 열 때 노트와 시험 목록 요청이 함께 와도 500이 나지 않는다(12/7 내 PC 확인에서 찾음)."""
    from app.domain.services import course_notes

    c = _course(session, user, now_term, "동시 열기")
    other = Session(engine)
    try:
        first = course_notes.get_or_create(other, other.get(User, user.id), other.get(Course, c.id))
        other.commit()
        real = session.scalar
        calls = {"n": 0}

        def miss_once(stmt, *a, **kw):  # 첫 조회는 다른 요청이 만들기 전 모습(아직 없음)
            calls["n"] += 1
            return None if calls["n"] == 1 else real(stmt, *a, **kw)

        session.scalar = miss_once  # type: ignore[method-assign]
        try:
            got = course_notes.get_or_create(session, user, c)
        finally:
            del session.scalar
        assert got.id == first.id
        session.commit()
        assert session.scalar(sa.select(sa.func.count()).select_from(CourseNote).where(CourseNote.course_id == c.id)) == 1
    finally:
        other.close()
