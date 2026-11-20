"""시연 계정 판정을 사용자가 정할 수 없게(11/19 검토 3번, 11/20 6번 묶음에서 cohort로 바꿈). 합성 데이터만.

- 가입에서 시연 계정 표시 이름(띄어쓰기·전각만 다른 이름 포함)을 거절한다(app/domain/services/auth.py). 그대로 둔다.
- 시연 계정은 사용자 구분(users.cohort=demo)으로 본다(app/api/metrics.py is_demo_user). 구분은 시드 스크립트와
  마이그레이션만 정하고 가입은 늘 team(파일럿 가입은 pilot)이다. 그래야 AI 시연 몫을 쓰고(app/api/ai_tools.py
  demo_reserve_for) 지표에서 빠진다.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api import auth as auth_api
from app.api.ai_tools import demo_reserve_for
from app.api.metrics import (
    SEED_DEMO_DISPLAY_NAME,
    SEED_DEMO_MARK_PREFIX,
    demo_user_ids,
    is_demo_user,
    is_seed_demo_user,
    seed_demo_user_ids,
)
from app.config import settings
from app.domain.models import Source, Term, User, UserCohort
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


def test_demo_is_decided_by_the_cohort_only(session: Session) -> None:
    """11/20 6번 묶음: 시연 계정은 사용자 구분(cohort=demo)으로만 본다. 표시 이름·학기 표시는 판정에 쓰지 않는다."""
    seeded = _user(session, SEED_DEMO_DISPLAY_NAME, "demo@example.com", mark=f"{SEED_DEMO_MARK_PREFIX}t2026-2")
    seeded.cohort = UserCohort.DEMO  # 시드 스크립트·마이그레이션이 정하는 값
    session.commit()
    name_and_mark = _user(session, SEED_DEMO_DISPLAY_NAME, "old@example.com", mark=f"{SEED_DEMO_MARK_PREFIX}t1")
    tester = _user(session, "시험 계정", "bot@example.com")
    tester.cohort = UserCohort.TEST
    session.commit()
    assert is_demo_user(seeded) and is_seed_demo_user(session, seeded)
    assert not is_demo_user(name_and_mark) and not is_demo_user(tester)
    assert demo_user_ids(session) == [seeded.id] == seed_demo_user_ids(session)
    assert demo_reserve_for(session, seeded) == 0.0
    assert demo_reserve_for(session, name_and_mark) == 5.0 and demo_reserve_for(session, tester) == 5.0


def test_signup_makes_a_team_account(anon_client: TestClient, session: Session) -> None:
    """가입 코드(SIGNUP_CODE)로 가입하면 팀원(team). 가입으로는 시연 구분을 얻을 수 없다."""
    res = _signup(anon_client, "새 팀원", "team@example.com")
    assert res.status_code == 201 and res.json()["cohort"] == "team"
    u = session.query(User).filter_by(email="team@example.com").one()
    assert u.cohort == UserCohort.TEAM and not is_demo_user(u)
