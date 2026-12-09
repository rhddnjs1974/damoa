"""시연용 합성 데이터 스크립트(scripts/seed_demo.py)와 끌어 놓을 파일(scripts/demo_files/).

- 두 번 돌려도 행 수가 같고, 다른 사용자의 행은 한 글자도 바뀌지 않는다.
- 시연 계정으로 홈·타임라인·포트폴리오·정리함·산출물 API가 비지 않은 응답을 준다.
- demo_files가 실제 분류 함수(store_uploads)로 의도한 과목에 들어간다.
- frontend/e2e/timeline.spec.ts의 합성 데이터 시험(E2E_TIMELINE_SEEDED)이 보는 값이 API에 있다.
모두 합성 데이터이고 네트워크를 쓰지 않는다(eClass에서 받아야 하는 미리보기는 부르지 않음).
"""

from __future__ import annotations

import sys
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.deps import SESSION_COOKIE, get_storage_dir, session_lifetime
from app.api.timeline import get_curriculum
from app.db import Base
from app.domain.curriculum import load_curriculum
from app.domain.models import (
    AiUsageLog,
    Artifact,
    ArtifactKind,
    Assignment,
    ClassificationEvent,
    ClassificationMethod,
    Course,
    CourseModule,
    EventLog,
    File,
    FileOrigin,
    FileText,
    LmsConnection,
    LmsProvider,
    ModuleItem,
    ProfileItem,
    ProfileItemKind,
    Project,
    ProjectFile,
    ProjectKind,
    ProjectLink,
    PublicProfile,
    QuizAttempt,
    Season,
    SimilarPair,
    Source,
    Submission,
    SubmissionState,
    SyncRun,
    SyncStatus,
    Term,
    User,
)
from app.domain.services.auth import make_session_token, verify_password
from app.domain.services.similar_files import find_new_pairs
from app.domain.services.uploads import UploadInput, store_uploads
from app.main import app as fastapi_app
from tests.conftest import TEST_EMAIL, TEST_SECRET

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import make_demo_files  # noqa: E402
import seed_demo  # noqa: E402

# 11/26부터 AI 학습 도구는 기본 꺼짐. 이 파일의 시험은 켠 상태로 본다
pytestmark = pytest.mark.usefixtures("ai_tools_on")

DEMO_EMAIL = "demo-seed@example.com"
DEMO_PASSWORD = "demo-password-123"
# 이번 학기(2026년 2학기) 안의 고정 시각. API 시험은 실제 지금 시각을 쓴다(홈은 서버의 지금 시각으로 계산)
FIXED_NOW = datetime(2026, 12, 10, 3, 0, tzinfo=UTC)


# ---------------------------------------------------------------------------
# 다른 사용자의 데이터(conftest의 user). 시연 스크립트가 건드리면 안 되는 것들
# ---------------------------------------------------------------------------

_OTHER_TEXT = (
    "다른 사용자의 필기다. 스택은 나중에 넣은 것을 먼저 꺼내는 자료구조이고 큐는 먼저 넣은 것을 먼저 꺼낸다. "
    "배열로 만든 원형 큐는 앞과 뒤 위치를 나머지 연산으로 돌린다. 연결 리스트로 만들면 크기 제한이 없다. "
    "괄호 검사, 후위 표기식 계산, 너비 우선 탐색 같은 곳에 쓰인다. 시험에는 원형 큐의 가득 참 조건이 자주 나온다. "
    "덱은 양쪽 끝에서 넣고 뺄 수 있다. 우선순위 큐는 힙으로 만든다. "
    "스택 두 개로 큐를 흉내 낼 수 있고, 큐 두 개로 스택을 흉내 낼 수도 있다. 재귀 호출은 시스템 스택을 쓴다. "
    "함수가 호출될 때마다 지역 변수와 돌아갈 주소가 스택 프레임으로 쌓이고, 끝나면 하나씩 걷힌다."
)


