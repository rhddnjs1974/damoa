"""공통 테스트 픽스처.

- 테스트 DB는 인메모리 SQLite(테스트마다 새로 생성). 실제 DB·네트워크는 쓰지 않는다.
- 픽스처 데이터는 합성 데이터만 사용(실제 Canvas 응답 복사·실명·학번 금지).
"""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

# 모든 모델을 불러와야 create_all이 테이블을 빠짐없이 만든다
import app.domain.models  # noqa: F401
from app.db import Base, get_session, make_engine
from app.main import app as fastapi_app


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
def client(session: Session) -> Iterator[TestClient]:
    """API 테스트용 클라이언트. 라우터도 session 픽스처와 같은 세션을 쓴다."""

    def override_get_session() -> Iterator[Session]:
        yield session

    fastapi_app.dependency_overrides[get_session] = override_get_session
    with TestClient(fastapi_app) as test_client:
        yield test_client
    fastapi_app.dependency_overrides.clear()
