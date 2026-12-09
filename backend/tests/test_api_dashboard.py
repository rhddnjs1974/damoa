"""홈 화면 API(app/api/dashboard.py)와 과목 카드에 놓기 테스트. 합성 데이터만."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api import dashboard as dashboard_api
from app.domain.models import (
    Assignment,
    ClassificationEvent,
    Course,
    CourseModule,
    File,
    FileOrigin,
    ModuleItem,
    ModuleItemKind,
    Source,
    Submission,
    SubmissionFile,
    SubmissionState,
    User,
)
from tests.test_api_files import api, courses, ms, upload  # noqa: F401  (픽스처 재사용)

NOW = datetime(2026, 10, 14, 3, 0, tzinfo=UTC)  # 2026-10-14(수) 12시 KST


@pytest.fixture
def at_now(monkeypatch: pytest.MonkeyPatch) -> datetime:
    monkeypatch.setattr(dashboard_api, "utcnow", lambda: NOW)
    return NOW


def add_assignment(session: Session, course: Course, title: str, due: datetime, *, done: bool = False,
                   types: list[str] | None = None, user: User | None = None) -> Assignment:
    a = Assignment(course_id=course.id, source=Source.CANVAS, external_id=title, title=title, due_at=due,
                   submission_types=types or ["online_upload"])
    session.add(a)
    session.flush()
    if done and user is not None:
        session.add(Submission(assignment_id=a.id, user_id=user.id, source=Source.CANVAS,
                               state=SubmissionState.SUBMITTED, submitted_at=due))
    return a


def test_dashboard_week_calendar_and_cards(
    api: TestClient, session: Session, courses: dict[str, Course], user: User, at_now: datetime  # noqa: F811
) -> None:
    dm, ml = courses["dm"], courses["ml"]
    add_assignment(session, dm, "과제 1", datetime(2026, 10, 13, 14, tzinfo=UTC), done=True, user=user)  # 이번 주, 제출
    add_assignment(session, dm, "과제 2", datetime(2026, 10, 15, 14, tzinfo=UTC))  # 이번 주, 아직
    add_assignment(session, ml, "제안서", datetime(2026, 10, 12, 1, tzinfo=UTC))  # 이번 주 월요일, 마감 지남
    add_assignment(session, ml, "출석", datetime(2026, 10, 16, 1, tzinfo=UTC), types=["none"])  # 온라인 제출 아님
    add_assignment(session, ml, "기말", datetime(2026, 12, 10, 1, tzinfo=UTC))  # 범위 밖
    graded = add_assignment(session, dm, "미제출 0점", datetime(2026, 10, 13, 1, tzinfo=UTC))
    session.add(Submission(assignment_id=graded.id, user_id=user.id, source=Source.CANVAS,
                           state=SubmissionState.GRADED, missing=True, score=0))
    add_assignment(session, ml, "다음 주", datetime(2026, 10, 20, 1, tzinfo=UTC))  # 7일 안
    session.commit()

    body = api.get("/api/dashboard", params={"start": "2026-10-01", "end": "2026-11-01"}).json()

    assert body["today"] == "2026-10-14"
    assert body["current_term"]["name"] == "2026년 2학기"
    assert body["current_term"]["week_no"] == 7 and body["current_term"]["week_total"] == 16  # 8/31(월) 주가 1주차
    states = {a["title"]: a["state"] for a in body["assignments"]}
    assert states == {"과제 1": "done", "과제 2": "todo", "제안서": "missed", "출석": "none",
                      "미제출 0점": "missed", "다음 주": "todo"}
    assert body["week"] == {"start": "2026-10-12", "total": 4, "done": 1, "video_total": 0, "video_done": 0}
    assert [a["title"] for a in body["upcoming"]] == ["과제 2", "다음 주"]  # 오늘 다음 날부터 7일, 제출 대상만
    cards = {c["base_name"]: c for c in body["courses"]}
    # 이번 주 미제출: 과제 2(아직) + 미제출 0점(기한 지남)
    assert cards["이산수학"]["todo_this_week"] == 2 and cards["이산수학"]["next_due"]["title"] == "과제 2"
    assert cards["머신러닝프로젝트"]["next_due"]["title"] == "출석"


def test_course_card_file_count_matches_course_upload_count(
    api: TestClient, session: Session, courses: dict[str, Course], user: User, at_now: datetime  # noqa: F811
) -> None:
    """홈 과목 카드의 '저장된 파일'은 과목 화면의 '내 자료'(upload_count)와 같은 수다. eClass 제출 파일은 세지 않는다."""
    dm = courses["dm"]
    res = api.post(
        "/api/files",
        files=[("files", ("필기.txt", "명제".encode(), "text/plain"))],
        data={"modified_at": [str(ms(2026, 9, 10))], "course_id": str(dm.id)},
    )
    assert res.status_code == 201
    a = add_assignment(session, dm, "과제 1", datetime(2026, 10, 13, 14, tzinfo=UTC), done=True, user=user)
    session.flush()
    sub = session.scalars(sa.select(Submission).where(Submission.assignment_id == a.id)).one()
    for ext, linked in [("att-1", True), ("att-old", False)]:  # 지금 제출본 첨부, 다시 내기 전 첨부
        f = File(user_id=user.id, origin=FileOrigin.LMS_SUBMISSION, source=Source.CANVAS, external_id=ext,
                 filename=f"{ext}.pdf", course_id=dm.id)
        session.add(f)
        session.flush()
        if linked:
            session.add(SubmissionFile(submission_id=sub.id, file_id=f.id))
    session.commit()

    body = api.get("/api/dashboard", params={"start": "2026-10-01", "end": "2026-11-01"}).json()
    cards = {c["base_name"]: c for c in body["courses"]}
    detail = api.get(f"/api/courses/{dm.id}").json()
    assert detail["upload_count"] == 1
    assert cards["이산수학"]["file_count"] == 1
    assert cards["머신러닝프로젝트"]["file_count"] == 0


def test_dashboard_rejects_too_long_range(api: TestClient, courses: dict[str, Course]) -> None:  # noqa: F811
    assert api.get("/api/dashboard", params={"start": "2026-01-01", "end": "2026-06-01"}).status_code == 400


def test_drop_on_a_course_card_places_it_there_without_a_classification_event(
    api: TestClient, session: Session, courses: dict[str, Course]  # noqa: F811
) -> None:
    res = api.post(
        "/api/files",
        files=[("files", ("IMG_0001.jpg", b"\xff\xd8\xffjpeg", "image/jpeg"))],
        data={"modified_at": [str(ms(2026, 9, 16))], "course_id": str(courses["cg"].id)},
    )
    assert res.status_code == 201
    [r] = res.json()["results"]
    assert r["file"]["course_id"] == str(courses["cg"].id) and r["file"]["week_no"] == 3
    assert r["suggestion"]["reasons"] == ["컴퓨터그래픽스 01분반 카드에 직접 놓았습니다"]
    assert session.scalar(sa.select(sa.func.count()).select_from(ClassificationEvent)) == 0
    # 확정하거나 고쳐도 자동 분류 지표에 들어가지 않는다
    file_id = r["file"]["id"]
    assert api.post(f"/api/files/{file_id}/confirm").status_code == 200
    moved = api.patch(f"/api/files/{file_id}", json={"course_id": str(courses["ml"].id), "week_no": 2})
    assert moved.json()["course_id"] == str(courses["ml"].id)
    assert session.scalar(sa.select(sa.func.count()).select_from(ClassificationEvent)) == 0
    assert api.get("/api/metrics/classification").json()["total"] == 0
    # 남의 과목(또는 없는 과목) id는 거절
    bad = api.post("/api/files", files=[("files", ("a.txt", b"x", "text/plain"))],
                   data={"course_id": "00000000-0000-0000-0000-000000000000"})
    assert bad.status_code == 400


def test_drop_on_wrong_course_keeps_the_place_but_names_the_likely_course(
    api: TestClient, session: Session, courses: dict[str, Course]  # noqa: F811
) -> None:
    """12/6 박해용: 과목 화면에 잘못 끌어 놓아도 그 과목으로 들어갔다. 자리는 놓은 곳 그대로, 내용으로 본 과목을 함께 알린다."""
    body = "컴퓨터그래픽스 렌더링 파이프라인. 셰이더와 투영 행렬, 래스터화 단계를 정리한다. Lecture 05 Transformations".encode()
    res = api.post(
        "/api/files",
        files=[("files", ("컴퓨터그래픽스_5주_변환.txt", body, "text/plain"))],
        data={"modified_at": [str(ms(2026, 10, 1))], "course_id": str(courses["dm"].id)},
    )
    assert res.status_code == 201
    [r] = res.json()["results"]
    assert r["file"]["course_id"] == str(courses["dm"].id)  # 놓은 자리 그대로
    other = r["suggestion"]["elsewhere"]
    assert other is not None and other["course_id"] == str(courses["cg"].id) and other["score"] >= 0.6
    assert r["suggestion"]["elsewhere_week"] == 5
    assert r["suggestion"]["ranking"] == []  # 판단 창은 여전히 '직접 놓음' 카드로 본다
    # 맞는 과목에 놓으면 알리지 않는다
    ok = api.post(
        "/api/files",
        files=[("files", ("컴퓨터그래픽스_5주_변환2.txt", body, "text/plain"))],
        data={"modified_at": [str(ms(2026, 10, 1))], "course_id": str(courses["cg"].id)},
    )
    assert ok.json()["results"][0]["suggestion"]["elsewhere"] is None


def test_assignments_without_due_date_are_listed_apart(
    api: TestClient, session: Session, courses: dict[str, Course], user: User, at_now: datetime  # noqa: F811
) -> None:
    """12/6 박해용: eClass에 기한이 없는 과제도 홈에 따로 보인다(달력·이번 주 수에는 안 들어감, 오프라인 제출만인 과제는 뺌)."""
    dm, ml = courses["dm"], courses["ml"]
    a = add_assignment(session, dm, "기한 미정 보고서", None)  # type: ignore[arg-type]
    session.add(Submission(assignment_id=a.id, user_id=user.id, source=Source.CANVAS, state=SubmissionState.SUBMITTED,
                           submitted_at=NOW))
    add_assignment(session, ml, "팀 계획서", None)  # type: ignore[arg-type]
    add_assignment(session, ml, "출석 확인", None, types=["none"])  # type: ignore[arg-type]
    session.commit()
    body = api.get("/api/dashboard", params={"start": "2026-10-01", "end": "2026-11-01"}).json()
    assert [(x["title"], x["done"]) for x in body["undated"]] == [("팀 계획서", False), ("기한 미정 보고서", True)]
    assert body["assignments"] == [] and body["week"]["total"] == 0


def test_eclass_videos_show_like_assignments_with_attendance(
    api: TestClient, session: Session, courses: dict[str, Course], user: User, at_now: datetime  # noqa: F811
) -> None:
    """12/9 최재원 "동영상 기간도 과제처럼": 출석 인정 마감이 있는 영상이 달력·다가오는 7일·이번 주에 과제처럼 나온다."""
    dm = courses["dm"]
    module = CourseModule(course_id=dm.id, source=Source.CANVAS, external_id="m7", name="7주차", position=7, week_no=7)
    session.add(module)
    session.flush()

    def video(title: str, due: str, **att: object) -> None:
        session.add(ModuleItem(module_id=module.id, source=Source.CANVAS, external_id=title, title=title,
                               kind=ModuleItemKind.EXTERNAL_TOOL, week_no=7, html_url=f"https://eclass.test/{title}",
                               attendance={"type": "mp4", "due_at": due, "unlock_at": "2026-10-12T00:00:00Z", **att}))

    video("7주차 영상 1", "2026-10-13T14:59:59Z", status="attendance")  # 이번 주, 출석
    video("7주차 영상 2", "2026-10-15T14:59:59Z", status="none", late_at="2026-10-22T14:59:59Z")  # 이번 주, 아직
    video("7주차 영상 3", "2026-10-12T14:59:59Z", status="absent")  # 이번 주, 결석
    video("8주차 영상", "2026-10-20T14:59:59Z")  # 7일 안, 상태 모름
    video("참고 영상", "2026-10-16T14:59:59Z", use_attendance=False)  # 출석 안 씀: 달력에만
    video("범위 밖", "2026-12-01T14:59:59Z")
    session.add(ModuleItem(module_id=module.id, source=Source.CANVAS, external_id="pdf", title="7주차 강의안",
                           kind=ModuleItemKind.EXTERNAL_TOOL, attendance={"type": "pdf", "due_at": "2026-10-15T14:59:59Z"}))
    session.add(ModuleItem(module_id=module.id, source=Source.CANVAS, external_id="bad", title="날짜 이상",
                           kind=ModuleItemKind.EXTERNAL_TOOL, attendance={"type": "mp4", "due_at": "언젠가"}))
    session.commit()

    body = api.get("/api/dashboard", params={"start": "2026-10-01", "end": "2026-11-01"}).json()
    videos = {a["title"]: a for a in body["assignments"] if a["kind"] == "video"}
    assert {t: v["state"] for t, v in videos.items()} == {
        "7주차 영상 1": "done", "7주차 영상 2": "todo", "7주차 영상 3": "missed", "8주차 영상": "todo", "참고 영상": "none"}
    v2 = videos["7주차 영상 2"]
    assert (v2["attendance"], v2["course_name"], v2["html_url"]) == ("none", dm.name, "https://eclass.test/7주차 영상 2")
    assert v2["unlock_at"].startswith("2026-10-12") and v2["late_at"].startswith("2026-10-22")
    assert [a["due_at"] for a in body["assignments"]] == sorted(a["due_at"] for a in body["assignments"])
    assert [a["title"] for a in body["upcoming"]] == ["7주차 영상 2", "8주차 영상"]
    assert body["week"] == {"start": "2026-10-12", "total": 0, "done": 0, "video_total": 3, "video_done": 1}
    # 과목 줄의 '이번 주 미제출 과제'는 과제만 센다
    assert {c["base_name"]: c["todo_this_week"] for c in body["courses"]}["이산수학"] == 0
