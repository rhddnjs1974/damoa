"""유사 파일 홈 연동(11/19, 팀원 피드백 4-2·4-4, 결정 5). 합성 데이터만.

- 올리기 응답(/api/files, Blob 등록 /api/files/register)에 그 파일로 새로 생긴 유사 쌍(similar)과
  duplicate_of.pair_id를 싣는다. 같은 상대를 duplicate_of와 similar에 겹쳐 싣지 않는다.
- 정리함(/api/similar)의 쌍마다 두 파일의 과목 id·이름이 있다(화면이 과목별로 묶는 데 씀).
- 올리기는 여전히 묻지 않고 전부 저장한다(인수인계 9절). 쌍 찾기가 실패해도 올리기는 성공한다.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.domain.models import Course, User
from app.domain.services import similar_files
from app.domain.services.similar_files import NewPair, find_new_pairs
from tests.test_api_blob import blob  # noqa: F401  (픽스처 재사용)
from tests.test_api_files import api, courses, ms, upload  # noqa: F401  (픽스처 재사용)
from tests.test_similar import edited, prose


def _post(api: TestClient, files: list[tuple[str, bytes]], course_id: uuid.UUID | None = None) -> list[dict]:  # noqa: F811
    data: dict[str, object] = {"modified_at": [str(ms(2026, 10, 1)) for _ in files]}
    if course_id is not None:
        data["course_id"] = str(course_id)
    res = api.post("/api/files", files=[("files", (n, d, "application/octet-stream")) for n, d in files], data=data)
    assert res.status_code == 201, res.text
    return res.json()["results"]


def test_later_upload_reports_the_new_pair_with_other_file_and_kind(api: TestClient) -> None:  # noqa: F811
    draft = prose(101)
    [first] = upload(api, [("보고서_초안.txt", draft.encode())], [ms(2026, 10, 1)])
    assert first["similar"] == [] and first["duplicate_of"] is None
    [second] = upload(api, [("보고서_최종.txt", edited(draft, every=6, seed=102).encode())], [ms(2026, 10, 2)])

    [hint] = second["similar"]
    assert hint["filename"] == "보고서_초안.txt" and hint["file_id"] == first["file"]["id"]
    assert hint["kind"] == "similar"
    # 판단 창의 '정리함에서 보기'가 가리킬 쌍이 정리함에 그대로 있다
    pairs = api.get("/api/similar").json()["pairs"]
    assert [p["id"] for p in pairs] == [hint["pair_id"]]


def test_files_dropped_together_each_list_the_other(api: TestClient) -> None:  # noqa: F811
    draft = prose(103)
    results = upload(
        api,
        [("필기.txt", draft.encode()), ("필기_정리.txt", edited(draft, every=5, seed=104).encode()), ("딴것.txt", prose(105).encode())],
        [ms(2026, 10, 1)] * 3,
    )
    by_name = {r["file"]["filename"]: r for r in results}
    assert [h["filename"] for h in by_name["필기.txt"]["similar"]] == ["필기_정리.txt"]
    assert [h["filename"] for h in by_name["필기_정리.txt"]["similar"]] == ["필기.txt"]
    assert by_name["필기.txt"]["similar"][0]["pair_id"] == by_name["필기_정리.txt"]["similar"][0]["pair_id"]
    assert by_name["딴것.txt"]["similar"] == []


def test_same_content_goes_to_duplicate_of_only_not_twice(api: TestClient) -> None:  # noqa: F811
    [first] = upload(api, [("과제.pdf", b"%PDF-fake same bytes")], [ms(2026, 10, 1)])
    [second] = upload(api, [("과제(1).pdf", b"%PDF-fake same bytes")], [ms(2026, 10, 2)])
    assert second["duplicate_of"]["id"] == first["file"]["id"]
    assert second["similar"] == []  # 같은 상대를 한 번만 알린다
    [pair] = api.get("/api/similar").json()["pairs"]
    assert pair["kind"] == "same" and second["duplicate_of"]["pair_id"] == pair["id"]


def test_same_content_dropped_together_first_file_sees_the_copy(api: TestClient) -> None:  # noqa: F811
    results = upload(api, [("a.pdf", b"%PDF-same"), ("b.pdf", b"%PDF-same")], [ms(2026, 10, 1)] * 2)
    first, second = results
    assert first["duplicate_of"] is None
    assert [(h["filename"], h["kind"]) for h in first["similar"]] == [("b.pdf", "same")]
    assert second["duplicate_of"]["id"] == first["file"]["id"] and second["similar"] == []
    assert second["duplicate_of"]["pair_id"] == first["similar"][0]["pair_id"]


def test_empty_duplicate_has_no_pair_link(api: TestClient) -> None:  # noqa: F811
    upload(api, [("빈.txt", b"")], [ms(2026, 10, 1)])
    [second] = upload(api, [("빈(1).txt", b"")], [ms(2026, 10, 2)])
    # 빈 파일은 비교하지 않아 쌍이 없다. duplicate_of는 그대로 알리되 링크할 쌍은 없음
    assert second["duplicate_of"] is not None and second["duplicate_of"]["pair_id"] is None
    assert second["similar"] == []


def test_blob_register_reports_new_pairs_too(
    api: TestClient, user: User, courses: dict[str, Course], blob: dict[str, bytes]  # noqa: F811
) -> None:
    draft = prose(106)
    upload(api, [("발표_v1.txt", draft.encode())], [ms(2026, 10, 1)])
    path = f"u/{user.id}/발표_v2-AbC.txt"
    blob[path] = edited(draft, every=6, seed=107).encode()
    res = api.post("/api/files/register", json={"items": [{"pathname": path, "filename": "발표_v2.txt"}]})
    assert res.status_code == 201, res.text
    [r] = res.json()["results"]
    assert [(h["filename"], h["kind"]) for h in r["similar"]] == [("발표_v1.txt", "similar")]


def test_pair_search_failure_keeps_upload_and_reports_nothing(
    api: TestClient, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    draft = prose(108)
    upload(api, [("문서1.txt", draft.encode())], [ms(2026, 10, 1)])

    def boom(*_a: object, **_k: object) -> list[NewPair]:
        raise RuntimeError("시험용 실패")

    monkeypatch.setattr(similar_files, "find_new_pairs", boom)
    [r] = upload(api, [("문서2.txt", edited(draft, every=6, seed=109).encode())], [ms(2026, 10, 2)])
    assert r["similar"] == []
    monkeypatch.undo()
    # 정리함을 열 때 다시 훑어 쌍이 생긴다
    assert len(api.get("/api/similar").json()["pairs"]) == 1


def test_find_new_pairs_returns_new_pairs_once(api: TestClient, session: Session, user: User) -> None:  # noqa: F811
    draft = prose(110)
    upload(api, [("x.txt", draft.encode())], [ms(2026, 10, 1)])
    upload(api, [("y.txt", edited(draft, every=6, seed=111).encode())], [ms(2026, 10, 2)])
    assert find_new_pairs(session, user.id) == []  # 올리기에서 이미 만들었다


def test_similar_list_has_course_of_both_files(api: TestClient, courses: dict[str, Course]) -> None:  # noqa: F811
    draft = prose(112)
    _post(api, [("정리.txt", draft.encode())], courses["dm"].id)
    _post(api, [("정리_수정.txt", edited(draft, every=6, seed=113).encode())], courses["ml"].id)
    _post(api, [("메모.txt", prose(114).encode())], courses["dm"].id)
    upload(api, [("메모_고침.txt", edited(prose(114), every=6, seed=115).encode())], [ms(2026, 10, 2)])

    pairs = api.get("/api/similar").json()["pairs"]
    sides = {frozenset((p["a"]["filename"], p["b"]["filename"])): p for p in pairs}
    mixed = sides[frozenset(("정리.txt", "정리_수정.txt"))]
    courses_of = {mixed[s]["filename"]: (mixed[s]["course_id"], mixed[s]["course_name"]) for s in ("a", "b")}
    assert courses_of["정리.txt"] == (str(courses["dm"].id), "이산수학 01분반")
    assert courses_of["정리_수정.txt"] == (str(courses["ml"].id), "머신러닝프로젝트 01분반")
    memo = sides[frozenset(("메모.txt", "메모_고침.txt"))]
    assert {memo["a"]["course_id"], memo["b"]["course_id"]} >= {str(courses["dm"].id)}
