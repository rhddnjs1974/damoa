"""관리자 지표 화면 맨 위 '파일럿 현황' 카드(11/20 6번 묶음, 결정 11). 수만 낸다(사람별 목록·이름·이메일 없음).

- 파일럿 가입자 수와 상한(PILOT_SIGNUP_LIMIT), 가입을 받는 중인지(가입 API와 같은 규칙: 파일럿 가입 코드를 쓸 수 있고
  (배포 서버는 12자 이상) 팀원 코드와 다르며, 문의 연락처가 있고, 상한 아래일 때. app/domain/services/auth.py pilot_code_problem)
- 최근 7일 활동자: 오늘 포함 한국 날짜 7일 동안 무엇이든 한 파일럿 참가자(재사용률 분모와 같은 정의)
- eClass 연결 수: 토큰을 저장한 파일럿 참가자 수(파일럿은 eClass 연결 없이 쓰는 것이 결정이라 보통 0)
- 올린 파일 수: 파일럿 참가자가 올린 파일 중 지금 남은 것(옛 판 제외, eClass 제출물 제외)
- 이번 달 AI 비용(파일럿 몫): 이번 달(한국 날짜) 파일럿 참가자의 AI 호출 비용 합계(예약 행 제외)
- 받은 의견: 최근 7일(활동자와 같은 기간) 파일럿 참가자가 보낸 의견 수와, 기간과 상관없이 아직 확인하지 않은 파일럿 의견 수.
  보낸 때 복사해 둔 feedback.cohort로 가른다(탈퇴해 사람 번호가 빈 글도 그 사본으로 센다, 의견 칸과 같은 규칙).
  글·종류별 목록은 같은 화면 아래 '의견과 가격 반응' 칸에 있다.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.config import settings
from app.domain.models import (
    AiUsageLog,
    Feedback,
    FeedbackStatus,
    File,
    FileOrigin,
    LmsConnection,
    User,
    UserCohort,
    utcnow,
)
from app.domain.services.auth import min_signup_code_chars, pilot_code_problem
from app.domain.services.metric_scope import cohort_column_in_scope, in_scope
from app.domain.services.reuse import _active_user_ids
from app.domain.services.service_metrics import RESERVED, month_bounds, period_bounds

UPLOADED_ORIGINS = (FileOrigin.USER_UPLOAD, FileOrigin.PROJECT, FileOrigin.PROFILE_EVIDENCE)
PILOT = "pilot"


@dataclass
class PilotStatus:
    pilot_users: int
    signup_limit: int
    signup_open: bool
    signup_closed_reason: str | None
    active_7d: int
    eclass_connected: int
    files: int
    file_users: int
    ai_cost_month_usd: float
    ai_calls_month: int
    ai_unknown_cost_calls_month: int
    month_start: datetime
    feedback_7d: int = 0  # 최근 7일 받은 파일럿 의견 수
    feedback_unseen: int = 0  # 아직 확인하지 않은 파일럿 의견 수(기간 무관)


def signup_state(
    code: str | None, contact: str, limit: int, pilot_users: int, *, team_code: str | None = None, min_code_chars: int = 1
) -> tuple[bool, str | None]:
    """파일럿 가입을 받는지와 받지 않는 까닭. 가입 API(services/auth.py signup)와 같은 규칙을 쓴다:
    코드를 쓸 수 있는지·팀원 코드와 같은지(pilot_code_problem, 최소 길이 min_code_chars), 연락처, 상한."""
    problem = pilot_code_problem(code, team_code, min_code_chars)
    if problem:
        return False, problem
    if not (contact or "").strip():
        return False, "개인정보 문의 연락처(PRIVACY_CONTACT)가 비어 있습니다"
    if pilot_users >= limit:
        return False, "가입 상한에 닿았습니다"
    return True, None


_FROM_SETTINGS = object()  # pilot_status에서 팀원 코드를 따로 주지 않으면 배포 설정(SIGNUP_CODE)을 읽는다


def pilot_status(session: Session, *, limit: int, code: str | None, contact: str,
                 team_code: str | None | object = _FROM_SETTINGS, min_code_chars: int | None = None,
                 now: datetime | None = None) -> PilotStatus:
    """team_code·min_code_chars를 주지 않으면 가입 API와 같은 설정(SIGNUP_CODE, 배포 서버면 MIN_SIGNUP_CODE)을 쓴다."""
    now = now or utcnow()
    team = settings.SIGNUP_CODE if team_code is _FROM_SETTINGS else team_code
    min_chars = min_signup_code_chars(settings.is_production) if min_code_chars is None else min_code_chars
    pilot_users = int(session.scalar(
        sa.select(sa.func.count()).select_from(User).where(User.cohort == UserCohort.PILOT)) or 0)
    open_, reason = signup_state(code, contact, limit, pilot_users, team_code=team if isinstance(team, str) else None,
                                 min_code_chars=min_chars)
    start7, end7 = period_bounds(7, now)
    connected = int(session.scalar(
        sa.select(sa.func.count(sa.distinct(LmsConnection.user_id))).where(
            LmsConnection.token_ciphertext.is_not(None), in_scope(LmsConnection.user_id, PILOT))) or 0)
    files, file_users = session.execute(
        sa.select(sa.func.count(), sa.func.count(sa.distinct(File.user_id))).where(
            File.origin.in_(UPLOADED_ORIGINS), File.superseded_by_id.is_(None), in_scope(File.user_id, PILOT))
    ).one()
    m_start, m_end = month_bounds(now)
    costs = session.scalars(
        sa.select(AiUsageLog.cost_usd).where(
            AiUsageLog.created_at >= m_start, AiUsageLog.created_at < m_end,
            sa.or_(AiUsageLog.error.is_(None), AiUsageLog.error != RESERVED),
            in_scope(AiUsageLog.user_id, PILOT),
        )
    ).all()
    pilot_feedback = cohort_column_in_scope(Feedback.cohort, PILOT)
    feedback_7d = int(session.scalar(
        sa.select(sa.func.count()).select_from(Feedback).where(
            pilot_feedback, Feedback.created_at >= start7, Feedback.created_at < end7)) or 0)
    feedback_unseen = int(session.scalar(
        sa.select(sa.func.count()).select_from(Feedback).where(
            pilot_feedback, Feedback.status == FeedbackStatus.NEW)) or 0)
    return PilotStatus(
        pilot_users=pilot_users, signup_limit=limit, signup_open=open_, signup_closed_reason=reason,
        active_7d=len(_active_user_ids(session, start7, end7, PILOT)),
        eclass_connected=connected, files=int(files), file_users=int(file_users),
        ai_cost_month_usd=float(sum((c for c in costs if c is not None), Decimal(0))),
        ai_calls_month=len(costs), ai_unknown_cost_calls_month=sum(1 for c in costs if c is None),
        month_start=m_start, feedback_7d=feedback_7d, feedback_unseen=feedback_unseen,
    )
