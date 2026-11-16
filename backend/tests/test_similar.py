"""유사 파일 정리함(app/domain/similar/detect.py, app/domain/services/similar_files.py, app/api/similar.py).

합성 데이터만 쓴다. 판(版) 판별 기준은 11/16 실측(docs/similar-files.md)으로 정했고, 여기서는 그 규칙이
코드에서 지켜지는지 본다.
"""

from __future__ import annotations

import random
from collections.abc import Iterator
from pathlib import Path

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.domain.models import File, FileText, SimilarPair, SimilarStatus, SupersedeKind
from app.domain.similar.detect import SKETCH_SIZE, Candidate, compare, jaccard, sketch
from app.domain.services.similar_files import side_by_side
from tests.test_api_files import api, ms, upload  # noqa: F401  (픽스처 재사용)

# 판 판별을 시험할 합성 본문. 단어를 무작위로 섞어 글자 조각이 우연히 겹치지 않게 한다
_WORDS = "자료 구조 연결 리스트 스택 큐 트리 그래프 정렬 탐색 해시 힙 알고리즘 복잡도 재귀 동적 계획법 분할 정복 탐욕".split()


def prose(seed: int, n: int = 400) -> str:
    rng = random.Random(seed)
    return "\n".join(" ".join(rng.choice(_WORDS) + str(rng.randint(0, 999)) for _ in range(8)) for _ in range(n // 8))


def edited(text: str, every: int, seed: int) -> str:
    """줄 몇 개만 바꾼 다음 판."""
    rng = random.Random(seed)
    lines = text.splitlines()
    for i in range(0, len(lines), every):
        lines[i] = f"고친 줄 {rng.randint(0, 10**9)} {rng.randint(0, 10**9)}"
    return "\n".join(lines)


# --- 판별 규칙(순수 함수) -------------------------------------------------------------


def test_sketch_is_stable_and_skips_short_text() -> None:
    body = prose(1)
    assert sketch(body) == sketch(body)  # 실행마다 같아야 저장해 둔 값과 비교할 수 있다(파이썬 hash()는 안 됨)
    assert len(sketch(body) or []) == SKETCH_SIZE
    assert sketch("짧은 메모") is None


def test_jaccard_estimate_is_close_and_symmetric() -> None:
    base = prose(2, 1600)
    near = edited(base, every=10, seed=3)  # 10줄에 1줄 바꿈
    a, b = sketch(base), sketch(near)
    assert a and b
    assert jaccard(a, b) == jaccard(b, a)
    assert 0.6 < jaccard(a, b) < 0.95
    assert jaccard(a, a) == 1.0
    assert jaccard(a, sketch(prose(99, 1600)) or []) < 0.05


def test_versions_are_similar_but_unrelated_or_neighbouring_docs_are_not() -> None:
    draft = prose(4)
    final = edited(draft, every=5, seed=5)
    other_chapter = prose(6)  # 같은 낱말을 쓰는 다른 문서(같은 과목의 다음 장)
    c = lambda name, text: Candidate(name, None, sketch(text))  # noqa: E731
    assert compare(c("report_draft.md", draft), c("report_final.pdf", final))[0] == "similar"
    assert compare(c("lecture02.pdf", draft), c("lecture03.pdf", other_chapter)) is None


def test_low_overlap_counts_only_when_names_match_without_different_numbers() -> None:
    base = prose(7)
    half = edited(base, every=2, seed=8)  # 절반을 바꿔 겹침이 0.25~0.45 사이
    score = jaccard(sketch(base) or [], sketch(half) or [])
    assert 0.25 <= score < 0.45
    c = lambda name, text: Candidate(name, None, sketch(text))  # noqa: E731
    assert compare(c("5장 현금과 금융상품 정리.pdf", base), c("5장 현금과 금융상품 정리(수정).pdf", half)) is not None
    assert compare(c("Proj1_양식.docx", base), c("Proj2_양식.docx", half)) is None  # 번호가 다르면 다른 문서
    assert compare(c("메모.txt", base), c("전혀 다른 이름.txt", half)) is None


def test_same_bytes_and_textless_same_name() -> None:
    assert compare(Candidate("a.pdf", "x" * 64, None), Candidate("b.pdf", "x" * 64, None)) == ("same", 1.0)
    assert compare(Candidate("fig1.png", "1" * 64, None), Candidate("fig1.png", "2" * 64, None)) == ("name", 1.0)
    assert compare(Candidate("fig1.png", "1" * 64, None), Candidate("fig2.png", "2" * 64, None)) is None
    assert compare(Candidate("fig1.png", "1" * 64, None), Candidate("fig1.jpg", "2" * 64, None)) is None
    # 한쪽만 본문이 있으면 이름이 같아도 묶지 않는다
    assert compare(Candidate("a.pdf", "1" * 64, sketch(prose(9))), Candidate("a.pdf", "2" * 64, None)) is None


def test_side_by_side_folds_long_equal_runs() -> None:
    left = "\n".join(f"줄 {i}" for i in range(40))
    right = left.replace("줄 20", "줄 20 고침")
    rows, ratio = side_by_side(left, right)
    kinds = [r.kind for r in rows]
    assert kinds.count("changed") == 1
    assert "skip" in kinds and sum(r.skipped for r in rows) > 30
    assert 0.9 < ratio < 1.0
    assert side_by_side(None, None) == ([], 0.0)


# --- 올리기 → 정리함 → 처리 ----------------------------------------------------------

STAMP = ms(2026, 10, 1)


def ids_by_name(session: Session) -> dict[str, File]:
    return {f.filename: f for f in session.scalars(sa.select(File)).all()}


@pytest.fixture
def three(api: TestClient, session: Session) -> Iterator[dict[str, File]]:  # noqa: F811
    draft = prose(10)
    upload(api, [("보고서_초안.txt", draft.encode())], [ms(2026, 10, 1)])
    upload(
        api,
        [("보고서_최종.txt", edited(draft, every=6, seed=11).encode()), ("다른과목.txt", prose(12).encode())],
        [ms(2026, 10, 5), ms(2026, 10, 5)],
    )
    yield ids_by_name(session)


def test_upload_finds_the_pair_and_list_shows_newer_side(api: TestClient, three: dict[str, File]) -> None:  # noqa: F811
    body = api.get("/api/similar").json()
    assert len(body["pairs"]) == 1 and body["backup_count"] == 0
    pair = body["pairs"][0]
    assert pair["kind"] == "similar" and 0.45 <= pair["score"] <= 1.0
    names = {pair["a"]["filename"], pair["b"]["filename"]}
    assert names == {"보고서_초안.txt", "보고서_최종.txt"}
    newer = pair[pair["newer"]]["filename"]
    assert newer == "보고서_최종.txt"  # 수정 시각이 늦은 쪽
    assert pair["a"]["modified_at"] is not None and pair["a"]["text_chars"] > 0


def test_identical_upload_is_listed_as_same(api: TestClient, session: Session) -> None:  # noqa: F811
    upload(api, [("과제.pdf", b"%PDF-fake same bytes")], [STAMP])
    upload(api, [("과제(1).pdf", b"%PDF-fake same bytes")], [STAMP])
    pairs = api.get("/api/similar").json()["pairs"]
    assert [p["kind"] for p in pairs] == ["same"]


def test_compare_returns_side_by_side_rows(api: TestClient, three: dict[str, File]) -> None:  # noqa: F811
    pair_id = api.get("/api/similar").json()["pairs"][0]["id"]
    body = api.get(f"/api/similar/{pair_id}/compare").json()
    kinds = {r["kind"] for r in body["rows"]}
    assert "changed" in kinds and body["left_chars"] > 0 and body["right_chars"] > 0
    assert 0.5 < body["same_ratio"] < 1.0


def test_overwrite_moves_the_other_to_backups_and_restore_brings_it_back(
    api: TestClient, session: Session, three: dict[str, File]  # noqa: F811
) -> None:
    pair = api.get("/api/similar").json()["pairs"][0]
    keep = pair["newer"]
    res = api.post(f"/api/similar/{pair['id']}/resolve", json={"action": "overwrite", "keep": keep})
    assert res.status_code == 204

    listed = {f["filename"] for f in api.get("/api/files").json()}
    assert "보고서_초안.txt" not in listed and "보고서_최종.txt" in listed
    backups = api.get("/api/similar/backups").json()
    assert [b["filename"] for b in backups] == ["보고서_초안.txt"]
    assert api.get("/api/similar").json() == {"pairs": [], "backup_count": 1}
    # 지우지 않았다: 실물·본문이 그대로 있고 열 수 있다
    draft = three["보고서_초안.txt"]
    session.refresh(draft)
    assert draft.supersede_kind == SupersedeKind.BACKUP and draft.storage_key
    assert api.get(f"/api/files/{draft.id}/content").status_code == 200

    assert api.post(f"/api/files/{draft.id}/restore").status_code == 200
    assert "보고서_초안.txt" in {f["filename"] for f in api.get("/api/files").json()}
    # 처리한 쌍은 되살려도 다시 정리함에 올리지 않는다
    assert api.get("/api/similar").json()["pairs"] == []
    assert api.post(f"/api/files/{draft.id}/restore").status_code == 409


def test_merge_keeps_one_and_lists_the_other_as_a_version(
    api: TestClient, session: Session, three: dict[str, File]  # noqa: F811
) -> None:
    pair = api.get("/api/similar").json()["pairs"][0]
    api.post(f"/api/similar/{pair['id']}/resolve", json={"action": "merge", "keep": pair["newer"]})

    final = three["보고서_최종.txt"]
    files = {f["filename"]: f for f in api.get("/api/files").json()}
    assert "보고서_초안.txt" not in files
    assert files["보고서_최종.txt"]["version_count"] == 1
    versions = api.get(f"/api/files/{final.id}/versions").json()
    assert [v["filename"] for v in versions] == ["보고서_초안.txt"]
    assert api.get("/api/similar/backups").json() == []  # 버전은 백업함에 섞이지 않는다


def test_merge_carries_older_versions_to_the_new_keeper(api: TestClient, session: Session) -> None:  # noqa: F811
    v1 = prose(20)
    v2 = edited(v1, every=8, seed=21)
    v3 = edited(v2, every=9, seed=22)
    upload(api, [("문서_v1.txt", v1.encode())], [ms(2026, 10, 1)])
    upload(api, [("문서_v2.txt", v2.encode())], [ms(2026, 10, 2)])
    names = ids_by_name(session)
    pair = api.get("/api/similar").json()["pairs"][0]
    api.post(f"/api/similar/{pair['id']}/resolve", json={"action": "merge", "keep": pair["newer"]})
    upload(api, [("문서_v3.txt", v3.encode())], [ms(2026, 10, 3)])
    pairs = api.get("/api/similar").json()["pairs"]
    assert len(pairs) == 1  # v3는 보이는 v2와만 짝(v1은 이전 버전이라 정리함에 안 나옴)
    api.post(f"/api/similar/{pairs[0]['id']}/resolve", json={"action": "merge", "keep": pairs[0]["newer"]})

    names = ids_by_name(session)
    versions = api.get(f"/api/files/{names['문서_v3.txt'].id}/versions").json()
    assert [v["filename"] for v in versions] == ["문서_v2.txt", "문서_v1.txt"]  # 최신순


def test_keep_both_can_rename_and_closes_the_pair(api: TestClient, session: Session, three: dict[str, File]) -> None:  # noqa: F811
    pair = api.get("/api/similar").json()["pairs"][0]
    res = api.post(
        f"/api/similar/{pair['id']}/resolve",
        json={"action": "keep_both", "names": {"a": "  보고서 A안.txt ", "b": ""}},
    )
    assert res.status_code == 204
    listed = {f["filename"] for f in api.get("/api/files").json()}
    assert "보고서 A안.txt" in listed and len(listed) == 3
    assert api.get("/api/similar").json()["pairs"] == []
    row = session.scalars(sa.select(SimilarPair)).one()
    assert row.status == SimilarStatus.RESOLVED and str(row.resolution) == "keep_both"


def test_resolve_rejects_bad_requests(api: TestClient, three: dict[str, File]) -> None:  # noqa: F811
    pair_id = api.get("/api/similar").json()["pairs"][0]["id"]
    assert api.post(f"/api/similar/{pair_id}/resolve", json={"action": "overwrite"}).status_code == 409  # 남길 쪽 없음
    assert api.post(f"/api/similar/{pair_id}/resolve", json={"action": "delete", "keep": "a"}).status_code == 422
    assert api.post(f"/api/similar/{pair_id}/resolve", json={"action": "keep_both"}).status_code == 204
    assert api.post(f"/api/similar/{pair_id}/resolve", json={"action": "keep_both"}).status_code == 409  # 이미 처리
    assert api.get("/api/similar/00000000-0000-0000-0000-000000000000/compare").status_code == 404


def test_backfill_on_first_open_finds_pairs_among_old_uploads(api: TestClient, session: Session) -> None:  # noqa: F811
    base = prose(30)
    upload(api, [("옛날_1.txt", base.encode()), ("옛날_2.txt", edited(base, every=7, seed=31).encode())], [STAMP, STAMP])
    # 정리함이 생기기 전 상태로 되돌림: 쌍도 스케치도 없음
    session.execute(sa.delete(SimilarPair))
    session.execute(sa.update(FileText).values(sketch=None))
    session.commit()
    assert len(api.get("/api/similar").json()["pairs"]) == 1


def test_superseded_files_leave_course_page_and_dashboard_counts(
    api: TestClient, session: Session, three: dict[str, File]  # noqa: F811
) -> None:
    pair = api.get("/api/similar").json()["pairs"][0]
    api.post(f"/api/similar/{pair['id']}/resolve", json={"action": "overwrite", "keep": pair["newer"]})
    assert "보고서_초안.txt" not in {f["filename"] for f in api.get("/api/files?unclassified=true").json()}


def test_similar_api_needs_login(anon_client: TestClient) -> None:
    assert anon_client.get("/api/similar").status_code == 401
    assert anon_client.get("/api/similar/backups").status_code == 401


def test_other_users_pairs_are_hidden(api: TestClient, session: Session, three: dict[str, File]) -> None:  # noqa: F811
    from app.domain.models import User

    other = User(display_name="남", email="other@example.com")
    session.add(other)
    session.commit()
    pair = session.scalars(sa.select(SimilarPair)).one()
    pair.user_id = other.id
    session.commit()
    assert api.get("/api/similar").json()["pairs"] == []
    assert api.get(f"/api/similar/{pair.id}/compare").status_code == 404
    assert api.post(f"/api/similar/{pair.id}/resolve", json={"action": "keep_both"}).status_code == 404


# --- 11/16 검토에서 찾은 것 -----------------------------------------------------------


def test_newer_is_unknown_when_either_side_has_no_modified_time(api: TestClient, session: Session, three: dict[str, File]) -> None:  # noqa: F811
    three["보고서_초안.txt"].modified_at = None  # 정리함 이전에 올린 파일
    session.commit()
    assert api.get("/api/similar").json()["pairs"][0]["newer"] is None


def test_short_text_files_with_the_same_name_are_not_paired(api: TestClient) -> None:  # noqa: F811
    upload(api, [("main.py", b"print('hello')\n")], [STAMP])
    upload(api, [("main.py", b"import os\nprint(os.getcwd())\n")], [STAMP])
    assert api.get("/api/similar").json()["pairs"] == []


def test_common_textless_names_and_empty_files_do_not_flood_the_inbox(api: TestClient) -> None:  # noqa: F811
    # 폴더째 올리면 흔한 이름(image001.png)이 한꺼번에 여러 개 들어온다
    upload(api, [("image001.png", f"png-bytes-{i}".encode()) for i in range(3)], [STAMP, STAMP, STAMP])
    upload(api, [("fig1.png", b"one"), ("빈 파일.txt", b""), ("빈 파일2.txt", b"")], [STAMP, STAMP, STAMP])
    upload(api, [("fig1.png", b"two")], [STAMP])
    pairs = api.get("/api/similar").json()["pairs"]
    # image001.png는 셋이라 이름만으로 묶지 않고, 빈 파일끼리도 묶지 않는다. fig1.png 둘만 남는다
    assert [(p["kind"], p["a"]["filename"]) for p in pairs] == [("name", "fig1.png")]


def test_identical_copies_pair_with_the_first_one_only(api: TestClient) -> None:  # noqa: F811
    for i in range(4):
        upload(api, [(f"사본{i}.pdf", b"%PDF same content")], [STAMP])
    pairs = api.get("/api/similar").json()["pairs"]
    assert len(pairs) == 3  # 4개면 6쌍이 아니라 3쌍
    assert all("사본0.pdf" in (p["a"]["filename"], p["b"]["filename"]) for p in pairs)


def test_when_the_hub_copy_is_overwritten_the_keeper_takes_over_its_pairs(api: TestClient) -> None:  # noqa: F811
    for i in range(3):
        upload(api, [(f"사본{i}.pdf", b"%PDF same content")], [STAMP])
    pairs = api.get("/api/similar").json()["pairs"]
    first = next(p for p in pairs if {"사본0.pdf", "사본1.pdf"} == {p["a"]["filename"], p["b"]["filename"]})
    keep = "a" if first["a"]["filename"] == "사본1.pdf" else "b"
    api.post(f"/api/similar/{first['id']}/resolve", json={"action": "overwrite", "keep": keep})
    names = [{p["a"]["filename"], p["b"]["filename"]} for p in api.get("/api/similar").json()["pairs"]]
    assert names == [{"사본1.pdf", "사본2.pdf"}]  # 사본0이 백업으로 빠졌으니 남은 둘이 새로 짝


def test_restored_file_is_compared_with_files_uploaded_while_it_was_hidden(api: TestClient, session: Session) -> None:  # noqa: F811
    base = prose(40)
    upload(api, [("A.txt", base.encode())], [STAMP])
    upload(api, [("B.txt", edited(base, every=7, seed=41).encode())], [STAMP])
    pair = api.get("/api/similar").json()["pairs"][0]
    keep = "a" if pair["a"]["filename"] == "A.txt" else "b"
    api.post(f"/api/similar/{pair['id']}/resolve", json={"action": "overwrite", "keep": keep})
    upload(api, [("D.txt", edited(base, every=7, seed=41).encode())], [STAMP])  # B와 바이트가 같다
    b = ids_by_name(session)["B.txt"]
    api.post(f"/api/files/{b.id}/restore")
    kinds = {(frozenset((p["a"]["filename"], p["b"]["filename"])), p["kind"]) for p in api.get("/api/similar").json()["pairs"]}
    assert (frozenset(("B.txt", "D.txt")), "same") in kinds
    assert not any(names == frozenset(("A.txt", "B.txt")) for names, _ in kinds)  # 처리한 쌍은 다시 안 만듦


def test_resolving_a_pair_whose_file_was_just_superseded_is_refused(api: TestClient, session: Session) -> None:  # noqa: F811
    # 동시에 처리하는 상황을 순서대로 흉내: 다른 요청이 먼저 x2를 숨긴 뒤 x2-x3 쌍을 처리하면 거절돼야 한다
    v1 = prose(50)
    v2 = edited(v1, every=8, seed=51)
    v3 = edited(v2, every=9, seed=52)
    upload(api, [("x1.txt", v1.encode()), ("x2.txt", v2.encode()), ("x3.txt", v3.encode())], [STAMP, STAMP, STAMP])
    pairs = {frozenset((p["a"]["filename"], p["b"]["filename"])): p for p in api.get("/api/similar").json()["pairs"]}
    p12, p23 = pairs[frozenset(("x1.txt", "x2.txt"))], pairs[frozenset(("x2.txt", "x3.txt"))]
    keep_x2 = "a" if p12["a"]["filename"] == "x2.txt" else "b"
    keep_x3 = "a" if p23["a"]["filename"] == "x3.txt" else "b"
    assert api.post(f"/api/similar/{p23['id']}/resolve", json={"action": "merge", "keep": keep_x3}).status_code == 204
    res = api.post(f"/api/similar/{p12['id']}/resolve", json={"action": "merge", "keep": keep_x2})
    assert res.status_code == 409
    x1 = ids_by_name(session)["x1.txt"]
    session.refresh(x1)
    assert x1.superseded_by_id is None  # 사슬이 생기지 않았다
