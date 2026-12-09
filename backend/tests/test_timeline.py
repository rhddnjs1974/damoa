"""학기 타임라인(A안): app/domain/services/timeline.py, app/domain/curriculum.py, app/api/timeline.py,
과목 상세의 점수·제출 파일. 합성 데이터만(실제 과목·점수·파일 이름 아님)."""

from __future__ import annotations

import io
import uuid
import zipfile
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any, ClassVar

import httpx
import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.deps import get_adapter_factory
from app.api.timeline import get_curriculum
from app.config import settings
from app.domain.curriculum import CURRICULUM_PATH, CurriculumError, load_curriculum, parse_curriculum
from app.domain.models import (
    Assignment,
    Course,
    EventLog,
    File,
    FileOrigin,
    FileText,
    ModuleItem,
    ModuleItemKind,
    CourseModule,
    Season,
    Source,
    Submission,
    SubmissionFile,
    SubmissionState,
    SyncRun,
    SyncStatus,
    Term,
    User,
)
from app.domain.normalize import UNKNOWN_TERM_SORT_KEY
from app.domain.services.timeline import course_key, credit_of, find_gaps, term_label
from app.integrations.lms.base import (
    LmsAdapter,
    LmsAssignment,
    LmsAttachment,
    LmsAuthError,
    LmsCapability,
    LmsProvider,
    LmsSubmission,
)
from app.integrations.lms.base import SubmissionState as LmsState
from app.main import app as fastapi_app

ECLASS = httpx.URL(settings.CANVAS_BASE_URL.strip().rstrip("/"))


def _term(user: User, name: str, year: int | None, season: Season, start: datetime | None) -> Term:
    sort = UNKNOWN_TERM_SORT_KEY if year is None else year * 10 + {Season.SPRING: 1, Season.SUMMER: 2, Season.FALL: 3, Season.WINTER: 4}.get(season, 9)
    return Term(user_id=user.id, source=Source.CANVAS, external_id=f"t-{name}", name=name, year=year, season=season,
                sort_key=sort, start_at=start)


