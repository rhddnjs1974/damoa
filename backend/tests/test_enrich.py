"""파일 처리 단계(11/26): 과목 사전·교정, 전사본 출제 암시, 필기 인식 흐름, 연관 자료, 상한. 가짜 LLM, 합성 데이터만."""

from __future__ import annotations

import io
import json
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.deps import get_storage_dir
from app.api.enrich import get_enrich_client
from app.domain.enrich.terms import bilingual_pairs, build_dictionary, concepts_of, correct_text, jamo, tokenize
from app.domain.enrich.transcript import find_candidates, looks_like_transcript, parse_transcript
from app.domain.models import (
    AiUsageLog,
    ClassificationEvent,
    Course,
    EventLog,
    File,
    FileOrigin,
    FileText,
    LectureHighlight,
    Season,
    Source,
    Term,
    User,
)
from app.domain.services.enrich import plan_on_upload
from app.domain.services.reuse import REUSE_PROCESSED, REUSE_RELATED
from app.integrations.llm.fake import FakeLlmClient
from app.main import app as fastapi_app


# --- 순수 함수 --------------------------------------------------------------------------------------------------------

def test_tokenize_strips_particles_and_stopwords() -> None:
    words = tokenize("스택은 LIFO 구조이고 큐를 배운다")
    assert "스택" in words and "lifo" in words and "구조" in words
    assert "그리고" not in tokenize("그리고 스택")


def test_dictionary_correction_is_conservative() -> None:
    corpus = ["사과나무 사과나무 사과나무 심리학 심리학 심리학 알고리즘 알고리즘 알고리즘 algorithm algorithm algorithm"]
    d = build_dictionary(corpus)
    assert d["사과나무"] == 3 and d["algorithm"] == 3
    fixed, fixes = correct_text("오늘은 사가나무를 보고 알고리증과 algoritm 이야기", d)
    assert "사과나무를" in fixed  # 조사는 그대로
    assert "알고리즘과" in fixed
    assert "algorithm" in fixed
    assert {(c.before, c.after) for c in fixes} == {("사가나무", "사과나무"), ("알고리증", "알고리즘"), ("algoritm", "algorithm")}
    # 두 음절 낱말이나 사전에 있는 낱말은 바꾸지 않는다
    same, none = correct_text("심리 심리학", d)
    assert same == "심리 심리학" and none == []


def test_jamo_distance_one_for_single_consonant_change() -> None:
    assert jamo("사과") != jamo("사가")
    assert len(jamo("강")) == 3


def test_bilingual_pairs_and_concepts_merge_forms() -> None:
    texts = ["스택(Stack)은 LIFO 구조다. Queue(큐)는 FIFO다."]
    pairs = bilingual_pairs(texts)
    assert pairs["stack"] == "스택" and pairs["queue"] == "큐"
    doc = "stack stack stack push pop 스택 스택" + " 다른 낱말" * 50
    cs = concepts_of(doc, {"스택": 1, "push": 1, "다른": 9, "낱말": 9}, 10, pairs=pairs)
    assert cs[0] == "스택"


def test_transcript_parsing_and_candidates() -> None:
    text = "\n".join([
        "[00:10] 오늘은 스택을 배웁니다.",
        "[01:05] 이건 시험에 반드시 나옵니다. 스택의 push와 pop을 꼭 외워 두세요.",
        "[02:00] 이 부분은 참고만 하세요.",
        "[03:30] 그냥 넘어가겠습니다 이건 중요하지 않아요.",
    ] + [f"[{10 + i:02d}:00] 문장 {i}" for i in range(10)])
    assert looks_like_transcript(text)
    sents = parse_transcript(text)
    assert sents[0].start_sec == 10.0
    cands = find_candidates(sents)
    by_quote = {c.quote: c for c in cands}
    high = next(c for c in cands if "반드시" in c.quote)
    assert high.importance == "high" and high.start_sec == 65.0
    assert any(c.importance == "low" for c in cands)
    assert all(line in text for q in by_quote for line in q.split(chr(10)))


def test_clova_format_is_read() -> None:
    text = "회의\n\n참석자 1 00:23\n이건 중요합니다 꼭 기억해 두세요\n\n참석자 2 01:02\n네 알겠습니다"
    sents = parse_transcript(text)
    hit = next(s for s in sents if "중요" in s.text)
    assert hit.start_sec == 23.0 and next(s for s in sents if "알겠" in s.text).start_sec == 62.0


def _blank_pdf(pages: int) -> bytes:
    from pypdf import PdfWriter

    w = PdfWriter()
    for _ in range(pages):
        w.add_blank_page(width=200, height=200)
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


