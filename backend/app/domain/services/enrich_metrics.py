"""파일 처리 단계 지표(11/28, docs/enrich.md '지표'). 관리자 지표 화면용. 범위 안 사용자의 합계만, 사람별 목록·파일 이름 없음.

- 처리한 파일 수: 필기 인식(상태별), 녹음 전사본
- 출제 암시 카드: 만든 수(규칙만 / AI 판단), 사용자가 누른 '맞아요·아니에요'와 맞아요 비율(누른 카드 기준)
- 처리 AI 비용: 기능별(enrich.*) 호출 수와 비용 합(단가를 모르는 호출은 비용 없이 따로 셈)
기간은 다른 지표와 같은 period_bounds(파일 처리 시각, 카드 만든 시각, 호출 시각 기준).
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.domain.models import AiUsageLog, File, FileText, LectureHighlight
from app.domain.services.metric_scope import in_scope

__all__ = ["enrich_quality"]


def enrich_quality(session: Session, *, since: datetime, until: datetime, scope: str | None) -> dict[str, Any]:
    files = session.execute(
        sa.select(FileText.enrich_kind, FileText.enrich_status, sa.func.count())
        .join(File, File.id == FileText.file_id)
        .where(FileText.enrich_kind.is_not(None), in_scope(File.user_id, scope),
               sa.or_(FileText.enriched_at.is_(None), sa.and_(FileText.enriched_at >= since, FileText.enriched_at < until)))
        .group_by(FileText.enrich_kind, FileText.enrich_status)
    ).all()
    handwriting: dict[str, int] = {}
    transcripts = 0
    for kind, status, n in files:
        if kind == "handwriting":
            handwriting[status or "none"] = handwriting.get(status or "none", 0) + int(n)
        elif kind == "transcript":
            transcripts += int(n)

    cards = session.execute(
        sa.select(LectureHighlight.method, LectureHighlight.verdict, sa.func.count())
        .where(in_scope(LectureHighlight.user_id, scope), LectureHighlight.created_at >= since,
               LectureHighlight.created_at < until)
        .group_by(LectureHighlight.method, LectureHighlight.verdict)
    ).all()
    by_method: dict[str, dict[str, int]] = {}
    for method, verdict, n in cards:
        row = by_method.setdefault(method, {"cards": 0, "agree": 0, "disagree": 0})
        row["cards"] += int(n)
        if verdict in ("agree", "disagree"):
            row[verdict] += int(n)
    for row in by_method.values():
        voted = row["agree"] + row["disagree"]
        row["agree_rate"] = round(row["agree"] / voted, 3) if voted else None  # type: ignore[assignment]

    calls = session.execute(
        sa.select(AiUsageLog.feature, sa.func.count(), sa.func.sum(AiUsageLog.cost_usd),
                  sa.func.sum(sa.case((AiUsageLog.cost_usd.is_(None), 1), else_=0)))
        .where(AiUsageLog.feature.like("enrich.%"), AiUsageLog.error.is_distinct_from("reserved"),
               in_scope(AiUsageLog.user_id, scope), AiUsageLog.created_at >= since, AiUsageLog.created_at < until)
        .group_by(AiUsageLog.feature)
    ).all()
    cost = [
        {"feature": f, "calls": int(n), "cost_usd": float(c or Decimal("0")), "unknown_cost_calls": int(u or 0)}
        for f, n, c, u in sorted(calls)
    ]
    return {"handwriting": handwriting, "transcripts": transcripts, "highlights": by_method, "ai": cost}