@pytest.fixture
def other_world(session: Session, user: User) -> dict[str, Any]:
    term = Term(user_id=user.id, source=Source.CANVAS, external_id="o-t1", name="2025-1", year=2025, season=Season.SPRING,
                sort_key=20251, start_at=datetime(2025, 3, 1, tzinfo=UTC))
    session.add(term)
    session.flush()
    conn = LmsConnection(user_id=user.id, provider=LmsProvider.CANVAS, base_url="https://eclass3.cau.ac.kr",
                         token_ciphertext="암호문-자리")
    session.add(conn)
    session.flush()
    # 시연 계정과 같은 이름의 과목(이름이 같아도 건드리지 않아야 함)
    course = Course(user_id=user.id, term_id=term.id, connection_id=conn.id, source=Source.CANVAS, external_id="o-c1",
                    name="자료구조 01분반", course_code="자료구조 01분반", lms_state="completed")
    session.add(course)
    session.flush()
    module = CourseModule(course_id=course.id, source=Source.CANVAS, external_id="o-m1", name="1주차", position=1, week_no=1)
    session.add(module)
    session.flush()
    session.add(ModuleItem(module_id=module.id, source=Source.CANVAS, external_id="o-i1", title="1주차 안내", position=1))
    a = Assignment(course_id=course.id, source=Source.CANVAS, external_id="o-a1", title="스택 과제",
                   due_at=datetime(2025, 4, 1, tzinfo=UTC), points_possible=10)
    session.add(a)
    session.flush()
    session.add(Submission(assignment_id=a.id, user_id=user.id, source=Source.CANVAS, external_id="o-s1",
                           state=SubmissionState.GRADED, submitted_at=datetime(2025, 3, 31, tzinfo=UTC), score=7))
    files = []
    for i, extra in enumerate(("", " 덱 연습문제를 더 풀어 볼 것.")):
        f = File(user_id=user.id, origin=FileOrigin.USER_UPLOAD, filename=f"스택_큐_{i}.txt", size_bytes=900,
                 course_id=course.id, term_id=term.id, week_no=3, sha256=f"{i:064d}")
        session.add(f)
        session.flush()
        session.add(FileText(file_id=f.id, method="text", text=_OTHER_TEXT + extra, char_count=len(_OTHER_TEXT + extra)))
        files.append(f)
    session.flush()
    find_new_pairs(session, user.id)
    art = Artifact(user_id=user.id, kind=ArtifactKind.VOCAB, title="남의 단어장", course_id=course.id,
                   content={"version": 1, "tool": "vocab", "data": {"cards": [{"term": "스택", "definition": "후입선출", "example": ""}], "note": ""}})
    session.add(art)
    session.flush()
    session.add(QuizAttempt(artifact_id=art.id, user_id=user.id, total=1, correct=1, started_at=datetime(2025, 4, 2, tzinfo=UTC)))
    project = Project(user_id=user.id, kind=ProjectKind.PERSONAL_PROJECT, title="남의 프로젝트", template_key="personal_project_v1",
                      related_course_id=course.id, is_public=True)
    session.add(project)
    session.flush()
    session.add_all([
        ProjectLink(project_id=project.id, label="저장소", url="https://example.com/other"),
        ProjectFile(project_id=project.id, file_id=files[0].id),
        ProfileItem(user_id=user.id, kind=ProfileItemKind.AWARD, title="남의 상", acquired_on=date(2025, 1, 2)),
        PublicProfile(user_id=user.id, slug="other-person", is_enabled=True),
        AiUsageLog(user_id=user.id, feature="tool.vocab", provider="fake", model="fake", cost_usd=Decimal("0.010000")),
        EventLog(user_id=user.id, name="reuse.open", props={"kind": "course"}),
        SyncRun(user_id=user.id, connection_id=conn.id, status=SyncStatus.SUCCEEDED, details={"courses": []}),
        ClassificationEvent(user_id=user.id, file_id=files[0].id, method=ClassificationMethod.RULE_SIMILARITY,
                            suggested_course_id=course.id),
    ])
    session.commit()
    assert session.scalar(sa.select(sa.func.count()).select_from(SimilarPair)) == 1
    return {"course": course, "files": files}


def _snapshot(session: Session) -> dict[str, set[tuple[str, ...]]]:
    """모든 표의 모든 행(값을 글자로)."""
    session.expire_all()
    return {
        table.name: {tuple(str(v) for v in row) for row in session.execute(sa.select(table)).all()}
        for table in Base.metadata.sorted_tables
    }


