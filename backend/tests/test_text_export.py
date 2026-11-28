"""외부 AI에 넣을 자료 글 내보내기(11/28 팀 회의, docs/text-export.md). 합성 데이터만.

주차 순서, 글 종류 우선순위(교정본 > 전사본, 필기 인식, 문서 본문), 글 없는 파일, 상한을 넘을 때 표시, 남의 과목 404,
지운 파일·옛 판 제외, 고른 파일만, 프로젝트 과목, 이메일 지우기, 사용 기록(개수만).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.deps import get_storage_dir
from app.domain.models import (
    Assignment,
    AssignmentFile,
    Course,
    CourseModule,
    EventLog,
    File,
    FileOrigin,
    FileText,
    LectureHighlight,
    ModuleItem,
    ModuleItemKind,
    Project,
    ProjectFile,
    ProjectKind,
    Season,
    Source,
    SupersedeKind,
    Term,
    User,
)
from app.domain.services.text_export import build_export
from app.main import app as fastapi_app

FALL_START = datetime(2026, 9, 1, tzinfo=UTC)


@pytest.fixture
def api(client: TestClient, tmp_path: Path) -> Iterator[TestClient]:
    fastapi_app.dependency_overrides[get_storage_dir] = lambda: tmp_path
    yield client


def _term(session: Session, user: User) -> Term:
    term = Term(user_id=user.id, source=Source.CANVAS, external_id=f"t-{uuid.uuid4().hex[:6]}", name="2026년 2학기",
                year=2026, season=Season.FALL, sort_key=20263, start_at=FALL_START, end_at=datetime(2026, 12, 20, tzinfo=UTC))
    session.add(term)
    session.flush()
    return term


@pytest.fixture
def course(session: Session, user: User) -> Course:
    term = _term(session, user)
    c = Course(user_id=user.id, term_id=term.id, source=Source.CANVAS, external_id="ds", name="자료구조 01분반",
               course_code="자료구조 01분반", lms_state="available")
    session.add(c)
    session.commit()
    return c


_seq = iter(range(1, 10_000))


def _file(session: Session, user: User, course: Course | None, name: str, *, week: int | None = None,
          text: str | None = None, method: str = "pdf", day: int = 1, storage: bool = True, **ft: object) -> File:
    f = File(user_id=user.id, origin=FileOrigin.USER_UPLOAD, filename=name, course_id=course.id if course else None,
             term_id=course.term_id if course else None, week_no=week, storage_key=f"k/{next(_seq)}" if storage else None,
             size_bytes=10)
    session.add(f)
    session.flush()
    f.created_at = datetime(2026, 9, day, 3, tzinfo=UTC)
    if text is not None or ft:
        session.add(FileText(file_id=f.id, method=method, text=text or "", char_count=len(text or ""), truncated=False, **ft))
    session.commit()
    return f


def _export(api: TestClient, course_id: uuid.UUID, **body: object) -> dict:
    r = api.post(f"/api/courses/{course_id}/text-export", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def test_weeks_in_order_with_unweeked_last_and_header(api: TestClient, session: Session, user: User, course: Course) -> None:
    _file(session, user, course, "주차없음.pdf", text="주차 없는 자료", day=1)
    _file(session, user, course, "3주차 강의.pdf", week=3, text="세 번째 주 큐", day=2)
    _file(session, user, course, "1주차 강의.pdf", week=1, text="첫 주 스택", day=20)
    _file(session, user, course, "10주차 강의.pdf", week=10, text="열 번째 주 트리", day=3)
    out = _export(api, course.id)
    md = out["markdown"]
    assert out["parts"] == 1 and out["files"] == 4 and out["with_text"] == 4
    head = md.split("## 목차")[0]
    assert "# 자료구조 01분반 자료 글" in head and "2026년 2학기" in head and "내보낸 날" in head
    assert "파일: 4개" in head and "틀린 곳이 있을 수 있습니다" in head
    # 주차 순(1 → 3 → 10), 주차 없는 것은 끝. 주차 제목에 기간(1주차는 9/1이 든 주 월요일부터)
    body = md.split("## 목차")[1]
    order = [body.index(f"### {n}. ") for n in range(1, 5)]
    assert order == sorted(order)
    assert body.index("1주차 강의.pdf") < body.index("3주차 강의.pdf") < body.index("10주차 강의.pdf") < body.index("주차없음.pdf")
    assert "## 1주차 (8/31~9/6)" in md and "## 주차 없음" in md
    assert "올린 날 2026-09-20" in md and "파일 종류 PDF" in md and "글: 문서 본문(PDF)" in md
    # 계정 정보는 넣지 않는다
    assert "tester@example.com" not in md and "테스트학생" not in md and str(user.id) not in md


def test_text_kind_priority_and_labels(api: TestClient, session: Session, user: User, course: Course) -> None:
    # 전사본: 본문은 AI 교정본, 받아 적은 원래 글(original_text)은 넣지 않는다
    tr = _file(session, user, course, "3주차 녹음 전사본.txt", week=3, method="text", text="[00:05] 스택은 LIFO 구조입니다",
               original_text="[00:05] 스탭은 LIFO 구조입니다", enrich_kind="transcript", enrich_status="done",
               enrich_model="claude-opus-5-5", corrections=[{"from": "스탭은", "to": "스택은", "count": 1, "by": "ai"}],
               media_seconds=83.0)
    # 과목 낱말 교정만 한 전사본, 교정 중인 전사본
    _file(session, user, course, "4주차 전사본.txt", week=4, method="text", text="[00:01] 알고리즘", original_text="[00:01] 알고리증",
          enrich_kind="transcript", enrich_status="done", corrections=[{"from": "알고리증", "to": "알고리즘", "count": 1}])
    _file(session, user, course, "5주차 전사본.txt", week=5, method="text", text="[00:01] 교정 전 글", enrich_kind="transcript",
          enrich_status="running", enrich_pages_done=1, enrich_pages_total=3)
    # 필기 인식: 인식 결과가 문서 본문보다 먼저
    _file(session, user, course, "필기.pdf", week=3, text="인쇄 글자 ⟦손글씨: 스택 정의⟧", original_text="인쇄 글자",
          enrich_kind="handwriting", enrich_status="done")
    # 손글씨 인식 전 PDF: 문서 본문을 쓰고 그렇다고 적는다
    _file(session, user, course, "인식전.pdf", week=6, text="문서에서 뽑은 글", enrich_kind="handwriting", enrich_status="pending")
    session.add(LectureHighlight(user_id=user.id, file_id=tr.id, position=0, start_sec=5.0, importance="high",
                                 quote="스탭은 LIFO 구조입니다", corrected="스택은 LIFO 구조입니다", reason="반드시",
                                 concept="스택", cues=["반드시"], method="ai"))
    session.add(LectureHighlight(user_id=user.id, file_id=tr.id, position=1, start_sec=9.0, importance="mid",
                                 quote="이건 아니라고 한 카드", reason="중요", cues=["중요"], method="rule", verdict="disagree"))
    session.commit()
    md = _export(api, course.id)["markdown"]
    assert "글: 강의 녹음 전사본(AI 교정본)" in md
    assert "스택은 LIFO 구조입니다" in md and "스탭은" not in md
    assert "녹음 길이 01:23" in md
    assert "- 높음 [00:05] 스택은 LIFO 구조입니다 (개념: 스택)" in md
    assert "이건 아니라고 한 카드" not in md  # '아니에요' 카드는 뺀다
    assert "글: 강의 녹음 전사본(과목 낱말 교정본)" in md and "알고리증" not in md
    assert "글: 강의 녹음 전사본(AI 교정이 아직 끝나지 않아 교정 전 글)" in md
    assert "글: 손글씨 필기 인식 결과" in md and "⟦손글씨: 스택 정의⟧" in md
    assert "글: 문서 본문(PDF)" in md and "손글씨·글자 인식을 아직 하지 않았습니다. 아래는 인식 전 문서에서 뽑은 글입니다" in md


def test_files_without_text_are_listed_with_reason(api: TestClient, session: Session, user: User, course: Course) -> None:
    _file(session, user, course, "칠판.jpg", week=2, method="none", enrich_kind="handwriting", enrich_status="pending")
    _file(session, user, course, "과제코드.zip", week=2, method="none", text="")
    _file(session, user, course, "실패.pdf", week=2, method="none", text="", error="ValueError")
    _file(session, user, course, "본문없음.png", week=2)  # file_texts 행이 없음
    _file(session, user, course, "아이폰.heic", week=2, method="none", enrich_kind="handwriting", enrich_status="skipped")
    out = _export(api, course.id)
    md = out["markdown"]
    assert out["files"] == 5 and out["with_text"] == 0
    assert md.count("글: 글 없음") == 5
    assert "손글씨·글자 인식을 아직 하지 않았습니다. 다모아 파일 화면에서 인식을 마치면 글이 들어갑니다" in md
    assert "압축 파일이라 글을 뽑지 않습니다" in md
    assert "본문을 읽다가 실패했습니다" in md
    assert "다모아가 이 파일에서 글을 뽑지 않았습니다" in md
    assert "형식이나 크기 때문에 손글씨·글자 인식을 하지 않았습니다" in md
    assert "```" not in md  # 본문 칸이 없다
    # 목차에도 이름과 '글 없음'
    assert ". 칠판.jpg · 2주차 · 글 없음 · 1부" in md


def test_long_course_is_split_into_parts_and_marks_cuts(session: Session, user: User, course: Course) -> None:
    # 한 부 6,000자로 줄여 시험한다. 긴 파일(9,000자 남짓)은 줄 단위로 끊겨 다음 부에 이어진다
    long_text = "\n".join(f"{i:04d} 줄 큐와 스택 이야기" for i in range(600))
    _file(session, user, course, "긴 강의.pdf", week=1, text=long_text)
    _file(session, user, course, "짧은 강의.pdf", week=2, text="짧은 글")
    first = build_export(session, user, course, part=1, part_chars=6_000, today=date(2026, 11, 29))
    assert first.parts >= 2 and first.omitted == 0
    assert "전체 " in first.markdown and f"전체 {first.parts}부 중 1부" in first.markdown
    assert "(이 파일은 다음 부에 이어집니다)" in first.markdown
    assert "1. 긴 강의.pdf · 1주차 · 문서 본문(PDF)" in first.markdown and "1부, 2부" in first.markdown
    texts = [build_export(session, user, course, part=k, part_chars=6_000).markdown for k in range(1, first.parts + 1)]
    assert all(len(t) <= 6_000 for t in texts)
    assert "### 1. 긴 강의.pdf (앞 부에서 이어짐)" in texts[1]
    assert "전체 목차는 1부 맨 위에 있습니다" in texts[1]
    # 줄을 하나도 잃지 않는다
    joined = "\n".join(texts)
    assert all(f"{i:04d} 줄" in joined for i in range(600))
    # 부 수 상한에 걸리면 넣지 못한 파일을 머리와 목차에 적는다
    capped = build_export(session, user, course, part=1, part_chars=6_000, max_parts=1)
    assert capped.parts == 1 and capped.omitted == 2 and len(capped.markdown) <= 6_000
    assert "부 수 상한(1부)을 넘어 파일 2개는 전부 또는 뒷부분을 넣지 못했습니다" in capped.markdown
    assert "2. 짧은 강의.pdf · 2주차 · 문서 본문(PDF) · 4자 · 넣지 못함(부 수 상한)" in capped.markdown
    assert "1부(뒷부분은 부 수 상한으로 넣지 못함)" in capped.markdown


def test_part_out_of_range_is_422(api: TestClient, session: Session, user: User, course: Course) -> None:
    _file(session, user, course, "a.pdf", week=1, text="글")
    r = api.post(f"/api/courses/{course.id}/text-export", json={"part": 2})
    assert r.status_code == 422 and "1부 중에 2부는 없습니다" in r.json()["detail"]["message"]


def test_other_users_course_is_404(api: TestClient, session: Session) -> None:
    other = User(display_name="다른학생", email="other@example.com", password_hash="x")
    session.add(other)
    session.flush()
    theirs = Course(user_id=other.id, source=Source.MANUAL, name="남의 과목")
    session.add(theirs)
    session.commit()
    assert api.post(f"/api/courses/{theirs.id}/text-export", json={}).status_code == 404
    assert api.post(f"/api/courses/{uuid.uuid4()}/text-export", json={}).status_code == 404


def test_deleted_and_superseded_files_are_left_out(api: TestClient, session: Session, user: User, course: Course) -> None:
    keep = _file(session, user, course, "최신 판.pdf", week=1, text="최신 내용")
    old = _file(session, user, course, "옛 판.pdf", week=1, text="옛 내용")
    old.superseded_by_id = keep.id
    old.supersede_kind = SupersedeKind.VERSION
    gone = _file(session, user, course, "지울 파일.pdf", week=1, text="지운 내용")
    session.commit()
    assert api.delete(f"/api/files/{gone.id}").status_code == 200
    out = _export(api, course.id)
    assert out["files"] == 1
    assert "최신 내용" in out["markdown"] and "옛 내용" not in out["markdown"] and "지운 내용" not in out["markdown"]
    # 고른 파일로 옛 판·지운 파일·남의 파일을 넣어도 빠지고 그 수만 알린다
    sel = _export(api, course.id, file_ids=[str(keep.id), str(old.id), str(gone.id), str(uuid.uuid4())])
    assert sel["files"] == 1 and sel["ignored"] == 3
    assert "고른 파일 중 3개는 이 과목에 없거나 지웠거나 옛 판이라 뺐습니다" in sel["markdown"]


def test_only_selected_files(api: TestClient, session: Session, user: User, course: Course) -> None:
    a = _file(session, user, course, "고른 것.pdf", week=1, text="고른 내용")
    _file(session, user, course, "안 고른 것.pdf", week=2, text="안 고른 내용")
    out = _export(api, course.id, file_ids=[str(a.id)])
    assert out["scope"] == "selected" and out["files"] == 1 and out["ignored"] == 0
    assert "고른 내용" in out["markdown"] and "안 고른" not in out["markdown"]
    assert "파일: 고른 파일 1개" in out["markdown"]
    assert api.post(f"/api/courses/{course.id}/text-export", json={"file_ids": []}).status_code == 422


def test_assignment_and_item_notes_are_included_with_context(api: TestClient, session: Session, user: User,
                                                             course: Course) -> None:
    module = CourseModule(course_id=course.id, source=Source.CANVAS, external_id="m1", name="4주차", position=1, week_no=4)
    session.add(module)
    session.flush()
    item = ModuleItem(module_id=module.id, source=Source.CANVAS, external_id="i1", title="강의04-힙", position=0,
                      kind=ModuleItemKind.FILE)
    a = Assignment(course_id=course.id, source=Source.CANVAS, external_id="a1", title="과제1 연결 리스트",
                   due_at=FALL_START + timedelta(days=15))
    session.add_all([item, a])
    session.commit()
    note = _file(session, user, course, "힙 필기.pdf", text="힙 필기 내용")
    note.module_item_id = item.id
    other_course = Course(user_id=user.id, source=Source.MANUAL, name="딴 과목")
    session.add(other_course)
    session.commit()
    elsewhere = _file(session, user, other_course, "과제용 메모.txt", method="text", text="과제 메모")
    session.add(AssignmentFile(user_id=user.id, assignment_id=a.id, file_id=elsewhere.id))
    session.commit()
    md = _export(api, course.id)["markdown"]
    assert "- 강의안 항목 '강의04-힙'에 붙인 내 필기" in md and "## 4주차" in md
    assert "- 과제 '과제1 연결 리스트'에 붙인 파일" in md and "과제 메모" in md
    assert md.index("힙 필기.pdf") > md.index("과제용 메모.txt")  # 과제 마감 3주차 < 항목 4주차


def test_project_course_includes_linked_files_without_weeks(api: TestClient, session: Session, user: User,
                                                            course: Course) -> None:
    project = Project(user_id=user.id, kind=ProjectKind.TEAM_PROJECT, title="다모아 캡스톤", template_key="team_project_v1")
    session.add(project)
    session.commit()
    pc = session.get(Course, project.course_id)
    assert pc is not None
    _file(session, user, pc, "기획서.docx", week=3, method="docx", text="프로젝트 기획")
    lent = _file(session, user, course, "강의 자료.pdf", week=2, text="연결한 강의 자료")
    session.add(ProjectFile(project_id=project.id, file_id=lent.id, position=0))
    session.commit()
    out = _export(api, pc.id)
    md = out["markdown"]
    assert out["files"] == 2 and "(프로젝트 과목)" in md and "## 프로젝트 자료" in md
    assert "주차 없음" not in md and "3주차" not in md
    assert "- 다른 과목 '자료구조 01분반'에서 연결한 자료" in md and "연결한 강의 자료" in md


def test_emails_in_text_are_masked_and_event_has_counts_only(api: TestClient, session: Session, user: User,
                                                             course: Course) -> None:
    _file(session, user, course, "연락처 prof@school.ac.kr.pdf", week=1, text="질문은 prof.kim@school.ac.kr 로\n```코드```")
    md = _export(api, course.id)["markdown"]
    assert "@school.ac.kr" not in md and "[이메일 지움]" in md
    assert "````text" in md  # 본문에 ``` 이 있으면 더 긴 울타리로 감싼다
    ev = session.scalars(sa.select(EventLog).where(EventLog.name == "files.text_exported")).one()
    assert ev.user_id == user.id
    assert set(ev.props) == {"scope", "part", "parts", "files", "with_text", "chars"}
    assert all(isinstance(v, int) or v in ("course", "selected") for v in ev.props.values())
