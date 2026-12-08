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

# 11/19 홈 달력 일정(4번 묶음). 다른 갈래와 겹치지 않게 끝에 덧붙인다
from app.api import calendar  # noqa: E402

api_router.include_router(calendar.router)

# 11/20 6번 묶음: 계정 관리(개인정보 안내·동의, 비밀번호, 탈퇴, eClass 데이터 지우기). 끝에 덧붙인다
from app.api import account  # noqa: E402

api_router.include_router(account.router)
# 11/20 6번 묶음: 지표 범위·파일럿 현황·M1(관리자 지표), 팀원의 M1 사람 확인 입력
from app.api import metrics_pilot, sync_verify  # noqa: E402

api_router.include_router(metrics_pilot.router)
api_router.include_router(sync_verify.router)
# 11/20 6번 묶음: 앱 안 의견 보내기(후보 19), 요금 안내 시안과 가격 반응(후보 21)
from app.api import feedback, pricing  # noqa: E402

api_router.include_router(feedback.router)
api_router.include_router(pricing.router)
# 11/20 파일럿 탐색 실험 과제(6번 묶음 후보 4). 끝에 덧붙인다
from app.api import search_tasks  # noqa: E402

api_router.include_router(search_tasks.router)
# 11/26 파일 처리 단계(필기 인식, 녹음 전사본·출제 암시, 연관 자료). 끝에 덧붙인다
from app.api import enrich  # noqa: E402

api_router.include_router(enrich.router)
# 11/20 사람 검증(6번 묶음, 결정 9). 끝에 덧붙인다
from app.api import verification  # noqa: E402

api_router.include_router(verification.router)
# 11/20 6번 묶음: 확신 낮은 파일만 AI로 과목 찾기(후보 23). 다른 갈래와 겹치지 않게 끝에 덧붙인다
from app.api import classify_ai  # noqa: E402

api_router.include_router(classify_ai.router)
# 11/29 모음(11/28 팀 회의). 끝에 덧붙인다
from app.api import collections  # noqa: E402

api_router.include_router(collections.router)

# 11/28 팀 회의: 외부 AI에 넣을 자료 글 내보내기(docs/text-export.md). 끝에 덧붙인다
from app.api import text_export  # noqa: E402

api_router.include_router(text_export.router)

# 11/28 팀 회의: 분류 안 된 파일 묶음을 '새 프로젝트로 만들까요?' 제안. 끝에 덧붙인다
from app.api import group_suggest  # noqa: E402

api_router.include_router(group_suggest.router)

from app.api import course_notes  # noqa: E402  (12/4 통합 노트)

api_router.include_router(course_notes.router)

from app.api import exam_prep  # noqa: E402  (12/7 시험 대비 화면)

api_router.include_router(exam_prep.router)
from app.api import slides  # noqa: E402  (12/8 슬라이드별 보기)

api_router.include_router(slides.router)
