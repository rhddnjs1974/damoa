"""공통 데이터 모델 테스트.

- 인메모리 SQLite(conftest의 session 픽스처). 데이터는 전부 합성 값이다(실제 이름·학번·응답 아님).
- 지표(M1~M4) 계산 예시 쿼리도 여기서 검증한다 — docs/data-model.md의 계산식과 같은 내용.
- 마지막 테스트는 Alembic 마이그레이션이 모델과 일치하는지 확인한다.
"""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError, StatementError
from sqlalchemy.orm import Session

from app.db import Base
from app.domain.models import (
    AiUsageLog,
    Artifact,
    ArtifactKind,
    Assignment,
    ClassificationEvent,
    ClassificationMethod,
    ConnectionStatus,
    Course,
    CourseModule,
    CourseRelation,
    EventLog,
    File,
    FileOrigin,
    LmsConnection,
    LmsProvider,
    ModuleItem,
    ModuleItemKind,
    ProfileItem,
    ProfileItemKind,
    Project,
    ProjectKind,
    ProjectLink,
    ProjectStatus,
    PublicProfile,
    QuizAttempt,
    QuizMethod,
    RelationSource,
    RelationType,
    SearchEvent,
    SearchResultKind,
    Season,
    Source,
    Submission,
    SubmissionFile,
    SubmissionState,
    SyncRun,
    SyncStatus,
    Term,
    User,
    VocabCard,
)
from app.domain.normalize import parse_term_name, parse_week_no, split_section

BACKEND_DIR = Path(__file__).resolve().parent.parent
KST = timezone(timedelta(hours=9))
UTC = timezone.utc
NOW = datetime(2026, 10, 29, 3, 0, tzinfo=UTC)

EXPECTED_TABLES = {
    "users",
    "lms_connections",
    "terms",
    "courses",
    "course_modules",
    "module_items",
    "assignments",
    "submissions",
    "submission_files",
    "files",
    "file_texts",  # 11/14 추가: 업로드 파일 본문(자동 분류·검색용)
    "similar_pairs",  # 11/16 추가: 유사 파일 정리함
    "assignment_files",  # 11/19 추가: 과제에 내가 붙인 파일
    "project_files",  # 11/16 추가: 프로젝트 산출물(포트폴리오)
    "artifacts",
    "vocab_cards",
    "quiz_attempts",
    "projects",
    "project_links",
    "profile_items",
    "public_profiles",
    "course_relations",
    "sync_runs",
    "classification_events",
    "search_events",
    "ai_usage_logs",
    "event_logs",
    "calendar_events",  # 11/19 추가: 홈 달력 일정(직접 입력 + eClass 일정·공지)
    "feedback",  # 11/20 추가: 앱 안 의견 보내기
    "search_tasks",  # 11/20 추가: 파일럿 탐색 실험 과제
}
EXPECTED_TABLES |= {"similar_labels", "ai_item_grades"}  # 11/20 추가: 사람 검증(유사 파일 정답 쌍, AI 결과 채점)
EXPECTED_TABLES |= {"lecture_highlights"}  # 11/26 추가: 녹음 전사본 출제 암시 카드
EXPECTED_TABLES |= {"collection_files"}  # 12/2 추가: 과목 파일을 모음에도 넣기
EXPECTED_TABLES |= {"course_notes", "note_sections", "note_blocks"}  # 12/4 추가: 과목 통합 노트
EXPECTED_TABLES |= {"course_exams", "course_cards"}  # 12/7 추가: 시험 대비 화면(시험 목록, 내가 더한 칸)
EXPECTED_TABLES |= {"slide_explanations"}  # 12/8 슬라이드별 AI 설명
EXPECTED_TABLES |= {"slide_course_maps", "slide_deck_plans"}  # 12/9 슬라이드 해설: 과목 지도, 강의안 계획


# ---------- 합성 데이터 도우미 ----------


def make_user(session: Session, name: str = "테스트학생A") -> User:
    user = User(display_name=name, email=f"{name.lower()}@example.com")
    session.add(user)
    session.flush()
    return user


def make_term(session: Session, user: User, name: str, external_id: str | None) -> Term:
    parsed = parse_term_name(name)
    term = Term(
        user_id=user.id,
        source=Source.CANVAS if external_id else Source.MANUAL,
        external_id=external_id,
        name=name,
        year=parsed.year,
        season=parsed.season,
        sort_key=parsed.sort_key,
    )
    session.add(term)
    session.flush()
    return term


def make_course(
    session: Session, user: User, term: Term | None, name: str, external_id: str | None
) -> Course:
    _, section = split_section(name)
    course = Course(
        user_id=user.id,
        term_id=term.id if term else None,
        source=Source.CANVAS if external_id else Source.MANUAL,
        external_id=external_id,
        name=name,
        section=section,
    )
    session.add(course)
    session.flush()
    return course


