"""HTTP 라우터 모음. 새 라우터 모듈을 만들면 여기서 include_router로 등록한다."""

from fastapi import APIRouter

from app.api import (
    ai_tools,
    auth,
    courses,
    cron,
    dashboard,
    files,
    health,
    local_folder,
    metrics,
    portfolio,
    search,
    similar,
    sync,
    timeline,
)

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(sync.router)
api_router.include_router(courses.router)
api_router.include_router(files.router)
api_router.include_router(dashboard.router)
api_router.include_router(cron.router)
api_router.include_router(similar.router)
api_router.include_router(search.router)
api_router.include_router(timeline.router)
api_router.include_router(portfolio.router)
api_router.include_router(ai_tools.router)
api_router.include_router(metrics.router)
api_router.include_router(local_folder.router)
