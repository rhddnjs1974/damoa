"""파일럿 탐색 실험(11/20 6번 묶음 후보 4): 참가자 과제, 구글 드라이브 관찰값, 관리자 실험 비교. 합성 데이터만."""

from __future__ import annotations

import random
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import settings
from app.domain.models import (
    Course,
    File,
    FileOrigin,
    FileText,
    SearchEvent,
    SearchTask,
    SearchTaskStatus,
    Season,
    Source,
    Term,
    User,
    UserCohort,
)
from app.domain.services import search_tasks as svc
from app.domain.services.metrics import finish_search, start_search
from app.domain.services.search_experiment import experiment_summary
from tests.test_api_files import api, courses, ms, upload  # noqa: F401  (픽스처 재사용)

from .conftest import TEST_EMAIL

NOW = datetime(2026, 11, 19, 3, 0, tzinfo=UTC)  # 한국 11/19 12:00
SENTENCES = [
    "스택은 마지막에 넣은 자료를 가장 먼저 꺼내는 구조라서 되돌리기 기능에 알맞다.",
    "큐는 먼저 들어온 손님을 먼저 내보내므로 프린터 대기열을 흉내 내기에 좋다.",
    "이진 탐색 트리는 왼쪽 자식이 작고 오른쪽 자식이 크다는 규칙을 지킨다.",
    "해시 표는 열쇠를 칸 번호로 바꾸어 평균적으로 빠르게 값을 찾아낸다.",
]


def _course(session: Session, user: User) -> Course:
    term = Term(user_id=user.id, source=Source.CANVAS, external_id="t-x", name="2026년 2학기", year=2026,
                season=Season.FALL, sort_key=20263, start_at=datetime(2026, 9, 1, tzinfo=UTC),
                end_at=datetime(2026, 12, 20, tzinfo=UTC))
    session.add(term)
    session.flush()
    c = Course(user_id=user.id, term_id=term.id, source=Source.CANVAS, external_id="c-x", name="자료구조 02분반",
               course_code="자료구조", lms_state="available")
    session.add(c)
    session.flush()
    return c


def _text_file(session: Session, user: User, name: str, text: str, *, created: datetime, course: Course | None = None,
               week: int | None = None, origin: FileOrigin = FileOrigin.USER_UPLOAD, stored: bool = True) -> File:
    f = File(user_id=user.id, origin=origin, source=Source.MANUAL, filename=name, size_bytes=len(text.encode()),
             storage_key=f"k/{uuid.uuid4()}" if stored else None, course_id=course.id if course else None,
             week_no=week, created_at=created)
    session.add(f)
    session.flush()
    session.add(FileText(file_id=f.id, method="text", text=text, char_count=len(text)))
    session.flush()
    return f


def _anchor(session: Session, task: SearchTask) -> SearchEvent:
    assert task.search_event_id is not None
    event = session.get(SearchEvent, task.search_event_id)
    assert event is not None
    return event


# ---------- 힌트 구절 ----------


def test_hint_candidates_keep_30_to_80_chars_and_skip_private_looking_lines() -> None:
    text = "\n".join([
        "1주차",  # 짧음
        SENTENCES[0],
        "문의는 조교 연락처 010-1234-5678 로 주세요. 이 문장은 전화번호가 들어 있어 쓰지 않는다고 본다.",
        "제출은 someone@example.com 으로 보내 주시면 확인한 뒤 답장을 드리도록 하겠습니다.",
        "2026년 11월 20일까지 제출해야 하는 과제가 남아 있으니 서둘러 정리해 둡시다.",
        "for (int i = 0; i < n; i++) { total += values[i]; } // 코드는 힌트로 쓰지 않는다",
        "자료구조 필기 정리본에서 스택과 큐를 비교하는 문단을 찾아보자 다시.",
        "짧은 문장 하나.  뒤에 오는 문장과 이어 붙이면 힌트로 쓸 만한 길이가 된다.",
        "",
        "제목 줄",  # 짧은 제목은 다음 문장에 붙이지 않는다
        "이 문장은 PDF에서 뽑을 때 중간에서 줄이",  # 문장 중간에서 바뀐 줄은 잇는다
        "바뀌었지만 하나로 이어 붙여야 한다.",
    ])
    found = svc.hint_candidates(text, "자료구조 필기 정리본.pdf")
    assert SENTENCES[0] in found
    assert all(30 <= len(s) <= 80 for s in found)
    joined = " ".join(found)
    for bad in ("010", "@", "2026", "total", "자료구조 필기 정리본"):
        assert bad not in joined
    assert "짧은 문장 하나. 뒤에 오는 문장과 이어 붙이면 힌트로 쓸 만한 길이가 된다." in found
    assert "이 문장은 PDF에서 뽑을 때 중간에서 줄이 바뀌었지만 하나로 이어 붙여야 한다." in found
    assert not any(s.startswith("제목 줄") for s in found)


