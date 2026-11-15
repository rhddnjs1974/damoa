"""DB 연결(엔진·세션)과 ORM 기본 클래스.

- 모델은 app/domain/models/ 에서 Base를 상속해 정의한다.
- 라우터에서는 get_session 의존성으로 세션을 받는다.
"""

import os
import ssl
from collections.abc import Iterator
from typing import Any

from sqlalchemy import MetaData, create_engine, event
from sqlalchemy.engine import Engine, make_url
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


# pg8000이 모르는 libpq 주소 옵션. Neon 주소에는 ?sslmode=require&channel_binding=require가 붙어 온다
_LIBPQ_ONLY = ("sslmode", "channel_binding", "sslrootcert", "sslcert", "sslkey", "options")
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "db", "postgres"}


def _pg8000_args(url: str) -> tuple[str, dict[str, Any]]:
    """libpq 옵션을 떼고, 원격 DB(배포: Neon)면 인증서를 검사하는 TLS로 붙는다."""
    parsed = make_url(url)
    sslmode = parsed.query.get("sslmode")
    clean = parsed.difference_update_query(_LIBPQ_ONLY)
    connect_args: dict[str, Any] = {}
    remote = (parsed.host or "localhost") not in _LOCAL_HOSTS
    if sslmode not in ("disable", "allow") and (remote or sslmode in ("require", "verify-ca", "verify-full")):
        connect_args["ssl_context"] = ssl.create_default_context()
    return clean.render_as_string(hide_password=False), connect_args


def make_engine(url: str, **kwargs: Any) -> Engine:
    """URL에 맞게 엔진을 만든다. 테스트(conftest)에서도 같은 함수를 쓴다."""
    connect_args: dict[str, Any] = {}
    if is_sqlite(url):
        # FastAPI는 요청을 여러 스레드에서 처리하므로 SQLite 스레드 검사를 끈다
        connect_args["check_same_thread"] = False
    elif url.startswith("postgresql+pg8000"):
        url, connect_args = _pg8000_args(url)
        # 배포 서버(Vercel 함수): 한 인스턴스가 여러 요청을 받으므로 연결 몇 개를 다시 쓴다(11/15 실측: 요청마다 새로
        # 연결하면 TLS·인증에 1초 넘게 걸림). 멈췄다 깬 사이 DB가 끊었을 수 있어 쓰기 전에 확인(pre_ping)하고,
        # 오래된 연결은 버린다(Neon은 쉬면 연결을 닫음)
        if os.environ.get("VERCEL") and "poolclass" not in kwargs:
            kwargs.setdefault("pool_size", 3)
            kwargs.setdefault("max_overflow", 5)
            kwargs.setdefault("pool_pre_ping", True)
            kwargs.setdefault("pool_recycle", 240)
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
