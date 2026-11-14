"""CanvasAdapter: 인수인계 4.2의 엔드포인트·파라미터를 그대로 부르는지, DTO로 잘 돌려주는지."""

import httpx
import pytest

from app.integrations.lms.base import (
    LmsAdapter,
    LmsAttachment,
    LmsAuthError,
    LmsCapability,
    LmsError,
    LmsPermissionError,
    LmsProvider,
    ModuleItemKind,
    SubmissionState,
)
from tests.integrations.canvas_fake import BASE_URL, FAKE_TOKEN, link_header, load_fixture


def test_adapter_implements_interface_and_capabilities(canvas_adapter):
    assert isinstance(canvas_adapter, LmsAdapter)
    assert canvas_adapter.provider is LmsProvider.CANVAS
    assert canvas_adapter.supports(LmsCapability.COURSES)
    assert canvas_adapter.supports(LmsCapability.SUBMISSION_ATTACHMENTS)
    # 학생 권한으로 강의자료 파일 목록은 401 → 지원 목록에서 뺀다
    assert not canvas_adapter.supports(LmsCapability.COURSE_FILES)


def test_get_current_user(fake_canvas, canvas_adapter):
    fake_canvas.add_json("/api/v1/users/self", load_fixture("users_self.json"))
    user = canvas_adapter.get_current_user()
    assert user.external_id == "1001"
    assert user.name == "테스트 학생"
    request = fake_canvas.requests[0]
    assert request.url.path == "/api/v1/users/self"
    assert request.headers["Authorization"] == f"Bearer {FAKE_TOKEN}"


def test_list_courses_uses_exact_params_and_all_pages(fake_canvas, canvas_adapter):
    next_url = f"{BASE_URL}/api/v1/courses?page=2&per_page=100&include%5B%5D=term"
    fake_canvas.add_json("/api/v1/courses", load_fixture("courses_page1.json"), headers={"Link": link_header(next=next_url)})
    fake_canvas.add_json("/api/v1/courses", load_fixture("courses_page2.json"), page="2")

    courses = canvas_adapter.list_courses()

    first = fake_canvas.requests[0]
    assert first.url.path == "/api/v1/courses"
    assert first.url.params["per_page"] == "100"
    assert first.url.params.get_list("include[]") == ["term"]
    assert len(fake_canvas.requests) == 2
    assert [c.external_id for c in courses] == ["201", "202", "203", "204", "205", "206"]
    assert courses[0].term.name == "2026년 2학기"
    assert courses[0].html_url == f"{BASE_URL}/courses/201"


def test_list_assignments_uses_exact_params(fake_canvas, canvas_adapter):
    fake_canvas.add_json("/api/v1/courses/201/assignments", load_fixture("assignments.json"))

    assignments = canvas_adapter.list_assignments("201")

    request = fake_canvas.requests[0]
    assert request.url.params["per_page"] == "50"
    assert request.url.params.get_list("include[]") == ["submission"]
    states = [a.submission.state if a.submission else None for a in assignments]
    assert states == [SubmissionState.GRADED, SubmissionState.SUBMITTED, SubmissionState.UNSUBMITTED, None]
    assert all(a.course_external_id == "201" for a in assignments)


def test_list_modules_with_items_url_fallback(fake_canvas, canvas_adapter):
    fake_canvas.add_json("/api/v1/courses/201/modules", load_fixture("modules.json"))
    fake_canvas.add_json("/api/v1/courses/201/modules/802/items", load_fixture("module_802_items.json"))

    modules = canvas_adapter.list_modules("201")

    first = fake_canvas.requests[0]
    assert first.url.path == "/api/v1/courses/201/modules"
    assert first.url.params.get_list("include[]") == ["items"]
    assert first.url.params["per_page"] == "50"
    # items가 들어 있는 801은 추가 요청 없음, items_count=0인 803도 요청 없음, 802만 items_url로 보충
    assert [r.url.path for r in fake_canvas.requests] == [
        "/api/v1/courses/201/modules",
        "/api/v1/courses/201/modules/802/items",
    ]
    assert [m.external_id for m in modules] == ["801", "802", "803"]
    assert len(modules[0].items) == 9
    assert [i.kind for i in modules[1].items] == [
        ModuleItemKind.EXTERNAL_TOOL,
        ModuleItemKind.EXTERNAL_TOOL,
        ModuleItemKind.OTHER,
    ]
    assert modules[2].items == ()
    assert modules[2].state == "locked"


def test_list_modules_builds_items_path_when_items_url_missing(fake_canvas, canvas_adapter):
    module = {"id": 804, "name": "items_url 없는 모듈", "position": 4, "items_count": 3}
    fake_canvas.add_json("/api/v1/courses/201/modules", [module])
    fake_canvas.add_json("/api/v1/courses/201/modules/804/items", load_fixture("module_802_items.json"))

    (result,) = canvas_adapter.list_modules("201")

    assert len(result.items) == 3
    assert fake_canvas.requests[1].url.path == "/api/v1/courses/201/modules/804/items"