@pytest.fixture
def world(session: Session, user: User) -> dict[str, Any]:
    """2021-1, 2021-2, 2022 여름, (빈 기간), 2025-1, 2026-2(이번 학기), 기본 학기, 학기 없는 과목."""
    t = {
        "21-1": _term(user, "2021년 1학기", 2021, Season.SPRING, datetime(2021, 3, 1, tzinfo=UTC)),
        "21-2": _term(user, "2021년 2학기", 2021, Season.FALL, datetime(2021, 9, 1, tzinfo=UTC)),
        "22-s": _term(user, "2022년 여름학기", 2022, Season.SUMMER, datetime(2022, 6, 20, tzinfo=UTC)),
        "25-1": _term(user, "2025-1", 2025, Season.SPRING, datetime(2025, 3, 1, tzinfo=UTC)),
        "26-2": _term(user, "2026년 2학기", 2026, Season.FALL, datetime(2026, 9, 1, tzinfo=UTC)),
        "default": _term(user, "기본 학기", None, Season.OTHER, None),
    }
    session.add_all(t.values())
    session.flush()

    def course(key: str, term: str | None, name: str, *, section: str | None = None, code: str | None = "same",
               state: str | None = "available") -> Course:
        c = Course(user_id=user.id, term_id=t[term].id if term else None, source=Source.CANVAS, external_id=key,
                   name=name, section=section, course_code=name if code == "same" else code, lms_state=state)
        session.add(c)
        return c

    c = {
        "linalg": course("c-linalg", "21-1", "선형대수학 03분반", section="03분반"),
        "prog": course("c-prog", "21-1", "기초프로그래밍 02분반", section="02분반"),
        "safety": course("c-safety", "21-1", "2021 온라인 안전교육"),
        "logic": course("c-logic", "21-2", "논리회로 02분반", section="02분반"),
        "summer": course("c-summer", "22-s", "글쓰기 01분반", section="01분반"),
        "os": course("c-os", "25-1", "운영체제 01분반", section="01분반"),
        "ml": course("c-ml", "26-2", "머신러닝 01분반", section="01분반"),
        "orient": course("c-orient", "26-2", "생활관 오리엔테이션"),
        "basic": course("c-basic", "default", "예방교육"),
        "locked": course("c-locked", None, "과목 9999", code=None, state=None),
    }
    session.flush()

    # 선형대수학: 과제 3개(2개 제출·채점, 1개 미제출), 제출 파일 2개(하나는 본문 있음)
    a1 = Assignment(course_id=c["linalg"].id, source=Source.CANVAS, external_id="a1", title="행렬 곱 과제",
                    due_at=datetime(2021, 4, 1, tzinfo=UTC), points_possible=20, html_url=f"{ECLASS}/courses/1/assignments/1")
    a2 = Assignment(course_id=c["linalg"].id, source=Source.CANVAS, external_id="a2", title="고유값 과제",
                    due_at=datetime(2021, 5, 1, tzinfo=UTC), points_possible=10)
    a3 = Assignment(course_id=c["linalg"].id, source=Source.CANVAS, external_id="a3", title="기말 보고서",
                    due_at=datetime(2021, 6, 1, tzinfo=UTC), points_possible=30)
    session.add_all([a1, a2, a3])
    session.flush()
    s1 = Submission(assignment_id=a1.id, user_id=user.id, source=Source.CANVAS, external_id="s1",
                    state=SubmissionState.GRADED, submitted_at=datetime(2021, 3, 31, tzinfo=UTC), score=18, grade="18")
    s2 = Submission(assignment_id=a2.id, user_id=user.id, source=Source.CANVAS, external_id="s2",
                    state=SubmissionState.SUBMITTED, submitted_at=datetime(2021, 4, 30, tzinfo=UTC))
    s3 = Submission(assignment_id=a3.id, user_id=user.id, source=Source.CANVAS, external_id="s3",
                    state=SubmissionState.UNSUBMITTED, missing=True)
    session.add_all([s1, s2, s3])
    session.flush()
    f_pdf = File(user_id=user.id, origin=FileOrigin.LMS_SUBMISSION, source=Source.CANVAS, external_id="att-pdf",
                 filename="행렬곱.pdf", size_bytes=1000, course_id=c["linalg"].id, term_id=t["21-1"].id)
    f_cpp = File(user_id=user.id, origin=FileOrigin.LMS_SUBMISSION, source=Source.CANVAS, external_id="att-cpp",
                 filename="eigen.cpp", size_bytes=200, course_id=c["linalg"].id, term_id=t["21-1"].id)
    session.add_all([f_pdf, f_cpp])
    session.flush()
    session.add_all([
        SubmissionFile(submission_id=s1.id, file_id=f_pdf.id),
        SubmissionFile(submission_id=s2.id, file_id=f_cpp.id),
        FileText(file_id=f_pdf.id, method="pdf", text="행렬 A와 B의 곱을 구한다", char_count=14),
    ])
    module = CourseModule(course_id=c["linalg"].id, source=Source.CANVAS, external_id="m1", name="1주차", position=1, week_no=1)
    session.add(module)
    session.flush()
    session.add(ModuleItem(module_id=module.id, source=Source.CANVAS, external_id="i1", title="1주차 안내",
                           kind=ModuleItemKind.SUBHEADER, position=1, week_no=1, html_url=f"{ECLASS}/courses/1/modules/items/1"))
    # 동기화 기록: 선형대수학·머신러닝만 과제를 가져옴(나머지 지난 과목은 아직)
    session.add(SyncRun(user_id=user.id, status=SyncStatus.SUCCEEDED, details={"courses": [
        {"external_id": "c-linalg", "assignment_count": 3}, {"external_id": "c-ml", "assignment_count": 0},
    ]}))
    session.commit()
    return {"terms": t, "courses": c, "files": {"pdf": f_pdf, "cpp": f_cpp}}


# ---------- 계산 ----------


def test_term_labels_are_uniform(world: dict[str, Any]) -> None:
    t = world["terms"]
    assert term_label(t["22-s"]) == "2022년 여름 계절학기"
    assert term_label(t["25-1"]) == "2025년 1학기"  # 원문 "2025-1"
    assert term_label(t["default"]) == "기본 학기"
    assert term_label(None) == "학기 없음"


def test_gaps_count_only_missing_regular_semesters(user: User) -> None:
    def tm(y: int, s: Season) -> Term:
        term = _term(user, f"{y}-{s}", y, s, None)
        term.id = uuid.uuid4()
        return term

    gaps = find_gaps([tm(2021, Season.SPRING), tm(2021, Season.FALL), tm(2022, Season.SUMMER), tm(2025, Season.SPRING)])
    assert [(g.from_label, g.to_label, g.missing) for g in gaps] == [
        ("2022년 1학기", "2022년 1학기", 1),  # 2021년 2학기 → 2022년 여름 사이
        ("2022년 2학기", "2024년 2학기", 5),
    ]
    # 1학기 → (여름) → 2학기 → (겨울) → 다음 1학기: 빈 기간 없음
    assert find_gaps([tm(2021, Season.SPRING), tm(2021, Season.SUMMER), tm(2021, Season.FALL), tm(2021, Season.WINTER),
                      tm(2022, Season.SPRING)]) == []
    assert [g.missing for g in find_gaps([tm(2021, Season.SPRING), tm(2022, Season.SPRING)])] == [1]


