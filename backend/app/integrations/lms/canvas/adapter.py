"""Canvas 어댑터: LmsAdapter 인터페이스의 Canvas 구현.

엔드포인트와 파라미터는 인수인계 4.2 실측 그대로 쓴다(eclass3.cau.ac.kr에서 정상 응답 확인).

| 메서드 | Canvas 엔드포인트 |
|---|---|
| get_current_user | GET /api/v1/users/self |
| list_courses | GET /api/v1/courses?per_page=100&include[]=term |
| list_assignments | GET /api/v1/courses/:id/assignments?per_page=50&include[]=submission |
| list_modules | GET /api/v1/courses/:id/modules?include[]=items&per_page=50 (+ items_url 보충) |
| list_todo | GET /api/v1/users/self/todo |
| download_attachment | GET 첨부 파일 url (서명된 단기 URL) |
| list_course_files | GET /api/v1/courses/:id/files → 중앙대 학생 권한은 401 → LmsPermissionError |
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, ClassVar
from urllib.parse import quote

import httpx

from app.integrations.lms.base import (
    LmsAdapter,
    LmsAssignment,
    LmsAttachment,
    LmsCapability,
    LmsCourse,
    LmsError,
    LmsModule,
    LmsProvider,
    LmsTodoItem,
    LmsUser,
)
from app.integrations.lms.canvas import mapper
from app.integrations.lms.canvas.client import DEFAULT_TIMEOUT, CanvasClient

API = "/api/v1"


def _course_path(course_external_id: str) -> str:
    course_id = str(course_external_id).strip()
    if not course_id:
        raise ValueError("course_external_id가 비어 있습니다")
    return f"{API}/courses/{quote(course_id, safe='')}"


class CanvasAdapter(LmsAdapter):
    provider: ClassVar[LmsProvider] = LmsProvider.CANVAS
    # COURSE_FILES 없음: 학생 권한으로 /courses/:id/files 가 401 (인수인계 4.3)
    capabilities: ClassVar[frozenset[LmsCapability]] = frozenset(
        {
            LmsCapability.CURRENT_USER,
            LmsCapability.COURSES,
            LmsCapability.TERMS,
            LmsCapability.ASSIGNMENTS,
            LmsCapability.SUBMISSIONS,
            LmsCapability.SUBMISSION_ATTACHMENTS,
            LmsCapability.MODULES,
            LmsCapability.TODO,
        }
    )

    def __init__(
        self,
        base_url: str,
        auth: httpx.Auth,
        *,
        timeout: httpx.Timeout | float = DEFAULT_TIMEOUT,
        transport: httpx.BaseTransport | None = None,
        client: CanvasClient | None = None,
    ) -> None:
        # transport: 테스트에서 httpx.MockTransport를 넣는다
        self._client = client or CanvasClient(base_url, auth, timeout=timeout, transport=transport)
        self.base_url = self._client.base_url
        # 화면·로그에 써도 되는 인증 방식 이름(비밀값 없음)
        self.auth_label: str = getattr(auth, "label", type(auth).__name__)

    def close(self) -> None:
        self._client.close()

    # --- 인터페이스 구현 -------------------------------------------------------

    def get_current_user(self) -> LmsUser:
        data = self._client.get_json(f"{API}/users/self")
        if not isinstance(data, Mapping):
            raise LmsError("사용자 정보 형식이 예상과 다릅니다", path=f"{API}/users/self")
        return mapper.map_user(data)

    def list_courses(self) -> list[LmsCourse]:
        rows = self._client.get_paginated(
            f"{API}/courses", [("per_page", "100"), ("include[]", "term")]
        )
        return [mapper.map_course(row, self.base_url) for row in rows if isinstance(row, Mapping)]

    def list_assignments(self, course_external_id: str) -> list[LmsAssignment]:
        rows = self._client.get_paginated(
            f"{_course_path(course_external_id)}/assignments",
            [("per_page", "50"), ("include[]", "submission")],
        )
        return [
            mapper.map_assignment(row, str(course_external_id)) for row in rows if isinstance(row, Mapping)
        ]

    def list_modules(self, course_external_id: str) -> list[LmsModule]:
        course_path = _course_path(course_external_id)
        rows = self._client.get_paginated(
            f"{course_path}/modules", [("include[]", "items"), ("per_page", "50")]
        )
        modules: list[LmsModule] = []
        for row in rows:
            if not isinstance(row, Mapping):
                continue
            items = self._module_items(row, course_path)
            modules.append(mapper.map_module(row, str(course_external_id), items))
        return modules

    def list_todo(self) -> list[LmsTodoItem]:
        rows = self._client.get_paginated(f"{API}/users/self/todo")
        return [mapper.map_todo_item(row) for row in rows if isinstance(row, Mapping)]

    def download_attachment(self, attachment: LmsAttachment) -> bytes:
        if not attachment.download_url:
            raise LmsError("첨부 파일에 다운로드 URL이 없습니다(과제 목록을 다시 받아 오세요)")
        return self._client.download(attachment.download_url)

    def list_course_files(self, course_external_id: str) -> list[LmsAttachment]:
        """강의자료 파일 목록. capabilities에 없음(중앙대 학생 권한 401).

        있는 척 빈 목록을 돌려주지 않는다: 실제로 호출해서 401이면 LmsPermissionError가 그대로 올라간다.
        (다른 학교 Canvas에서 학생에게 허용돼 있으면 결과를 돌려준다)
        """
        rows = self._client.get_paginated(
            f"{_course_path(course_external_id)}/files",
            [("per_page", "100")],
            permission_scoped=True,
        )
        return [mapper.map_attachment(row) for row in rows if isinstance(row, Mapping)]

    # --- 내부 -----------------------------------------------------------------

    def _module_items(self, module: Mapping[str, Any], course_path: str) -> list[Mapping[str, Any]] | None:
        """모듈 항목. 항목이 많으면 Canvas가 'items'를 빼고 'items_url'만 준다 → 그 주소로 따로 받는다."""
        items = module.get("items")
        if isinstance(items, list):
            return None  # mapper가 module['items']를 그대로 쓴다
        if module.get("items_count") == 0:
            return []
        items_url = module.get("items_url")
        if not items_url:
            module_id = mapper.to_id(module.get("id"))
            if module_id is None:
                return []
            items_url = f"{course_path}/modules/{quote(module_id, safe='')}/items"
        rows = self._client.get_paginated(str(items_url), [("per_page", "50")])
        return [row for row in rows if isinstance(row, Mapping)]
