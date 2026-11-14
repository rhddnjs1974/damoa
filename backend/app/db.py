"""DB 연결(엔진·세션)과 ORM 기본 클래스.

- 모델은 app/domain/models/ 에서 Base를 상속해 정의한다.
- 라우터에서는 get_session 의존성으로 세션을 받는다.
"""

from collections.abc import Iterator
from typing import Any

from sqlalchemy import MetaData, create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import settings

# 제약조건 이름 규칙. 이름이 고정돼야 Alembic 마이그레이션(특히 SQLite batch)이 안정적이다.
# CHECK 제약은 CheckConstraint(..., name="짧은_이름") 처럼 이름을 꼭 붙일 것.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_N_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


def is_sqlite(url: str) -> bool:
    return url.startswith("sqlite")


def _enable_sqlite_foreign_keys(dbapi_connection: Any, _connection_record: Any) -> None:
    # SQLite는 기본적으로 외래키 검사를 하지 않으므로 연결마다 켠다
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


def make_engine(url: str, **kwargs: Any) -> Engine:
    """URL에 맞게 엔진을 만든다. 테스트(conftest)에서도 같은 함수를 쓴다."""
    connect_args: dict[str, Any] = {}
    if is_sqlite(url):
        # FastAPI는 요청을 여러 스레드에서 처리하므로 SQLite 스레드 검사를 끈다
        connect_args["check_same_thread"] = False
    engine = create_engine(url, connect_args=connect_args, **kwargs)
    if is_sqlite(url):
        event.listen(engine, "connect", _enable_sqlite_foreign_keys)
    return engine


engine = make_engine(settings.DATABASE_URL)

# expire_on_commit=False: commit 후에도 객체 속성을 다시 조회하지 않고 바로 응답에 쓸 수 있다
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_session() -> Iterator[Session]:
    """FastAPI 의존성. 요청 하나당 세션 하나. commit은 라우터/서비스에서 명시적으로 한다."""
    with SessionLocal() as session:
        yield session
