"""슬라이드별 해설(app/domain/services/slides.py, app/api/slides.py). 과목 지도 → 강의안 계획 → 묶음 쓰기. 합성 데이터와 가짜 LLM만."""

from __future__ import annotations

import base64

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.domain.models import AiUsageLog, Course, File, SlideCourseMap, SlideDeckPlan, SlideExplanation, User
from app.domain.services import slides as svc
from tests.test_course_notes import Replies, _use, api, course, materials  # noqa: F401  (픽스처를 같이 쓴다)

MAP = {"overview": "파이프라인에서 캐시로 이어진다.", "decks": [
    {"deck": "D1", "title": "파이프라인", "summary": "명령어를 겹쳐 실행", "concepts": ["단계"], "builds_on": [], "leads_to": ["D2"]},
    {"deck": "D2", "title": "캐시", "summary": "지역성", "concepts": ["적중률"], "builds_on": ["D1", "D9"], "leads_to": []},
]}
PLAN = {"overview": "다섯 단계와 클럭 주기를 차례로 본다.",
        "sections": [{"title": "파이프라인 단계", "start": 1, "end": 3, "goal": "단계 이해"},
                     {"title": "엉터리", "start": 5, "end": 2, "goal": ""}],
        "pages": [{"page": 1, "role": "title", "depth": "brief", "points": [], "connect": "", "emphasis": ""},
                  {"page": 2, "role": "concept", "depth": "deep", "points": ["다섯 단계"], "connect": "1쪽에 이어",
                   "emphasis": "시험에 꼭 냄"},
                  {"page": 3, "role": "weird", "depth": "huge", "points": ["클럭"], "connect": "", "emphasis": ""},
                  {"page": 99, "role": "concept", "depth": "deep", "points": [], "connect": "", "emphasis": ""}]}
WRITE = {"pages": [
    {"page": 2, "summary": "다섯 단계 겹쳐 실행", "text": "파이프라인은 명령어를 다섯 단계로 나눠 겹쳐 실행한다.\n\n### 시험 포인트\n- 단계 수",
     "terms": [{"name": "파이프라인", "text": "겹쳐 실행"}, {"name": "파이프라인", "text": "중복"}]},
    {"page": 3, "summary": "클럭 주기", "text": "가장 긴 단계가 클럭 주기를 정한다.", "terms": [{"name": "파이프라인", "text": "앞 쪽과 겹침"}]},
    {"page": 99, "summary": "", "text": "보내지 않은 쪽", "terms": []},
]}
JPEG = base64.b64encode(b"\xff\xd8\xff\xe0fake-jpeg").decode()
PAGES = [{"page": 1, "text": "Computer Architecture Week 3"},
         {"page": 2, "text": "Pipelining overlaps five stages", "image": JPEG},
         {"page": 3, "text": "The longest stage sets the clock cycle"}]


def test_course_lists_lecture_pdfs_and_notes_recordings(api: TestClient, materials: dict[str, File], course: Course) -> None:
    _use(Replies(MAP))
    got = api.get(f"/api/courses/{course.id}/slides").json()
    assert got["can_write"] is True and got["map_ready"] is False
    assert [d["filename"] for d in got["decks"]] == ["강의안 3주 파이프라인.pdf", "강의안 11주.pdf"]
    kinds = {(c["kind"], c["filename"]) for c in got["companions"]}
    assert ("note", "필기.jpg") in kinds
    assert ("highlight", "4주 녹음 전사본.txt") in kinds and ("transcript", "4주 녹음 전사본.txt") in kinds
    assert all(c["kind"] != "lecture" for c in got["companions"])