# ---------- 과제 고르기와 진행(서비스) ----------


def test_batch_prefers_older_files_and_runs_found_give_up_timeout(session: Session, user: User) -> None:
    course = _course(session, user)
    old = [
        _text_file(session, user, f"필기{i}.txt", SENTENCES[i], created=NOW - timedelta(days=3), course=course, week=i + 1)
        for i in range(3)
    ]
    _text_file(session, user, "방금.txt", SENTENCES[3], created=NOW - timedelta(hours=1))
    _text_file(session, user, "증빙.txt", SENTENCES[3], created=NOW - timedelta(days=5), origin=FileOrigin.PROFILE_EVIDENCE)
    _text_file(session, user, "글없음.txt", "짧다", created=NOW - timedelta(days=5))
    session.commit()

    tasks = svc.start_batch(session, user, now=NOW, rng=random.Random(1))
    session.commit()
    assert len(tasks) == svc.TASKS_PER_BATCH
    assert {t.file_id for t in tasks} == {f.id for f in old}  # 하루 넘은 파일 먼저, 증빙·짧은 글 제외
    assert [t.status for t in tasks] == [SearchTaskStatus.ACTIVE, SearchTaskStatus.WAITING, SearchTaskStatus.WAITING]
    first = tasks[0]
    assert first.hint in SENTENCES and first.course_id == course.id
    anchor = _anchor(session, first)
    assert anchor.experiment_tag == svc.TASK_TAG and anchor.target_id == first.file_id
    assert anchor.session_key == first.session_key and anchor.filters["cohort"] == "team"

    # 끝나지 않은 과제가 있으면 새 묶음을 받지 않는다
    with pytest.raises(svc.SearchTaskError):
        svc.start_batch(session, user, now=NOW)

    # 다른 파일을 열면 아무 일도 없다
    assert first.file_id is not None
    assert not svc.note_file_opened(session, user.id, tasks[1].file_id, now=NOW + timedelta(seconds=10))  # type: ignore[arg-type]
    # 찾던 파일을 열면 성공
    assert svc.note_file_opened(session, user.id, first.file_id, now=NOW + timedelta(seconds=42))
    assert first.status == SearchTaskStatus.FOUND
    assert anchor.success is True and anchor.elapsed_ms == 42_000 and anchor.filters["outcome"] == "found"

    # 두 번째: 다른 과제가 진행 중이면 시작 못 함 → 시작 → 포기
    second = svc.start_next(session, user, tasks[1].id, now=NOW + timedelta(minutes=1))
    assert second is not None
    with pytest.raises(svc.SearchTaskError):
        svc.start_next(session, user, tasks[2].id, now=NOW + timedelta(minutes=1))
    svc.give_up(session, user, second.id, now=NOW + timedelta(minutes=3))
    assert second.status == SearchTaskStatus.GAVE_UP
    assert _anchor(session, second).success is False and _anchor(session, second).elapsed_ms == 120_000

    # 세 번째: 10분이 지나면 마감 시각으로 시간 초과
    third = svc.start_next(session, user, tasks[2].id, now=NOW + timedelta(minutes=4))
    assert third is not None
    assert svc.active_task(session, user.id, now=NOW + timedelta(minutes=13)) is not None
    assert svc.active_task(session, user.id, now=NOW + timedelta(minutes=15)) is None
    assert third.status == SearchTaskStatus.TIMEOUT
    assert third.ended_at == NOW + timedelta(minutes=14)
    assert _anchor(session, third).elapsed_ms == 600_000 and _anchor(session, third).filters["outcome"] == "timeout"
    session.commit()

    # 모두 끝났으니 새 묶음을 받을 수 있고, 이번에는 아직 안 쓴 파일(방금.txt)이 먼저 나온다
    again = svc.start_batch(session, user, now=NOW + timedelta(minutes=20), rng=random.Random(2))
    assert again[0].hint == SENTENCES[3]