def expect_integrity_error(session: Session) -> None:
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()


# ---------- 스키마 전체 ----------


def test_metadata_has_all_tables() -> None:
    assert set(Base.metadata.tables) == EXPECTED_TABLES


def test_constraint_and_index_names_are_set_and_fit_postgres() -> None:
    # PostgreSQL 식별자 최대 63자. 이름이 고정돼야 마이그레이션이 안정적이다.
    for table in Base.metadata.tables.values():
        for constraint in table.constraints:
            assert constraint.name, f"{table.name}: 이름 없는 제약 {constraint!r}"
            assert len(str(constraint.name)) <= 63, constraint.name
        for index in table.indexes:
            assert index.name and len(str(index.name)) <= 63, index.name


def test_every_foreign_key_declares_ondelete() -> None:
    for table in Base.metadata.tables.values():
        for foreign_key in table.foreign_keys:
            assert foreign_key.ondelete in {"CASCADE", "SET NULL"}, (
                f"{table.name}.{foreign_key.parent.name}"
            )
            # SET NULL이면 컬럼이 NULL을 허용해야 한다
            if foreign_key.ondelete == "SET NULL":
                assert foreign_key.parent.nullable, f"{table.name}.{foreign_key.parent.name}"


# ---------- 현실적인 데이터 한 벌 ----------