def test_map_then_plan_then_write(api: TestClient, session: Session, user: User, course: Course,
                                  materials: dict[str, File]) -> None:
    llm = Replies(MAP, PLAN, WRITE)
    _use(llm)
    lec = materials["lec"]
    # 계획 전에 쓰면 409
    assert api.post(f"/api/files/{lec.id}/slides/write", json={"pages": PAGES}).status_code == 409

    # 1. 과목 지도: 강의안 두 개 글을 모두 읽고, 없는 D번호는 버린다
    assert api.post(f"/api/courses/{course.id}/slides/map").json() == {"ready": True}
    prompt = str(llm.calls[0]["prompt"])
    assert "[D1] 3주차 강의안 3주 파이프라인.pdf" in prompt and "캐시는 지역성을 쓴다" in prompt
    m = session.scalar(sa.select(SlideCourseMap))
    assert m.data["decks"][str(materials["later"].id)]["builds_on"] == [str(lec.id)]
    assert api.get(f"/api/courses/{course.id}/slides").json()["map_ready"] is True
    api.post(f"/api/courses/{course.id}/slides/map")
    assert len(llm.calls) == 1  # 강의안이 그대로면 다시 쓰지 않는다

    # 2. 강의안 계획: 모든 쪽 글과 그림, 과목 지도의 자리를 보내고, 틀린 값은 고친다
    got = api.post(f"/api/files/{lec.id}/slides/plan", json={"pages": PAGES}).json()
    prompt = str(llm.calls[1]["prompt"])
    assert "[과목 전체 흐름]" in prompt and "뒤에서 이어지는 것" in prompt and "[3쪽] The longest stage" in prompt
    assert "첨부한 이미지는 순서대로 2쪽" in prompt and len(llm.calls[1]["attachments"]) == 1
    # 12/9 계획은 강의안 내용만으로 쓴다(수강생끼리 나눠 쓰므로 내 녹음·필기를 넣지 않음)
    assert "녹음" not in prompt and "필기" not in prompt and "emphasis" not in str(llm.calls[1]["json_schema"])
    plan = got["plan"]
    assert plan["page_count"] == 3 and plan["title"] == "파이프라인"
    assert [s["title"] for s in plan["sections"]] == ["파이프라인 단계"]  # 시작이 끝보다 뒤인 절은 버림
    assert plan["chunks"] == [[1, 2, 3]] and got["explanations"] == []
    row = session.scalar(sa.select(SlideDeckPlan))
    assert row.data["pages"]["3"]["role"] == "other" and row.data["pages"]["3"]["depth"] == "normal"
    assert "99" not in row.data["pages"]
    assert "points" not in str(plan)  # 쪽마다 계획(내부 지시)은 화면에 보내지 않는다

    # 3. 묶음 쓰기: 계획 전체와 쓸 쪽, 그 쪽 깊이·절을 보낸다
    got = api.post(f"/api/files/{lec.id}/slides/write", json={"pages": PAGES}).json()
    prompt, head = str(llm.calls[2]["prompt"]), str(llm.calls[2]["cache_prefix"])
    # 묶음마다 같은 앞부분(과목 흐름·계획·쓰는 법)은 캐시로, 이 묶음 쪽 글은 뒤에
    assert "[쪽마다 계획]" in head and "2쪽 (concept, 깊게): 다섯 단계 / 이을 말: 1쪽에 이어" in head
    assert "[과목 전체 흐름]" in head and "[쓸 쪽]" not in head and "교수님 강조" not in head
    assert "[2쪽] 깊이: deep / 절: 파이프라인 단계" in prompt and "[쪽마다 계획]" not in prompt
    assert llm.calls[1]["cache_prefix"] is None
    assert len(llm.calls[2]["attachments"]) == 0  # 한 쪽이라도 그림이 없으면 그림 없이(순서가 어긋나지 않게)
    ex = {e["page"]: e for e in got["explanations"]}
    assert set(ex) == {2, 3}  # AI가 빠뜨린 1쪽은 비워 두고 다음에 다시 쓴다
    assert ex[2]["terms"] == [{"name": "파이프라인", "text": "겹쳐 실행"}]
    assert ex[3]["terms"] == []  # 앞 쪽에서 이미 낸 용어는 다시 내지 않는다
    assert "\n\n### 시험 포인트\n- 단계 수" in ex[2]["text"]
    # 빠진 쪽만 다시 부르고, 이미 쓴 쪽만 보내면 AI를 부르지 않는다
    api.post(f"/api/files/{lec.id}/slides/write", json={"pages": PAGES})
    assert len(llm.calls) == 4 and "[1쪽] 깊이: brief" in str(llm.calls[3]["prompt"])
    assert "[2쪽] 깊이" not in str(llm.calls[3]["prompt"])
    api.post(f"/api/files/{lec.id}/slides/write", json={"pages": PAGES[1:]})
    assert len(llm.calls) == 4
    assert session.scalar(sa.select(sa.func.count()).select_from(SlideExplanation)) == 2
    assert session.scalar(sa.select(sa.func.count()).select_from(AiUsageLog).where(AiUsageLog.feature == "note.slide")) == 4