def _counts(session: Session) -> dict[str, int]:
    return {t.name: int(session.scalar(sa.select(sa.func.count()).select_from(t)) or 0) for t in Base.metadata.sorted_tables}


def _seed(session: Session, tmp_path: Path, *, now: datetime = FIXED_NOW, password: str | None = DEMO_PASSWORD,
          storage: str = "local") -> seed_demo.SeedReport:
    return seed_demo.run_seed(session, email=DEMO_EMAIL, password=password, now=now, storage=storage,
                              storage_dir=tmp_path / "storage")


# ---------------------------------------------------------------------------
# 되돌리기·격리
# ---------------------------------------------------------------------------


def test_running_twice_gives_same_rows_and_leaves_other_users_untouched(
    session: Session, user: User, other_world: dict[str, Any], tmp_path: Path
) -> None:
    before = _snapshot(session)
    first = _seed(session, tmp_path)
    counts_first = _counts(session)
    second = _seed(session, tmp_path, password=None)  # 비밀번호를 안 주면 그대로 둔다
    counts_second = _counts(session)

    assert first.created_user and not second.created_user
    assert first.user_id == second.user_id  # 사용자 행(id)은 그대로 → 리허설 사이에 Blob 경로도 같음
    assert counts_first == counts_second
    assert first.counts == second.counts
    assert second.deleted["files"] == first.counts["files"]  # 두 번째는 첫 번째가 넣은 것을 지우고 다시 넣음
    assert second.files_written == 0  # 같은 내용의 실물은 다시 쓰지 않음

    after = _snapshot(session)
    for table, rows in before.items():
        assert rows <= after[table], f"{table}: 다른 사용자의 행이 바뀌거나 지워졌습니다"

    demo = session.get(User, first.user_id)
    assert demo is not None and demo.display_name == seed_demo.DEMO_DISPLAY_NAME
    assert verify_password(DEMO_PASSWORD, demo.password_hash)
    assert demo.analytics_consent is False  # 동의 창이 시연 중에 뜨지 않음
    # 기대한 모양
    c = first.counts
    assert (c["terms"], c["courses"], c["similar_pairs"], c["artifacts"], c["projects"], c["profile_items"]) == (4, 12, 2, 5, 2, 3)
    assert c["files"] == 10 + 15  # 내가 올린 필기 8개 + 파일 처리 시연 2개(11/28, 전사본·손글씨 필기) + eClass 제출 파일 15개
    # 실물(local)은 앱과 같은 자리에 있다
    keys = session.scalars(sa.select(File.storage_key).where(File.user_id == demo.id, File.origin == FileOrigin.USER_UPLOAD)).all()
    assert len(keys) == 10 and all(k and (tmp_path / "storage" / k).is_file() for k in keys)


def test_reset_removes_rehearsal_changes_but_keeps_ai_cost_records(session: Session, tmp_path: Path) -> None:
    report = _seed(session, tmp_path)
    demo_id = report.user_id
    # 리허설 중 생긴 것: 올린 파일, 분류 기록, AI 비용 기록, 이름 바꾼 산출물
    f = File(user_id=demo_id, origin=FileOrigin.USER_UPLOAD, filename="리허설.txt", size_bytes=3)
    session.add(f)
    session.flush()
    session.add_all([
        ClassificationEvent(user_id=demo_id, file_id=f.id, method=ClassificationMethod.RULE_SIMILARITY),
        AiUsageLog(user_id=demo_id, feature="tool.quiz", provider="anthropic", model="claude-opus-5-5", cost_usd=Decimal("0.05")),
        EventLog(user_id=demo_id, name="reuse.open", props={}),
    ])
    art = session.scalars(sa.select(Artifact).where(Artifact.user_id == demo_id)).first()
    assert art is not None
    art.title = "리허설에서 고침"
    session.commit()

    again = _seed(session, tmp_path, password=None)
    assert again.counts["files"] == report.counts["files"]
    assert again.counts["classification_events"] == 0 and again.counts["event_logs"] == 0
    assert again.counts["ai_usage_logs(남김)"] == 1  # 서비스 전체 한 달 비용 상한 계산에 쓰여 남긴다
    titles = set(session.scalars(sa.select(Artifact.title).where(Artifact.user_id == demo_id)).all())
    assert "리허설에서 고침" not in titles


