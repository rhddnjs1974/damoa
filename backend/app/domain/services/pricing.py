"""요금 안내 시안과 가격 제시 반응(11/20 6번 묶음, 후보 21). 결제는 없다. 자체 구현.

인수인계 7절 '가격을 제시했을 때의 반응이나 유료 전환 의향'과 설문 Q21(이용 방식)·Q22(월 지불 가능 금액)를 함께 보려고,
요금안 시안을 보여 주고 '이 가격이면 쓰겠다/안 쓰겠다'를 event_logs에 남긴다.

- 요금안: 설정 PRICE_PLANS(JSON 목록)이 있으면 그것, 없거나 형식이 틀리면 DEFAULT_PLANS. 이름·월 가격(원)·포함 기능.
  가격 숫자는 근거가 없는 시안이다(설문 Q21·Q22 결과로 바꾼다). 가격을 바꿀 때는 key도 새로 붙여 옛 응답과 섞이지 않게 한다.
- 기록: price.shown(안내를 봄), price.response(답함). props에는 plan·answer·where만 넣는다.
  price.shown은 같은 사람·같은 자리(where)에서 한국 날짜 하루 한 번만 남긴다(화면을 다시 그릴 때마다 쌓이지 않게).
- 집계(관리자 화면): 기간 안에 안내를 본 사람 수, 응답한 사람 수, 쓰겠다 비율, 요금안별 분포. 같은 사람이 여러 번
  눌러도 그 기간의 마지막 응답 하나만 센다. 탈퇴해 사람 번호가 빈 기록은 사람을 가를 수 없어 빼고 센다.
- 범위: pilot(기본, 지금 users.cohort가 pilot인 사람) 또는 all(team·pilot). 시연(demo)·시험(test) 계정은 어느 범위에서도
  뺀다(metric_scope와 같은 규칙). event_logs에는 구분 사본이 없어 탈퇴해 사람 번호가 빈 기록은 범위에서 빠진다.
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.config import settings
from app.domain.models import EventLog, User, utcnow
from app.domain.services.metric_scope import SCOPES, in_scope
from app.domain.services.metrics import log_event
from app.domain.services.reuse import kst_day_start

logger = logging.getLogger(__name__)

__all__ = [
    "ANSWERS",
    "DEFAULT_PLANS",
    "PRICE_RESPONSE",
    "PRICE_SHOWN",
    "PRICING_SCOPES",
    "WHERES",
    "PricePlan",
    "PriceLimitError",
    "last_response",
    "price_plans",
    "pricing_summary",
    "record_response",
    "record_shown",
]

PRICE_SHOWN = "price.shown"
PRICE_RESPONSE = "price.response"
WHERES = ("ai_limit", "settings")  # AI 도구 하루 상한 안내 아래, 설정 화면 카드
ANSWERS = ("yes", "no")
PRICING_SCOPES = SCOPES
RESPONSE_DAILY_LIMIT = 30  # 사용자당 하루 응답 기록 수 상한(정한 값, 기록이 끝없이 쌓이지 않게)

_KEY = re.compile(r"^[a-z0-9_-]{1,32}$")


@dataclass(frozen=True)
class PricePlan:
    key: str
    name: str
    monthly_krw: int
    features: tuple[str, ...]


# 시안 3개(정한 값, 시안). 가격 숫자는 근거가 없다. 설문 Q21·Q22 결과로 바꾼다
DEFAULT_PLANS: tuple[PricePlan, ...] = (
    PricePlan("lite", "가벼운", 2900, ("eClass 과목·과제 모아 보기", "파일 정리·검색", "AI 학습 도구 지금 하루 상한 그대로")),
    PricePlan("basic", "기본", 4900, ("가벼운 요금안의 모든 기능", "AI 학습 도구 하루 상한 늘림", "저장 공간 늘림")),
    PricePlan("plus", "넉넉한", 9900, ("기본 요금안의 모든 기능", "AI 학습 도구 하루 상한 더 늘림", "저장 공간 더 늘림")),
)


class PriceLimitError(Exception):
    """오늘 남길 수 있는 응답 수를 다 썼다."""


def _parse(raw: str) -> tuple[PricePlan, ...]:
    data = json.loads(raw)
    if not isinstance(data, list) or not 1 <= len(data) <= 6:
        raise ValueError("요금안은 1~6개 목록이어야 합니다")
    plans: list[PricePlan] = []
    for item in data:
        if not isinstance(item, dict):
            raise ValueError("요금안 항목은 객체여야 합니다")
        key, name, price, features = item.get("key"), item.get("name"), item.get("monthly_krw"), item.get("features", [])
        if not isinstance(key, str) or not _KEY.match(key):
            raise ValueError("key는 소문자·숫자·_·- 32자까지")
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 30:
            raise ValueError("name은 1~30자")
        if isinstance(price, bool) or not isinstance(price, int) or not 0 <= price <= 1_000_000:
            raise ValueError("monthly_krw는 0~1,000,000 정수")
        if not isinstance(features, list) or len(features) > 8 or not all(isinstance(f, str) and len(f) <= 80 for f in features):
            raise ValueError("features는 80자 이하 문자열 8개까지")
        plans.append(PricePlan(key, name.strip(), price, tuple(f.strip() for f in features if f.strip())))
    if len({p.key for p in plans}) != len(plans):
        raise ValueError("key가 겹칩니다")
    return tuple(plans)


def price_plans() -> tuple[PricePlan, ...]:
    """지금 보여 줄 요금안. 설정이 틀렸으면 로그에 이유만 남기고 기본 시안을 쓴다."""
    raw = settings.PRICE_PLANS.strip()
    if not raw:
        return DEFAULT_PLANS
    try:
        return _parse(raw)
    except (ValueError, json.JSONDecodeError) as exc:
        logger.warning("PRICE_PLANS 설정을 읽지 못해 기본 시안을 씁니다: %s", type(exc).__name__)
        return DEFAULT_PLANS


def _user_events_since(session: Session, user_id: uuid.UUID, name: str, since: datetime) -> list[EventLog]:
    return list(session.scalars(
        sa.select(EventLog).where(EventLog.user_id == user_id, EventLog.name == name, EventLog.created_at >= since)
    ))


def record_shown(session: Session, user: User, where: str, now: datetime | None = None) -> bool:
    """안내를 봤다. 같은 자리에서 오늘 이미 남겼으면 남기지 않고 False."""
    if where not in WHERES:
        raise ValueError("where 값이 올바르지 않습니다")
    moment = now or utcnow()
    today = _user_events_since(session, user.id, PRICE_SHOWN, kst_day_start(moment))
    if any((e.props or {}).get("where") == where for e in today):
        return False
    event = log_event(session, PRICE_SHOWN, user_id=user.id, props={"where": where})
    event.created_at = moment
    session.flush()
    return True


def record_response(
    session: Session, user: User, *, plan: str | None, answer: str, where: str, now: datetime | None = None
) -> EventLog:
    """'이 가격이면 쓰겠다(yes)/안 쓰겠다(no)'. 쓰겠다는 요금안을 꼭 고른다. 안 쓰겠다는 요금안 없이도 된다."""
    if where not in WHERES:
        raise ValueError("where 값이 올바르지 않습니다")
    if answer not in ANSWERS:
        raise ValueError("answer는 yes 또는 no입니다")
    keys = {p.key for p in price_plans()}
    if plan is not None and plan not in keys:
        raise ValueError("없는 요금안입니다")
    if answer == "yes" and plan is None:
        raise ValueError("쓰겠다고 답하려면 요금안을 골라 주세요")
    moment = now or utcnow()
    if len(_user_events_since(session, user.id, PRICE_RESPONSE, kst_day_start(moment))) >= RESPONSE_DAILY_LIMIT:
        raise PriceLimitError("오늘은 더 답할 수 없습니다. 마지막으로 남긴 답이 집계에 들어갑니다")
    event = log_event(session, PRICE_RESPONSE, user_id=user.id, props={"plan": plan, "answer": answer, "where": where})
    event.created_at = moment
    session.flush()
    return event


def last_response(session: Session, user: User) -> dict[str, Any] | None:
    """이 사람이 마지막으로 남긴 답(화면에 '지난번 답'으로 보인다)."""
    event = session.scalars(
        sa.select(EventLog).where(EventLog.user_id == user.id, EventLog.name == PRICE_RESPONSE)
        .order_by(EventLog.created_at.desc()).limit(1)
    ).first()
    if event is None:
        return None
    props = event.props or {}
    return {"plan": props.get("plan"), "answer": props.get("answer"), "at": event.created_at}


def _scoped_events(session: Session, name: str, scope: str, start: datetime, end: datetime) -> list[EventLog]:
    if scope not in PRICING_SCOPES:
        raise ValueError(f"범위는 {', '.join(PRICING_SCOPES)} 중 하나입니다")
    # 사람 번호가 빈(탈퇴) 기록은 IN 조건에서 빠진다
    query = sa.select(EventLog).where(
        EventLog.name == name, EventLog.created_at >= start, EventLog.created_at < end, in_scope(EventLog.user_id, scope)
    )
    return list(session.scalars(query.order_by(EventLog.created_at, EventLog.id)))


def pricing_summary(session: Session, *, scope: str, start: datetime, end: datetime) -> dict[str, Any]:
    """관리자 화면용. 수만 낸다(사람별 목록 없음). 응답은 사람당 기간 안 마지막 하나."""
    shown = _scoped_events(session, PRICE_SHOWN, scope, start, end)
    shown_users = {e.user_id for e in shown}
    shown_by_where = {w: len({e.user_id for e in shown if (e.props or {}).get("where") == w}) for w in WHERES}

    last: dict[uuid.UUID, dict[str, Any]] = {}
    for e in _scoped_events(session, PRICE_RESPONSE, scope, start, end):
        if e.user_id is not None:
            last[e.user_id] = dict(e.props or {})  # 시각 순이라 뒤에 온 것이 덮는다
    answers = list(last.values())
    yes = sum(1 for a in answers if a.get("answer") == "yes")

    plans = price_plans()
    names = {p.key: (p.name, p.monthly_krw) for p in plans}
    order = [p.key for p in plans]
    for a in answers:  # 설정에서 빠진 옛 요금안의 응답도 보이게
        key = a.get("plan")
        if key is not None and key not in order:
            order.append(key)
    by_plan = []
    for key in order:
        name, price = names.get(key, (None, None))
        by_plan.append({
            "plan": key, "name": name, "monthly_krw": price,
            "yes": sum(1 for a in answers if a.get("plan") == key and a.get("answer") == "yes"),
            "no": sum(1 for a in answers if a.get("plan") == key and a.get("answer") == "no"),
        })
    no_without_plan = sum(1 for a in answers if a.get("plan") is None and a.get("answer") == "no")
    return {
        "scope": scope,
        "start": start,
        "end": end,
        "shown_users": len(shown_users),
        "shown_by_where": shown_by_where,
        "responded_users": len(answers),
        "yes_users": yes,
        "yes_rate": yes / len(answers) if answers else None,
        "by_plan": by_plan,
        "no_without_plan": no_without_plan,
    }
