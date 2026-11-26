"""공통 테스트 픽스처.

- 테스트 DB는 인메모리 SQLite(테스트마다 새로 생성). 실제 DB·네트워크는 쓰지 않는다.
- 픽스처 데이터는 합성 데이터만 사용(실제 Canvas 응답 복사·실명·학번 금지).
- client는 테스트 사용자(user)로 로그인한 상태다(실제 쿠키 서명 경로를 그대로 탄다). 로그인 전 상태는 anon_client.
"""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

# 모든 모델을 불러와야 create_all이 테이블을 빠짐없이 만든다
import app.domain.models  # noqa: F401
from app.api.deps import SESSION_COOKIE, get_secret, session_lifetime
from app.db import Base, get_session, make_engine
from app.domain.models import User
from app.domain.services.auth import hash_password, make_session_token
from app.main import app as fastapi_app

TEST_SECRET = "test-secret-" + "x" * 40
TEST_EMAIL = "tester@example.com"
TEST_PASSWORD = "test-password-123"


@pytest.fixture
def engine() -> Iterator[Engine]:
    # StaticPool: 연결 하나를 계속 재사용 → 인메모리 DB가 테스트 동안 유지된다
    test_engine = make_engine("sqlite://", poolclass=StaticPool)
    Base.metadata.create_all(test_engine)
    yield test_engine
    test_engine.dispose()


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    testing_session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with testing_session() as db_session:
        yield db_session


@pytest.fixture
def db_session(session: Session) -> Session:
    """session의 별칭(같은 객체)."""
    return session


@pytest.fixture
def user(session: Session) -> User:
    """로그인에 쓰는 테스트 사용자(합성)."""
    test_user = User(display_name="테스트학생", email=TEST_EMAIL, password_hash=hash_password(TEST_PASSWORD))
    session.add(test_user)
    session.commit()
    return test_user


@pytest.fixture
def anon_client(session: Session) -> Iterator[TestClient]:
    """로그인하지 않은 클라이언트. 라우터도 session 픽스처와 같은 세션을 쓴다."""

    def override_get_session() -> Iterator[Session]:
        yield session

    fastapi_app.dependency_overrides[get_session] = override_get_session
    fastapi_app.dependency_overrides[get_secret] = lambda: TEST_SECRET
    with TestClient(fastapi_app) as test_client:
        yield test_client
    fastapi_app.dependency_overrides.clear()


@pytest.fixture
def client(anon_client: TestClient, user: User) -> TestClient:
    """테스트 사용자로 로그인한 클라이언트."""
    anon_client.cookies.set(SESSION_COOKIE, make_session_token(user.id, TEST_SECRET, session_lifetime()))
    return anon_client


@pytest.fixture
def ai_tools_on(monkeypatch: pytest.MonkeyPatch) -> None:
    """AI 학습 도구를 켠 상태(11/26부터 기본 꺼짐). AI 도구 API를 부르는 시험이 쓴다."""
    from app.config import settings

    monkeypatch.setattr(settings, "AI_TOOLS_ENABLED", True)