def test_refuses_an_email_used_by_a_real_account(session: Session, user: User, tmp_path: Path) -> None:
    before = _snapshot(session)
    with pytest.raises(seed_demo.SeedError, match="시연 계정이 아닌"):
        seed_demo.run_seed(session, email=TEST_EMAIL, password=DEMO_PASSWORD, now=FIXED_NOW, storage="none")
    assert _snapshot(session) == before


def test_refuses_a_public_slug_owned_by_someone_else(session: Session, user: User, tmp_path: Path) -> None:
    session.add(PublicProfile(user_id=user.id, slug=seed_demo.DEFAULT_SLUG, is_enabled=True))
    session.commit()
    before = _snapshot(session)
    with pytest.raises(seed_demo.SeedError, match="다른 계정이 쓰고"):
        _seed(session, tmp_path)
    assert _snapshot(session) == before


def test_new_account_needs_a_password(session: Session, tmp_path: Path) -> None:
    with pytest.raises(seed_demo.SeedError, match="비밀번호"):
        _seed(session, tmp_path, password=None)
    with pytest.raises(seed_demo.SeedError, match="8자"):
        _seed(session, tmp_path, password="short")
    assert session.scalar(sa.select(sa.func.count()).select_from(User)) == 0


def test_dry_run_changes_nothing(session: Session, tmp_path: Path) -> None:
    before = _snapshot(session)
    report = seed_demo.run_seed(session, email=DEMO_EMAIL, password=DEMO_PASSWORD, now=FIXED_NOW, storage="local",
                                storage_dir=tmp_path / "storage", write_files=False, commit=False)
    assert report.counts["courses"] == 12
    assert _snapshot(session) == before
    assert not (tmp_path / "storage").exists()


def test_blob_mode_stores_text_without_originals(session: Session, tmp_path: Path) -> None:
    report = _seed(session, tmp_path, storage="none")
    uploads = session.scalars(sa.select(File).where(File.user_id == report.user_id, File.origin == FileOrigin.USER_UPLOAD)).all()
    assert len(uploads) == 10 and all(f.storage_key is None for f in uploads)
    assert not (tmp_path / "storage").exists()
    assert report.counts["similar_pairs"] == 2  # 본문만으로도 정리함 쌍이 생긴다


def test_pick_storage() -> None:
    assert seed_demo.pick_storage("auto", "sqlite:///./x.db") == "local"
    assert seed_demo.pick_storage("auto", "postgresql+pg8000://u:p@localhost/damoa") == "local"
    assert seed_demo.pick_storage("auto", "postgresql+pg8000://u:p@ep-x.ap-southeast-1.aws.neon.tech/damoa") == "none"
    assert seed_demo.pick_storage("none", "sqlite:///./x.db") == "none"


# ---------------------------------------------------------------------------
# 화면이 쓰는 API(시연 계정으로 로그인)
# ---------------------------------------------------------------------------


@pytest.fixture
def demo_client(anon_client: TestClient, session: Session, tmp_path: Path) -> Iterator[tuple[TestClient, seed_demo.SeedReport]]:
    report = _seed(session, tmp_path, now=datetime.now(UTC))
    fastapi_app.dependency_overrides[get_storage_dir] = lambda: tmp_path / "storage"
    anon_client.cookies.set(SESSION_COOKIE, make_session_token(report.user_id, TEST_SECRET, session_lifetime()))
    yield anon_client, report


def _course_id(session: Session, user_id: uuid.UUID, name: str) -> uuid.UUID:
    cid = session.scalar(sa.select(Course.id).where(Course.user_id == user_id, Course.name == name))
    assert cid is not None
    return cid


