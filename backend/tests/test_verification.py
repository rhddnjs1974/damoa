"""사람 검증 도구(11/20 6번 묶음, 결정 9). 합성 데이터만 쓴다.

- 팀원만(cohort=team) 화면 API를 쓴다. 다른 사람의 파일·산출물은 404
- 유사 파일 정답 쌍: 시스템 쌍과 같은 과목의 다른 쌍을 반반 섞고, 응답에 어느 쪽인지 없음, 표시한 쌍은 다시 안 나옴
- 저장 때 서버가 시스템 쌍인지와 모집단 크기를 적고, 과목이 다른 비시스템 쌍은 거절
- AI 결과 채점: 처음 결과의 항목 키, 자료 발췌, 1층 근거 결과는 화면에 없고 행에만
- 관리자 집계: 정밀도, 표본 재현율, 층별로 늘린 어림 재현율, 도구별 정확도와 같은 항목의 근거율
- 지워져도 지표용 행은 남고 번호만 비워짐
"""

from __future__ import annotations

import random
import uuid
from typing import Any

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.verification import get_rng
from app.config import settings
from app.domain.models import (
    AiItemGrade,
    Artifact,
    ArtifactKind,
    Course,
    File,
    FileOrigin,
    FileText,
    ItemGrade,
    PairLabel,
    SimilarKind,
    SimilarLabel,
    SimilarPair,
    User,
    UserCohort,
)
from app.domain.services.ai_quality import ground
from app.domain.services.verification import (
    best_excerpt,
    item_views,
    pools,
    sample_pairs,
    save_label,
    similar_label_metrics,
)
from app.main import app as fastapi_app
from tests.conftest import TEST_EMAIL

# 11/26부터 AI 학습 도구는 기본 꺼짐. 이 파일의 시험은 켠 상태로 본다
pytestmark = pytest.mark.usefixtures("ai_tools_on")


def _file(session: Session, user: User, name: str, course: Course | None, text: str = "", size: int = 100) -> File:
    f = File(user_id=user.id, origin=FileOrigin.USER_UPLOAD, filename=name, size_bytes=size,
             course_id=course.id if course else None)
    session.add(f)
    session.flush()
    session.add(FileText(file_id=f.id, method="text", text=text, char_count=len(text)))
    session.flush()
    return f


def _pair(session: Session, user: User, a: File, b: File, kind: SimilarKind = SimilarKind.SIMILAR, score: float = 0.6) -> None:
    x, y = (a.id, b.id) if str(a.id) < str(b.id) else (b.id, a.id)
    session.add(SimilarPair(user_id=user.id, file_a_id=x, file_b_id=y, kind=kind, score=score))
    session.flush()


@pytest.fixture
def world(session: Session, user: User) -> dict[str, Any]:
    """과목 둘(자료구조 파일 4개, 운영체제 파일 3개)과 과목 없는 파일 하나. 시스템 쌍 2개(같은 과목 1, 다른 과목 1)."""
    ds = Course(user_id=user.id, name="자료구조")
    os_ = Course(user_id=user.id, name="운영체제")
    session.add_all([ds, os_])
    session.flush()
    f = {
        "ds1": _file(session, user, "1주 스택.txt", ds, "스택은 나중에 넣은 것을 먼저 꺼내는 자료구조이다\n큐는 먼저 넣은 것을 먼저 꺼낸다"),
        "ds2": _file(session, user, "1주 스택 최종.txt", ds, "스택은 나중에 넣은 것을 먼저 꺼낸다"),
        "ds3": _file(session, user, "2주 트리.txt", ds, "이진 트리는 자식이 둘 이하인 트리"),
        "ds4": _file(session, user, "3주 힙.txt", ds, "힙은 완전 이진 트리"),
        "os1": _file(session, user, "프로세스.txt", os_, "프로세스와 스레드"),
        "os2": _file(session, user, "스케줄링.txt", os_, "라운드 로빈 스케줄링"),
        "os3": _file(session, user, "교착상태.txt", os_, "교착상태 네 조건"),
        "none": _file(session, user, "메모.txt", None, "아무 메모"),
    }
    _pair(session, user, f["ds1"], f["ds2"])
    _pair(session, user, f["ds3"], f["os1"], SimilarKind.NAME, 1.0)
    session.commit()
    return {"ds": ds, "os": os_, "files": f}