def test_gap_year_is_the_year_of_its_first_missing_semester(user: User) -> None:
    """빈 기간의 연도 묶음은 앞뒤 학기가 아니라 첫 빠진 학기의 연도로 정한다(11/19 검토 18)."""

    def tm(y: int, s: Season) -> Term:
        term = _term(user, f"{y}-{s}", y, s, None)
        term.id = uuid.uuid4()
        return term

    def years(*terms: Term) -> list[tuple[str, int]]:
        return [(g.from_label, g.from_year) for g in find_gaps(list(terms))]

    # 2학기 휴학: 2023-1 → (2023년 2학기) → 2024-1. 빈 기간은 2023년
    assert years(tm(2023, Season.SPRING), tm(2024, Season.SPRING)) == [("2023년 2학기", 2023)]
    # 1학기 휴학: 2023-2 → (2024년 1학기) → 2024-2. 빈 기간은 2024년
    assert years(tm(2023, Season.FALL), tm(2024, Season.FALL)) == [("2024년 1학기", 2024)]
    # 겨울 계절학기 뒤: 2023 겨울 → (2024년 1학기) → 2024 여름
    assert years(tm(2023, Season.WINTER), tm(2024, Season.SUMMER)) == [("2024년 1학기", 2024)]
    # 여러 해에 걸치면 첫 칸의 연도
    assert years(tm(2022, Season.SPRING), tm(2025, Season.SPRING)) == [("2022년 2학기", 2022)]


def test_credit_rule_and_user_override(world: dict[str, Any]) -> None:
    c = world["courses"]
    assert credit_of(c["linalg"]) == (True, "rule")
    assert credit_of(c["safety"]) == (False, "rule")
    assert credit_of(c["locked"]) == (None, "unknown")
    c["safety"].is_credit = True
    assert credit_of(c["safety"]) == (True, "user")


def test_course_key_ignores_section_spacing_and_width() -> None:
    assert course_key("선형대수학 03분반") == course_key("선형 대수학") == "선형대수학"
    assert course_key("Linear Algebra (02분반)") == "linearalgebra"
    assert course_key("ＡＩ입문") == "ai입문"


# ---------- GET /api/timeline ----------


def test_timeline_orders_terms_marks_gap_current_and_undated(client: TestClient, world: dict[str, Any]) -> None:
    body = client.get("/api/timeline").json()
    kinds = [(e["kind"], e["term"]["label"] if e["term"] else e["gap"]["from_label"]) for e in body["entries"]]
    assert kinds == [
        ("term", "2021년 1학기"), ("term", "2021년 2학기"), ("gap", "2022년 1학기"), ("term", "2022년 여름 계절학기"),
        ("gap", "2022년 2학기"), ("term", "2025년 1학기"), ("gap", "2025년 2학기"), ("term", "2026년 2학기"),
    ]
    gap = body["entries"][4]["gap"]
    assert (gap["to_label"], gap["missing"]) == ("2024년 2학기", 5)
    # 빈 기간마다 첫 빠진 학기의 연도(화면의 연도 묶음)
    assert [e["gap"]["from_year"] for e in body["entries"] if e["gap"]] == [2022, 2022, 2025]
    terms = {e["term"]["label"]: e["term"] for e in body["entries"] if e["term"]}
    assert terms["2026년 2학기"]["is_current"] and not terms["2026년 2학기"]["is_past"]
    assert terms["2021년 1학기"]["is_past"] and terms["2025년 1학기"]["raw_name"] == "2025-1"
    assert [u["label"] for u in body["undated"]] == ["기본 학기", "학기 없음"]
    assert body["undated"][1]["courses"][0]["restricted"] is True
    assert body["first_label"] == "2021년 1학기" and body["course_count"] == 10
    assert body["credit_count"] == 6  # 분반이 붙은 과목
    linalg = next(x for x in terms["2021년 1학기"]["courses"] if x["name"].startswith("선형대수학"))
    assert (linalg["assignment_count"], linalg["submitted_count"], linalg["file_count"]) == (3, 2, 2)
    assert linalg["details_synced"] is True and linalg["is_credit"] is True
    assert body["needs_full_sync"] is True  # 기초프로그래밍 등 지난 과목은 과제를 아직 안 가져옴


def test_credit_patch_overrides_and_resets(client: TestClient, world: dict[str, Any]) -> None:
    cid = world["courses"]["safety"].id
    assert client.patch(f"/api/courses/{cid}/credit", json={"is_credit": True}).json() == {"is_credit": True, "credit_by": "user"}
    assert client.get("/api/timeline").json()["credit_count"] == 7
    assert client.patch(f"/api/courses/{cid}/credit", json={"is_credit": None}).json() == {"is_credit": False, "credit_by": "rule"}
    other = uuid.uuid4()
    assert client.patch(f"/api/courses/{other}/credit", json={"is_credit": True}).status_code == 404


