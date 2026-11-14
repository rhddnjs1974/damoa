"""FastAPI 진입점. 실행: (backend 폴더에서) python -m uvicorn app.main:app --reload --reload-dir app"""

from fastapi import FastAPI

from app.api import api_router

app = FastAPI(title="Damoa API", version="0.1.0")

# 모든 HTTP API는 /api 아래에 둔다(프론트 개발 서버가 /api를 백엔드로 프록시)
app.include_router(api_router, prefix="/api")