def test_chunks_follow_depth() -> None:
    pages = {n: {"depth": "deep"} for n in range(1, 8)} | {n: {"depth": "brief"} for n in range(8, 20)}
    chunks = svc._chunks(pages, 19)
    assert chunks[0] == [1, 2, 3] and all(len(c) <= svc.CHUNK_PAGES for c in chunks)
    assert sum(len(c) for c in chunks) == 19


def test_old_version_is_rewritten(api: TestClient, session: Session, user: User, course: Course,
                                  materials: dict[str, File]) -> None:
    lec = materials["lec"]
    session.add(SlideExplanation(user_id=user.id, file_id=lec.id, page=2, text="옛 짧은 설명", terms=[], version=2))
    session.commit()
    assert api.get(f"/api/files/{lec.id}/slides").json() == {"plan": None, "explanations": []}  # 옛 판은 없는 것으로
    llm = Replies(PLAN, WRITE)
    _use(llm)
    api.post(f"/api/files/{lec.id}/slides/plan", json={"pages": PAGES})
    got = api.post(f"/api/files/{lec.id}/slides/write", json={"pages": PAGES[1:2]}).json()
    assert [e["page"] for e in got["explanations"]] == [2] and got["explanations"][0]["text"].startswith("파이프라인은")
    assert "첨부한 이미지는 순서대로 2쪽" in str(llm.calls[1]["prompt"])


def test_non_pdf_or_others_file_is_404_and_no_ai_is_503(api: TestClient, materials: dict[str, File]) -> None:
    _use(None)
    assert api.post(f"/api/files/{materials['lec'].id}/slides/plan", json={"pages": PAGES}).status_code == 503
    assert api.get(f"/api/files/{materials['hand'].id}/slides").status_code == 404
    assert api.get(f"/api/files/{materials['lec'].id}/slides").json() == {"plan": None, "explanations": []}


def _classmate(session: Session, course: Course, materials: dict[str, File]) -> tuple[User, Course, dict[str, File]]:
    """같은 eClass 강의안(내용이 같은 파일)을 가진 다른 수강생. 그 사람 녹음은 없다."""
    from tests.test_course_notes import _file, _term

    other = User(display_name="다른학생", email="other@damoa.test", password_hash="x")
    session.add(other)
    session.flush()
    from app.domain.models import Season

    term = _term(session, other, "t-other", "2026년 2학기", 2026, Season.FALL, 20263)
    c = Course(user_id=other.id, term_id=term.id, source=course.source, external_id="ca", name=course.name,
               course_code=course.course_code, lms_state="available")
    session.add(c)
    session.commit()
    texts = {"lec": "파이프라인은 명령어를 다섯 단계로 나눠 겹쳐 실행한다.", "later": "캐시는 지역성을 쓴다. 적중률 = 적중 / 접근"}
    files = {k: _file(session, other, c, materials[k].filename, week=materials[k].week_no, text=t, day=1)
             for k, t in texts.items()}
    for k, f in files.items():
        f.sha256 = materials[k].sha256
    session.commit()
    return other, c, files


def test_classmates_share_map_plan_and_explanations(session: Session, user: User, course: Course,
                                                    materials: dict[str, File]) -> None:
    materials["lec"].sha256, materials["later"].sha256 = "a" * 64, "b" * 64
    session.commit()
    limits = svc.notes.NoteLimits(daily=100, monthly_budget_usd=100.0)
    pages = [svc.PageIn(**p) for p in PAGES]
    llm = Replies(MAP, PLAN, WRITE)
    svc.build_map(session, user, course, llm, limits)
    mine = svc.build_plan(session, user, course, materials["lec"], pages, llm, limits)
    svc.write(session, user, course, materials["lec"], pages, llm, limits)
    assert len(llm.calls) == 3 and mine.share_key and mine.data["origin"]
    mine.data = {**mine.data, "emphasis": {"2": "내 녹음에서 나온 강조"}, "emphasis_key": "k"}
    session.commit()

    other, c, files = _classmate(session, course, materials)
    llm2 = Replies(WRITE)
    m = svc.build_map(session, other, c, llm2, limits)
    # 지도는 그 사람 파일 id로 바꿔 옮긴다
    assert m.data["decks"][str(files["later"].id)]["builds_on"] == [str(files["lec"].id)]
    theirs = svc.build_plan(session, other, c, files["lec"], pages, llm2, limits)
    assert llm2.calls == []  # 지도·계획은 AI를 부르지 않는다
    assert theirs.data["origin"] == mine.data["origin"] and theirs.data["chunks"] == mine.data["chunks"]
    assert "emphasis" not in theirs.data and "emphasis_key" not in theirs.data  # 남의 녹음 강조는 옮기지 않는다
    got = {e.page: e for e in svc.current(svc.explanations(session, files["lec"]))}
    assert set(got) == {2, 3} and got[2].user_id == other.id and got[2].text.startswith("파이프라인은")
    # 아직 아무도 쓰지 않은 1쪽만 AI로 쓴다
    svc.write(session, other, c, files["lec"], pages, llm2, limits)
    assert len(llm2.calls) == 1 and "[1쪽] 깊이" in str(llm2.calls[0]["prompt"]) and "[2쪽]" not in str(llm2.calls[0]["prompt"])


