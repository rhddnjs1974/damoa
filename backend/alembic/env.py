"""Alembic 마이그레이션 환경.

DB 주소는 alembic.ini가 아니라 app.config.settings.DATABASE_URL(backend/.env)에서 읽는다.
실행은 backend 폴더에서: alembic upgrade head / alembic revision --autogenerate -m "설명"
"""

from logging.config import fileConfig

from sqlalchemy import create_engine, pool

from alembic import context

# 모든 모델 모듈을 불러와야 Base.metadata에 테이블이 빠짐없이 등록된다(autogenerate용)
import app.domain.models  # noqa: F401
from app.config import settings
from app.db import Base, is_sqlite, make_engine

config = context.config

if config.config_file_name is not None:
    # 서버가 뜰 때 앱 안에서 돌면(app/main.py) 기존 앱 로거를 끄지 않는다(11/15 검토: 동기화 실패 로그가 사라짐)
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata

DATABASE_URL = settings.DATABASE_URL
# SQLite는 ALTER TABLE 지원이 약해서 "테이블 복사 후 교체"(batch) 방식으로 렌더링한다
RENDER_AS_BATCH = is_sqlite(DATABASE_URL)


def run_migrations_offline() -> None:
    """DB에 접속하지 않고 SQL 스크립트만 출력(alembic upgrade head --sql)."""
    context.configure(
        url=DATABASE_URL,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=RENDER_AS_BATCH,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """실제 DB에 접속해 마이그레이션 적용."""
    # SQLite에는 app.db.make_engine을 쓰지 않는다: batch 마이그레이션 중 테이블을 지웠다 다시 만들 때
    # 외래키 검사(PRAGMA foreign_keys=ON)가 켜져 있으면 참조하는 행이 함께 지워질 수 있다.
    # PostgreSQL은 make_engine을 쓴다(배포 DB Neon 주소의 sslmode 처리와 TLS 연결, 11/15)
    if is_sqlite(DATABASE_URL):
        connectable = create_engine(DATABASE_URL, poolclass=pool.NullPool)
    else:
        connectable = make_engine(DATABASE_URL, poolclass=pool.NullPool)

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=RENDER_AS_BATCH,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
