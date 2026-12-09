"""12/11 최종 시연용 합성 데이터 계정을 만든다(자체 구현).

11/19 결정(최재원): 시연 계정은 운영 서버에 합성 데이터로 두고, 화면에서 '시연용 합성 데이터'임을 알 수 있게 한다.
실제 개인정보(실명, 학번, 실제 점수, 실제 제출물)는 넣지 않는다. 모든 내용은 이 파일에 적힌 가상의 값이다.

하는 일
- 정한 이메일의 시연 계정을 만들거나, 이미 있으면 그 계정의 데이터를 모두 지우고 같은 상태로 다시 만든다
  (여러 번 돌려도 같은 결과. 리허설마다 되돌리기). 사용자 행(id)은 그대로 둔다.
- 다른 사용자의 행은 읽지도 고치지도 않는다. 그 이메일을 시연 계정이 아닌 사람이 쓰고 있으면 아무것도 하지 않고 멈춘다
  (표시 이름이 DEMO_DISPLAY_NAME인 계정만 시연 계정으로 본다).
- 남기는 것: AI 호출 비용 기록(ai_usage_logs)은 서비스 전체 한 달 상한 계산에 쓰이므로 지우지 않는다.
- 이메일·비밀번호는 인자나 환경변수로 받고 출력하지 않는다. 비밀번호는 앱과 같은 scrypt 해시로만 저장한다.

넣는 것(자세한 목록은 docs/demo.md)
- 학기 4개(2021년 1학기, 2022년 여름학기, 2025-1, 2026년 2학기)와 과목 12개(학기 없는 과목 1개 포함).
  과목 이름은 교육과정표(backend/app/data/curriculum.json)의 이름을 써서 '연관된 지난 과목'이 뜬다.
- 과제·제출·점수, eClass 제출 파일(본문 글자만, 원본 없음), 주차 모듈·항목, 동기화 기록 1개.
- 내가 올린 필기 8개(과목·주차 정해짐, 본문 있음)와 그중 유사 파일 2쌍(앱의 유사 파일 찾기로 만듦).
- AI 산출물 5개(단어장, 순서도, 마인드맵, 요약본, 빈칸·예상문제). LLM을 부르지 않고 합성 내용을 결과 꼴 그대로 넣는다.
- 포트폴리오 프로젝트 2개, 수상·자격·어학 각 1개, 공개 프로필(켜짐).

실물 파일(내가 올린 필기)
- local: 앱과 같은 규칙으로 STORAGE_DIR/uploads/에 쓴다(내 PC·로컬 DB).
- none: 실물 없이 본문 글자만 넣는다(storage_key 없음 → 화면의 미리보기는 되고 '원본 열기'는 없음).
  배포 서버는 실물을 Vercel Blob에 두는데, 이 스크립트는 네트워크로 Blob에 올리지 않으므로 운영·스테이징 DB에는 none을 쓴다.
- auto(기본): 로컬 DB(SQLite, localhost)이고 Blob 설정이 없으면 local, 아니면 none.

사용 (저장소 루트에서, PowerShell)
  $env:DEMO_EMAIL = "시연 계정 이메일"; $env:DEMO_PASSWORD = "8자 이상 비밀번호"
  backend\\.venv\\Scripts\\python.exe scripts\\seed_demo.py                      # backend/.env의 DATABASE_URL
  backend\\.venv\\Scripts\\python.exe scripts\\seed_demo.py --database-url sqlite:///./demo.db
  backend\\.venv\\Scripts\\python.exe scripts\\seed_demo.py --dry-run             # 넣어 보고 되돌림(바뀌는 것 없음)
원격 DB(운영·스테이징)에 쓸 때는 --yes가 있어야 한다(docs/demo.md '운영에 넣을 때').
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import sys
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
BACKEND_DIR = SCRIPTS_DIR.parent / "backend"
for _p in (BACKEND_DIR, SCRIPTS_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import sqlalchemy as sa  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.config import Settings, settings  # noqa: E402
from app.domain.models import (  # noqa: E402
    AiUsageLog,
    Artifact,
    ArtifactKind,
    Assignment,
    ClassificationEvent,
    ConnectionStatus,
    Course,
    CourseKind,
    CourseModule,
    CourseRelation,
    EventLog,
    File,
    FileOrigin,
    FileText,
    LmsConnection,
    LmsProvider,
    ModuleItem,
    ModuleItemKind,
    ProfileItem,
    ProfileItemKind,
    Project,
    ProjectFile,
    ProjectKind,
    ProjectLink,
    ProjectStatus,
    PublicProfile,
    QuizAttempt,
    QuizMethod,
    SearchEvent,
    Season,
    SimilarPair,
    Source,
    Submission,
    SubmissionFile,
    SubmissionState,
    SyncRun,
    SyncStatus,
    Term,
    User,
    UserCohort,
    VocabCard,
)
from app.domain.normalize import split_section, term_sort_key  # noqa: E402
from make_demo_files import render  # noqa: E402

__all__ = ["DEMO_DISPLAY_NAME", "DEFAULT_SLUG", "SeedError", "SeedReport", "demo_row_counts", "run_seed", "wipe_demo_data"]

DEMO_DISPLAY_NAME = "시연(합성 데이터)"  # 이 이름인 계정만 시연 계정으로 보고 지우고 다시 만든다
DEFAULT_SLUG = "damoa-demo"
SYNTHETIC_MODEL = "시연용 합성 데이터, AI 호출 없음"  # 산출물 화면의 'AI가 만듦(…)' 자리에 보인다
SYNTHETIC_NOTE = "시연용 합성 데이터입니다. AI를 부르지 않고 미리 적어 넣은 내용입니다."
EXT = "demo-"  # 합성 행의 external_id 앞머리(실제 eClass id와 겹치지 않게)
KST = timezone(timedelta(hours=9))
MIN_PASSWORD = 8
_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{1,63}$")
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


class SeedError(Exception):
    """사용자에게 그대로 보여 줄 한국어 메시지(비밀값 없음)."""


# ===========================================================================
# 합성 데이터 정의(모두 가상의 값)
# ===========================================================================


@dataclass(frozen=True)
class TermSpec:
    key: str
    name: str  # eClass 원문처럼 섞인 꼴("2025-1", "2022년 여름학기")
    year: int
    season: Season
    start: date


TERMS = (
    TermSpec("t2021-1", "2021년 1학기", 2021, Season.SPRING, date(2021, 3, 1)),
    TermSpec("t2022-s", "2022년 여름학기", 2022, Season.SUMMER, date(2022, 6, 20)),
    TermSpec("t2025-1", "2025-1", 2025, Season.SPRING, date(2025, 3, 1)),
    TermSpec("t2026-2", "2026년 2학기", 2026, Season.FALL, date(2026, 9, 1)),
)
CURRENT_TERM = "t2026-2"


@dataclass(frozen=True)
class SubFileSpec:
    """eClass에 낸 첨부(원본은 저장하지 않고 동기화 때 뽑은 본문 글자만. 앱의 실제 동작과 같음)."""

    name: str
    size: int
    text: str | None = None  # None이면 본문 없음(코드·압축: 열 때 eClass에서 받아야 함)
    method: str = "pdf"


@dataclass(frozen=True)
class AssignmentSpec:
    key: str
    title: str
    points: float | None
    state: SubmissionState
    due_on: date | None = None  # 지난 학기: 정해진 날짜
    due_in_days: int | None = None  # 이번 학기: 오늘(한국 날짜)에서 며칠 뒤(음수면 지난 날)
    score: float | None = None
    files: tuple[SubFileSpec, ...] = ()
    description: str | None = None
    late: bool = False
    missing: bool = False
    types: tuple[str, ...] = ("online_upload",)
    this_week: bool = False  # 지난 마감이어도 이번 주(월요일부터) 안에 오게(홈의 '이번 주 과제'에 낸 것이 늘 하나 있게)


@dataclass(frozen=True)
class CourseSpec:
    key: str
    term: str | None
    name: str
    state: str | None = "completed"
    code_same: bool = True  # course_code = name(eClass가 코드를 주는 보통 과목)
    weeks: tuple[tuple[int, str], ...] = ()  # (주차, 주제) → 'N주차' 모듈과 항목
    assignments: tuple[AssignmentSpec, ...] = ()


def _p(text: str) -> str:
    return f"<p>{text}</p>"


def _weeks(*topics: str) -> tuple[tuple[int, str], ...]:
    return tuple((i, t) for i, t in enumerate(topics, 1))


COURSES: tuple[CourseSpec, ...] = (
    # ---- 2021년 1학기 ----
    # 선형대수학은 frontend/e2e/timeline.spec.ts의 합성 데이터 시험(E2E_TIMELINE_SEEDED)이 보는 모양 그대로다
    CourseSpec("linalg", "t2021-1", "선형대수학 03분반", assignments=(
        AssignmentSpec("linalg-a1", "행렬 곱 과제", 20, SubmissionState.GRADED, due_on=date(2021, 4, 1), score=18,
                       files=(SubFileSpec("행렬곱_보고서.pdf", 182_400,
                                          "행렬 A와 B의 곱을 구하고, 곱셈의 결합법칙 (AB)C = A(BC)가 성립하는지 3x3 예제로 확인하였다. "
                                          "교환법칙 AB = BA는 일반적으로 성립하지 않으며, 두 행렬이 대각행렬일 때처럼 특별한 경우에만 성립한다. "
                                          "전치행렬의 성질 (AB)^T = B^T A^T도 같은 예제로 계산해 보았다."),)),
        AssignmentSpec("linalg-a2", "고유값 실습", 10, SubmissionState.SUBMITTED, due_on=date(2021, 5, 1),
                       files=(SubFileSpec("eigen.cpp", 2_140, None, "none"),)),
        AssignmentSpec("linalg-a3", "기말 보고서", 30, SubmissionState.UNSUBMITTED, due_on=date(2021, 6, 1), missing=True),
    )),
    CourseSpec("prog", "t2021-1", "기초컴퓨터프로그래밍 02분반",
               weeks=((1, "C 언어 시작하기"), (4, "조건문과 반복문"), (7, "배열과 문자열"), (10, "함수와 포인터")),
               assignments=(
                   AssignmentSpec("prog-a1", "과제 1: 구구단 출력", 10, SubmissionState.GRADED, due_on=date(2021, 3, 26), score=10),
                   AssignmentSpec("prog-a2", "과제 2: 성적 처리 프로그램", 20, SubmissionState.GRADED, due_on=date(2021, 5, 14), score=17,
                                  files=(SubFileSpec("성적처리_보고서.pdf", 96_300,
                                                     "학생 다섯 명의 점수를 배열에 입력받아 평균, 최고점, 최저점을 구하는 C 프로그램을 작성하였다. "
                                                     "점수를 학점으로 바꾸는 부분은 if-else 문으로, 반복 입력은 for 문으로 구현하였다. "
                                                     "실행 결과 화면과 함께 잘못된 입력(음수, 100 초과)을 처리하는 방법을 정리하였다."),)),
               )),
    CourseSpec("safety", "t2021-1", "2021 온라인 안전교육"),  # 비교과(분반 없음)
    # ---- 2022년 여름학기 ----
    CourseSpec("stat", "t2022-s", "확률과통계 01분반",
               weeks=((1, "확률의 기초"), (2, "확률변수와 확률분포"), (4, "표본분포와 추정")),
               assignments=(
                   AssignmentSpec("stat-a1", "과제 1: 확률분포 문제 풀이", 10, SubmissionState.GRADED, due_on=date(2022, 7, 8), score=9,
                                  files=(SubFileSpec("확률분포_풀이.pdf", 74_900,
                                                     "이항분포 B(10, 0.3)에서 X가 3 이하일 확률과 기댓값 np = 3, 분산 np(1-p) = 2.1을 구하였다. "
                                                     "포아송분포로 근사한 값과 비교하고, 정규분포 근사에서 연속성 수정을 적용하였다."),)),
               )),
    # ---- 2025년 1학기 ----
    CourseSpec("ds", "t2025-1", "자료구조 01분반",
               weeks=((1, "자료구조 개요와 배열"), (2, "연결 리스트"), (3, "스택과 큐"), (5, "트리와 이진 탐색 트리"),
                      (9, "힙과 우선순위 큐"), (11, "그래프 기초")),
               assignments=(
                   AssignmentSpec("ds-a1", "과제 1: 연결 리스트 구현", 20, SubmissionState.GRADED, due_on=date(2025, 3, 28), score=19,
                                  files=(SubFileSpec("연결리스트_구현_보고서.pdf", 241_500,
                                                     "단일 연결 리스트와 이중 연결 리스트를 구현하고 삽입, 삭제, 탐색 연산의 시간 복잡도를 비교하였다. "
                                                     "머리 노드(dummy head)를 두면 맨 앞 삽입과 삭제를 따로 처리하지 않아도 된다. "
                                                     "배열과 비교하면 임의 접근은 O(n)으로 느리지만 중간 삽입은 노드를 찾은 뒤 O(1)이다."),)),
                   AssignmentSpec("ds-a2", "과제 2: 이진 탐색 트리", 20, SubmissionState.GRADED, due_on=date(2025, 5, 2), score=18,
                                  files=(SubFileSpec("이진탐색트리_보고서.docx", 58_200,
                                                     "이진 탐색 트리의 삽입, 삭제, 중위 순회를 구현하였다. 자식이 둘인 노드를 지울 때는 "
                                                     "오른쪽 서브트리의 가장 작은 노드로 바꾼다. 정렬된 순서로 넣으면 트리가 한쪽으로 기울어 "
                                                     "탐색이 O(n)이 되는 것을 실험으로 확인하였다.", "docx"),)),
                   AssignmentSpec("ds-a3", "과제 3: 힙 정렬 비교 실험", 20, SubmissionState.GRADED, due_on=date(2025, 5, 30), score=20),
               )),
    CourseSpec("os", "t2025-1", "운영체제 01분반",
               weeks=((1, "운영체제 개요"), (3, "프로세스와 스레드"), (5, "CPU 스케줄링"), (7, "동기화와 세마포어"),
                      (10, "가상 메모리"), (12, "파일 시스템")),
               assignments=(
                   AssignmentSpec("os-a1", "과제 1: CPU 스케줄링 시뮬레이션", 30, SubmissionState.GRADED, due_on=date(2025, 4, 11), score=26,
                                  files=(SubFileSpec("CPU스케줄링_보고서.pdf", 133_700,
                                                     "FCFS, SJF, 라운드 로빈 스케줄링을 시뮬레이션하고 평균 대기 시간과 반환 시간을 비교하였다. "
                                                     "타임 퀀텀이 너무 작으면 문맥 교환 비용이 커지고, 너무 크면 FCFS와 같아진다."),)),
                   AssignmentSpec("os-a2", "과제 2: 생산자-소비자 문제", 30, SubmissionState.GRADED, due_on=date(2025, 5, 23), score=27,
                                  late=True, files=(SubFileSpec("세마포어_실습.zip", 18_400, None, "none"),)),
               )),
    CourseSpec("db", "t2025-1", "데이터베이스 02분반",
               weeks=((1, "데이터베이스 개요"), (3, "E-R 모델"), (5, "관계 모델과 SQL 기초"), (9, "SQL 질의 작성")),
               assignments=(
                   AssignmentSpec("db-a1", "과제 1: ERD 설계", 20, SubmissionState.GRADED, due_on=date(2025, 4, 18), score=17,
                                  files=(SubFileSpec("ERD_설계_보고서.pdf", 88_100,
                                                     "도서관 대출 시스템의 개체(회원, 도서, 대출)와 관계를 E-R 다이어그램으로 설계하였다. "
                                                     "대출은 회원과 도서 사이의 다대다 관계라서 별도 관계 테이블로 바꾸었다."),)),
                   AssignmentSpec("db-a2", "과제 2: SQL 질의 작성", 20, SubmissionState.GRADED, due_on=date(2025, 5, 16), score=19),
               )),
    # ---- 2026년 2학기(이번 학기) ----
    CourseSpec("algo", CURRENT_TERM, "알고리즘 01분반", state="available",
               weeks=_weeks("알고리즘 개요와 점근 표기법", "재귀와 점화식, 마스터 정리", "분할 정복: 병합 정렬과 퀵 정렬",
                            "힙 정렬과 우선순위 큐", "선형 시간 정렬: 계수 정렬, 기수 정렬", "이진 탐색 트리와 균형 트리",
                            "해시 테이블", "중간고사", "탐욕 알고리즘: 활동 선택, 허프만 부호",
                            "동적 계획법 1: 막대 자르기, 행렬 연쇄 곱셈", "동적 계획법 2: 최장 공통 부분 수열, 배낭 문제",
                            "그래프 표현과 탐색: BFS, DFS", "최단 경로: 다익스트라, 벨만-포드", "최소 신장 트리: 크루스칼, 프림",
                            "NP 완전성 개요", "기말고사"),
               assignments=(
                   AssignmentSpec("algo-a1", "과제 1: 정렬 알고리즘 성능 비교", 20, SubmissionState.GRADED, due_in_days=-49, score=18,
                                  description=_p("병합 정렬, 퀵 정렬, 힙 정렬을 구현하고 입력 크기별 실행 시간을 비교하는 보고서를 제출하세요."),
                                  files=(SubFileSpec("정렬비교_보고서.pdf", 154_000,
                                                     "병합 정렬, 퀵 정렬, 힙 정렬을 구현해 입력 크기 1만에서 100만까지 실행 시간을 재었다. "
                                                     "평균적으로 퀵 정렬이 가장 빨랐지만 이미 정렬된 입력에서는 피벗 선택 때문에 O(n^2)로 느려졌다. "
                                                     "무작위 피벗을 쓰면 이 문제가 사라졌다."),)),
                   AssignmentSpec("algo-a2", "과제 2: 동적 계획법 문제 풀이", 20, SubmissionState.SUBMITTED, due_in_days=-2,
                                  this_week=True,
                                  description=_p("막대 자르기와 최장 공통 부분 수열 문제를 점화식과 표로 풀어 제출하세요."),
                                  files=(SubFileSpec("동적계획법_풀이.pdf", 67_300,
                                                     "막대 자르기 문제의 점화식 r(n) = max(p(i) + r(n-i))를 세우고 길이 8까지 표를 채웠다. "
                                                     "최장 공통 부분 수열은 두 문자열 ABCBDAB와 BDCABA로 표를 만들어 길이 4를 얻었다."),)),
                   AssignmentSpec("algo-a3", "과제 3: 그래프 탐색 구현", 20, SubmissionState.UNSUBMITTED, due_in_days=2,
                                  description=_p("인접 리스트로 그래프를 만들고 BFS와 DFS 방문 순서를 출력하는 프로그램을 제출하세요.")),
                   AssignmentSpec("algo-a4", "퀴즈: 최단 경로", 10, SubmissionState.UNSUBMITTED, due_in_days=6,
                                  description=_p("다익스트라와 벨만-포드 알고리즘에 관한 온라인 퀴즈입니다."), types=("online_quiz",)),
               )),
    CourseSpec("numer", CURRENT_TERM, "수치해석 01분반", state="available",
               weeks=_weeks("수치해석 개요와 오차", "부동소수점 표현과 반올림 오차", "비선형 방정식의 근: 이분법", "고정점 반복법",
                            "뉴턴-랩슨법과 할선법", "연립일차방정식: 가우스 소거법", "LU 분해와 피벗팅", "중간고사",
                            "반복법: 야코비, 가우스-자이델", "보간법: 라그랑주, 뉴턴 다항식", "스플라인 보간", "최소제곱 근사",
                            "수치 미분", "수치 적분: 사다리꼴, 심프슨 공식", "상미분방정식: 오일러법, 룽게-쿠타법", "기말고사"),
               assignments=(
                   AssignmentSpec("numer-a1", "과제 1: 이분법과 뉴턴법 구현", 20, SubmissionState.GRADED, due_in_days=-56, score=17,
                                  description=_p("이분법과 뉴턴-랩슨법으로 x^3 - 2x - 5 = 0의 근을 구하고 반복 횟수를 비교하세요."),
                                  files=(SubFileSpec("근찾기_구현_결과.pdf", 71_800,
                                                     "x^3 - 2x - 5 = 0의 근을 이분법은 구간 [2, 3]에서 20번, 뉴턴-랩슨법은 초기값 2에서 4번 반복해 "
                                                     "허용 오차 1e-6 안에 구하였다. 뉴턴법의 2차 수렴을 오차 표로 확인하였다."),)),
                   AssignmentSpec("numer-a2", "과제 2: LU 분해 실습", 20, SubmissionState.GRADED, due_in_days=-20, score=19,
                                  description=_p("부분 피벗팅을 쓰는 LU 분해를 구현하고 4x4 연립방정식을 푸세요."),
                                  files=(SubFileSpec("LU분해_실습.pdf", 63_500,
                                                     "부분 피벗팅을 쓰는 LU 분해로 4x4 연립방정식을 풀었다. 피벗이 0에 가까울 때 행을 바꾸지 않으면 "
                                                     "반올림 오차가 크게 늘어나는 것을 확인하였다."),)),
                   AssignmentSpec("numer-a3", "과제 3: 스플라인 보간", 20, SubmissionState.UNSUBMITTED, due_in_days=0,
                                  description=_p("주어진 다섯 점을 지나는 3차 스플라인을 구하고 라그랑주 보간과 그래프로 비교하세요.")),
               )),
    CourseSpec("dbsys", CURRENT_TERM, "데이터베이스시스템 01분반", state="available",
               weeks=_weeks("데이터베이스 시스템 개요", "관계 데이터 모델", "관계 대수", "SQL 기초: SELECT, JOIN",
                            "SQL 심화: 부분 질의, 집계", "E-R 모델링", "함수 종속성", "중간고사", "정규화: 1NF, 2NF, 3NF, BCNF",
                            "저장 구조와 인덱스: B+ 트리", "질의 처리와 최적화", "트랜잭션과 ACID", "동시성 제어: 2단계 잠금",
                            "회복 기법: 로그, 체크포인트", "분산 데이터베이스와 NoSQL", "기말고사"),
               assignments=(
                   AssignmentSpec("dbsys-a1", "SQL 실습 1", 10, SubmissionState.GRADED, due_in_days=-63, score=10,
                                  description=_p("수강 신청 예제 데이터베이스에서 JOIN과 GROUP BY를 쓰는 질의 다섯 개를 작성하세요."),
                                  files=(SubFileSpec("SQL_실습1_결과.pdf", 45_200,
                                                     "학생, 과목, 수강 테이블을 JOIN해 과목별 수강 인원과 평균 점수를 GROUP BY로 구하였다. "
                                                     "수강생이 없는 과목도 보이도록 LEFT OUTER JOIN을 썼다."),)),
                   AssignmentSpec("dbsys-a2", "정규화 과제", 20, SubmissionState.UNSUBMITTED, due_in_days=1,
                                  description=_p("주어진 릴레이션의 함수 종속성을 찾고 BCNF까지 분해한 과정을 제출하세요.")),
                   AssignmentSpec("dbsys-a3", "팀 프로젝트 중간 보고서", 30, SubmissionState.UNSUBMITTED, due_in_days=4,
                                  description=_p("팀 프로젝트의 스키마 설계와 인덱스 계획을 담은 중간 보고서를 제출하세요.")),
               )),
    CourseSpec("ml", CURRENT_TERM, "머신러닝 01분반", state="available",
               weeks=_weeks("머신러닝 개요: 지도 학습과 비지도 학습", "선형 회귀와 비용 함수", "경사 하강법", "로지스틱 회귀와 분류",
                            "과적합과 정규화", "모델 평가: 교차 검증, 정밀도와 재현율", "결정 트리와 앙상블", "중간고사",
                            "서포트 벡터 머신", "k-평균 군집화", "주성분 분석(PCA)", "신경망과 역전파", "합성곱 신경망",
                            "순환 신경망", "머신러닝 프로젝트 발표", "기말고사"),
               assignments=(
                   AssignmentSpec("ml-a1", "실습 1: 선형 회귀", 10, SubmissionState.GRADED, due_in_days=-42, score=9,
                                  description=_p("주택 가격 예제 데이터로 선형 회귀 모델을 학습하고 평균 제곱 오차를 보고하세요."),
                                  files=(SubFileSpec("선형회귀_실습.pdf", 52_600,
                                                     "주택 면적으로 가격을 예측하는 선형 회귀를 정규 방정식과 경사 하강법으로 각각 학습해 "
                                                     "같은 가중치가 나오는 것을 확인하였다. 학습률 0.1에서 200 에폭 만에 수렴하였다."),)),
                   AssignmentSpec("ml-a2", "퀴즈 2: 모델 평가", 10, SubmissionState.UNSUBMITTED, due_in_days=-3, missing=True,
                                  description=_p("교차 검증과 정밀도, 재현율에 관한 온라인 퀴즈입니다."), types=("online_quiz",)),
                   AssignmentSpec("ml-a3", "실습 3: k-평균 군집화", 10, SubmissionState.UNSUBMITTED, due_in_days=5,
                                  description=_p("k-평균 군집화를 구현하고 k를 2부터 6까지 바꾸며 엘보 방법으로 k를 고르세요.")),
               )),
    # ---- 학기 없는 과목: 기간이 지나 eClass가 과목 번호만 주는 과목 ----
    CourseSpec("locked", None, "과목 48213", state=None, code_same=False),
)

# 선형대수학의 주차 항목(시험 E2E_TIMELINE_SEEDED가 'eClass에서 열기' 주소 끝을 본다)
LINALG_ITEM_PATH = "/courses/demo-linalg/modules/items/1"


@dataclass(frozen=True)
class NoteSpec:
    """내가 올린 필기(USER_UPLOAD). 실물은 make_demo_files.render로 만든 바이트, 본문은 앱의 추출 함수로 뽑는다."""

    key: str
    course: str
    week: int
    filename: str
    kind: str  # txt / md / docx / pdf
    paragraphs: tuple[str, ...]
    days_after: int = 0  # 같은 주의 다른 판은 며칠 뒤에 고친 것으로(정리함에서 어느 쪽이 최신인지 보이게)


_DIJKSTRA_V1 = (
    "다익스트라 알고리즘 정리",
    "음수 가중치가 없는 그래프에서 한 출발점으로부터 모든 정점까지의 최단 경로를 구한다.",
    "초기화: 출발점의 거리 dist는 0, 나머지 정점은 무한대로 둔다.",
    "우선순위 큐에서 dist가 가장 작은 정점 u를 꺼내 거리를 확정한다.",
    "u의 인접 정점 v마다 간선 완화: dist[v] > dist[u] + w(u, v)이면 dist[v]를 갱신하고 이전 정점을 u로 적는다.",
    "큐가 빌 때까지 반복한다.",
    "시간 복잡도: 이진 힙을 쓰면 O((V + E) log V), 배열을 쓰면 O(V^2).",
    "음수 간선이 있으면 벨만-포드 알고리즘을 쓴다. 모든 간선을 V - 1번 완화하며 O(VE)이고 음수 사이클도 찾는다.",
    "예제: A-B 4, A-C 2, C-B 1, B-D 5, C-D 8이면 A에서 D까지 최단 거리는 8이다.",
)
_DIJKSTRA_V2 = _DIJKSTRA_V1[:-1] + (
    "예제: A-B 4, A-C 2, C-B 1, B-D 5, C-D 8이면 A에서 D까지 최단 경로는 A, C, B, D이고 거리는 2 + 1 + 5 = 8이다.",
    "정당성의 핵심: 가중치가 음수가 아니므로 큐에서 꺼낸 정점의 dist는 더 줄어들지 않는다.",
    "모든 정점 쌍의 최단 경로는 플로이드-워셜 알고리즘(동적 계획법, O(V^3))으로 구한다.",
)
_NORMAL_V1 = (
    "정규화 요약",
    "목적: 중복을 줄여 삽입 이상, 삭제 이상, 갱신 이상을 막는다.",
    "제1정규형(1NF): 모든 속성 값이 더 나눌 수 없는 원자값이다.",
    "제2정규형(2NF): 1NF이고 부분 함수 종속을 없앤다. 기본키가 아닌 속성은 기본키 전체에 완전 함수 종속이다.",
    "제3정규형(3NF): 2NF이고 이행적 함수 종속을 없앤다.",
    "BCNF: 모든 결정자가 후보 키다. 3NF보다 강한 조건이다.",
    "제4정규형은 다치 종속, 제5정규형은 조인 종속을 다룬다.",
    "분해 원칙: 무손실 조인과 종속성 보존. BCNF로 분해하면 종속성 보존을 못 할 때가 있다.",
    "반정규화: 조회 성능을 위해 일부러 중복을 허용하기도 한다.",
)
_NORMAL_V2 = _NORMAL_V1 + (
    "예시: 학생(학번, 이름, 학과, 학과장)에서 학과 -> 학과장은 이행적 종속이므로 학생(학번, 이름, 학과)와 학과(학과, 학과장)로 나눈다.",
    "시험 범위: 9주차 정규화 전체와 7주차 함수 종속성의 암스트롱 공리.",
)

NOTES: tuple[NoteSpec, ...] = (
    NoteSpec("algo-dp", "algo", 10, "10주차_동적계획법_필기.txt", "txt", (
        "10주차 필기 - 동적 계획법",
        "동적 계획법(DP)은 큰 문제를 겹치는 작은 문제로 나누고, 작은 문제의 답을 표에 저장해 다시 쓰는 설계 방법이다.",
        "쓸 수 있는 조건 두 가지: 최적 부분 구조, 중복되는 부분 문제.",
        "하향식은 재귀 + 메모이제이션, 상향식은 작은 문제부터 표를 채운다.",
        "막대 자르기: r(n) = max(p(i) + r(n - i)), 1 <= i <= n. 상향식으로 O(n^2).",
        "행렬 연쇄 곱셈: m[i][j] = min(m[i][k] + m[k+1][j] + p(i-1) p(k) p(j)). O(n^3).",
        "피보나치를 그냥 재귀로 풀면 O(2^n)이지만 메모이제이션을 하면 O(n)이다.",
        "분할 정복과의 차이: 부분 문제가 겹치면 동적 계획법, 겹치지 않으면 분할 정복.",
        "설계 순서: 최적해의 구조 파악 -> 점화식 -> 값 계산 -> 해 구성.",
    )),
    NoteSpec("algo-dijkstra-v1", "algo", 13, "다익스트라_정리.txt", "txt", _DIJKSTRA_V1),
    NoteSpec("algo-dijkstra-v2", "algo", 13, "다익스트라_정리_수정본.txt", "txt", _DIJKSTRA_V2, days_after=2),
    NoteSpec("numer-root", "numer", 4, "이분법_고정점반복_필기.md", "md", (
        "# 3~4주차 필기: 이분법과 고정점 반복법",
        "이분법: 연속 함수 f에서 f(a) f(b) < 0이면 중간값 정리에 따라 [a, b]에 근이 있다.",
        "중점 c = (a + b) / 2에서 f(c)의 부호를 보고 근이 있는 쪽 절반을 남긴다.",
        "n번 반복한 뒤 오차는 (b - a) / 2^n 이하다. 허용 오차를 주면 필요한 반복 횟수를 미리 계산할 수 있다.",
        "고정점 반복법: f(x) = 0을 x = g(x) 꼴로 바꾸고 x(k+1) = g(x(k))를 반복한다.",
        "수렴 조건: 근 근처에서 |g'(x)| < 1. 이 값이 작을수록 빨리 수렴한다.",
        "예: x^3 + 4x^2 - 10 = 0에서 g(x) = sqrt(10 / (x + 4))는 수렴하고, g(x) = x - x^3 - 4x^2 + 10은 발산한다.",
        "오차: 절대 오차 |x - x*|, 상대 오차 |x - x*| / |x*|. 유효 숫자로 정밀도를 말한다.",
    )),
    NoteSpec("dbsys-norm-v1", "dbsys", 9, "정규화_요약.docx", "docx", _NORMAL_V1),
    NoteSpec("dbsys-norm-v2", "dbsys", 9, "정규화_요약_최종.docx", "docx", _NORMAL_V2, days_after=3),
    NoteSpec("ml-logistic", "ml", 4, "로지스틱회귀_필기.txt", "txt", (
        "4주차 필기 - 로지스틱 회귀",
        "로지스틱 회귀는 분류 모델이다. 선형 결합 z = w x + b에 시그모이드 함수 1 / (1 + e^(-z))를 씌워 0과 1 사이의 확률을 낸다.",
        "결정 경계: 시그모이드 값이 0.5 이상이면 1로, 아니면 0으로 분류한다.",
        "비용 함수는 교차 엔트로피(로그 손실)를 쓴다. 평균 제곱 오차를 쓰면 볼록 함수가 아니어서 지역 최솟값에 빠질 수 있다.",
        "경사 하강법으로 학습하고, 기울기 꼴은 선형 회귀와 같은 (h(x) - y) x다.",
        "다중 분류: 일대다(OvR) 또는 소프트맥스 회귀.",
        "과적합을 줄이려고 L2 정규화 항 람다 ||w||^2을 더한다.",
        "평가 지표: 정확도, 정밀도, 재현율, F1 점수, 혼동 행렬.",
    )),
    NoteSpec("ds-heap", "ds", 9, "힙과_우선순위큐_정리.txt", "txt", (
        "9주차 정리 - 힙과 우선순위 큐",
        "힙은 완전 이진 트리이고, 최대 힙은 부모가 자식보다 크거나 같다.",
        "배열로 표현하면(1부터) i의 왼쪽 자식은 2i, 오른쪽 자식은 2i + 1, 부모는 i / 2다.",
        "삽입: 맨 끝에 넣고 부모와 비교하며 위로 올린다. O(log n).",
        "삭제: 루트를 꺼내고 마지막 원소를 루트로 옮긴 뒤 자식과 비교하며 아래로 내린다. O(log n).",
        "힙 정렬은 O(n log n)이고 제자리 정렬이지만 안정 정렬은 아니다.",
        "우선순위 큐의 연산: 삽입, 최댓값 삭제. 작업 스케줄링, 시뮬레이션 등에 쓴다.",
    )),
)
SIMILAR_PAIRS = (("algo-dijkstra-v1", "algo-dijkstra-v2"), ("dbsys-norm-v1", "dbsys-norm-v2"))

_CONTENT_TYPES = {
    "txt": "text/plain",
    "md": "text/markdown",
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


def _artifact_specs() -> list[dict[str, Any]]:
    """AI 산출물 5개. data는 app/domain/services/ai_tools.py의 도구별 결과 꼴(VocabOut, FlowOut, MindOut,
    SummaryOut, QuizOut) 그대로다. 저장 전에 그 꼴로 검사한다(run_seed)."""
    return [
        {
            "tool": "vocab", "course": "algo", "week_from": 10, "week_to": 13, "sources": ["algo-dp", "algo-dijkstra-v2"],
            "title": "알고리즘 10~13주차 핵심 용어",
            "data": {"cards": [
                {"term": "동적 계획법", "definition": "겹치는 작은 문제의 답을 표에 저장해 다시 쓰며 큰 문제를 푸는 설계 방법이다.",
                 "example": "막대 자르기, 행렬 연쇄 곱셈"},
                {"term": "최적 부분 구조", "definition": "문제의 최적해가 부분 문제의 최적해로 이루어지는 성질이다.", "example": ""},
                {"term": "중복되는 부분 문제", "definition": "같은 부분 문제가 여러 번 다시 나오는 성질이다. 이것이 있어야 답을 저장하는 이득이 있다.",
                 "example": "피보나치 수를 그냥 재귀로 구할 때"},
                {"term": "메모이제이션", "definition": "하향식 재귀에서 한 번 구한 답을 저장해 두고 다시 쓰는 방법이다.",
                 "example": "피보나치 O(2^n) -> O(n)"},
                {"term": "간선 완화", "definition": "dist[v] > dist[u] + w(u, v)이면 dist[v]를 줄이고 이전 정점을 기록하는 연산이다.",
                 "example": "다익스트라, 벨만-포드"},
                {"term": "다익스트라 알고리즘", "definition": "음수 가중치가 없는 그래프에서 한 출발점의 최단 경로를 우선순위 큐로 구한다.",
                 "example": "이진 힙을 쓰면 O((V + E) log V)"},
                {"term": "벨만-포드 알고리즘", "definition": "모든 간선을 V - 1번 완화해 음수 가중치에서도 최단 경로를 구하고 음수 사이클을 찾는다.",
                 "example": "O(VE)"},
                {"term": "플로이드-워셜 알고리즘", "definition": "모든 정점 쌍의 최단 경로를 동적 계획법으로 구한다.", "example": "O(V^3)"},
            ], "note": SYNTHETIC_NOTE},
        },
        {
            "tool": "flowchart", "course": "algo", "week_from": 13, "week_to": 13, "sources": ["algo-dijkstra-v2"],
            "title": "다익스트라 알고리즘",
            "data": {"title": "다익스트라 알고리즘", "steps": [
                {"text": "출발점의 거리를 0, 나머지 정점의 거리를 무한대로 둔다", "kind": "start", "no": ""},
                {"text": "모든 정점을 거리 기준 우선순위 큐에 넣는다", "kind": "process", "no": ""},
                {"text": "큐에 정점이 남아 있는가?", "kind": "decision", "no": "모든 거리가 확정됐으므로 9단계로 간다"},
                {"text": "거리가 가장 짧은 정점 u를 큐에서 꺼내 확정한다", "kind": "process", "no": ""},
                {"text": "u의 인접 정점 v를 하나 고른다", "kind": "process", "no": ""},
                {"text": "dist[u] + w(u, v)가 dist[v]보다 작은가?", "kind": "decision", "no": "갱신하지 않고 8단계로 간다"},
                {"text": "dist[v]를 dist[u] + w(u, v)로 줄이고 이전 정점을 u로 적는다", "kind": "process", "no": ""},
                {"text": "남은 인접 정점이 있으면 5단계, 없으면 3단계로 돌아간다", "kind": "process", "no": ""},
                {"text": "각 정점의 dist와 이전 정점으로 최단 경로를 읽는다", "kind": "end", "no": ""},
            ], "note": SYNTHETIC_NOTE},
        },
        {
            "tool": "mindmap", "course": "dbsys", "week_from": 9, "week_to": 9, "sources": ["dbsys-norm-v2"],
            "title": "정규화",
            "data": {"title": "정규화", "nodes": [
                {"id": 1, "parent": 0, "text": "목적: 이상 현상 줄이기"},
                {"id": 2, "parent": 1, "text": "삽입 이상"},
                {"id": 3, "parent": 1, "text": "삭제 이상"},
                {"id": 4, "parent": 1, "text": "갱신 이상"},
                {"id": 5, "parent": 0, "text": "정규형"},
                {"id": 6, "parent": 5, "text": "1NF: 원자값"},
                {"id": 7, "parent": 5, "text": "2NF: 부분 함수 종속 제거"},
                {"id": 8, "parent": 5, "text": "3NF: 이행적 함수 종속 제거"},
                {"id": 9, "parent": 5, "text": "BCNF: 모든 결정자가 후보 키"},
                {"id": 10, "parent": 5, "text": "4NF·5NF: 다치·조인 종속"},
                {"id": 11, "parent": 0, "text": "분해 원칙"},
                {"id": 12, "parent": 11, "text": "무손실 조인"},
                {"id": 13, "parent": 11, "text": "종속성 보존"},
                {"id": 14, "parent": 0, "text": "반정규화"},
                {"id": 15, "parent": 14, "text": "조회 성능을 위해 중복 허용"},
            ], "note": SYNTHETIC_NOTE},
        },
        {
            "tool": "summary", "course": "numer", "week_from": 3, "week_to": 5, "sources": ["numer-root"],
            "title": "비선형 방정식의 근 찾기",
            "data": {"title": "비선형 방정식의 근 찾기", "sections": [
                {"heading": "이분법", "points": [
                    "f(a) f(b) < 0이면 중간값 정리에 따라 [a, b]에 근이 있다",
                    "중점의 부호를 보고 근이 있는 절반을 남긴다",
                    "n번 반복 뒤 오차는 (b - a) / 2^n 이하",
                ]},
                {"heading": "고정점 반복법", "points": [
                    "f(x) = 0을 x = g(x)로 바꿔 x(k+1) = g(x(k))를 반복한다",
                    "근 근처에서 |g'(x)| < 1이면 수렴한다",
                    "같은 방정식도 g를 어떻게 잡느냐에 따라 수렴하거나 발산한다",
                ]},
                {"heading": "오차", "points": [
                    "절대 오차 |x - x*|, 상대 오차 |x - x*| / |x*|",
                    "허용 오차를 정하면 이분법의 반복 횟수를 미리 계산할 수 있다",
                ]},
            ], "key_terms": ["중간값 정리", "이분법", "고정점", "수렴 조건", "절대 오차", "상대 오차"], "note": SYNTHETIC_NOTE},
        },
        {
            "tool": "quiz", "course": "ml", "week_from": 2, "week_to": 4, "sources": ["ml-logistic"],
            "title": "로지스틱 회귀 빈칸·예상문제",
            "data": {"blanks": [
                {"sentence": "로지스틱 회귀는 선형 결합 z에 ____ 함수를 씌워 0과 1 사이의 확률을 낸다.", "answer": "시그모이드",
                 "explanation": "시그모이드 1 / (1 + e^(-z))는 모든 실수를 0과 1 사이로 보낸다."},
                {"sentence": "로지스틱 회귀의 비용 함수로는 평균 제곱 오차 대신 ____ 를 쓴다.", "answer": "교차 엔트로피",
                 "explanation": "평균 제곱 오차를 쓰면 비용 함수가 볼록하지 않아 지역 최솟값에 빠질 수 있다."},
                {"sentence": "과적합을 줄이려고 가중치 크기에 벌점을 주는 L2 ____ 항을 더한다.", "answer": "정규화",
                 "explanation": "람다 ||w||^2을 비용에 더해 가중치가 너무 커지지 않게 한다."},
            ], "questions": [
                {"question": "로지스틱 회귀의 결정 경계로 옳은 것은?",
                 "choices": ["시그모이드 값이 0.5 이상이면 1로 분류", "w x + b가 1 이상이면 1로 분류",
                             "시그모이드 값이 0 이상이면 1로 분류", "항상 정확도가 최대가 되는 값을 기준으로 한다"],
                 "answer_index": 0, "explanation": "필기의 결정 경계: 시그모이드 값이 0.5 이상이면 1."},
                {"question": "로지스틱 회귀로 다중 분류를 하는 방법이 아닌 것은?",
                 "choices": ["일대다(OvR)", "소프트맥스 회귀", "k-평균 군집화", "클래스마다 이진 분류기를 둔다"],
                 "answer_index": 2, "explanation": "k-평균 군집화는 정답 없이 묶는 비지도 학습이다."},
                {"question": "로지스틱 회귀를 학습할 때 기울기의 꼴은?",
                 "choices": ["(h(x) - y) x", "(h(x) - y)^2", "h(x) (1 - h(x))", "y log h(x)"],
                 "answer_index": 0, "explanation": "필기: 기울기 꼴은 선형 회귀와 같은 (h(x) - y) x."},
            ], "note": SYNTHETIC_NOTE},
        },
    ]


# ===========================================================================
# 지우기
# ===========================================================================


# --- 11/28 파일 처리 단계 시연 데이터 ---------------------------------------------------------------------------------
# 녹음 전사본 하나(알고리즘 11주차, 출제 암시 카드 4장)와 손글씨까지 읽은 필기 PDF 하나(지난 학기 자료구조 5주차).
# 둘 다 스택·재귀·큐·깊이 우선 탐색이 겹쳐 '연관 자료'에서 서로 이어진다(지난 학기 자료 꺼내 보기 시연).
# 모든 문장·시각·카드는 이 파일에 적은 가상의 값이다(실제 강의 녹음·실제 필기 아님).
_TRANSCRIPT_LINES = (
    (5, "오늘은 11주차로 그래프 탐색, 깊이 우선 탐색과 너비 우선 탐색을 하겠습니다."),
    (48, "깊이 우선 탐색은 스탭을 쓰거나 재귀로 구현합니다. 지난 학기 자료구조에서 배운 스탭 그대로예요."),
    (131, "너비 우선 탐색은 큐를 씁니다. 시작점에서 가까운 정점부터 차례로 방문합니다."),
    (402, "이 부분은 시험에 반드시 나옵니다. 인접 리스트로 구현했을 때 시간 복잡도가 오 브이 플러스 이라는 것을 꼭 외워 두세요."),
    (655, "방문 표시를 안 하면 사이클에서 무한히 돕니다. 이건 헷갈리기 쉬우니 주의하세요."),
    (1210, "위상 정렬은 깊이 우선 탐색의 종료 순서를 거꾸로 쓰면 됩니다. 중요하니까 다시 한 번 기억해 두세요."),
    (1980, "이중 연결 요소는 참고만 하시면 됩니다. 시험에는 안 나옵니다."),
    (2650, "다음 시간에는 최단 경로, 다익스트라를 하겠습니다."),
)
_TRANSCRIPT_CARDS = (
    # (줄 번호, 중요도, 고친 문장, 이유, 개념)
    (3, "high", "인접 리스트로 구현한 깊이·너비 우선 탐색의 시간 복잡도는 O(V + E)다. 꼭 외워 두라고 했다.",
     "교수님이 \"시험에 반드시 나옵니다\", \"꼭 외워 두세요\"라고 말했다.", "그래프 탐색 시간 복잡도"),
    (4, "mid", "방문 표시를 하지 않으면 사이클에서 무한히 돈다. 헷갈리기 쉬우니 주의하라고 했다.",
     "교수님이 \"헷갈리기 쉬우니 주의하세요\"라고 강조했다.", "방문 표시"),
    (5, "high", "위상 정렬은 깊이 우선 탐색의 종료 순서를 거꾸로 쓴 것이다.",
     "교수님이 \"중요하니까 다시 한 번 기억해 두세요\"라고 말했다.", "위상 정렬"),
    (6, "low", "이중 연결 요소는 참고만 하면 되고 시험에는 나오지 않는다.",
     "교수님이 \"참고만 하시면 됩니다\", \"시험에는 안 나옵니다\"라고 말했다.", "이중 연결 요소"),
)
_HANDWRITTEN_PAGES = (
    "--- 1쪽 ---",
    "5주차. 스택과 큐 (빈칸 채우기 강의안)",
    "1. 스택은 (⟦손글씨: 후입선출 LIFO⟧) 구조이다. push와 pop은 모두 맨 위에서 일어난다.",
    "2. push와 pop의 시간 복잡도: ⟦손글씨: O(1)⟧",
    "3. 재귀 호출은 시스템 스택에 쌓인다. 깊이 우선 탐색을 재귀로 쓰면 스택을 직접 쓰지 않아도 된다.",
    "4. 큐는 먼저 넣은 것을 먼저 꺼낸다 (FIFO). 너비 우선 탐색에 쓴다.",
    "5. 원형 큐에서 배열 끝 다음은 (⟦빈칸⟧).",
    "⟦손글씨: 시험! 스택 vs 큐 비교, 재귀와 스택 관계 꼭 외우기⟧",
)


def _seed_enrich(session: Session, user: User, courses: dict[str, Course], specs: dict[str, Any], now: datetime, *,
                 storage: str, storage_dir: Path | None) -> None:
    from app.domain.models import LectureHighlight
    from app.domain.services.uploads import _write_blob
    from app.integrations.extract import extract_text

    def stored(name: str, data: bytes) -> tuple[str | None, str]:
        sha = hashlib.sha256(data).hexdigest()
        key = _storage_key(sha, name) if storage == "local" else None
        if key and storage_dir is not None:
            _write_blob(storage_dir, key, data)
        return key, sha

    # 녹음 전사본(브라우저 Whisper가 만드는 꼴: "[mm:ss] 문장"). 원본에는 전사 오타(스탭), 본문은 과목 사전으로 고친 뒤
    def stamp(sec: int) -> str:
        return f"{sec // 60:02d}:{sec % 60:02d}" if sec < 3600 else f"{sec // 3600}:{sec % 3600 // 60:02d}:{sec % 60:02d}"

    raw = "\n".join(f"[{stamp(t)}] {s}" for t, s in _TRANSCRIPT_LINES)
    fixed = raw.replace("스탭", "스택")
    algo = courses["algo"]
    term_spec = specs[next(c.term for c in COURSES if c.key == "algo") or CURRENT_TERM]
    when = min(_kst(_week1_monday(term_spec) + timedelta(days=10 * 7 + 2), 18, 10), now - timedelta(days=2))
    name = "11주차 그래프 탐색 강의 전사본.txt"
    key, sha = stored(name, raw.encode("utf-8"))
    tr = File(user_id=user.id, origin=FileOrigin.USER_UPLOAD, source=Source.MANUAL, filename=name, content_type="text/plain",
              size_bytes=len(raw.encode("utf-8")), storage_key=key, sha256=sha, course_id=algo.id, term_id=algo.term_id,
              week_no=11, modified_at=when, created_at=when, updated_at=when)
    session.add(tr)
    session.flush()
    session.add(FileText(file_id=tr.id, method="text", text=fixed, char_count=len(fixed), truncated=False, original_text=raw,
                         enrich_kind="transcript", enrich_status="done", enriched_at=when, enrich_model=SYNTHETIC_MODEL,
                         corrections=[{"from": "스탭", "to": "스택", "count": 2}], media_name="11주차 강의.m4a",
                         media_seconds=4512.0))
    for i, (line, importance, corrected, reason, concept) in enumerate(_TRANSCRIPT_CARDS):
        t, sentence = _TRANSCRIPT_LINES[line]
        session.add(LectureHighlight(user_id=user.id, file_id=tr.id, position=line, start_sec=float(t), importance=importance,
                                     quote=sentence.replace("스탭", "스택"), corrected=corrected, reason=reason, concept=concept,
                                     cues=[], method="ai", verdict="agree" if i == 0 else None,
                                     verdict_at=when + timedelta(days=1) if i == 0 else None, created_at=when))

    # 손글씨까지 읽은 필기(빈칸 강의안 PDF에 손으로 채운 것). 원본 PDF의 글자층에는 인쇄 글자만 있다
    ds = courses["ds"]
    ds_term = specs[next(c.term for c in COURSES if c.key == "ds") or CURRENT_TERM]
    printed = [p for p in _HANDWRITTEN_PAGES[1:] if "⟦손글씨" not in p or "(" in p]
    printed = [p.split("⟦")[0].rstrip("( ") + ("( )" if "⟦" in p else "") for p in printed]
    pname = "5주차_스택과큐_빈칸강의안_필기.pdf"
    pdata = render(pname, "pdf", printed)
    extracted = extract_text(pname, pdata)
    key, sha = stored(pname, pdata)
    pwhen = _kst(_week1_monday(ds_term) + timedelta(days=4 * 7 + 3), 22, 0)
    hw = File(user_id=user.id, origin=FileOrigin.USER_UPLOAD, source=Source.MANUAL, filename=pname,
              content_type="application/pdf", size_bytes=len(pdata), storage_key=key, sha256=sha, course_id=ds.id,
              term_id=ds.term_id, week_no=5, modified_at=pwhen, created_at=pwhen, updated_at=pwhen)
    session.add(hw)
    session.flush()
    text = "\n".join(_HANDWRITTEN_PAGES)
    session.add(FileText(file_id=hw.id, method=extracted.method, text=text, char_count=len(text), truncated=False,
                         original_text=extracted.text, enrich_kind="handwriting", enrich_status="done", enriched_at=pwhen,
                         enrich_model=SYNTHETIC_MODEL, enrich_pages_done=1, enrich_pages_total=1,
                         blank_guesses=[{"context": "5. 원형 큐에서 배열 끝 다음은 (【?】).", "guess": "배열의 처음(인덱스 0)",
                                         "confidence": "mid", "basis": "원형 큐는 끝 다음 위치가 처음으로 돌아간다(시연 합성 예시)"}]))


def _ids(session: Session, query: sa.Select) -> list[uuid.UUID]:
    return list(session.scalars(query).all())


def wipe_demo_data(session: Session, user_id: uuid.UUID) -> dict[str, int]:
    """시연 계정이 가진 행을 모두 지운다(사용자 행과 AI 비용 기록은 남긴다). commit은 하지 않는다.

    모든 조건이 user_id(또는 그 사용자의 과목·파일·프로젝트·산출물)로 묶여 있어 다른 사용자의 행에는 닿지 않는다.
    DB의 ON DELETE CASCADE에 기대지 않고 자식 표부터 직접 지운다.
    """
    deleted: dict[str, int] = {}

    def delete(table: str, stmt: Any) -> None:
        result = session.execute(stmt.execution_options(synchronize_session=False))
        deleted[table] = deleted.get(table, 0) + (result.rowcount or 0)

    course_ids = _ids(session, sa.select(Course.id).where(Course.user_id == user_id))
    file_ids = _ids(session, sa.select(File.id).where(File.user_id == user_id))
    project_ids = _ids(session, sa.select(Project.id).where(Project.user_id == user_id))
    artifact_ids = _ids(session, sa.select(Artifact.id).where(Artifact.user_id == user_id))
    submission_ids = _ids(session, sa.select(Submission.id).where(Submission.user_id == user_id))
    module_ids = _ids(session, sa.select(CourseModule.id).where(CourseModule.course_id.in_(course_ids))) if course_ids else []

    delete("similar_pairs", sa.delete(SimilarPair).where(SimilarPair.user_id == user_id))
    if project_ids:
        delete("project_files", sa.delete(ProjectFile).where(ProjectFile.project_id.in_(project_ids)))
        delete("project_links", sa.delete(ProjectLink).where(ProjectLink.project_id.in_(project_ids)))
    delete("projects", sa.delete(Project).where(Project.user_id == user_id))
    delete("quiz_attempts", sa.delete(QuizAttempt).where(QuizAttempt.user_id == user_id))
    if artifact_ids:
        delete("quiz_attempts", sa.delete(QuizAttempt).where(QuizAttempt.artifact_id.in_(artifact_ids)))
        delete("vocab_cards", sa.delete(VocabCard).where(VocabCard.artifact_id.in_(artifact_ids)))
    delete("artifacts", sa.delete(Artifact).where(Artifact.user_id == user_id))
    delete("profile_items", sa.delete(ProfileItem).where(ProfileItem.user_id == user_id))
    # 공개 화면 조회 기록은 user_id 없이 profile_id만 남긴다(app/api/portfolio.py). 이 계정 프로필의 것도 지운다.
    # props는 JSON이라 DB마다 조건 문법이 달라 이름으로 좁힌 뒤 파이썬에서 거른다
    profile_ids = {str(p) for p in session.scalars(sa.select(PublicProfile.id).where(PublicProfile.user_id == user_id))}
    if profile_ids:
        views = [
            row.id
            for row in session.execute(
                sa.select(EventLog.id, EventLog.props).where(EventLog.name == "portfolio.public_view", EventLog.user_id.is_(None))
            )
            if isinstance(row.props, dict) and row.props.get("profile_id") in profile_ids
        ]
        if views:
            delete("event_logs", sa.delete(EventLog).where(EventLog.id.in_(views)))
    delete("public_profiles", sa.delete(PublicProfile).where(PublicProfile.user_id == user_id))
    delete("classification_events", sa.delete(ClassificationEvent).where(ClassificationEvent.user_id == user_id))
    delete("search_events", sa.delete(SearchEvent).where(SearchEvent.user_id == user_id))
    delete("event_logs", sa.delete(EventLog).where(EventLog.user_id == user_id))
    if submission_ids:
        delete("submission_files", sa.delete(SubmissionFile).where(SubmissionFile.submission_id.in_(submission_ids)))
    if file_ids:
        delete("submission_files", sa.delete(SubmissionFile).where(SubmissionFile.file_id.in_(file_ids)))
        from app.domain.models import LectureHighlight

        delete("lecture_highlights", sa.delete(LectureHighlight).where(LectureHighlight.file_id.in_(file_ids)))
        delete("file_texts", sa.delete(FileText).where(FileText.file_id.in_(file_ids)))
        # 백업본·이전 버전 연결(같은 사용자 파일끼리)을 먼저 끊는다
        session.execute(sa.update(File).where(File.user_id == user_id).values(superseded_by_id=None)
                        .execution_options(synchronize_session=False))
    delete("files", sa.delete(File).where(File.user_id == user_id))
    delete("submissions", sa.delete(Submission).where(Submission.user_id == user_id))
    if module_ids:
        delete("module_items", sa.delete(ModuleItem).where(ModuleItem.module_id.in_(module_ids)))
    if course_ids:
        delete("course_modules", sa.delete(CourseModule).where(CourseModule.course_id.in_(course_ids)))
        delete("assignments", sa.delete(Assignment).where(Assignment.course_id.in_(course_ids)))
        delete("course_relations", sa.delete(CourseRelation).where(
            sa.or_(CourseRelation.from_course_id.in_(course_ids), CourseRelation.to_course_id.in_(course_ids))))
    delete("courses", sa.delete(Course).where(Course.user_id == user_id))
    delete("terms", sa.delete(Term).where(Term.user_id == user_id))
    delete("sync_runs", sa.delete(SyncRun).where(SyncRun.user_id == user_id))
    delete("lms_connections", sa.delete(LmsConnection).where(LmsConnection.user_id == user_id))
    session.flush()
    return {k: v for k, v in deleted.items() if v}


def demo_row_counts(session: Session, user_id: uuid.UUID) -> dict[str, int]:
    """시연 계정의 표별 행 수(보고와 시험용)."""
    def count(model: Any, *where: Any) -> int:
        return int(session.scalar(sa.select(sa.func.count()).select_from(model).where(*where)) or 0)

    course_ids = sa.select(Course.id).where(Course.user_id == user_id)
    file_ids = sa.select(File.id).where(File.user_id == user_id)
    return {
        "terms": count(Term, Term.user_id == user_id),
        # 수업 과목만 센다(11/26부터 프로젝트도 과목 행이 있다. 프로젝트 수는 아래 "projects")
        "courses": count(Course, Course.user_id == user_id, Course.kind == CourseKind.LECTURE),
        "course_modules": count(CourseModule, CourseModule.course_id.in_(course_ids)),
        "module_items": count(ModuleItem, ModuleItem.module_id.in_(
            sa.select(CourseModule.id).where(CourseModule.course_id.in_(course_ids)))),
        "assignments": count(Assignment, Assignment.course_id.in_(course_ids)),
        "submissions": count(Submission, Submission.user_id == user_id),
        "files": count(File, File.user_id == user_id),
        "file_texts": count(FileText, FileText.file_id.in_(file_ids)),
        "submission_files": count(SubmissionFile, SubmissionFile.file_id.in_(file_ids)),
        "similar_pairs": count(SimilarPair, SimilarPair.user_id == user_id),
        "artifacts": count(Artifact, Artifact.user_id == user_id),
        "quiz_attempts": count(QuizAttempt, QuizAttempt.user_id == user_id),
        "projects": count(Project, Project.user_id == user_id),
        "project_files": count(ProjectFile, ProjectFile.project_id.in_(sa.select(Project.id).where(Project.user_id == user_id))),
        "project_links": count(ProjectLink, ProjectLink.project_id.in_(sa.select(Project.id).where(Project.user_id == user_id))),
        "profile_items": count(ProfileItem, ProfileItem.user_id == user_id),
        "public_profiles": count(PublicProfile, PublicProfile.user_id == user_id),
        "sync_runs": count(SyncRun, SyncRun.user_id == user_id),
        "lms_connections": count(LmsConnection, LmsConnection.user_id == user_id),
        "classification_events": count(ClassificationEvent, ClassificationEvent.user_id == user_id),
        "event_logs": count(EventLog, EventLog.user_id == user_id),
        "ai_usage_logs(남김)": count(AiUsageLog, AiUsageLog.user_id == user_id),
    }


# ===========================================================================
# 넣기
# ===========================================================================


@dataclass
class SeedReport:
    user_id: uuid.UUID
    created_user: bool
    storage: str  # local / none
    deleted: dict[str, int]
    counts: dict[str, int]
    similar_pairs: int
    files_written: int
    notes: list[str] = field(default_factory=list)


def _kst(day: date, hour: int = 23, minute: int = 59) -> datetime:
    return datetime.combine(day, time(hour, minute), tzinfo=KST).astimezone(UTC)


def _week1_monday(spec: TermSpec) -> date:
    """1주차 월요일. 앱(app/domain/classify/loader.py)과 같은 규칙: 1학기 3/2, 2학기 9/1이 든 주. 계절학기는 시작일."""
    anchor = {Season.SPRING: (3, 2), Season.FALL: (9, 1)}.get(spec.season)
    if anchor is None:
        return spec.start
    day = date(spec.year, *anchor)
    return day - timedelta(days=day.weekday())


def _years_before(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year - years)
    except ValueError:  # 2월 29일
        return day.replace(year=day.year - years, day=28)


def _storage_key(sha: str, filename: str) -> str:
    from app.domain.services.uploads import _storage_key as app_storage_key

    return app_storage_key(sha, filename)


def _validated(tool: str, data: dict[str, Any]) -> dict[str, Any]:
    """앱의 결과 꼴로 검사하고, 앱이 저장할 때 하는 정리(순서도 'no' 칸, 마인드맵 검사)를 똑같이 한다."""
    from app.domain.services.ai_tools import TOOLS, clean_flow, mind_problems

    out = TOOLS[tool].out.model_validate(data).model_dump()
    if tool == "mindmap" and (problems := mind_problems(out["nodes"])):
        raise SeedError("합성 마인드맵 꼴이 틀렸습니다: " + ", ".join(problems))
    if tool == "flowchart":
        out["steps"] = clean_flow(out["steps"])
    if tool == "quiz" and any("____" not in b["sentence"] for b in out["blanks"]):
        raise SeedError("합성 빈칸 문제에 빈칸(____)이 없습니다")
    return out


def check_target(session: Session, email: str, slug: str) -> User | None:
    """바꾸기 전에 확인한다. 다른 사람의 계정·공개 주소면 SeedError(아무것도 바꾸지 않음)."""
    from app.domain.services.portfolio import SlugError, check_slug

    user = session.scalars(sa.select(User).where(User.email == email)).first()
    if user is not None and user.display_name != DEMO_DISPLAY_NAME:
        raise SeedError(
            f"이 이메일은 시연 계정이 아닌 계정(표시 이름이 '{DEMO_DISPLAY_NAME}'이 아님)이 쓰고 있어 멈췄습니다. "
            "다른 이메일을 쓰세요. 아무것도 바꾸지 않았습니다."
        )
    try:
        slug = check_slug(slug)
    except SlugError as exc:
        raise SeedError(f"공개 주소: {exc}") from None
    owner = session.scalar(sa.select(PublicProfile.user_id).where(PublicProfile.slug == slug))
    if owner is not None and (user is None or owner != user.id):
        raise SeedError(f"공개 주소 '{slug}'를 다른 계정이 쓰고 있습니다. --slug로 다른 주소를 고르세요. 아무것도 바꾸지 않았습니다.")
    return user


def run_seed(
    session: Session,
    *,
    email: str,
    password: str | None,
    slug: str = DEFAULT_SLUG,
    now: datetime | None = None,
    storage: str = "none",
    storage_dir: Path | None = None,
    write_files: bool = True,
    commit: bool = True,
) -> SeedReport:
    """시연 계정을 만들거나 되돌린다. storage: local(실물을 storage_dir에 씀) / none(본문만).

    한 트랜잭션으로 한다. 도중에 실패하면 되돌리고(rollback) SeedError나 원래 예외를 낸다.
    """
    from app.domain.services.ai_tools import TOOLS
    from app.domain.services.auth import hash_password, normalize_email
    from app.domain.services.portfolio import TEMPLATES, clean_sections
    from app.domain.services.similar_files import find_new_pairs
    from app.domain.services.uploads import _write_blob
    from app.integrations.extract import extract_text

    if storage not in ("local", "none"):
        raise SeedError("storage는 local 또는 none이어야 합니다")
    if storage == "local" and storage_dir is None:
        raise SeedError("local 저장에는 저장 폴더가 필요합니다")
    email = normalize_email(email)
    if not _EMAIL.match(email):
        raise SeedError("이메일 주소 형식이 아닙니다")
    # 공개 주소는 앱과 같게 소문자·앞뒤 공백 없이(공개 화면이 소문자로 찾는다). 겹침 확인과 저장 모두 이 값으로
    from app.domain.services.portfolio import SlugError, check_slug

    try:
        slug = check_slug(slug)
    except SlugError as exc:
        raise SeedError(f"공개 주소: {exc}") from None
    if password is not None and len(password) < MIN_PASSWORD:
        raise SeedError(f"비밀번호는 {MIN_PASSWORD}자 이상이어야 합니다")
    now = (now or datetime.now(UTC)).astimezone(UTC)
    today = now.astimezone(KST).date()
    report_notes: list[str] = []

    try:
        user = check_target(session, email, slug)
        created = user is None
        if user is None:
            if not password:
                raise SeedError("새 시연 계정을 만들려면 비밀번호가 필요합니다(DEMO_PASSWORD)")
            user = User(display_name=DEMO_DISPLAY_NAME, email=email)
            session.add(user)
            session.flush()
        user.cohort = UserCohort.DEMO  # 지표의 '파일럿만' 범위에서 빠진다(11/20 6번 묶음)
        had_token = bool(session.scalar(sa.select(sa.func.count()).select_from(LmsConnection).where(
            LmsConnection.user_id == user.id, LmsConnection.token_ciphertext.is_not(None))))
        if had_token:
            report_notes.append("시연 계정에 eClass 토큰이 저장돼 있어 연동 행과 함께 지웠습니다(실제 데이터가 섞이지 않게).")
        deleted = wipe_demo_data(session, user.id)

        user.display_name = DEMO_DISPLAY_NAME
        if password:
            user.password_hash = hash_password(password)
        # 사용 통계 동의 창이 시연 중에 뜨지 않게 '보내지 않음'으로 둔다(기본 꺼짐 결정과 같은 쪽)
        user.analytics_consent = False
        user.analytics_consent_at = now

        connection = LmsConnection(
            user_id=user.id, provider=LmsProvider.CANVAS, base_url=settings.CANVAS_BASE_URL.strip().rstrip("/"),
            status=ConnectionStatus.ACTIVE, last_synced_at=now - timedelta(hours=2),
        )
        session.add(connection)
        session.flush()

        # ---- 학기 ----
        terms: dict[str, Term] = {}
        specs = {t.key: t for t in TERMS}
        for spec in TERMS:
            terms[spec.key] = Term(
                user_id=user.id, source=Source.CANVAS, external_id=EXT + spec.key, name=spec.name, year=spec.year,
                season=spec.season, start_at=_kst(spec.start, 0, 0), sort_key=term_sort_key(spec.year, spec.season),
            )
        session.add_all(terms.values())
        session.flush()
        current_week1 = _week1_monday(specs[CURRENT_TERM])

        # ---- 과목·주차·과제·제출 ----
        courses: dict[str, Course] = {}
        assignments: dict[str, Assignment] = {}
        sub_files: dict[str, File] = {}
        sync_courses: list[dict[str, Any]] = []
        n_modules = n_items = n_assignments = n_submissions = n_sub_files = 0
        for spec in COURSES:
            restricted = spec.state is None and not spec.code_same and spec.term is None
            course = Course(
                user_id=user.id, term_id=terms[spec.term].id if spec.term else None, connection_id=connection.id,
                source=Source.CANVAS, external_id=EXT + spec.key, name=spec.name,
                course_code=spec.name if spec.code_same else None, section=split_section(spec.name)[1],
                lms_state=spec.state,
            )
            session.add(course)
            session.flush()
            courses[spec.key] = course
            if restricted:
                sync_courses.append({"external_id": course.external_id, "access_restricted": True})
                continue

            module_count = 0
            if spec.key == "linalg":
                module = CourseModule(course_id=course.id, source=Source.CANVAS, external_id=EXT + "linalg-m1",
                                      name="1주차", position=1, week_no=1)
                session.add(module)
                session.flush()
                session.add(ModuleItem(module_id=module.id, source=Source.CANVAS, external_id=EXT + "linalg-i1",
                                       title="1주차 안내", kind=ModuleItemKind.SUBHEADER, position=1, week_no=1,
                                       html_url=settings.CANVAS_BASE_URL.strip().rstrip("/") + LINALG_ITEM_PATH))
                module_count, n_items = 1, n_items + 1
            for week, topic in spec.weeks:
                module = CourseModule(course_id=course.id, source=Source.CANVAS, external_id=f"{EXT}{spec.key}-m{week}",
                                      name=f"{week}주차", position=week, week_no=week)
                session.add(module)
                session.flush()
                exam = topic in ("중간고사", "기말고사")
                session.add(ModuleItem(
                    module_id=module.id, source=Source.CANVAS, external_id=f"{EXT}{spec.key}-i{week}",
                    title=topic if exam else f"{week}주차 강의자료 - {topic}",
                    kind=ModuleItemKind.SUBHEADER if exam else ModuleItemKind.EXTERNAL_TOOL, position=1, week_no=week,
                ))
                module_count += 1
                n_items += 1
                # 12/9 eClass 강의 영상(합성): 이번 학기 과목 주차마다 하나. 그 주 월요일에 열려 일요일 23:59까지 출석 인정,
                # 다음 주 일요일까지 지각. 지난 주는 대부분 출석(몇 개는 지각·결석), 아직 마감 전은 기록 없음
                if not exam and spec.term == CURRENT_TERM:
                    opens = current_week1 + timedelta(weeks=week - 1)
                    due = _kst(opens + timedelta(days=6))
                    status = "none" if due >= now else ("absent" if week % 7 == 3 else "late" if week % 5 == 2 else
                                                        "attendance")
                    session.add(ModuleItem(
                        module_id=module.id, source=Source.CANVAS, external_id=f"{EXT}{spec.key}-v{week}",
                        title=f"{week}주차 강의 영상 - {topic}", kind=ModuleItemKind.EXTERNAL_TOOL, position=2,
                        week_no=week, attendance={
                            "type": "mp4", "status": status, "due_at": due.isoformat(),
                            "late_at": _kst(opens + timedelta(days=13)).isoformat(),
                            "unlock_at": _kst(opens, 0, 0).isoformat(), "duration": 1500.0 + 60 * (week % 6),
                            "use_attendance": True},
                    ))
                    n_items += 1
            n_modules += module_count

            for a in spec.assignments:
                if a.due_on is not None:
                    due = _kst(a.due_on)
                else:
                    assert a.due_in_days is not None
                    day = today + timedelta(days=a.due_in_days)
                    if a.due_in_days < 0:  # 학기 초에 돌려도 지난 과제가 학기 안에 오게
                        floor = current_week1 + timedelta(days=4)
                        if a.this_week:
                            floor = max(floor, today - timedelta(days=today.weekday()))
                        day = max(day, floor)
                    due = _kst(day)
                assignment = Assignment(
                    course_id=course.id, source=Source.CANVAS, external_id=EXT + a.key, title=a.title, description=a.description,
                    due_at=due, points_possible=a.points, submission_types=list(a.types),
                )
                session.add(assignment)
                session.flush()
                assignments[a.key] = assignment
                n_assignments += 1
                handed_in = a.state in (SubmissionState.SUBMITTED, SubmissionState.GRADED)
                submitted_at = due - timedelta(hours=5) + (timedelta(hours=7) if a.late else timedelta()) if handed_in else None
                if submitted_at is not None and submitted_at > now:
                    submitted_at = now - timedelta(hours=1)
                submission = Submission(
                    assignment_id=assignment.id, user_id=user.id, source=Source.CANVAS, external_id=EXT + a.key + "-s",
                    state=a.state, submitted_at=submitted_at,
                    graded_at=min(due + timedelta(days=5), now) if a.state == SubmissionState.GRADED else None,
                    score=a.score, grade=(f"{a.score:g}" if a.score is not None else None), late=a.late, missing=a.missing,
                )
                session.add(submission)
                session.flush()
                n_submissions += 1
                for i, f in enumerate(a.files):
                    row = File(
                        user_id=user.id, origin=FileOrigin.LMS_SUBMISSION, source=Source.CANVAS,
                        external_id=f"{EXT}{a.key}-f{i + 1}", filename=f.name, size_bytes=f.size,
                        content_type=_CONTENT_TYPES.get(Path(f.name).suffix.lstrip(".").lower()),
                        course_id=course.id, term_id=course.term_id, storage_key=None,
                    )
                    session.add(row)
                    session.flush()
                    session.add(SubmissionFile(submission_id=submission.id, file_id=row.id))
                    if f.text:
                        session.add(FileText(file_id=row.id, method=f.method, text=f.text, char_count=len(f.text)))
                    sub_files[f.name] = row
                    n_sub_files += 1
            sync_courses.append({"external_id": course.external_id, "name": course.name,
                                 "assignment_count": len(spec.assignments), "module_count": module_count})

        # ---- 동기화 기록(지난 과목 과제까지 가져온 상태. '전체 학기 가져오기' 안내가 뜨지 않게) ----
        session.add(SyncRun(
            user_id=user.id, connection_id=connection.id, started_at=now - timedelta(hours=2),
            finished_at=now - timedelta(hours=2) + timedelta(seconds=41), status=SyncStatus.SUCCEEDED,
            term_count=len(TERMS), course_count=len(COURSES), assignment_count=n_assignments,
            submission_count=n_submissions, module_count=n_modules, file_count=n_sub_files, errors=[],
            details={"courses": sync_courses, "scope": "all", "current_term": specs[CURRENT_TERM].name,
                     "detail_course_count": sum(1 for c in sync_courses if "assignment_count" in c),
                     "module_item_count": n_items, "synthetic": "시연용 합성 데이터(scripts/seed_demo.py)"},
        ))

        # ---- 내가 올린 필기 ----
        notes: dict[str, File] = {}
        files_written = 0
        for note in NOTES:
            course = courses[note.course]
            term_spec = specs[next(c.term for c in COURSES if c.key == note.course) or CURRENT_TERM]
            data = render(note.filename, "txt" if note.kind == "md" else note.kind, list(note.paragraphs))
            extracted = extract_text(note.filename, data)
            if not extracted.text:
                raise SeedError(f"합성 필기 '{note.filename}'에서 본문을 읽지 못했습니다")
            sha = hashlib.sha256(data).hexdigest()
            key = None
            if storage == "local":
                key = _storage_key(sha, note.filename)
                if write_files:
                    assert storage_dir is not None
                    existed = (storage_dir / key).exists()
                    _write_blob(storage_dir, key, data)
                    files_written += 0 if existed else 1
            when = min(_kst(_week1_monday(term_spec) + timedelta(days=(note.week - 1) * 7 + 1 + note.days_after), 21, 30),
                       now - timedelta(hours=3) + timedelta(minutes=30 * note.days_after))
            row = File(
                user_id=user.id, origin=FileOrigin.USER_UPLOAD, source=Source.MANUAL, filename=note.filename,
                content_type=_CONTENT_TYPES[note.kind], size_bytes=len(data), storage_key=key, sha256=sha,
                course_id=course.id, term_id=course.term_id, week_no=note.week, modified_at=when, created_at=when,
                updated_at=when,
            )
            session.add(row)
            session.flush()
            session.add(FileText(file_id=row.id, method=extracted.method, text=extracted.text,
                                 char_count=extracted.char_count, truncated=extracted.truncated, error=extracted.error))
            notes[note.key] = row
        session.flush()
        # 유사 파일 정리함: 앱이 올린 뒤 하는 것과 같은 찾기로 쌍을 만든다
        pairs = find_new_pairs(session, user.id)
        expected = {tuple(sorted((notes[a].id, notes[b].id), key=str)) for a, b in SIMILAR_PAIRS}
        found = {(p.file_a_id, p.file_b_id) for p in session.scalars(sa.select(SimilarPair).where(SimilarPair.user_id == user.id))}
        if found != expected:
            raise SeedError(f"유사 파일 쌍이 예상과 다릅니다(예상 {len(expected)}쌍, 찾음 {len(found)}쌍)")

        # ---- 11/28 파일 처리 단계 시연 데이터(LLM·Whisper 호출 없음, 결과 꼴 그대로 넣은 합성 값) ----
        _seed_enrich(session, user, courses, specs, now, storage=storage, storage_dir=storage_dir if write_files else None)

        # ---- AI 산출물(LLM 호출 없음) ----
        for index, spec in enumerate(_artifact_specs()):
            data = _validated(spec["tool"], spec["data"])
            course = courses[spec["course"]]
            created_at = now - timedelta(days=3) + timedelta(hours=5 * index)
            artifact = Artifact(
                user_id=user.id, kind=TOOLS[spec["tool"]].kind, title=spec["title"], course_id=course.id,
                week_no=spec["week_to"] or spec["week_from"], is_public=False, created_at=created_at, updated_at=created_at,
                content={
                    "version": 1, "tool": spec["tool"], "model": SYNTHETIC_MODEL,
                    "week_from": spec["week_from"], "week_to": spec["week_to"],
                    "sources": [{"key": f"file:{notes[k].id}", "title": notes[k].filename} for k in spec["sources"]],
                    "note_sources": [], "data": data, "edited": False, "synthetic": True,
                },
            )
            session.add(artifact)
            session.flush()
            if spec["tool"] == "quiz":
                # created_at도 하루 전으로(돌린 시각이면 지표가 시연 계정을 '오늘 활동한 사용자'로 센다)
                session.add(QuizAttempt(artifact_id=artifact.id, user_id=user.id, method=QuizMethod.AI, total=6, correct=4,
                                        started_at=now - timedelta(days=1), finished_at=now - timedelta(days=1) + timedelta(minutes=6),
                                        created_at=now - timedelta(days=1), details=[]))

        # ---- 포트폴리오 ----
        team = TEMPLATES["team_project_v1"]
        p1 = Project(
            user_id=user.id, kind=ProjectKind.TEAM_PROJECT, template_key=team.key, title="정렬·탐색 알고리즘 시각화 웹",
            summary="자료구조 수업 팀 과제로 만든, 정렬과 이진 탐색 트리의 동작을 단계별로 보여 주는 웹 페이지(시연용 합성 데이터)",
            role="정렬 애니메이션과 이진 탐색 트리 화면 구현", start_date=date(2025, 4, 7), end_date=date(2025, 6, 13),
            status=ProjectStatus.COMPLETED, related_course_id=courses["ds"].id, is_public=True,
            sections=clean_sections(team, [
                {"key": "overview", "body": "세 명이 한 팀으로 정렬 알고리즘 다섯 가지와 이진 탐색 트리의 삽입·삭제를 "
                                             "한 단계씩 움직여 보여 주는 웹 페이지를 만들었다. 수업 시간에 실제로 띄워 설명하는 데 썼다."},
                {"key": "tech", "body": "TypeScript, React, Canvas API"},
                {"key": "retro", "body": "애니메이션 속도를 사용자가 조절할 수 있게 한 것이 가장 반응이 좋았다. "
                                          "트리가 커지면 화면 밖으로 나가는 문제는 끝내 다 풀지 못했다."},
            ]),
        )
        personal = TEMPLATES["personal_project_v1"]
        p2 = Project(
            user_id=user.id, kind=ProjectKind.PERSONAL_PROJECT, template_key=personal.key, title="B+ 트리 인덱스 직접 구현해 보기",
            summary="데이터베이스시스템 10주차 내용을 바탕으로 B+ 트리의 삽입과 검색을 직접 구현하고 있는 개인 프로젝트(시연용 합성 데이터)",
            start_date=date(2026, 10, 26), status=ProjectStatus.IN_PROGRESS, related_course_id=courses["dbsys"].id,
            is_public=True,
            sections=clean_sections(personal, [
                {"key": "overview", "body": "차수를 바꿀 수 있는 B+ 트리를 만들고, 노드가 넘칠 때 나누는 과정과 범위 검색을 시험으로 확인한다."},
                {"key": "tech", "body": "Python, pytest"},
            ]),
        )
        session.add_all([p1, p2])
        session.flush()
        session.add(ProjectLink(project_id=p1.id, label="저장소(예시 주소)", url="https://example.com/damoa-demo/sort-visualizer", position=0))
        for pos, name in enumerate(("연결리스트_구현_보고서.pdf", "이진탐색트리_보고서.docx")):
            session.add(ProjectFile(project_id=p1.id, file_id=sub_files[name].id, position=pos))
        session.add(ProjectFile(project_id=p2.id, file_id=sub_files["SQL_실습1_결과.pdf"].id, position=0))

        toeic_expires = today + timedelta(days=20)  # 홈의 만료 알림(30일 전부터)을 보여 주려고 늘 20일 남게
        session.add_all([
            ProfileItem(user_id=user.id, kind=ProfileItemKind.AWARD, title="교내 프로그래밍 경진대회 장려상",
                        issuer="가상대학교 소프트웨어학부(합성)", acquired_on=date(2025, 11, 21), is_public=True),
            ProfileItem(user_id=user.id, kind=ProfileItemKind.CERTIFICATION, title="정보처리기사", issuer="한국산업인력공단",
                        acquired_on=date(2026, 6, 19), is_public=True),
            ProfileItem(user_id=user.id, kind=ProfileItemKind.LANGUAGE_SCORE, title="TOEIC", issuer="ETS", score="870",
                        acquired_on=_years_before(toeic_expires, 2), expires_on=toeic_expires, notify_days_before=30,
                        is_public=True),
        ])
        session.add(PublicProfile(
            user_id=user.id, slug=slug, is_enabled=True, public_name=DEMO_DISPLAY_NAME,
            affiliation="가상대학교 소프트웨어학부(시연용 합성 데이터)",
            headline="다모아 시연을 위해 만든 가상의 학생입니다. 실제 인물이 아닙니다.",
        ))
        session.flush()
        counts = demo_row_counts(session, user.id)
        if commit:
            session.commit()
        else:
            session.rollback()
    except BaseException:
        session.rollback()
        raise
    return SeedReport(user_id=user.id, created_user=created, storage=storage, deleted=deleted, counts=counts,
                      similar_pairs=pairs, files_written=files_written, notes=report_notes)


# ===========================================================================
# 명령줄
# ===========================================================================


def _describe(url: str) -> tuple[str, bool]:
    """(출력용 설명, 원격 DB인지). 계정·비밀번호는 출력하지 않는다."""
    from sqlalchemy.engine import make_url

    parsed = make_url(url)
    if parsed.get_backend_name() == "sqlite":
        return f"SQLite 파일 {Path(parsed.database or ':memory:').name}", False
    host = parsed.host or "localhost"
    return f"{parsed.get_backend_name()} (호스트 {host}, DB {parsed.database})", host not in _LOCAL_HOSTS


def _check_schema(engine: sa.Engine) -> None:
    """표가 있고 마이그레이션이 최신인지. 아니면 SeedError(넣기 전에 멈춤)."""
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    inspector = sa.inspect(engine)
    if not inspector.has_table("users"):
        raise SeedError("DB에 표가 없습니다. 먼저 backend 폴더에서 alembic upgrade head를 돌리세요")
    if inspector.has_table("alembic_version"):
        cfg = Config(str(BACKEND_DIR / "alembic.ini"))
        cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
        heads = set(ScriptDirectory.from_config(cfg).get_heads())
        with engine.connect() as conn:
            current = {row[0] for row in conn.execute(sa.text("SELECT version_num FROM alembic_version"))}
        if current != heads:
            raise SeedError("DB 마이그레이션이 이 저장소의 최신과 다릅니다. 같은 커밋의 서버가 마이그레이션을 올린 뒤 돌리세요")


def pick_storage(mode: str, url: str) -> str:
    if mode != "auto":
        return mode
    if os.environ.get("BLOB_READ_WRITE_TOKEN") or os.environ.get("VERCEL"):
        return "none"  # 배포 서버 설정: 실물은 Blob에 있어야 하는데 이 스크립트는 Blob에 올리지 않는다
    _, remote = _describe(url)
    return "none" if remote else "local"


def _print_report(report: SeedReport, *, dry_run: bool) -> None:
    head = "넣어 보고 되돌림(--dry-run, 바뀐 것 없음)" if dry_run else ("새 시연 계정을 만들었습니다" if report.created_user else "시연 계정을 처음 상태로 되돌렸습니다")
    print(head)
    print(f"- 계정 id: {report.user_id} (이메일·비밀번호는 출력하지 않음)")
    print(f"- 표시 이름: {DEMO_DISPLAY_NAME}")
    if report.deleted:
        print("- 지운 행: " + ", ".join(f"{k} {v}" for k, v in sorted(report.deleted.items())))
    print("- 지금 행 수: " + ", ".join(f"{k} {v}" for k, v in report.counts.items()))
    print(f"- 유사 파일 쌍: {report.similar_pairs}")
    if report.storage == "local":
        print(f"- 실물 파일: 저장 폴더에 새로 쓴 파일 {report.files_written}개(같은 내용은 이미 있음)")
    else:
        print("- 실물 파일: 넣지 않음(본문 글자만). 화면의 미리보기는 되고 '원본 열기'는 없습니다")
    print(f"- 리허설 중 화면에서 올린 파일의 Blob 경로(되돌려도 Blob에는 남음): u/{report.user_id}/")
    for note in report.notes:
        print(f"- 참고: {note}")


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="시연용 합성 데이터 계정 만들기·되돌리기")
    parser.add_argument("--database-url", help="대상 DB. 없으면 DATABASE_URL 환경변수, 그다음 backend/.env")
    parser.add_argument("--email", help="시연 계정 이메일. 없으면 DEMO_EMAIL 환경변수")
    parser.add_argument("--password", help="새 비밀번호(셸 기록에 남으니 DEMO_PASSWORD 환경변수를 권장). 없으면 DEMO_PASSWORD, "
                                           "그것도 없으면 기존 계정의 비밀번호를 그대로 둔다")
    parser.add_argument("--slug", default=os.environ.get("DEMO_SLUG", DEFAULT_SLUG), help=f"공개 프로필 주소(기본 {DEFAULT_SLUG})")
    parser.add_argument("--storage", choices=("auto", "local", "none"), default="auto",
                        help="필기 파일 실물: local(저장 폴더에 씀) / none(본문만) / auto(로컬 DB면 local)")
    parser.add_argument("--storage-dir", help="local일 때 저장 폴더(기본: 앱 설정 STORAGE_DIR)")
    parser.add_argument("--now", help="기준 시각(ISO 8601, 리허설·시험용). 기본은 지금")
    parser.add_argument("--dry-run", action="store_true", help="넣어 보고 되돌린다(DB와 파일을 바꾸지 않음)")
    parser.add_argument("--yes", action="store_true", help="원격 DB(운영·스테이징)에 쓰는 것을 확인함")
    args = parser.parse_args(list(argv) if argv is not None else None)

    from app.db import make_engine

    url = Settings(DATABASE_URL=args.database_url).DATABASE_URL if args.database_url else settings.DATABASE_URL
    where, remote = _describe(url)
    email = args.email or os.environ.get("DEMO_EMAIL") or ""
    password = args.password or os.environ.get("DEMO_PASSWORD") or None
    if not email:
        print("시연 계정 이메일이 없습니다. --email 또는 DEMO_EMAIL 환경변수로 주세요.")
        return 2
    print(f"대상 DB: {where}")
    if remote and not args.yes and not args.dry_run:
        print("원격 DB입니다. 승인을 받은 뒤 --yes를 붙여 다시 돌리세요(먼저 --dry-run으로 확인할 수 있음).")
        return 2
    storage = pick_storage(args.storage, url)
    storage_dir = Path(args.storage_dir).resolve() if args.storage_dir else Path(settings.STORAGE_DIR)
    if storage == "local":
        print(f"실물 저장 폴더: {storage_dir}")
    now = datetime.fromisoformat(args.now) if args.now else None
    if now is not None and now.tzinfo is None:
        now = now.replace(tzinfo=KST)

    # 오류 문구에 SQL 인자(이메일, 비밀번호 해시)가 찍히지 않게
    engine = make_engine(url, hide_parameters=True)
    try:
        _check_schema(engine)
        with Session(bind=engine, autoflush=False, expire_on_commit=False) as session:
            report = run_seed(session, email=email, password=password, slug=args.slug, now=now, storage=storage,
                              storage_dir=storage_dir, write_files=not args.dry_run, commit=not args.dry_run)
    except SeedError as exc:
        print(f"멈춤: {exc}")
        return 1
    except sa.exc.SQLAlchemyError as exc:
        # 한 트랜잭션이라 실패하면 아무것도 바뀌지 않는다(run_seed가 되돌림). 비밀값 없이 종류만 알린다
        print(f"멈춤: DB 오류({type(exc).__name__}). 아무것도 바꾸지 않았습니다. 연결을 확인하고 다시 돌리세요.")
        return 1
    finally:
        engine.dispose()
    _print_report(report, dry_run=args.dry_run)
    return 0


if __name__ == "__main__":
    sys.exit(main())