def test_no_text_files_is_refused_and_deleted_target_cancels(session: Session, user: User) -> None:
    with pytest.raises(svc.SearchTaskError):
        svc.start_batch(session, user, now=NOW)
    f = _text_file(session, user, "하나.txt", SENTENCES[0], created=NOW - timedelta(days=2))
    session.commit()
    tasks = svc.start_batch(session, user, now=NOW)
    assert len(tasks) == 1  # 쓸 수 있는 파일이 하나면 하나만
    anchor_id = tasks[0].search_event_id
    session.delete(f)
    session.commit()
    session.refresh(tasks[0])
    assert svc.active_task(session, user.id, now=NOW + timedelta(minutes=1)) is None
    assert tasks[0].status == SearchTaskStatus.CANCELLED
    assert session.get(SearchEvent, anchor_id) is None  # 지표에서 뺀다


def test_stop_cancels_waiting_and_gives_up_active(session: Session, user: User) -> None:
    for i in range(3):
        _text_file(session, user, f"f{i}.txt", SENTENCES[i], created=NOW - timedelta(days=2))
    session.commit()
    tasks = svc.start_batch(session, user, now=NOW)
    assert svc.stop_all(session, user, now=NOW + timedelta(seconds=30)) == 3
    assert [t.status for t in tasks] == [SearchTaskStatus.GAVE_UP, SearchTaskStatus.CANCELLED, SearchTaskStatus.CANCELLED]


# ---------- API: 참가자 화면 흐름 ----------


def test_api_flow_ties_searches_to_task_and_opening_the_file_succeeds(
    api: TestClient, session: Session, user: User  # noqa: F811
) -> None:
    upload(api, [(f"노트{i}.txt", ("머리말\n" + SENTENCES[i]).encode()) for i in range(3)], [ms(2026, 10, 1)] * 3)
    empty = api.get("/api/search-tasks").json()
    assert empty["tasks"] == [] and empty["can_start"] is True and empty["eligible_files"] == 3

    res = api.post("/api/search-tasks")
    assert res.status_code == 201, res.text
    state = res.json()
    assert [t["status"] for t in state["tasks"]] == ["active", "waiting", "waiting"]
    assert state["can_start"] is False and state["limit_seconds"] == 600
    first = state["tasks"][0]
    assert first["answer_name"] is None and first["hint"] in SENTENCES  # 진행 중에는 정답 이름을 보이지 않는다
    assert [t["hint"] for t in state["tasks"][1:]] == ["", ""]  # 시작 전 과제의 힌트는 미리 보이지 않는다
    assert api.post("/api/search-tasks").status_code == 409

    task = session.get(SearchTask, uuid.UUID(first["id"]))
    assert task is not None and task.file_id is not None
    # 과제 동안의 검색은 과제의 시도로 묶인다(화면이 보낸 session_key 대신 과제의 것)
    words = " ".join(first["hint"].split(" ")[:2])
    found = api.get("/api/search", params={"q": words, "session_key": "screen-key"}).json()
    row = session.get(SearchEvent, uuid.UUID(found["event_id"]))
    assert row is not None
    assert row.experiment_tag == svc.TASK_TAG and row.session_key == task.session_key and row.target_id == task.file_id

    # 검색 결과에서 그 파일을 누르면 성공
    rank = [r["id"] for r in found["results"]].index(str(task.file_id)) + 1
    assert api.post(f"/api/search/{row.id}/click", json={"kind": "file", "id": str(task.file_id), "rank": rank}).status_code == 204
    after = api.get("/api/search-tasks").json()
    assert after["tasks"][0]["status"] == "found" and after["tasks"][0]["answer_name"].startswith("노트")
    assert row.success is True

    # 다음 과제: 원본 열기로 성공
    second = after["tasks"][1]
    assert api.post(f"/api/search-tasks/{second['id']}/start").json()["tasks"][1]["status"] == "active"
    target = session.get(SearchTask, uuid.UUID(second["id"]))
    assert target is not None
    assert api.get(f"/api/files/{target.file_id}/content").status_code == 200
    assert api.get("/api/search-tasks").json()["tasks"][1]["status"] == "found"

    # 마지막 과제: 포기. 과제가 끝난 뒤의 검색은 평소 검색이다
    third = after["tasks"][2]
    api.post(f"/api/search-tasks/{third['id']}/start")
    gave = api.post(f"/api/search-tasks/{third['id']}/give-up").json()
    assert gave["tasks"][2]["status"] == "gave_up" and gave["can_start"] is True
    assert api.post(f"/api/search-tasks/{third['id']}/give-up").status_code == 409
    plain = api.get("/api/search", params={"q": words, "session_key": "screen-key"}).json()
    plain_row = session.get(SearchEvent, uuid.UUID(plain["event_id"]))
    assert plain_row is not None and plain_row.experiment_tag is None and plain_row.session_key == "screen-key"