def test_dashboard_timeline_portfolio_similar_and_artifacts_are_not_empty(
    demo_client: tuple[TestClient, seed_demo.SeedReport], session: Session, anon_client: TestClient
) -> None:
    client, report = demo_client
    uid = report.user_id

    dash = client.get("/api/dashboard").json()
    assert dash["current_term"]["name"] == "2026년 2학기"
    assert {c["name"] for c in dash["courses"]} == {"알고리즘 01분반", "수치해석 01분반", "데이터베이스시스템 01분반", "머신러닝 01분반"}
    assert len(dash["upcoming"]) >= 4  # 다가오는 7일(내일부터): +1, +2, +4, +5, +6일 마감
    assert dash["week"]["total"] >= 2 and dash["week"]["done"] >= 1  # 오늘 마감(미제출)과 이번 주에 낸 과제가 늘 있다
    assert sum(c["file_count"] for c in dash["courses"]) >= 7
    # 12/9 eClass 강의 영상(합성): 이번 학기 과목마다 그 주 일요일까지 출석 인정, 이번 주 것은 아직 기록 없음
    videos = [a for a in dash["assignments"] if a["kind"] == "video"]
    assert videos and {v["attendance"] for v in videos} >= {"attendance", "none"}
    assert dash["week"]["video_done"] == 0  # 이번 주 영상은 마감 전이라 아직 기록 없음(시험 주차면 0개)

    tl = client.get("/api/timeline").json()
    assert not tl["needs_full_sync"] and tl["course_count"] == 12
    assert [e["term"]["label"] for e in tl["entries"] if e["kind"] == "term"] == [
        "2021년 1학기", "2022년 여름 계절학기", "2025년 1학기", "2026년 2학기"]

    # 연관 과목(저장소의 교육과정표): 이번 학기 과목마다 먼저 들은 과목
    def related(name: str) -> dict[str, Any]:
        return client.get(f"/api/courses/{_course_id(session, uid, name)}/related").json()

    assert {c["name"] for c in related("알고리즘 01분반")["earlier"]} == {"자료구조 01분반", "확률과통계 01분반"}
    assert [c["name"] for c in related("수치해석 01분반")["earlier"]] == ["선형대수학 03분반"]
    assert "데이터베이스 02분반" in {c["name"] for c in related("데이터베이스시스템 01분반")["earlier"]}

    assert len(client.get("/api/projects").json()) == 2
    assert len(client.get("/api/profile-items").json()) == 3
    settings_out = client.get("/api/public-profile").json()
    assert settings_out["is_enabled"] and settings_out["slug"] == seed_demo.DEFAULT_SLUG
    assert (settings_out["public_projects"], settings_out["public_items"]) == (2, 3)
    public = anon_client.get(f"/api/public/{seed_demo.DEFAULT_SLUG}")
    assert public.status_code == 200
    assert "합성" in public.text and DEMO_EMAIL not in public.text

    sim = client.get("/api/similar").json()
    assert len(sim["pairs"]) == 2
    for pair in sim["pairs"]:  # 같은 문서의 두 판은 고친 시각이 달라 어느 쪽이 최신인지 보인다
        newer = pair[pair["newer"]]["filename"]
        assert newer in ("다익스트라_정리_수정본.txt", "정규화_요약_최종.docx")

    uploads = client.get("/api/files").json()
    assert len(uploads) == 10 and all(f["has_content"] for f in uploads)
    opened = client.get(f"/api/files/{uploads[0]['id']}/content")
    assert opened.status_code == 200 and len(opened.content) == uploads[0]["size_bytes"]
    preview = client.get(f"/api/files/{uploads[0]['id']}/preview").json()
    assert preview["kind"] == "text" and preview["text"]

    hits = client.get("/api/search", params={"q": "다익스트라"}).json()
    assert hits["total"] >= 2

    sources = client.get("/api/ai/sources", params={"course_id": str(_course_id(session, uid, "알고리즘 01분반"))}).json()
    assert {s["title"] for s in sources} >= {"10주차_동적계획법_필기.txt", "다익스트라_정리_수정본.txt"}


def test_synthetic_artifacts_match_the_tool_formats(demo_client: tuple[TestClient, seed_demo.SeedReport]) -> None:
    client, _ = demo_client
    arts = client.get("/api/artifacts").json()
    assert sorted(a["tool"] for a in arts) == ["flowchart", "mindmap", "quiz", "summary", "vocab"]
    for a in arts:
        one = client.get(f"/api/artifacts/{a['id']}").json()
        assert one["content"]["model"] == seed_demo.SYNTHETIC_MODEL and one["content"]["sources"]
        # 화면의 '고치기 저장'과 같은 검사(도구의 결과 꼴, 마인드맵 고리 검사)를 통과해야 한다
        saved = client.patch(f"/api/artifacts/{a['id']}", json={"data": one["content"]["data"]})
        assert saved.status_code == 200, (a["tool"], saved.text)
        assert saved.json()["content"]["data"] == one["content"]["data"]
    quiz = next(a for a in arts if a["tool"] == "quiz")
    assert client.get(f"/api/artifacts/{quiz['id']}").json()["attempts"]


