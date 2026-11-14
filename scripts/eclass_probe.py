"""eClass 실측 프로브. 인수인계(2026-11-14) 6절의 미확인 항목을 한 번에 확인한다.

팀원 본인 계정 전용. 읽기만 한다(GET, 그리고 LTI 런치 폼 제출 1회).

확인하는 것
  [1] 토큰(또는 쿠키)으로 /api/v1/users/self 가 열리는지          → 미확인 2
  [2] 잘못된 토큰·인증 없음일 때 응답 형식(상태 코드, 헤더, 본문 키) → 미확인 3
  [3] 제출물 첨부파일 실제 다운로드(크기·형식만, 저장 안 함)         → 미확인 4
  [4] 강의 자료 경로 2~5단계를 브라우저 없이 재현                   → 1주차 최우선
      sessionless_launch → 서명된 런치 주소 → LTI 폼 제출 → 뷰어 HTML의 content_id
      → ocs.cau.ac.kr/.../original.pdf (앞부분만 받아 PDF인지 확인)
  [5] (선택 --time-sync) 전체 과목의 과제·모듈을 한 번씩 읽는 데 걸리는 시간·호출 수 → 미확인 5

사용법 (저장소 루트에서)
  PowerShell: backend\\.venv\\Scripts\\python.exe scripts\\eclass_probe.py
  Git Bash:   backend/.venv/Scripts/python.exe scripts/eclass_probe.py

옵션
  --course 이산수학       [4]에서 쓸 과목명 일부(기본: 이산수학)
  --item 강의01           [4]에서 쓸 항목 제목 일부(기본: 강의01). 11/4에 이미 열어 본 항목을 기본값으로 둔다
  --lti                   [4] 실행. 11/14 결정으로 강의 자료는 업로드 방식이라 기본은 건너뜀
  --time-sync             [5] 실행(과목 50개면 호출 100번 이상)

주의
  - LTI 런치는 학교 서버 입장에서 "학생이 그 항목을 열었다"와 같다. 열람 기록이 남을 수 있으므로
    기본값은 이미 열어 본 항목이다. 진도 보고(progress) 요청은 보내지 않는다.
  - 토큰·쿠키·서명된 런치 주소·쿼리 문자열은 출력하지 않는다. 경로와 상태 코드, 개수만 출력한다.
  - 받은 PDF와 첨부파일은 디스크에 저장하지 않는다.
"""

from __future__ import annotations

import argparse
import re
import sys
import time
from collections.abc import Sequence
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import httpx  # noqa: E402

API = "/api/v1"
# LTI 런치 과정에서 따라가도 되는 호스트. 이 밖으로 가면 멈추고 호스트만 보고한다.
ALLOWED_HOSTS = {"eclass3.cau.ac.kr", "ocs.cau.ac.kr"}
OCS_PDF = "https://ocs.cau.ac.kr/contents_new/cau1000001/{content_id}/contents/web_files/original.pdf"
CONTENT_ID_IN_OCS = re.compile(r"ocs\.cau\.ac\.kr/[^\"'\s<>]*?/([0-9a-f]{13})(?:/|[\"'?])", re.I)
CONTENT_ID_BARE = re.compile(r"(?<![0-9a-f])([0-9a-f]{13})(?![0-9a-f])", re.I)
LTI_FIELDS = {
    "oauth_signature", "oauth_consumer_key", "lti_message_type", "lti_version",
    "id_token", "state", "login_hint", "lti_message_hint", "iss", "target_link_uri",
}
MAX_HOPS = 10
TIMEOUT = httpx.Timeout(20.0, connect=10.0)
UA = "damoa-probe/0.1 (capstone prototype)"
BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
)


# --- 출력 도우미 -------------------------------------------------------------

def where(url: httpx.URL | str) -> str:
    """쿼리 없이 호스트+경로만. 서명·토큰이 쿼리에 들어 있으므로 쿼리는 절대 출력하지 않는다."""
    u = httpx.URL(str(url))
    return f"{u.host}{u.path}"


