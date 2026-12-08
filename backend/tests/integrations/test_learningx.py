"""eClass(LearningX) 강의 자료 받기 테스트(app/integrations/lms/canvas/learningx.py). 네트워크 없음, 합성 응답.

12/6 실측 순서를 흉내 낸다: 서명된 런치 주소 → LTI 폼 POST(Origin·Referer 필요) → xn_api_token 쿠키 →
목록(include_detail=true 필요) → commons/contents의 download_url → 307 → 파일(eClass 뷰어 Referer 필요).
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.integrations.lms.base import LmsAuthError, LmsError, LmsPermissionError
from app.integrations.lms.canvas.learningx import (
    BROWSER_UA,
    LectureMaterial,
    item_id_of,
    open_learningx,
    tool_of,
)

BASE = "https://eclass3.example.ac.kr"
VIEW = f"{BASE}/learningx/lti/lecture_attendance/items/view/77"
TOKEN = "FAKE-LX-TOKEN"
PDF = b"%PDF-1.4 fake lecture slides"

FORM = f"""<html><body onload="document.forms[0].submit()">
<form action="{BASE}/learningx/lti/lecture_attendance" method="post">
<input type="hidden" name="oauth_consumer_key" value="k">
<input type="hidden" name="oauth_signature" value="s">
<input type="hidden" name="lti_message_type" value="basic-lti-launch-request">
</form></body></html>"""

ITEMS = {
    "attendance_items": [
        {"item_id": 77, "title": "1주차 강의안", "week_position": 1, "published": True,
         "item_content_data": {"content_id": "c1", "content_type": "pdf", "file_name": "1주차.pdf",
                               "updated_at": "2026-09-02T01:00:00Z"}},
        {"item_id": 78, "title": "1주차 영상", "week_position": 1, "published": True, "use_attendance": True,
         "due_at": "2026-09-08T14:59:59Z", "late_at": "2026-09-15T14:59:59Z",
         "item_content_data": {"content_id": "v1", "content_type": "mp4", "duration": 1830.5}},
        {"item_id": 79, "title": "안 쓰는 칸", "week_position": 99, "published": False,
         "item_content_data": {"content_id": "c9", "content_type": "file"}},
    ],
    "counts": {},
}


class Server:
    """합성 eClass. 받은 요청을 남긴다."""

    def __init__(self, **overrides: Any) -> None:
        self.requests: list[httpx.Request] = []
        self.overrides = overrides

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = request.url
        path = url.path
        if url.host == "eclass3.example.ac.kr":
            if path == "/courses/1/external_tools/sessionless_launch":
                if "login" in self.overrides:
                    return httpx.Response(302, headers={"location": f"{BASE}/login/canvas"})
                return httpx.Response(200, text=FORM)
            if path == "/learningx/lti/lecture_attendance" and request.method == "POST":
                ok = (request.headers.get("origin") == BASE and request.headers.get("referer", "").startswith(BASE)
                      and request.headers.get("user-agent") == BROWSER_UA and b"oauth_signature=s" in request.content)
                if not ok:
                    return httpx.Response(500, text="no")
                return httpx.Response(302, headers={"location": VIEW, "set-cookie": f"xn_api_token={TOKEN}; Path=/; Secure"})
            if path == "/learningx/lti/lecture_attendance/items/view/77":
                return httpx.Response(200, text="<html><div id='root'></div></html>")
            if request.headers.get("authorization") != f"Bearer {TOKEN}":
                return httpx.Response(401, json={})
            if path == "/learningx/api/v1/courses/1/attendance_items":
                if url.params.get("include_detail") != "true":
                    return httpx.Response(500, json={})
                return httpx.Response(200, json=ITEMS)
            if path == "/learningx/api/v1/courses/1/attendance_items/summary":
                if url.params.get("user_id") != "4321":
                    return httpx.Response(500, json={})
                return httpx.Response(200, json={"attendance_summaries": {
                    "77": {"item_id": 77, "attendance_status": "none"},
                    "78": {"item_id": 78, "attendance_status": "late"},
                    "79": {"item_id": 79, "attendance_status": "<script>"},
                }})
            if path == "/learningx/api/v1/courses/2/attendance_items":
                return httpx.Response(403, json={})
            if path == "/learningx/api/v1/commons/contents":
                links = {"c1": "https://ocs.example.ac.kr/dl/c1", "c2": "https://evil.example.com/dl/c2",
                         "c3": "https://ocs.example.ac.kr/dl/big", "c4": "http://ocs.example.ac.kr/dl/c1"}
                link = links.get(url.params.get("content_id", ""))
                return httpx.Response(200, json={"result": {"download_url": link}} if link else {"result": {}})
        if url.host == "ocs.example.ac.kr":
            if path == "/dl/c1":
                return httpx.Response(307, headers={"location": "/dl2/c1"})
            if path == "/dl2/c1":
                if request.headers.get("referer") != VIEW:
                    return httpx.Response(500)
                return httpx.Response(200, content=PDF, headers={"content-disposition": 'attachment; filename="x.pdf"'})
            if path == "/dl/big":
                return httpx.Response(200, content=b"x" * 2048)
        return httpx.Response(404)


def launch(server: Server, course: str = "1") -> Any:
    calls: list[tuple[str, dict[str, str]]] = []

    def get_json(path: str, params: dict[str, str]) -> Any:
        calls.append((path, params))
        if path == "/api/v1/users/self":
            return {"id": 4321}
        return {"url": f"{BASE}/courses/1/external_tools/sessionless_launch?verifier=SIGNED"}

    lx = open_learningx(get_json, BASE, course, "555", VIEW, transport=httpx.MockTransport(server))
    return lx, calls


def material(content_id: str, **kw: Any) -> LectureMaterial:
    base: dict[str, Any] = dict(item_id="77", course_id="1", title="강의안", week_no=1, content_type="pdf",
                                content_id=content_id, file_name=None, published=True, updated_at=None)
    base.update(kw)
    return LectureMaterial(**base)


def test_launch_posts_the_lti_form_like_a_browser_and_lists_items() -> None:
    server = Server()
    lx, calls = launch(server)
    with lx:
        items = lx.list_materials("1")
    # 런치 주소는 Canvas 공식 API(내 토큰)로, 항목의 도구 id·주소를 넘겨 받는다
    # 12/8: 출석 상태 요청에 쓸 내 사용자 번호도 받는다
    assert calls == [("/api/v1/courses/1/external_tools/sessionless_launch", {"id": "555", "url": VIEW}),
                     ("/api/v1/users/self", {})]
    post = next(r for r in server.requests if r.method == "POST")
    assert post.headers["origin"] == BASE
    assert [i.content_type for i in items] == ["pdf", "mp4", "file"]
    first = items[0]
    assert (first.item_id, first.week_no, first.content_id, first.file_name) == ("77", 1, "c1", "1주차.pdf")
    assert first.downloadable
    assert not items[1].downloadable  # 영상은 받지 않는다
    assert not items[2].downloadable and items[2].week_no is None  # 감춘 항목, 이상한 주차
    # 진도·출석 보고는 보내지 않는다(런치 POST 말고는 GET만)
    assert [r.method for r in server.requests].count("POST") == 1


def test_download_follows_the_school_redirect_with_the_viewer_referer() -> None:
    lx, _ = launch(Server())
    with lx:
        data, name = lx.download(material("c1"), 1024)
        assert data == PDF
        assert name == "x.pdf"  # 목록에 파일 이름이 없으면 응답 머리의 이름
        _, named = lx.download(material("c1", file_name="1주차.pdf"), 1024)
        assert named == "1주차.pdf"


def test_download_refuses_hosts_outside_the_school_and_plain_http() -> None:
    lx, _ = launch(Server())
    with lx:
        with pytest.raises(LmsError, match="학교 밖"):
            lx.download(material("c2"), 1024)
        with pytest.raises(LmsError, match="학교 밖"):
            lx.download(material("c4"), 1024)


def test_download_stops_over_the_size_cap() -> None:
    lx, _ = launch(Server())
    with lx, pytest.raises(LmsError) as caught:
        lx.download(material("c3"), 1024)
    assert caught.value.status_code == 413


def test_download_without_a_link_is_an_error() -> None:
    lx, _ = launch(Server())
    with lx, pytest.raises(LmsError):
        lx.download(material("none"), 1024)


def test_other_course_without_permission_is_a_permission_error() -> None:
    lx, _ = launch(Server())
    with lx, pytest.raises(LmsPermissionError):
        lx.list_materials("2")


def test_launch_to_login_is_an_auth_error() -> None:
    with pytest.raises(LmsAuthError):
        launch(Server(login=True))


def test_tool_and_item_id_from_module_item_url() -> None:
    assert tool_of(VIEW)
    assert tool_of(VIEW + "?x=1")
    assert not tool_of(f"{BASE}/learningx/lti/view/1")
    assert not tool_of(None)
    assert item_id_of(VIEW) == "77"
    assert item_id_of("https://x/y") is None


def test_attendance_fields_and_my_statuses() -> None:
    """12/8 영상 출석: 목록의 기간·길이와 요약 목록의 내 상태(짧은 영문 단어만 받음)."""
    lx, _ = launch(Server())
    with lx:
        items = lx.list_materials("1")
        statuses = lx.attendance_statuses("1")
    video = items[1]
    assert (video.due_at, video.late_at, video.duration, video.use_attendance) == (
        "2026-09-08T14:59:59Z", "2026-09-15T14:59:59Z", 1830.5, True)
    assert items[0].due_at is None and items[0].duration is None
    assert statuses == {"77": "none", "78": "late"}
