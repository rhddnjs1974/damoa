"""레지스트리, Moodle 스텁, 경계 규칙(integrations는 DB·domain을 import하지 않음)."""

import inspect
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.integrations.lms.base import (
    LmsAdapter,
    LmsAttachment,
    LmsCapability,
    LmsNotSupportedError,
    LmsProvider,
)
from app.integrations.lms.canvas.adapter import CanvasAdapter
from app.integrations.lms.moodle.adapter import MoodleAdapter
from app.integrations.lms.registry import get_adapter
from tests.integrations.canvas_fake import BASE_URL, FAKE_TOKEN, FakeCanvas, load_fixture


def _settings(**extra):
    return SimpleNamespace(
        CANVAS_BASE_URL=BASE_URL, CANVAS_ACCESS_TOKEN=FAKE_TOKEN, CANVAS_SESSION_COOKIE=None, **extra
    )


@pytest.mark.parametrize("provider", ["canvas", "CANVAS", LmsProvider.CANVAS])
def test_get_adapter_canvas(provider):
    fake = FakeCanvas()
    fake.add_json("/api/v1/users/self", load_fixture("users_self.json"))
    with get_adapter(provider, _settings(), transport=fake.transport) as adapter:
        assert isinstance(adapter, CanvasAdapter)
        assert adapter.get_current_user().external_id == "1001"


def test_get_adapter_unknown_provider():
    with pytest.raises(LmsNotSupportedError):
        get_adapter("blackboard", _settings())


def test_get_adapter_moodle():
    adapter = get_adapter("moodle", _settings(MOODLE_BASE_URL="https://moodle.test/"))
    assert isinstance(adapter, MoodleAdapter)
    assert isinstance(adapter, LmsAdapter)
    assert adapter.base_url == "https://moodle.test"


# --- Moodle 스텁 -------------------------------------------------------------------

MOODLE_CALLS = [
    ("get_current_user", (), "core_webservice_get_site_info"),
    ("list_courses", (), "core_enrol_get_users_courses"),
    ("list_assignments", ("1",), "mod_assign_get_assignments"),
    ("list_modules", ("1",), "core_course_get_contents"),
    ("list_todo", (), "core_calendar_get_action_events_by_timesort"),
    ("download_attachment", (LmsAttachment(external_id="1", filename="a.pdf"),), "pluginfile.php"),
    ("list_course_files", ("1",), "core_course_get_contents"),
]


@pytest.mark.parametrize(("method", "args", "ws_function"), MOODLE_CALLS)
def test_moodle_stub_raises_not_supported_and_documents_ws_function(method, args, ws_function):
    adapter = MoodleAdapter("https://moodle.test")
    with pytest.raises(LmsNotSupportedError):
        getattr(adapter, method)(*args)
    assert ws_function in inspect.getdoc(getattr(MoodleAdapter, method))


def test_moodle_assignments_doc_mentions_submission_status():
    assert "mod_assign_get_submission_status" in inspect.getdoc(MoodleAdapter.list_assignments)


def test_moodle_supports_nothing_yet():
    adapter = MoodleAdapter()
    assert adapter.provider is LmsProvider.MOODLE
    assert not any(adapter.supports(c) for c in LmsCapability)
    with pytest.raises(LmsNotSupportedError):
        adapter.require(LmsCapability.COURSES)


# --- 경계 규칙 ----------------------------------------------------------------------

LMS_DIR = Path(__file__).resolve().parents[2] / "app" / "integrations" / "lms"
FORBIDDEN_IMPORT = re.compile(r"^\s*(from|import)\s+(app\.domain|app\.db|sqlalchemy)\b", re.MULTILINE)


def test_lms_integration_does_not_import_db_or_domain():
    offenders = [
        str(path.relative_to(LMS_DIR))
        for path in LMS_DIR.rglob("*.py")
        if FORBIDDEN_IMPORT.search(path.read_text(encoding="utf-8"))
    ]
    assert offenders == []


def test_base_interface_does_not_import_httpx():
    # 도메인이 의존하는 인터페이스(base.py)는 HTTP 라이브러리와 무관해야 한다
    text = (LMS_DIR / "base.py").read_text(encoding="utf-8")
    assert not re.search(r"^\s*(from|import)\s+httpx\b", text, re.MULTILINE)