def test_realistic_graph_round_trip(session: Session) -> None:
    user = make_user(session)
    connection = LmsConnection(
        user_id=user.id,
        provider=LmsProvider.CANVAS,
        base_url="https://eclass.example.ac.kr",
        external_user_id="900001",
        last_synced_at=NOW,
    )
    session.add(connection)
    session.flush()

    term = make_term(session, user, "2025년 2학기", external_id="501")
    course = make_course(session, user, term, "이산수학 01분반", external_id="70001")
    course.connection_id = connection.id
    course.course_code = "DM-0001"
    course.lms_state = "available"
    course.is_credit = True

    module = CourseModule(
        course_id=course.id,
        source=Source.CANVAS,
        external_id="m-1",
        name="lecture notes",
        position=1,
        week_no=parse_week_no("lecture notes"),
    )
    module.items = [
        ModuleItem(
            source=Source.CANVAS,
            external_id=f"mi-{week}",
            title=f"week{week}",
            kind=ModuleItemKind.EXTERNAL_TOOL,
            position=week,
            week_no=parse_week_no(f"week{week}"),
            external_url=f"https://eclass.example.ac.kr/learningx/lti/items/view/{week}",
        )
        for week in range(1, 15)
    ]
    session.add(module)

    assignment = Assignment(
        course_id=course.id,
        source=Source.CANVAS,
        external_id="a-1",
        title="과제 1: 집합과 명제",
        due_at=datetime(2025, 9, 20, 23, 59, tzinfo=KST),
        points_possible=10.0,
        submission_types=["online_upload"],
        html_url="https://eclass.example.ac.kr/courses/70001/assignments/1",
    )
    session.add(assignment)
    session.flush()

    attachment = File(
        user_id=user.id,
        origin=FileOrigin.LMS_SUBMISSION,
        filename="과제1_풀이.pdf",
        content_type="application/pdf",
        size_bytes=120_000,
        storage_key="u/abc/sub/a-1/과제1_풀이.pdf",
        source=Source.CANVAS,
        external_id="att-1",
        sha256="0" * 64,
        course_id=course.id,
        term_id=term.id,
    )
    submission = Submission(
        assignment_id=assignment.id,
        user_id=user.id,
        source=Source.CANVAS,
        external_id="s-1",
        state=SubmissionState.GRADED,
        submitted_at=datetime(2025, 9, 19, 21, 0, tzinfo=KST),
        graded_at=datetime(2025, 9, 25, 10, 0, tzinfo=KST),
        score=9.5,
        grade="9.5",
    )
    submission.files.append(attachment)
    session.add(submission)

    # 사용자가 올린 필기 자료(과목·주차로 분류됨)
    note_file = File(
        user_id=user.id,
        origin=FileOrigin.USER_UPLOAD,
        filename="3주차_필기.png",
        content_type="image/png",
        size_bytes=80_000,
        storage_key="u/abc/upload/3주차_필기.png",
        course_id=course.id,
        term_id=term.id,
        week_no=3,
    )
    session.add(note_file)

    # 단어장 + 카드 + 퀴즈 1회
    vocab = Artifact(
        user_id=user.id,
        kind=ArtifactKind.VOCAB,
        title="이산수학 용어",
        course_id=course.id,
        week_no=3,
        content={"version": 1},
    )
    vocab.vocab_cards = [
        VocabCard(term="명제", definition="참·거짓을 판별할 수 있는 문장", position=0),
        VocabCard(term="집합", definition="원소의 모임", example="{1, 2, 3}", position=1),
    ]
    session.add(vocab)
    session.flush()
    attempt = QuizAttempt(
        artifact_id=vocab.id,
        user_id=user.id,
        method=QuizMethod.RULE,
        total=2,
        correct=1,
        started_at=NOW,
        finished_at=NOW + timedelta(minutes=2),
        details=[{"card_id": str(vocab.vocab_cards[0].id), "correct": True}],
    )
    session.add(attempt)

    # 프로젝트 + 링크 + 프로젝트 산출물(순서도)
    project = Project(
        user_id=user.id,
        kind=ProjectKind.TEAM_PROJECT,
        title="캡스톤 팀 프로젝트",
        template_key="team_project_v1",
        role="백엔드",
        start_date=date(2026, 9, 1),
        end_date=date(2026, 12, 11),
        related_course_id=course.id,
        sections=[{"key": "goal", "title": "목표", "body": "학습 자료 정리"}],
        is_public=True,
    )
    project.links = [
        ProjectLink(label="GitHub", url="https://github.com/example/demo", position=0),
        ProjectLink(label="발표 자료", url="https://example.com/slides", position=1),
    ]
    session.add(project)
    session.flush()
    flow = Artifact(
        user_id=user.id,
        kind=ArtifactKind.FLOWCHART,
        title="동기화 흐름",
        project_id=project.id,
        content={"version": 1, "nodes": [], "edges": []},
    )
    session.add(flow)

    # 프로필: 만료 있는 자격증(증빙 파일 포함), 만료 없는 수상, 어학 점수
    evidence = File(
        user_id=user.id,
        origin=FileOrigin.PROFILE_EVIDENCE,
        filename="자격증.pdf",
        size_bytes=50_000,
        storage_key="u/abc/profile/자격증.pdf",
    )
    session.add(evidence)
    session.flush()
    session.add_all(
        [
            ProfileItem(
                user_id=user.id,
                kind=ProfileItemKind.LANGUAGE_SCORE,
                title="공인 영어 시험",
                issuer="시험기관",
                acquired_on=date(2025, 1, 10),
                expires_on=date(2027, 1, 10),
                score="900",
                evidence_file_id=evidence.id,
                notify_days_before=30,
                is_public=True,
            ),
            ProfileItem(
                user_id=user.id,
                kind=ProfileItemKind.AWARD,
                title="교내 공모전 장려상",
                acquired_on=date(2025, 11, 1),
            ),
            ProfileItem(
                user_id=user.id,
                kind=ProfileItemKind.CERTIFICATION,
                title="정보 자격증",
                acquired_on=date(2024, 6, 1),
            ),
        ]
    )
    session.add(PublicProfile(user_id=user.id, slug="demo-student", is_enabled=True))

    # 과목 간 관계(과거 과목 → 현재 과목)
    past_term = make_term(session, user, "2021년 1학기", external_id="101")
    past_course = make_course(session, user, past_term, "자료구조 02분반", external_id="10001")
    session.add(
        CourseRelation(
            from_course_id=past_course.id,
            to_course_id=course.id,
            relation_type=RelationType.PREREQUISITE,
            source=RelationSource.MANUAL,
        )
    )

    # 지표 로그 각 1건 이상
    session.add(
        SyncRun(
            user_id=user.id,
            connection_id=connection.id,
            started_at=NOW,
            finished_at=NOW + timedelta(seconds=40),
            status=SyncStatus.SUCCEEDED,
            term_count=2,
            course_count=2,
            assignment_count=1,
            submission_count=1,
            module_count=1,
            file_count=1,
            details={"courses": [{"external_id": "70001", "assignment_count": 1}]},
        )
    )
    session.add(
        ClassificationEvent(
            user_id=user.id,
            file_id=note_file.id,
            suggested_course_id=course.id,
            suggested_week=3,
            method=ClassificationMethod.RULE,
            confidence=0.8,
        )
    )
    session.add(
        SearchEvent(
            user_id=user.id,
            query="집합 과제",
            result_count=3,
            clicked_kind=SearchResultKind.FILE,
            clicked_id=attachment.id,
            clicked_rank=1,
            started_at=NOW,
            ended_at=NOW + timedelta(seconds=12),
            elapsed_ms=12_000,
            success=True,
        )
    )
    session.add(
        AiUsageLog(
            user_id=user.id,
            feature="vocab_quiz",
            provider="example-llm",
            model="example-model-small",
            input_tokens=1200,
            output_tokens=300,
            cost_usd=Decimal("0.000450"),
            latency_ms=900,
        )
    )
    session.add(EventLog(user_id=user.id, name="artifact.created", props={"kind": "VOCAB"}))
    session.commit()

    # --- 새로 읽어서 확인 ---
    session.expire_all()
    loaded = session.get(Course, course.id)
    assert loaded is not None
    assert loaded.section == "01분반"
    assert loaded.term is not None and loaded.term.season == Season.FALL
    assert loaded.term.sort_key == 20253
    assert [item.week_no for item in loaded.modules[0].items] == list(range(1, 15))
    assert loaded.modules[0].week_no is None
    assert loaded.assignments[0].submission_types == ["online_upload"]

    loaded_submission = session.get(Submission, submission.id)
    assert loaded_submission is not None
    assert [f.filename for f in loaded_submission.files] == ["과제1_풀이.pdf"]
    assert loaded_submission.late is False and loaded_submission.missing is False

    loaded_vocab = session.get(Artifact, vocab.id)
    assert loaded_vocab is not None
    assert [card.term for card in loaded_vocab.vocab_cards] == ["명제", "집합"]
    assert loaded_vocab.quiz_attempts[0].correct == 1

    loaded_project = session.get(Project, project.id)
    assert loaded_project is not None
    assert loaded_project.status == ProjectStatus.IN_PROGRESS  # 기본값
    assert [link.label for link in loaded_project.links] == ["GitHub", "발표 자료"]

    assert session.get(LmsConnection, connection.id).status == ConnectionStatus.ACTIVE  # type: ignore[union-attr]
    counts = {
        model.__tablename__: session.scalar(sa.select(sa.func.count()).select_from(model))
        for model in (SyncRun, ClassificationEvent, SearchEvent, AiUsageLog, EventLog)
    }
    assert counts == {
        "sync_runs": 1,
        "classification_events": 1,
        "search_events": 1,
        "ai_usage_logs": 1,
        "event_logs": 1,
    }
    # 공통 컬럼
    assert loaded.created_at.tzinfo is not None
    assert loaded.updated_at >= loaded.created_at