def mask_ids(path: str) -> str:
    """경로 속 숫자 id를 {n}으로. 보고서에 붙여도 되게."""
    return re.sub(r"/\d+", "/{n}", path)


class Report:
    def __init__(self) -> None:
        self.rows: list[tuple[str, str, str]] = []

    def add(self, key: str, result: str, detail: str = "") -> None:
        self.rows.append((key, result, detail))
        print(f"  => {result}{(' | ' + detail) if detail else ''}")

    def summary(self) -> None:
        print("\n==== 요약 ====")
        for key, result, detail in self.rows:
            print(f"[{key}] {result}" + (f"  ({detail})" if detail else ""))


# --- LTI 폼 파싱 -------------------------------------------------------------

class FormParser(HTMLParser):
    """첫 번째 form의 action, method, input(name/value)과 iframe src를 모은다."""

    def __init__(self) -> None:
        super().__init__()
        self.forms: list[dict[str, Any]] = []
        self.iframes: list[str] = []
        self.script_count = 0
        self.script_srcs: list[str] = []
        self._form: dict[str, Any] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: (v or "") for k, v in attrs}
        if tag == "form":
            self._form = {"action": a.get("action", ""), "method": a.get("method", "get").lower(), "fields": []}
            self.forms.append(self._form)
        elif tag == "input" and self._form is not None and a.get("name"):
            self._form["fields"].append((a["name"], a.get("value", "")))
        elif tag == "iframe" and a.get("src"):
            self.iframes.append(a["src"])
        elif tag == "script":
            self.script_count += 1
            if a.get("src"):
                self.script_srcs.append(where(a["src"]))

    def handle_endtag(self, tag: str) -> None:
        if tag == "form":
            self._form = None


def parse_html(text: str) -> FormParser:
    p = FormParser()
    p.feed(text)
    return p


def find_content_id(html: str, iframes: list[str]) -> tuple[str | None, str]:
    for src in iframes:
        m = CONTENT_ID_IN_OCS.search(src + "/")
        if m:
            return m.group(1).lower(), "iframe src"
    m = CONTENT_ID_IN_OCS.search(html)
    if m:
        return m.group(1).lower(), "본문 속 ocs 주소"
    bare = {x.lower() for x in CONTENT_ID_BARE.findall(html)}
    if len(bare) == 1:
        return bare.pop(), "본문 속 13자리 16진수(후보 1개)"
    if bare:
        return None, f"13자리 16진수 후보 {len(bare)}개라 하나로 못 정함"
    return None, "후보 없음"


# --- 각 단계 -----------------------------------------------------------------

def step_auth(client: Any, report: Report, label: str) -> bool:
    print(f"\n[1] 인증 확인 ({label})")
    from app.integrations.lms.base import LmsError

    try:
        me = client.get_json(f"{API}/users/self")
    except LmsError as exc:
        report.add("1 인증", "실패", f"{type(exc).__name__}: {exc}")
        return False
    keys = sorted(me.keys()) if isinstance(me, dict) else []
    report.add("1 인증", f"통과 ({label})", f"응답 키 {len(keys)}개")
    return True


def step_bad_auth(base_url: str, report: Report) -> None:
    print("\n[2] 인증 실패 시 응답 형식")
    url = f"{base_url}{API}/users/self"
    cases = {
        "잘못된 토큰": {"Authorization": "Bearer damoa-probe-invalid-token"},
        "인증 없음": {},
    }
    with httpx.Client(timeout=TIMEOUT, follow_redirects=False, headers={"User-Agent": UA}) as http:
        for name, headers in cases.items():
            try:
                r = http.get(url, headers={**headers, "Accept": "application/json"})
            except httpx.HTTPError as exc:
                report.add(f"2 {name}", "요청 실패", type(exc).__name__)
                continue
            ctype = r.headers.get("content-type", "").split(";")[0]
            www = "있음" if "www-authenticate" in r.headers else "없음"
            body_desc = ""
            if "json" in ctype:
                try:
                    data = r.json()
                    if isinstance(data, dict):
                        body_desc = f"본문 키 {sorted(data.keys())}"
                        errs = data.get("errors")
                        if isinstance(errs, list) and errs and isinstance(errs[0], dict):
                            body_desc += f", errors[0].message='{str(errs[0].get('message', ''))[:80]}'"
                        if "status" in data:
                            body_desc += f", status='{str(data['status'])[:40]}'"
                except ValueError:
                    body_desc = "JSON 파싱 실패"
            loc = f", Location={where(r.headers['location'])}" if "location" in r.headers else ""
            report.add(f"2 {name}", f"HTTP {r.status_code}", f"{ctype}, WWW-Authenticate {www}{loc}; {body_desc}")


