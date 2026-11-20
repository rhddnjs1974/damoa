"""AI 결과 항목을 Claude로 채점해 사람 채점과 맞춰 본다(11/20 6번 묶음, 결정 9: AI 채점 호출은 이번만 $5 예외).

팀원이 '검증' 화면에서 채점한 항목(ai_item_grades) 중 아직 Claude 채점이 없는 것을 산출물마다 묶어 Claude에 보내고,
돌아온 답을 같은 행의 judge_grade에 적는다. 그다음 도구별로 사람 채점과 같은 답의 비율(일치율)을 낸다.
Claude에 보내는 것: 도구 이름, 항목 키, 항목 글, 그 결과물에 넣은 자료의 발췌 글(사람이 채점 화면에서 본 발췌와 같음,
app/domain/services/verification.py)과 그 발췌가 자료 쪽인지 내 필기 쪽인지. 자료 이름(올린 파일 이름·eClass 과제 제목),
산출물 제목, 사용자 정보는 보내지 않는다. 자료 이름은 채점에 쓰지 않아 11/20 2차 검토 뒤 뺐다(개인정보 안내의
'항목의 글과 그 결과물에 넣은 자료의 발췌'와 맞춤).

비용
- 기본은 미리보기: 호출 수, 항목 수, 어림 비용과 최대 비용, 지금까지 쓴 비용만 보이고 호출하지 않는다.
- --yes일 때만 호출한다. 호출은 app/domain/services/ai_usage.call_llm을 거쳐 ai_usage_logs에 feature='judge.ai_quality',
  사람 칸 없음으로 남는다(M4 비용 화면의 기능별 표에 따로 보임).
- 상한: 이 기능으로 쓴 비용 누적(지난 실행 포함, ai_usage_logs 합)이 $5에 닿으면 멈춘다. 호출 전마다 '누적 + 이번 호출의
  최대 비용'이 $5를 넘으면 그 호출부터 하지 않는다. 비용을 모르는 실패 기록은 한 번 호출의 최대 비용으로 센다.
  최대 비용은 '보낼 글자 수 = 입력 토큰 수, 출력 상한까지 다 씀'으로 잡은 어림이다. 단가는 요청 모델이 아니라 단가표에서
  가장 비싼 단가(앱의 AI 도구 예약과 같은 ai_tools._worst_prices)로 잡는다. 클라이언트는 서버 쪽 대체(fallbacks)를 켜 두므로
  요청 모델이 거절하면 같은 호출 안에서 대체 모델이 다시 돌고, 시도마다 따로 과금된다. 그래서 한 호출의 최대 비용은
  시도 MAX_ATTEMPTS번분으로 센다.
- 이 비용은 서비스 한 달 AI 예산($20, 시연 몫 포함)과 따로 센다(ai_tools.quota_state가 judge.로 시작하는 기록을 뺌).
- 한 번에 하나만 돌린다(동시에 두 개를 돌리면 상한 확인이 겹칠 수 있다).

사용법 (저장소 루트에서)
  backend/.venv/Scripts/python.exe scripts/judge_ai_quality.py                 # 미리보기(backend/.env의 DATABASE_URL)
  backend/.venv/Scripts/python.exe scripts/judge_ai_quality.py --database-url URL
  backend/.venv/Scripts/python.exe scripts/judge_ai_quality.py --yes           # 실제 호출(ANTHROPIC_API_KEY 필요)
옵션: --limit N(이번에 보낼 호출 수 상한), --budget 3(상한을 $5보다 낮게만 바꿀 수 있음), --json(결과를 JSON으로)

출력에는 산출물 제목·항목 글·자료 글·API 키를 넣지 않는다(수와 비율만).
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
BACKEND_DIR = SCRIPTS_DIR.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import sqlalchemy as sa  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.domain.models import AiItemGrade, AiUsageLog, Artifact, ItemGrade  # noqa: E402
from app.domain.services.ai_quality import TOOL_KEYS, original_data  # noqa: E402
from app.domain.services.ai_tools import _worst_prices  # noqa: E402
from app.domain.services.ai_usage import call_llm  # noqa: E402
from app.domain.services.verification import best_excerpt, item_views, source_texts  # noqa: E402
from app.integrations.llm.base import LlmClient, LlmError  # noqa: E402
from app.integrations.llm.usage import load_price_table  # noqa: E402

FEATURE = "judge.ai_quality"
BUDGET_USD = Decimal("5")  # 결정 9: 이번만 $5. 이보다 높일 수 없다
DEFAULT_MODEL = "claude-opus-5-5"
MAX_PROMPT_CHARS = 24_000  # 한 호출에 보낼 글자 상한(정한 값). 넘으면 항목을 나눠 여러 호출로
MAX_OUTPUT = 4_000  # 한 호출의 출력 토큰 상한(정한 값)
OUTPUT_PER_ITEM = 60  # 어림 비용용: 항목 하나의 답에 드는 출력 토큰(어림)
# 한 호출 안에서 과금될 수 있는 시도 수(정한 값): 요청 모델 한 번 + 단가표의 대체 모델(claude-opus-5, claude-opus-4-8)
# 한 번씩. 서버가 실제로 몇 번까지 넘기는지는 재 보지 않았으므로 단가표의 대체 모델 수만큼 넉넉히 잡는다
MAX_ATTEMPTS = 3

SYSTEM = (
    "너는 대학 수업 자료로 만든 학습 결과물(단어장, 순서도, 마인드맵, 요약본, 문제, 강의안-필기 비교)의 항목을 채점한다. "
    "항목마다 함께 준 자료 발췌와 그 분야의 일반적인 지식에 비추어 내용이 맞는지 판단한다. "
    "correct: 내용이 맞고 자료와 어긋나지 않는다. partial: 일부만 맞거나 중요한 부분이 빠졌거나 모호하다. "
    "wrong: 틀렸거나 자료와 어긋난다. 발췌가 없어도 내용 자체로 판단한다. 받은 항목 키마다 하나씩 답한다."
)
SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "grades": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"key": {"type": "string"}, "grade": {"type": "string", "enum": [g.value for g in ItemGrade]}},
                "required": ["key", "grade"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["grades"],
    "additionalProperties": False,
}
TOOL_NAMES = {"vocab": "플래시 단어장", "flowchart": "순서도", "mindmap": "마인드맵", "summary": "단권화 요약본",
              "quiz": "빈칸·예상문제", "compare": "강의안-필기 교차분석"}


class JudgeError(Exception):
    """사용자에게 그대로 보여 줄 한국어 메시지(비밀값 없음)."""


@dataclass
class Job:
    """호출 한 번: 산출물 하나의 채점된 항목 일부."""

    artifact_id: uuid.UUID
    tool: str
    keys: list[str]
    prompt: str


@dataclass
class Plan:
    jobs: list[Job] = field(default_factory=list)
    items: int = 0
    skipped: int = 0  # 산출물이 지워졌거나 항목을 찾지 못해 건너뛴 채점


def _item_block(view: dict[str, Any], excerpts: list[dict[str, str]]) -> str:
    """항목 하나의 지시문 조각. 발췌는 글만 넣고 자료 이름(파일 이름·과제 제목)은 넣지 않는다."""
    lines = [f"[항목 {view['key']}]", view["text"]]
    for e in excerpts:
        side = "내 필기" if e.get("side") == "notes" else "자료"
        lines.append(f"({side} 발췌)\n{e['text']}")
    if not excerpts:
        lines.append("(자료 발췌 없음)")
    return "\n".join(lines)


def make_plan(session: Session) -> Plan:
    """아직 Claude 채점이 없는 사람 채점 항목을 산출물마다 묶어 호출로 나눈다."""
    plan = Plan()
    rows = session.scalars(sa.select(AiItemGrade).where(AiItemGrade.judge_grade.is_(None))
                           .order_by(AiItemGrade.created_at, AiItemGrade.id)).all()
    by_artifact: dict[uuid.UUID, list[AiItemGrade]] = {}
    for r in rows:
        if r.artifact_id is None:
            plan.skipped += 1
            continue
        by_artifact.setdefault(r.artifact_id, []).append(r)
    for artifact_id, grades in by_artifact.items():
        artifact = session.get(Artifact, artifact_id)
        content = artifact.content if artifact is not None and isinstance(artifact.content, dict) else {}
        tool = content.get("tool")
        if artifact is None or tool not in TOOL_KEYS:
            plan.skipped += len(grades)
            continue
        views = {v["key"]: v for v in item_views(tool, original_data(content))}
        lecture, _ = source_texts(session, artifact.user_id, content.get("sources"))
        notes, _ = source_texts(session, artifact.user_id, content.get("note_sources"))
        head = f"도구: {TOOL_NAMES.get(tool, tool)}\n아래 항목을 채점해 grades에 키마다 하나씩 답하라.\n\n"
        blocks: list[tuple[str, str]] = []
        for g in grades:
            view = views.get(g.item_key)
            if view is None:
                plan.skipped += 1
                continue
            excerpts = []
            for side, match in view["match"]:
                found = best_excerpt(notes if side == "notes" else lecture, match)
                if found:
                    excerpts.append({**found, "side": side})
            blocks.append((g.item_key, _item_block(view, excerpts)[: MAX_PROMPT_CHARS - len(head)]))
        chunk: list[tuple[str, str]] = []
        for block in blocks + [("", "")]:  # 끝 표시로 마지막 묶음을 내보낸다
            size = len(head) + sum(len(b) + 2 for _, b in chunk)
            if chunk and (not block[0] or size + len(block[1]) + 2 > MAX_PROMPT_CHARS):
                plan.jobs.append(Job(artifact_id, tool, [k for k, _ in chunk], head + "\n\n".join(b for _, b in chunk)))
                plan.items += len(chunk)
                chunk = []
            if block[0]:
                chunk.append(block)
    return plan


def _prices(model: str) -> tuple[Decimal, Decimal]:
    price = load_price_table().get(("anthropic", model))
    if price is None:
        raise JudgeError(f"모델 {model}의 단가를 모릅니다. app/integrations/llm/usage.py의 단가표에 있는 모델만 씁니다")
    return price.input_usd_per_mtok, price.output_usd_per_mtok


def worst_cost(prompt_chars: int) -> Decimal:
    """한 호출의 최대 비용(어림): 시도마다 글자 수만큼 입력 토큰, 출력은 상한까지, 단가표에서 가장 비싼 단가로.

    요청 모델이 거절하면 서버 쪽 대체로 다른 모델이 같은 호출 안에서 다시 돌고 시도마다 과금되므로 MAX_ATTEMPTS번분.
    """
    worst_in, worst_out = _worst_prices()
    one = (Decimal(prompt_chars) * worst_in + Decimal(MAX_OUTPUT) * worst_out) / Decimal(1_000_000)
    return one * MAX_ATTEMPTS


def likely_cost(job: Job, prices: tuple[Decimal, Decimal]) -> Decimal:
    """어림 비용: 글자 수만큼 입력 토큰, 출력은 항목마다 OUTPUT_PER_ITEM."""
    chars = len(job.prompt) + len(SYSTEM)
    return (Decimal(chars) * prices[0] + Decimal(OUTPUT_PER_ITEM * len(job.keys)) * prices[1]) / Decimal(1_000_000)


def spent(session: Session) -> Decimal:
    """이 기능으로 지금까지 쓴 비용(지난 실행 포함). 비용을 모르는 기록은 한 호출의 최대 비용으로 센다."""
    total = Decimal("0")
    for cost in session.scalars(sa.select(AiUsageLog.cost_usd).where(AiUsageLog.feature == FEATURE)):
        total += Decimal(cost) if cost is not None else worst_cost(MAX_PROMPT_CHARS + len(SYSTEM))
    return total


@dataclass
class RunResult:
    calls: int = 0
    failed: int = 0
    judged: int = 0
    stopped_by_budget: bool = False
    bad_answers: int = 0  # 형식이 맞지 않거나 키가 빠진 답


def run(session: Session, client: LlmClient, plan: Plan, *, budget: Decimal, limit: int | None = None,
        now: datetime | None = None) -> RunResult:
    _prices(client.model)  # 단가표에 없는 모델이면 부르기 전에 멈춘다(비용을 셀 수 없음)
    out = RunResult()
    for job in plan.jobs[: limit if limit is not None else None]:
        if spent(session) + worst_cost(len(job.prompt) + len(SYSTEM)) > budget:
            out.stopped_by_budget = True
            break
        out.calls += 1
        try:
            result = call_llm(session, client, feature=FEATURE, user_id=None, prompt=job.prompt, system=SYSTEM,
                              max_output_tokens=MAX_OUTPUT, json_schema=SCHEMA, effort="medium")
        except LlmError:
            out.failed += 1  # 기록은 call_llm이 남겼다
            continue
        try:
            answers = {str(a["key"]): ItemGrade(a["grade"]) for a in json.loads(result.text)["grades"]}
        except (ValueError, KeyError, TypeError):
            out.bad_answers += len(job.keys)
            continue
        stamp = now or datetime.now(UTC)
        rows = session.scalars(sa.select(AiItemGrade).where(AiItemGrade.artifact_id == job.artifact_id,
                                                            AiItemGrade.item_key.in_(job.keys))).all()
        for row in rows:
            grade = answers.get(row.item_key)
            if grade is None:
                out.bad_answers += 1
                continue
            row.judge_grade = grade
            row.judge_model = result.model
            row.judged_at = stamp
            out.judged += 1
        session.commit()
    return out


def agreement(session: Session) -> dict[str, Any]:
    """도구별 사람 채점과 Claude 채점이 같은 비율, 그리고 (사람, Claude) 짝의 수."""
    tools: dict[str, dict[str, Any]] = {}
    pairs: dict[str, int] = {}
    for tool, grade, judge in session.execute(
        sa.select(AiItemGrade.tool, AiItemGrade.grade, AiItemGrade.judge_grade).where(AiItemGrade.judge_grade.is_not(None))
    ).all():
        for name in (tool, "total"):
            row = tools.setdefault(name, {"judged": 0, "agree": 0})
            row["judged"] += 1
            row["agree"] += int(grade == judge)
        pairs[f"{grade}/{judge}"] = pairs.get(f"{grade}/{judge}", 0) + 1
    for row in tools.values():
        row["agreement"] = round(row["agree"] / row["judged"], 3) if row["judged"] else None
    return {"tools": tools, "pairs": pairs}


def _money(value: Decimal) -> str:
    return f"${value:.4f}"


def report(session: Session, plan: Plan, prices: tuple[Decimal, Decimal], budget: Decimal) -> dict[str, Any]:
    used = spent(session)
    return {
        "calls": len(plan.jobs),
        "items": plan.items,
        "skipped": plan.skipped,
        "likely_usd": float(sum((likely_cost(j, prices) for j in plan.jobs), Decimal("0"))),
        "worst_usd": float(sum((worst_cost(len(j.prompt) + len(SYSTEM)) for j in plan.jobs), Decimal("0"))),
        "spent_usd": float(used),
        "budget_usd": float(budget),
        "left_usd": float(max(Decimal("0"), budget - used)),
    }


def _print_report(r: dict[str, Any]) -> None:
    print(f"채점할 항목 {r['items']}개, 호출 {r['calls']}번(건너뛴 채점 {r['skipped']}개: 산출물이 지워졌거나 항목이 없음)")
    print(f"어림 비용 {_money(Decimal(str(r['likely_usd'])))}, 최대 {_money(Decimal(str(r['worst_usd'])))}"
          f" (어림: 글자 수를 입력 토큰으로, 출력은 항목마다 {OUTPUT_PER_ITEM}토큰. 최대: 가장 비싼 단가로"
          f" 대체 모델 시도까지 {MAX_ATTEMPTS}번분)")
    print(f"지금까지 쓴 비용 {_money(Decimal(str(r['spent_usd'])))}, 상한 {_money(Decimal(str(r['budget_usd'])))}, "
          f"남은 {_money(Decimal(str(r['left_usd'])))}")


def _print_agreement(a: dict[str, Any]) -> None:
    if not a["tools"]:
        print("Claude 채점이 아직 없어 일치율이 없습니다")
        return
    print("도구                     Claude 채점  같은 답  일치율")
    for name, row in sorted(a["tools"].items(), key=lambda x: (x[0] == "total", x[0])):
        label = "합계" if name == "total" else TOOL_NAMES.get(name, name)
        rate = "-" if row["agreement"] is None else f"{row['agreement'] * 100:.1f}%"
        print(f"{label:<22} {row['judged']:>10} {row['agree']:>8} {rate:>7}")
    print("(사람/Claude) 짝: " + ", ".join(f"{k} {v}" for k, v in sorted(a["pairs"].items())))


def main(argv: Iterable[str] | None = None, *, client: LlmClient | None = None) -> int:
    parser = argparse.ArgumentParser(description="AI 결과 항목을 Claude로 채점해 사람 채점과 맞춰 본다(이번만 $5)")
    parser.add_argument("--database-url", help="대상 DB. 없으면 DATABASE_URL 환경변수, 그다음 backend/.env")
    parser.add_argument("--yes", action="store_true", help="실제로 Claude를 부른다(없으면 미리보기만)")
    parser.add_argument("--limit", type=int, help="이번에 보낼 호출 수 상한")
    parser.add_argument("--budget", type=Decimal, default=BUDGET_USD, help="누적 비용 상한(USD, $5 이하)")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(list(argv) if argv is not None else None)
    if args.budget > BUDGET_USD or args.budget <= 0:
        print(f"--budget은 0보다 크고 {BUDGET_USD} 이하여야 합니다(결정 9: 이번만 $5)", file=sys.stderr)
        return 2

    from app.config import Settings, settings
    from app.db import make_engine

    url = Settings(DATABASE_URL=args.database_url).DATABASE_URL if args.database_url else settings.DATABASE_URL
    model = settings.LLM_MODEL or DEFAULT_MODEL
    engine = make_engine(url, hide_parameters=True)  # 오류 문구에 SQL 인자가 찍히지 않게
    try:
        with Session(bind=engine, autoflush=False, expire_on_commit=False) as session:
            if args.yes and client is None:
                if not settings.ANTHROPIC_API_KEY:
                    raise JudgeError("ANTHROPIC_API_KEY가 없습니다. 배포 설정과 같은 키를 환경변수로 넣고 다시 돌리세요")
                from app.integrations.llm.anthropic_client import AnthropicLlmClient

                client = AnthropicLlmClient(settings.ANTHROPIC_API_KEY, model)
            prices = _prices(client.model if client is not None else model)
            plan = make_plan(session)
            before = report(session, plan, prices, args.budget)
            result = run(session, client, plan, budget=args.budget, limit=args.limit) if args.yes and client else None
            after = report(session, make_plan(session), prices, args.budget) if result else None
            agree = agreement(session)
    except JudgeError as exc:
        print(f"멈춤: {exc}", file=sys.stderr)
        return 1
    except sa.exc.SQLAlchemyError as exc:
        print(f"멈춤: DB 오류({type(exc).__name__})", file=sys.stderr)
        return 1
    finally:
        engine.dispose()

    if args.json:
        print(json.dumps({"preview": before, "run": result.__dict__ if result else None, "after": after,
                          "agreement": agree}, ensure_ascii=False, indent=2))
        return 0
    print("미리보기(호출하지 않음, --yes를 붙이면 호출)" if result is None else "호출 전")
    _print_report(before)
    if result is not None:
        print("")
        print(f"호출 {result.calls}번(실패 {result.failed}번), Claude 채점을 적은 항목 {result.judged}개, "
              f"형식이 맞지 않은 답 {result.bad_answers}개")
        if result.stopped_by_budget:
            print("누적 비용이 상한에 닿아 멈췄습니다(다음 호출의 최대 비용을 더하면 상한을 넘음)")
        if after is not None:
            print("호출 뒤")
            _print_report(after)
    print("")
    _print_agreement(agree)
    return 0


if __name__ == "__main__":
    sys.exit(main())
