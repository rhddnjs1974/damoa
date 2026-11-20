"""시연 계정 판정을 사용자가 정할 수 없게(11/19 검토 3번). 합성 데이터만.

- 가입에서 시연 계정 표시 이름(띄어쓰기·전각만 다른 이름 포함)을 거절한다(app/domain/services/auth.py).
- 시연 계정은 표시 이름과 시드가 남기는 학기 표시(external_id 'demo-')가 모두 맞아야 한다(app/api/metrics.py).
  그래야 AI 시연 몫을 쓰고(app/api/ai_tools.py demo_reserve_for) 지표에서 빠진다.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api import auth as auth_api
from app.api.ai_tools import demo_reserve_for
from app.api.metrics import SEED_DEMO_DISPLAY_NAME, SEED_DEMO_MARK_PREFIX, is_seed_demo_user, seed_demo_user_ids
from app.config import settings
from app.domain.models import Source, Term, User
from app.domain.services.auth import is_reserved_display_name

CODE = "join-damoa-2026"


@pytest.fixture(autouse=True)
def signup_code(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(settings, "SIGNUP_CODE", CODE)
    monkeypatch.setattr(settings, "AI_DEMO_RESERVE_USD", 5.0)
    monkeypatch.setattr(settings, "ADMIN_EMAILS", "")
    auth_api.ip_throttle.__init__(limit=20)
    yield


def _signup(client: TestClient, name: str, email: str = "new@example.com"):  # noqa: ANN202
    return client.post("/api/auth/signup", json={"email": email, "password": "password-1234", "display_name": name,
                                                 "signup_code": CODE, "privacy_agreed": True})


def test_signup_refuses_the_demo_display_name_and_lookalikes(anon_client: TestClient) -> None:
    for name in (SEED_DEMO_DISPLAY_NAME, f"  {SEED_DEMO_DISPLAY_NAME} ", "시연 (합성 데이터)", "시연（합성 데이터）"):
        res = _signup(anon_client, name)
        assert res.status_code == 400 and "이 이름은 쓸 수 없습니다" in res.json()["detail"]["message"], name
    ok = _signup(anon_client, "시연 준비 학생")
    assert ok.status_code == 201 and ok.json()["display_name"] == "시연 준비 학생"
    assert not is_reserved_display_name("시연") and is_reserved_display_name("시연(합성데이터)")


def _user(session: Session, name: str, email: str, *, mark: str | None = None) -> User:
    u = User(display_name=name, email=email, password_hash="x")
    session.add(u)
    session.flush()
    if mark is not None:
        session.add(Term(user_id=u.id, source=Source.CANVAS, external_id=mark, name="2026년 2학기", sort_key=20263))
    session.commit()
    return u


def test_demo_needs_both_the_name_and_the_seed_mark(session: Session) -> None:
    seeded = _user(session, SEED_DEMO_DISPLAY_NAME, "demo@example.com", mark=f"{SEED_DEMO_MARK_PREFIX}t2026-2")
    name_only = _user(session, SEED_DEMO_DISPLAY_NAME, "old@example.com", mark="12345")  # 예전에 그 이름으로 가입한 경우
    mark_only = _user(session, "평범한 학생", "plain@example.com", mark=f"{SEED_DEMO_MARK_PREFIX}t1")
    assert is_seed_demo_user(session, seeded)
    assert not is_seed_demo_user(session, name_only) and not is_seed_demo_user(session, mark_only)
    assert seed_demo_user_ids(session) == [seeded.id]
    assert demo_reserve_for(session, seeded) == 0.0
    assert demo_reserve_for(session, name_only) == 5.0 and demo_reserve_for(session, mark_only) == 5.0