def test_no_sharing_without_file_contents_or_with_other_decks(session: Session, user: User, course: Course,
                                                              materials: dict[str, File]) -> None:
    limits = svc.notes.NoteLimits(daily=100, monthly_budget_usd=100.0)
    llm = Replies(MAP, PLAN, WRITE)
    svc.build_map(session, user, course, llm, limits)
    plan = svc.build_plan(session, user, course, materials["lec"], [svc.PageIn(**p) for p in PAGES], llm, limits)
    assert plan.share_key is None  # 파일 내용 지문이 없으면 나누지 않는다
    materials["lec"].sha256, materials["later"].sha256 = "a" * 64, "b" * 64
    items = svc._deck_items(session, user, course)
    key = svc.map_share_key(course, items)
    # 강의안이 하나라도 다르면(내가 올린 강의안이 더 있으면) 다른 묶음이다
    assert svc.map_share_key(course, items[:1]) != key and key is not None


def test_emphasis_comes_from_my_recordings(api: TestClient, session: Session, user: User, course: Course,
                                           materials: dict[str, File]) -> None:
    from app.domain.models import LectureHighlight
    from tests.test_course_notes import _file

    rec = _file(session, user, course, "3주 녹음 전사본.txt", week=3, day=4, enrich_kind="transcript", enrich_status="done",
                text="[00:20] 파이프라인 다섯 단계는 시험에 꼭 냅니다")
    session.add(LectureHighlight(user_id=user.id, file_id=rec.id, position=0, start_sec=20.0, importance="high",
                                 quote="파이프라인 다섯 단계는 시험에 꼭 냅니다", corrected=None, reason="시험에 꼭",
                                 concept="파이프라인", cues=["시험에"], method="rule"))
    session.commit()
    lec = materials["lec"]
    llm = Replies(MAP, PLAN, {"pages": [{"page": 2, "emphasis": "다섯 단계를 시험에 낸다고 했다."},
                                        {"page": 40, "emphasis": "없는 쪽"}]})
    _use(llm)
    api.post(f"/api/courses/{course.id}/slides/map")
    got = api.post(f"/api/files/{lec.id}/slides/plan", json={"pages": PAGES}).json()
    assert got["plan"]["needs_emphasis"] is True and got["plan"]["emphasis"] == {}
    got = api.post(f"/api/files/{lec.id}/slides/emphasis").json()
    prompt = str(llm.calls[2]["prompt"])
    assert "[그 주 녹음]" in prompt and "시험에 꼭 냅니다" in prompt and "필기" not in prompt
    assert got["plan"]["emphasis"] == {"2": "다섯 단계를 시험에 낸다고 했다."} and got["plan"]["needs_emphasis"] is False
    api.post(f"/api/files/{lec.id}/slides/emphasis")
    assert len(llm.calls) == 3  # 녹음이 그대로면 다시 부르지 않는다


def test_write_model_setting_only_changes_the_explanation_client(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.api import enrich as api_enrich
    from app.config import settings

    base = object()
    monkeypatch.setattr(settings, "LLM_PROVIDER", "anthropic")
    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "test-key-not-real")
    monkeypatch.setattr(settings, "SLIDES_WRITE_LLM_MODEL", None)
    assert api_enrich.get_slide_write_client(base) is base  # 비우면 지도·계획과 같은 클라이언트
    assert api_enrich.get_slide_write_client(None) is None  # AI가 꺼졌으면 꺼진 채
    monkeypatch.setattr(settings, "SLIDES_WRITE_LLM_MODEL", "claude-haiku-5-5")
    got = api_enrich.get_slide_write_client(base)
    assert got is not base and got.model == "claude-haiku-5-5"
    monkeypatch.setattr(settings, "LLM_PROVIDER", "fake")
    assert api_enrich.get_slide_write_client(base) is base  # 가짜 AI는 바꾸지 않음
