"""eClass(LearningX) 강의 자료 받기. 12/6 최재원 결정: 학교 라이선스 문제가 없음을 확인했고 강의안을 eClass에서 직접 가져온다.

Canvas 공식 파일 API(/courses/:id/files)는 학생 권한으로 401이다(adapter.py). 중앙대 강의 자료는 주차 항목의 외부 도구(LearningX)
안에 있어서 아래 길로 받는다. 12/6 최재원 계정으로 실측한 순서 그대로다(docs/eclass-measurements.md '12/6').

1. Canvas 공식 API `sessionless_launch`(주차 항목의 도구 id·주소, 내 토큰) → 서명된 런치 주소
2. 런치 주소 GET → LTI 1.1 자동 제출 폼 → 그 폼 POST. 브라우저와 같은 User-Agent·Origin·Referer가 없으면 500(11/14 실측).
   응답이 `xn_api_token` 쿠키를 심는다
3. `GET /learningx/api/v1/courses/{과목}/attendance_items?include_detail=true`(Authorization: Bearer xn_api_token)
   → 항목마다 주차(week_position)·제목·종류(pdf·file·mp4 등)·원본 번호(content_id). 같은 토큰으로 다른 과목 목록도 열린다
4. `GET /learningx/api/v1/commons/contents?content_id=` → result.download_url(학교 콘텐츠 서버) → GET.
   eClass 뷰어 주소를 Referer로 보내지 않으면 500(12/6 실측)

하지 않는 것
- 진도·출석 보고(뷰어가 보내는 progress 요청)는 보내지 않는다. 런치는 학교 서버에 '그 항목을 열었다'로 남을 수 있다.
- 토큰·쿠키·서명된 주소·내려받기 주소는 저장하거나 기록하지 않는다(이 객체 안에서만 쓴다).
- Canvas 호스트와 그 상위 도메인(예: cau.ac.kr) 밖으로는 가지 않는다.
- DB를 건드리지 않는다(integrations 규칙).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from email.message import Message
from html.parser import HTMLParser
from typing import Any
from urllib.parse import unquote

import httpx

from app.integrations.lms.base import (
    DOWNLOADABLE_MATERIALS,
    LectureMaterial,
    LmsAuthError,
    LmsError,
    LmsPermissionError,
    LmsTimeoutError,
    lecture_item_id,
    lecture_tool_url,
)

# 실측: 브라우저가 아닌 User-Agent로 런치 폼을 내면 LearningX가 500을 낸다(11/14)
BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
TIMEOUT = httpx.Timeout(30.0, connect=10.0)
MAX_HOPS = 8
LTI_FIELDS = frozenset({"oauth_signature", "oauth_consumer_key", "lti_message_type", "lti_version", "id_token", "login_hint"})
TOKEN_COOKIE = "xn_api_token"
DOWNLOADABLE = DOWNLOADABLE_MATERIALS


class _Forms(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.forms: list[dict[str, Any]] = []
        self._current: dict[str, Any] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: (v or "") for k, v in attrs}
        if tag == "form":
            self._current = {"action": a.get("action", ""), "method": a.get("method", "get").lower(), "fields": []}
            self.forms.append(self._current)
        elif tag == "input" and self._current is not None and a.get("name"):
            self._current["fields"].append((a["name"], a.get("value", "")))

    def handle_endtag(self, tag: str) -> None:
        if tag == "form":
            self._current = None


def _lti_form(html: str) -> dict[str, Any] | None:
    parser = _Forms()
    parser.feed(html)
    return next((f for f in parser.forms if f["action"] and {n for n, _ in f["fields"]} & LTI_FIELDS), None)


def _parent_domain(host: str) -> str:
    """eclass3.cau.ac.kr → cau.ac.kr. 학교 콘텐츠 서버(ocs.cau.ac.kr)를 허용하는 범위."""
    parts = host.split(".")
    return ".".join(parts[1:]) if len(parts) > 2 else host


def _filename_from(response: httpx.Response) -> str | None:
    cd = response.headers.get("content-disposition")
    if not cd:
        return None
    msg = Message()
    msg["content-disposition"] = cd
    name = msg.get_filename()
    if not name:
        return None
    # 학교 서버는 UTF-8 바이트를 latin-1로 보낼 때가 있다(그때는 되돌린다)
    try:
        name = name.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        pass
    return unquote(name)


def _text(value: Any) -> str | None:
    return value[:40] if isinstance(value, str) and value else None


def _week(value: Any) -> int | None:
    return value if isinstance(value, int) and 1 <= value <= 30 else None


class LearningXSession:
    """런치 한 번으로 얻은 LearningX 접속. with 문으로 쓰고 끝나면 닫는다."""

    def __init__(self, http: httpx.Client, base: httpx.URL, token: str, viewer: httpx.URL, user_id: str | None = None) -> None:
        self._http = http
        self._base = base
        self._token = token
        self._viewer = viewer
        self.user_id = user_id  # 내 Canvas 사용자 번호(출석 상태 요청에 씀)
        self._allowed = _parent_domain(base.host)

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> LearningXSession:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def _api(self, path: str, params: dict[str, str] | None = None) -> Any:
        url = self._base.join(path)
        try:
            r = self._http.get(url, params=params, headers={"Authorization": f"Bearer {self._token}", "Accept": "application/json"})
        except httpx.TimeoutException:
            raise LmsTimeoutError("eClass 강의 자료 응답 시간 초과", path=url.path) from None
        except httpx.TransportError as exc:
            raise LmsError(f"eClass 강의 자료 연결 오류({type(exc).__name__})", path=url.path) from None
        if r.status_code in (401, 403):
            raise LmsPermissionError(f"eClass 강의 자료 권한 없음({r.status_code})", status_code=r.status_code, path=url.path)
        if r.status_code != 200:
            raise LmsError(f"eClass 강의 자료 오류({r.status_code})", status_code=r.status_code, path=url.path)
        try:
            return r.json()
        except ValueError:
            raise LmsError("eClass 강의 자료 응답을 읽지 못했습니다", path=url.path) from None

    def list_materials(self, course_external_id: str) -> list[LectureMaterial]:
        body = self._api(f"/learningx/api/v1/courses/{course_external_id}/attendance_items", {"include_detail": "true"})
        rows = body.get("attendance_items") if isinstance(body, dict) else body
        out: list[LectureMaterial] = []
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict) or row.get("item_id") is None:
                continue
            data = row.get("item_content_data") if isinstance(row.get("item_content_data"), dict) else {}
            out.append(LectureMaterial(
                item_id=str(row["item_id"]),
                course_id=str(row.get("course_id") or course_external_id),
                title=str(row.get("title") or ""),
                week_no=_week(row.get("week_position")),
                content_type=str(data.get("content_type") or row.get("item_content_type") or "").lower(),
                content_id=str(data["content_id"]) if data.get("content_id") else None,
                file_name=str(data["file_name"]) if data.get("file_name") else None,
                published=row.get("published") is not False,
                updated_at=str(data.get("updated_at") or row.get("updated_at") or "") or None,
                due_at=_text(row.get("due_at")), late_at=_text(row.get("late_at")),
                unlock_at=_text(row.get("unlock_at")), lock_at=_text(row.get("lock_at")),
                duration=float(data["duration"]) if isinstance(data.get("duration"), (int, float)) else None,
                use_attendance=row["use_attendance"] if isinstance(row.get("use_attendance"), bool) else None,
            ))
        return out

    def attendance_statuses(self, course_external_id: str) -> dict[str, str]:
        """항목 번호 → 내 출석 상태(attendance | late | absent | none). 12/8 실측: 학생 화면이 부르는 요약 목록.
        내 Canvas 사용자 번호를 모르면(런치 때 받지 못함) 빈 표."""
        if not self.user_id:
            return {}
        body = self._api(f"/learningx/api/v1/courses/{course_external_id}/attendance_items/summary", {"user_id": self.user_id})
        rows = body.get("attendance_summaries") if isinstance(body, dict) else None
        out: dict[str, str] = {}
        for key, row in (rows or {}).items() if isinstance(rows, dict) else ():
            status = row.get("attendance_status") if isinstance(row, dict) else None
            if isinstance(status, str) and re.fullmatch(r"[a-z_]{1,24}", status):
                out[str(row.get("item_id") or key)] = status
        return out

    def download(self, material: LectureMaterial, max_bytes: int) -> tuple[bytes, str]:
        """원본 파일과 파일 이름. max_bytes를 넘으면 LmsError(받다가 멈춤)."""
        if not material.content_id:
            raise LmsError("원본 번호가 없는 항목입니다")
        result = self._api("/learningx/api/v1/commons/contents", {"content_id": material.content_id})
        res = result.get("result") if isinstance(result, dict) else None
        link = res.get("download_url") if isinstance(res, dict) else None
        if not link:
            raise LmsError("eClass가 내려받기 주소를 주지 않았습니다", status_code=404)
        url = httpx.URL(str(link))
        try:
            for _ in range(MAX_HOPS):
                if url.scheme != "https" or not (url.host == self._allowed or url.host.endswith("." + self._allowed)):
                    raise LmsError("학교 밖 주소로는 내려받지 않습니다", path=url.path)
                with self._http.stream("GET", url, headers={"Referer": str(self._viewer)}, follow_redirects=False) as r:
                    if r.is_redirect and "location" in r.headers:  # 12/6 실측: 내려받기 주소가 307로 한 번 넘긴다
                        url = url.join(r.headers["location"])
                        continue
                    return self._read(r, url, material, max_bytes)
            raise LmsError("강의 자료 내려받기에서 이동이 너무 많습니다", path=url.path)
        except httpx.TimeoutException:
            raise LmsTimeoutError("강의 자료 내려받기 시간 초과", path=url.path) from None
        except httpx.TransportError as exc:
            raise LmsError(f"강의 자료 내려받기 네트워크 오류({type(exc).__name__})", path=url.path) from None

    def _read(self, r: httpx.Response, url: httpx.URL, material: LectureMaterial, max_bytes: int) -> tuple[bytes, str]:
        if r.status_code != 200:
            raise LmsError(f"강의 자료 내려받기 실패({r.status_code})", status_code=r.status_code, path=url.path)
        too_big = f"강의 자료가 {max_bytes // (1024 * 1024)}MB를 넘습니다"
        declared = r.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > max_bytes:
            raise LmsError(too_big, status_code=413)
        chunks: list[bytes] = []
        total = 0
        for chunk in r.iter_bytes():
            total += len(chunk)
            if total > max_bytes:
                raise LmsError(too_big, status_code=413)
            chunks.append(chunk)
        name = material.file_name or _filename_from(r) or material.title or material.content_id or "강의 자료"
        return b"".join(chunks), name


def _my_id(get_json: Callable[[str, dict[str, str]], Any]) -> str | None:
    """내 Canvas 사용자 번호. 못 받아도 강의 자료 받기는 그대로 한다(출석 상태만 빠짐)."""
    try:
        me = get_json("/api/v1/users/self", {})
    except LmsError:
        return None
    value = me.get("id") if isinstance(me, dict) else None
    return str(value) if isinstance(value, int) or (isinstance(value, str) and value.isdigit()) else None


def open_learningx(
    get_json: Callable[[str, dict[str, str]], Any],
    base_url: str,
    course_external_id: str,
    tool_id: str,
    tool_url: str,
    *,
    transport: httpx.BaseTransport | None = None,
) -> LearningXSession:
    """주차 항목 하나(도구 id·주소)로 런치해 LearningX 접속을 연다.

    get_json: Canvas 공식 API 호출(CanvasClient.get_json, 내 토큰은 그 안에서만 쓴다).
    """
    base = httpx.URL(base_url)
    launch = get_json(f"/api/v1/courses/{course_external_id}/external_tools/sessionless_launch", {"id": tool_id, "url": tool_url})
    signed = launch.get("url") if isinstance(launch, dict) else None
    if not signed:
        raise LmsError("eClass가 강의 자료 런치 주소를 주지 않았습니다")
    http = httpx.Client(
        timeout=TIMEOUT, follow_redirects=False, transport=transport,
        headers={"User-Agent": BROWSER_UA, "Accept": "text/html,application/xhtml+xml,*/*;q=0.8"},
    )
    try:
        url, method, data, referer = base.join(str(signed)), "GET", None, None
        for _ in range(MAX_HOPS):
            if url.host != base.host or url.scheme != "https":
                raise LmsError("강의 자료 런치가 eClass 밖으로 이동해 멈췄습니다")
            extra = {"Origin": f"{referer.scheme}://{referer.host}", "Referer": str(referer)} if method == "POST" and referer else {}
            try:
                r = http.request(method, url, data=data, headers=extra)
            except httpx.TimeoutException:
                raise LmsTimeoutError("강의 자료 런치 시간 초과", path=url.path) from None
            except httpx.TransportError as exc:
                raise LmsError(f"강의 자료 런치 연결 오류({type(exc).__name__})", path=url.path) from None
            if r.is_redirect and "location" in r.headers:
                location = r.headers["location"]
                if "login" in location.lower():
                    raise LmsAuthError("강의 자료 런치가 로그인 화면으로 이동했습니다", status_code=r.status_code, path=url.path)
                url, method, data = url.join(location), "GET", None
                continue
            if r.status_code != 200:
                raise LmsError(f"강의 자료 런치 실패({r.status_code})", status_code=r.status_code, path=url.path)
            form = _lti_form(r.text)
            if form is not None:
                referer, url = url, url.join(form["action"])
                method, data = ("POST" if form["method"] == "post" else "GET"), dict(form["fields"])
                continue
            token = next((c.value for c in http.cookies.jar if c.name == TOKEN_COOKIE and c.value), None)
            if not token:
                raise LmsError("강의 자료 화면에서 접속 정보를 받지 못했습니다")
            return LearningXSession(http, base, token, url, _my_id(get_json))
        raise LmsError("강의 자료 런치에서 이동이 너무 많습니다")
    except BaseException:
        http.close()
        raise


tool_of = lecture_tool_url
item_id_of = lecture_item_id