def test_api_preview_counts_as_opening(api: TestClient, session: Session) -> None:  # noqa: F811
    upload(api, [("미리보기.txt", SENTENCES[1].encode())], [ms(2026, 10, 1)])
    task_id = api.post("/api/search-tasks").json()["tasks"][0]["id"]
    task = session.get(SearchTask, uuid.UUID(task_id))
    assert task is not None
    assert api.get(f"/api/files/{task.file_id}/preview").status_code == 200
    assert api.get("/api/search-tasks").json()["tasks"][0]["status"] == "found"


def test_api_other_users_task_is_not_found(api: TestClient, session: Session) -> None:  # noqa: F811
    other = User(display_name="다른학생", email="other@example.com", password_hash="x")
    session.add(other)
    session.flush()
    _text_file(session, other, "남의것.txt", SENTENCES[0], created=NOW - timedelta(days=2))
    session.commit()
    tasks = svc.start_batch(session, other)
    session.commit()
    assert api.post(f"/api/search-tasks/{tasks[0].id}/give-up").status_code == 404
    assert api.get("/api/search-tasks").json()["tasks"] == []


# ---------- 관리자: 실험 비교와 구글 드라이브 관찰값 ----------


def test_experiment_summary_compares_groups_and_scope(session: Session, user: User) -> None:
    pilot = User(display_name="파일럿", email="p@example.com", password_hash="x", cohort=UserCohort.PILOT)
    session.add(pilot)
    session.flush()
    for i in range(2):
        _text_file(session, pilot, f"p{i}.txt", SENTENCES[i], created=NOW - timedelta(days=3))
    _text_file(session, user, "team.txt", SENTENCES[2], created=NOW - timedelta(days=3))
    session.commit()

    # 파일럿: 과제 2개(하나는 30초에 찾음, 하나는 시간 초과)
    ptasks = svc.start_batch(session, pilot, now=NOW - timedelta(hours=2))
    svc.note_file_opened(session, pilot.id, ptasks[0].file_id, now=NOW - timedelta(hours=2) + timedelta(seconds=30))  # type: ignore[arg-type]
    svc.start_next(session, pilot, ptasks[1].id, now=NOW - timedelta(hours=1))
    # 팀원: 과제 1개 포기
    ttasks = svc.start_batch(session, user, now=NOW - timedelta(hours=1))
    svc.give_up(session, user, ttasks[0].id, now=NOW - timedelta(minutes=55))
    # 평소 검색: 파일럿 시도 2개(성공 1), 팀원 시도 1개
    e1 = start_search(session, user_id=pilot.id, query="스택", result_count=3, session_key="a", started_at=NOW - timedelta(hours=3))
    start_search(session, user_id=pilot.id, query="스택 구조", result_count=2, session_key="a", started_at=NOW - timedelta(hours=3) + timedelta(seconds=5))
    finish_search(session, e1, clicked_kind="FILE", clicked_id=uuid.uuid4(), clicked_rank=1, ended_at=NOW - timedelta(hours=3) + timedelta(seconds=20))
    start_search(session, user_id=pilot.id, query="없는말", result_count=0, session_key="b", started_at=NOW - timedelta(hours=3))
    start_search(session, user_id=user.id, query="큐", result_count=1, session_key="c", started_at=NOW - timedelta(hours=3))
    # 구글 드라이브 관찰값(파일럿 2개, 팀 1개)
    admin = user
    svc.add_gdrive(session, admin, "pilot", [svc.GdriveTask(True, 40), svc.GdriveTask(False, 90)], now=NOW - timedelta(hours=1))
    svc.add_gdrive(session, admin, "team", [svc.GdriveTask(True, 10)], now=NOW - timedelta(hours=1))
    session.commit()

    s = experiment_summary(session, 7, "pilot", now=NOW)
    usual, task, gdrive = s.groups
    assert (usual.group, usual.tasks, usual.successes, usual.people) == ("usual", 2, 1, 1)
    assert usual.median_ms == 20_000  # 끝 기록이 있는 시도만 시간을 안다
    assert (task.tasks, task.successes, task.in_progress, task.people) == (2, 1, 0, 1)
    assert task.outcomes == {"found": 1, "gave_up": 0, "timeout": 1}
    assert task.median_ms == (30_000 + 600_000) / 2 and task.success_median_ms == 30_000
    assert (gdrive.tasks, gdrive.successes, gdrive.entries, gdrive.people) == (2, 1, 1, None)
    assert gdrive.mean_ms == 65_000

    everyone = experiment_summary(session, 7, "all", now=NOW)
    assert [g.tasks for g in everyone.groups] == [3, 3, 3]
    assert everyone.groups[1].outcomes == {"found": 1, "gave_up": 1, "timeout": 1}

    with pytest.raises(ValueError):
        experiment_summary(session, 7, "demo", now=NOW)


