"""검색(app/domain/services/search.py, app/api/search.py)과 M3 기록. 합성 데이터만."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.domain.models import Assignment, Course, File, SearchEvent, Source, User
from app.domain.services.search import snippet, terms_of
from tests.test_api_files import api, courses, ms, upload  # noqa: F401  (픽스처 재사용)

STAMP = ms(2026, 10, 1)


def results(api: TestClient, q: str, **params: str) -> list[dict]:  # noqa: F811
    res = api.get("/api/search", params={"q": q, **params})
    assert res.status_code == 200
    return res.json()["results"]


def test_terms_and_snippet() -> None:
    assert terms_of("  연결   리스트  연결 ") == ["연결", "리스트"]
    assert terms_of("   ") == []
    text = "가" * 300 + " 스택과 큐를 비교한다. " + "나" * 300
    s = snippet(text, ["스택"])
    assert s is not None and "스택과 큐" in s and s.startswith("…") and s.endswith("…")
    assert snippet("아무 말", ["없는말"]) is None


def test_finds_files_by_name_and_body_with_snippet(api: TestClient, courses: dict[str, Course]) -> None:  # noqa: F811
    upload(
        api,
        [
            ("이산수학_과제3.txt", "명제 논리와 진리표 정리".encode()),
            ("메모.txt", ("앞부분 " * 50 + "귀납법 증명 연습 문제 풀이").encode()),
        ],
        [STAMP, STAMP],
    )
    by_name = results(api, "과제3")
    assert [r["title"] for r in by_name] == ["이산수학_과제3.txt"]
    by_body = {r["title"]: r for r in results(api, "귀납법 증명")}
    memo = by_body["메모.txt"]  # 제목에 '증명'이 든 강의 자료(DM_강의03-증명)가 더 위에 온다
    assert "귀납법 증명" in (memo["snippet"] or "")
    assert memo["kind"] == "file" and memo["has_content"] is True


def test_all_words_must_match_in_any_order_and_case(api: TestClient) -> None:  # noqa: F811
    upload(api, [("Graph Notes.txt", "DFS와 BFS 탐색 순서".encode())], [STAMP])
    assert [r["title"] for r in results(api, "bfs dfs")] == ["Graph Notes.txt"]
    assert results(api, "bfs 다익스트라") == []


def test_title_match_ranks_above_body_match(api: TestClient) -> None:  # noqa: F811
    upload(api, [("힙 정리.txt", "우선순위 큐".encode()), ("기타.txt", "힙 힙 힙 이야기".encode())], [STAMP, STAMP])
    assert [r["title"] for r in results(api, "힙")] == ["힙 정리.txt", "기타.txt"]


def test_like_wildcards_are_literal(api: TestClient) -> None:  # noqa: F811
    upload(api, [("진도율 100%.txt", b"done"), ("100점.txt", b"score")], [STAMP, STAMP])
    assert [r["title"] for r in results(api, "100%")] == ["진도율 100%.txt"]
    assert results(api, "_") == []


def test_finds_assignments_module_items_and_courses(
    api: TestClient, session: Session, courses: dict[str, Course]  # noqa: F811
) -> None:
    session.add(
        Assignment(
            course_id=courses["dm"].id, source=Source.CANVAS, external_id="a1", title="과제 2: 술어 논리",
            description="<p>한정자와 <b>술어</b>를 쓰는 문제</p>", due_at=datetime(2026, 10, 10, tzinfo=UTC),
        )
    )
    session.commit()
    kinds = {(r["kind"], r["title"]) for r in results(api, "술어")}
    assert ("assignment", "과제 2: 술어 논리") in kinds
    assert ("module_item", "DM_강의02-술어논리") in kinds
    assignment = next(r for r in results(api, "한정자"))
    assert assignment["snippet"] == "한정자와 술어를 쓰는 문제"  # HTML 태그는 뺀다
    course = results(api, "머신러닝프로젝트")
    assert course[0]["kind"] == "course" and course[0]["course_name"] == "머신러닝프로젝트 01분반"
    module = results(api, "Transformations")[0]
    assert module["week_no"] == 5 and module["course_name"] == "컴퓨터그래픽스 01분반"


def test_kind_and_term_filters(api: TestClient, session: Session, courses: dict[str, Course]) -> None:  # noqa: F811
    upload(api, [("술어 메모.txt", b"x")], [STAMP])
    assert {r["kind"] for r in results(api, "술어", kind="file")} == {"file"}
    other_term = uuid.uuid4()
    assert results(api, "술어", term_id=str(other_term)) == []
    assert api.get("/api/search", params={"q": "술어", "kind": "secret"}).status_code == 422


def test_superseded_and_other_users_files_are_hidden(api: TestClient, session: Session) -> None:  # noqa: F811
    upload(api, [("백업될 파일.txt", b"alpha"), ("남의 파일.txt", b"alpha")], [STAMP, STAMP])
    files = {f.filename: f for f in session.scalars(sa.select(File)).all()}
    keeper = files["남의 파일.txt"]
    files["백업될 파일.txt"].superseded_by_id = keeper.id
    other = User(display_name="남", email="other@example.com")
    session.add(other)
    session.flush()
    keeper.user_id = other.id
    session.commit()
    assert results(api, "파일") == []


def test_search_is_logged_and_first_click_records_time_and_success(api: TestClient, session: Session) -> None:  # noqa: F811
    upload(api, [("자료구조 정리.txt", b"tree")], [STAMP])
    body = api.get("/api/search", params={"q": "자료구조", "session_key": "try-1"}).json()
    event = session.get(SearchEvent, uuid.UUID(body["event_id"]))
    assert event is not None and event.result_count == 1 and event.session_key == "try-1" and event.success is None
    event.started_at = event.started_at - timedelta(seconds=3)  # 3초 뒤에 누른 것처럼
    session.commit()
    hit = body["results"][0]
    res = api.post(f"/api/search/{body['event_id']}/click", json={"kind": hit["kind"], "id": hit["id"], "rank": 1})
    assert res.status_code == 204
    session.refresh(event)
    assert event.success is True and str(event.clicked_kind) == "FILE" and event.clicked_rank == 1
    assert 3000 <= (event.elapsed_ms or 0) < 10_000
    # 두 번째 클릭은 세지 않는다
    api.post(f"/api/search/{body['event_id']}/click", json={"kind": "course", "id": str(uuid.uuid4()), "rank": 2})
    session.refresh(event)
    assert str(event.clicked_kind) == "FILE"


def test_empty_query_is_not_logged_and_others_cannot_click(api: TestClient, session: Session) -> None:  # noqa: F811
    assert api.get("/api/search", params={"q": "   "}).json() == {"event_id": None, "total": 0, "results": []}
    assert session.scalar(sa.select(sa.func.count()).select_from(SearchEvent)) == 0
    other = User(display_name="남", email="other@example.com")
    session.add(other)
    session.flush()
    foreign = SearchEvent(user_id=other.id, query="x", result_count=0)
    session.add(foreign)
    session.commit()
    res = api.post(f"/api/search/{foreign.id}/click", json={"kind": "file", "id": str(uuid.uuid4()), "rank": 1})
    assert res.status_code == 404


def test_search_needs_login(anon_client: TestClient) -> None:
    assert anon_client.get("/api/search", params={"q": "x"}).status_code == 401


# --- 11/16 검토에서 찾은 것 -----------------------------------------------------------


def _add_files(session: Session, owner: User, rows: list[tuple[str, str]], start: datetime) -> None:
    from app.domain.models import FileOrigin, FileText

    for i, (name, text) in enumerate(rows):
        f = File(user_id=owner.id, origin=FileOrigin.USER_UPLOAD, source=Source.MANUAL, filename=name, size_bytes=len(text))
        f.created_at = start + timedelta(minutes=i)
        session.add(f)
        session.flush()
        session.add(FileText(file_id=f.id, method="text", text=text, char_count=len(text)))
    session.commit()


def test_old_title_match_survives_many_newer_body_matches(api: TestClient, session: Session, user: User) -> None:  # noqa: F811
    base = datetime(2026, 1, 1, tzinfo=UTC)
    _add_files(session, user, [("데이터베이스 정리.pdf", "개요")], base)
    _add_files(session, user, [(f"note{i}.txt", "데이터베이스 수업 메모") for i in range(230)], base + timedelta(days=1))
    body = api.get("/api/search", params={"q": "데이터베이스"}).json()
    assert body["results"][0]["title"] == "데이터베이스 정리.pdf"  # 이름이 맞는 오래된 파일이 맨 위
    assert body["total"] == 231  # 자르기 전 전체 수


def test_assignment_html_attributes_and_entities_do_not_match(
    api: TestClient, session: Session, courses: dict[str, Course]  # noqa: F811
) -> None:
    session.add(
        Assignment(
            course_id=courses["dm"].id, source=Source.CANVAS, external_id="a9", title="보고서",
            description='<p style="font-size:12pt">보고서&nbsp;제출&nbsp;안내 &lt;필수&gt;</p><script>var hidden=1</script>',
        )
    )
    session.commit()
    assert results(api, "font") == [] and results(api, "nbsp") == [] and results(api, "hidden") == []
    hit = results(api, "제출 안내")[0]
    assert hit["snippet"] == "보고서 제출 안내 <필수>"


def test_code_file_snippet_keeps_angle_brackets(api: TestClient, session: Session, user: User) -> None:  # noqa: F811
    code = "#include <stdio.h>\nint main() {\n  for (int i = 0; i < n; i++) {}\n  printf(\"합계 출력\");\n  if (total > 10) return 1;\n}"
    _add_files(session, user, [("main.c", code)], datetime(2026, 1, 1, tzinfo=UTC))
    hit = results(api, "합계")[0]
    assert hit["snippet"] is not None and "합계 출력" in hit["snippet"] and "i < n" in hit["snippet"]
    assert "stdio.h" in (results(api, "stdio")[0]["snippet"] or "")


def test_decomposed_korean_filenames_are_found(api: TestClient, session: Session, user: User) -> None:  # noqa: F811
    import unicodedata

    _add_files(session, user, [(unicodedata.normalize("NFD", "자료구조_과제.pdf"), "x")], datetime(2026, 1, 1, tzinfo=UTC))
    assert [r["kind"] for r in results(api, "자료구조")] == ["file"]
    # 새로 올리는 파일 이름은 NFC로 저장한다
    upload(api, [(unicodedata.normalize("NFD", "운영체제.txt"), b"x")], [STAMP])
    names = {f.filename for f in session.scalars(sa.select(File)).all()}
    assert "운영체제.txt" in names
