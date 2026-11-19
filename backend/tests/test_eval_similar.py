"""scripts/eval_similar.py(유사 파일 기준 오프라인 평가)의 파일 읽기 오류 처리. 11/19 검토 6.

정답 파일을 읽지 못한 것과 폴더 안 파일을 읽지 못한 것을 다른 문구로 알리고, 폴더의 읽을 수 없는 파일은
건너뛰며 그 수를 알린다(이름은 --show-names일 때만). 정밀도·재현율 계산 시험은 test_similar_feedback.py에 있다.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from tests.test_similar import edited, prose

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import eval_similar  # noqa: E402

LOCKED = "잠긴 파일.txt"


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    """같은 문서의 판 한 쌍과 다른 문서 하나, 그리고 읽을 수 없게 만들 파일 하나."""
    root = tmp_path / "자료"
    (root / "보고서").mkdir(parents=True)
    base = prose(90)
    (root / "보고서" / "초안.txt").write_text(base, encoding="utf-8")
    (root / "보고서" / "최종.txt").write_text(edited(base, every=6, seed=91), encoding="utf-8")
    (root / "다른 글.txt").write_text(prose(92), encoding="utf-8")
    (root / "보고서" / LOCKED).write_text(prose(93), encoding="utf-8")
    return root


@pytest.fixture
def labels_path(tmp_path: Path) -> Path:
    path = tmp_path / "정답.json"
    path.write_text(json.dumps({"pairs": [{"a": "보고서/초안.txt", "b": "보고서/최종.txt", "same": True}]},
                               ensure_ascii=False), encoding="utf-8")
    return path


def _lock(monkeypatch: pytest.MonkeyPatch, method: str) -> None:
    """윈도우에서 다른 프로그램이 잠근 파일처럼, LOCKED 파일만 stat 또는 read_bytes에서 PermissionError."""
    original = getattr(Path, method)

    def locked(self: Path, *args: object, **kwargs: object) -> object:
        if self.name == LOCKED:
            raise PermissionError(13, "다른 프로세스가 사용 중")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, method, locked)


@pytest.mark.parametrize("method", ["read_bytes", "stat"])
def test_unreadable_folder_file_is_skipped_and_counted(
    folder: Path, labels_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], method: str
) -> None:
    _lock(monkeypatch, method)

    report = eval_similar.evaluate(folder, json.loads(labels_path.read_text(encoding="utf-8")), [0.45])
    assert report.files == 3 and report.skipped == [f"보고서/{LOCKED}"]
    assert report.pairs == 3 and report.positives == 1  # 건너뛴 파일은 쌍에 넣지 않는다

    # 표: 평가는 끝까지 하고 건너뛴 수만 알린다. 이름은 나오지 않는다
    assert eval_similar.main(["--folder", str(folder), "--labels", str(labels_path)]) == 0
    out = capsys.readouterr()
    assert "파일 1개를 읽지 못해 건너뛰었습니다" in out.out and "정밀도" in out.out
    assert LOCKED not in out.out and "정답 파일" not in out.err

    # --show-names면 건너뛴 파일 이름도
    assert eval_similar.main(["--folder", str(folder), "--labels", str(labels_path), "--show-names"]) == 0
    assert f"보고서/{LOCKED}" in capsys.readouterr().out

    # JSON: 수는 늘 넣고 이름은 --show-names일 때만. 알림은 stderr로(표준 출력은 JSON 그대로)
    assert eval_similar.main(["--folder", str(folder), "--labels", str(labels_path), "--json"]) == 0
    out = capsys.readouterr()
    body = json.loads(out.out)
    assert body["skipped"] == 1 and "skipped_names" not in body and LOCKED not in out.out
    assert "1개를 읽지 못해 건너뛰었습니다" in out.err
    assert eval_similar.main(["--folder", str(folder), "--labels", str(labels_path), "--json", "--show-names"]) == 0
    assert json.loads(capsys.readouterr().out)["skipped_names"] == [f"보고서/{LOCKED}"]


def test_nothing_skipped_says_nothing(folder: Path, labels_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert eval_similar.main(["--folder", str(folder), "--labels", str(labels_path)]) == 0
    assert "건너뛰었습니다" not in capsys.readouterr().out
    assert eval_similar.main(["--folder", str(folder), "--labels", str(labels_path), "--json"]) == 0
    out = capsys.readouterr()
    assert json.loads(out.out)["skipped"] == 0 and out.err == ""


def test_label_pointing_at_unreadable_file_is_reported_apart_from_missing(
    folder: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _lock(monkeypatch, "read_bytes")
    path = tmp_path / "정답.json"
    path.write_text(json.dumps({"pairs": [{"a": f"보고서/{LOCKED}", "b": "보고서/초안.txt", "same": False}]},
                               ensure_ascii=False), encoding="utf-8")
    assert eval_similar.main(["--folder", str(folder), "--labels", str(path)]) == 2
    err = capsys.readouterr().err
    assert "쌍 1개가 폴더에서 읽지 못한 파일을 가리킵니다" in err
    assert "폴더에 없는 파일" not in err and "정답 파일을 읽지 못했습니다" not in err and LOCKED not in err


def test_labels_file_errors_keep_their_own_message(
    folder: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # 없는 정답 파일, JSON이 아닌 글, UTF-8이 아닌 글: 모두 '정답 파일을 읽지 못했습니다'
    for name, data in (("없음.json", None), ("깨짐.json", b"{pairs"), ("cp949.json", "정답".encode("cp949"))):
        path = tmp_path / name
        if data is not None:
            path.write_bytes(data)
        assert eval_similar.main(["--folder", str(folder), "--labels", str(path)]) == 2
        err = capsys.readouterr().err
        assert "정답 파일을 읽지 못했습니다" in err and "폴더 안" not in err


def test_other_folder_error_is_not_blamed_on_labels(
    folder: Path, labels_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def broken(*_: object, **__: object) -> dict:
        raise OSError(5, "입출력 오류")

    monkeypatch.setattr(eval_similar, "collect", broken)
    assert eval_similar.main(["--folder", str(folder), "--labels", str(labels_path)]) == 2
    err = capsys.readouterr().err
    assert "폴더 안 파일을 읽지 못했습니다(OSError)" in err and "정답 파일" not in err