def test_list_todo(fake_canvas, canvas_adapter):
    fake_canvas.add_json("/api/v1/users/self/todo", load_fixture("todo.json"))
    todo = canvas_adapter.list_todo()
    assert fake_canvas.requests[0].url.path == "/api/v1/users/self/todo"
    assert [t.title for t in todo] == ["테스트 과제 3 (미제출)", "테스트 퀴즈 1", "조교 채점 과제"]


def test_list_course_files_401_raises_permission_error(fake_canvas, canvas_adapter):
    fake_canvas.add_json("/api/v1/courses/201/files", load_fixture("error_unauthorized_action.json"), status=401)
    with pytest.raises(LmsPermissionError) as exc_info:
        canvas_adapter.list_course_files("201")
    assert exc_info.value.status_code == 401
    assert exc_info.value.path == "/api/v1/courses/201/files"


def test_list_course_files_401_without_body_is_still_permission_error(fake_canvas, canvas_adapter):
    fake_canvas.add_text("/api/v1/courses/201/files", "", status=401)
    with pytest.raises(LmsPermissionError):
        canvas_adapter.list_course_files("201")


def test_course_id_is_url_quoted(fake_canvas, canvas_adapter):
    fake_canvas.add_json("/api/v1/courses/201/assignments", [])
    canvas_adapter.list_assignments("201")
    with pytest.raises(LmsError):  # '/'가 섞인 id로 다른 경로를 부르지 않는다(404 → LmsError)
        canvas_adapter.list_assignments("201/../../users/self")
    assert fake_canvas.requests[1].url.raw_path.startswith(b"/api/v1/courses/201%2F")


# --- 첨부 파일 다운로드 -----------------------------------------------------------------


def _attachment(url: str | None) -> LmsAttachment:
    return LmsAttachment(external_id="9001", filename="보고서_최종.pdf", download_url=url)


def test_download_follows_redirect_without_leaking_auth_to_file_host(fake_canvas, canvas_adapter):
    fake_canvas.add(
        "/files/9001/download",
        lambda request: httpx.Response(302, headers={"Location": "https://files.example.test/blob/9001?sig=FAKE"}),
    )
    fake_canvas.add(
        "/blob/9001",
        lambda request: httpx.Response(200, content=b"%PDF-1.4 fake"),
        host="files.example.test",
    )

    data = canvas_adapter.download_attachment(
        _attachment(f"{BASE_URL}/files/9001/download?download_frd=1&verifier=FAKE")
    )

    assert data == b"%PDF-1.4 fake"
    canvas_request, file_request = fake_canvas.requests
    assert canvas_request.headers["Authorization"] == f"Bearer {FAKE_TOKEN}"
    assert file_request.url.host == "files.example.test"
    assert "Authorization" not in file_request.headers
    assert "Cookie" not in file_request.headers


def test_download_same_host_redirect_keeps_auth(fake_canvas, canvas_adapter):
    fake_canvas.add(
        "/files/9001/download",
        lambda request: httpx.Response(302, headers={"Location": "/files/9001/blob"}),
    )
    fake_canvas.add("/files/9001/blob", lambda request: httpx.Response(200, content=b"data"))

    assert canvas_adapter.download_attachment(_attachment(f"{BASE_URL}/files/9001/download")) == b"data"
    assert all(r.headers["Authorization"] == f"Bearer {FAKE_TOKEN}" for r in fake_canvas.requests)


def test_download_redirect_to_login_is_auth_error_not_html_bytes(fake_canvas, canvas_adapter):
    # 세션 만료: 파일 주소 → /login → 학교 SSO 로그인 화면(HTML 200). 로그인 HTML을 파일로 돌려주면 안 된다.
    fake_canvas.add("/files/9/download", lambda request: httpx.Response(302, headers={"Location": "/login"}))
    fake_canvas.add(
        "/login",
        lambda request: httpx.Response(302, headers={"Location": "https://sso.example.test/xn-sso/login.php"}),
    )
    fake_canvas.add(
        "/xn-sso/login.php",
        lambda request: httpx.Response(200, headers={"Content-Type": "text/html"}, content=b"<html>login</html>"),
        host="sso.example.test",
    )

    with pytest.raises(LmsAuthError):
        canvas_adapter.download_attachment(_attachment(f"{BASE_URL}/files/9/download?download_frd=1"))
    assert [r.url.path for r in fake_canvas.requests] == ["/files/9/download"]  # 로그인 화면은 요청하지 않음


def test_download_without_url_raises(canvas_adapter):
    with pytest.raises(LmsError):
        canvas_adapter.download_attachment(_attachment(None))


def test_download_refuses_plain_http_external_host(fake_canvas, canvas_adapter):
    with pytest.raises(LmsError):
        canvas_adapter.download_attachment(_attachment("http://files.example.test/blob/1"))
    assert fake_canvas.requests == []


def test_download_size_limit(fake_canvas, canvas_adapter):
    canvas_adapter._client.max_download_bytes = 10
    fake_canvas.add("/files/1/download", lambda request: httpx.Response(200, content=b"x" * 11))
    with pytest.raises(LmsError):
        canvas_adapter.download_attachment(_attachment(f"{BASE_URL}/files/1/download"))