# ---------------------------------------------------------------------------
# 시연 때 끌어 놓을 파일
# ---------------------------------------------------------------------------


def test_demo_files_in_repo_match_the_generator() -> None:
    made = make_demo_files.demo_file_bytes()
    on_disk = {p.name: p.read_bytes() for p in make_demo_files.DEMO_DIR.iterdir() if p.is_file()}
    assert on_disk == made, "scripts/make_demo_files.py로 다시 만드세요"
    assert {Path(n).suffix for n in made} == {".txt", ".docx", ".pdf"}


def test_demo_files_are_classified_into_the_intended_courses(session: Session, tmp_path: Path) -> None:
    from app.integrations.extract import extract_text

    report = _seed(session, tmp_path)
    demo = session.get(User, report.user_id)
    assert demo is not None
    inputs = []
    for name, data in make_demo_files.demo_file_bytes().items():
        extracted = extract_text(name, data)  # 백엔드 본문 추출이 실제로 글자를 읽는지(pdf는 pypdf)
        assert extracted.method in ("text", "docx", "pdf") and extracted.char_count > 300, name
        inputs.append(UploadInput(name, None, data, modified_at=FIXED_NOW - timedelta(hours=1)))
    results = store_uploads(session, demo, inputs, tmp_path / "upload", now=FIXED_NOW)
    got = {r.file.filename: r.suggestion.course_name for r in results}
    want = {name: course for name, (course, _, _, _) in make_demo_files.DEMO_FILES.items()}
    assert got == want
    assert len(set(want.values())) == 4  # 이번 학기 과목 네 개로 나뉨
    weeks = {r.file.filename: r.file.week_no for r in results}
    assert weeks == {name: week for name, (_, week, _, _) in make_demo_files.DEMO_FILES.items()}
    # 끌어 놓은 파일이 정리함에 엉뚱한 쌍을 만들지 않는다(시연 데이터의 2쌍 그대로)
    assert session.scalar(sa.select(sa.func.count()).select_from(SimilarPair).where(SimilarPair.user_id == demo.id)) == 2


# ---------------------------------------------------------------------------
# frontend/e2e/timeline.spec.ts '지난 학기 과목을 꺼내 본다(합성 데이터)'가 보는 값
# ---------------------------------------------------------------------------


def test_seed_has_what_the_seeded_timeline_e2e_expects(
    demo_client: tuple[TestClient, seed_demo.SeedReport], session: Session
) -> None:
    client, report = demo_client
    uid = report.user_id
    fastapi_app.dependency_overrides[get_curriculum] = lambda: load_curriculum(SCRIPTS / "e2e_timeline_curriculum.json")

    tl = client.get("/api/timeline").json()
    gaps = [(e["gap"]["from_label"], e["gap"]["to_label"]) for e in tl["entries"] if e["kind"] == "gap"]
    assert ("2022년 2학기", "2024년 2학기") in gaps and ("2025년 2학기", "2026년 1학기") in gaps
    terms = {e["term"]["label"]: e["term"] for e in tl["entries"] if e["kind"] == "term"}
    assert terms["2022년 여름 계절학기"]["raw_name"] == "2022년 여름학기"
    assert terms["2025년 1학기"]["raw_name"] == "2025-1"
    first = terms["2021년 1학기"]["courses"]
    assert [c["name"] for c in first if c["is_credit"] is False] == ["2021 온라인 안전교육"]  # '비교과 등 1개 숨김'
    assert any(c["restricted"] for u in tl["undated"] for c in u["courses"])  # 과목 번호만 주는 과목

    linalg = _course_id(session, uid, "선형대수학 03분반")
    detail = client.get(f"/api/courses/{linalg}").json()
    assert detail["current_term_year"] - detail["term_year"] == 5  # '5년 전'
    by_title = {a["title"]: a for a in detail["assignments"]}
    assert set(by_title) == {"행렬 곱 과제", "고유값 실습", "기말 보고서"}
    assert sum(a["submitted"] for a in detail["assignments"]) == 2  # '낸 과제 2', '전체 3'
    assert (by_title["행렬 곱 과제"]["score"], by_title["행렬 곱 과제"]["points_possible"]) == (18, 20)
    pdf = next(f for f in by_title["행렬 곱 과제"]["files"] if f["filename"] == "행렬곱_보고서.pdf")
    assert [f["filename"] for f in by_title["고유값 실습"]["files"]] == ["eigen.cpp"]
    prev = client.get(f"/api/files/{pdf['id']}/preview").json()  # 저장된 본문(eClass를 부르지 않음)
    assert prev["source"] == "stored" and "행렬 A와 B의 곱을 구하고" in prev["text"]
    assert prev["open_url"].endswith("/eclass")
    items = [i for w in detail["weeks"] for i in w["items"]]
    assert [i["html_url"] for i in items if i["html_url"]][-1].endswith("modules/items/1")

    rel = client.get(f"/api/courses/{linalg}/related").json()
    assert [c["name"] for c in rel["later"]] == ["머신러닝 01분반"]  # '이 과목과 이어지는 이번 학기 과목이 있습니다'
    ml = client.get(f"/api/courses/{_course_id(session, uid, '머신러닝 01분반')}/related").json()
    earlier = ml["earlier"][0]
    assert earlier["name"] == "선형대수학 03분반"
    assert "선수과목: 선형대수학 → 머신러닝 · 시험용 교육과정(합성) (선수과목)" in earlier["evidence"]
    assert any(a["score"] == 18 and a["points_possible"] == 20 for a in earlier["assignments"])  # '18 / 20'


