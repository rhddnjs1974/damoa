"""지표 기록 도우미(app/domain/services/metrics.py) 테스트: M2 분류, M3 검색, 일반 로그."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.domain.models import (
    ClassificationEvent,
    ClassificationMethod,
    Course,
    EventLog,
    File,
    FileOrigin,
    SearchEvent,
    SearchResultKind,
    Term,
    User,
)
from app.domain.services.metrics import (
    decide_classification,
    finish_search,
    log_event,
    record_classification,
    start_search,
)


@pytest.fixture
def user(session: Session) -> User:
    row = User(display_name="테스트학생")
    session.add(row)
    session.commit()
    return row


def make_course(session: Session, user: User, name: str) -> Course:
    course = Course(user_id=user.id, name=name)
    session.add(course)
    session.flush()
    return course


def test_classification_accept_and_correct(session: Session, user: User) -> None:
    algo = make_course(session, user, "알고리즘")
    os_course = make_course(session, user, "운영체제")
    file = File(user_id=user.id, origin=FileOrigin.USER_UPLOAD, filename="week3_필기.pdf")
    session.add(file)
    session.flush()

    accepted = record_classification(
        session, user_id=user.id, file_id=file.id, method="rule",
        suggested_course_id=algo.id, suggested_week=3, confidence=0.8, experiment_tag="m2-test",
    )
    assert accepted.method == ClassificationMethod.RULE and accepted.decided_at is None
    decide_classification(session, accepted, final_course_id=algo.id, final_week=3)
    assert accepted.accepted is True and accepted.decided_at is not None
    assert (file.course_id, file.week_no) == (algo.id, 3)  # 파일의 현재 분류도 갱신

    corrected = record_classification(
        session, user_id=user.id, file_id=file.id, method=ClassificationMethod.AI,
        suggested_course_id=algo.id, suggested_week=3,
    )
    decide_classification(session, corrected, final_course_id=os_course.id, final_week=4)
    session.commit()
    assert corrected.accepted is False
    assert (file.course_id, file.week_no) == (os_course.id, 4)
    assert session.scalar(sa.select(sa.func.count()).select_from(ClassificationEvent)) == 2


def test_decide_classification_moves_file_term_with_course(session: Session, user: User) -> None:
    """다른 학기 과목으로 옮기면 files.term_id도 그 과목의 학기로 바뀐다(학기별 화면이 어긋나지 않게)."""
    old_term = Term(user_id=user.id, name="2021년 1학기", sort_key=20211)
    new_term = Term(user_id=user.id, name="2026년 2학기", sort_key=20263)
    session.add_all([old_term, new_term])
    session.flush()
    old_course = Course(user_id=user.id, term_id=old_term.id, name="옛 과목")
    new_course = Course(user_id=user.id, term_id=new_term.id, name="새 과목")
    no_term_course = Course(user_id=user.id, name="학기 없는 과목")
    session.add_all([old_course, new_course, no_term_course])
    session.flush()
    file = File(user_id=user.id, origin=FileOrigin.LMS_SUBMISSION, filename="보고서.pdf",
                course_id=old_course.id, term_id=old_term.id)
    session.add(file)
    session.flush()

    event = record_classification(session, user_id=user.id, file_id=file.id, method="rule",
                                  suggested_course_id=old_course.id)
    decide_classification(session, event, final_course_id=new_course.id, final_week=3)
    assert (file.course_id, file.term_id, file.week_no) == (new_course.id, new_term.id, 3)

    event = record_classification(session, user_id=user.id, file_id=file.id, method="rule")
    decide_classification(session, event, final_course_id=no_term_course.id, final_week=None)
    assert (file.course_id, file.term_id) == (no_term_course.id, None)  # 과목에 학기가 없으면 학기도 없음

    file.course_id, file.term_id = None, new_term.id
    event = record_classification(session, user_id=user.id, file_id=file.id, method="rule")
    decide_classification(session, event, final_course_id=None, final_week=None)
    assert (file.course_id, file.term_id) == (None, new_term.id)  # 과목을 비우면 학기는 그대로

    with pytest.raises(ValueError):
        decide_classification(session, event, final_course_id=uuid.uuid4(), final_week=None)


def test_search_success_against_target_and_elapsed_time(session: Session, user: User) -> None:
    target = make_course(session, user, "자료구조")
    start = datetime(2026, 11, 20, 5, 0, tzinfo=UTC)

    hit = start_search(
        session, user_id=user.id, query="자료구조 과제", result_count=4,
        target_kind=SearchResultKind.COURSE, target_id=target.id, experiment_tag="m3-damoa",
        session_key="task-1", started_at=start,
    )
    finish_search(session, hit, clicked_kind="COURSE", clicked_id=target.id, clicked_rank=1,
                  ended_at=start + timedelta(seconds=12, milliseconds=500))
    assert (hit.success, hit.elapsed_ms, hit.clicked_rank) == (True, 12_500, 1)

    wrong = start_search(session, user_id=user.id, query="자료", result_count=9,
                         target_kind="COURSE", target_id=target.id, started_at=start)
    finish_search(session, wrong, clicked_kind="FILE", clicked_id=target.id, ended_at=start)
    assert wrong.success is False  # 같은 id라도 종류가 다르면 실패

    gave_up = start_search(session, user_id=user.id, query="없는 자료", result_count=0, started_at=start)
    finish_search(session, gave_up, ended_at=start + timedelta(seconds=30))
    assert (gave_up.success, gave_up.elapsed_ms) == (False, 30_000)

    free = start_search(session, user_id=user.id, query="x" * 600, result_count=1, filters={"term": "2025-2"})
    finish_search(session, free, clicked_kind="FILE", clicked_id=target.id)
    session.commit()
    assert free.success is True and len(free.query) == 500 and free.filters == {"term": "2025-2"}
    assert session.scalar(sa.select(sa.func.count()).select_from(SearchEvent)) == 4


def test_log_event_and_secret_guard(session: Session, user: User) -> None:
    row = log_event(session, "artifact.created", user_id=user.id, props={"kind": "VOCAB"})
    session.commit()
    assert row.id is not None and row.props == {"kind": "VOCAB"}

    for key in ("access_token", "Cookie", "password", "Authorization"):
        with pytest.raises(ValueError):
            log_event(session, "login", props={key: "FAKE"})
    assert session.scalar(sa.select(sa.func.count()).select_from(EventLog)) == 1
