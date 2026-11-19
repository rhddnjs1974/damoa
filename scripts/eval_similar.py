"""유사 파일 판별 기준을 사람이 고른 정답 쌍으로 잰다(오프라인, DB에 쓰지 않음). 11/19, 팀원 피드백 4-1.

폴더 하나의 파일을 앱과 같은 방법(app.integrations.extract.extract_text로 본문을 뽑고
app.domain.similar.detect의 스케치·compare로 비교)으로 짝지어 보고, 겹침 기준을 0.25~0.6에서 바꿔 가며
정밀도(정리함에 올린 쌍 중 정말 같은 문서의 판인 비율)와 재현율(정답 쌍 중 정리함에 올린 비율)을 표로 낸다.
앱이 지금 쓰는 기준은 detect.SIMILAR_JACCARD(0.45)다.

사용법 (저장소 루트에서)
  backend/.venv/Scripts/python.exe scripts/eval_similar.py --folder 내_폴더 --labels 정답.json

정답.json 형식
  {
    "pairs": [
      {"a": "보고서/초안.docx", "b": "보고서/최종.pdf", "same": true},
      {"a": "강의/2장.pdf", "b": "강의/3장.pdf", "same": false}
    ]
  }
  - a, b: --folder 기준 상대 경로. 구분자는 / 또는 \\ 모두 된다. 같은 쌍을 a·b 순서를 바꿔 다시 적으면 오류
  - same: true면 같은 문서의 판(정리함에 올라와야 하는 쌍), false면 다른 문서(올라오면 안 되는 쌍)
  - 기본으로는 폴더 안 모든 쌍을 보고, 정답 파일에 없는 쌍은 다른 문서로 센다(그래야 정밀도가 뜻이 있다).
    정답 파일에 적은 쌍만 보려면 --labeled-only

옵션
  --thresholds 0.25,0.45,0.6  잴 기준(쉼표로). 기본은 0.25부터 0.6까지 0.05 간격
  --labeled-only    정답 파일에 적은 쌍만 센다
  --show-names      틀린 쌍(잘못 올림·놓침)과 읽지 못해 건너뛴 파일의 경로를 출력(파일 이름이 나오므로 남에게 보여 줄
                    때는 빼고 실행)
  --names-at 0.45   --show-names로 볼 기준(기본은 앱의 기준)
  --json            표 대신 JSON으로 출력(파일 이름은 --show-names일 때만 들어감)

앱과 같게 둔 것: 빈 파일(0바이트)은 비교하지 않는다. 본문 없는 파일의 '이름이 같음'은 그 이름이 폴더에서
딱 둘일 때만. 이름 조건 규칙(겹침 0.25 이상 + 이름 유사도 0.8 이상 + 이름 속 숫자 같음)은 기준과 관계없이 쓴다.
앱과 다르게 둔 것: 내용이 똑같은 파일 여럿은 앱이 첫 파일과만 짝짓지만(정리함 개수를 줄이는 규칙), 여기서는
모든 쌍을 올린 것으로 센다. 판별이 맞았는지를 보는 도구라서다.

읽지 못한 파일: 다른 프로그램이 잠갔거나 OneDrive 온라인 전용이라 폴더 안 파일을 읽지 못하면 그 파일만 건너뛰고
건너뛴 수를 표 위에 적는다(이름은 --show-names일 때만). 정답 파일의 쌍이 건너뛴 파일을 가리키면 따로 알리고 멈춘다.
정답 파일 자체를 읽지 못한 오류와는 다른 문구로 알린다.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections import Counter
from dataclasses import dataclass, field
from itertools import combinations
from pathlib import Path
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.domain.similar.detect import SIMILAR_JACCARD, Candidate, compare, jaccard, name_key, sketch  # noqa: E402
from app.integrations.extract import extract_text  # noqa: E402

SKIP_DIRS = {"node_modules", ".venv", "venv", ".git", "__pycache__", ".idea", ".vscode", "build", "dist", ".gradle"}
MAX_BYTES = 50 * 1024 * 1024  # 올리기 상한과 같은 크기
DEFAULT_THRESHOLDS = tuple(round(0.25 + 0.05 * i, 2) for i in range(8))  # 0.25 ~ 0.6

Pair = tuple[str, str]


class LabelError(ValueError):
    pass


def _norm(path: str) -> str:
    return path.replace("\\", "/").strip("/")


def _key(a: str, b: str) -> Pair:
    return (a, b) if a < b else (b, a)


def collect(folder: Path, skipped: list[str] | None = None) -> dict[str, Candidate]:
    """폴더 안 파일마다 앱과 같은 비교 재료(이름, sha256, 스케치, 본문 유무). 빈 파일과 너무 큰 파일은 뺀다.

    읽지 못한 파일(OSError: 잠긴 파일, 내려받지 않은 온라인 전용 파일 등)은 건너뛰고 상대 경로를 skipped에 넣는다.
    """
    found: dict[str, Candidate] = {}
    for dirpath, dirnames, filenames in os.walk(folder):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))
        for name in sorted(filenames):
            if name.startswith("."):
                continue
            path = Path(dirpath) / name
            rel = _norm(str(path.relative_to(folder)))
            try:
                size = path.stat().st_size
                if size == 0 or size > MAX_BYTES:
                    continue
                data = path.read_bytes()
            except OSError:
                if skipped is not None:
                    skipped.append(rel)
                continue
            extracted = extract_text(name, data)
            found[rel] = Candidate(
                filename=name,
                sha256=hashlib.sha256(data).hexdigest(),
                sketch=sketch(extracted.text),
                has_text=extracted.char_count > 0,
            )
    return found


def load_labels(raw: dict[str, Any], known: set[str], unreadable: frozenset[str] = frozenset()) -> dict[Pair, bool]:
    """정답 파일을 읽어 {쌍: 같은 문서인가}. 폴더에 없는 경로나 겹친 쌍이 있으면 LabelError(이름은 넣지 않음).

    unreadable: 폴더에 있지만 읽지 못해 건너뛴 파일. 그 파일을 가리키는 쌍은 '폴더에 없음'과 따로 알린다.
    """
    pairs = raw.get("pairs") if isinstance(raw, dict) else None
    if not isinstance(pairs, list):
        raise LabelError('정답 파일은 {"pairs": [...]} 형식이어야 합니다')
    labels: dict[Pair, bool] = {}
    missing = 0
    blocked = 0
    for i, item in enumerate(pairs):
        if not isinstance(item, dict) or not isinstance(item.get("same"), bool):
            raise LabelError(f"{i + 1}번째 쌍에 a, b, same(true/false)가 있어야 합니다")
        a, b = _norm(str(item.get("a", ""))), _norm(str(item.get("b", "")))
        if not a or not b or a == b:
            raise LabelError(f"{i + 1}번째 쌍의 a, b가 비었거나 같습니다")
        if a in unreadable or b in unreadable:
            blocked += 1
            continue
        if a not in known or b not in known:
            missing += 1
            continue
        key = _key(a, b)
        if key in labels:
            raise LabelError(f"{i + 1}번째 쌍이 앞에서 이미 나왔습니다")
        labels[key] = item["same"]
    if blocked:
        raise LabelError(
            f"정답 파일의 쌍 {blocked}개가 폴더에서 읽지 못한 파일을 가리킵니다. "
            "다른 프로그램에서 닫거나 내려받은 뒤 다시 실행하세요(--show-names로 파일을 볼 수 있음)"
        )
    if missing:
        raise LabelError(f"정답 파일의 쌍 {missing}개가 폴더에 없는 파일(또는 빈 파일)을 가리킵니다")
    return labels


@dataclass(frozen=True)
class Judged:
    """한 쌍을 앱 규칙으로 본 결과. score: 두 본문의 겹침(둘 다 스케치가 있을 때만)."""

    always: bool  # 겹침 기준과 관계없이 올라오는 쌍(내용이 똑같음, 이름이 같음, 이름 조건)
    score: float | None

    def predicted(self, threshold: float) -> bool:
        return self.always or (self.score is not None and self.score >= threshold)


def judge_all(files: dict[str, Candidate], keys: list[Pair]) -> dict[Pair, Judged]:
    textless_names = Counter(name_key(c.filename) for c in files.values() if not c.has_text)
    out: dict[Pair, Judged] = {}
    for a, b in keys:
        ca, cb = files[a], files[b]
        # 겹침 기준을 무한대로 주면 compare는 기준과 관계없는 규칙에 걸릴 때만 결과를 준다
        base = compare(ca, cb, threshold=float("inf"))
        if base is not None and base[0] == "name" and textless_names[name_key(ca.filename)] > 2:
            base = None  # 앱과 같게: 흔한 이름(image001.png 여럿)은 이름만으로 묶지 않는다
        score = jaccard(ca.sketch, cb.sketch) if ca.sketch and cb.sketch else None
        out[(a, b)] = Judged(always=base is not None, score=score)
    return out


@dataclass
class Row:
    threshold: float
    tp: int
    fp: int
    fn: int
    precision: float | None
    recall: float | None
    wrong: dict[str, list[Pair]] = field(default_factory=dict)  # false_positive / false_negative


@dataclass
class Report:
    files: int
    pairs: int  # 센 쌍 수
    positives: int  # 그중 정답이 같은 문서인 쌍
    rows: list[Row]
    skipped: list[str] = field(default_factory=list)  # 읽지 못해 건너뛴 파일(상대 경로)


def evaluate(folder: Path, raw_labels: dict[str, Any], thresholds: list[float], labeled_only: bool = False) -> Report:
    skipped: list[str] = []
    files = collect(folder, skipped)
    labels = load_labels(raw_labels, set(files), frozenset(skipped))
    keys = sorted(labels) if labeled_only else [_key(a, b) for a, b in combinations(sorted(files), 2)]
    judged = judge_all(files, keys)
    truth = {k: labels.get(k, False) for k in keys}
    rows: list[Row] = []
    for t in thresholds:
        fp_pairs = [k for k in keys if judged[k].predicted(t) and not truth[k]]
        fn_pairs = [k for k in keys if not judged[k].predicted(t) and truth[k]]
        tp = sum(1 for k in keys if judged[k].predicted(t) and truth[k])
        fp, fn = len(fp_pairs), len(fn_pairs)
        rows.append(
            Row(
                threshold=t,
                tp=tp,
                fp=fp,
                fn=fn,
                precision=round(tp / (tp + fp), 3) if tp + fp else None,
                recall=round(tp / (tp + fn), 3) if tp + fn else None,
                wrong={"false_positive": fp_pairs, "false_negative": fn_pairs},
            )
        )
    return Report(files=len(files), pairs=len(keys), positives=sum(truth.values()), rows=rows, skipped=skipped)


def _fmt(value: float | None) -> str:
    return "-" if value is None else f"{value:.3f}"


def render(report: Report, show_names: bool, names_at: float) -> str:
    lines = [
        f"파일 {report.files}개, 센 쌍 {report.pairs}개(정답이 같은 문서인 쌍 {report.positives}개). "
        f"앱 기준 {SIMILAR_JACCARD:g}에 * 표시",
        "",
        "기준    맞게 올림  잘못 올림  놓침   정밀도  재현율",
    ]
    if report.skipped:
        lines.insert(
            1, f"폴더 안 파일 {len(report.skipped)}개를 읽지 못해 건너뛰었습니다(잠긴 파일, 내려받지 않은 온라인 전용 파일 등)"
        )
    for r in report.rows:
        mark = "*" if abs(r.threshold - SIMILAR_JACCARD) < 1e-9 else " "
        lines.append(f"{r.threshold:.2f}{mark}  {r.tp:>9} {r.fp:>10} {r.fn:>5}   {_fmt(r.precision):>6}  {_fmt(r.recall):>6}")
    if show_names:
        row = min(report.rows, key=lambda r: abs(r.threshold - names_at))
        lines += ["", f"기준 {row.threshold:g}에서 틀린 쌍"]
        for label, kind in (("잘못 올림", "false_positive"), ("놓침", "false_negative")):
            for a, b in row.wrong[kind]:
                lines.append(f"  {label}: {a}  |  {b}")
        if report.skipped:
            lines += ["", "읽지 못해 건너뛴 파일"] + [f"  {p}" for p in report.skipped]
    return "\n".join(lines)


def to_json(report: Report, show_names: bool) -> dict[str, Any]:
    return {
        "files": report.files,
        "pairs": report.pairs,
        "positives": report.positives,
        "skipped": len(report.skipped),
        **({"skipped_names": report.skipped} if show_names else {}),
        "app_threshold": SIMILAR_JACCARD,
        "rows": [
            {
                "threshold": r.threshold,
                "tp": r.tp,
                "fp": r.fp,
                "fn": r.fn,
                "precision": r.precision,
                "recall": r.recall,
                **({"wrong": {k: [list(p) for p in v] for k, v in r.wrong.items()}} if show_names else {}),
            }
            for r in report.rows
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="유사 파일 판별 기준을 정답 쌍으로 잰다(오프라인)")
    parser.add_argument("--folder", required=True, type=Path)
    parser.add_argument("--labels", required=True, type=Path)
    parser.add_argument("--thresholds", default=",".join(f"{t:g}" for t in DEFAULT_THRESHOLDS))
    parser.add_argument("--labeled-only", action="store_true")
    parser.add_argument("--show-names", action="store_true")
    parser.add_argument("--names-at", type=float, default=SIMILAR_JACCARD)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    if not args.folder.is_dir():
        print("폴더가 없습니다", file=sys.stderr)
        return 2
    try:
        thresholds = sorted({round(float(x), 4) for x in args.thresholds.split(",") if x.strip()})
    except ValueError:
        print("--thresholds는 쉼표로 나눈 숫자여야 합니다", file=sys.stderr)
        return 2
    # 정답 파일 읽기와 폴더 평가의 오류를 나눠 알린다(폴더 안 파일 오류를 정답 파일 탓으로 적지 않게)
    try:
        raw = json.loads(args.labels.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:  # ValueError: JSON 형식 오류, UTF-8이 아닌 글
        print(f"정답 파일을 읽지 못했습니다({type(exc).__name__})", file=sys.stderr)
        return 2
    try:
        report = evaluate(args.folder, raw, thresholds, args.labeled_only)
    except OSError as exc:  # 파일별 오류는 collect가 건너뛴다. 여기는 그 밖의 폴더 오류
        print(f"폴더 안 파일을 읽지 못했습니다({type(exc).__name__})", file=sys.stderr)
        return 2
    except LabelError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if report.skipped and args.json:  # JSON 출력은 그대로 두고 알림은 stderr로
        print(f"폴더 안 파일 {len(report.skipped)}개를 읽지 못해 건너뛰었습니다", file=sys.stderr)
    if args.json:
        print(json.dumps(to_json(report, args.show_names), ensure_ascii=False, indent=2))
    else:
        print(render(report, args.show_names, args.names_at))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