def step_attachment(client: Any, courses: list[dict[str, Any]], report: Report) -> None:
    print("\n[3] 제출물 첨부파일 다운로드")
    from app.integrations.lms.base import LmsError

    checked = 0
    for course in courses:
        cid = course.get("id")
        try:
            rows = client.get_paginated(
                f"{API}/courses/{cid}/assignments", {"include[]": "submission", "per_page": 100}
            )
        except LmsError as exc:
            print(f"  과목 {cid}: 과제 목록 실패 ({type(exc).__name__})")
            continue
        checked += 1
        for a in rows:
            sub = a.get("submission") or {}
            for att in sub.get("attachments") or []:
                url = att.get("url")
                if not url:
                    continue
                declared = att.get("size")
                ctype = att.get("content-type") or att.get("content_type")
                t0 = time.perf_counter()
                try:
                    data = client.download(url)
                except LmsError as exc:
                    report.add("3 첨부", "다운로드 실패", f"{type(exc).__name__}: {exc}")
                    return
                ms = (time.perf_counter() - t0) * 1000
                same = "일치" if declared == len(data) else f"불일치(메타 {declared})"
                report.add(
                    "3 첨부",
                    "다운로드 성공",
                    f"{len(data)} bytes, 메타 크기와 {same}, 형식 {ctype}, 앞 4바이트 {data[:4]!r}, {ms:.0f}ms (저장 안 함)",
                )
                return
    report.add("3 첨부", "첨부 있는 제출물을 못 찾음", f"과목 {checked}개 확인")


