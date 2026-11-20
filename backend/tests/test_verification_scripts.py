"""사람 검증 스크립트(11/20 6번 묶음). 가짜 LLM만 쓰고 실제 Claude를 부르지 않는다. 합성 데이터만.

- scripts/eval_similar.py --from-db: DB의 정답 쌍으로 기준별 정밀도·재현율(표본 그대로와 층별로 늘린 어림)
- scripts/judge_ai_quality.py: 기본은 미리보기(호출 없음), --yes일 때만 호출, 누적 비용 상한 $5, 비용 기록, 일치율
- Claude 채점 비용은 서비스 한 달 AI 예산 계산(quota_state)에서 뺀다
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.db import Base, make_engine
from app.domain.models import (
    AiItemGrade,
    AiUsageLog,
    Artifact,
    ArtifactKind,
    Course,
    File,
    FileOrigin,
    FileText,
    ItemGrade,
    PairLabel,
    SimilarLabel,
    User,
)
from app.domain.services.ai_quality import ground
from app.domain.services.ai_tools import quota_state
from app.domain.services.ai_tools import _worst_prices
from app.integrations.llm.base import LlmAttempt
from app.integrations.llm.fake import FakeLlmClient
from tests.test_similar import edited, prose

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import eval_similar  # noqa: E402
import judge_ai_quality as judge  # noqa: E402


def _file(session: Session, user: User, name: str, course: Course, text: str) -> File:
    f = File(user_id=user.id, origin=FileOrigin.USER_UPLOAD, filename=name, size_bytes=len(text.encode()), course_id=course.id)
    session.add(f)
    session.flush()
    session.add(FileText(file_id=f.id, method="text", text=text, char_count=len(text)))
    session.flush()
    return f


def _label(session: Session, user: User, a: File, b: File, label: PairLabel, *, system: bool, pools: tuple[int, int]) -> None:
    x, y = sorted((a.id, b.id), key=str)
    session.add(SimilarLabel(user_id=user.id, file_a_id=x, file_b_id=y, label=label, system=system,
                             same_course=True, system_pool=pools[0], other_pool=pools[1]))
    session.flush()


# --- eval_similar --from-db -------------------------------------------------------------


def test_eval_from_db_counts_labeled_pairs_and_weights_strata(session: Session, user: User) -> None:
    c = Course(user_id=user.id, name="과목")
    session.add(c)
    session.flush()
    base = prose(301)
    draft = _file(session, user, "보고서 초안.txt", c, base)
    final = _file(session, user, "보고서 최종.txt", c, edited(base, every=6, seed=1))  # 판만 다름(앱이 찾는 쌍)
    other = _file(session, user, "다른 글.txt", c, prose(302))
    hidden = _file(session, user, "같은 글 다른 이름.txt", c, edited(prose(303), every=2, seed=2))
    hidden2 = _file(session, user, "전혀 다른 제목.txt", c, edited(prose(303), every=3, seed=3))  # 겹침이 낮아 앱이 놓치는 판
    # 시스템 쌍 표본 1개(모집단 1), 다른 쌍 표본 2개(모집단 10)
    _label(session, user, draft, final, PairLabel.VERSION, system=True, pools=(1, 10))
    _label(session, user, draft, other, PairLabel.DIFFERENT, system=False, pools=(1, 10))
    _label(session, user, hidden, hidden2, PairLabel.SAME, system=False, pools=(1, 10))
    session.commit()

    report = eval_similar.evaluate_db(session, [0.0, 0.45, 0.99])
    assert report.labels == 3 and report.pairs == 3 and report.positives == 2 and report.skipped == 0
    at_app = next(r for r in report.rows if r.threshold == 0.45)
    # 겹침 0.68인 판은 올리고, 0.24인 판(이름도 다름)은 놓친다
    assert (at_app.tp, at_app.fp, at_app.fn) == (1, 0, 1) and at_app.precision == 1.0 and at_app.recall == 0.5
    # 놓친 쌍은 다른 쌍 표본 쪽이라 모집단 10 / 표시 2 = 5배, 시스템 쌍은 1 / 1 = 1배로 센다
    assert at_app.est_recall == round(1 / (1 + 5), 3) and at_app.est_precision == 1.0
    everything = next(r for r in report.rows if r.threshold == 0.0)  # 겹침 0 이상이면 모두 올림
    # 맞게 올림: 1×1 + 1×5 = 6, 잘못 올림: 1×5 = 5
    assert (everything.tp, everything.fp, everything.fn) == (2, 1, 0) and everything.est_precision == round(6 / 11, 3)

    text = eval_similar.render_db(report, show_names=False, names_at=0.45)
    assert "어림 재현율" in text and "보고서" not in text
    assert "보고서 초안.txt" in eval_similar.render_db(report, show_names=True, names_at=0.0)


def test_eval_from_db_skips_labels_whose_files_were_deleted(session: Session, user: User) -> None:
    c = Course(user_id=user.id, name="과목")
    session.add(c)
    session.flush()
    a = _file(session, user, "가.txt", c, prose(311))
    b = _file(session, user, "나.txt", c, prose(312))
    _label(session, user, a, b, PairLabel.DIFFERENT, system=False, pools=(0, 1))
    session.commit()
    session.delete(session.get(File, b.id))
    session.commit()
    report = eval_similar.evaluate_db(session, [0.45])
    assert report.labels == 1 and report.pairs == 0 and report.skipped == 1
    assert "건너뛰었습니다" in eval_similar.render_db(report, False, 0.45)


def test_eval_main_needs_folder_or_from_db(capsys: pytest.CaptureFixture[str]) -> None:
    assert eval_similar.main([]) == 2
    assert "--from-db" in capsys.readouterr().err


# --- judge_ai_quality ---------------------------------------------------------------------

LECTURE = "스택은 나중에 넣은 것을 먼저 꺼내는 자료구조이다.\n큐는 먼저 넣은 것을 먼저 꺼낸다."
VOCAB = {"cards": [
    {"term": "스택", "definition": "나중에 넣은 것을 먼저 꺼내는 자료구조", "example": ""},
    {"term": "큐", "definition": "나중에 넣은 것을 먼저 꺼내는 자료구조", "example": ""},
]}


def _graded(session: Session, user: User) -> Artifact:
    c = Course(user_id=user.id, name="자료구조")
    session.add(c)
    session.flush()
    src = _file(session, user, "강의안.txt", c, LECTURE)
    art = Artifact(user_id=user.id, kind=ArtifactKind.VOCAB, course_id=c.id, title="단어장",
                   content={"tool": "vocab", "data": VOCAB, "sources": [{"key": f"file:{src.id}", "title": "강의안.txt"}],
                            "grounding": ground("vocab", VOCAB, LECTURE)})
    session.add(art)
    session.flush()
    session.add_all([
        AiItemGrade(user_id=user.id, artifact_id=art.id, tool="vocab", item_key="cards.0", grade=ItemGrade.CORRECT),
        AiItemGrade(user_id=user.id, artifact_id=art.id, tool="vocab", item_key="cards.1", grade=ItemGrade.WRONG),
    ])
    session.commit()
    return art


def _fake(grades: dict[str, str]) -> FakeLlmClient:
    reply = json.dumps({"grades": [{"key": k, "grade": g} for k, g in grades.items()]})
    return FakeLlmClient(provider="anthropic", model="claude-opus-5-5", reply=reply, input_tokens=1000, output_tokens=100)


def test_plan_sends_item_text_and_excerpt_once_per_artifact(session: Session, user: User) -> None:
    _graded(session, user)
    plan = judge.make_plan(session)
    assert len(plan.jobs) == 1 and plan.items == 2 and plan.skipped == 0
    prompt = plan.jobs[0].prompt
    assert "[항목 cards.0]" in prompt and "[항목 cards.1]" in prompt and "스택은 나중에 넣은" in prompt
    # 자료 이름(파일 이름·과제 제목)과 산출물 제목은 보내지 않는다(11/20 2차 검토, 개인정보 안내와 맞춤)
    assert "강의안" not in prompt and "단어장" not in prompt.split("\n", 1)[1] and "(자료 발췌)" in prompt


def test_run_writes_judge_grades_logs_cost_and_reports_agreement(session: Session, user: User) -> None:
    _graded(session, user)
    fake = _fake({"cards.0": "correct", "cards.1": "partial"})
    result = judge.run(session, fake, judge.make_plan(session), budget=judge.BUDGET_USD,
                       now=datetime(2026, 11, 20, tzinfo=UTC))
    assert (result.calls, result.judged, result.failed, result.stopped_by_budget) == (1, 2, 0, False)
    assert fake.calls[0]["system"] == judge.SYSTEM and fake.calls[0]["json_schema"] == judge.SCHEMA
    rows = {r.item_key: r for r in session.scalars(sa.select(AiItemGrade))}
    assert rows["cards.0"].judge_grade == ItemGrade.CORRECT and rows["cards.1"].judge_grade == ItemGrade.PARTIAL
    assert rows["cards.0"].judge_model == "claude-opus-5-5"
    log = session.scalars(sa.select(AiUsageLog)).one()
    assert log.feature == judge.FEATURE and log.user_id is None and log.cost_usd == Decimal("0.006000")  # 1000×$4 + 100×$20
    a = judge.agreement(session)
    assert a["tools"]["vocab"] == {"judged": 2, "agree": 1, "agreement": 0.5}
    assert a["pairs"] == {"correct/correct": 1, "wrong/partial": 1}
    assert judge.make_plan(session).jobs == []  # 이미 채점한 항목은 다시 보내지 않는다


def test_run_stops_before_the_budget_is_crossed(session: Session, user: User) -> None:
    _graded(session, user)
    session.add(AiUsageLog(user_id=None, feature=judge.FEATURE, provider="anthropic", model="claude-opus-5-5",
                           input_tokens=0, output_tokens=0, cost_usd=Decimal("4.95"), success=True))
    session.commit()
    fake = _fake({"cards.0": "correct", "cards.1": "wrong"})
    result = judge.run(session, fake, judge.make_plan(session), budget=judge.BUDGET_USD)
    assert result.stopped_by_budget and result.calls == 0 and fake.calls == []
    # 비용을 모르는 실패 기록은 한 호출의 최대 비용으로 센다
    session.add(AiUsageLog(user_id=None, feature=judge.FEATURE, provider="anthropic", model="claude-opus-5-5",
                           input_tokens=0, output_tokens=0, cost_usd=None, success=False, error="ReadTimeout"))
    session.commit()
    assert judge.spent(session) == Decimal("4.95") + judge.worst_cost(judge.MAX_PROMPT_CHARS + len(judge.SYSTEM))


def test_worst_cost_uses_the_most_expensive_price_for_every_fallback_attempt() -> None:
    # 요청 모델(claude-opus-5-5, $4/$20) 단가가 아니라 단가표에서 가장 비싼 단가로, 대체 시도까지 MAX_ATTEMPTS번분
    worst_in, worst_out = _worst_prices()
    assert (worst_in, worst_out) == (Decimal("5"), Decimal("25"))  # 대체 모델 claude-opus-5·claude-opus-4-8
    one = (Decimal(1000) * worst_in + Decimal(judge.MAX_OUTPUT) * worst_out) / Decimal(1_000_000)
    assert judge.MAX_ATTEMPTS >= 2
    assert judge.worst_cost(1000) == one * judge.MAX_ATTEMPTS


def test_budget_holds_even_when_the_refused_call_falls_back_to_a_dearer_model(session: Session, user: User) -> None:
    # 검토 29: 요청 모델이 거절하고 서버 쪽 대체로 더 비싼 모델이 다시 돌아 두 시도가 다 과금되는 경우
    _graded(session, user)
    plan = judge.make_plan(session)
    chars = len(plan.jobs[0].prompt) + len(judge.SYSTEM)
    budget = judge.BUDGET_USD
    # 사전 확인을 겨우 통과하는 누적: 누적 + 최대 비용 == 상한
    prior = budget - judge.worst_cost(chars)
    session.add(AiUsageLog(user_id=None, feature=judge.FEATURE, provider="anthropic", model="claude-opus-5-5",
                           input_tokens=0, output_tokens=0, cost_usd=prior, success=True))
    session.commit()
    fake = _fake({"cards.0": "correct", "cards.1": "wrong"})
    # 거절된 요청 모델 시도(출력 상한까지) + 대체 모델 시도(출력 상한까지), 입력은 둘 다 글자 수만큼
    fake.attempts = (LlmAttempt(model="claude-opus-5-5", input_tokens=chars, output_tokens=judge.MAX_OUTPUT),
                     LlmAttempt(model="claude-opus-5", input_tokens=chars, output_tokens=judge.MAX_OUTPUT))
    result = judge.run(session, fake, plan, budget=budget)
    assert result.calls == 1 and len(fake.calls) == 1
    assert judge.spent(session) <= budget  # 대체로 두 번 과금되어도 상한을 넘지 않는다

    # 요청 모델 단가로 시도 한 번만 셌던 예전 어림은 이 호출의 실제 비용보다 작았다
    old_in, old_out = judge._prices("claude-opus-5-5")
    old_worst = (Decimal(chars) * old_in + Decimal(judge.MAX_OUTPUT) * old_out) / Decimal(1_000_000)
    charged = judge.spent(session) - prior
    assert charged > old_worst


def test_budget_check_stops_where_the_old_single_attempt_estimate_would_have_called(session: Session, user: User) -> None:
    _graded(session, user)
    plan = judge.make_plan(session)
    chars = len(plan.jobs[0].prompt) + len(judge.SYSTEM)
    old_in, old_out = judge._prices("claude-opus-5-5")
    old_worst = (Decimal(chars) * old_in + Decimal(judge.MAX_OUTPUT) * old_out) / Decimal(1_000_000)
    # 예전 어림(요청 모델 단가, 시도 한 번)으로는 통과했을 누적
    session.add(AiUsageLog(user_id=None, feature=judge.FEATURE, provider="anthropic", model="claude-opus-5-5",
                           input_tokens=0, output_tokens=0, cost_usd=judge.BUDGET_USD - old_worst, success=True))
    session.commit()
    fake = _fake({"cards.0": "correct", "cards.1": "wrong"})
    result = judge.run(session, fake, plan, budget=judge.BUDGET_USD)
    assert result.stopped_by_budget and result.calls == 0 and fake.calls == []


def test_judge_cost_is_outside_the_monthly_service_budget(session: Session, user: User) -> None:
    session.add(AiUsageLog(user_id=None, feature=judge.FEATURE, provider="anthropic", model="claude-opus-5-5",
                           input_tokens=0, output_tokens=0, cost_usd=Decimal("4.00"), success=True))
    session.add(AiUsageLog(user_id=user.id, feature="tool.vocab", provider="anthropic", model="claude-opus-5-5",
                           input_tokens=0, output_tokens=0, cost_usd=Decimal("1.00"), success=True))
    session.commit()
    q = quota_state(session, user, daily_limit=20, monthly_budget_usd=20.0)
    assert q.spent_month_usd == 1.0


def test_main_previews_without_calling_unless_yes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    url = f"sqlite:///{(tmp_path / 'judge.db').as_posix()}"
    engine = make_engine(url)
    Base.metadata.create_all(engine)
    with Session(bind=engine, expire_on_commit=False) as s:
        u = User(display_name="팀원", email="team@example.com")
        s.add(u)
        s.commit()
        _graded(s, u)
    engine.dispose()

    fake = _fake({"cards.0": "correct", "cards.1": "wrong"})
    assert judge.main(["--database-url", url], client=fake) == 0
    out = capsys.readouterr().out
    assert fake.calls == [] and "미리보기" in out and "채점할 항목 2개, 호출 1번" in out and "어림 비용" in out
    assert "스택" not in out and "단어장" not in out  # 항목 글·제목은 출력하지 않는다

    assert judge.main(["--database-url", url, "--yes"], client=fake) == 0
    out = capsys.readouterr().out
    assert len(fake.calls) == 1 and "Claude 채점을 적은 항목 2개" in out and "100.0%" in out

    assert judge.main(["--database-url", url, "--budget", "6"], client=fake) == 2
