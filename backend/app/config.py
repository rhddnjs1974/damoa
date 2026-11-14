"""앱 설정. backend/.env(없으면 환경변수, 그것도 없으면 기본값)에서 읽는다.

비밀값(토큰·쿠키)은 절대 코드에 적지 말고 backend/.env에만 넣는다(.gitignore 대상).
"""

from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/ 폴더. 어느 위치에서 실행해도 backend/.env를 찾도록 절대 경로로 둔다.
BACKEND_DIR = Path(__file__).resolve().parent.parent

DEFAULT_DATABASE_URL = "sqlite:///./damoa-dev.db"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BACKEND_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # 기본값은 SQLite 파일(설치 없이 바로 실행용). PostgreSQL 예: postgresql+pg8000://damoa:damoa@localhost:5432/damoa
    DATABASE_URL: str = DEFAULT_DATABASE_URL

    # LMS(Canvas) 연동. 프로토타입 한정: 팀원 본인 계정 값만 사용한다.
    CANVAS_BASE_URL: str = "https://eclass3.cau.ac.kr"
    # 주의: 로그·응답·예외 메시지에 그대로 출력하지 말 것
    CANVAS_ACCESS_TOKEN: str | None = None
    CANVAS_SESSION_COOKIE: str | None = None

    # 업로드 파일 저장 위치(로컬 디스크)
    STORAGE_DIR: str = "./storage"

    # LLM 호출. 기본 none = 호출하지 않음
    LLM_PROVIDER: str = "none"
    LLM_MODEL: str | None = None

    @field_validator("DATABASE_URL")
    @classmethod
    def normalize_database_url(cls, value: str) -> str:
        value = value.strip()
        if value == "":
            return DEFAULT_DATABASE_URL
        # postgresql:// 로 적으면 SQLAlchemy가 psycopg2(LGPL, 미설치)를 찾는다 → pg8000으로 바꿔 준다
        for prefix in ("postgresql://", "postgres://"):
            if value.startswith(prefix):
                return "postgresql+pg8000://" + value[len(prefix):]
        # SQLite 상대 경로는 실행 위치가 아니라 backend/ 기준으로 고정한다
        # (저장소 루트에서 서버를 띄우면 빈 DB 파일이 새로 생기는 문제 방지)
        if value.startswith("sqlite:///"):
            path = value[len("sqlite:///"):]
            if path and path != ":memory:" and not path.startswith("/") and not Path(path).is_absolute():
                return "sqlite:///" + (BACKEND_DIR / path).resolve().as_posix()
        return value

    @field_validator("STORAGE_DIR")
    @classmethod
    def absolute_storage_dir(cls, value: str) -> str:
        # SQLite 경로와 같은 이유로 상대 경로는 backend/ 기준
        path = Path(value.strip() or "./storage")
        return str(path if path.is_absolute() else (BACKEND_DIR / path).resolve())

    @field_validator("CANVAS_ACCESS_TOKEN", "CANVAS_SESSION_COOKIE", "LLM_MODEL")
    @classmethod
    def empty_to_none(cls, value: str | None) -> str | None:
        # .env에 "KEY=" 처럼 비워 두면 None으로 취급
        if value is not None and value.strip() == "":
            return None
        return value


settings = Settings()
