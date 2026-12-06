"""학교 고르기(12/6, app/domain/services/schools.py, PUT /api/lms/school). 합성 데이터만, 실제 eClass에 가지 않는다."""

from __future__ import annotations

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api import cron
from app.api.deps import get_adapter_factory
from app.config import settings
from app.domain.models import Course, LmsConnection, LmsProvider, Source, User
from app.domain.services import schools
from app.domain.services.token_box import encrypt_token
from app.main import app as fastapi_app
from tests.conftest import TEST_SECRET
from tests.test_api_auth import ProbeAdapter

CAU = "https://eclass3.cau.ac.kr"
SKKU = "https://canvas.skku.edu"


@pytest.fixture(autouse=True)
def default_school(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "CANVAS_BASE_URL", CAU)
    monkeypatch.setattr(settings, "CANVAS_ACCESS_TOKEN", None)


def test_school_list_is_cau_and_skku() -> None:
    assert [(s.key, s.base_url) for s in schools.SCHOOLS] == [("cau", CAU), ("skku", SKKU)]
    assert schools.school_by_url(SKKU + "/").key == "skku"
    assert schools.school_by_key("snu") is None
    assert schools.allowed_base_urls("https://canvas.example.test/") == {CAU, SKKU, "https://canvas.example.test"}


def test_new_user_starts_at_default_school_and_can_change(client: TestClient) -> None:
    lms = client.get("/api/auth/me").json()["lms"]
    assert lms["base_url"] == CAU and lms["school"]["key"] == "cau"
    assert [s["key"] for s in lms["schools"]] == ["cau", "skku"]
    assert lms["can_change_school"] is True


def test_change_to_skku_then_token_is_checked_at_skku(client: TestClient, session: Session) -> None:
    res = client.put("/api/lms/school", json={"school": "skku"})
    assert res.status_code == 200
    assert res.json()["school"]["name"] == "성균관대학교" and res.json()["base_url"] == SKKU
    assert session.scalars(sa.select(LmsConnection.base_url)).all() == [SKKU]  # 이전 학교 행은 남기지 않는다
    assert client.get("/api/auth/me").json()["lms"]["school"]["key"] == "skku"

    probed: list[str] = []

    def factory(connection: LmsConnection) -> ProbeAdapter:
        probed.append(connection.base_url)
        return ProbeAdapter(None)

    fastapi_app.dependency_overrides[get_adapter_factory] = lambda: factory
    res = client.put("/api/lms/token", json={"token": "canvas-token-abc"})
    assert res.status_code == 200 and probed == [SKKU]
    assert res.json()["can_change_school"] is False  # 토큰을 넣었으면 바꾸지 못한다


def test_unknown_school_rejected(client: TestClient) -> None:
    assert client.put("/api/lms/school", json={"school": "snu"}).status_code == 400
    assert client.get("/api/auth/me").json()["lms"]["base_url"] == CAU


def test_same_school_is_a_no_op(client: TestClient, session: Session, user: User) -> None:
    client.get("/api/auth/me")
    session.scalars(sa.select(LmsConnection)).one().token_ciphertext = encrypt_token("t", TEST_SECRET)
    session.commit()
    res = client.put("/api/lms/school", json={"school": "cau"})
    assert res.status_code == 200 and res.json()["token_saved"] is True


def test_cannot_change_with_eclass_data_until_it_is_deleted(client: TestClient, session: Session, user: User) -> None:
    client.get("/api/auth/me")
    session.add(Course(user_id=user.id, source=Source.CANVAS, external_id="101", name="중앙대 과목"))
    session.commit()
    assert client.get("/api/auth/me").json()["lms"]["can_change_school"] is False
    res = client.put("/api/lms/school", json={"school": "skku"})
    assert res.status_code == 409 and "eClass에서 가져온 데이터만 지우기" in res.json()["detail"]["message"]
    assert session.scalars(sa.select(LmsConnection.base_url)).all() == [CAU]

    # 직접 만든 과목은 막지 않는다. eClass 데이터를 지우면 바꿀 수 있다
    session.add(Course(user_id=user.id, source=Source.MANUAL, name="내 과목"))
    session.commit()
    assert client.delete("/api/account/eclass-data").status_code == 200
    assert client.put("/api/lms/school", json={"school": "skku"}).status_code == 200
    assert session.scalars(sa.select(Course.name)).all() == ["내 과목"]


def test_env_token_is_not_sent_to_another_school(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "CANVAS_ACCESS_TOKEN", "env-token")
    assert client.get("/api/sync").json()["configured"] is True
    client.put("/api/lms/school", json={"school": "skku"})
    assert client.get("/api/sync").json()["configured"] is False


def test_auto_sync_covers_every_school(session: Session, user: User) -> None:
    other = User(display_name="성대 학생", email="skku@example.com", password_hash="x")
    stray = User(display_name="목록 밖", email="stray@example.com", password_hash="x")
    session.add_all([other, stray])
    session.flush()
    box = encrypt_token("t", TEST_SECRET)
    session.add_all([
        LmsConnection(user_id=user.id, provider=LmsProvider.CANVAS, base_url=CAU, token_ciphertext=box),
        LmsConnection(user_id=other.id, provider=LmsProvider.CANVAS, base_url=SKKU, token_ciphertext=box),
        LmsConnection(user_id=stray.id, provider=LmsProvider.CANVAS, base_url="https://canvas.example.test", token_ciphertext=box),
    ])
    session.commit()
    assert {u for _, u in cron._candidates(session)} == {user.id, other.id}


def test_picks_the_connection_with_a_token_when_several_remain(client: TestClient, session: Session, user: User) -> None:
    session.add_all([
        LmsConnection(user_id=user.id, provider=LmsProvider.CANVAS, base_url=CAU),
        LmsConnection(user_id=user.id, provider=LmsProvider.CANVAS, base_url=SKKU, token_ciphertext=encrypt_token("t", TEST_SECRET)),
    ])
    session.commit()
    assert client.get("/api/auth/me").json()["lms"]["school"]["key"] == "skku"