def test_experiment_api_is_admin_only_and_has_no_hints_or_names(
    api: TestClient, session: Session, user: User, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    assert api.get("/api/metrics/search-experiments").status_code == 403
    assert api.post("/api/metrics/search-experiments/gdrive", json={"tasks": [{"success": True, "seconds": 5}]}).status_code == 403
    monkeypatch.setattr(settings, "ADMIN_EMAILS", TEST_EMAIL)
    _text_file(session, user, "비밀파일이름.txt", SENTENCES[0], created=datetime.now(UTC) - timedelta(days=2))
    session.commit()
    assert api.post("/api/search-tasks").status_code == 201

    res = api.get("/api/metrics/search-experiments", params={"days": 7, "scope": "all"})
    assert res.status_code == 200, res.text
    body = res.text
    assert SENTENCES[0] not in body and "비밀파일이름" not in body and TEST_EMAIL not in body
    groups = {g["group"]: g for g in res.json()["groups"]}
    assert groups["m3-task"]["in_progress"] == 1 and groups["m3-task"]["tasks"] == 0
    assert api.get("/api/metrics/search-experiments", params={"scope": "pilot"}).json()["groups"][1]["in_progress"] == 0
    assert api.get("/api/metrics/search-experiments", params={"scope": "demo"}).status_code == 422
    assert api.get("/api/metrics/search-experiments", params={"days": 5}).status_code == 422

    # 구글 드라이브 관찰값 넣기·목록·지우기
    bad = api.post("/api/metrics/search-experiments/gdrive", json={"tasks": [{"success": True, "seconds": 0}]})
    assert bad.status_code == 422
    added = api.post(
        "/api/metrics/search-experiments/gdrive",
        json={"cohort": "pilot", "tasks": [{"success": True, "seconds": 30}, {"success": False, "seconds": 120.5}]},
    )
    assert added.status_code == 201, added.text
    batch = added.json()["batch"]
    listed = api.get("/api/metrics/search-experiments/gdrive").json()
    assert [(b["tasks"], b["successes"], b["cohort"]) for b in listed] == [(2, 1, "pilot")]
    g = {x["group"]: x for x in api.get("/api/metrics/search-experiments").json()["groups"]}["m3-gdrive"]
    assert g["tasks"] == 2 and g["success_rate"] == 0.5 and g["median_ms"] == (30_000 + 120_500) / 2
    assert api.delete(f"/api/metrics/search-experiments/gdrive/{batch}").status_code == 204
    assert api.get("/api/metrics/search-experiments/gdrive").json() == []
    assert api.delete(f"/api/metrics/search-experiments/gdrive/{batch}").status_code == 404
    assert session.scalar(sa.select(sa.func.count()).select_from(SearchEvent).where(SearchEvent.experiment_tag == "m3-gdrive")) == 0


def test_user_delete_removes_tasks_with_hints(session: Session, user: User, tmp_path: Path) -> None:
    _text_file(session, user, "a.txt", SENTENCES[0], created=NOW - timedelta(days=2))
    session.commit()
    svc.start_batch(session, user, now=NOW)
    session.commit()
    session.delete(user)
    session.commit()
    assert session.scalar(sa.select(sa.func.count()).select_from(SearchTask)) == 0


def test_finds_a_hint_file_behind_many_files_without_sentences(session: Session, user: User) -> None:
    """구절로 쓸 문장이 없는 파일이 수백 개 앞에 있어도 뒤쪽의 쓸 만한 파일을 찾는다(11/20 e2e에서 40·200개 상한으로 실패)."""
    old = NOW - timedelta(days=5)
    for i in range(450):
        _text_file(session, user, f"짧은{i}.txt", "1234567890 1234567890 1234567890 12", created=old)  # 숫자뿐이라 힌트가 안 됨
    good = _text_file(session, user, "필기.txt", "스택은 마지막에 넣은 자료를 가장 먼저 꺼내는 구조라서 되돌리기 기능에 알맞다.",
                      created=NOW - timedelta(hours=1))  # 방금 올린 파일이라 순서상 맨 뒤
    tasks = svc.start_batch(session, user, now=NOW, rng=random.Random(3))
    assert [t.file_id for t in tasks] == [good.id]