def test_plan_on_upload() -> None:
    assert plan_on_upload("필기.jpg", "none", 0, b"x")["enrich_status"] == "pending"
    assert plan_on_upload("필기.HEIC", "none", 0, b"x")["enrich_status"] == "skipped"
    assert plan_on_upload("스캔.pdf", "pdf", 0, _blank_pdf(3)) == {
        "enrich_kind": "handwriting", "enrich_status": "pending", "enrich_pages_total": 3}
    assert plan_on_upload("강의.pdf", "pdf", 5000, _blank_pdf(3)) == {}
    assert plan_on_upload("메모.txt", "text", 10, b"hello") == {}


# --- API 흐름 ---------------------------------------------------------------------------------------------------------

@pytest.fixture
def api(client: TestClient, tmp_path: Path) -> Iterator[TestClient]:
    fastapi_app.dependency_overrides[get_storage_dir] = lambda: tmp_path
    yield client
    fastapi_app.dependency_overrides.pop(get_storage_dir, None)


@pytest.fixture
def fake() -> Iterator[FakeLlmClient]:
    f = FakeLlmClient(provider="anthropic", model="claude-opus-5-5", input_tokens=900, output_tokens=200)
    fastapi_app.dependency_overrides[get_enrich_client] = lambda: f
    yield f
    fastapi_app.dependency_overrides.pop(get_enrich_client, None)


@pytest.fixture
def course(session: Session, user: User) -> Course:
    now = datetime.now(UTC)
    term = Term(user_id=user.id, source=Source.CANVAS, external_id="t", name="2026년 2학기", year=2026, season=Season.FALL,
                sort_key=20263, start_at=now - timedelta(days=30), end_at=now + timedelta(days=60))
    session.add(term)
    session.flush()
    c = Course(user_id=user.id, term_id=term.id, source=Source.CANVAS, external_id="ds", name="자료구조 01분반",
               course_code="자료구조 01분반", lms_state="available")
    session.add(c)
    session.commit()
    return c


def _upload(api: TestClient, name: str, data: bytes, **form: str) -> dict:
    res = api.post("/api/files", files=[("files", (name, data, "application/octet-stream"))], data=form)
    assert res.status_code == 201, res.text
    return res.json()["results"][0]["file"]


def test_photo_is_pending_then_recognized_and_reverted(api: TestClient, fake: FakeLlmClient, session: Session) -> None:
    f = _upload(api, "필기.png", b"\x89PNG fake image bytes")
    st = api.get(f"/api/files/{f['id']}/processing").json()
    assert st["kind"] == "handwriting" and st["status"] == "pending"
    assert [p["file_id"] for p in api.get("/api/processing/pending").json()] == [f["id"]]

    fake.reply = json.dumps({"pages": [{"page": 1, "text": "스택은 ⟦손글씨: LIFO⟧ 구조 ⟦빈칸⟧"}]}, ensure_ascii=False)
    res = api.post(f"/api/files/{f['id']}/handwriting/step")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "done" and "⟦손글씨: LIFO⟧" in body["text"] and body["original_text"] == ""
    assert body["blanks_found"] == 1
    assert body["layout"] is None  # 12/2 전 꼴(text 한 칸) 답은 정리 정보 없이 본문만
    assert fake.calls[-1]["attachments"][0].kind == "image"
    logs = session.scalars(sa.select(AiUsageLog).where(AiUsageLog.feature == "enrich.handwriting")).all()
    assert len(logs) == 1 and logs[0].success  # 예약 행은 지워지고 실제 기록 하나

    # 빈칸 추측은 본문을 바꾸지 않는다
    fake.reply = json.dumps({"items": [{"index": 0, "guess": "선입후출", "confidence": "mid", "basis": "스택 설명"}]}, ensure_ascii=False)
    g = api.post(f"/api/files/{f['id']}/blanks").json()
    assert g["blank_guesses"][0]["guess"] == "선입후출" and "선입후출" not in g["text"]

    r = api.post(f"/api/files/{f['id']}/processing/revert").json()
    assert r["text"] == "" and r["original_text"] is None