# ---------- 시각(UTC) ----------


def test_datetimes_are_stored_and_returned_as_utc(session: Session) -> None:
    user = make_user(session)
    course = make_course(session, user, None, "선형대수", external_id=None)
    due_kst = datetime(2025, 9, 20, 23, 59, tzinfo=KST)
    session.add(Assignment(course_id=course.id, title="과제", due_at=due_kst))
    session.commit()
    session.expire_all()

    loaded = session.scalars(sa.select(Assignment)).one()
    assert loaded.due_at == due_kst
    assert loaded.due_at is not None and loaded.due_at.utcoffset() == timedelta(0)
    assert (loaded.due_at.hour, loaded.due_at.minute) == (14, 59)

    # timezone이 있는 값으로 비교 조회가 된다
    cutoff = datetime(2025, 9, 21, 0, 0, tzinfo=KST)
    assert session.scalar(
        sa.select(sa.func.count()).select_from(Assignment).where(Assignment.due_at < cutoff)
    ) == 1


def test_naive_datetime_is_rejected(session: Session) -> None:
    user = make_user(session)
    course = make_course(session, user, None, "선형대수", external_id=None)
    session.add(Assignment(course_id=course.id, title="과제", due_at=datetime(2025, 9, 20, 23, 59)))
    with pytest.raises(StatementError, match="timezone"):
        session.flush()
    session.rollback()


# ---------- Enum ----------


def test_enums_are_stored_as_values(session: Session) -> None:
    user = make_user(session)
    make_term(session, user, "2025년 2학기", external_id="501")
    session.commit()
    row = session.execute(sa.text("SELECT source, season FROM terms")).one()
    assert tuple(row) == ("canvas", "FALL")


def test_enum_accepts_value_string_and_rejects_unknown(session: Session) -> None:
    user = make_user(session)
    session.add(Course(user_id=user.id, name="문자열 값", source="canvas", external_id="1"))
    session.flush()
    session.add(Course(user_id=user.id, name="잘못된 값", source="eclass", external_id="2"))
    with pytest.raises(StatementError):
        session.flush()
    session.rollback()


# ---------- 유니크 ----------


def test_course_unique_per_user_source_external_id(session: Session) -> None:
    user_a = make_user(session, "테스트학생A")
    user_b = make_user(session, "테스트학생B")
    make_course(session, user_a, None, "이산수학 01분반", external_id="70001")
    # 다른 사용자는 같은 LMS id를 가져도 된다
    make_course(session, user_b, None, "이산수학 01분반", external_id="70001")
    # 직접 입력(external_id 없음) 과목은 여러 개 가능
    make_course(session, user_a, None, "독학 과목 1", external_id=None)
    make_course(session, user_a, None, "독학 과목 2", external_id=None)
    session.commit()

    session.add(Course(user_id=user_a.id, source=Source.CANVAS, external_id="70001", name="중복"))
    expect_integrity_error(session)


