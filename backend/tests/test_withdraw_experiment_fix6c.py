"""11/20 6번 묶음 2차 검토 고침: 탈퇴한 사람의 검색·실험 기록과 eClass 데이터만 지우기. 합성 데이터만 쓴다.

- 실험 과제 행에는 탈퇴 때 사람마다 다른 익명 키(filters.anon)를 적어, 실험 비교의 사람 수가 탈퇴한 여러 사람을 한
  사람으로 세지 않는다.
- 평소 검색(태그 없음)은 탈퇴하면 M3 요약 표와 실험 비교 두 곳 모두에서 빠진다(구분 사본을 적지 않음).
- eClass 데이터만 지우기는 과제에 붙인 내 파일 연결 수를 미리 알리고, 지운 뒤 파일은 남는다.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterator
from datetime import timedelta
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
    File,
    FileOrigin,
    LmsConnection,
    LmsProvider,
    SearchEvent,
    Source,
    Term,
    User,
    UserCohort,
    utcnow,
)
from app.domain.services.account import ANON_FILTER_KEY, delete_account_rows
from app.domain.services.search_experiment import experiment_summary
from app.domain.services.search_tasks import GDRIVE_TAG, TASK_TAG
from app.domain.services.service_metrics import period_bounds, search_metric
from app.main import app as fastapi_app


@pytest.fixture
def storage(tmp_path: Path) -> Iterator[Path]:
    fastapi_app.dependency_overrides[get_storage_dir] = lambda: tmp_path
    yield tmp_path
    fastapi_app.dependency_overrides.pop(get_storage_dir, None)


def _pilots(session: Session, n: int) -> list[User]:
    people = [User(display_name=f"참가자{i}", email=f"p{i}-{uuid.uuid4().hex[:6]}@example.com", cohort=UserCohort.PILOT)
              for i in range(n)]
    session.add_all(people)
    session.flush()
    return people


def _usual_and_task(session: Session, who: User, i: int) -> None:
    start = utcnow() - timedelta(hours=1)
    session.add_all([
        SearchEvent(user_id=who.id, query="평소 검색어", result_count=1, filters={"kind": "file"}, started_at=start,
                    ended_at=start + timedelta(seconds=3), elapsed_ms=3000, success=True),
        SearchEvent(user_id=who.id, query="", result_count=0, experiment_tag=TASK_TAG, session_key=f"m3-task-{i}",
                    filters={"task": "start", "position": 1, "cohort": "pilot", "outcome": "found"},
                    started_at=start, ended_at=start + timedelta(seconds=40), elapsed_ms=40_000, success=True),
        SearchEvent(user_id=who.id, query="과제 중 검색어", result_count=2, experiment_tag=TASK_TAG,
                    session_key=f"m3-task-{i}", filters={"kind": "file"}, started_at=start + timedelta(seconds=5)),
    ])


def _groups(session: Session, scope: str) -> dict[str, tuple[int, int | None]]:
    return {g.group: (g.tasks, g.people) for g in experiment_summary(session, 7, scope=scope).groups}


def test_withdrawn_people_are_counted_one_by_one_and_usual_search_matches_the_m3_card(session: Session) -> None:
    pilots = _pilots(session, 3)
    for i, p in enumerate(pilots):
        _usual_and_task(session, p, i)
    session.commit()
    for scope in ("pilot", "all"):
        assert _groups(session, scope)["usual"] == (3, 3)
        assert _groups(session, scope)["m3-task"] == (3, 3)

    for p in pilots[:2]:
        delete_account_rows(session, p.id)
    session.commit()

    start, end = period_bounds(7, utcnow())
    for scope in ("pilot", "all"):
        g = _groups(session, scope)
        assert g["m3-task"] == (3, 3)  # 탈퇴한 두 사람이 익명 키로 따로 세어진다(전에는 None 하나로 2)
        # 평소 검색: 탈퇴한 두 사람의 기록은 빠지고 M3 요약 표와 같은 수가 된다
        assert g["usual"] == (1, 1)
        _, rows, users = search_metric(session, start, end, scope)
        assert (rows, users) == g["usual"]


def test_anon_key_is_random_per_person_and_only_on_task_rows(session: Session) -> None:
    pilots = _pilots(session, 2)
    for i, p in enumerate(pilots):
        _usual_and_task(session, p, i)
    session.add(SearchEvent(user_id=pilots[0].id, query="", result_count=0, experiment_tag=GDRIVE_TAG,
                            filters={"observed": True, "cohort": "pilot", "batch": "b1", "position": 1},
                            started_at=utcnow(), elapsed_ms=1000, success=True))
    session.commit()
    ids = {p.id for p in pilots}
    for p in pilots:
        delete_account_rows(session, p.id)
    session.commit()

    rows = session.scalars(sa.select(SearchEvent)).all()
    assert all(r.user_id is None for r in rows)
    by_key: dict[str, set[str]] = {}
    for r in rows:
        f = r.filters or {}
        if r.experiment_tag == TASK_TAG:
            anon = f[ANON_FILTER_KEY]
            assert re.fullmatch(r"[0-9a-f]{16}", anon)
            assert not any(anon in uid.hex for uid in ids)  # 사람 번호에서 나온 값이 아니다
            by_key.setdefault(anon, set()).add(r.session_key or "")
        else:
            assert ANON_FILTER_KEY not in f  # 평소 검색·구글 드라이브 관찰 행에는 적지 않는다
        if r.experiment_tag is None:
            assert f == {}  # 평소 검색에는 구분 사본도 적지 않는다
    # 사람마다 다른 키, 그 사람의 과제 행(시작 행과 과제 중 검색)끼리는 같은 키
    assert sorted(by_key.values(), key=sorted) == [{"m3-task-0"}, {"m3-task-1"}]


def test_eclass_delete_tells_and_removes_my_assignment_links_but_keeps_files(
    client: TestClient, session: Session, user: User, storage: Path
) -> None:
    conn = LmsConnection(user_id=user.id, provider=LmsProvider.CANVAS, base_url="https://eclass.example.com",
                         token_ciphertext="encrypted", token_set_at=utcnow())
    term = Term(user_id=user.id, source=Source.CANVAS, external_id="t1", name="2026년 2학기", sort_key=1)
    session.add_all([conn, term])
    session.flush()
    course = Course(user_id=user.id, term_id=term.id, connection_id=conn.id, source=Source.CANVAS, external_id="c1",
                    name="이산수학")
    manual = Course(user_id=user.id, source=Source.MANUAL, name="내가 만든 과목")
    session.add_all([course, manual])
    session.flush()
    a1 = Assignment(course_id=course.id, source=Source.CANVAS, external_id="a1", title="과제 1")
    a2 = Assignment(course_id=course.id, source=Source.CANVAS, external_id="a2", title="과제 2")
    mine = Assignment(course_id=manual.id, source=Source.MANUAL, title="내가 만든 과제")
    session.add_all([a1, a2, mine])
    session.flush()
    files = [File(user_id=user.id, origin=FileOrigin.USER_UPLOAD, filename=f"보고서{i}.pdf", size_bytes=1)
             for i in range(3)]
    session.add_all(files)
    session.flush()
    session.add_all([
        AssignmentFile(user_id=user.id, assignment_id=a1.id, file_id=files[0].id),
        AssignmentFile(user_id=user.id, assignment_id=a1.id, file_id=files[1].id),
        AssignmentFile(user_id=user.id, assignment_id=a2.id, file_id=files[2].id),
        AssignmentFile(user_id=user.id, assignment_id=mine.id, file_id=files[0].id),  # 직접 만든 과목의 과제
    ])
    session.commit()

    assert client.get("/api/account/eclass-data").json()["assignment_links"] == 3
    res = client.delete("/api/account/eclass-data")
    assert res.status_code == 200 and res.json()["assignment_links"] == 3

    session.expire_all()
    left = session.scalars(sa.select(AssignmentFile)).all()
    assert [r.assignment_id for r in left] == [mine.id]  # 직접 만든 과제의 연결은 그대로
    assert all(session.get(File, f.id) is not None for f in files)  # 파일은 남는다
    assert client.get("/api/account/eclass-data").json()["assignment_links"] == 0
