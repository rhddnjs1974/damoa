"""Canvas 인증 방식.

세 가지가 있다.

| 클래스 | 무엇 | 쓸 수 있는 범위 |
|---|---|---|
| BearerTokenAuth | 개인 액세스 토큰(Authorization: Bearer ...) | 프로토타입 한정. 팀원 본인 계정 |
| SessionCookieAuth | 로그인한 브라우저의 세션 쿠키(Cookie: ...) | 프로토타입 한정. 팀원 본인 계정 |
| OAuth2Auth | 학교 관리자가 발급한 Developer Key로 OAuth2 | 정식 서비스 경로. 지금은 골격만 |

규칙
- 토큰·쿠키 값은 로그·예외 메시지·repr에 절대 나오지 않게 한다.
- 인증 헤더는 CanvasClient가 Canvas 호스트(같은 origin)로 보내는 요청에만 붙인다.
"""

from __future__ import annotations

from collections.abc import Generator

import httpx

from app.integrations.lms.base import LmsNotSupportedError

# Canvas 오픈소스 기본 세션 쿠키 이름. eClass(자이닉스) 실제 이름은 미확인 →
# 가능하면 브라우저의 Cookie 헤더 전체("이름=값; 이름2=값2")를 그대로 넣는다.
DEFAULT_SESSION_COOKIE_NAME = "_normandy_session"


def _check_header_safe(value: str, what: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError(f"{what} 값이 비어 있습니다")
    # 줄바꿈이 섞이면 헤더 주입이 되므로 거부(값 자체는 메시지에 넣지 않는다)
    if "\r" in value or "\n" in value:
        raise ValueError(f"{what} 값에 줄바꿈 문자가 있습니다")
    return value


class CanvasAuth(httpx.Auth):
    """Canvas 인증 방식의 공통 부모. `label`은 화면·로그에 써도 되는 이름(비밀값 없음)."""

    label: str = "unknown"

    def __repr__(self) -> str:
        return f"{type(self).__name__}(***)"


class BearerTokenAuth(CanvasAuth):
    """개인 액세스 토큰 인증(프로토타입 한정).

    eClass > 계정 > 설정(/profile/settings)에서 팀원이 **본인 토큰**을 발급해 backend/.env에 넣는다.
    서비스 사용자에게 토큰을 만들어 입력하라고 요구하면 Instructure API 정책 위반이다(인수인계 4.5).
    """

    label = "personal-access-token"

    def __init__(self, token: str) -> None:
        self._token = _check_header_safe(token, "CANVAS_ACCESS_TOKEN")

    def auth_flow(self, request: httpx.Request) -> Generator[httpx.Request, httpx.Response, None]:
        request.headers["Authorization"] = f"Bearer {self._token}"
        yield request


class SessionCookieAuth(CanvasAuth):
    """브라우저 세션 쿠키 인증(프로토타입 한정).

    값은 두 형태를 받는다.
    - 권장: 브라우저 개발자 도구(Network 탭 → 요청 → Request Headers → Cookie)의 값 전체
      예) "_normandy_session=...; log_session_id=..."
    - 쿠키 값 하나만: `cookie_name`(기본 `_normandy_session`)으로 보낸다. eClass의 실제 쿠키 이름은 미확인.

    세션 쿠키로 GET하면 Canvas가 응답 앞에 `while(1);`을 붙인다 → CanvasClient가 제거한다.
    """

    label = "browser-session-cookie"

    def __init__(self, cookie: str, cookie_name: str = DEFAULT_SESSION_COOKIE_NAME) -> None:
        cookie = _check_header_safe(cookie, "CANVAS_SESSION_COOKIE")
        if cookie.lower().startswith("cookie:"):
            cookie = cookie[len("cookie:") :].strip()
        if "=" in cookie:
            self._header = cookie  # 이미 "이름=값" 형태
        else:
            self._header = f"{_check_header_safe(cookie_name, 'cookie_name')}={cookie}"

    def auth_flow(self, request: httpx.Request) -> Generator[httpx.Request, httpx.Response, None]:
        # httpx 쿠키 저장소가 붙인 값 대신 우리 세션 쿠키만 보낸다(동작을 예측 가능하게)
        request.headers["Cookie"] = self._header
        yield request


class OAuth2Auth(CanvasAuth):
    """정식 경로: OAuth2 + 학교 관리자가 발급한 Developer Key. **골격만 있고 미구현.**

    왜 이게 정식인가
        Instructure API 정책은 서드파티 앱이 사용자에게 개인 액세스 토큰을 직접 만들어
        붙여 넣게 하는 것을 금지한다(앱 차단 사유, 인수인계 4.5). 서비스로 운영하려면
        학교(중앙대) Canvas 관리자가 우리 앱용 Developer Key(client_id, client_secret)를
        발급해 줘야 한다. 그래서 BearerTokenAuth/SessionCookieAuth는 팀원 본인 계정으로
        하는 캡스톤 프로토타입에서만 쓴다.

    흐름(Canvas 공개 문서 기준, eClass에서는 미검증)
        1. 사용자를 `{base}/login/oauth2/auth?client_id=..&response_type=code&redirect_uri=..&state=..`
           로 보낸다(필요하면 scope=...). 사용자가 학교 SSO로 로그인하고 허용한다.
        2. redirect_uri로 돌아온 `code`를 `POST {base}/login/oauth2/token`
           (grant_type=authorization_code, client_id, client_secret, redirect_uri, code)로 교환
           → access_token(보통 1시간), refresh_token.
        3. API 호출 시 `Authorization: Bearer <access_token>`.
        4. 만료되면 grant_type=refresh_token으로 새 access_token을 받는다.
        5. 연결 해제 시 `DELETE {base}/login/oauth2/token`.

    구현할 때 할 일
        - refresh_token은 암호화해서 DB에 저장(지금 lms_connections는 토큰을 저장하지 않음).
        - state 값으로 CSRF 방지, redirect_uri는 Developer Key에 등록한 값과 정확히 일치.
    """

    label = "oauth2"

    def __init__(
        self,
        base_url: str,
        client_id: str,
        client_secret: str,
        redirect_uri: str,
        access_token: str | None = None,
        refresh_token: str | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.client_id = client_id
        self._client_secret = client_secret
        self.redirect_uri = redirect_uri
        self._access_token = access_token
        self._refresh_token = refresh_token

    def authorization_url(self, state: str) -> str:
        """1단계: 사용자를 보낼 승인 페이지 주소. (미구현)"""
        raise LmsNotSupportedError("OAuth2 인증은 아직 구현되지 않았습니다(Developer Key 필요)")

    def exchange_code(self, code: str) -> None:
        """2단계: code → access_token/refresh_token 교환. (미구현)"""
        raise LmsNotSupportedError("OAuth2 인증은 아직 구현되지 않았습니다(Developer Key 필요)")

    def refresh(self) -> None:
        """4단계: refresh_token으로 access_token 갱신. (미구현)"""
        raise LmsNotSupportedError("OAuth2 인증은 아직 구현되지 않았습니다(Developer Key 필요)")

    def auth_flow(self, request: httpx.Request) -> Generator[httpx.Request, httpx.Response, None]:
        raise LmsNotSupportedError("OAuth2 인증은 아직 구현되지 않았습니다(Developer Key 필요)")
        yield request  # pragma: no cover  (제너레이터 형태 유지용)
