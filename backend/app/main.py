"""FastAPI 진입점. 실행: (backend 폴더에서) python -m uvicorn app.main:app --reload --reload-dir app

배포 서버(Vercel)에서는 서버가 뜰 때 DB 마이그레이션을 올린다(AUTO_MIGRATE, 기본: Vercel이면 켬).
여러 인스턴스가 동시에 떠도 한 번만 돌게 PostgreSQL advisory lock을 잡는다.
"""

import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from starlette.concurrency import run_in_threadpool

from app.api import api_router
from app.config import settings

logger = logging.getLogger(__name__)
_MIGRATE_LOCK = 72_017_115  # advisory lock 번호(아무 고정값)


def migrate_to_head() -> None:
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import text

    from app.db import engine

    backend_dir = Path(__file__).resolve().parent.parent
    config = Config(str(backend_dir / "alembic.ini"))
    config.set_main_option("script_location", str(backend_dir / "alembic"))
    if engine.dialect.name == "postgresql":
        with engine.connect() as conn:
            conn.execute(text("SELECT pg_advisory_lock(:k)"), {"k": _MIGRATE_LOCK})
            try:
                command.upgrade(config, "head")
            finally:
                conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": _MIGRATE_LOCK})
    else:
        command.upgrade(config, "head")


def auto_migrate_enabled() -> bool:
    value = os.environ.get("AUTO_MIGRATE")
    if value is not None:
        return value.strip().lower() in ("1", "true", "yes")
    return bool(os.environ.get("VERCEL"))


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    if auto_migrate_enabled():
        await run_in_threadpool(migrate_to_head)
    yield


app = FastAPI(title="Damoa API", version="0.1.0", lifespan=lifespan)
if settings.is_production:
    # 배포 서버에서는 API 문서 화면을 열지 않는다(로그인 없이 API 목록이 보이지 않게)
    app.docs_url = app.redoc_url = app.openapi_url = None

# 모든 HTTP API는 /api 아래에 둔다(프론트 개발 서버가 /api를 백엔드로 프록시)
app.include_router(api_router, prefix="/api")