def test_timeline_needs_login(anon_client: TestClient) -> None:
    assert anon_client.get("/api/timeline").status_code == 401
    assert anon_client.post("/api/reuse", json={"kind": "course", "id": str(uuid.uuid4())}).status_code == 401


# ---------- 과목 상세: 점수와 과제별 제출 파일 ----------


def test_course_detail_shows_scores_and_files_under_assignments(client: TestClient, world: dict[str, Any]) -> None:
    body = client.get(f"/api/courses/{world['courses']['linalg'].id}").json()
    assert body["term_label"] == "2021년 1학기" and body["is_past"] is True and body["is_credit"] is True
    first = body["assignments"][0]
    assert (first["title"], first["score"], first["points_possible"]) == ("행렬 곱 과제", 18, 20)
    assert [f["filename"] for f in first["files"]] == ["행렬곱.pdf"]
    assert body["assignments"][2]["missing"] is True and body["assignments"][2]["files"] == []
    assert body["unweeked_files"] == [] and body["upload_count"] == 0  # 제출 파일은 과제 아래에만
    assert body["weeks"][0]["items"][0]["html_url"].endswith("/modules/items/1")


# ---------- 미리보기와 eClass 새 주소 ----------


class StubAdapter(LmsAdapter):
    provider: ClassVar[LmsProvider] = LmsProvider.CANVAS
    capabilities: ClassVar[frozenset[LmsCapability]] = frozenset({LmsCapability.ASSIGNMENTS})

    def __init__(self, attachments: list[LmsAttachment], payload: dict[str, bytes], error: Exception | None = None):
        self.attachments, self.payload, self.error = attachments, payload, error
        self.calls: list[str] = []
        self.closed = False

    def get_current_user(self):  # pragma: no cover - 쓰지 않음
        raise NotImplementedError

    def list_courses(self):  # pragma: no cover
        raise NotImplementedError

    def list_modules(self, course_external_id: str):  # pragma: no cover
        raise NotImplementedError

    def list_todo(self):  # pragma: no cover
        raise NotImplementedError

    def list_assignments(self, course_external_id: str) -> list[LmsAssignment]:
        self.calls.append(f"assignments:{course_external_id}")
        if self.error is not None:
            raise self.error
        sub = LmsSubmission("s", "a", LmsState.SUBMITTED, attachments=tuple(self.attachments))
        return [LmsAssignment("a-other", course_external_id, "다른 과제"), LmsAssignment("a", course_external_id, "과제", submission=sub)]

    def download_attachment(self, attachment: LmsAttachment) -> bytes:
        self.calls.append(f"download:{attachment.external_id}")
        return self.payload[attachment.external_id]

    def close(self) -> None:
        self.closed = True


class Stubs(list[StubAdapter]):
    """만든 가짜 어댑터 목록. set()으로 다음에 만들 어댑터의 첨부·내용·오류를 바꾼다."""

    def __init__(self) -> None:
        super().__init__()
        self.current: dict[str, Any] = {"atts": [], "payload": {}, "error": None}

    def set(self, **kw: Any) -> None:
        self.current.update(kw)


@pytest.fixture
def stub(world: dict[str, Any]) -> Iterator[Stubs]:
    made = Stubs()

    def factory(connection: Any) -> StubAdapter:
        adapter = StubAdapter(made.current["atts"], made.current["payload"], made.current["error"])
        made.append(adapter)
        return adapter

    fastapi_app.dependency_overrides[get_adapter_factory] = lambda: factory
    yield made
    fastapi_app.dependency_overrides.pop(get_adapter_factory, None)


def _att(ext: str, name: str, size: int, host: str | None = None) -> LmsAttachment:
    return LmsAttachment(ext, name, size_bytes=size, download_url=f"https://{host or ECLASS.host}/files/{ext}/download?verifier=v")


def test_preview_uses_stored_text_without_calling_eclass(client: TestClient, world: dict[str, Any], stub: Any) -> None:
    body = client.get(f"/api/files/{world['files']['pdf'].id}/preview").json()
    assert (body["kind"], body["source"], body["text"]) == ("text", "stored", "행렬 A와 B의 곱을 구한다")
    assert body["assignment_title"] == "행렬 곱 과제" and body["open_url"].endswith("/eclass")
    assert stub == []  # eClass를 부르지 않음


