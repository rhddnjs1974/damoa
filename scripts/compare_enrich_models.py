"""필기 인식 모델 비교(11/26 최재원 결정: 실제 파일로 Opus 5.5, Sonnet 5.5, Haiku 5.5를 비교한 뒤 ENRICH_LLM_MODEL을 정함).

실제 Claude API를 부른다(과금). 최재원 승인을 받고 돌린다. 운영 DB는 건드리지 않는다.
같은 파일을 모델마다 같은 지시문(app/domain/services/enrich.py의 필기 인식 지시문)으로 보내고, 결과 글자·토큰·비용·시간을
나란히 적은 보고서(Markdown)를 만든다. 어느 쪽이 맞게 읽었는지는 사람이 원본과 견줘 판단한다(정답 자동 채점 없음).

사용 (저장소 루트, PowerShell). API 키는 환경변수 ANTHROPIC_API_KEY, 없으면 backend/.env에서 읽고 출력하지 않는다.
  $env:ANTHROPIC_API_KEY = "..."
  backend\\.venv\\Scripts\\python.exe scripts\\compare_enrich_models.py 폴더 --out docs\\enrich-model-compare.md --max-usd 2
  backend\\.venv\\Scripts\\python.exe scripts\\compare_enrich_models.py 폴더 --dry-run      # 부르지 않고 대상과 최대 비용만
폴더 안의 jpg·png·webp·gif·pdf를 읽는다(PDF는 앞 6쪽만). 사진이 3.5MB를 넘으면 건너뛴다(브라우저가 줄여 보내는 것과 같게 하려면
미리 줄여 넣을 것).
"""

from __future__ import annotations

import argparse
import io
import os
import sys
import time
from decimal import Decimal
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "backend"))

from app.domain.services.enrich import (  # noqa: E402
    _OCR_SYSTEM,
    CHUNK_PAGES,
    IMAGE_TYPES,
    MAX_IMAGE_BYTES,
    OCR_MAX_OUTPUT,
    _ocr_prompt,
    _ocr_schema,
    _parse_pages,
)
from app.integrations.llm.base import LlmAttachment, LlmError  # noqa: E402
from app.integrations.llm.usage import compute_cost, find_price, load_price_table  # noqa: E402

MODELS = ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"]


def attachments_for(path: Path) -> tuple[LlmAttachment, int] | None:
    suffix = path.suffix.lower()
    data = path.read_bytes()
    if suffix in IMAGE_TYPES:
        if len(data) > MAX_IMAGE_BYTES:
            return None
        return LlmAttachment("image", IMAGE_TYPES[suffix], data), 1
    if suffix == ".pdf":
        from pypdf import PdfReader, PdfWriter

        reader = PdfReader(io.BytesIO(data))
        writer = PdfWriter()
        n = min(CHUNK_PAGES, len(reader.pages))
        for i in range(n):
            writer.add_page(reader.pages[i])
        buf = io.BytesIO()
        writer.write(buf)
        return LlmAttachment("pdf", "application/pdf", buf.getvalue()), n
    return None


def env_file_key(path: Path) -> str:
    """backend/.env의 ANTHROPIC_API_KEY 값(없으면 빈 글자). 값은 출력하지 않는다."""
    if not path.exists():
        return ""
    for line in path.read_text(encoding="utf-8").splitlines():
        name, sep, value = line.partition("=")
        if sep and name.strip() == "ANTHROPIC_API_KEY":
            return value.strip().strip('"').strip("'")
    return ""


def worst_cost(pages: int, model: str) -> Decimal:
    price = find_price(load_price_table(), "anthropic", model)
    if price is None:
        return Decimal("0")
    return compute_cost(price, 6_000 * pages + 1_000, OCR_MAX_OUTPUT)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("folder", type=Path)
    ap.add_argument("--models", nargs="+", default=MODELS)
    ap.add_argument("--out", type=Path, default=REPO / "docs" / "enrich-model-compare.md")
    ap.add_argument("--max-usd", type=Decimal, default=Decimal("2"))
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    files = sorted(p for p in args.folder.iterdir() if p.suffix.lower() in {*IMAGE_TYPES, ".pdf"})
    jobs = []
    for f in files:
        got = attachments_for(f)
        if got is None:
            print(f"건너뜀(크기·형식): {f.name}")
            continue
        jobs.append((f, *got))
    ceiling = sum(worst_cost(pages, m) for _, _, pages in jobs for m in args.models)
    print(f"파일 {len(jobs)}개 x 모델 {len(args.models)}개, 최대 비용 어림 ${ceiling:.2f}(출력 상한까지 다 쓴다고 볼 때)")
    if args.dry_run:
        return 0
    if ceiling > args.max_usd:
        print(f"최대 비용 어림이 --max-usd ${args.max_usd}를 넘어 멈춥니다. 파일을 줄이거나 상한을 올려 주세요")
        return 1
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip() or env_file_key(REPO / "backend" / ".env")
    if not key:
        print("ANTHROPIC_API_KEY가 환경변수에도 backend/.env에도 없습니다")
        return 2
    from app.integrations.llm.anthropic_client import AnthropicLlmClient

    lines = ["# 필기 인식 모델 비교", "", f"실행: {time.strftime('%Y-%m-%d %H:%M')}. 같은 지시문, effort low. 비용은 응답 토큰 x 단가표.", ""]
    totals: dict[str, list[Decimal | float]] = {m: [Decimal("0"), 0.0, 0] for m in args.models}
    for f, att, pages in jobs:
        lines += [f"## {f.name} ({pages}쪽)", ""]
        for m in args.models:
            client = AnthropicLlmClient(key, m, fallback=not m.startswith("claude-haiku"))
            started = time.perf_counter()
            try:
                image = att.kind == "image"
                r = client.complete(_ocr_prompt(1, pages, "", image=image), system=_OCR_SYSTEM,
                                    max_output_tokens=OCR_MAX_OUTPUT, json_schema=_ocr_schema(image), effort="low",
                                    attachments=[att])
            except LlmError as exc:
                lines += [f"### {m}", "", f"실패: {exc}", ""]
                continue
            secs = time.perf_counter() - started
            price = find_price(load_price_table(), "anthropic", r.model)
            cost = compute_cost(price, r.input_tokens, r.output_tokens) if price else Decimal("0")
            totals[m][0] += cost
            totals[m][1] += secs
            totals[m][2] += 1
            try:
                text = "\n".join(p.text for p in _parse_pages(r.text, with_figures=image))
            except Exception:  # noqa: BLE001
                text = r.text
            lines += [f"### {m}", "", f"입력 {r.input_tokens} · 출력 {r.output_tokens} 토큰, ${cost:.4f}, {secs:.1f}초", "",
                      "```", text.strip(), "```", ""]
            print(f"{f.name} {m}: ${cost:.4f} {secs:.1f}초")
    lines += ["## 합계", "", "| 모델 | 호출 | 비용 | 시간 |", "| --- | --- | --- | --- |"]
    for m, (c, s, n) in totals.items():
        lines.append(f"| {m} | {n} | ${c:.4f} | {s:.0f}초 |")
    args.out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"보고서: {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
