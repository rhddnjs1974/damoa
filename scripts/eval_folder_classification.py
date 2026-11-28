"""폴더로 정리해 둔 내 파일로 자동 분류 정확도를 잰다(오프라인, DB에 쓰지 않음).

이미 "학기/과목/..." 폴더로 정리해 둔 파일이 있으면, 그 폴더가 정답이다. 분류기에는 파일 이름·본문·수정 시각만
주고(폴더는 안 줌) 고른 과목이 폴더의 과목과 같은지 센다.

두 방식
- cold: 아무 과목에도 파일이 없는 상태(처음 쓰는 날). 과목 정보는 eClass에서 동기화한 것뿐
- learn: 파일을 수정 시각 순서로 넣으면서, 하나를 분류할 때마다 그 파일을 정답 과목에 넣는다
  (사용자가 계속 고쳐 준다고 가정). 쓸수록 나아지는지 본다

사용법 (저장소 루트에서, 먼저 eClass 전체 학기 동기화가 돼 있어야 함)
  backend/.venv/Scripts/python.exe scripts/eval_folder_classification.py --mapping 매핑.json
  매핑.json: {"root": "C:/.../내 폴더", "courses": {"3학년 2학기/이산수학": "이산수학 01분반", ...}}
  courses의 키는 root 기준 폴더 경로, 값은 eClass 과목 이름(화면에 보이는 그대로)

옵션
  --per-course 40   과목마다 최대 몇 개(경로 순으로 고르게 뽑음). 0이면 전부
  --split dev|test|all  과목마다 고른 파일을 번갈아 둘로 나눈다. 분류기를 고칠 때는 dev만 보고,
                    결과 보고는 test로 한다(고칠 때 본 파일로 잰 숫자는 실제보다 좋게 나오므로)
  --docs-only       소스 코드·데이터 파일(.py .c .csv 등)을 뺀다(프로젝트 저장소 통째로는 올리지 않는다고 가정)
  --show-wrong      틀린 파일과 고른 과목을 출력(파일 이름이 나오므로 남에게 보여 줄 때는 빼고 실행)
  --show-unclassified  분류 안 한 파일과 1위 후보를 출력
  --cache 경로.json   본문 추출 결과를 저장해 두고 다시 쓴다(분류기를 고치며 여러 번 돌릴 때). 본문이 들어 있으니 저장소 밖에 둘 것
  --batch none|folder|mixed  한 번에 올리는 묶음을 어떻게 가정할지
                    none: 하나씩 올림(기본)
                    folder: 같은 폴더에서 고른 파일을 한 번에 끌어 놓음(폴더 이름은 분류기에 주지 않음)
                    mixed: 같은 학기 여러 과목 파일을 섞어 --batch-size개씩 올림(다운로드 폴더를 한꺼번에 올리는 경우).
                      묶음 근거가 다른 과목 파일을 끌어가지 않는지 보는 용도
  --batch-size 5    mixed일 때 묶음 크기
  --keep-identical  동기화가 받아 둔 eClass 제출물 본문은 과목 자료에 들어간다. 기본으로는 평가 파일과 크기가 같은
                    제출물(같은 파일)의 본문을 빼고 잰다(같은 파일이면 본문이 같아 당연히 맞으므로). 이 옵션이면 빼지 않는다.
                    크기가 같다는 근거 자체("eClass에 제출한 파일과 같음")는 실제로도 쓰는 근거라 그대로 둔다
  --no-submission-texts  제출물 본문을 모두 빼고 잰다(제출물 본문 효과 비교용)
  --no-prior        이전에 넣어 둔 내 파일 근거(11/19, apply_prior_context)를 끄고 잰다(전후 비교용).
                    learn에서만 차이가 난다: 하나를 분류할 때마다 정답 과목에 넣으므로 그 파일이 다음 파일의 '이전 파일'이
                    된다. 폴더 경로는 저장하지 않으므로 이전 파일에는 이름·수정 시각·과목만 준다(서버와 같음)
  --max-chars 20000 본문을 앞에서 이만큼만 쓴다(로컬 폴더 후보처럼, 11/16). 0이면 전부
  --drop sub|course|term  폴더를 끌어 놓는 경우(분류기에 폴더 경로를 준다). 주면 --batch는 무시한다
                    sub: 과목 폴더 아래 하위 폴더를 하나씩 끌어 놓음. 과목 폴더 이름은 주지 않는다
                         (과목 폴더에 바로 있는 파일은 폴더 없이 한 번에)
                    course: 과목 폴더를 통째로(사용자가 붙인 과목 폴더 이름이 경로에 들어감)
                    term: 학기 폴더를 통째로(학기 안 여러 과목이 한 번에 섞여 들어감)
                    화면처럼 한 요청에 30개씩 나눠 올린다
  --ai              확신이 낮은 파일만 AI로(11/20 6번 묶음, docs/classification.md 'AI 단계'). 규칙이 분류하지 못했거나
                    확신이 0.5 미만인 파일만 서버와 같은 지시문(app/domain/services/classify_ai.py)으로 묻고, 규칙만과
                    규칙 + AI의 정답·틀림·분류 안 함·수정률을 같은 표로 낸다. AI가 '모름'이면 규칙 결과를 그대로 둔다.
                    과목 목록은 파일 수정 시각이 든 학기의 과목(그런 학기가 없으면 전부)이다. 서버는 '이번 학기' 과목을 보낸다.
                    --yes가 없으면 미리보기만 한다: AI를 부르지 않고 부를 파일 수와 어림 비용(글자 수를 토큰 수로 보고,
                    출력은 상한으로)만 출력한다
  --yes             --ai에서 실제로 Claude를 부른다(과금). 배포 설정과 같은 LLM_PROVIDER=anthropic·ANTHROPIC_API_KEY·
                    CLASSIFY_LLM_MODEL을 쓰고, 호출마다 ai_usage_logs에 feature='classify.eval'로 남는다(서비스 한 달 예산에
                    들어감, 하루 횟수에는 안 들어감). 이번 달 남은 예산이 어림 상한보다 적으면 부르지 않는다
  --ai-max 100      --ai에서 부를 파일 수 상한(정한 값). 넘으면 앞에서부터 이만큼만 묻는다
  --bands           규칙이 과목을 고른 파일을 확신도 구간별로 나눠 정답·틀림을 센다(11/28, 11/25 회의의 자동 적용 기준
                    85%·95% 논의용). '확신 X 이상만 자동 적용'했을 때 적용되는 파일 수와 그중 틀린 파일 수도 낸다
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time
from collections import Counter, defaultdict
from collections.abc import Collection
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

SKIP_DIRS = {"node_modules", ".venv", "venv", ".git", "__pycache__", ".idea", ".vscode", "build", "dist", ".gradle"}
EXTENSIONS = {
    ".pdf", ".pptx", ".ppt", ".docx", ".doc", ".hwp", ".hwpx", ".txt", ".md", ".ipynb",
    ".zip", ".jpg", ".jpeg", ".png", ".xlsx", ".csv", ".py", ".c", ".cpp", ".java",
}
CODE_EXTENSIONS = {".py", ".c", ".cpp", ".java", ".csv", ".xlsx"}
MAX_BYTES = 50 * 1024 * 1024
PER_REQUEST = 30  # 화면이 한 요청에 보내는 파일 수(backend MAX_FILES_PER_REQUEST)
REBUILD_EVERY = 10


def collect(root: Path, folder: str, per_course: int, split: str, docs_only: bool) -> list[Path]:
    base = root / folder
    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))
        for name in sorted(filenames):
            p = Path(dirpath) / name
            suffix = p.suffix.lower()
            if docs_only and suffix in CODE_EXTENSIONS:
                continue
            if suffix in EXTENSIONS and p.stat().st_size <= MAX_BYTES:
                found.append(p)
    if per_course and len(found) > per_course:
        step = len(found) / per_course
        found = [found[int(i * step)] for i in range(per_course)]
    if split == "dev":
        return found[0::2]
    if split == "test":
        return found[1::2]
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="폴더 정답으로 자동 분류 정확도 측정(DB에 쓰지 않음)")
    parser.add_argument("--mapping", required=True)
    parser.add_argument("--email", help="잴 사용자(로그인 이메일). 없으면 예전 시연 사용자, 그것도 없으면 사용자가 하나일 때 그 사용자")
    parser.add_argument("--per-course", type=int, default=40)
    parser.add_argument("--split", choices=["dev", "test", "all"], default="all")
    parser.add_argument("--docs-only", action="store_true")
    parser.add_argument("--show-wrong", action="store_true")
    parser.add_argument("--show-unclassified", action="store_true")
    parser.add_argument("--cache")
    parser.add_argument("--batch", choices=["none", "folder", "mixed"], default="none")
    parser.add_argument("--batch-size", type=int, default=5)
    parser.add_argument("--drop", choices=["none", "sub", "course", "term"], default="none")
    parser.add_argument("--keep-identical", action="store_true")
    parser.add_argument("--no-submission-texts", action="store_true")
    parser.add_argument("--max-chars", type=int, default=0)
    parser.add_argument("--no-prior", action="store_true")
    parser.add_argument("--ai", action="store_true")
    parser.add_argument("--yes", action="store_true")
    parser.add_argument("--ai-max", type=int, default=100)
    parser.add_argument("--bands", action="store_true")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")

    import sqlalchemy as sa

    from app.db import SessionLocal
    from app.domain.classify import BatchFile, PriorFile, TfIdf, classify_batch, load_candidates
    from app.domain.models import File, FileOrigin
    from app.domain.models import User
    from app.domain.services.auth import normalize_email
    from app.domain.services.demo import get_demo_user
    from app.integrations.extract import extract_text

    spec = json.loads(Path(args.mapping).read_text(encoding="utf-8"))
    root = Path(spec["root"])
    with SessionLocal() as session:
        if args.email:
            user = session.scalars(sa.select(User).where(User.email == normalize_email(args.email))).first()
        else:
            user = get_demo_user(session)
            if user is None:
                users = session.scalars(sa.select(User).limit(2)).all()
                user = users[0] if len(users) == 1 else None
        if user is None:
            print("잴 사용자를 찾지 못했습니다. --email로 로그인 이메일을 주세요.")
            return 1
        candidates, _ = load_candidates(session, user.id, datetime.now(UTC))
    by_name = {c.name: c for c in candidates}
    missing = sorted(set(spec["courses"].values()) - set(by_name))
    if missing:
        print(f"매핑의 과목 이름이 eClass 과목에 없습니다: {missing}")
        return 1

    # 파일 모으기와 본문 추출(한 번만)
    samples: list[dict] = []
    cache: dict[str, list] = {}
    if args.cache and Path(args.cache).exists():
        cache = json.loads(Path(args.cache).read_text(encoding="utf-8"))
    t0 = time.perf_counter()
    for folder, course_name in spec["courses"].items():
        for path in collect(root, folder, args.per_course, args.split, args.docs_only):
            key = f"{path}|{path.stat().st_mtime_ns}"
            if key not in cache:
                extracted = extract_text(path.name, path.read_bytes())
                cache[key] = [extracted.method, extracted.text]
            method, text = cache[key]
            if args.max_chars:
                text = text[: args.max_chars]  # 로컬 폴더 후보: 브라우저가 본문 앞부분만 보냄(11/16)
            samples.append(
                {
                    "path": path,
                    "size": path.stat().st_size,
                    "rel": path.relative_to(root / folder),
                    "key": folder,
                    "name": path.name,
                    "text": text,
                    "method": method,
                    "date": datetime.fromtimestamp(path.stat().st_mtime, tz=UTC),
                    "truth": by_name[course_name].id,
                    "truth_name": course_name,
                    "term": by_name[course_name].term_name,
                }
            )
    extract_s = time.perf_counter() - t0
    if args.cache:
        Path(args.cache).write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    for i, s in enumerate(samples):
        s["idx"] = i
    methods = Counter(s["method"] for s in samples)
    print(f"파일 {len(samples)}개, 과목 {len(spec['courses'])}개, 본문 추출 {extract_s:.1f}초 | 형식 {dict(methods)}")

    if args.no_submission_texts or not args.keep_identical:
        sizes = {s["size"] for s in samples}
        with SessionLocal() as session:
            query = sa.select(File.id).where(File.user_id == user.id, File.origin == FileOrigin.LMS_SUBMISSION)
            if not args.no_submission_texts:
                query = query.where(File.size_bytes.in_(sizes))
            excluded = set(session.scalars(query).all())
            candidates, _ = load_candidates(session, user.id, datetime.now(UTC), exclude_file_ids=excluded)
        by_name = {c.name: c for c in candidates}
        what = "모든 제출물" if args.no_submission_texts else "평가 파일과 같은 제출물"
        print(f"{what} {len(excluded)}개의 본문을 과목 자료에서 뺌")

    base_profiles = {c.id: c.profile_text for c in candidates}

    def drop_folder(x: dict) -> str | None:
        rel_dirs = list(x["rel"].parent.parts)
        if args.drop == "sub":
            return "/".join(rel_dirs) or None
        if args.drop == "course":
            return "/".join([Path(x["key"]).name, *rel_dirs])
        return "/".join([*Path(x["key"]).parts, *rel_dirs])

    def drop_key(x: dict) -> tuple:
        if args.drop == "sub":
            return (x["key"], x["rel"].parts[0] if len(x["rel"].parts) > 1 else "")
        if args.drop == "course":
            return (x["key"],)
        return (Path(x["key"]).parts[0],)

    def make_batches(items: list[dict]) -> list[list[dict]]:
        if args.drop != "none":
            drops: dict[tuple, list[dict]] = defaultdict(list)
            for x in items:
                x["folder"] = drop_folder(x)
                drops[drop_key(x)].append(x)
            out: list[list[dict]] = []
            for files in drops.values():
                files = sorted(files, key=lambda x: f"{x['folder'] or ''}/{x['name']}")  # 화면처럼 놓은 폴더 기준 경로 순
                out += [files[i : i + PER_REQUEST] for i in range(0, len(files), PER_REQUEST)]
            return out
        if args.batch == "none":
            return [[x] for x in items]
        if args.batch == "folder":
            groups: dict[Path, list[dict]] = defaultdict(list)
            for x in items:
                groups[x["path"].parent].append(x)
            return list(groups.values())
        rng = random.Random(20261114)
        by_term: dict[str | None, list[dict]] = defaultdict(list)
        for x in items:
            by_term[x["term"]].append(x)
        batches: list[list[dict]] = []
        for term in sorted(by_term, key=str):
            pool = by_term[term][:]
            rng.shuffle(pool)
            batches += [pool[i : i + args.batch_size] for i in range(0, len(pool), args.batch_size)]
        return batches

    def run(mode: str) -> dict:
        for c in candidates:
            c.profile_text = base_profiles[c.id]
        tfidf = TfIdf({str(c.id): c.profile_text for c in candidates})
        batches = make_batches(samples)
        if mode == "learn":
            batches = sorted(batches, key=lambda b: min(x["date"] for x in b))
        outcome: Counter[str] = Counter()
        per_course: dict[str, Counter[str]] = defaultdict(Counter)
        wrong: list[tuple[str, str, str]] = []
        unclassified: list[tuple[str, str, str]] = []
        t = time.perf_counter()
        added = 0
        prior: list[PriorFile] = []  # learn: 이미 정답 과목에 넣은 파일(다음 파일에는 '이전에 넣어 둔 내 파일')
        records: list[tuple[int, Any]] = []  # (샘플 번호, 규칙 결과). --ai가 확신 낮은 파일을 고를 때 쓴다
        for batch in batches:
            results = classify_batch(
                [BatchFile(x["name"], x["text"], x["date"], x.get("folder"), x["size"]) for x in batch], candidates, tfidf,
                prior=() if args.no_prior else prior,
            )
            for s, result in zip(batch, results, strict=True):
                records.append((s["idx"], result))
                if result.course_id is None:
                    kind = "unclassified"
                    hint = f"{result.ranking[0].course_name}({result.ranking[0].score})" if result.ranking else "-"
                    unclassified.append((s["truth_name"], str(s["path"].relative_to(root)), f"{s['method']} {len(s['text'])}자, 1위 {hint}"))
                elif result.course_id == s["truth"]:
                    kind = "correct"
                else:
                    kind = "wrong"
                    wrong.append((s["truth_name"], str(s["path"].relative_to(root)), result.course_name or ""))
                outcome[kind] += 1
                per_course[s["truth_name"]][kind] += 1
            if mode == "learn":
                prior += [PriorFile(s["name"], s["date"], s["truth"]) for s in batch]
                for s in batch:
                    added += 1  # 11/14 첫 측정과 같은 주기: 파일 수로 세고, 본문 있는 파일 차례에서만 다시 계산
                    if s["text"]:
                        truth = next(c for c in candidates if c.id == s["truth"])
                        truth.profile_text += "\n" + s["text"][:20_000]
                        if added % REBUILD_EVERY == 0:
                            tfidf = TfIdf({str(c.id): c.profile_text for c in candidates})
        elapsed = time.perf_counter() - t
        return {"outcome": outcome, "per_course": per_course, "wrong": wrong, "unclassified": unclassified, "seconds": elapsed,
                "records": records}

    ai_answers: dict[int, Any] = {}  # 샘플 번호 → AI 답(같은 파일은 두 방식에서 한 번만 묻는다)
    ai_runner = make_ai_runner(args, user, samples, candidates, ai_answers) if args.ai else None
    for mode, label in (("cold", "처음 쓰는 날(과목에 파일 없음)"), ("learn", "쓰면서(분류할 때마다 정답 과목에 넣음)")):
        r = run(mode)
        o = r["outcome"]
        n = sum(o.values())
        placed = o["correct"] + o["wrong"]
        where = f"폴더 놓기 {args.drop}" if args.drop != "none" else f"묶음 {args.batch}"
        print(f"\n== {label} | {where} | 이전 파일 근거 {'끔' if args.no_prior else '켬'}")
        print(
            f"정답 {o['correct']}/{n} ({o['correct'] / n:.1%}) | 틀림 {o['wrong']} ({o['wrong'] / n:.1%}) | "
            f"분류 안 함 {o['unclassified']} ({o['unclassified'] / n:.1%}) | "
            f"넣은 것 중 정답 {o['correct'] / placed:.1%}" if placed else "넣은 파일 없음"
        )
        print(f"수정률로 환산(틀림 + 분류 안 함) {(o['wrong'] + o['unclassified']) / n:.1%} | 파일당 {r['seconds'] / n * 1000:.0f}ms")
        print("과목별 정답/틀림/안 함:")
        for name, c in sorted(r["per_course"].items()):
            print(f"  {name}: {c['correct']}/{c['wrong']}/{c['unclassified']}")
        if args.show_wrong and r["wrong"]:
            print("틀린 것(정답 과목 | 파일 | 고른 과목):")
            for truth, rel, picked in r["wrong"]:
                print(f"  {truth} | {rel} | {picked}")
        if args.show_unclassified and r["unclassified"]:
            print("분류 안 한 것(정답 과목 | 파일 | 본문·1위 후보):")
            for truth, rel, note in r["unclassified"]:
                print(f"  {truth} | {rel} | {note}")
        if args.bands:
            print_bands(samples, r["records"])
        if ai_runner is not None:
            ai_runner(r["records"])
    return 0


# ---------------------------------------------------------------------------
# --ai: 확신이 낮은 파일만 AI로(11/20 6번 묶음)
# ---------------------------------------------------------------------------


BAND_EDGES = (0.0, 0.4, 0.5, 0.6, 0.7, 0.8, 0.85, 0.9, 0.95, 1.0)
THRESHOLDS = (0.5, 0.7, 0.8, 0.85, 0.9, 0.95)


def band_counts(samples: list[dict], records: list[tuple[int, Any]]) -> tuple[list[tuple[str, int, int]], list[tuple[float, int, int]]]:
    """(구간 이름, 정답, 틀림) 목록과 (기준, 그 이상 파일 수, 그중 틀림) 목록. 분류 안 한 파일은 자동 적용 대상이 아니라 뺀다."""
    truth = {s["idx"]: s["truth"] for s in samples}
    placed = [(r.confidence, r.course_id == truth[i]) for i, r in records if r.course_id is not None]
    bands: list[tuple[str, int, int]] = []
    for k, lo in enumerate(BAND_EDGES[:-1]):
        hi = BAND_EDGES[k + 1]
        last = k == len(BAND_EDGES) - 2
        inside = [ok for c, ok in placed if lo <= c and (c <= hi if last else c < hi)]
        bands.append((f"{lo:.2f}~{hi:.2f}" + ("" if last else " 미만"), sum(inside), len(inside) - sum(inside)))
    above = [(t, sum(1 for c, _ in placed if c >= t), sum(1 for c, ok in placed if c >= t and not ok)) for t in THRESHOLDS]
    return bands, above


def print_bands(samples: list[dict], records: list[tuple[int, Any]]) -> None:
    bands, above = band_counts(samples, records)
    n = len(records)
    print("확신도 구간별(과목을 고른 파일만):")
    print("| 구간 | 정답 | 틀림 | 틀림 비율 |")
    print("| --- | --- | --- | --- |")
    for name, ok, bad in bands:
        rate = f"{bad / (ok + bad):.1%}" if ok + bad else "-"
        print(f"| {name} | {ok} | {bad} | {rate} |")
    print(f"확신 X 이상만 자동 적용하면(전체 {n}개 중):")
    print("| 기준 | 자동 적용 | 그중 틀림 | 틀림 비율 | 나머지(사용자 확인) |")
    print("| --- | --- | --- | --- | --- |")
    for t, cnt, bad in above:
        rate = f"{bad / cnt:.1%}" if cnt else "-"
        print(f"| {t:.2f} | {cnt} | {bad} | {rate} | {n - cnt} |")


def ai_targets(records: list[tuple[int, Any]], low: float) -> list[int]:
    """규칙이 분류하지 못했거나 확신이 low 미만인 파일(판단 창이 'AI로 과목 찾기'를 보이는 기준)."""
    return [i for i, r in records if r.course_id is None or r.confidence < low]


def ai_options(candidates: list[Any], when: datetime) -> list[Any]:
    """파일 수정 시각이 든 학기의 과목(없으면 전부)을 서버와 같은 꼴(CourseOption)로."""
    from app.domain.services.classify_ai import CourseOption

    picked = [c for c in candidates if c.contains(when)] or list(candidates)
    picked.sort(key=lambda c: c.name)
    return [
        CourseOption(c.id, c.name, c.term_name,
                     tuple(sorted((int(i.week_no), i.title) for i in c.items if i.week_no is not None)))
        for c in picked
    ]


def tally(samples: list[dict], records: list[tuple[int, Any]], answers: dict[int, Any] | None,
          targets: Collection[int] | None = None) -> Counter[str]:
    """정답·틀림·분류 안 함. answers가 있으면 AI가 과목을 고른 파일은 그 과목으로 바꿔 센다('모름'은 규칙 결과 그대로).

    AI 답은 이 방식(records)에서 AI 대상인 파일(targets)에만 쓴다. answers는 두 방식(처음·쓰면서)이 같이 쓰므로, 한 방식에서
    대상이라 받은 답이 다른 방식에서 확신이 높은 파일까지 바꾸지 않게 한다(11/20 2차 검토). targets를 주지 않으면
    서버와 같은 기준(classify_ai.LOW_CONFIDENCE)으로 records에서 고른다.
    """
    if answers and targets is None:
        from app.domain.services.classify_ai import LOW_CONFIDENCE

        targets = ai_targets(records, LOW_CONFIDENCE)
    allowed = set(targets or ())
    out: Counter[str] = Counter()
    for i, r in records:
        course_id = r.course_id
        a = (answers or {}).get(i) if i in allowed else None
        if a is not None and a.course_id is not None:
            course_id = a.course_id
        if course_id is None:
            out["unclassified"] += 1
        elif course_id == samples[i]["truth"]:
            out["correct"] += 1
        else:
            out["wrong"] += 1
    return out


def ai_table(before: Counter[str], after: Counter[str]) -> list[str]:
    def row(name: str, o: Counter[str]) -> str:
        n = sum(o.values()) or 1
        return (f"| {name} | {o['correct']} ({o['correct'] / n:.1%}) | {o['wrong']} ({o['wrong'] / n:.1%}) | "
                f"{o['unclassified']} ({o['unclassified'] / n:.1%}) | {(o['wrong'] + o['unclassified']) / n:.1%} |")

    return ["| 방식 | 정답 | 틀림 | 분류 안 함 | 수정률(틀림 + 분류 안 함) |", "| --- | --- | --- | --- | --- |",
            row("규칙만", before), row("규칙 + AI(확신 낮은 파일만)", after)]


def preview_cost(prompts: list[str], model: str) -> tuple[int, int, float, bool]:
    """(호출 수, 보낼 글자 합, 어림 상한 USD, 그 모델 단가를 아는가). 글자 수를 입력 토큰 수로, 출력은 상한(MAX_OUTPUT)으로 본다.
    단가를 모르는 모델이면 표에서 가장 비싼 단가로."""
    from decimal import Decimal

    from app.domain.services.ai_tools import _worst_prices
    from app.domain.services.classify_ai import MAX_OUTPUT, SYSTEM
    from app.integrations.llm.usage import find_price, load_price_table

    chars = sum(len(p) + len(SYSTEM) for p in prompts)
    price = find_price(load_price_table(), "anthropic", model)
    if price is not None:
        p_in, p_out = price.input_usd_per_mtok, price.output_usd_per_mtok
    else:
        p_in, p_out = _worst_prices()
    usd = (Decimal(chars) * p_in + Decimal(MAX_OUTPUT * len(prompts)) * p_out) / Decimal(1_000_000)
    return len(prompts), chars, float(usd), price is not None


def make_ai_runner(args: argparse.Namespace, user: Any, samples: list[dict], candidates: list[Any],
                   answers: dict[int, Any]):  # noqa: ANN201
    """--ai 한 방식의 규칙 결과(records)를 받아 미리보기를 출력하고, --yes면 AI에 묻고 전후 표를 출력하는 함수."""
    from app.api.classify_ai import DEFAULT_MODEL, get_classify_llm_client
    from app.config import settings
    from app.db import SessionLocal
    from app.domain.services.ai_tools import quota_state
    from app.domain.services.classify_ai import LOW_CONFIDENCE, ClassifyAiError, ask, build_request, head_of

    model = (settings.CLASSIFY_LLM_MODEL or "").strip() or DEFAULT_MODEL

    def runner(records: list[tuple[int, Any]]) -> None:
        targets = ai_targets(records, LOW_CONFIDENCE)
        todo = [i for i in targets if i in answers or samples[i]["text"].strip()]  # 본문이 없으면 서버도 부르지 않는다
        new = [i for i in todo if i not in answers][: max(0, args.ai_max - len(answers))]
        plans = {i: (head_of(samples[i]["text"]), ai_options(candidates, samples[i]["date"])) for i in new}
        prompts = [build_request(h, o)[1] for h, o in plans.values()]
        calls, chars, usd, known = preview_cost(prompts, model)
        print(f"\nAI 대상(분류 못 함 또는 확신 {LOW_CONFIDENCE} 미만) {len(targets)}개, 본문 있음 {len(todo)}개, "
              f"새로 물을 파일 {calls}개 | 보낼 글자 {chars:,}자 | 어림 상한 ${usd:.4f}"
              + ("" if known else " (모델 단가를 몰라 가장 비싼 단가로)"))
        if not args.yes:
            print("미리보기만 했습니다. 실제로 부르려면 --yes를 붙이세요(과금).")
            return
        client = get_classify_llm_client()
        if client is None or client.provider != "anthropic":
            print("AI가 연결되지 않았습니다(LLM_PROVIDER=anthropic과 ANTHROPIC_API_KEY 필요). 부르지 않았습니다.")
            return
        failed = 0
        with SessionLocal() as session:
            q = quota_state(session, user, daily_limit=10**9, monthly_budget_usd=settings.AI_MONTHLY_BUDGET_USD)
            if q.spent_month_usd + usd > q.monthly_budget_usd:
                print(f"이번 달 남은 AI 예산(${q.monthly_budget_usd - q.spent_month_usd:.4f})이 어림 상한보다 적어 부르지 않았습니다.")
                return
            for i, (head, options) in plans.items():
                try:
                    answers[i], _ = ask(session, client, user_id=user.id, head=head, options=options,
                                        feature="classify.eval")
                except ClassifyAiError:
                    failed += 1
        asked = [answers[i] for i in todo if i in answers]
        print(f"AI 답 {len(asked)}개: 과목을 고름 {sum(1 for a in asked if a.course_id)}개, "
              f"모름 {sum(1 for a in asked if not a.course_id)}개, "
              f"근거 구절이 본문에 없음 {sum(1 for a in asked if a.course_id and not a.evidence_found)}개, 실패 {failed}개")
        for line in ai_table(tally(samples, records, None), tally(samples, records, answers, targets)):
            print(line)

    return runner


if __name__ == "__main__":
    sys.exit(main())