def test_preview_fetches_small_code_file_from_eclass_and_keeps_nothing(
    client: TestClient, session: Session, world: dict[str, Any], stub: Any
) -> None:
    code = "// 고유값 계산\nint main() { return 0; }\n".encode("cp949")
    stub.set(atts=[_att("att-cpp", "eigen.cpp", len(code))], payload={"att-cpp": code})
    body = client.get(f"/api/files/{world['files']['cpp'].id}/preview").json()
    assert body["kind"] == "code" and body["source"] == "eclass" and body["text"].startswith("// 고유값 계산")
    assert stub[0].calls == ["assignments:c-linalg", "download:att-cpp"] and stub[0].closed
    assert session.scalar(sa.select(sa.func.count()).select_from(FileText)) == 1  # 저장하지 않음
    assert world["files"]["cpp"].storage_key is None


def test_preview_lists_zip_entries_with_korean_names(
    client: TestClient, session: Session, user: User, world: dict[str, Any], stub: Any
) -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        info = zipfile.ZipInfo("보고서/main.c")
        zf.writestr(info, "int main(){}")
        zf.writestr("readme.txt", "x")
    data = buf.getvalue()
    z = File(user_id=user.id, origin=FileOrigin.LMS_SUBMISSION, source=Source.CANVAS, external_id="att-zip",
             filename="과제.zip", size_bytes=len(data), course_id=world["courses"]["linalg"].id)
    session.add(z)
    session.commit()
    stub.set(atts=[_att("att-zip", "과제.zip", len(data))], payload={"att-zip": data})
    body = client.get(f"/api/files/{z.id}/preview").json()
    assert body["kind"] == "zip" and body["zip_total"] == 2
    assert [e["name"] for e in body["zip_entries"]] == ["보고서/main.c", "readme.txt"]


def test_preview_refuses_big_or_unknown_files_without_download(
    client: TestClient, session: Session, user: User, world: dict[str, Any], stub: Any
) -> None:
    course_id = world["courses"]["linalg"].id
    big = File(user_id=user.id, origin=FileOrigin.LMS_SUBMISSION, source=Source.CANVAS, external_id="att-big",
               filename="big.py", size_bytes=5 * 1024 * 1024, course_id=course_id)
    video = File(user_id=user.id, origin=FileOrigin.LMS_SUBMISSION, source=Source.CANVAS, external_id="att-mp4",
                 filename="발표.mp4", size_bytes=100, course_id=course_id)
    photo = File(user_id=user.id, origin=FileOrigin.LMS_SUBMISSION, source=Source.CANVAS, external_id="att-jpg",
                 filename="사진.jpg", size_bytes=100, course_id=course_id)
    session.add_all([big, video, photo])
    session.commit()
    assert "1MB" in client.get(f"/api/files/{big.id}/preview").json()["message"]
    assert client.get(f"/api/files/{video.id}/preview").json()["kind"] == "none"
    pic = client.get(f"/api/files/{photo.id}/preview").json()
    assert pic["kind"] == "image" and pic["image_url"] == f"/api/files/{photo.id}/eclass"
    assert stub == []


def test_preview_errors_map_to_clear_statuses(client: TestClient, world: dict[str, Any], stub: Any) -> None:
    cpp = world["files"]["cpp"].id
    stub.set(atts=[], payload={}, error=LmsAuthError("만료"))
    res = client.get(f"/api/files/{cpp}/preview")
    assert res.status_code == 409 and "다시 연결" in res.json()["detail"]["message"]
    stub.set(error=None)  # 첨부가 eClass 목록에 없음
    assert client.get(f"/api/files/{cpp}/preview").status_code == 404
    assert all(a.closed for a in stub)


def test_eclass_redirect_goes_only_to_the_connected_host(client: TestClient, world: dict[str, Any], stub: Any) -> None:
    cpp = world["files"]["cpp"].id
    stub.set(atts=[_att("att-cpp", "eigen.cpp", 10)])
    res = client.get(f"/api/files/{cpp}/eclass", follow_redirects=False)
    assert res.status_code == 302 and httpx.URL(res.headers["location"]).host == ECLASS.host
    assert res.headers["cache-control"] == "no-store"
    stub.set(atts=[_att("att-cpp", "eigen.cpp", 10, host="evil.example.com")])
    assert client.get(f"/api/files/{cpp}/eclass", follow_redirects=False).status_code == 502


