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

    # development(기본): 내 PC. production: 배포 서버(SECRET_KEY 필수, 쿠키는 HTTPS 전용)
    APP_ENV: str = "development"

    # 로그인 쿠키 서명과 eClass 토큰 암호화 키를 만드는 비밀값. 배포 서버에서는 반드시 32자 이상으로 넣는다.
    # 바꾸면 모두 로그아웃되고, 저장해 둔 eClass 토큰도 풀 수 없어 다시 넣어야 한다.
    SECRET_KEY: str | None = None
    # 가입 코드. 이 값을 아는 사람만 가입할 수 있다. 비워 두면 가입을 받지 않는다.
    SIGNUP_CODE: str | None = None
    # 11/20 6번 묶음(결정 11): 파일럿 참가자 가입 코드와 가입 상한(정한 값). 이 코드로 가입하면 users.cohort=pilot.
    # 개인정보 안내의 문의 연락처(PRIVACY_CONTACT)가 비어 있으면 파일럿 가입을 받지 않는다(안내를 다 채우기 전에 외부 참가자를 받지 않게)
    PILOT_SIGNUP_CODE: str | None = None
    PILOT_SIGNUP_LIMIT: int = 30
    PRIVACY_CONTACT: str = ""
    SESSION_DAYS: int = 14
    # 하루 1회 자동 동기화(app/api/cron.py). Vercel이 이 값을 Authorization 헤더에 넣어 부른다. 비우면 자동 동기화를 끈다.
    CRON_SECRET: str | None = None

    # 기본값은 SQLite 파일(설치 없이 바로 실행용). PostgreSQL 예: postgresql+pg8000://damoa:damoa@localhost:5432/damoa
    DATABASE_URL: str = DEFAULT_DATABASE_URL

    # LMS(Canvas) 연동. 사용자마다 화면에서 자기 토큰을 넣는다(DB에 암호화 저장).
    CANVAS_BASE_URL: str = "https://eclass3.cau.ac.kr"
    # 내 PC 개발용 예비 값(APP_ENV=development일 때만): 토큰을 넣지 않은 사용자도 이 토큰으로 동기화한다.
    # 주의: 로그·응답·예외 메시지에 그대로 출력하지 말 것
    CANVAS_ACCESS_TOKEN: str | None = None
    CANVAS_SESSION_COOKIE: str | None = None

    # 업로드 파일 저장 위치(로컬 디스크)
    STORAGE_DIR: str = "./storage"

    # LLM 호출. 기본 none = 호출하지 않음. 11/16 결정: anthropic(Claude API) + claude-opus-5-5
    LLM_PROVIDER: str = "none"
    LLM_MODEL: str | None = None
    # Claude API 키. 최재원이 배포 설정에 직접 넣는다(로그·응답에 출력하지 말 것)
    ANTHROPIC_API_KEY: str | None = None
    # AI 호출 상한(11/16 결정): 사용자당 하루 횟수, 서비스 전체 한 달 비용(USD). 넘으면 호출하지 않는다
    AI_DAILY_CALLS: int = 20
    AI_MONTHLY_BUDGET_USD: float = 20.0
    # 11/19 결정 11(파일럿 운영): 한 달 예산 중 시연 몫(USD). 관리자(ADMIN_EMAILS)와 시연 계정이 아닌 사용자는
    # '예산 - 이 값'에 닿으면 막고, 그 둘은 예산 끝까지 쓴다. 0이면 모두 예산 끝까지
    AI_DEMO_RESERVE_USD: float = 5.0
    # 11/26 AI 학습 도구(단어장·순서도·마인드맵·요약본·빈칸·예상문제·교차분석) 켜기. 기본 꺼짐(11/25 팀 회의 결정, 11/26 승인):
    # 끄면 화면의 메뉴·버튼·주소(/tools, /artifacts)를 숨기고 API(/api/ai/*, /api/artifacts*, 검증의 AI 채점)는 404를 준다.
    # 만든 산출물과 코드는 그대로 둔다. 다시 켜려면 AI_TOOLS_ENABLED=true(docs/ai-tools.md 맨 위).
    # 판단 창의 'AI로 과목 찾기'(classify_ai)는 이 값과 상관없이 그대로다
    AI_TOOLS_ENABLED: bool = False
    # 11/20 6번 묶음(후보 23): 확신 낮은 파일만 AI로 과목 찾기. 사용자당 하루 횟수(AI 도구 횟수와 따로, 정한 값)와 모델
    # (단순 분류라 싼 모델). 한 달 예산은 AI_MONTHLY_BUDGET_USD를 AI 도구와 같이 쓴다(app/domain/services/classify_ai.py)
    CLASSIFY_AI_DAILY: int = 30
    CLASSIFY_LLM_MODEL: str = "claude-haiku-5-5"
    # 11/26 파일 처리 단계(docs/enrich.md): 필기 인식·출제 암시·빈칸 추측에 쓰는 모델. 11/26 최재원 결정: 실제 파일로 Opus 5.5,
    # Sonnet 5.5, Haiku 5.5를 비교한 뒤 정한다(scripts/compare_enrich_models.py). 그때까지 이 값 하나로 바꾼다
    ENRICH_LLM_MODEL: str = "claude-opus-5-5"
    # 12/9 슬라이드 묶음 해설(가장 많이 드는 단계)의 모델. 비우면 ENRICH_LLM_MODEL. 지도·계획·교수님 강조는 그대로
    # ENRICH_LLM_MODEL. 12/9 최재원 결정(추천을 따름): cg04 59쪽 실측 비교(docs/slides.md)로 Haiku 5.5
    SLIDES_WRITE_LLM_MODEL: str | None = "claude-haiku-5-5"
    # 사용자당 하루 처리 호출 수(필기 인식은 쪽 묶음 하나가 한 번, 정한 값). 한 달 예산은 AI_MONTHLY_BUDGET_USD를 같이 쓴다
    ENRICH_DAILY: int = 40
    ENRICH_MAX_PAGES: int = 40  # 필기 인식으로 읽는 PDF 앞쪽 상한(정한 값)
    # 12/5 통합 노트 하루 부름 수(처음 쓰기 묶음, 자료 더하기, AI와 고치기 모두. 파일 처리와 따로 센다, 정한 값).
    # 12/5 팀 회의 '비용 걱정 덜 하기, 사용성이 중요'. 한 달 예산은 AI_MONTHLY_BUDGET_USD를 같이 쓴다
    NOTES_DAILY: int = 150

    # 11/19 결정 11: 1인 저장 상한(바이트). 내가 올린 실물 파일(옛 판·백업본 포함) 크기 합. 넘으면 올리기를 거절한다
    STORAGE_LIMIT_BYTES: int = 200 * 1024 * 1024
    # 11/20 6번 묶음(후보 21): 요금 안내 시안(결제 없음). JSON 목록, 비우면 app/domain/services/pricing.py DEFAULT_PLANS
    PRICE_PLANS: str = ""

    # 지표 화면을 볼 수 있는 사람(쉼표로 구분한 이메일). 11/16 결정: 지표 화면은 관리자만
    ADMIN_EMAILS: str = ""
    # Amplitude 브라우저 키(공개 키라 화면에 내려 줌, 11/16 결정: EU 서버). 비우면 사용 통계를 보내지 않는다
    AMPLITUDE_API_KEY: str | None = None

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

    @property
    def is_production(self) -> bool:
        """배포 서버인지. Vercel에서 돌면(VERCEL 환경변수) APP_ENV를 빠뜨려도 production으로 본다
        (검토에서 찾음: 빠뜨리면 저장소에 공개된 개발용 비밀값으로 쿠키를 서명하게 됨)."""
        import os

        return self.APP_ENV.strip().lower() == "production" or bool(os.environ.get("VERCEL"))

    @property
    def admin_emails(self) -> frozenset[str]:
        return frozenset(e.strip().lower() for e in self.ADMIN_EMAILS.split(",") if e.strip())

    @field_validator("CANVAS_ACCESS_TOKEN", "CANVAS_SESSION_COOKIE", "LLM_MODEL", "SECRET_KEY", "SIGNUP_CODE", "PILOT_SIGNUP_CODE", "CRON_SECRET",
                     "ANTHROPIC_API_KEY", "AMPLITUDE_API_KEY")
    @classmethod
    def empty_to_none(cls, value: str | None) -> str | None:
        # .env에 "KEY=" 처럼 비워 두면 None으로 취급
        if value is not None and value.strip() == "":
            return None
        return value


settings = Settings()