def step_lti(
    client: Any, base_url: str, courses: list[dict[str, Any]], course_kw: str, item_kw: str, report: Report
) -> None:
    print(f"\n[4] 강의 자료 경로 재현 (과목 '{course_kw}', 항목 '{item_kw}')")
    from app.integrations.lms.base import LmsError

    course = next((c for c in courses if course_kw in (c.get("name") or "")), None)
    if course is None:
        report.add("4 LTI", "과목 못 찾음", f"'{course_kw}'가 이름에 든 과목 없음. --course로 지정")
        return
    cid = course["id"]

    # 1단계: 모듈 항목
    try:
        modules = client.get_paginated(f"{API}/courses/{cid}/modules", {"include[]": "items", "per_page": 100})
    except LmsError as exc:
        report.add("4-1 모듈", "실패", f"{type(exc).__name__}: {exc}")
        return
    items = [it for m in modules for it in (m.get("items") or [])]
    tools = [it for it in items if it.get("type") == "ExternalTool"]
    print(f"  모듈 {len(modules)}개, 항목 {len(items)}개, ExternalTool {len(tools)}개")
    item = next((it for it in tools if item_kw in (it.get("title") or "")), None)
    if item is None:
        report.add("4-1 모듈", "항목 못 찾음", f"ExternalTool 중 '{item_kw}' 없음. 제목 예: {[t.get('title') for t in tools[:5]]}")
        return
    ext = item.get("external_url") or ""
    report.add("4-1 모듈", "통과", f"항목 '{item.get('title')}', external_url 경로 {mask_ids(httpx.URL(ext).path) if ext else '없음'}")

    # 2단계: sessionless_launch → 서명된 런치 주소
    launch_api = item.get("url")
    if not launch_api:
        report.add("4-2 런치 주소", "item.url 없음")
        return
    try:
        launch = client.get_json(launch_api)
    except LmsError as exc:
        report.add("4-2 런치 주소", "실패", f"{type(exc).__name__}: {exc}")
        return
    signed = launch.get("url") if isinstance(launch, dict) else None
    if not signed:
        report.add("4-2 런치 주소", "응답에 url 없음", f"키 {sorted(launch.keys()) if isinstance(launch, dict) else type(launch).__name__}")
        return
    report.add("4-2 런치 주소", "통과", f"→ {mask_ids(where(signed))} (쿼리 숨김)")

    # 3단계: 런치 주소 따라가기. 인증 헤더 없이, 쿠키는 이 클라이언트 안에서만 유지
    hops: list[str] = []
    final_html = ""
    # 11/14 실측: Origin·Referer·브라우저 UA 없이 제출하면 LearningX가 500을 낸다. 브라우저와 같게 보낸다.
    launch_headers = {"User-Agent": BROWSER_UA, "Accept": "text/html,application/xhtml+xml,*/*;q=0.8"}
    with httpx.Client(timeout=TIMEOUT, follow_redirects=False, headers=launch_headers) as http:
        method, url, form_data = "GET", httpx.URL(base_url).join(signed), None
        referer = None
        for _ in range(MAX_HOPS):
            if url.host not in ALLOWED_HOSTS:
                report.add("4-3 런치", "허용 밖 호스트로 이동해 멈춤", f"{url.host}")
                return
            try:
                extra = {}
                if method == "POST" and referer is not None:
                    extra = {"Origin": f"{referer.scheme}://{referer.host}", "Referer": str(referer)}
                r = http.request(method, url, data=form_data, headers=extra)
            except httpx.HTTPError as exc:
                report.add("4-3 런치", "요청 실패", f"{method} {mask_ids(where(url))}: {type(exc).__name__}")
                return
            hops.append(f"{method} {mask_ids(where(url))} → {r.status_code}")
            print(f"  {hops[-1]}")
            if r.is_redirect and "location" in r.headers:
                url, method, form_data = url.join(r.headers["location"]), "GET", None
                continue
            if r.status_code != 200:
                report.add("4-3 런치", f"HTTP {r.status_code}에서 멈춤", " / ".join(hops))
                return
            html = r.text
            parsed = parse_html(html)
            # 자동 제출 폼(LTI 1.1 oauth_*, LTI 1.3 id_token/login_hint 등)이면 제출하고 계속.
            # 이미 ocs 주소가 보이면 뷰어 페이지에 도착한 것으로 본다.
            auto = next(
                (f for f in parsed.forms if f["action"] and {n for n, _ in f["fields"]} & LTI_FIELDS), None
            )
            if auto is not None and "ocs.cau.ac.kr" not in html:
                referer = url
                url = url.join(auto["action"])
                method = "POST" if auto["method"] == "post" else "GET"
                names = [n for n, _ in auto["fields"]]
                print(f"  폼 발견: {method} {mask_ids(where(url))}, 필드 {len(names)}개 {names[:12]}")
                form_data = dict(auto["fields"])
                continue
            final_html = html
            break
        else:
            report.add("4-3 런치", f"{MAX_HOPS}번 넘게 이동해 멈춤", " / ".join(hops))
            return

        parsed = parse_html(final_html)
        report.add(
            "4-3 런치",
            "뷰어 페이지 도달",
            f"{len(hops)}단계, form {len(parsed.forms)}개, script {parsed.script_count}개, iframe {len(parsed.iframes)}개",
        )

        # 4단계: content_id
        content_id, how = find_content_id(final_html, parsed.iframes)
        if content_id is None:
            # 11/14 실측: 뷰어는 서버 렌더링이 아니라 JS 앱 껍데기(data-item_id만 있음)이고,
            # content_id는 그 JS가 LearningX API로 따로 받아 온다.
            shell = "data-item_id" in final_html and any(".app.js" in s for s in parsed.script_srcs)
            report.add(
                "4-4 content_id",
                "HTML에 없음",
                f"{how}; JS 앱 껍데기 {'맞음' if shell else '아님'}, 스크립트 {parsed.script_srcs}",
            )
            return
        report.add("4-4 content_id", "추출 성공", f"{content_id} ({how})")

        # 5단계: original.pdf 앞부분만
        pdf_url = OCS_PDF.format(content_id=content_id)
        try:
            with httpx.Client(timeout=TIMEOUT, follow_redirects=False, headers={"User-Agent": UA}) as anon:
                with anon.stream("GET", pdf_url, headers={"Range": "bytes=0-1023"}) as pr:
                    head = b""
                    for chunk in pr.iter_bytes():
                        head += chunk
                        if len(head) >= 1024:
                            break
                    size = pr.headers.get("content-range", "").split("/")[-1] or pr.headers.get("content-length", "?")
                    ctype = pr.headers.get("content-type", "")
                    status = pr.status_code
        except httpx.HTTPError as exc:
            report.add("4-5 PDF", "요청 실패", type(exc).__name__)
            return
        is_pdf = head.startswith(b"%PDF")
        report.add(
            "4-5 PDF",
            "성공" if status in (200, 206) and is_pdf else f"HTTP {status}",
            f"인증 없이, 형식 {ctype}, 전체 크기 {size} bytes, PDF 시그니처 {'있음' if is_pdf else '없음'} (저장 안 함)",
        )