def test_upload_preview_and_foreign_files(client: TestClient, session: Session, user: User, world: dict[str, Any], stub: Any) -> None:
    mine = File(user_id=user.id, origin=FileOrigin.USER_UPLOAD, source=Source.MANUAL, filename="필기.txt",
                storage_key="uploads/ab/x.txt", course_id=world["courses"]["linalg"].id)
    other_user = User(display_name="남", email="other@example.com")
    session.add_all([mine, other_user])
    session.flush()
    foreign = File(user_id=other_user.id, origin=FileOrigin.LMS_SUBMISSION, source=Source.CANVAS, filename="x.cpp")
    session.add(foreign)
    session.flush()
    session.add(FileText(file_id=mine.id, method="text", text="내 필기 본문", char_count=6))
    session.commit()
    body = client.get(f"/api/files/{mine.id}/preview").json()
    assert (body["kind"], body["source"], body["open_url"]) == ("text", "upload", f"/api/files/{mine.id}/content")
    assert client.get(f"/api/files/{mine.id}/eclass").status_code == 404  # 올린 파일은 eClass 주소가 없음
    assert client.get(f"/api/files/{foreign.id}/preview").status_code == 404


# ---------- 교육과정표와 연관 과목 ----------

CATALOG = {
    "version": 1,
    "sources": [{"id": "sw", "title": "합성 교육과정", "where": "시험용", "entered_by": "시험", "entered_at": "2026-11-16"}],
    "aliases": {"선형대수학": ["선형대수"]},
    "links": [
        {"from": "선형대수", "to": "머신러닝", "type": "PREREQUISITE", "source": "sw", "note": "선수과목"},
        {"from": "머신러닝", "to": "운영체제", "type": "RELATED", "source": "sw"},
    ],
}


@pytest.fixture
def catalog() -> Iterator[None]:
    fastapi_app.dependency_overrides[get_curriculum] = lambda: parse_curriculum(CATALOG)
    yield
    fastapi_app.dependency_overrides.pop(get_curriculum, None)


def test_related_courses_follow_catalog_direction_and_show_past_work(
    client: TestClient, world: dict[str, Any], catalog: None
) -> None:
    c = world["courses"]
    body = client.get(f"/api/courses/{c['ml'].id}/related").json()
    assert body["catalog_links"] == 2 and body["in_catalog"] is True
    # 선수과목(표의 방향) + 방향 없는 '연관'은 실제로 먼저 들은 운영체제(2025-1)도 '앞'
    assert [r["name"] for r in body["earlier"]] == ["운영체제 01분반", "선형대수학 03분반"]
    linalg = body["earlier"][1]
    assert linalg["evidence"] == ["선수과목: 선형대수 → 머신러닝 · 합성 교육과정 (선수과목)"] and linalg["term_label"] == "2021년 1학기"
    assert [(a["title"], a["score"]) for a in linalg["assignments"]] == [("고유값 과제", None), ("행렬 곱 과제", 18)]
    back = client.get(f"/api/courses/{c['linalg'].id}/related").json()
    assert [(r["name"], r["is_current"]) for r in back["later"]] == [("머신러닝 01분반", True)]


def test_related_is_empty_until_catalog_is_filled(client: TestClient, world: dict[str, Any]) -> None:
    fastapi_app.dependency_overrides[get_curriculum] = lambda: parse_curriculum({"version": 1})
    try:
        body = client.get(f"/api/courses/{world['courses']['ml'].id}/related").json()
    finally:
        fastapi_app.dependency_overrides.pop(get_curriculum, None)
    assert body == {"catalog_links": 0, "in_catalog": False, "earlier": [], "later": [], "same": [], "current_term_year": 2026,
                    "overlap": []}


def test_curriculum_checker_collects_every_problem() -> None:
    bad = {
        "version": 1,
        "sources": [{"id": "sw", "title": "t", "where": "w", "entered_by": "e", "entered_at": "11/16"}],
        "links": [
            {"from": "자료구조", "to": "알고리즘", "type": "PREREQUISITE", "source": "nope"},
            {"from": "자료구조 01분반", "to": "자료 구조", "type": "RELATED", "source": "sw"},
            {"from": "자료구조", "to": "알고리즘", "type": "WRONG", "source": "sw"},
            {"from": "A", "to": "B", "type": "related", "source": "sw"},
            {"from": "B", "to": "A", "type": "RELATED", "source": "sw"},
        ],
    }
    with pytest.raises(CurriculumError) as err:
        parse_curriculum(bad)
    text = "\n".join(err.value.problems)
    for expected in ("entered_at", "source 'nope'", "같은 과목", "type은", "이미 있습니다"):
        assert expected in text
    assert len(err.value.problems) == 5


def test_the_committed_curriculum_file_passes() -> None:
    load_curriculum.cache_clear()
    assert load_curriculum(CURRICULUM_PATH) is not None


# ---------- 재사용 기록 ----------


