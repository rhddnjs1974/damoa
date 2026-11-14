"""HTTP 라우터 모음. 새 라우터 모듈을 만들면 여기서 include_router로 등록한다."""

from fastapi import APIRouter

from app.api import courses, files, health, sync

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(sync.router)
api_router.include_router(courses.router)
api_router.include_router(files.router)