def test_other_unique_constraints(session: Session) -> None:
    user = make_user(session)
    term = make_term(session, user, "2025년 2학기", external_id="501")
    course = make_course(session, user, term, "이산수학 01분반", external_id="70001")
    assignment = Assignment(course_id=course.id, source=Source.CANVAS, external_id="a-1", title="과제 1")
    session.add(assignment)
    session.commit()

    # 같은 학기 id
    session.add(Term(user_id=user.id, source=Source.CANVAS, external_id="501", name="중복", sort_key=1))
    expect_integrity_error(session)
    # 같은 과목 안의 같은 과제 id
    session.add(Assignment(course_id=course.id, source=Source.CANVAS, external_id="a-1", title="중복"))
    expect_integrity_error(session)
    # 과제 하나에 사용자당 제출물 하나
    session.add(Submission(assignment_id=assignment.id, user_id=user.id))
    session.flush()
    session.add(Submission(assignment_id=assignment.id, user_id=user.id))
    expect_integrity_error(session)
    # 같은 LMS 첨부 id의 파일
    for _ in range(2):
        session.add(
            File(
                user_id=user.id,
                origin=FileOrigin.LMS_SUBMISSION,
                filename="a.pdf",
                source=Source.CANVAS,
                external_id="att-1",
            )
        )
    expect_integrity_error(session)
    # 공개 프로필 slug
    other = make_user(session, "테스트학생B")
    session.add(PublicProfile(user_id=user.id, slug="same-slug"))
    session.add(PublicProfile(user_id=other.id, slug="same-slug"))
    expect_integrity_error(session)


# ---------- CHECK ----------


def test_artifact_must_belong_to_course_or_project(session: Session) -> None:
    user = make_user(session)
    session.add(Artifact(user_id=user.id, kind=ArtifactKind.MINDMAP, title="어디에도 속하지 않음"))
    expect_integrity_error(session)

    user = make_user(session)
    project = Project(user_id=user.id, kind=ProjectKind.CONTEST, title="공모전", template_key="contest_v1")
    session.add(project)
    session.flush()
    artifact = Artifact(user_id=user.id, kind=ArtifactKind.MINDMAP, title="프로젝트 소속", project_id=project.id)
    session.add(artifact)
    session.flush()
    assert artifact.is_public is False  # 공개 프로필 표시는 기본 꺼짐


def test_check_constraints(session: Session) -> None:
    user = make_user(session)
    course = make_course(session, user, None, "이산수학", external_id=None)
    vocab = Artifact(user_id=user.id, kind=ArtifactKind.VOCAB, title="단어장", course_id=course.id)
    session.add(vocab)
    session.commit()

    session.add(QuizAttempt(artifact_id=vocab.id, user_id=user.id, total=3, correct=4, started_at=NOW))
    expect_integrity_error(session)

    session.add(
        CourseRelation(from_course_id=course.id, to_course_id=course.id, relation_type=RelationType.RELATED)
    )
    expect_integrity_error(session)

    session.add(
        ProfileItem(
            user_id=user.id,
            kind=ProfileItemKind.CERTIFICATION,
            title="자격증",
            acquired_on=date(2025, 1, 1),
            expires_on=date(2024, 1, 1),
        )
    )
    expect_integrity_error(session)

    session.add(
        Project(
            user_id=user.id,
            kind=ProjectKind.PERSONAL_PROJECT,
            title="거꾸로",
            template_key="personal_v1",
            start_date=date(2026, 5, 1),
            end_date=date(2026, 4, 1),
        )
    )
    expect_integrity_error(session)

    session.add(
        AiUsageLog(feature="x", provider="p", model="m", input_tokens=-1, cost_usd=Decimal("0"))
    )
    expect_integrity_error(session)

    session.add(
        ClassificationEvent(user_id=user.id, method=ClassificationMethod.AI, confidence=1.5)
    )
    expect_integrity_error(session)


# ---------- 삭제 규칙 ----------


def test_deleting_course_cascades_owned_rows_and_keeps_files(session: Session) -> None:
    user = make_user(session)
    course = make_course(session, user, None, "이산수학 01분반", external_id="70001")
    module = CourseModule(course_id=course.id, name="1주차", week_no=1)
    module.items = [ModuleItem(title="week1", kind=ModuleItemKind.FILE)]
    assignment = Assignment(course_id=course.id, title="과제 1")
    session.add_all([module, assignment])
    session.flush()
    file = File(user_id=user.id, origin=FileOrigin.LMS_SUBMISSION, filename="a.pdf", course_id=course.id)
    submission = Submission(assignment_id=assignment.id, user_id=user.id, files=[file])
    artifact = Artifact(user_id=user.id, kind=ArtifactKind.VOCAB, title="단어장", course_id=course.id)
    artifact.vocab_cards = [VocabCard(term="t", definition="d")]
    session.add_all([submission, artifact])
    session.flush()
    event = ClassificationEvent(
        user_id=user.id,
        file_id=file.id,
        suggested_course_id=course.id,
        method=ClassificationMethod.RULE,
    )
    session.add(event)
    session.commit()
    file_id, event_id = file.id, event.id

    session.delete(course)
    session.commit()
    session.expire_all()

    def count(model: type[Base]) -> int:
        return session.scalar(sa.select(sa.func.count()).select_from(model)) or 0

    for model in (CourseModule, ModuleItem, Assignment, Submission, SubmissionFile, Artifact, VocabCard):
        assert count(model) == 0, model.__tablename__
    # 파일과 지표 기록은 남고 과목 연결만 끊긴다
    kept_file = session.get(File, file_id)
    assert kept_file is not None and kept_file.course_id is None
    kept_event = session.get(ClassificationEvent, event_id)
    assert kept_event is not None and kept_event.suggested_course_id is None