def test_reuse_logs_only_past_term_material(client: TestClient, session: Session, world: dict[str, Any]) -> None:
    c, f = world["courses"], world["files"]
    assert client.post("/api/reuse", json={"kind": "course", "id": str(c["linalg"].id), "via": "timeline"}).status_code == 204
    assert client.post("/api/reuse", json={"kind": "file", "id": str(f["pdf"].id), "via": "course"}).status_code == 204
    client.post("/api/reuse", json={"kind": "course", "id": str(c["ml"].id)})  # 이번 학기: 남기지 않음
    client.post("/api/reuse", json={"kind": "course", "id": str(c["locked"].id)})  # 학기 모름: 남기지 않음
    rows = session.scalars(sa.select(EventLog).where(EventLog.name != "app.active").order_by(EventLog.created_at)).all()
    assert [r.name for r in rows] == ["reuse.open", "reuse.open"]
    assert rows[0].props == {"kind": "course", "via": "timeline", "term_year": 2021, "semesters_ago": 11,
                            "ref_id": str(c["linalg"].id)}
    assert rows[1].props["origin"] == "LMS_SUBMISSION"
    assert client.post("/api/reuse", json={"kind": "file", "id": str(uuid.uuid4())}).status_code == 404


# ---------- 11/16 검토에서 찾은 것 ----------


def test_graded_but_never_submitted_is_not_counted_as_handed_in(
    client: TestClient, session: Session, user: User, world: dict[str, Any], catalog: None
) -> None:
    linalg = world["courses"]["linalg"]
    a = Assignment(course_id=linalg.id, source=Source.CANVAS, external_id="a-zero", title="미제출 0점 처리",
                   due_at=datetime(2021, 6, 10, tzinfo=UTC), points_possible=10)
    session.add(a)
    session.flush()
    session.add(Submission(assignment_id=a.id, user_id=user.id, source=Source.CANVAS, external_id="s-zero",
                           state=SubmissionState.GRADED, score=0, missing=True))
    session.commit()
    chip = next(c for e in client.get("/api/timeline").json()["entries"] if e["term"]
                for c in e["term"]["courses"] if c["id"] == str(linalg.id))
    assert chip["submitted_count"] == 2  # 행렬 곱·고유값만
    detail = {x["title"]: x for x in client.get(f"/api/courses/{linalg.id}").json()["assignments"]}
    assert detail["미제출 0점 처리"]["submitted"] is False and detail["행렬 곱 과제"]["submitted"] is True
    rel = client.get(f"/api/courses/{world['courses']['ml'].id}/related").json()
    titles = [x["title"] for r in rel["earlier"] for x in r["assignments"]]
    assert "미제출 0점 처리" not in titles


def test_earlier_attempt_files_are_hidden_and_not_counted(
    client: TestClient, session: Session, user: User, world: dict[str, Any]
) -> None:
    linalg = world["courses"]["linalg"]
    old = File(user_id=user.id, origin=FileOrigin.LMS_SUBMISSION, source=Source.CANVAS, external_id="att-old",
               filename="이전 제출본.cpp", course_id=linalg.id, term_id=world["terms"]["21-1"].id)
    session.add(old)
    session.commit()  # 어느 제출물에도 붙지 않음(다시 제출 뒤 동기화가 연결을 뺀 상태)
    body = client.get(f"/api/courses/{linalg.id}").json()
    names = {f["filename"] for f in body["unweeked_files"]} | {f["filename"] for w in body["weeks"] for f in w["files"]}
    assert "이전 제출본.cpp" not in names
    chip = next(c for e in client.get("/api/timeline").json()["entries"] if e["term"]
                for c in e["term"]["courses"] if c["id"] == str(linalg.id))
    assert chip["file_count"] == 2


def test_alias_chains_are_rejected() -> None:
    bad = dict(CATALOG, aliases={"선형대수학": ["선형대수"], "선형대수": ["Linear Algebra"]})
    with pytest.raises(CurriculumError) as err:
        parse_curriculum(bad)
    assert "한 단계로만" in err.value.problems[0]


def test_gap_sits_right_before_the_next_term(client: TestClient, session: Session, user: User, world: dict[str, Any]) -> None:
    special = _term(user, "2022년 특별학기", 2022, Season.OTHER, datetime(2022, 8, 1, tzinfo=UTC))
    session.add(special)
    session.flush()
    session.add(Course(user_id=user.id, term_id=special.id, source=Source.CANVAS, external_id="c-special",
                       name="특강 01분반", course_code="특강 01분반", lms_state="available"))
    session.commit()
    order = [e["term"]["raw_name"] if e["term"] else "gap" for e in client.get("/api/timeline").json()["entries"]]
    assert order.index("2022년 특별학기") < order.index("2025-1") - 1  # 특별학기 → 빈 기간 → 2025-1
    assert order[order.index("2025-1") - 1] == "gap"


