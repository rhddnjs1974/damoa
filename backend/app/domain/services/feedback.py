"""앱 안 의견 보내기(11/20 6번 묶음, 후보 19). 자체 구현.

- 보내기: 종류(불편·오류·제안)와 글(2000자까지). 자동으로 붙이는 것은 화면 경로(질의 문자열·# 뒤를 자름)와
  브라우저 이름·판뿐이다. 파일 내용·토큰·검색어는 받지 않는다.
- 하루 상한: 사용자당 한국 날짜 하루 FEEDBACK_DAILY_LIMIT개(정한 값). 넘으면 FeedbackLimitError.
- 관리자 화면: 기간 안에 받은 수(종류별), 아직 확인하지 않은 수, 최근 목록(글·종류·경로·브라우저·cohort·날짜).
  이름·이메일·사람 번호는 내보내지 않는다(원래 관리자에게 보내는 글이라 글 자체는 보인다).
- 범위: pilot(기본, 보낸 때 cohort가 pilot인 글만) 또는 all(team·pilot). 시연(demo)·시험(test) 계정의 글은 어느 범위에서도
  뺀다(metric_scope와 같은 규칙). cohort는 보낼 때 복사해 두어 탈퇴해 사람 번호가 빈 글도 그 사본으로 가른다.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.domain.models import Feedback, FeedbackKind, FeedbackStatus, User, UserCohort, utcnow
from app.domain.models.feedback import FEEDBACK_BODY_MAX
from app.domain.services.metric_scope import SCOPES, cohort_column_in_scope
from app.domain.services.reuse import kst_day_start

__all__ = [
    "FEEDBACK_DAILY_LIMIT",
    "FEEDBACK_SCOPES",
    "FeedbackLimitError",
    "clean_browser",
    "clean_path",
    "feedback_summary",
    "mark_seen",
    "submit_feedback",
]

FEEDBACK_DAILY_LIMIT = 20  # 사용자당 하루(한국 날짜) 보낼 수 있는 의견 수(정한 값)
FEEDBACK_SCOPES = SCOPES
RECENT_LIMIT = 50  # 관리자 화면 최근 목록 길이(정한 값)

_PATH_MAX = 300
_BROWSER_MAX = 64
# 브라우저 이름·판에 쓰는 글자만 남긴다(예: "Chrome 131", "Samsung Internet 26")
_BROWSER_BAD = re.compile(r"[^A-Za-z0-9 ._-]")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class FeedbackLimitError(Exception):
    """오늘 보낼 수 있는 의견 수를 다 썼다."""


def clean_path(raw: str | None) -> str | None:
    """화면 경로만 남긴다. ?·# 뒤(검색어 등)를 자르고, /로 시작하지 않으면 버린다."""
    if not raw:
        return None
    path = _CONTROL.sub("", raw.split("?", 1)[0].split("#", 1)[0]).strip()
    if not path.startswith("/") or path.startswith("//"):
        return None
    return path[:_PATH_MAX]


def clean_browser(raw: str | None) -> str | None:
    if not raw:
        return None
    value = " ".join(_BROWSER_BAD.sub("", raw).split())[:_BROWSER_MAX]
    return value or None


def sent_today(session: Session, user_id: uuid.UUID, now: datetime | None = None) -> int:
    since = kst_day_start(now or utcnow())
    return session.scalar(
        sa.select(sa.func.count()).select_from(Feedback).where(Feedback.user_id == user_id, Feedback.created_at >= since)
    ) or 0


def submit_feedback(
    session: Session,
    user: User,
    *,
    kind: FeedbackKind | str,
    body: str,
    path: str | None = None,
    browser: str | None = None,
    now: datetime | None = None,
) -> Feedback:
    """의견 한 건을 저장하고 flush한다(commit은 호출자). 글이 비었거나 길면 ValueError, 하루 상한이면 FeedbackLimitError."""
    text = body.strip()
    if not text:
        raise ValueError("의견 내용을 적어 주세요")
    if len(text) > FEEDBACK_BODY_MAX:
        raise ValueError(f"의견은 {FEEDBACK_BODY_MAX}자까지 보낼 수 있습니다")
    moment = now or utcnow()
    if sent_today(session, user.id, moment) >= FEEDBACK_DAILY_LIMIT:
        raise FeedbackLimitError(f"오늘은 의견을 {FEEDBACK_DAILY_LIMIT}개까지 보낼 수 있습니다. 내일 다시 보내 주세요")
    row = Feedback(
        user_id=user.id,
        cohort=UserCohort(user.cohort or UserCohort.TEAM),
        kind=FeedbackKind(kind),
        body=text,
        path=clean_path(path),
        browser=clean_browser(browser),
        status=FeedbackStatus.NEW,
        created_at=moment,
    )
    session.add(row)
    session.flush()
    return row


def _scoped(query: sa.Select[Any], scope: str) -> sa.Select[Any]:
    if scope not in FEEDBACK_SCOPES:
        raise ValueError(f"범위는 {', '.join(FEEDBACK_SCOPES)} 중 하나입니다")
    return query.where(cohort_column_in_scope(Feedback.cohort, scope))


def feedback_summary(session: Session, *, scope: str, start: datetime, end: datetime) -> dict[str, Any]:
    """관리자 화면용 집계와 최근 목록. 사람별 목록·이름·이메일·사람 번호는 넣지 않는다.

    received·by_kind·users: 기간(start 이상 end 미만) 안에 받은 의견. users는 보낸 사람 수(탈퇴해 번호가 빈 글은 빠짐).
    unseen: 기간과 상관없이 아직 확인하지 않은 의견 수. recent: 기간과 상관없이 최근 RECENT_LIMIT개(새것부터).
    """
    in_period = (Feedback.created_at >= start, Feedback.created_at < end)
    by_kind = {k.value: 0 for k in FeedbackKind}
    for kind, count in session.execute(
        _scoped(sa.select(Feedback.kind, sa.func.count()).where(*in_period), scope).group_by(Feedback.kind)
    ):
        by_kind[FeedbackKind(kind).value] = count
    users = session.scalar(
        _scoped(sa.select(sa.func.count(sa.distinct(Feedback.user_id))).where(*in_period), scope)
    ) or 0
    unseen = session.scalar(
        _scoped(sa.select(sa.func.count()).select_from(Feedback).where(Feedback.status == FeedbackStatus.NEW), scope)
    ) or 0
    rows = session.scalars(
        _scoped(sa.select(Feedback), scope).order_by(Feedback.created_at.desc(), Feedback.id).limit(RECENT_LIMIT)
    ).all()
    return {
        "scope": scope,
        "start": start,
        "end": end,
        "received": sum(by_kind.values()),
        "by_kind": by_kind,
        "users": users,
        "unseen": unseen,
        "daily_limit": FEEDBACK_DAILY_LIMIT,
        "recent": [
            {
                "id": r.id,
                "kind": FeedbackKind(r.kind).value,
                "body": r.body,
                "path": r.path,
                "browser": r.browser,
                "cohort": UserCohort(r.cohort).value,
                "status": FeedbackStatus(r.status).value,
                "created_at": r.created_at,
            }
            for r in rows
        ],
    }


def mark_seen(session: Session, feedback_id: uuid.UUID, now: datetime | None = None) -> Feedback | None:
    """관리자가 '확인함'을 누름. 이미 확인한 글은 그대로 둔다. 없으면 None."""
    row = session.get(Feedback, feedback_id)
    if row is None:
        return None
    if row.status != FeedbackStatus.SEEN:
        row.status = FeedbackStatus.SEEN
        row.seen_at = now or utcnow()
        session.flush()
    return row