def test_sparse_pdf_is_read_in_page_chunks(api: TestClient, fake: FakeLlmClient) -> None:
    f = _upload(api, "스캔.pdf", _blank_pdf(8))
    assert api.get(f"/api/files/{f['id']}/processing").json()["pages_total"] == 8
    fake.reply = json.dumps({"pages": [{"page": i, "text": f"{i}쪽 글"} for i in range(1, 7)]}, ensure_ascii=False)
    first = api.post(f"/api/files/{f['id']}/handwriting/step").json()
    assert first["status"] == "running" and first["pages_done"] == 6
    fake.reply = json.dumps({"pages": [{"page": 7, "text": "7쪽 글"}, {"page": 8, "text": "8쪽 글"}]}, ensure_ascii=False)
    done = api.post(f"/api/files/{f['id']}/handwriting/step").json()
    assert done["status"] == "done" and "--- 8쪽 ---" in done["text"] and "1쪽 글" in done["text"]
    assert fake.calls[-1]["attachments"][0].kind == "pdf"


def test_recognized_text_reclassifies_an_unclassified_photo(api: TestClient, fake: FakeLlmClient, session: Session,
                                                            course: Course) -> None:
    # 과목 자료가 있어야 내용으로 찾는다
    _upload(api, "자료구조_스택.txt", ("스택 큐 연결리스트 해시 트리 그래프 " * 30).encode(), course_id=str(course.id))
    f = _upload(api, "IMG_0001.jpg", b"\xff\xd8 fake jpeg")
    assert f["course_id"] is None
    fake.reply = json.dumps({"pages": [{"page": 1, "text": "스택 큐 연결리스트 해시 트리 그래프 " * 10}]}, ensure_ascii=False)
    api.post(f"/api/files/{f['id']}/handwriting/step")
    row = session.get(File, uuid.UUID(f["id"]))
    session.refresh(row)
    assert row.course_id == course.id
    ev = session.scalars(sa.select(ClassificationEvent).where(ClassificationEvent.file_id == row.id)).one()
    assert ev.suggested_course_id == course.id and ev.decided_at is None