def test_undirected_relation_with_unknown_or_same_term_goes_to_same(
    client: TestClient, session: Session, user: User, world: dict[str, Any]
) -> None:
    catalog = {
        "version": 1,
        "sources": CATALOG["sources"],
        "links": [
            {"from": "머신러닝", "to": "예방교육", "type": "RELATED", "source": "sw"},
            {"from": "머신러닝", "to": "생활관 오리엔테이션", "type": "OVERLAP", "source": "sw"},
        ],
    }
    fastapi_app.dependency_overrides[get_curriculum] = lambda: parse_curriculum(catalog)
    try:
        body = client.get(f"/api/courses/{world['courses']['ml'].id}/related").json()
    finally:
        fastapi_app.dependency_overrides.pop(get_curriculum, None)
    assert body["earlier"] == [] and body["later"] == []
    assert sorted(r["name"] for r in body["same"]) == ["생활관 오리엔테이션", "예방교육"]


def test_course_blocked_after_it_was_known_does_not_ask_for_full_sync_forever(
    client: TestClient, session: Session, user: User, world: dict[str, Any]
) -> None:
    # 과제를 아직 안 가져온 지난 과목들이 모두 동기화 기록에 '접근 제한'으로 남은 경우
    pending = ["c-prog", "c-safety", "c-logic", "c-summer", "c-os"]
    session.add(SyncRun(user_id=user.id, status=SyncStatus.SUCCEEDED, details={"courses": [
        {"external_id": x, "access_restricted": True} for x in pending
    ]}))
    session.commit()
    body = client.get("/api/timeline").json()
    assert body["needs_full_sync"] is False
    prog = next(c for e in body["entries"] if e["term"] for c in e["term"]["courses"] if c["name"].startswith("기초"))
    assert prog["restricted"] is True
    assert client.get(f"/api/courses/{world['courses']['prog'].id}").json()["restricted"] is True


def test_blocked_course_and_browser_download_errors(client: TestClient, world: dict[str, Any], stub: Any) -> None:
    from app.integrations.lms.base import LmsPermissionError

    cpp = world["files"]["cpp"].id
    stub.set(atts=[], payload={}, error=LmsPermissionError("막힘", status_code=401))
    res = client.get(f"/api/files/{cpp}/preview")
    assert res.status_code == 403 and "막아" in res.json()["detail"]["message"]
    page = client.get(f"/api/files/{cpp}/eclass", headers={"accept": "text/html"}, follow_redirects=False)
    assert page.status_code == 403 and "text/html" in page.headers["content-type"] and "파일을 열지 못했습니다" in page.text
    assert client.get(f"/api/files/{cpp}/eclass", follow_redirects=False).json()["detail"]["message"]


def test_moved_submission_file_is_still_fetched_from_its_assignment_course(
    client: TestClient, session: Session, world: dict[str, Any], stub: Any
) -> None:
    cpp = world["files"]["cpp"]
    cpp.course_id = world["courses"]["os"].id  # 사용자가 분류를 다른 과목으로 옮김
    session.commit()
    code = b"int main() { return 0; }"
    stub.set(atts=[_att("att-cpp", "eigen.cpp", len(code))], payload={"att-cpp": code}, error=None)
    assert client.get(f"/api/files/{cpp.id}/preview").json()["kind"] == "code"
    assert stub[-1].calls[0] == "assignments:c-linalg"


def test_utf16_text_is_decoded() -> None:
    from app.domain.services.submission_files import decode_text

    assert decode_text("안녕 hello".encode("utf-16"))[0] == "안녕 hello"


def test_prerequisite_taken_later_is_placed_by_actual_order(client: TestClient, world: dict[str, Any]) -> None:
    """표에서는 선수과목이어도 실제로 나중에 들었으면 '뒤'에 둔다(근거 글에는 표의 방향이 남음). 11/16 실제 데이터에서 찾음."""
    catalog = dict(CATALOG, aliases={}, links=[{"from": "머신러닝", "to": "운영체제", "type": "PREREQUISITE", "source": "sw"}])
    fastapi_app.dependency_overrides[get_curriculum] = lambda: parse_curriculum(catalog)
    try:
        body = client.get(f"/api/courses/{world['courses']['os'].id}/related").json()  # 운영체제(2025-1)
    finally:
        fastapi_app.dependency_overrides.pop(get_curriculum, None)
    assert body["earlier"] == []
    assert [r["name"] for r in body["later"]] == ["머신러닝 01분반"]  # 2026-2에 들음
    assert body["later"][0]["evidence"][0].startswith("선수과목: 머신러닝 → 운영체제")