@pytest.fixture
def fixed_rng() -> Any:
    fastapi_app.dependency_overrides[get_rng] = lambda: random.Random(7)
    yield
    fastapi_app.dependency_overrides.pop(get_rng, None)


def _ids(pair: dict[str, Any]) -> frozenset[str]:
    return frozenset((pair["a"]["id"], pair["b"]["id"]))


# --- 권한 -------------------------------------------------------------------------------


def test_only_team_members_can_use_the_tool(client: TestClient, session: Session, user: User, world: dict) -> None:
    assert client.get("/api/verification/access").json() == {"allowed": True}
    user.cohort = UserCohort.PILOT
    session.commit()
    assert client.get("/api/verification/access").json() == {"allowed": False}
    for path in ("/api/verification/similar/batch", "/api/verification/ai/artifacts"):
        r = client.get(path)
        assert r.status_code == 403 and r.json()["detail"]["message"] == "팀원만 쓸 수 있습니다"
    files = world["files"]
    r = client.post("/api/verification/similar/labels",
                    json={"file_a_id": str(files["ds1"].id), "file_b_id": str(files["ds2"].id), "label": "same"})
    assert r.status_code == 403


def test_metrics_endpoint_is_admin_only(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ADMIN_EMAILS", "")
    assert client.get("/api/metrics/verification").status_code == 403
    monkeypatch.setattr(settings, "ADMIN_EMAILS", TEST_EMAIL)
    body = client.get("/api/metrics/verification").json()
    assert body["similar"]["labeled"] == 0 and body["similar"]["precision"] is None
    assert set(body["ai"]["tools"]) == {"vocab", "flowchart", "mindmap", "summary", "quiz", "compare"}


# --- 유사 파일 정답 쌍 -------------------------------------------------------------------


def test_pools_count_system_pairs_and_same_course_others(session: Session, user: User, world: dict) -> None:
    p = pools(session, user.id)
    # 같은 과목 쌍: 자료구조 4C2=6, 운영체제 3C2=3 → 9. 그중 시스템 쌍(ds1-ds2) 하나를 빼면 8
    assert p.system_pool == 2 and p.other_pool == 8


def test_batch_mixes_both_kinds_hides_which_and_skips_labeled(
    client: TestClient, session: Session, user: User, world: dict, fixed_rng: None
) -> None:
    files = world["files"]
    body = client.get("/api/verification/similar/batch?size=4").json()
    pairs = body["pairs"]
    assert len(pairs) == 4 and body["progress"] == {"labeled": 0, "candidates": 10}
    system = {frozenset((str(files["ds1"].id), str(files["ds2"].id))), frozenset((str(files["ds3"].id), str(files["os1"].id)))}
    assert sum(1 for p in pairs if _ids(p) in system) == 2  # 반반
    for p in pairs:
        assert set(p) == {"a", "b"}  # 어느 쪽인지·종류·점수·과목이 없다
        assert set(p["a"]) == {"id", "filename", "size_bytes", "chars", "preview"}
        if _ids(p) not in system:  # 시스템이 찾지 않은 쌍은 같은 과목, 과목 없는 파일은 안 나옴
            ca, cb = (session.get(File, uuid.UUID(x)).course_id for x in _ids(p))
            assert ca == cb is not None
    assert str(files["none"].id) not in {x for p in pairs for x in _ids(p)}

    # 표시한 쌍은 다시 나오지 않는다(시스템 쌍 둘을 표시하면 나머지는 시스템이 아닌 쌍으로 채움)
    for a, b, label in ((files["ds1"], files["ds2"], "version"), (files["ds3"], files["os1"], "different")):
        r = client.post("/api/verification/similar/labels", json={"file_a_id": str(b.id), "file_b_id": str(a.id), "label": label})
        assert r.status_code == 200
    again = client.get("/api/verification/similar/batch?size=4").json()
    assert len(again["pairs"]) == 4 and not any(_ids(p) in system for p in again["pairs"])
    assert again["progress"]["labeled"] == 2


def test_saving_records_system_flag_and_pools_and_rejects_cross_course(
    client: TestClient, session: Session, user: User, world: dict
) -> None:
    files = world["files"]
    post = lambda a, b, label: client.post(  # noqa: E731
        "/api/verification/similar/labels", json={"file_a_id": str(a.id), "file_b_id": str(b.id), "label": label})
    assert post(files["ds1"], files["ds2"], "same").status_code == 200
    assert post(files["ds1"], files["ds3"], "different").status_code == 200
    assert post(files["ds3"], files["os1"], "version").status_code == 200  # 과목이 달라도 시스템 쌍이면 받음
    r = post(files["ds1"], files["os2"], "different")  # 과목이 다르고 시스템 쌍도 아님
    assert r.status_code == 400 and "같은 과목" in r.json()["detail"]["message"]
    assert post(files["ds1"], files["ds1"], "same").status_code == 400

    rows = {frozenset((r.file_a_id, r.file_b_id)): r for r in session.scalars(sa.select(SimilarLabel))}
    first = rows[frozenset((files["ds1"].id, files["ds2"].id))]
    assert first.system and first.system_kind == SimilarKind.SIMILAR and first.system_score == 0.6 and first.same_course
    assert (first.system_pool, first.other_pool) == (2, 8)
    other = rows[frozenset((files["ds1"].id, files["ds3"].id))]
    assert not other.system and other.system_kind is None and other.same_course
    assert not rows[frozenset((files["ds3"].id, files["os1"].id))].same_course

    # 다시 고르면 고친다(행은 하나)
    assert post(files["ds2"], files["ds1"], "different").status_code == 200
    session.expire_all()
    assert session.scalar(sa.select(sa.func.count()).select_from(SimilarLabel)) == 3
    assert session.get(SimilarLabel, first.id).label == PairLabel.DIFFERENT


def test_other_users_files_are_not_found(client: TestClient, session: Session, world: dict) -> None:
    other = User(display_name="남", email="other@example.com")
    session.add(other)
    session.flush()
    theirs = _file(session, other, "남의 것.txt", None, "글")
    session.commit()
    r = client.post("/api/verification/similar/labels",
                    json={"file_a_id": str(world["files"]["ds1"].id), "file_b_id": str(theirs.id), "label": "same"})
    assert r.status_code == 404


def test_big_pools_sample_without_listing_every_pair(session: Session, user: User, monkeypatch: pytest.MonkeyPatch) -> None:
    import app.domain.services.verification as v

    monkeypatch.setattr(v, "ENUMERATE_LIMIT", 3)  # 무작위로 두 파일을 고르는 길
    c = Course(user_id=user.id, name="큰 과목")
    session.add(c)
    session.flush()
    files = [_file(session, user, f"{i}.txt", c, f"글 {i}") for i in range(8)]
    _pair(session, user, files[0], files[1])
    session.commit()
    batch = sample_pairs(session, user.id, 10, random.Random(1))
    keys = {frozenset(k) for k in batch}
    assert len(batch) == len(keys) == 10
    assert sum(1 for k in keys if k == frozenset((files[0].id, files[1].id))) == 1


def test_similar_metrics_precision_and_stratified_recall(session: Session, user: User) -> None:
    """시스템 쌍 2개 중 같은 문서 1개(정밀도 0.5), 같은 과목 다른 쌍 표본 2개 중 같은 문서 1개.
    모집단: 시스템 쌍 2개, 다른 쌍 10개 → 어림 같은 문서 = 시스템 2×1/2 = 1, 놓침 10×1/2 = 5 → 재현율 1/6."""
    c = Course(user_id=user.id, name="과목")
    session.add(c)
    session.flush()
    fs = [_file(session, user, f"{i}.txt", c) for i in range(6)]

    def label(i: int, j: int, system: bool, value: PairLabel, kind: SimilarKind | None = None) -> None:
        a, b = sorted((fs[i].id, fs[j].id), key=str)
        session.add(SimilarLabel(user_id=user.id, file_a_id=a, file_b_id=b, label=value, system=system, system_kind=kind,
                                 same_course=True, system_pool=2, other_pool=10))

    label(0, 1, True, PairLabel.SAME, SimilarKind.SAME)
    label(0, 2, True, PairLabel.DIFFERENT, SimilarKind.SIMILAR)
    label(1, 2, False, PairLabel.VERSION)
    label(3, 4, False, PairLabel.DIFFERENT)
    session.commit()
    m = similar_label_metrics(session)
    assert m["labeled"] == 4 and m["labelers"] == 1
    assert m["system"]["positive"] == 1 and m["other"]["version"] == 1
    assert m["precision"] == 0.5 and m["missed_rate"] == 0.5
    assert m["recall_labeled"] == 0.5  # 표본 그대로(실제보다 높음)
    assert m["recall"] == round(1 / 6, 3) and m["recall_groups"] == 1
    assert m["by_kind"]["same"]["precision"] == 1.0 and m["by_kind"]["similar"]["precision"] == 0.0


def test_labels_survive_file_and_user_deletion_with_numbers_cleared(session: Session, user: User, world: dict) -> None:
    files = world["files"]
    save_label(session, user.id, files["ds1"].id, files["ds3"].id, PairLabel.DIFFERENT)
    session.commit()
    session.delete(session.get(File, files["ds3"].id))
    session.commit()
    row = session.scalars(sa.select(SimilarLabel)).one()
    session.refresh(row)
    assert row.file_b_id is None or row.file_a_id is None
    session.delete(session.get(User, user.id))
    session.commit()
    session.refresh(row)
    assert row.user_id is None and row.label == PairLabel.DIFFERENT
    assert similar_label_metrics(session)["labeled"] == 1


def test_withdrawn_labelers_are_left_out_of_estimated_recall_only(session: Session, user: User) -> None:
    """탈퇴로 사람 번호가 빈 표시는 사람마다 묶을 수 없어 어림 재현율에서 빼고, 정밀도 같은 표시 그대로의 값에는 넣는다.

    A: 모집단(시스템 100, 다른 쌍 100), 시스템 쌍 2개 모두 같음, 다른 쌍 2개 모두 다름.
    B: 모집단(시스템 1, 다른 쌍 10000), 시스템 쌍 1개 같음, 다른 쌍 2개 중 1개 같음.
    둘 다 있을 때: 같은 문서 어림 100 + 1, 놓침 어림 0 + 5000 → 101/5101.
    """
    c = Course(user_id=user.id, name="과목")
    session.add(c)
    session.flush()
    fs = [_file(session, user, f"{i}.txt", c) for i in range(6)]
    a_user, b_user = (User(display_name=n, email=f"{n}-{uuid.uuid4().hex[:6]}@example.com") for n in ("a", "b"))
    session.add_all([a_user, b_user])
    session.flush()

    def label(who: User, i: int, j: int, system: bool, value: PairLabel, pools_: tuple[int, int]) -> None:
        x, y = sorted((fs[i].id, fs[j].id), key=str)
        session.add(SimilarLabel(user_id=who.id, file_a_id=x, file_b_id=y, label=value, system=system,
                                 system_kind=SimilarKind.SIMILAR if system else None, same_course=True,
                                 system_pool=pools_[0], other_pool=pools_[1]))
        session.flush()

    for i, j, system, value in ((0, 1, True, PairLabel.SAME), (0, 2, True, PairLabel.SAME),
                                (1, 2, False, PairLabel.DIFFERENT), (3, 4, False, PairLabel.DIFFERENT)):
        label(a_user, i, j, system, value, (100, 100))
    for i, j, system, value in ((0, 1, True, PairLabel.SAME), (1, 2, False, PairLabel.SAME),
                                (3, 4, False, PairLabel.DIFFERENT)):
        label(b_user, i, j, system, value, (1, 10000))
    session.commit()
    before = similar_label_metrics(session)
    assert before["recall"] == round(101 / 5101, 3) and before["recall_groups"] == 2
    assert before["precision"] == 1.0 and before["labeled"] == 7

    # A만 탈퇴: A의 표시는 어림 재현율에서 빠지고(B 혼자 1/5001) 정밀도에는 남는다
    session.execute(sa.update(SimilarLabel).where(SimilarLabel.user_id == a_user.id).values(user_id=None))
    session.commit()
    one = similar_label_metrics(session)
    assert one["recall"] == round(1 / 5001, 3) and one["recall_groups"] == 1 and one["labelers"] == 1
    assert one["precision"] == 1.0 and one["system"]["labeled"] == 3 and one["labeled"] == 7

    # 둘 다 탈퇴: 한 묶음(None)으로 합쳐 B의 모집단 크기로 A의 표본을 늘리지 않는다
    session.execute(sa.update(SimilarLabel).where(SimilarLabel.user_id == b_user.id).values(user_id=None))
    session.commit()
    both = similar_label_metrics(session)
    assert both["recall"] is None and both["recall_groups"] == 0 and both["labelers"] == 0
    assert both["precision"] == 1.0 and both["labeled"] == 7 and both["recall_labeled"] == before["recall_labeled"]


# --- AI 결과 채점 ------------------------------------------------------------------------

LECTURE = "스택은 나중에 넣은 것을 먼저 꺼내는 자료구조이다.\n큐는 먼저 넣은 것을 먼저 꺼낸다.\n\n힙은 완전 이진 트리로 만든다."
VOCAB = {"cards": [
    {"term": "스택", "definition": "나중에 넣은 것을 먼저 꺼내는 자료구조", "example": ""},
    {"term": "큐", "definition": "먼저 넣은 것을 먼저 꺼내는 자료구조", "example": ""},
    {"term": "해시", "definition": "키를 값으로 바꾸는 함수", "example": ""},
]}


@pytest.fixture
def vocab(session: Session, user: User, world: dict) -> Artifact:
    src = _file(session, user, "강의안.txt", world["ds"], LECTURE)
    art = Artifact(user_id=user.id, kind=ArtifactKind.VOCAB, course_id=world["ds"].id, title="단어장",
                   content={"version": 1, "tool": "vocab", "data": VOCAB, "edited": False,
                            "sources": [{"key": f"file:{src.id}", "title": "강의안.txt"}], "note_sources": [],
                            "grounding": ground("vocab", VOCAB, LECTURE)})
    session.add(art)
    session.commit()
    return art


def test_grading_view_shows_items_and_excerpts_without_grounding(client: TestClient, vocab: Artifact) -> None:
    listed = client.get("/api/verification/ai/artifacts").json()["artifacts"]
    assert [(a["id"], a["items"], a["graded"]) for a in listed] == [(str(vocab.id), 3, 0)]
    view = client.get(f"/api/verification/ai/artifacts/{vocab.id}").json()
    assert view["tool"] == "vocab" and view["sources"] == 1 and view["missing_sources"] == 0
    assert [i["key"] for i in view["items"]] == ["cards.0", "cards.1", "cards.2"]
    first = view["items"][0]
    assert first["text"].startswith("스택: ") and first["grade"] is None
    assert first["excerpts"][0]["title"] == "강의안.txt" and "스택은" in first["excerpts"][0]["text"]
    assert "grounded" not in first and "grounding" not in view  # 채점이 끌려가지 않게 규칙 결과는 보이지 않음


def test_grades_store_grounding_and_reject_bad_keys(
    client: TestClient, session: Session, user: User, vocab: Artifact, monkeypatch: pytest.MonkeyPatch
) -> None:
    post = lambda key, grade: client.post(  # noqa: E731
        "/api/verification/ai/grades", json={"artifact_id": str(vocab.id), "key": key, "grade": grade})
    assert post("cards.0", "correct").status_code == 200
    assert post("cards.1", "partial").status_code == 200
    assert post("cards.2", "wrong").status_code == 200
    assert post("cards.9", "wrong").status_code == 400
    assert post("cards.2", "correct").status_code == 200  # 다시 고르면 고침
    rows = {r.item_key: r for r in session.scalars(sa.select(AiItemGrade))}
    assert len(rows) == 3 and rows["cards.2"].grade == ItemGrade.CORRECT
    assert rows["cards.0"].grounded is True and rows["cards.2"].grounded is False  # '해시'는 자료에 없음
    assert client.get(f"/api/verification/ai/artifacts/{vocab.id}").json()["items"][1]["grade"] == "partial"

    monkeypatch.setattr(settings, "ADMIN_EMAILS", TEST_EMAIL)
    ai = client.get("/api/metrics/verification").json()["ai"]
    row = ai["tools"]["vocab"]
    assert (row["graded"], row["artifacts"], row["correct"], row["partial"], row["wrong"]) == (3, 1, 2, 1, 0)
    assert row["accuracy"] == round(2 / 3, 3) and row["accuracy_with_partial"] == round(2.5 / 3, 3)
    assert (row["grounding_checked"], row["grounding_found"], row["grounding_rate"]) == (3, 2, round(2 / 3, 3))
    assert row["found_correct"] == 1 and row["judged"] == 0 and row["agreement"] is None
    assert ai["total"]["graded"] == 3 and ai["tools"]["quiz"]["graded"] == 0


def test_cannot_grade_others_synthetic_or_legacy(client: TestClient, session: Session, user: User, world: dict) -> None:
    other = User(display_name="남", email="other2@example.com")
    session.add(other)
    session.flush()
    oc = Course(user_id=other.id, name="남의 과목")
    session.add(oc)
    session.flush()
    theirs = Artifact(user_id=other.id, kind=ArtifactKind.VOCAB, course_id=oc.id, title="남",
                      content={"tool": "vocab", "data": VOCAB})
    synthetic = Artifact(user_id=user.id, kind=ArtifactKind.VOCAB, course_id=world["ds"].id, title="합성",
                         content={"tool": "vocab", "data": VOCAB, "synthetic": True})
    legacy = Artifact(user_id=user.id, kind=ArtifactKind.VOCAB, course_id=world["ds"].id, title="예전에 고침",
                      content={"tool": "vocab", "data": VOCAB, "edited": True})
    session.add_all([theirs, synthetic, legacy])
    session.commit()
    assert client.get("/api/verification/ai/artifacts").json()["artifacts"] == []
    assert client.get(f"/api/verification/ai/artifacts/{theirs.id}").status_code == 404
    assert client.get(f"/api/verification/ai/artifacts/{synthetic.id}").status_code == 400
    r = client.post("/api/verification/ai/grades", json={"artifact_id": str(legacy.id), "key": "cards.0", "grade": "wrong"})
    assert r.status_code == 400


def test_grades_survive_artifact_deletion(session: Session, user: User, vocab: Artifact, client: TestClient,
                                          monkeypatch: pytest.MonkeyPatch) -> None:
    client.post("/api/verification/ai/grades", json={"artifact_id": str(vocab.id), "key": "cards.0", "grade": "wrong"})
    session.delete(session.get(Artifact, vocab.id))
    session.commit()
    row = session.scalars(sa.select(AiItemGrade)).one()
    session.refresh(row)
    assert row.artifact_id is None and row.tool == "vocab"
    monkeypatch.setattr(settings, "ADMIN_EMAILS", TEST_EMAIL)
    vocab_row = client.get("/api/metrics/verification").json()["ai"]["tools"]["vocab"]
    assert vocab_row["graded"] == 1 and vocab_row["artifacts"] == 0


def test_item_views_cover_every_tool_in_item_key_order() -> None:
    data = {
        "nodes": [{"id": 1, "parent": 0, "text": "연산"}, {"id": 2, "parent": 1, "text": "곱"}],
        "blanks": [{"sentence": "____법칙", "answer": "결합"}],
        "questions": [{"question": "성립하지 않는 것은?", "choices": ["결합", "교환"], "answer_index": 1}],
        "sections": [{"heading": "곱", "points": ["교환법칙 불성립"]}], "key_terms": ["행렬"],
        "missing": [{"concept": "전치"}], "covered": [{"concept": "곱"}], "emphasis": [{"point": "교환"}],
        "mismatches": [{"lecture": "가", "notes": "나", "comment": "다름"}],
    }
    mind = item_views("mindmap", data)
    assert [v["key"] for v in mind] == ["nodes.1", "nodes.2"] and "(위: 연산)" in mind[1]["text"]
    quiz = item_views("quiz", data)
    assert [v["key"] for v in quiz] == ["blanks.0", "questions.0"] and "정답: 교환" in quiz[1]["text"]
    assert quiz[0]["match"][0][1] == "결합법칙"
    assert [v["key"] for v in item_views("summary", data)] == ["sections.0", "key_terms.0"]
    compare = item_views("compare", data)
    assert [v["key"] for v in compare] == ["missing.0", "covered.0", "emphasis.0", "mismatches.0"]
    assert compare[1]["match"][0][0] == "notes" and [s for s, _ in compare[3]["match"]] == ["lecture", "notes"]


def test_best_excerpt_picks_the_window_with_most_key_words() -> None:
    sources = [("가", "아무 상관 없는 글\n" * 30), ("나", "앞부분\n힙은 완전 이진 트리로 만든다\n뒷부분")]
    found = best_excerpt(sources, "힙: 완전 이진 트리")
    assert found is not None and found["title"] == "나" and "힙은 완전 이진 트리" in found["text"]
    assert best_excerpt(sources, "양자 컴퓨터") is None
    long_line = "가나다 " * 400  # 줄바꿈 없는 긴 글(과제 설명)도 잘라서 본다
    cut = best_excerpt([("과제", long_line + "목표 낱말")], "목표 낱말")
    assert cut is not None and len(cut["text"]) <= 400