def test_e2e_curriculum_file_passes_the_checker() -> None:
    cur = load_curriculum(SCRIPTS / "e2e_timeline_curriculum.json")
    assert [(link.from_name, link.to_name) for link in cur.links] == [("선형대수학", "머신러닝")]


def test_slug_is_normalized_and_clash_with_other_users_slug_is_caught(tmp_path) -> None:  # noqa: ANN001
    """11/19 검토: 대문자·공백이 섞인 공개 주소도 앱과 같게 소문자로 확인·저장한다(남의 주소와 겹치지 않게)."""
    seed = seed_demo
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'slug.db'}")
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as session:
        other = User(display_name="팀원", email="member@example.com")
        session.add(other)
        session.flush()
        session.add(PublicProfile(user_id=other.id, slug="damoa-demo", is_enabled=True))
        session.commit()
        with pytest.raises(seed.SeedError, match="다른 계정"):
            seed.run_seed(session, email="demo@example.com", password="demo-pass-1234", slug="  DAMOA-Demo ",
                          storage="none")
        assert session.scalar(sa.select(sa.func.count()).select_from(User)) == 1  # 아무것도 바뀌지 않음
        seed.run_seed(session, email="demo@example.com", password="demo-pass-1234", slug=" My-Demo ", storage="none")
        demo = session.scalars(sa.select(User).where(User.email == "demo@example.com")).one()
        assert session.scalar(sa.select(PublicProfile.slug).where(PublicProfile.user_id == demo.id)) == "my-demo"


def test_reseed_also_removes_public_profile_views_of_the_demo_profile(tmp_path) -> None:  # noqa: ANN001
    """공개 화면 조회 기록은 user_id 없이 profile_id만 남는다. 되돌리면 시연 프로필의 것만 지운다."""
    from app.domain.models import EventLog

    engine = sa.create_engine(f"sqlite:///{tmp_path / 'views.db'}")
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as session:
        seed_demo.run_seed(session, email="demo@example.com", password="demo-pass-1234", storage="none")
        demo_profile = session.scalar(sa.select(PublicProfile.id))
        session.add(EventLog(name="portfolio.public_view", user_id=None, props={"profile_id": str(demo_profile)}))
        session.add(EventLog(name="portfolio.public_view", user_id=None, props={"profile_id": str(uuid.uuid4())}))
        session.commit()
        seed_demo.run_seed(session, email="demo@example.com", password="demo-pass-1234", storage="none")
        left = session.scalars(sa.select(EventLog.props).where(EventLog.name == "portfolio.public_view")).all()
        assert [p["profile_id"] for p in left] != [str(demo_profile)] and len(left) == 1