def test_deleting_user_keeps_anonymous_cost_logs(session: Session) -> None:
    user = make_user(session)
    make_course(session, user, None, "이산수학", external_id=None)
    session.add_all(
        [
            AiUsageLog(user_id=user.id, feature="vocab_quiz", provider="p", model="m", cost_usd=Decimal("0.01")),
            EventLog(user_id=user.id, name="login"),
            SearchEvent(user_id=user.id, query="개인 검색어"),
        ]
    )
    session.commit()

    session.delete(user)
    session.commit()
    session.expire_all()

    assert session.scalar(sa.select(sa.func.count()).select_from(Course)) == 0
    # 11/20 6번 묶음: 검색 기록도 사람 번호만 비워 남는다(검색어는 탈퇴 함수가 지우기 전에 비운다, tests/test_account.py)
    assert session.scalars(sa.select(SearchEvent)).one().user_id is None
    cost_log = session.scalars(sa.select(AiUsageLog)).one()
    assert cost_log.user_id is None
    assert session.scalars(sa.select(EventLog)).one().user_id is None


# ---------- JSON ----------


def test_json_top_level_changes_are_saved(session: Session) -> None:
    user = make_user(session)
    course = make_course(session, user, None, "이산수학", external_id=None)
    artifact = Artifact(user_id=user.id, kind=ArtifactKind.MINDMAP, title="마인드맵", course_id=course.id)
    assignment = Assignment(course_id=course.id, title="과제")
    session.add_all([artifact, assignment])
    session.commit()

    artifact.content["nodes"] = [{"id": "n1", "label": "집합"}]
    assignment.submission_types.append("online_upload")
    session.commit()
    session.expire_all()

    assert session.get(Artifact, artifact.id).content == {"nodes": [{"id": "n1", "label": "집합"}]}  # type: ignore[union-attr]
    assert session.get(Assignment, assignment.id).submission_types == ["online_upload"]  # type: ignore[union-attr]


# ---------- 학기 정렬 ----------


def test_terms_order_by_sort_key(session: Session) -> None:
    user = make_user(session)
    names = ["2026년 2학기", "기본 학기", "2021년 1학기", "2026년 하계계절학기", "2022년 여름학기", "2026년 1학기"]
    for index, name in enumerate(names):
        make_term(session, user, name, external_id=str(index))
    session.commit()

    ordered = session.scalars(
        sa.select(Term.name).where(Term.user_id == user.id).order_by(Term.sort_key, Term.name)
    ).all()
    assert ordered == ["2021년 1학기", "2022년 여름학기", "2026년 1학기", "2026년 하계계절학기", "2026년 2학기", "기본 학기"]

    # 최근 학기부터 보되 해석 못 한 학기는 여전히 맨 뒤
    newest_first = session.scalars(
        sa.select(Term.name)
        .where(Term.user_id == user.id)
        .order_by(Term.year.is_(None), Term.sort_key.desc())
    ).all()
    assert newest_first == ["2026년 2학기", "2026년 하계계절학기", "2026년 1학기", "2022년 여름학기", "2021년 1학기", "기본 학기"]


# ---------- 지표 계산 예시(docs/data-model.md 6절과 동일) ----------


def test_m1_sync_accuracy(session: Session) -> None:
    user = make_user(session)
    run = SyncRun(
        user_id=user.id,
        status=SyncStatus.SUCCEEDED,
        course_count=67,
        assignment_count=120,
        details={
            "courses": [
                {"external_id": "1", "assignment_count": 5},
                {"external_id": "2", "assignment_count": 3},
                {"external_id": "3", "assignment_count": 0},
            ]
        },
    )
    session.add(run)
    session.commit()

    # 사람이 eClass 화면에서 센 값을 나중에 기록
    run.verified_course_count = 67
    run.verified_assignment_count = 124
    run.verified_details = {
        "courses": [
            {"external_id": "1", "assignment_count": 5},
            {"external_id": "2", "assignment_count": 4},
            {"external_id": "3", "assignment_count": 0},
        ]
    }
    run.verified_at = NOW
    session.commit()

    def count_ratio(got: int, truth: int) -> float:
        return min(got, truth) / max(got, truth) if max(got, truth) else 1.0

    assert count_ratio(run.course_count, run.verified_course_count) == 1.0
    assert round(count_ratio(run.assignment_count, run.verified_assignment_count), 3) == 0.968

    got = {c["external_id"]: c["assignment_count"] for c in run.details["courses"]}
    truth = {c["external_id"]: c["assignment_count"] for c in run.verified_details["courses"]}
    matched = sum(1 for key, value in truth.items() if got.get(key) == value)
    assert matched / len(truth) == pytest.approx(2 / 3)


