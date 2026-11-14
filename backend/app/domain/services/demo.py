"""시연용 고정 사용자 (자체 구현).

다모아 자체 로그인 방식이 정해지기 전까지(인수인계 10절 7번) 사용자 한 명으로 모든 화면과 동기화를 돌린다.
LMS 토큰·쿠키는 DB에 넣지 않는다. 연동 행에는 어느 LMS인지(provider, base_url)만 적는다.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.domain.models import ConnectionStatus, LmsConnection, LmsProvider, User

__all__ = ["DEMO_DISPLAY_NAME", "DEMO_EMAIL", "get_demo_user", "get_or_create_demo"]

DEMO_EMAIL = "demo@damoa.local"  # 실제 메일 주소가 아님(시연용 식별값)
DEMO_DISPLAY_NAME = "시연 사용자"


def get_demo_user(session: Session) -> User | None:
    return session.scalars(sa.select(User).where(User.email == DEMO_EMAIL)).first()


def get_or_create_demo(session: Session, provider: LmsProvider, base_url: str) -> tuple[User, LmsConnection]:
    """시연 사용자와 그 LMS 연동을 찾고, 없으면 만든다. 새로 만들었으면 commit한다.

    base_url이 바뀌면(.env 변경) 새 연동 행을 만든다. 과목은 연동 단위로 묶이지 않고 사용자 단위라 그대로 남는다.
    빈 DB에서 화면이 요청 두 개를 동시에 보내면 둘 다 만들려 할 수 있다. 늦은 쪽은 UNIQUE 위반이 나므로
    되돌리고 먼저 만든 행을 다시 읽는다.
    """
    base_url = base_url.strip().rstrip("/")
    try:
        return _get_or_create(session, provider, base_url)
    except IntegrityError:
        session.rollback()
        return _get_or_create(session, provider, base_url)


def _get_or_create(session: Session, provider: LmsProvider, base_url: str) -> tuple[User, LmsConnection]:
    user = get_demo_user(session)
    created = False
    if user is None:
        user = User(display_name=DEMO_DISPLAY_NAME, email=DEMO_EMAIL)
        session.add(user)
        session.flush()
        created = True
    connection = session.scalars(
        sa.select(LmsConnection).where(
            LmsConnection.user_id == user.id,
            LmsConnection.provider == provider,
            LmsConnection.base_url == base_url,
        )
    ).first()
    if connection is None:
        connection = LmsConnection(
            user_id=user.id, provider=provider, base_url=base_url, status=ConnectionStatus.ACTIVE
        )
        session.add(connection)
        created = True
    if created:
        session.commit()
    return user, connection