def test_transcript_is_corrected_by_ai_then_cards_are_rebuilt(api: TestClient, fake: FakeLlmClient, session: Session,
                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    """11/28 결정: 전사본으로 표시하면 규칙 카드를 먼저 보이고, 본문 AI 교정을 조각마다 한 뒤 카드를 AI로 다시 만든다."""
    from app.domain.services import enrich as svc

    monkeypatch.setattr(svc, "TRANSCRIPT_CHUNK_CHARS", 60)  # 조각을 여럿으로 나눠 이어 하기를 시험
    lines = ["[00:05] 오늘은 스탭을 배웁니다."] + [f"[{i:02d}:00] 평범한 설명 {i}입니다." for i in range(1, 6)]
    lines.insert(3, "[01:30] 이건 시험에 반드시 나옵니다. 스탭의 push와 pop을 꼭 외워 두세요.")
    text = chr(10).join(lines)
    f = _upload(api, "3주차 녹음 전사본.txt", text.encode())
    res = api.post(f"/api/files/{f['id']}/transcript", json={"media_name": "3주차.m4a", "media_seconds": 4500})
    assert res.status_code == 200, res.text
    body = res.json()
    p = body["processing"]
    assert p["kind"] == "transcript" and p["status"] == "pending" and p["media_seconds"] == 4500 and p["pages_total"] > 1
    assert body["highlights"] and all(c["method"] == "rule" for c in body["highlights"])
    assert [x["kind"] for x in api.get("/api/processing/pending").json()] == ["transcript"]

    def fix_reply(**kwargs: object) -> None:
        prompt = str(kwargs.get("prompt") or "")
        rows = [json.loads(ln) for ln in prompt.splitlines() if ln.startswith('{"i"')]
        fake.reply = json.dumps({"lines": [{"i": r["i"], "text": r["text"].replace("스탭", "스택")} for r in rows]},
                                ensure_ascii=False)

    original_complete = fake.complete

    def complete(prompt: str, **kwargs: object):  # noqa: ANN202
        if "받아 적은 글" in prompt:
            fix_reply(prompt=prompt)
        else:
            fake.reply = json.dumps({"items": [{"id": 0, "importance": "high", "corrected": "스택의 push와 pop을 외우기",
                                                "reason": "교수님이 반드시 나온다고 함", "concept": "스택"}]}, ensure_ascii=False)
        return original_complete(prompt, **kwargs)

    monkeypatch.setattr(fake, "complete", complete)
    for _ in range(20):
        step = api.post(f"/api/files/{f['id']}/transcript/step")
        assert step.status_code == 200, step.text
        if step.json()["processing"]["status"] == "done":
            break
    done = step.json()
    assert "스탭" not in done["processing"]["text"] and "[01:30] 이건 시험에" in done["processing"]["text"]
    assert done["processing"]["original_text"] == text
    assert {"from": "스탭을", "to": "스택을", "count": 1, "by": "ai"} in done["processing"]["corrections"]
    cards = done["highlights"]
    assert len(cards) == 1 and cards[0]["method"] == "ai" and cards[0]["start_sec"] == 90.0
    assert all(line in done["processing"]["text"] for line in cards[0]["quote"].split(chr(10)))
    v = api.post(f"/api/highlights/{cards[0]['id']}/verdict", json={"verdict": "agree"}).json()
    assert v["verdict"] == "agree"
    logs = session.scalars(sa.select(AiUsageLog).where(AiUsageLog.feature == "enrich.transcript")).all()
    assert len(logs) == done["processing"]["pages_total"]


def test_ai_line_that_changes_too_much_is_ignored() -> None:
    from app.domain.services.enrich import _fix_line

    assert _fix_line("[00:05] 스탭을 배웁니다.", "[00:09] 스택을 배웁니다.") == "[00:05] 스택을 배웁니다."
    assert _fix_line("[00:05] 스탭을 배웁니다.", "스택이라는 자료구조를 아주 길게 설명하며 새 내용을 더한 문장입니다.") == "[00:05] 스탭을 배웁니다."


def test_transcript_without_ai_uses_rules(api: TestClient) -> None:
    fastapi_app.dependency_overrides[get_enrich_client] = lambda: None
    try:
        text = "[00:01] 이 정리는 꼭 외워 두세요 시험에 나옵니다.\n[00:20] 이건 참고만 하세요."
        f = _upload(api, "녹음.txt", text.encode())
        body = api.post(f"/api/files/{f['id']}/transcript", json={}).json()
        assert {c["importance"] for c in body["highlights"]} == {"high", "low"}
        assert all(c["method"] == "rule" for c in body["highlights"])
        assert "규칙" in (body["processing"]["note"] or "")
    finally:
        fastapi_app.dependency_overrides.pop(get_enrich_client, None)


def test_daily_limit_blocks_with_429(api: TestClient, fake: FakeLlmClient, session: Session, user: User,
                                     monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config import settings

    monkeypatch.setattr(settings, "ENRICH_DAILY", 1)
    session.add(AiUsageLog(user_id=user.id, feature="enrich.handwriting", provider="anthropic", model="m",
                           input_tokens=1, output_tokens=1, success=True))
    session.commit()
    f = _upload(api, "필기.png", b"\x89PNG x")
    res = api.post(f"/api/files/{f['id']}/handwriting/step")
    assert res.status_code == 429 and "오늘" in res.json()["detail"]["message"]


def test_related_files_cross_course_and_reuse_events(api: TestClient, session: Session, user: User, course: Course) -> None:
    now = datetime.now(UTC)
    old_term = Term(user_id=user.id, source=Source.CANVAS, external_id="o", name="2025년 1학기", year=2025,
                    season=Season.SPRING, sort_key=20251, start_at=now - timedelta(days=500), end_at=now - timedelta(days=400))
    session.add(old_term)
    session.flush()
    old = Course(user_id=user.id, term_id=old_term.id, source=Source.CANVAS, external_id="cp", name="컴퓨터프로그래밍",
                 course_code="cp", lms_state="completed")
    session.add(old)
    session.commit()
    a = _upload(api, "알고리즘_스택활용.txt", ("스택 재귀 호출 백트래킹 깊이우선탐색 " * 20 + "다른 이야기 " * 30).encode(),
                course_id=str(course.id))
    b = _upload(api, "프로그래밍_재귀.txt", ("재귀 호출 스택 깊이우선탐색 함수 " * 20 + "또 다른 " * 30).encode(),
                course_id=str(old.id))
    _upload(api, "무관.txt", ("고양이 강아지 동물원 " * 40).encode())
    rel = api.get(f"/api/files/{a['id']}/related").json()
    assert rel and rel[0]["file_id"] == b["id"] and rel[0]["earlier"] is True and rel[0]["course_name"] == "컴퓨터프로그래밍"
    assert api.post("/api/reuse/related", json={"from_file_id": a["id"], "file_id": b["id"]}).status_code == 204
    assert session.scalars(sa.select(EventLog).where(EventLog.name == REUSE_RELATED)).one().props["ref_id"] == b["id"]


def test_reopening_processed_file_next_day_counts_as_reuse(api: TestClient, session: Session) -> None:
    f = _upload(api, "녹음.txt", "[00:01] 이건 꼭 외워 두세요.".encode())
    fastapi_app.dependency_overrides[get_enrich_client] = lambda: None
    try:
        api.post(f"/api/files/{f['id']}/transcript", json={})
        api.get(f"/api/files/{f['id']}/processing", params={"opened": "true"})
        assert session.scalars(sa.select(EventLog).where(EventLog.name == REUSE_PROCESSED)).all() == []
        ft = session.scalars(sa.select(FileText).where(FileText.file_id == uuid.UUID(f["id"]))).one()
        ft.enriched_at = datetime.now(UTC) - timedelta(days=2)
        session.commit()
        api.get(f"/api/files/{f['id']}/processing", params={"opened": "true"})
        assert len(session.scalars(sa.select(EventLog).where(EventLog.name == REUSE_PROCESSED)).all()) == 1
    finally:
        fastapi_app.dependency_overrides.pop(get_enrich_client, None)


def test_other_users_file_is_404(api: TestClient, session: Session) -> None:
    other = User(display_name="남", email="other@example.com", password_hash="x")
    session.add(other)
    session.flush()
    f = File(user_id=other.id, origin=FileOrigin.USER_UPLOAD, filename="남의.png", source=Source.MANUAL)
    session.add(f)
    session.commit()
    assert api.get(f"/api/files/{f.id}/processing").status_code == 404
    assert api.get(f"/api/files/{f.id}/related").status_code == 404
    assert session.scalars(sa.select(LectureHighlight)).all() == []


def test_search_finds_other_form_of_same_concept(api: TestClient) -> None:
    _upload(api, "강의안.txt", "1장 스택(Stack)과 큐(Queue)".encode())
    only_en = _upload(api, "lab3.txt", "implement a stack with push and pop".encode())
    res = api.get("/api/search", params={"q": "스택"}).json()
    ids = [h["id"] for h in res["results"]] if isinstance(res, dict) and "results" in res else [h["id"] for h in res]
    assert only_en["id"] in ids


def test_generic_words_are_not_concepts() -> None:
    doc = "구조 구조 구조 방법 방법 스택 스택 큐 큐 큐"
    cs = concepts_of(doc, {}, 5)
    assert "구조" not in cs and "방법" not in cs and "스택" in cs


def test_enrich_quality_counts_cards_votes_and_cost(session: Session, user: User) -> None:
    from decimal import Decimal

    from app.domain.services.enrich_metrics import enrich_quality

    f = File(user_id=user.id, origin=FileOrigin.USER_UPLOAD, filename="녹음 전사본.txt", source=Source.MANUAL)
    session.add(f)
    session.flush()
    now = datetime.now(UTC)
    session.add(FileText(file_id=f.id, method="text", text="x", char_count=1, enrich_kind="transcript",
                         enrich_status="done", enriched_at=now))
    for verdict in ("agree", "agree", "disagree", None):
        session.add(LectureHighlight(user_id=user.id, file_id=f.id, position=0, importance="high", quote="q",
                                     reason="r", cues=[], method="ai", verdict=verdict))
    session.add(AiUsageLog(user_id=user.id, feature="enrich.highlights", provider="anthropic", model="m",
                           input_tokens=10, output_tokens=5, cost_usd=Decimal("0.02"), success=True))
    session.add(AiUsageLog(user_id=user.id, feature="enrich.highlights", provider="anthropic", model="m",
                           input_tokens=0, output_tokens=0, cost_usd=Decimal("1"), success=False, error="reserved"))
    session.commit()
    q = enrich_quality(session, since=now - timedelta(days=1), until=now + timedelta(days=1), scope=None)
    assert q["transcripts"] == 1
    assert q["highlights"]["ai"] == {"cards": 4, "agree": 2, "disagree": 1, "agree_rate": 0.667}
    assert q["ai"] == [{"feature": "enrich.highlights", "calls": 1, "cost_usd": 0.02, "unknown_cost_calls": 0}]


def test_predicates_are_not_concepts() -> None:
    doc = "스택 스택 큐 나옵니다 나옵니다 됩니다 됩니다 두세요 두세요 꺼낸다 꺼낸다 재귀 재귀"
    cs = concepts_of(doc, {}, 5)
    assert {"나옵니다", "됩니다", "두세요", "꺼낸다"}.isdisjoint(cs) and {"스택", "재귀"} <= set(cs)


# --- 12/2 필기 인식 정리(12/1 회의 8번): 강조, 그림 자리, 주제별 정리본 ----------------------------------------------------

def test_figure_boxes_are_checked_and_marker_is_added() -> None:
    from app.domain.services.enrich import _parse_pages

    reply = json.dumps({"pages": [{"page": 3, "blocks": [{"text": "본문", "topic": "가"}], "figures": [
        {"n": 1, "caption": "그래프", "x": 10, "y": 20, "w": 50, "h": 30},  # 백분율로 돌려준 것
        {"n": 2, "caption": "넘침", "x": 0.8, "y": 0.9, "w": 0.5, "h": 0.5},  # 사진 밖은 잘라 냄
        {"n": 3, "caption": "점", "x": 0.5, "y": 0.5, "w": 0.001, "h": 0.3},  # 너무 작음
        {"n": 1, "caption": "같은 번호", "x": 0.1, "y": 0.1, "w": 0.2, "h": 0.2},
        {"n": 4, "caption": "깨짐", "x": "왼쪽", "y": 0, "w": 0.2, "h": 0.2},
    ]}]}, ensure_ascii=False)
    (page,) = _parse_pages(reply, with_figures=True)
    assert [f["n"] for f in page.figures] == [1, 2]
    assert page.figures[0]["box"] == [0.1, 0.2, 0.5, 0.3]
    assert page.figures[1]["box"] == [0.8, 0.9, 0.2, 0.1]
    # 본문에 [그림 n: …] 줄이 없던 그림은 쪽 끝에 붙인다
    assert page.text == "본문\n[그림 1: 그래프]\n[그림 2: 넘침]"
    # PDF(그림 자리를 받지 않음)는 figures를 읽지 않는다
    (pdf_page,) = _parse_pages(reply)
    assert pdf_page.figures == [] and pdf_page.text == "본문"
    # 12/2 전 꼴
    (old,) = _parse_pages(json.dumps({"pages": [{"page": 1, "text": " 옛 글 "}]}, ensure_ascii=False))
    assert old.text == "옛 글" and old.blocks == [("옛 글", "")]


def test_emphasis_holds_plain_text_for_course_focus() -> None:
    """과목 화면 출제 예상(course_focus.EMPHASIS)이 ⟦강조: 글⟧로 모으므로, 강조 안에는 다른 표시가 없게 고친다."""
    from app.domain.services.course_focus import EMPHASIS
    from app.domain.services.enrich import _flat_emphasis

    cases = {
        "스택은 ⟦강조: ⟦손글씨: 후입선출⟧⟧ 구조": "스택은 ⟦손글씨: ⟦강조: 후입선출⟧⟧ 구조",
        "⟦강조: 4. 원형 큐는 ⟦강조: 배열 끝⟧ 다음⟧": "⟦강조: 4. 원형 큐는⟧ ⟦강조: 배열 끝⟧ ⟦강조: 다음⟧",
        "⟦강조: 복잡도는 ⟦빈칸⟧ 이다⟧": "⟦강조: 복잡도는⟧ ⟦빈칸⟧ ⟦강조: 이다⟧",
        "⟦강조: a ⟦손글씨: x⟧ b⟧": "⟦강조: a⟧ ⟦손글씨: ⟦강조: x⟧⟧ ⟦강조: b⟧",
        "⟦손글씨: 손 ⟦강조: 강⟧⟧ ⟦빈칸⟧ ⟦판독 불가⟧": "⟦손글씨: 손 ⟦강조: 강⟧⟧ ⟦빈칸⟧ ⟦판독 불가⟧",
        "짝 없는 ⟦강조: 열림": "짝 없는 ⟦강조: 열림",
        "표시 없음": "표시 없음",
    }
    for raw, want in cases.items():
        got = _flat_emphasis(raw)
        assert got == want, raw
        assert all("⟦" not in m.group(1) for m in EMPHASIS.finditer(got))
    assert [m.group(1) for m in EMPHASIS.finditer(_flat_emphasis(next(iter(cases))))] == ["후입선출"]


def test_photo_new_form_keeps_original_order_and_adds_layout(api: TestClient, fake: FakeLlmClient, session: Session,
                                                             course: Course) -> None:
    _upload(api, "자료구조_정리.txt", ("알고리즘 스택 큐 " * 5).encode(), course_id=str(course.id))  # 사전: 알고리즘
    f = _upload(api, "필기.jpg", b"\xff\xd8 fake jpeg", course_id=str(course.id))
    fake.reply = json.dumps({"pages": [{"page": 1, "blocks": [
        {"text": "스택은 ⟦강조: ⟦손글씨: 후입선출⟧⟧ 구조", "topic": "스택"},
        {"text": "큐는 ⟦강조: 선입선출⟧\n[그림 1: 큐 그림]", "topic": "큐"},
        {"text": "⟦손글씨: 스택 알고리증 예시⟧", "topic": " 스택 "},
    ], "figures": [{"n": 1, "caption": "큐 그림", "x": 0.1, "y": 0.5, "w": 0.4, "h": 0.25}]}]}, ensure_ascii=False)
    body = api.post(f"/api/files/{f['id']}/handwriting/step").json()
    assert body["status"] == "done"
    # 본문은 원래 놓인 차례 그대로(분류·검색·유사 파일이 쓰는 글). 강조한 손글씨는 손글씨 안의 강조로 고친다
    assert body["text"] == ("스택은 ⟦손글씨: ⟦강조: 후입선출⟧⟧ 구조\n큐는 ⟦강조: 선입선출⟧\n[그림 1: 큐 그림]\n"
                            "⟦손글씨: 스택 알고리즘 예시⟧")
    layout = body["layout"]
    assert layout["figures"] == [{"page": 1, "n": 1, "caption": "큐 그림", "box": [0.1, 0.5, 0.4, 0.25]}]
    # 정리본: 같은 주제(띄어쓰기 무시)를 처음 나온 차례대로 묶고, 본문과 같은 사전 교정을 한다
    assert layout["topics"] == [
        {"title": "스택", "parts": [{"page": 1, "text": "스택은 ⟦손글씨: ⟦강조: 후입선출⟧⟧ 구조\n⟦손글씨: 스택 알고리즘 예시⟧"}]},
        {"title": "큐", "parts": [{"page": 1, "text": "큐는 ⟦강조: 선입선출⟧\n[그림 1: 큐 그림]"}]},
    ]
    call = fake.calls[-1]
    assert "figures" in call["json_schema"]["properties"]["pages"]["items"]["properties"]
    assert "⟦강조: " in call["prompt"] and "[그림 n: 짧은 설명]" in call["prompt"]
    assert len([c for c in fake.calls if c["attachments"]]) == 1  # 정리본을 받느라 호출이 늘지 않는다

    # 처리 전으로 되돌리면 정리 정보도 없어진다
    ft = session.scalars(sa.select(FileText).where(FileText.file_id == uuid.UUID(f["id"]))).one()
    assert ft.enrich_layout is not None
    r = api.post(f"/api/files/{f['id']}/processing/revert").json()
    assert r["layout"] is None
    session.refresh(ft)
    assert ft.enrich_layout is None


def test_pdf_topics_merge_across_chunks_without_figures(api: TestClient, fake: FakeLlmClient) -> None:
    f = _upload(api, "스캔필기.pdf", _blank_pdf(8))
    fake.reply = json.dumps({"pages": [
        {"page": 1, "blocks": [{"text": "스택 정의", "topic": "스택"}, {"text": "[그림: 스택 그림]", "topic": "스택"}]},
        {"page": 2, "blocks": [{"text": "큐 정의", "topic": "큐"}]},
    ] + [{"page": i, "blocks": [{"text": f"{i}쪽 글", "topic": "기타 메모"}]} for i in range(3, 7)]}, ensure_ascii=False)
    first = api.post(f"/api/files/{f['id']}/handwriting/step").json()
    assert first["status"] == "running" and first["layout"] is None  # 끝나기 전에는 보이지 않는다
    assert "figures" not in fake.calls[-1]["json_schema"]["properties"]["pages"]["items"]["properties"]
    fake.reply = json.dumps({"pages": [
        {"page": 7, "blocks": [{"text": "스택 활용 ⟦강조: 괄호 검사⟧", "topic": "스택"}]},
        {"page": 8, "blocks": [{"text": "큐 활용", "topic": "큐"}],
         "figures": [{"n": 1, "caption": "무시", "x": 0, "y": 0, "w": 1, "h": 1}]},
    ]}, ensure_ascii=False)
    done = api.post(f"/api/files/{f['id']}/handwriting/step").json()
    assert "앞 쪽에서 쓴 주제 이름입니다" in fake.calls[-1]["prompt"] and "스택, 큐, 기타 메모" in fake.calls[-1]["prompt"]
    assert done["status"] == "done" and "--- 7쪽 ---\n스택 활용 ⟦강조: 괄호 검사⟧" in done["text"]
    topics = {t["title"]: t["parts"] for t in done["layout"]["topics"]}
    assert list(topics) == ["스택", "큐", "기타 메모"]
    assert topics["스택"] == [{"page": 1, "text": "스택 정의\n[그림: 스택 그림]"}, {"page": 7, "text": "스택 활용 ⟦강조: 괄호 검사⟧"}]
    assert topics["큐"] == [{"page": 2, "text": "큐 정의"}, {"page": 8, "text": "큐 활용"}]
    assert done["layout"]["figures"] == []

    # '손글씨 다시 읽기'를 누르면 이전 정리 정보를 비우고 처음부터 쌓는다
    again = api.post(f"/api/files/{f['id']}/handwriting").json()
    assert again["status"] == "pending" and again["layout"] is None


def test_result_saved_before_layout_still_opens(api: TestClient, session: Session, user: User) -> None:
    """12/2 전에 인식해 정리 정보 없이 저장된 결과도 본문 그대로 열린다."""
    f = File(user_id=user.id, origin=FileOrigin.USER_UPLOAD, filename="옛 필기.jpg", source=Source.MANUAL)
    session.add(f)
    session.flush()
    session.add(FileText(file_id=f.id, method="ocr", text="스택은 ⟦손글씨: LIFO⟧ [그림: 스택 그림]", char_count=10,
                         original_text="", enrich_kind="handwriting", enrich_status="done", enriched_at=datetime.now(UTC)))
    session.commit()
    body = api.get(f"/api/files/{f.id}/processing").json()
    assert body["status"] == "done" and body["layout"] is None and "⟦손글씨: LIFO⟧" in body["text"]


def _course(session: Session, user: User, like: Course, name: str) -> Course:
    c = Course(user_id=user.id, term_id=like.term_id, source=Source.CANVAS, external_id=name, name=name, course_code=name,
               lms_state="available")
    session.add(c)
    session.commit()
    return c


def test_assignments_of_other_courses_need_more_than_template_words(
    api: TestClient, session: Session, user: User, course: Course
) -> None:
    # 12/6 김민성: CAD와 운영체제 과제물이 이어졌다. 다른 과목 과제물끼리는 개념 두 개만 겹쳐서는 잇지 않는다
    os_ = _course(session, user, course, "운영체제")
    mine = _upload(api, "과제1_보고서.txt", ("실험환경 결과분석 큐정렬 " * 20 + "연결리스트 해시테이블 " * 30).encode(),
                   course_id=str(course.id))
    theirs = _upload(api, "과제2_보고서.txt", ("실험환경 결과분석 스케줄러 " * 20 + "페이지교체 세마포어 " * 30).encode(),
                     course_id=str(os_.id))
    lecture = _upload(api, "강의안_실험.txt", ("실험환경 결과분석 측정방법 " * 20 + "오차막대 표본추출 " * 30).encode(),
                      course_id=str(os_.id))
    rel = [r["file_id"] for r in api.get(f"/api/files/{mine['id']}/related").json()]
    assert lecture["id"] in rel and theirs["id"] not in rel


def test_course_overlap_links_courses_by_lecture_content(
    api: TestClient, session: Session, user: User, course: Course
) -> None:
    # 12/6 김민성: 교육과정표에 없는 같은 학기 과목(3차원 기계지능 ↔ 컴퓨터그래픽스)도 자료 내용으로 잇는다
    from app.domain.services.enrich import course_overlaps

    cg = _course(session, user, course, "컴퓨터그래픽스")
    once = _course(session, user, course, "운영체제")
    _upload(api, "강의안_5주차.txt", ("좌표변환 투영행렬 동차좌표 " * 20 + "기계지능 " * 30).encode(), course_id=str(course.id))
    _upload(api, "강의안_6주차.txt", ("투영행렬 깊이버퍼 동차좌표 " * 20 + "점구름 " * 30).encode(), course_id=str(course.id))
    _upload(api, "강의안_7주차.txt", ("동차좌표 투영행렬 셰이더 " * 20 + "그래픽스 " * 30).encode(), course_id=str(cg.id))
    _upload(api, "강의안_8주차.txt", ("깊이버퍼 좌표변환 래스터화 " * 20 + "파이프라인 " * 30).encode(), course_id=str(cg.id))
    _upload(api, "강의안_1주차.txt", ("점구름 프로세스 스레드 " * 20 + "커널 " * 30).encode(), course_id=str(once.id))
    rows = course_overlaps(session, user, course)
    assert [r.course_name for r in rows] == ["컴퓨터그래픽스"]  # 운영체제는 자료 한 쌍만 겹침
    cg_row = rows[0]
    assert cg_row.pair_count >= 2 and "투영행렬" in cg_row.shared and len(cg_row.examples) == 2
    assert course_overlaps(session, user, course, exclude=[cg.id]) == []