def test_m2_classification_accuracy(session: Session) -> None:
    user = make_user(session)
    course_a = make_course(session, user, None, "이산수학", external_id=None)
    course_b = make_course(session, user, None, "선형대수", external_id=None)
    rows = [
        # (제안 과목, 제안 주차, 확정 과목, 확정 주차)
        (course_a, 3, course_a, 3),  # 정답
        (course_a, 3, course_a, 4),  # 과목만 맞음
        (course_a, None, course_b, None),  # 오답
        (course_b, None, course_b, None),  # 정답(주차 없음끼리 일치)
    ]
    for suggested, s_week, final, f_week in rows:
        session.add(
            ClassificationEvent(
                user_id=user.id,
                suggested_course_id=suggested.id,
                suggested_week=s_week,
                method=ClassificationMethod.RULE,
                final_course_id=final.id,
                final_week=f_week,
                accepted=(suggested.id == final.id and s_week == f_week),
                experiment_tag="m2-test",
                decided_at=NOW,
            )
        )
    # 아직 확정되지 않은 제안은 계산에서 빠진다
    session.add(ClassificationEvent(user_id=user.id, suggested_course_id=course_a.id, method=ClassificationMethod.AI))
    session.commit()

    decided = sa.and_(ClassificationEvent.decided_at.is_not(None), ClassificationEvent.experiment_tag == "m2-test")
    course_ok = ClassificationEvent.final_course_id == ClassificationEvent.suggested_course_id
    week_ok = ClassificationEvent.final_week.is_not_distinct_from(ClassificationEvent.suggested_week)

    def count(*conditions: sa.ColumnElement[bool]) -> int:
        return session.scalar(sa.select(sa.func.count()).select_from(ClassificationEvent).where(*conditions)) or 0

    total = count(decided)
    assert total == 4
    assert count(decided, course_ok) / total == 0.75  # 과목 정확도
    assert count(decided, course_ok, week_ok) / total == 0.5  # 과목+주차 정확도


def test_m3_search_success_and_time(session: Session) -> None:
    user = make_user(session)
    rows = [
        ("m3-damoa", True, 8_000),
        ("m3-damoa", True, 12_000),
        ("m3-damoa", False, 60_000),
        ("m3-gdrive", True, 30_000),  # 비교 실험: 관찰자가 직접 입력
        ("m3-gdrive", True, 50_000),
    ]
    for tag, success, elapsed in rows:
        session.add(
            SearchEvent(user_id=user.id, query="과제", success=success, elapsed_ms=elapsed, experiment_tag=tag)
        )
    session.commit()

    stats = {
        tag: (rate, avg_ms)
        for tag, rate, avg_ms in session.execute(
            sa.select(
                SearchEvent.experiment_tag,
                sa.func.avg(sa.case((SearchEvent.success.is_(True), 1.0), else_=0.0)),
                sa.func.avg(SearchEvent.elapsed_ms),
            ).group_by(SearchEvent.experiment_tag)
        )
    }
    assert stats["m3-damoa"][0] == pytest.approx(2 / 3)
    assert stats["m3-gdrive"] == (pytest.approx(1.0), pytest.approx(40_000))


