"""분류 안 된 파일 묶음 → '새 프로젝트로 만들까요?' 제안(11/28 팀 회의 결정). 합성 데이터만.

- 묶음이 생기는 경우(이름 낱말, 개념 두 개, 같은 때+개념 하나)와 안 생기는 경우(2개뿐, 관련 없음, 흔한 말, 과목 이름 낱말)
- 대상에서 빼는 파일: 과목 있는 파일, 옛 판, 지운 파일, 거르기 규칙 대상, 빈 파일, eClass 제출물
- 만들기 API: 한 트랜잭션(중간 실패 시 프로젝트도 남지 않음), 남의 파일·이미 분류된 파일 거절, 분류 기록과 지표
- 계산 시간: 사용자 한 명 파일 500개
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.deps import get_storage_dir
from app.domain.models import (
    ClassificationEvent,
    ClassificationMethod,
    Course,
    CourseKind,
    EventLog,
    File,
    FileOrigin,
    FileText,
    Project,
    ProjectScope,
    Source,
    User,
)
from app.domain.services import group_suggest
from app.domain.services.enrich import CONCEPTS_VERSION
from app.domain.services.group_suggest import group_key, name_terms, suggest_groups
from app.domain.services.metrics import classification_summary, record_classification
from app.domain.services.service_metrics import classification_metric
from app.main import app as fastapi_app

T0 = datetime(2026, 11, 20, 9, 0, tzinfo=UTC)


@pytest.fixture
def api(client: TestClient, tmp_path: Path) -> Iterator[TestClient]:
    fastapi_app.dependency_overrides[get_storage_dir] = lambda: tmp_path
    yield client


def add_file(
    session: Session,
    user: User,
    name: str,
    *,
    at: datetime | None = None,
    concepts: list[str] | None = None,
    course: Course | None = None,
    origin: FileOrigin = FileOrigin.USER_UPLOAD,
    size: int = 1000,
    superseded_by: File | None = None,
    event: bool = True,
) -> File:
    """파일 한 개. 분류 안 된 파일이면 자동 분류 기록(과목 제안 없음)을 함께 남긴다(실제 올리기와 같은 꼴)."""
    f = File(user_id=user.id, origin=origin, filename=name, size_bytes=size, source=Source.MANUAL,
             course_id=course.id if course else None, created_at=at or T0,
             superseded_by_id=superseded_by.id if superseded_by else None)
    session.add(f)
    session.flush()
    session.add(FileText(file_id=f.id, method="text", text=" ".join(concepts or []), char_count=10,
                         concepts=list(concepts or []), concepts_method=CONCEPTS_VERSION))
    if event and course is None and origin == FileOrigin.USER_UPLOAD:
        e = record_classification(session, user_id=user.id, method=ClassificationMethod.RULE_SIMILARITY, file_id=f.id,
                                  confidence=0.0)
        e.created_at = at or T0
    session.commit()
    return f


def lecture(session: Session, user: User, name: str) -> Course:
    c = Course(user_id=user.id, source=Source.CANVAS, external_id=name, name=name)
    session.add(c)
    session.commit()
    return c


def other_user(session: Session) -> User:
    u = User(display_name="다른학생", email="other@example.com", password_hash="x")
    session.add(u)
    session.commit()
    return u


def hours(n: float) -> datetime:
    return T0 + timedelta(hours=n)


# ---------------------------------------------------------------------------
# 낱말 뽑기
# ---------------------------------------------------------------------------


def test_name_terms() -> None:
    assert set(name_terms("캡스톤_회의록_1.pdf")) == {"캡스톤", "회의록"}
    assert name_terms("IMG_0001.jpg") == {}  # 흔한 이름은 근거가 아니다
    assert name_terms("최종_수정본(2).docx") == {}
    assert set(name_terms("CapstoneMeeting_v2.docx")) == {"capstone", "meeting"}
    assert name_terms("CapstoneMeeting_v2.docx")["capstone"] == "Capstone"  # 보이는 꼴은 원래 꼴


def test_group_key_is_order_free() -> None:
    a, b, c = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    assert group_key([a, b, c]) == group_key([c, a, b])
    assert group_key([a, b]) != group_key([a, b, c])


# ---------------------------------------------------------------------------
# 묶음이 생기는 경우
# ---------------------------------------------------------------------------


def test_name_group_with_reason_and_names(session: Session, user: User) -> None:
    files = [add_file(session, user, n, at=hours(i * 24)) for i, n in
             enumerate(["캡스톤_회의록_1.pdf", "캡스톤_회의록_2.pdf", "캡스톤_발표.pptx", "캡스톤 중간보고.hwp"])]
    add_file(session, user, "여행 사진 모음.zip", at=hours(5))
    add_file(session, user, "가계부.xlsx", at=hours(30))
    result = suggest_groups(session, user.id)
    assert result.pool == 6
    [g] = result.groups
    assert {f.id for f in g.files} == {f.id for f in files}
    assert g.basis == "name"
    assert g.reason == "파일 이름에 '캡스톤'이 공통"  # 하루씩 떨어져 올려 '같은 때 올림'은 붙지 않는다
    assert g.names[0] == "캡스톤"
    assert g.key == group_key(f.id for f in files)
    assert all("캡스톤" in f.why for f in g.files)


def test_name_prefix_and_same_session(session: Session, user: User) -> None:
    """붙여 쓴 이름(캡스톤회의록)도 다른 파일의 낱말(캡스톤)로 시작하면 묶는다. 10분 안에 이어 올리면 '같은 때 올림'."""
    names = ["캡스톤_발표.pptx", "캡스톤회의록.docx", "캡스톤_예산.xlsx"]
    for i, n in enumerate(names):
        add_file(session, user, n, at=T0 + timedelta(minutes=3 * i))
    [g] = suggest_groups(session, user.id).groups
    assert len(g.files) == 3
    assert g.reason == "파일 이름에 '캡스톤'이 공통, 같은 때 올림"


def test_concept_group(session: Session, user: User) -> None:
    """이름은 제각각이어도 본문 개념 두 개가 공통이면 묶는다."""
    for i, (n, cs) in enumerate([("a1.pdf", ["스택", "큐", "재귀"]), ("scan_003.pdf", ["스택", "큐", "트리"]),
                                 ("untitled.pdf", ["큐", "스택", "그래프"])]):
        add_file(session, user, n, at=hours(i * 30), concepts=cs)
    [g] = suggest_groups(session, user.id).groups
    assert g.basis == "concepts"
    assert g.reason == "개념 스택·큐가 공통"
    assert g.names == ["스택·큐"]


def test_session_plus_one_concept(session: Session, user: User) -> None:
    """같은 때 올렸고 개념 하나가 공통인 파일 3개."""
    for i, (n, cs) in enumerate([("p1.png", ["블록체인"]), ("p2.pdf", ["블록체인", "합의"]), ("p3.pdf", ["블록체인", "지갑"])]):
        add_file(session, user, n, at=T0 + timedelta(minutes=i), concepts=cs)
    [g] = suggest_groups(session, user.id).groups
    assert g.basis == "session"
    assert g.reason == "같은 때 올림, 개념 블록체인이 공통"
    assert g.names == ["블록체인"]


def test_extension_adds_related_file(session: Session, user: User) -> None:
    """이름 묶음을 고른 뒤, 이름은 달라도 묶음 파일 절반 이상과 관련 있는 파일(같은 때 올림 + 개념 하나)을 더한다."""
    for i, (n, cs) in enumerate([("로봇팔_회의록.docx", ["서보모터"]), ("로봇팔_설계.pdf", ["서보모터"]),
                                 ("로봇팔_발표.pptx", ["토크"])]):
        add_file(session, user, n, at=T0 + timedelta(minutes=2 * i), concepts=cs)
    extra = add_file(session, user, "final_v3.pdf", at=T0 + timedelta(minutes=6), concepts=["서보모터"])
    lone = add_file(session, user, "final_v4.pdf", at=hours(50), concepts=["서보모터"])  # 다른 때 올림: 개념 하나로는 부족
    [g] = suggest_groups(session, user.id).groups
    assert g.basis == "name"
    ids = {f.id for f in g.files}
    assert extra.id in ids and lone.id not in ids and len(ids) == 4
    assert g.reason == "파일 이름에 '로봇팔'이 공통(4개 중 3개), 개념 서보모터가 공통(4개 중 3개), 같은 때 올림"


# ---------------------------------------------------------------------------
# 묶음이 안 생기는 경우
# ---------------------------------------------------------------------------


def test_two_files_only_no_group(session: Session, user: User) -> None:
    add_file(session, user, "캡스톤_회의록.pdf", at=hours(0))
    add_file(session, user, "캡스톤_발표.pptx", at=hours(30))
    assert suggest_groups(session, user.id).groups == []


def test_unrelated_files_no_group(session: Session, user: User) -> None:
    for i, (n, cs) in enumerate([("여행계획.docx", ["항공권"]), ("가계부.xlsx", ["지출"]), ("독후감.hwp", ["소설"]),
                                 ("레시피.pdf", ["요리"])]):
        add_file(session, user, n, at=hours(i * 30), concepts=cs)
    assert suggest_groups(session, user.id).groups == []


def test_generic_names_no_group(session: Session, user: User) -> None:
    """흔한 파일 이름(스캔, 최종, IMG)만 같으면 묶지 않는다."""
    for i, n in enumerate(["스캔_001.pdf", "스캔_002.pdf", "스캔_003.pdf", "IMG_1.jpg", "IMG_2.jpg", "IMG_3.jpg",
                           "최종.docx", "최종(1).docx", "최종(2).docx"]):
        add_file(session, user, n, at=hours(i * 30))
    assert suggest_groups(session, user.id).groups == []


def test_word_in_existing_course_name_not_used(session: Session, user: User) -> None:
    """이미 있는 과목 이름에 든 낱말(캡스톤 ⊂ 캡스톤디자인(1))로는 새 프로젝트를 제안하지 않는다(과목이 겹침)."""
    lecture(session, user, "캡스톤디자인(1) 01분반")
    for i, n in enumerate(["캡스톤_회의록_1.pdf", "캡스톤_회의록_2.pdf", "캡스톤_발표.pptx"]):
        add_file(session, user, n, at=hours(i * 30))
    groups = suggest_groups(session, user.id).groups
    assert all("캡스톤" not in g.reason for g in groups)
    # 회의록은 둘뿐이라 묶음이 되지 않는다
    assert groups == []


def test_word_common_across_courses_not_used(session: Session, user: User) -> None:
    """이미 분류된 파일에서 두 과목 이상에 나오는 낱말(시안)은 흔한 말로 본다."""
    a, b = lecture(session, user, "운영체제"), lecture(session, user, "컴퓨터그래픽스")
    add_file(session, user, "시안_스케줄링.pdf", course=a)
    add_file(session, user, "시안_셰이더.pdf", course=b)
    for i, n in enumerate(["시안_1.png", "시안_2.png", "시안_3.png"]):
        add_file(session, user, n, at=hours(i * 30))
    assert suggest_groups(session, user.id).groups == []


# ---------------------------------------------------------------------------
# 대상에서 빼는 파일
# ---------------------------------------------------------------------------


def test_excluded_files(session: Session, user: User) -> None:
    course = lecture(session, user, "이산수학")
    keep = [add_file(session, user, "동아리_회의록.pdf", at=hours(0)), add_file(session, user, "동아리_예산.xlsx", at=hours(30))]
    add_file(session, user, "동아리_포스터.png", at=hours(60), course=course)  # 과목 있음
    add_file(session, user, "동아리_명단.xlsx", at=hours(70), superseded_by=keep[0])  # 옛 판
    add_file(session, user, "~$동아리_계획.docx", at=hours(80))  # 오피스 잠금 파일(거르기 규칙)
    add_file(session, user, "동아리_계획.bak", at=hours(90))  # 자동 백업(거르기 규칙)
    add_file(session, user, "동아리_빈파일.txt", at=hours(95), size=0)  # 빈 파일
    add_file(session, user, "동아리_제출.pdf", at=hours(97), origin=FileOrigin.LMS_SUBMISSION)  # eClass 제출물
    gone = add_file(session, user, "동아리_사진.jpg", at=hours(99))
    session.delete(gone)  # 지운 파일(행이 없어짐)
    session.commit()
    result = suggest_groups(session, user.id)
    assert result.pool == 2
    assert result.groups == []
    # 하나 더 올리면 그 셋만 묶인다
    third = add_file(session, user, "동아리_발표.pptx", at=hours(120))
    [g] = suggest_groups(session, user.id).groups
    assert {f.id for f in g.files} == {keep[0].id, keep[1].id, third.id}


def test_other_users_files_not_mixed(session: Session, user: User) -> None:
    other = other_user(session)
    add_file(session, user, "캡스톤_회의록.pdf", at=hours(0))
    add_file(session, user, "캡스톤_발표.pptx", at=hours(30))
    add_file(session, other, "캡스톤_예산.xlsx", at=hours(60))
    assert suggest_groups(session, user.id).groups == []


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------


def _capstone(session: Session, user: User) -> list[File]:
    return [add_file(session, user, n, at=hours(i * 24)) for i, n in
            enumerate(["캡스톤_회의록_1.pdf", "캡스톤_회의록_2.pdf", "캡스톤_발표.pptx"])]


def test_get_suggestions_api(api: TestClient, session: Session, user: User) -> None:
    files = _capstone(session, user)
    body = api.get("/api/group-suggestions").json()
    assert body["min_files"] == 3 and body["pool"] == 3
    [g] = body["groups"]
    assert g["reason"] == "파일 이름에 '캡스톤'이 공통" and g["names"][0] == "캡스톤"
    assert {f["id"] for f in g["files"]} == {str(f.id) for f in files}
    assert session.scalar(sa.select(sa.func.count()).select_from(Project)) == 0  # 고르기 전에는 아무것도 만들지 않는다


def test_create_project_moves_files_in_one_request(api: TestClient, session: Session, user: User) -> None:
    files = _capstone(session, user)
    events_before = session.scalar(sa.select(sa.func.count()).select_from(ClassificationEvent))
    res = api.post("/api/group-suggestions/project",
                   json={"title": "  캡스톤 프로젝트 ", "file_ids": [str(f.id) for f in files[:2]], "removed_count": 1})
    assert res.status_code == 201, res.text
    out = res.json()
    assert out["title"] == "캡스톤 프로젝트" and out["moved"] == 2
    course = session.get(Course, uuid.UUID(out["course_id"]))
    assert course is not None and course.kind == CourseKind.PROJECT and course.name == "캡스톤 프로젝트"
    assert course.project_scope == ProjectScope.SCHOOL  # 기본 규칙: 팀 프로젝트는 학교
    project = session.get(Project, uuid.UUID(out["project_id"]))
    assert project is not None and project.course_id == course.id
    for f in files[:2]:
        session.refresh(f)
        assert f.course_id == course.id and f.week_no is None and f.term_id is None
    session.refresh(files[2])
    assert files[2].course_id is None  # 뺀 파일은 그대로
    # 분류 기록: 새 행을 만들지 않고, 원래 자동 분류 기록에 사용자가 정한 값을 남긴다
    assert session.scalar(sa.select(sa.func.count()).select_from(ClassificationEvent)) == events_before
    for f in files[:2]:
        e = session.scalars(sa.select(ClassificationEvent).where(ClassificationEvent.file_id == f.id)).one()
        assert e.final_course_id == course.id and e.decided_at is not None and e.accepted is False
        assert e.suggested_course_id is None
    log = session.scalars(sa.select(EventLog).where(EventLog.name == "classify.group_project_created")).one()
    assert log.props == {"files": 2, "removed": 1, "scope": "SCHOOL"}
    # 만든 뒤에는 남은 파일 하나뿐이라 제안이 없다
    assert api.get("/api/group-suggestions").json()["groups"] == []
    # 프로젝트 목록과 과목 화면에서 보인다
    assert any(p["course_id"] == str(course.id) for p in api.get("/api/projects").json())
    assert {f["id"] for f in api.get(f"/api/files?course_id={course.id}").json()} == {str(f.id) for f in files[:2]}


def test_create_rejects_other_users_file(api: TestClient, session: Session, user: User) -> None:
    files = _capstone(session, user)
    other = other_user(session)
    theirs = add_file(session, other, "남의_파일.pdf")
    courses_before = session.scalar(sa.select(sa.func.count()).select_from(Course))
    res = api.post("/api/group-suggestions/project",
                   json={"title": "캡스톤", "file_ids": [str(files[0].id), str(theirs.id)]})
    assert res.status_code == 404
    assert res.json()["detail"]["message"] == "파일을 찾을 수 없습니다"
    assert session.scalar(sa.select(sa.func.count()).select_from(Project)) == 0
    assert session.scalar(sa.select(sa.func.count()).select_from(Course)) == courses_before
    session.refresh(files[0])
    session.refresh(theirs)
    assert files[0].course_id is None and theirs.course_id is None


def test_create_rejects_already_classified(api: TestClient, session: Session, user: User) -> None:
    files = _capstone(session, user)
    course = lecture(session, user, "이산수학")
    files[1].course_id = course.id
    session.commit()
    res = api.post("/api/group-suggestions/project", json={"title": "캡스톤", "file_ids": [str(f.id) for f in files]})
    assert res.status_code == 409
    assert session.scalar(sa.select(sa.func.count()).select_from(Project)) == 0


def test_create_validates_input(api: TestClient, session: Session, user: User) -> None:
    files = _capstone(session, user)
    assert api.post("/api/group-suggestions/project", json={"title": "   ", "file_ids": [str(files[0].id)]}).status_code == 400
    assert api.post("/api/group-suggestions/project", json={"title": "캡스톤", "file_ids": []}).status_code == 422
    assert session.scalar(sa.select(sa.func.count()).select_from(Project)) == 0


def test_create_is_one_transaction(api: TestClient, session: Session, user: User, monkeypatch: pytest.MonkeyPatch) -> None:
    """두 번째 파일을 옮기다 실패하면 프로젝트·과목도, 첫 파일 이동도 남지 않는다."""
    files = _capstone(session, user)
    real = group_suggest.apply_correction
    calls = {"n": 0}

    def flaky(*args: object, **kwargs: object) -> object:
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("옮기다 실패(시험)")
        return real(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(group_suggest, "apply_correction", flaky)
    with pytest.raises(RuntimeError):
        api.post("/api/group-suggestions/project", json={"title": "캡스톤", "file_ids": [str(f.id) for f in files]})
    assert calls["n"] == 2
    assert session.scalar(sa.select(sa.func.count()).select_from(Project)) == 0
    assert session.scalar(sa.select(sa.func.count()).select_from(Course).where(Course.kind == CourseKind.PROJECT)) == 0
    for f in files:
        session.refresh(f)
        assert f.course_id is None
    assert all(e.decided_at is None for e in session.scalars(sa.select(ClassificationEvent)).all())


def test_requires_login(anon_client: TestClient) -> None:
    assert anon_client.get("/api/group-suggestions").status_code == 401
    assert anon_client.post("/api/group-suggestions/project", json={"title": "a", "file_ids": [str(uuid.uuid4())]}).status_code == 401


# ---------------------------------------------------------------------------
# 지표: 자동 분류 정확도에 섞이지 않는지
# ---------------------------------------------------------------------------


def test_metrics_count_as_user_decided_not_auto(api: TestClient, session: Session, user: User) -> None:
    """만들기로 옮긴 파일은 '자동 분류가 못 넣어 사용자가 넣은 파일'(고침)로 센다. 자동 분류가 맞힌 것(확정)으로
    세지 않고, 새 기록으로 분모를 늘리지도 않는다. 화면의 '옮기기'로 하나씩 넣은 경우와 숫자가 같다."""
    course = lecture(session, user, "이산수학")
    hit = add_file(session, user, "이산수학_필기.pdf", event=False, course=course)
    e = record_classification(session, user_id=user.id, method=ClassificationMethod.RULE_SIMILARITY, file_id=hit.id,
                              suggested_course_id=course.id, confidence=0.9)
    session.commit()
    files = _capstone(session, user)
    before = classification_summary(session, user.id)
    assert before["total"] == 4 and before["auto_classified"] == 1 and before["corrected"] == 0
    res = api.post("/api/group-suggestions/project", json={"title": "캡스톤", "file_ids": [str(f.id) for f in files]})
    assert res.status_code == 201
    after = classification_summary(session, user.id)
    assert after["total"] == 4  # 분모 그대로
    assert after["auto_classified"] == 1  # 자동으로 과목을 제안한 파일 수 그대로(새 프로젝트를 자동 제안으로 세지 않음)
    assert after["confirmed"] == 0  # 맞힌 것으로 세지 않음
    assert after["corrected"] == 3 and after["decided"] == 3
    # 관리자 지표(서비스 전체)도 같은 기준
    m = classification_metric(session, T0 - timedelta(days=1), T0 + timedelta(days=30), scope="all")
    assert m.total.files == 4 and m.total.auto_classified == 1 and m.total.confirmed == 0 and m.total.corrected == 3
    assert e.accepted is None  # 다른 파일 기록은 건드리지 않는다


def test_metrics_same_as_manual_move(api: TestClient, session: Session, user: User) -> None:
    """같은 파일 셋을 화면의 '옮기기'(PATCH /api/files/{id})로 하나씩 넣은 경우와 지표가 같다."""
    files = _capstone(session, user)
    project = api.post("/api/projects", json={"title": "손으로 만든 캡스톤"}).json()
    for f in files:
        assert api.patch(f"/api/files/{f.id}", json={"course_id": project["course_id"]}).status_code == 200
    manual = classification_summary(session, user.id)
    for f in files:
        f.course_id = None
        for ev in session.scalars(sa.select(ClassificationEvent).where(ClassificationEvent.file_id == f.id)):
            ev.final_course_id, ev.final_week, ev.accepted, ev.decided_at = None, None, None, None
    session.commit()
    assert api.post("/api/group-suggestions/project",
                    json={"title": "캡스톤", "file_ids": [str(f.id) for f in files]}).status_code == 201
    assert classification_summary(session, user.id) == manual


# ---------------------------------------------------------------------------
# 실제 올리기에서 이어지는지
# ---------------------------------------------------------------------------


def test_after_real_upload(api: TestClient, session: Session, user: User) -> None:
    """과목이 하나도 없는 사용자가 올린 파일 셋(분류 안 됨) → 제안 → 만들기 → 다음 올리기는 그 프로젝트로."""
    up = api.post("/api/files", files=[
        ("files", ("드론동아리_회의록_1.txt", "드론 비행 제어 회의".encode(), "text/plain")),
        ("files", ("드론동아리_회의록_2.txt", "드론 부품 예산 회의".encode(), "text/plain")),
        ("files", ("드론동아리_발표.txt", "드론 비행 시연 발표".encode(), "text/plain")),
    ])
    assert up.status_code == 201, up.text
    assert all(r["file"]["course_id"] is None for r in up.json()["results"])
    [g] = api.get("/api/group-suggestions").json()["groups"]
    assert g["names"][0] == "드론동아리"
    res = api.post("/api/group-suggestions/project", json={"title": g["names"][0], "file_ids": [f["id"] for f in g["files"]]})
    assert res.status_code == 201, res.text
    nxt = api.post("/api/files", files=[("files", ("드론동아리_결과보고.txt", "드론 비행 결과".encode(), "text/plain"))])
    assert nxt.json()["results"][0]["file"]["course_id"] == res.json()["course_id"]


def _raw_text_files(session: Session, user: User) -> None:
    """개념을 아직 뽑지 않은 파일 셋(본문만 있음). 이름은 제각각이고 본문에 스택·해시가 공통."""
    for i, n in enumerate(["a1.txt", "b2.txt", "c3.txt"]):
        f = File(user_id=user.id, origin=FileOrigin.USER_UPLOAD, filename=n, size_bytes=100, source=Source.MANUAL,
                 created_at=hours(i * 30))
        session.add(f)
        session.flush()
        text = "스택 스택 스택 해시 해시 해시 " + ["재귀 재귀", "트리 트리", "그래프 그래프"][i]
        session.add(FileText(file_id=f.id, method="text", text=text, char_count=len(text)))
    session.commit()


def test_concepts_filled_when_small(session: Session, user: User) -> None:
    _raw_text_files(session, user)
    result = suggest_groups(session, user.id)
    assert result.concepts == "filled"
    [g] = result.groups
    assert g.reason == "개념 스택·해시가 공통"
    assert suggest_groups(session, user.id).concepts == "ready"  # 저장했으므로 다음에는 다시 뽑지 않는다


def test_concepts_skipped_when_text_too_long(session: Session, user: User, monkeypatch: pytest.MonkeyPatch) -> None:
    """본문 합이 상한을 넘으면 개념을 뽑지 않는다(제안을 여는 데 오래 걸리지 않게). 이름·올린 때 근거만 쓴다."""
    monkeypatch.setattr(group_suggest, "CONCEPT_FILL_CHARS", 10)
    _raw_text_files(session, user)
    result = suggest_groups(session, user.id)
    assert result.concepts == "skipped" and result.groups == []
    assert all(ft.concepts is None for ft in session.scalars(sa.select(FileText)).all())


# ---------------------------------------------------------------------------
# 계산 시간
# ---------------------------------------------------------------------------


def test_speed_500_files(session: Session, user: User) -> None:
    """파일 500개(분류 안 된 300개 + 과목 10개에 든 200개). 개념은 이미 뽑아 둔 상태. 실측은 docs에 적는다."""
    courses = [lecture(session, user, f"과목{i}") for i in range(10)]
    vocab = [f"개념{i}" for i in range(120)]
    for i in range(200):
        session.add(File(user_id=user.id, origin=FileOrigin.USER_UPLOAD, filename=f"필기_{i}_주제{i % 37}.pdf",
                         size_bytes=1000, source=Source.MANUAL, course_id=courses[i % 10].id, created_at=hours(i)))
    session.flush()
    for i in range(300):
        topic = ["로봇", "드론", "웹진", "봉사", "창업", "번역"][i % 6] if i < 120 else f"메모{i}"
        f = File(user_id=user.id, origin=FileOrigin.USER_UPLOAD, filename=f"{topic}_{i}.pdf", size_bytes=1000,
                 source=Source.MANUAL, created_at=hours(i * 0.7))
        session.add(f)
        session.flush()
        cs = [vocab[(i * 7 + k * 13) % len(vocab)] for k in range(6)]
        session.add(FileText(file_id=f.id, method="text", text="", char_count=0, concepts=cs, concepts_method=CONCEPTS_VERSION))
    session.commit()
    started = time.perf_counter()
    result = suggest_groups(session, user.id)
    took = time.perf_counter() - started
    assert result.pool == 300
    assert {g.names[0] for g in result.groups} >= {"로봇", "드론", "웹진", "봉사", "창업", "번역"}
    assert took < 3.0, f"{took:.2f}s"


def test_create_collection_from_group(api: TestClient, session: Session, user: User) -> None:
    """11/29 묶음으로 모음 만들기: 프로젝트와 같은 검사·분류 기록, 종류와 이름 겹침 확인."""
    files = _capstone(session, user)
    res = api.post("/api/group-suggestions/collection",
                   json={"title": " 캡스톤  자료 ", "file_ids": [str(f.id) for f in files], "type": "STUDY"})
    assert res.status_code == 201, res.text
    out = res.json()
    assert out["title"] == "캡스톤 자료" and out["moved"] == 3
    course = session.get(Course, uuid.UUID(out["course_id"]))
    assert course is not None and course.kind == CourseKind.COLLECTION and str(course.collection_type) == "STUDY"
    for f in files:
        session.refresh(f)
        assert f.course_id == course.id and f.week_no is None
        e = session.scalars(sa.select(ClassificationEvent).where(ClassificationEvent.file_id == f.id)).one()
        assert e.final_course_id == course.id and e.accepted is False
    log = session.scalars(sa.select(EventLog).where(EventLog.name == "classify.group_collection_created")).one()
    assert log.props == {"files": 3, "removed": 0, "type": "STUDY"}
    assert session.scalar(sa.select(sa.func.count()).select_from(Project)) == 0
    assert [c["name"] for c in api.get("/api/terms").json()["collections"]] == ["캡스톤 자료"]

    # 같은 이름은 400(파일은 그대로), 이미 들어간 파일은 409
    fresh = add_file(session, user, "새_메모.txt", at=hours(100))
    dup = api.post("/api/group-suggestions/collection", json={"title": "캡스톤 자료", "file_ids": [str(fresh.id)]})
    assert dup.status_code == 400 and "같은 이름" in dup.json()["detail"]["message"]
    session.refresh(fresh)
    assert fresh.course_id is None
    again = api.post("/api/group-suggestions/collection", json={"title": "다른 이름", "file_ids": [str(files[0].id)]})
    assert again.status_code == 409
