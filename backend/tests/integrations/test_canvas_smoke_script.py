"""scripts/canvas_smoke.py: 가짜 Canvas로 돌려서 개수 출력과 비밀값·이름 비노출을 확인(실제 네트워크 없음)."""

import importlib.util
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.integrations.lms.base import LmsTerm
from tests.integrations.canvas_fake import BASE_URL, FAKE_TOKEN, link_header, load_fixture

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "canvas_smoke.py"
NOW = datetime(2026, 10, 29, 3, 0, tzinfo=UTC)


@pytest.fixture(scope="module")
def smoke():
    spec = importlib.util.spec_from_file_location("canvas_smoke", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def populated(fake_canvas):
    next_url = f"{BASE_URL}/api/v1/courses?page=2&per_page=100&include%5B%5D=term"
    fake_canvas.add_json("/api/v1/users/self", load_fixture("users_self.json"))
    fake_canvas.add_json("/api/v1/courses", load_fixture("courses_page1.json"), headers={"Link": link_header(next=next_url)})
    fake_canvas.add_json("/api/v1/courses", load_fixture("courses_page2.json"), page="2")
    fake_canvas.add_json("/api/v1/courses/201/assignments", load_fixture("assignments.json"))
    fake_canvas.add_json("/api/v1/users/self/todo", load_fixture("todo.json"))
    return fake_canvas


def test_smoke_run_prints_counts_without_secrets(smoke, populated, canvas_adapter):
    lines: list[str] = []
    assert smoke.run(canvas_adapter, now=NOW, out=lines.append) == 0
    output = "\n".join(lines)

    assert "전체 과목 수: 6" in output
    assert "  2025년 2학기: 1" in output
    assert "  2026년 2학기: 1" in output
    assert "  2026년 하계계절학기: 1" in output
    assert "  Default Term (기본 학기): 1" in output
    assert "  (학기 정보 없음): 2" in output
    assert "이번 학기: 2026년 2학기" in output
    assert "테스트 자료구조 01분반: 과제 4개 (제출 2, 미제출 1)" in output
    assert "이번 학기 과제 합계: 4개" in output
    assert "할 일(todo): 3개" in output
    # 비밀값·사용자 이름·서명 URL은 출력하지 않는다
    assert FAKE_TOKEN not in output
    assert "테스트 학생" not in output
    assert "verifier" not in output


def test_smoke_hide_names(smoke, populated, canvas_adapter):
    lines: list[str] = []
    smoke.run(canvas_adapter, now=NOW, hide_names=True, out=lines.append)
    output = "\n".join(lines)
    assert "과목 1: 과제 4개" in output
    assert "테스트 자료구조" not in output


def test_pick_current_term(smoke):
    fall = LmsTerm("31", "2026년 2학기", datetime(2026, 8, 31, tzinfo=UTC), datetime(2026, 12, 20, tzinfo=UTC))
    spring = LmsTerm("29", "2026년 1학기", datetime(2026, 2, 28, tzinfo=UTC), datetime(2026, 6, 20, tzinfo=UTC))
    default = LmsTerm("1", "Default Term", datetime(2000, 1, 1, tzinfo=UTC), None, is_default=True)
    terms = [spring, fall, default]

    assert smoke.pick_current_term(terms, NOW)[0] is fall
    assert smoke.pick_current_term(terms, datetime(2026, 7, 10, tzinfo=UTC))[0] is spring  # 방학 → 최근 학기
    assert smoke.pick_current_term(terms, NOW, "2026년 1학기")[0] is spring
    assert smoke.pick_current_term(terms, NOW, "없는 학기")[0] is None
    assert smoke.pick_current_term([default], NOW)[0] is None


def test_smoke_main_without_credentials_exits_before_network(smoke, monkeypatch, capsys):
    from app.config import settings

    monkeypatch.setattr(settings, "CANVAS_ACCESS_TOKEN", None)
    monkeypatch.setattr(settings, "CANVAS_SESSION_COOKIE", None)
    assert smoke.main([]) == 1
    assert "설정 오류" in capsys.readouterr().out
