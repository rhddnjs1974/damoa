"""eClass 강의 자료 가져오기 테스트(app/domain/services/lecture_materials.py, 과목 API, 동기화 뒤 가져오기).

LearningX 접속은 합성 객체로 바꾼다(HTTP 쪽은 tests/integrations/test_learningx.py). 네트워크 없음.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from contextlib import nullcontext
from datetime import timedelta
from pathlib import Path
from typing import Any, ClassVar

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api import sync as sync_api
from app.api.deps import get_adapter_factory, get_session_factory, get_storage_dir
from app.domain.models import (
    Course,
    CourseModule,
    EventLog,
    File,
    FileOrigin,
    FileText,
    LmsConnection,
    ModuleItem,
    ModuleItemKind,
    Source,
    SyncRun,
    SyncStatus,
    User,
    utcnow,
)
from app.domain.models.enums import LmsProvider as DbLmsProvider
from app.domain.models.enums import MaterialKind
from app.domain.services import lecture_materials as lm
from app.domain.services.material_kind import kind_of
from app.domain.services.my_files import delete_my_file
from app.integrations.lms.base import LectureMaterial, LmsAuthError, LmsCapability, LmsError, LmsPermissionError
from app.main import app as fastapi_app
from tests.test_lms_sync import ALL_CAPABILITIES, FakeAdapter

VIEW = "https://eclass3.example.ac.kr/learningx/lti/lecture_attendance/items/view/{}"
LIMIT = 500 * 1024 * 1024


def mat(content_id: str, *, item: str = "77", week: int | None = 1, kind: str = "pdf", name: str | None = None,
        published: bool = True) -> LectureMaterial:
    return LectureMaterial(item_id=item, course_id="1", title=f"강의 {content_id}", week_no=week, content_type=kind,
                           content_id=content_id, file_name=name, published=published,
                           updated_at="2026-09-02T01:00:00Z")


class FakeLx:
    def __init__(self, materials: dict[str, list[LectureMaterial] | Exception], blobs: dict[str, bytes | Exception]) -> None:
        self.materials = materials
        self.blobs = blobs
        self.downloads: list[str] = []
        self.closed = False
        self.statuses: dict[str, str] = {}

    def attendance_statuses(self, course_external_id: str) -> dict[str, str]:
        return dict(self.statuses)

    def list_materials(self, course_external_id: str) -> list[LectureMaterial]:
        got = self.materials.get(course_external_id, [])
        if isinstance(got, Exception):
            raise got
        return list(got)

    def download(self, m: LectureMaterial, max_bytes: int) -> tuple[bytes, str]:
        self.downloads.append(m.content_id or "")
        got = self.blobs.get(m.content_id or "", b"")
        if isinstance(got, Exception):
            raise got
        return got, m.file_name or f"{m.title}"

    def close(self) -> None:
        self.closed = True


class LxAdapter(FakeAdapter):
    """강의 자료를 여는 합성 어댑터. opens에 런치 인자를 남긴다."""

    capabilities: ClassVar[frozenset[LmsCapability]] = ALL_CAPABILITIES | {LmsCapability.LECTURE_MATERIALS}

    def __init__(self, sessions: list[FakeLx]) -> None:
        super().__init__([])
        self.sessions = sessions
        self.opens: list[tuple[str, str, str]] = []

    def open_lecture_materials(self, course_external_id: str, tool_id: str, tool_url: str) -> Any:
        self.opens.append((course_external_id, tool_id, tool_url))
        if not self.sessions:
            raise LmsAuthError("만료")
        return self.sessions.pop(0)


def make_course(session: Session, user: User, external_id: str = "1", name: str = "이산수학",
                items: tuple[tuple[int, str], ...] = ((1, "77"), (2, "80"))) -> Course:
    course = Course(user_id=user.id, source=Source.CANVAS, external_id=external_id, name=name, lms_state="available")
    session.add(course)
    session.flush()
    for week, item in items:
        module = CourseModule(course_id=course.id, source=Source.CANVAS, external_id=f"m{external_id}-{week}",
                              name=f"{week}주차", position=week, week_no=week)
        session.add(module)
        session.flush()
        session.add(ModuleItem(module_id=module.id, source=Source.CANVAS, external_id=f"i{external_id}-{item}",
                               title=f"{week}주차 강의", kind=ModuleItemKind.EXTERNAL_TOOL, position=1, week_no=week,
                               content_external_id=f"t{item}", external_url=VIEW.format(item)))
    session.commit()
    return course


@pytest.fixture(autouse=True)
def local_storage(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VERCEL", raising=False)


def run(session: Session, user: User, adapter: LxAdapter, courses: list[Course], tmp_path: Path, **kw: Any) -> lm.ImportReport:
    kw.setdefault("seconds", 60.0)
    return lm.import_materials(session, user, adapter, courses, tmp_path, kw.pop("limit", LIMIT), **kw)


def materials_of(session: Session, user: User) -> list[File]:
    return list(session.scalars(sa.select(File).where(File.user_id == user.id, File.origin == FileOrigin.LMS_MATERIAL)
                                .order_by(File.external_id)))


def test_imports_pdfs_and_files_into_course_weeks(session: Session, user: User, tmp_path: Path) -> None:
    course = make_course(session, user)
    lx = FakeLx({"1": [mat("c1", item="77", week=1, name="1주차.pdf"), mat("c2", item="80", week=2, kind="file", name="2주차.pptx"),
                       mat("v1", kind="mp4"), mat("c3", published=False)]},
                {"c1": b"%PDF-1.4 one", "c2": b"PK pptx two"})
    adapter = LxAdapter([lx])

    report = run(session, user, adapter, [course], tmp_path)

    assert (report.imported, report.videos, report.remaining, report.failed, report.courses) == (2, 1, 0, 0, 1)
    assert adapter.opens == [("1", "t77", VIEW.format("77"))]  # 첫 주차 항목으로 한 번 런치
    assert lx.closed
    files = materials_of(session, user)
    assert [(f.external_id, f.filename, f.week_no, f.course_id) for f in files] == [
        ("lx:c1", "1주차.pdf", 1, course.id), ("lx:c2", "2주차.pptx", 2, course.id)]
    item_77 = session.scalars(sa.select(ModuleItem).where(ModuleItem.external_id == "i1-77")).one()
    assert files[0].module_item_id == item_77.id
    assert files[0].sha256 == hashlib.sha256(b"%PDF-1.4 one").hexdigest()
    assert files[0].modified_at is not None
    assert (tmp_path / files[0].storage_key).read_bytes() == b"%PDF-1.4 one"
    assert session.scalar(sa.select(FileText).where(FileText.file_id == files[0].id)) is not None
    assert kind_of(session, files[0]).kind == MaterialKind.LECTURE
    assert session.scalar(sa.select(sa.func.count()).select_from(EventLog).where(EventLog.name == lm.IMPORT_EVENT)) == 1


def test_archives_are_not_imported(session: Session, user: User, tmp_path: Path) -> None:
    """12/7 최재원 결정: 실습 코드 묶음(ZIP 등)은 받지 않는다. 목록에 이름이 있으면 내려받지도 않는다."""
    course = make_course(session, user)
    lx = FakeLx({"1": [mat("c1", kind="file", name="cube.zip"), mat("c2", kind="file", name="code.TAR.GZ"),
                       mat("c3", kind="file", name="slides.pptx")]},
                {"c1": b"PK zip", "c2": b"tar", "c3": b"PK pptx"})

    report = run(session, user, LxAdapter([lx]), [course], tmp_path)

    assert (report.imported, report.archives) == (1, 2)
    assert lx.downloads == ["c3"]
    assert [f.filename for f in materials_of(session, user)] == ["slides.pptx"]
    assert report.as_dict()["archives"] == 2


def test_archive_found_only_after_download_is_skipped_next_time(session: Session, user: User, tmp_path: Path) -> None:
    course = make_course(session, user)

    class Named(FakeLx):
        def download(self, m: LectureMaterial, max_bytes: int) -> tuple[bytes, str]:
            self.downloads.append(m.content_id or "")
            return b"PK zip", "examples.zip"  # 목록에는 이름이 없고 응답 머리에서야 ZIP임을 앎

    listing = {"1": [mat("c1", kind="file")]}
    first = Named(listing, {})
    report = run(session, user, LxAdapter([first]), [course], tmp_path)
    assert (report.imported, report.archives) == (0, 1)
    assert materials_of(session, user) == []
    skip = session.scalars(sa.select(EventLog).where(EventLog.name == lm.SKIP_EVENT)).one()
    assert skip.props == {"key": "lx:c1", "reason": "archive"}

    again = Named(listing, {})
    run(session, user, LxAdapter([again]), [course], tmp_path)
    assert again.downloads == []


def test_second_run_skips_what_is_already_there(session: Session, user: User, tmp_path: Path) -> None:
    course = make_course(session, user)
    listing = {"1": [mat("c1", name="a.pdf")]}
    run(session, user, LxAdapter([FakeLx(listing, {"c1": b"one"})]), [course], tmp_path)
    again = FakeLx(listing, {"c1": b"one"})

    report = run(session, user, LxAdapter([again]), [course], tmp_path)

    assert report.imported == 0 and again.downloads == []
    assert len(materials_of(session, user)) == 1


def test_same_content_as_my_upload_is_not_imported_twice(session: Session, user: User, tmp_path: Path) -> None:
    course = make_course(session, user)
    mine = File(user_id=user.id, origin=FileOrigin.USER_UPLOAD, source=Source.MANUAL, filename="내가 올린 1주차.pdf",
                size_bytes=3, storage_key="k", sha256=hashlib.sha256(b"one").hexdigest(), course_id=course.id)
    session.add(mine)
    session.commit()
    listing = {"1": [mat("c1", name="a.pdf")]}

    report = run(session, user, LxAdapter([FakeLx(listing, {"c1": b"one"})]), [course], tmp_path)
    assert (report.imported, report.same) == (0, 1)
    assert materials_of(session, user) == []
    # 다음에는 내려받지도 않는다
    again = FakeLx(listing, {"c1": b"one"})
    run(session, user, LxAdapter([again]), [course], tmp_path)
    assert again.downloads == []


def test_deleted_material_is_not_imported_again(session: Session, user: User, tmp_path: Path) -> None:
    course = make_course(session, user)
    listing = {"1": [mat("c1", name="a.pdf")]}
    run(session, user, LxAdapter([FakeLx(listing, {"c1": b"one"})]), [course], tmp_path)
    [file] = materials_of(session, user)
    delete_my_file(session, user.id, file)
    session.commit()

    again = FakeLx(listing, {"c1": b"one"})
    report = run(session, user, LxAdapter([again]), [course], tmp_path)

    assert report.imported == 0 and again.downloads == []
    skip = session.scalars(sa.select(EventLog).where(EventLog.name == lm.SKIP_EVENT)).one()
    assert skip.props == {"key": "lx:c1", "reason": "deleted"}


def test_cap_leaves_the_rest_for_next_time(session: Session, user: User, tmp_path: Path) -> None:
    course = make_course(session, user)
    listing = {"1": [mat(f"c{i}", name=f"{i}.pdf") for i in range(5)]}
    blobs: dict[str, bytes | Exception] = {f"c{i}": f"file {i}".encode() for i in range(5)}

    first = run(session, user, LxAdapter([FakeLx(listing, blobs)]), [course], tmp_path, max_files=2)
    assert (first.imported, first.remaining) == (2, 3)
    second = run(session, user, LxAdapter([FakeLx(listing, blobs)]), [course], tmp_path, max_files=2)
    third = run(session, user, LxAdapter([FakeLx(listing, blobs)]), [course], tmp_path, max_files=2)
    assert (second.imported, second.remaining, third.imported, third.remaining) == (2, 1, 1, 0)
    assert len(materials_of(session, user)) == 5


def test_courses_with_fewest_materials_come_first(session: Session, user: User, tmp_path: Path) -> None:
    # 12/8 이름 앞쪽 과목만 받고 뒤쪽 과목(컴퓨터그래픽스)은 늘 비어 있던 일: 받은 것이 적은 과목부터 받는다
    full = make_course(session, user, external_id="1", name="가 과목")
    empty = make_course(session, user, external_id="2", name="하 과목")
    run(session, user, LxAdapter([FakeLx({"1": [mat("a1", name="a1.pdf")]}, {"a1": b"a1"})]), [full], tmp_path)
    assert [c.name for c in lm.fewest_first(session, user, [full, empty])] == ["하 과목", "가 과목"]
    assert lm.fewest_first(session, user, []) == []


def test_after_time_is_up_later_courses_are_not_listed(session: Session, user: User, tmp_path: Path,
                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    first = make_course(session, user, external_id="1", name="가 과목")
    second = make_course(session, user, external_id="2", name="나 과목")
    lx = FakeLx({"1": [mat("a1", name="a1.pdf")], "2": [mat("b1", name="b1.pdf")]}, {"a1": b"a1", "b1": b"b1"})
    clock = iter([0.0, 0.0, 100.0, 100.0, 100.0])
    monkeypatch.setattr(lm.time, "monotonic", lambda: next(clock, 100.0))
    report = run(session, user, LxAdapter([lx]), [first, second], tmp_path, seconds=10.0)
    assert (report.courses, report.imported, report.remaining) == (1, 1, 1)
    assert [f.external_id for f in materials_of(session, user)] == ["lx:a1"]


def test_time_budget_zero_imports_nothing_but_counts_remaining(session: Session, user: User, tmp_path: Path) -> None:
    course = make_course(session, user)
    lx = FakeLx({"1": [mat("c1"), mat("c2")]}, {"c1": b"1", "c2": b"2"})
    report = run(session, user, LxAdapter([lx]), [course], tmp_path, seconds=-1.0)
    assert (report.imported, report.remaining) == (0, 2) and lx.downloads == []


def test_storage_limit_stops_and_reports_no_room(session: Session, user: User, tmp_path: Path) -> None:
    course = make_course(session, user)
    lx = FakeLx({"1": [mat("c1"), mat("c2")]}, {"c1": b"x" * 100, "c2": b"y" * 100})
    report = run(session, user, LxAdapter([lx]), [course], tmp_path, limit=50)
    assert report.no_room and report.imported == 0 and report.remaining == 2
    assert lx.downloads == ["c1"]  # 공간이 모자라면 더 받지 않는다


def test_one_failed_download_does_not_stop_the_rest(session: Session, user: User, tmp_path: Path) -> None:
    course = make_course(session, user)
    lx = FakeLx({"1": [mat("c1"), mat("c2", name="b.pdf")]}, {"c1": LmsError("실패(500)"), "c2": b"two"})
    report = run(session, user, LxAdapter([lx]), [course], tmp_path)
    assert (report.imported, report.failed) == (1, 1)
    assert "실패(500)" in report.errors[0]


def test_auth_error_propagates(session: Session, user: User, tmp_path: Path) -> None:
    course = make_course(session, user)
    with pytest.raises(LmsAuthError):
        run(session, user, LxAdapter([]), [course], tmp_path)


def test_reopens_for_a_course_the_first_session_cannot_see(session: Session, user: User, tmp_path: Path) -> None:
    first = make_course(session, user, "1", "가 과목")
    second = make_course(session, user, "2", "나 과목", items=((1, "90"),))
    s1 = FakeLx({"1": [mat("c1")], "2": LmsPermissionError("권한 없음(403)")}, {"c1": b"1"})
    s2 = FakeLx({"2": [mat("c2", item="90")]}, {"c2": b"2"})
    adapter = LxAdapter([s1, s2])

    report = run(session, user, adapter, [first, second], tmp_path)

    assert report.imported == 2 and report.courses == 2
    assert [o[0] for o in adapter.opens] == ["1", "2"]
    assert s1.closed and s2.closed


def test_course_without_learningx_items_is_skipped(session: Session, user: User, tmp_path: Path) -> None:
    course = make_course(session, user, items=())
    adapter = LxAdapter([FakeLx({}, {})])
    report = run(session, user, adapter, [course], tmp_path)
    assert report.courses == 0 and adapter.opens == []
    assert not lm.has_lecture_tools(session, course)


def test_adapter_without_the_capability_does_nothing(session: Session, user: User, tmp_path: Path,
                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    course = make_course(session, user)
    adapter = LxAdapter([FakeLx({"1": [mat("c1")]}, {"c1": b"1"})])
    monkeypatch.setattr(LxAdapter, "capabilities", frozenset(set(LxAdapter.capabilities) - {LmsCapability.LECTURE_MATERIALS}))
    assert run(session, user, adapter, [course], tmp_path).courses == 0


# ---- 과목 API --------------------------------------------------------------------------------------


@pytest.fixture
def lx_box() -> list[FakeLx]:
    return []


@pytest.fixture
def api(client: TestClient, session: Session, tmp_path: Path, lx_box: list[FakeLx]) -> Iterator[TestClient]:
    fastapi_app.dependency_overrides[get_storage_dir] = lambda: tmp_path
    fastapi_app.dependency_overrides[get_adapter_factory] = lambda: (lambda connection: LxAdapter(lx_box))
    fastapi_app.dependency_overrides[get_session_factory] = lambda: (lambda: nullcontext(session))
    yield client


def test_course_button_imports_and_detail_shows_counts(api: TestClient, session: Session, user: User,
                                                       lx_box: list[FakeLx]) -> None:
    course = make_course(session, user)
    detail = api.get(f"/api/courses/{course.id}").json()
    assert detail["lecture_source"] is True and detail["lecture_material_count"] == 0

    lx_box.append(FakeLx({"1": [mat("c1", name="1주차.pdf"), mat("v1", kind="mp4")]}, {"c1": b"%PDF one"}))
    res = api.post(f"/api/courses/{course.id}/lecture-materials")

    assert res.status_code == 200
    assert res.json() == {"imported": 1, "same": 0, "videos": 1, "archives": 0, "remaining": 0, "failed": 0, "no_room": False,
                          "errors": []}
    detail = api.get(f"/api/courses/{course.id}").json()
    assert detail["lecture_material_count"] == 1
    assert detail["upload_count"] == 0  # 내가 올린 파일 수에는 들지 않는다
    week1 = next(w for w in detail["weeks"] if w["week_no"] == 1)
    shown = [f for f in week1["files"] + [n for i in week1["items"] for n in i.get("notes", [])]
             + [n for i in week1["items"] for n in i.get("files", [])]]
    assert any(f["filename"] == "1주차.pdf" and f["origin"] == "LMS_MATERIAL" for f in shown)


def test_course_button_needs_learningx_items(api: TestClient, session: Session, user: User) -> None:
    course = make_course(session, user, items=())
    assert api.get(f"/api/courses/{course.id}").json()["lecture_source"] is False
    assert api.post(f"/api/courses/{course.id}/lecture-materials").status_code == 400


def test_course_button_expired_token_is_409(api: TestClient, session: Session, user: User) -> None:
    course = make_course(session, user)
    res = api.post(f"/api/courses/{course.id}/lecture-materials")  # 열 접속이 없음 → 인증 만료
    assert res.status_code == 409
    assert "다시 연결" in res.json()["detail"]["message"]


def test_course_button_other_users_course_is_404(api: TestClient, session: Session) -> None:
    other = User(display_name="남")
    session.add(other)
    session.commit()
    course = make_course(session, other)
    assert api.post(f"/api/courses/{course.id}/lecture-materials").status_code == 404


# ---- 동기화 뒤 가져오기 -------------------------------------------------------------------------------


def test_sync_status_shows_lecture_import_while_it_runs(session: Session, user: User) -> None:
    connection = LmsConnection(user_id=user.id, provider=DbLmsProvider.CANVAS, base_url="https://x")
    session.add(connection)
    session.flush()
    finished = SyncRun(user_id=user.id, connection_id=connection.id, status=SyncStatus.SUCCEEDED, started_at=utcnow(),
                       finished_at=utcnow(), details={"lecture_materials": {"running": True}})
    session.add(finished)
    session.commit()

    out = sync_api._run_out(finished)
    assert (out.status, out.progress_stage) == (SyncStatus.RUNNING, "lectures")

    finished.finished_at = utcnow() - sync_api.LECTURE_STALE - timedelta(seconds=1)  # 함수가 끊겨 표시만 남음
    assert sync_api._run_out(finished).status == SyncStatus.SUCCEEDED

    finished.details = {"lecture_materials": {"imported": 3}}
    out = sync_api._run_out(finished)
    assert (out.status, out.lecture_imported, out.progress_stage) == (SyncStatus.SUCCEEDED, 3, None)


def test_import_after_sync_records_result_on_the_run(session: Session, user: User, tmp_path: Path,
                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    from app.domain.models import Season, Term

    term = Term(user_id=user.id, source=Source.CANVAS, external_id="t", name="이번 학기", year=2026, season=Season.FALL,
                sort_key=20263, start_at=utcnow() - timedelta(days=30), end_at=utcnow() + timedelta(days=30))
    session.add(term)
    session.flush()
    course = make_course(session, user)
    course.term_id = term.id
    connection = LmsConnection(user_id=user.id, provider=DbLmsProvider.CANVAS, base_url="https://x")
    session.add(connection)
    session.flush()
    sync_run = SyncRun(user_id=user.id, connection_id=connection.id, status=SyncStatus.SUCCEEDED, started_at=utcnow(),
                       finished_at=utcnow(), details={})
    session.add(sync_run)
    session.commit()
    monkeypatch.setattr(sync_api.settings, "STORAGE_DIR", str(tmp_path))
    adapter = LxAdapter([FakeLx({"1": [mat("c1", name="a.pdf")]}, {"c1": b"one"})])

    sync_api._import_lectures(session, user, adapter, sync_run.id, 30.0)

    session.refresh(sync_run)
    assert sync_run.details["lecture_materials"]["imported"] == 1
    assert "running" not in sync_run.details["lecture_materials"]
    # 인증이 만료되면 동기화 기록은 그대로 두고 표시만
    sync_api._import_lectures(session, user, LxAdapter([]), sync_run.id, 30.0)
    session.refresh(sync_run)
    assert sync_run.details["lecture_materials"] == {"error": "auth"}
    assert sync_run.status == SyncStatus.SUCCEEDED



# ---- 실물을 읽지 못할 때 다시 받기(12/10 운영: 강의안 내려받기 404) ------------------------------------------


def test_blob_path_name_keeps_hangul_and_replaces_the_rest() -> None:
    assert lm._blob_name("DM_강의09-그래프.pdf") == "DM_강의09-그래프.pdf"
    assert lm._blob_name("1주차 (개요) #2?.pdf") == "1주차__개요___2_.pdf"


def test_missing_lecture_file_is_fetched_again_from_eclass(api: TestClient, session: Session, user: User, tmp_path: Path,
                                                           lx_box: list[FakeLx]) -> None:
    course = make_course(session, user)
    run(session, user, LxAdapter([FakeLx({"1": [mat("c1", name="1주차.pdf")]}, {"c1": b"%PDF one"})]), [course], tmp_path)
    file = materials_of(session, user)[0]
    (tmp_path / file.storage_key).unlink()  # 저장해 둔 실물이 사라짐

    lx = FakeLx({"1": [mat("c1", name="1주차.pdf")]}, {"c1": b"%PDF one"})
    lx_box.append(lx)
    res = api.get(f"/api/files/{file.id}/content")

    assert res.status_code == 200
    assert res.content == b"%PDF one"
    assert lx.downloads == ["c1"] and lx.closed
    session.refresh(file)
    assert (tmp_path / file.storage_key).read_bytes() == b"%PDF one"
    assert api.get(f"/api/files/{file.id}/content").status_code == 200  # 다음부터는 저장해 둔 것을 읽는다
    assert lx_box == []


def test_missing_lecture_file_gone_from_eclass_is_404(api: TestClient, session: Session, user: User, tmp_path: Path,
                                                      lx_box: list[FakeLx]) -> None:
    course = make_course(session, user)
    run(session, user, LxAdapter([FakeLx({"1": [mat("c1", name="1주차.pdf")]}, {"c1": b"%PDF one"})]), [course], tmp_path)
    file = materials_of(session, user)[0]
    (tmp_path / file.storage_key).unlink()
    lx_box.append(FakeLx({"1": []}, {}))

    assert api.get(f"/api/files/{file.id}/content").status_code == 404


def test_fetched_again_even_when_storage_refuses_to_save(session: Session, user: User, tmp_path: Path) -> None:
    course = make_course(session, user)
    run(session, user, LxAdapter([FakeLx({"1": [mat("c1", name="1주차.pdf")]}, {"c1": b"%PDF one"})]), [course], tmp_path)
    file = materials_of(session, user)[0]
    old_key = file.storage_key

    def refuse(pathname: str, data: bytes, content_type: str | None) -> str:
        raise OSError("저장소 정지")

    adapter = LxAdapter([FakeLx({"1": [mat("c1", name="1주차.pdf")]}, {"c1": b"%PDF one"})])
    assert lm.refetch(session, user, adapter, file, tmp_path, refuse) == b"%PDF one"
    assert file.storage_key == old_key  # 저장하지 못했으니 그대로