def step_time_sync(client: Any, courses: list[dict[str, Any]], report: Report) -> None:
    print(f"\n[5] 전체 읽기 시간 (과목 {len(courses)}개 × 과제·모듈)")
    from app.integrations.lms.base import LmsError

    calls = {"n": 0}
    original = client._get  # 호출 수를 세기 위해 감싼다(프로브 전용)

    def counted(*a: Any, **kw: Any) -> Any:
        calls["n"] += 1
        return original(*a, **kw)

    client._get = counted
    errors = 0
    t0 = time.perf_counter()
    for c in courses:
        for path, params in (
            (f"{API}/courses/{c['id']}/assignments", {"include[]": "submission", "per_page": 100}),
            (f"{API}/courses/{c['id']}/modules", {"include[]": "items", "per_page": 100}),
        ):
            try:
                client.get_paginated(path, params)
            except LmsError:
                errors += 1
    elapsed = time.perf_counter() - t0
    client._get = original
    report.add("5 전체 읽기", f"{elapsed:.1f}초", f"HTTP 호출 {calls['n']}번, 실패 {errors}건, 호출당 평균 {elapsed / max(calls['n'], 1) * 1000:.0f}ms")


# --- 진입점 ------------------------------------------------------------------

def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="eClass 실측 프로브(읽기 전용)")
    parser.add_argument("--course", default="이산수학")
    parser.add_argument("--item", default="강의01")
    parser.add_argument("--lti", action="store_true")
    parser.add_argument("--time-sync", action="store_true")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")

    from app.config import settings
    from app.integrations.lms.base import LmsError
    from app.integrations.lms.canvas.client import CanvasClient
    from app.integrations.lms.registry import canvas_auth_from_settings

    try:
        auth = canvas_auth_from_settings(settings)
    except LmsError as exc:
        print(f"설정 오류: {exc}")
        return 1
    label = getattr(auth, "label", type(auth).__name__)
    base_url = settings.CANVAS_BASE_URL.strip().rstrip("/")
    report = Report()
    print(f"대상: {base_url}  인증 방식: {label}")

    with CanvasClient(base_url, auth) as client:
        if not step_auth(client, report, label):
            report.summary()
            return 2
        step_bad_auth(base_url, report)
        try:
            courses = client.get_paginated(f"{API}/courses", {"include[]": "term", "per_page": 100})
        except LmsError as exc:
            report.add("과목 목록", "실패", f"{type(exc).__name__}: {exc}")
            report.summary()
            return 2
        print(f"\n과목 {len(courses)}개")
        step_attachment(client, courses, report)
        if args.lti:
            step_lti(client, base_url, courses, args.course, args.item, report)
        if args.time_sync:
            step_time_sync(client, courses, report)
    report.summary()
    return 0


if __name__ == "__main__":
    sys.exit(main())