def test_m4_monthly_cost_per_user(session: Session) -> None:
    user = make_user(session)
    other = make_user(session, "테스트학생B")
    october = datetime(2026, 10, 1, tzinfo=UTC)
    november = datetime(2026, 11, 1, tzinfo=UTC)
    session.add_all(
        [
            AiUsageLog(user_id=user.id, feature="vocab_quiz", provider="p", model="m",
                       input_tokens=1000, output_tokens=200, cost_usd=Decimal("0.001200"),
                       created_at=datetime(2026, 10, 5, tzinfo=UTC)),
            AiUsageLog(user_id=user.id, feature="classify_file", provider="p", model="m",
                       input_tokens=500, output_tokens=50, cost_usd=Decimal("0.000300"),
                       created_at=datetime(2026, 10, 20, tzinfo=UTC)),
            AiUsageLog(user_id=user.id, feature="vocab_quiz", provider="p", model="m",
                       cost_usd=Decimal("0.500000"), created_at=datetime(2026, 11, 2, tzinfo=UTC)),
            AiUsageLog(user_id=other.id, feature="vocab_quiz", provider="p", model="m",
                       cost_usd=Decimal("0.002000"), created_at=datetime(2026, 10, 9, tzinfo=UTC)),
            # 저장 용량: 실물이 있는 파일만(storage_key가 있는 행) 센다
            File(user_id=user.id, origin=FileOrigin.USER_UPLOAD, filename="a.pdf",
                 size_bytes=3_000_000, storage_key="k/a"),
            File(user_id=user.id, origin=FileOrigin.LMS_SUBMISSION, filename="b.pdf",
                 size_bytes=9_000_000, storage_key=None),
        ]
    )
    session.commit()

    ai_cost = session.scalar(
        sa.select(sa.func.coalesce(sa.func.sum(AiUsageLog.cost_usd), 0)).where(
            AiUsageLog.user_id == user.id,
            AiUsageLog.created_at >= october,
            AiUsageLog.created_at < november,
        )
    )
    assert Decimal(str(ai_cost)).quantize(Decimal("0.000001")) == Decimal("0.001500")

    stored_bytes = session.scalar(
        sa.select(sa.func.coalesce(sa.func.sum(File.size_bytes), 0)).where(
            File.user_id == user.id, File.storage_key.is_not(None)
        )
    )
    assert stored_bytes == 3_000_000

    tokens = session.execute(
        sa.select(AiUsageLog.feature, sa.func.sum(AiUsageLog.input_tokens + AiUsageLog.output_tokens))
        .where(AiUsageLog.user_id == user.id, AiUsageLog.created_at < november)
        .group_by(AiUsageLog.feature)
        .order_by(AiUsageLog.feature)
    ).all()
    assert [tuple(row) for row in tokens] == [("classify_file", 550), ("vocab_quiz", 1200)]


def test_profile_expiry_notification_rule(session: Session) -> None:
    user = make_user(session)
    today = date(2026, 10, 29)
    session.add_all(
        [
            ProfileItem(user_id=user.id, kind=ProfileItemKind.CERTIFICATION, title="곧 만료",
                        expires_on=today + timedelta(days=20), notify_days_before=30),
            ProfileItem(user_id=user.id, kind=ProfileItemKind.CERTIFICATION, title="아직 멀었음",
                        expires_on=today + timedelta(days=200), notify_days_before=30),
            ProfileItem(user_id=user.id, kind=ProfileItemKind.LANGUAGE_SCORE, title="이미 알림 보냄",
                        expires_on=today + timedelta(days=5), notify_days_before=30,
                        expiry_notified_at=NOW),
            ProfileItem(user_id=user.id, kind=ProfileItemKind.AWARD, title="만료 없음"),
        ]
    )
    session.commit()

    # 날짜 계산은 DB마다 문법이 달라 후보만 DB에서 고르고 마지막 비교는 파이썬에서 한다
    candidates = session.scalars(
        sa.select(ProfileItem).where(
            ProfileItem.expires_on.is_not(None),
            ProfileItem.notify_days_before.is_not(None),
            ProfileItem.expiry_notified_at.is_(None),
        )
    ).all()
    due = [
        item.title
        for item in candidates
        if item.expires_on is not None
        and item.notify_days_before is not None
        and item.expires_on - timedelta(days=item.notify_days_before) <= today
    ]
    assert due == ["곧 만료"]


# ---------- Alembic 마이그레이션 ----------


def test_alembic_migration_matches_models(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """upgrade head → 모델과 차이 없음 → downgrade base까지 실제 SQLite 파일로 확인."""
    from alembic import command
    from alembic.autogenerate import compare_metadata
    from alembic.config import Config
    from alembic.migration import MigrationContext

    from app.config import settings

    db_url = f"sqlite:///{(tmp_path / 'migration.db').as_posix()}"
    monkeypatch.setattr(settings, "DATABASE_URL", db_url)  # alembic/env.py가 이 값을 읽는다
    config = Config()  # ini 파일 없이 → env.py가 로깅 설정을 바꾸지 않는다
    config.set_main_option("script_location", str(BACKEND_DIR / "alembic"))

    command.upgrade(config, "head")
    engine = sa.create_engine(db_url)
    try:
        with engine.connect() as connection:
            assert set(sa.inspect(connection).get_table_names()) == EXPECTED_TABLES | {"alembic_version"}
            context = MigrationContext.configure(connection, opts={"compare_type": True})
            assert compare_metadata(context, Base.metadata) == []
    finally:
        engine.dispose()

    command.downgrade(config, "base")
    engine = sa.create_engine(db_url)
    try:
        with engine.connect() as connection:
            assert set(sa.inspect(connection).get_table_names()) == {"alembic_version"}
    finally:
        engine.dispose()
