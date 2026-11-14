"""Canvas(eClass) 연결 스모크 테스트 — 팀원 본인 계정 전용, 읽기(GET)만 한다.

사용법 (저장소 루트에서)
  PowerShell: backend\\.venv\\Scripts\\python.exe scripts\\canvas_smoke.py
  Git Bash:   backend/.venv/Scripts/python.exe scripts/canvas_smoke.py

옵션
  --term "2026년 2학기"   '이번 학기'를 직접 지정(기본: 학기 날짜로 추정)
  --skip-assignments      과제 개수 세기를 건너뜀(요청 수 줄이기)
  --hide-names            과목명 대신 번호만 출력(출력을 다른 사람에게 보여 줄 때)

설정 (backend/.env 또는 같은 이름의 환경변수)
  CANVAS_BASE_URL=https://eclass3.cau.ac.kr
  CANVAS_ACCESS_TOKEN=...      ← 팀원 본인 토큰(둘 중 하나)
  CANVAS_SESSION_COOKIE=...    ← 본인 브라우저 Cookie 헤더 값(둘 중 하나)

주의
  - 프로토타입 한정. 다른 사람에게 토큰을 받아 돌리지 말 것(Instructure API 정책, 인수인계 4.5).
  - 토큰·쿠키 값과 사용자 이름·id는 출력하지 않는다. 학기명·과목명(본인 화면에 보이는 것)과 개수만 출력.
  - 출력된 숫자는 연결 확인용이다. M1(동기화 정확도)의 기준값이 아니다: 동기화와 같은 API를 읽으므로
    이 숫자와 비교하면 항상 일치한다. sync_runs.verified_*에는 eClass 화면에서 사람이 직접 센 값만 넣는다.
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path

# backend/app 을 import할 수 있게 경로 추가
BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.integrations.lms.base import (  # noqa: E402
    LmsAdapter,
    LmsAuthError,
    LmsCourse,
    LmsError,
    LmsTerm,
    SubmissionState,
    unique_terms,
)

NO_TERM = "(학기 정보 없음)"
_FAR_FUTURE = datetime.max.replace(tzinfo=UTC)


def _term_key(term: LmsTerm | None) -> str | None:
    if term is None:
        return None
    return term.external_id if term.external_id is not None else f"name:{term.name}"


def _term_label(term: LmsTerm | None) -> str:
    if term is None or not term.name:
        return NO_TERM
    return f"{term.name} (기본 학기)" if term.is_default else term.name


def pick_current_term(terms: Sequence[LmsTerm], now: datetime, wanted: str | None = None) -> tuple[LmsTerm | None, str]:
    """이번 학기와 고른 이유. wanted가 있으면 이름으로, 없으면 날짜로 추정."""
    if wanted:
        for term in terms:
            if term.name == wanted:
                return term, "--term 지정"
        return None, f"--term '{wanted}'와 같은 이름의 학기가 없음"
    candidates = [t for t in terms if not t.is_default and t.start_at is not None]
    ongoing = [t for t in candidates if t.start_at <= now and (t.end_at is None or now <= t.end_at)]
    if ongoing:
        return max(ongoing, key=lambda t: t.start_at), "오늘 날짜가 학기 기간 안"
    started = [t for t in candidates if t.start_at <= now]
    if started:
        return max(started, key=lambda t: t.start_at), "가장 최근에 시작한 학기"
    return None, "학기 날짜 정보가 없어 추정 불가(--term으로 지정)"


def run(
    adapter: LmsAdapter,
    *,
    term_name: str | None = None,
    skip_assignments: bool = False,
    hide_names: bool = False,
    now: datetime | None = None,
    out: Callable[[str], None] = print,
) -> int:
    now = now or datetime.now(UTC)

    adapter.get_current_user()  # 연결 확인(이름·id는 출력하지 않음)
    out("사용자 확인: OK")

    courses = adapter.list_courses()
    out(f"전체 과목 수: {len(courses)}")

    # 학기별 과목 수 (학기 시작일 순, 날짜 없는 학기는 뒤로)
    counts = Counter(_term_key(c.term) for c in courses)
    ordered = sorted(unique_terms(courses), key=lambda t: (t.start_at or _FAR_FUTURE, t.name or ""))
    out("학기별 과목 수:")
    for term in ordered:
        out(f"  {_term_label(term)}: {counts[_term_key(term)]}")
    if counts[None]:
        out(f"  {NO_TERM}: {counts[None]}")
    restricted = sum(1 for c in courses if c.access_restricted)
    if restricted:
        out(f"  (그중 접근 제한 과목: {restricted})")

    current, reason = pick_current_term(ordered, now, term_name)
    if current is None:
        out(f"이번 학기: 알 수 없음 — {reason}")
    else:
        current_courses = [c for c in courses if c.term is not None and c.term.external_id == current.external_id]
        out(f"이번 학기: {_term_label(current)} ({reason}), 과목 {len(current_courses)}개")
        if not skip_assignments:
            _print_assignments(adapter, current_courses, hide_names, out)

    todo = adapter.list_todo()
    out(f"할 일(todo): {len(todo)}개")
    out("참고: 위 개수는 연결 확인용입니다. M1의 sync_runs.verified_*에는 eClass 화면에서 직접 센 값만 넣으세요.")
    return 0


def _print_assignments(
    adapter: LmsAdapter, courses: Sequence[LmsCourse], hide_names: bool, out: Callable[[str], None]
) -> None:
    total = 0
    for index, course in enumerate(courses, start=1):
        assignments = adapter.list_assignments(course.external_id)
        total += len(assignments)
        states = Counter(a.submission.state if a.submission else None for a in assignments)
        done = states[SubmissionState.SUBMITTED] + states[SubmissionState.GRADED] + states[SubmissionState.PENDING_REVIEW]
        name = f"과목 {index}" if hide_names else (course.name or f"과목 {index}")
        out(f"  - {name}: 과제 {len(assignments)}개 (제출 {done}, 미제출 {states[SubmissionState.UNSUBMITTED]})")
    out(f"  이번 학기 과제 합계: {total}개")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Canvas(eClass) 연결 스모크 테스트(읽기 전용)")
    parser.add_argument("--term", help='이번 학기 이름(예: "2026년 2학기")')
    parser.add_argument("--skip-assignments", action="store_true", help="과제 개수 세기 생략")
    parser.add_argument("--hide-names", action="store_true", help="과목명 숨기기")
    args = parser.parse_args(argv)

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")  # 콘솔 인코딩에 없는 글자는 ?로

    from app.config import settings
    from app.integrations.lms.registry import get_adapter

    try:
        adapter = get_adapter("canvas", settings)
    except (LmsError, ValueError) as exc:  # 메시지에는 비밀값이 들어가지 않는다
        print(f"설정 오류: {exc}")
        return 1

    print(f"Canvas: {getattr(adapter, 'base_url', '?')} (인증 방식: {getattr(adapter, 'auth_label', '?')})")
    try:
        with adapter:
            return run(adapter, term_name=args.term, skip_assignments=args.skip_assignments, hide_names=args.hide_names)
    except LmsAuthError as exc:
        print(f"인증 실패: {exc}\n→ backend/.env의 토큰/쿠키가 맞는지, 만료되지 않았는지 확인하세요(값은 출력하지 않음).")
        return 2
    except LmsError as exc:
        print(f"Canvas 오류({type(exc).__name__}): {exc}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
