"""유사 파일 판단 검증 장치와 옛 판 보관 자리(11/19, 팀원 피드백 4-1, 4-3). 합성 데이터만 쓴다.

- '비슷하지 않음': 파일은 그대로, 쌍만 정리함에서 빠지고 다시 제안하지 않는다. '다시 정리함에'로 되돌린다.
- similar_quality: 처리한 쌍으로 본 오탐률(종류별, 점수 구간별).
- 옛 판: 묶은 판과 덮어쓴 판이 모두 대표 파일 아래와 과목 화면 옛 판 칸에 보인다. 백업함은 그대로.
- scripts/eval_similar.py: 정답 쌍으로 기준별 정밀도·재현율.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.domain.models import (
    Course,
    File,
    FileOrigin,
    FileText,
    SimilarKind,
    SimilarPair,
    SimilarResolution,
    SimilarStatus,
    SupersedeKind,
    User,
)
from app.domain.services.similar_files import reopen, similar_quality
from app.domain.similar.detect import jaccard, sketch
from tests.test_api_files import api, courses, ms, upload  # noqa: F401  (픽스처 재사용)
from tests.test_similar import edited, ids_by_name, prose, three  # noqa: F401

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import eval_similar  # noqa: E402

STAMP = ms(2026, 10, 1)


def _names(pair: dict) -> frozenset[str]:
    return frozenset((pair["a"]["filename"], pair["b"]["filename"]))


# --- 비슷하지 않음 ---------------------------------------------------------------------


def test_not_similar_leaves_files_alone_and_is_not_proposed_again(
    api: TestClient, session: Session, three: dict[str, File]  # noqa: F811
) -> None:
    pair = api.get("/api/similar").json()["pairs"][0]
    assert api.post(f"/api/similar/{pair['id']}/resolve", json={"action": "not_similar"}).status_code == 204

    assert api.get("/api/similar").json() == {"pairs": [], "backup_count": 0}
    listed = {f["filename"]: f for f in api.get("/api/files").json()}
    assert {"보고서_초안.txt", "보고서_최종.txt"} <= set(listed)  # 둘 다 목록에 그대로
    assert all(f["version_count"] == 0 for f in listed.values())
    row = session.scalars(sa.select(SimilarPair)).one()
    assert row.status == SimilarStatus.RESOLVED and row.resolution == SimilarResolution.NOT_SIMILAR

    # 두 파일을 다시 비교하게 해도(되살리기·덮어쓰기 뒤와 같은 상황) 같은 쌍은 다시 올라오지 않는다
    session.execute(sa.update(FileText).values(sketch=None))
    session.commit()
    assert api.get("/api/similar").json()["pairs"] == []
    # 비슷하지 않다고 한 쌍 목록에는 보인다
    dismissed = api.get("/api/similar/dismissed").json()
    assert [_names(p) for p in dismissed] == [frozenset(("보고서_초안.txt", "보고서_최종.txt"))]


def test_not_similar_can_be_reopened_once(api: TestClient, session: Session, three: dict[str, File]) -> None:  # noqa: F811
    pair = api.get("/api/similar").json()["pairs"][0]
    api.post(f"/api/similar/{pair['id']}/resolve", json={"action": "not_similar"})

    assert api.post(f"/api/similar/{pair['id']}/reopen").status_code == 204
    assert [p["id"] for p in api.get("/api/similar").json()["pairs"]] == [pair["id"]]
    assert api.get("/api/similar/dismissed").json() == []
    assert api.post(f"/api/similar/{pair['id']}/reopen").status_code == 409  # 이미 열려 있음
    row = session.scalars(sa.select(SimilarPair)).one()
    session.refresh(row)
    assert row.resolution is None and row.resolved_at is None


def test_reopen_refuses_other_resolutions_and_other_users(api: TestClient, session: Session, three: dict[str, File]) -> None:  # noqa: F811
    pair = api.get("/api/similar").json()["pairs"][0]
    api.post(f"/api/similar/{pair['id']}/resolve", json={"action": "keep_both"})
    assert api.post(f"/api/similar/{pair['id']}/reopen").status_code == 409  # 둘 다 남기기는 되돌리지 않음

    other = User(display_name="남", email="other2@example.com")
    session.add(other)
    session.commit()
    row = session.scalars(sa.select(SimilarPair)).one()
    row.user_id = other.id
    row.resolution = SimilarResolution.NOT_SIMILAR
    session.commit()
    assert api.post(f"/api/similar/{row.id}/reopen").status_code == 404
    assert api.get("/api/similar/dismissed").json() == []


def test_dismissed_list_hides_pairs_whose_file_was_superseded(api: TestClient, session: Session) -> None:  # noqa: F811
    v1 = prose(60)
    upload(api, [("x1.txt", v1.encode()), ("x2.txt", edited(v1, every=8, seed=61).encode()),
                 ("x3.txt", edited(v1, every=9, seed=62).encode())], [STAMP, STAMP, STAMP])
    pairs = {_names(p): p for p in api.get("/api/similar").json()["pairs"]}
    p12, p23 = pairs[frozenset(("x1.txt", "x2.txt"))], pairs[frozenset(("x2.txt", "x3.txt"))]
    api.post(f"/api/similar/{p12['id']}/resolve", json={"action": "not_similar"})
    keep_x3 = "a" if p23["a"]["filename"] == "x3.txt" else "b"
    api.post(f"/api/similar/{p23['id']}/resolve", json={"action": "overwrite", "keep": keep_x3})
    # x2가 백업본이 됐으니 x1-x2 쌍은 되돌려도 정리함에 보일 수 없다. 목록에서도 뺀다
    assert api.get("/api/similar/dismissed").json() == []


# --- 판별 품질 집계 -------------------------------------------------------------------


@pytest.fixture
def made_files(session: Session, user: User) -> list[File]:
    files = [File(user_id=user.id, origin=FileOrigin.USER_UPLOAD, filename=f"합성{i}.txt") for i in range(12)]
    session.add_all(files)
    session.commit()
    return files


def test_similar_quality_counts_false_positive_rate_by_kind_and_score(
    session: Session, user: User, made_files: list[File]
) -> None:
    since = datetime(2026, 11, 19, tzinfo=UTC)
    after, before = since + timedelta(hours=1), since - timedelta(days=1)
    rows = [
        # (종류, 점수, 처리, 처리 시각)
        (SimilarKind.SAME, 1.0, SimilarResolution.OVERWRITE, after),
        (SimilarKind.SAME, 1.0, SimilarResolution.MERGE, after),
        (SimilarKind.SIMILAR, 0.3, SimilarResolution.NOT_SIMILAR, after),
        (SimilarKind.SIMILAR, 0.35, SimilarResolution.KEEP_BOTH, after),
        (SimilarKind.SIMILAR, 0.5, SimilarResolution.NOT_SIMILAR, after),
        (SimilarKind.SIMILAR, 0.6, SimilarResolution.MERGE, after),  # 0.6은 '0.6 이상' 구간
        (SimilarKind.NAME, 1.0, SimilarResolution.NOT_SIMILAR, after),
        (SimilarKind.SIMILAR, 0.9, SimilarResolution.NOT_SIMILAR, before),  # since 전에 처리: 빼야 함
    ]
    for i, (kind, score, resolution, at) in enumerate(rows):
        session.add(SimilarPair(user_id=user.id, file_a_id=made_files[i].id, file_b_id=made_files[i + 1].id, kind=kind,
                                score=score, status=SimilarStatus.RESOLVED, resolution=resolution, resolved_at=at))
    session.add(SimilarPair(user_id=user.id, file_a_id=made_files[10].id, file_b_id=made_files[11].id,
                            kind=SimilarKind.SIMILAR, score=0.7))  # 아직 열린 쌍: 오탐률에 안 들어감
    session.commit()

    q = similar_quality(session, since=since)
    assert q["resolved"] == 7 and q["open"] == 1
    assert q["by_resolution"] == {"overwrite": 1, "keep_both": 1, "merge": 2, "not_similar": 3}
    assert q["not_similar_rate"] == round(3 / 7, 3)
    assert q["by_kind"]["same"] == {"resolved": 2, "not_similar": 0, "not_similar_rate": 0.0}
    assert q["by_kind"]["similar"] == {"resolved": 4, "not_similar": 2, "not_similar_rate": 0.5}
    assert q["by_kind"]["name"] == {"resolved": 1, "not_similar": 1, "not_similar_rate": 1.0}
    bands = {b["band"]: (b["resolved"], b["not_similar"], b["not_similar_rate"]) for b in q["by_score"]}
    assert bands == {"0.25~0.4": (2, 1, 0.5), "0.4~0.6": (1, 1, 1.0), "0.6 이상": (1, 0, 0.0)}
    assert q["since"] == since.isoformat()
    # 사람별 목록은 없다
    assert "user" not in json.dumps(q)


def test_similar_quality_with_nothing_resolved(session: Session) -> None:
    q = similar_quality(session, since=datetime(2026, 1, 1, tzinfo=UTC))
    assert q["resolved"] == 0 and q["not_similar_rate"] is None
    assert all(b["not_similar_rate"] is None for b in q["by_score"])
    assert set(q["by_resolution"]) == {"overwrite", "keep_both", "merge", "not_similar"}


def test_similar_quality_open_counts_every_pair_visible_in_the_inbox_now(
    session: Session, user: User, made_files: list[File]
) -> None:
    """open은 기간과 상관없이 지금 정리함에 보이는 쌍(open_pairs와 같은 조건). 되돌린 쌍은 처리한 쌍에서 빠진다."""
    f = made_files
    since = datetime(2026, 11, 19, tzinfo=UTC)
    long_ago = since - timedelta(days=30)
    # 기간 전에 생겨 아직 열린 쌍: 지금 정리함에 보이므로 넣는다
    session.add(SimilarPair(user_id=user.id, file_a_id=f[0].id, file_b_id=f[1].id, kind=SimilarKind.SIMILAR,
                            score=0.5, created_at=long_ago))
    # 한쪽 파일이 이전 버전이 되어 정리함에 보이지 않는 쌍(x1-x2를 묶은 뒤의 x2-x3): 뺀다
    f[3].superseded_by_id, f[3].supersede_kind = f[2].id, SupersedeKind.VERSION
    session.add(SimilarPair(user_id=user.id, file_a_id=f[3].id, file_b_id=f[4].id, kind=SimilarKind.SIMILAR,
                            score=0.5))
    # 기간 전에 생겨 기간 안에 '비슷하지 않음'으로 처리한 쌍
    dismissed = SimilarPair(user_id=user.id, file_a_id=f[5].id, file_b_id=f[6].id, kind=SimilarKind.SIMILAR,
                            score=0.3, status=SimilarStatus.RESOLVED, resolution=SimilarResolution.NOT_SIMILAR,
                            resolved_at=since + timedelta(hours=1), created_at=long_ago)
    session.add(dismissed)
    session.commit()

    q = similar_quality(session, since=since)
    assert (q["open"], q["resolved"], q["not_similar_rate"]) == (1, 1, 1.0)
    # 기간이 끝난 뒤에 처리한 쌍은 그 기간에 넣지 않는다(끝 미포함)
    q = similar_quality(session, since=since, until=since + timedelta(hours=1))
    assert (q["resolved"], q["open"], q["until"]) == (0, 1, (since + timedelta(hours=1)).isoformat())
    # 나중에 미래의 since로 봐도 open은 그대로(기간과 상관없음)
    assert similar_quality(session, since=since + timedelta(days=365))["open"] == 1

    # '다시 정리함에'로 되돌린 쌍은 처리 기록이 지워져 처리한 쌍에서 빠지고, 지금 열린 쌍으로 센다
    reopen(session, user.id, dismissed)
    q = similar_quality(session, since=since)
    assert (q["open"], q["resolved"], q["not_similar_rate"]) == (2, 0, None)


# --- 옛 판(묶은 판과 덮어쓴 판) -------------------------------------------------------


@pytest.fixture
def placed(api: TestClient, session: Session, courses: dict[str, Course]) -> Iterator[dict[str, File]]:  # noqa: F811
    """이산수학에 넣은 두 문서의 판 쌍(보고서: 초안·최종, 필기: 1·2)."""
    report, notes = prose(70), prose(71)
    upload(api, [("보고서_초안.txt", report.encode()), ("필기1.txt", notes.encode())], [ms(2026, 10, 1), ms(2026, 10, 1)])
    upload(api, [("보고서_최종.txt", edited(report, every=6, seed=72).encode()),
                 ("필기2.txt", edited(notes, every=6, seed=73).encode())], [ms(2026, 10, 5), ms(2026, 10, 5)])
    files = ids_by_name(session)
    for f in files.values():
        assert api.patch(f"/api/files/{f.id}", json={"course_id": str(courses["dm"].id), "week_no": 3}).status_code == 200
    yield files


def test_overwritten_and_merged_old_versions_both_show_under_the_keeper(
    api: TestClient, session: Session, placed: dict[str, File], courses: dict[str, Course]  # noqa: F811
) -> None:
    pairs = {_names(p): p for p in api.get("/api/similar").json()["pairs"]}
    report = pairs[frozenset(("보고서_초안.txt", "보고서_최종.txt"))]
    notes = pairs[frozenset(("필기1.txt", "필기2.txt"))]
    api.post(f"/api/similar/{report['id']}/resolve", json={"action": "merge", "keep": report["newer"]})
    api.post(f"/api/similar/{notes['id']}/resolve", json={"action": "overwrite", "keep": notes["newer"]})

    files = {f["filename"]: f for f in api.get("/api/files").json()}
    assert files["보고서_최종.txt"]["version_count"] == 1
    assert files["필기2.txt"]["version_count"] == 1  # 덮어쓴 판도 옛 판으로 센다
    versions = api.get(f"/api/files/{placed['필기2.txt'].id}/versions").json()
    assert [(v["filename"], v["supersede_kind"]) for v in versions] == [("필기1.txt", "backup")]
    versions = api.get(f"/api/files/{placed['보고서_최종.txt'].id}/versions").json()
    assert [(v["filename"], v["supersede_kind"]) for v in versions] == [("보고서_초안.txt", "version")]
    # 백업함은 그대로(덮어쓴 판만)
    assert [b["filename"] for b in api.get("/api/similar/backups").json()] == ["필기1.txt"]

    # 과목 화면의 옛 판 칸: 그 과목의 옛 판을 대표 파일 이름과 함께
    old = api.get(f"/api/courses/{courses['dm'].id}/old-versions").json()
    assert {(o["filename"], o["supersede_kind"], o["kept_filename"]) for o in old} == {
        ("보고서_초안.txt", "version", "보고서_최종.txt"),
        ("필기1.txt", "backup", "필기2.txt"),
    }
    assert api.get(f"/api/courses/{courses['ml'].id}/old-versions").json() == []
    # 과목 화면 자체에는 대표 파일만
    detail = api.get(f"/api/courses/{courses['dm'].id}").json()
    week3 = next(w for w in detail["weeks"] if w["week_no"] == 3)
    assert {f["filename"] for f in week3["files"]} == {"보고서_최종.txt", "필기2.txt"}

    # 옛 판 칸에서 되살리면 칸에서 빠지고 목록으로 돌아온다
    restored = next(o for o in old if o["filename"] == "필기1.txt")
    assert api.post(f"/api/files/{restored['id']}/restore").status_code == 200
    old = api.get(f"/api/courses/{courses['dm'].id}/old-versions").json()
    assert [o["filename"] for o in old] == ["보고서_초안.txt"]
    assert "필기1.txt" in {f["filename"] for f in api.get("/api/files").json()}


def test_old_versions_follow_the_keeper_when_it_moves_course(
    api: TestClient, session: Session, placed: dict[str, File], courses: dict[str, Course]  # noqa: F811
) -> None:
    pair = next(p for p in api.get("/api/similar").json()["pairs"] if "보고서_최종.txt" in _names(p))
    api.post(f"/api/similar/{pair['id']}/resolve", json={"action": "merge", "keep": pair["newer"]})
    final = placed["보고서_최종.txt"]
    api.patch(f"/api/files/{final.id}", json={"course_id": str(courses["ml"].id), "week_no": 1})
    # 대표가 옮겨 간 과목에도, 옛 판이 원래 있던 과목에도 보인다
    assert [o["filename"] for o in api.get(f"/api/courses/{courses['ml'].id}/old-versions").json()] == ["보고서_초안.txt"]
    assert [o["filename"] for o in api.get(f"/api/courses/{courses['dm'].id}/old-versions").json()] == ["보고서_초안.txt"]


def test_old_versions_need_login(anon_client: TestClient) -> None:
    assert anon_client.get("/api/courses/00000000-0000-0000-0000-000000000000/old-versions").status_code == 401
    assert anon_client.get("/api/similar/dismissed").status_code == 401


# --- 오프라인 평가 도구 ---------------------------------------------------------------


@pytest.fixture
def labeled_folder(tmp_path: Path) -> tuple[Path, dict]:
    """합성 폴더: 같은 문서의 판 2쌍(하나는 겹침이 기준 근처), 다른 문서 2개, 그림 2개."""
    folder = tmp_path / "자료"
    (folder / "보고서").mkdir(parents=True)
    (folder / "강의").mkdir()
    base, other = prose(80), prose(81)
    (folder / "보고서" / "초안.txt").write_text(base, encoding="utf-8")
    (folder / "보고서" / "최종.txt").write_text(edited(base, every=6, seed=82), encoding="utf-8")
    notes = prose(83)
    (folder / "강의" / "필기.txt").write_text(notes, encoding="utf-8")
    (folder / "강의" / "정리본.txt").write_text(edited(notes, every=3, seed=84), encoding="utf-8")  # 겹침 중간
    (folder / "강의" / "3장.txt").write_text(other, encoding="utf-8")
    (folder / "그림.png").write_bytes(b"png-1")
    (folder / "강의" / "그림.png").write_bytes(b"png-2")
    (folder / "빈 파일.txt").write_bytes(b"")
    labels = {"pairs": [
        {"a": "보고서/초안.txt", "b": "보고서\\최종.txt", "same": True},
        {"a": "강의/필기.txt", "b": "강의/정리본.txt", "same": False},  # 사람은 다른 문서로 봄
        {"a": "강의/3장.txt", "b": "보고서/초안.txt", "same": False},
    ]}
    return folder, labels


def _score(text_a: str, text_b: str) -> float:
    return jaccard(sketch(text_a) or [], sketch(text_b) or [])


def test_eval_counts_precision_and_recall_per_threshold(labeled_folder: tuple[Path, dict]) -> None:
    folder, labels = labeled_folder
    mid = _score((folder / "강의" / "필기.txt").read_text(encoding="utf-8"),
                 (folder / "강의" / "정리본.txt").read_text(encoding="utf-8"))
    high = _score((folder / "보고서" / "초안.txt").read_text(encoding="utf-8"),
                  (folder / "보고서" / "최종.txt").read_text(encoding="utf-8"))
    assert 0.25 <= mid < high  # 합성 데이터가 의도대로 갈렸는지
    below, above = round(mid - 0.01, 3), round(min(mid + 0.01, high - 0.001), 3)

    report = eval_similar.evaluate(folder, labels, [below, above])
    assert report.files == 7  # 빈 파일은 뺌
    assert report.pairs == 21 and report.positives == 1
    low_row, high_row = report.rows
    # 그림.png 둘은 이름이 같아 늘 올라온다(정답에 없으니 다른 문서로 셈)
    assert (low_row.tp, low_row.fp, low_row.fn) == (1, 2, 0)
    assert (high_row.tp, high_row.fp, high_row.fn) == (1, 1, 0)
    assert low_row.precision == round(1 / 3, 3) and high_row.precision == 0.5 and high_row.recall == 1.0

    only = eval_similar.evaluate(folder, labels, [above], labeled_only=True)
    assert only.pairs == 3 and (only.rows[0].tp, only.rows[0].fp, only.rows[0].fn) == (1, 0, 0)
    # 기준이 정답 쌍 겹침보다 높으면 놓침이 된다
    missed = eval_similar.evaluate(folder, labels, [0.99], labeled_only=True)
    assert (missed.rows[0].tp, missed.rows[0].fn, missed.rows[0].recall) == (0, 1, 0.0)
    assert missed.rows[0].precision is None


def test_eval_cli_prints_names_only_when_asked(
    labeled_folder: tuple[Path, dict], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder, labels = labeled_folder
    path = tmp_path / "정답.json"
    path.write_text(json.dumps(labels, ensure_ascii=False), encoding="utf-8")

    assert eval_similar.main(["--folder", str(folder), "--labels", str(path)]) == 0
    out = capsys.readouterr().out
    assert "정밀도" in out and "0.45*" in out
    assert "초안" not in out and "그림" not in out

    assert eval_similar.main(["--folder", str(folder), "--labels", str(path), "--show-names", "--names-at", "0.25"]) == 0
    out = capsys.readouterr().out
    assert "잘못 올림: 강의/그림.png  |  그림.png" in out

    assert eval_similar.main(["--folder", str(folder), "--labels", str(path), "--json", "--thresholds", "0.3,0.6"]) == 0
    body = json.loads(capsys.readouterr().out)
    assert [r["threshold"] for r in body["rows"]] == [0.3, 0.6] and "wrong" not in body["rows"][0]


def test_eval_rejects_bad_labels_without_printing_names(
    labeled_folder: tuple[Path, dict], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder, _ = labeled_folder
    path = tmp_path / "정답.json"
    path.write_text(json.dumps({"pairs": [{"a": "없는파일.txt", "b": "보고서/초안.txt", "same": True}]}), encoding="utf-8")
    assert eval_similar.main(["--folder", str(folder), "--labels", str(path)]) == 2
    err = capsys.readouterr().err
    assert "1개" in err and "없는파일" not in err

    path.write_text(json.dumps({"pairs": [{"a": "보고서/초안.txt", "b": "보고서/최종.txt"}]}), encoding="utf-8")
    assert eval_similar.main(["--folder", str(folder), "--labels", str(path)]) == 2
    path.write_text(json.dumps([1, 2]), encoding="utf-8")
    assert eval_similar.main(["--folder", str(folder), "--labels", str(path)]) == 2
