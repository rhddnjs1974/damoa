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
| list_calendar_events | GET /api/v1/calendar_events?type=event&context_codes[]=course_:id&start_date&end_date (11/19, eClass 미확인) |
| list_announcements | GET /api/v1/announcements?context_codes[]=course_:id&start_date&end_date (11/19, eClass 미확인) |
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, ClassVar
from urllib.parse import quote

import httpx

from app.integrations.lms.base import (
    LmsAdapter,
    LmsAnnouncement,
    LmsAssignment,
    LmsAttachment,
    LmsCalendarEvent,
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
from app.integrations.lms.canvas.learningx import LearningXSession, open_learningx

API = "/api/v1"
# calendar_events·announcements의 context_codes[]는 Canvas가 한 요청에 10개까지 받는다(공식 문서)
CONTEXT_BATCH = 10


def _course_path(course_external_id: str) -> str:
    course_id = str(course_external_id).strip()
    if not course_id:
        raise ValueError("course_external_id가 비어 있습니다")
    return f"{API}/courses/{quote(course_id, safe='')}"


def _iso(value: datetime) -> str:
    """Canvas가 받는 ISO 8601(UTC, 'Z')."""
    if value.tzinfo is None:
        raise ValueError("시각에 timezone이 없습니다")
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _context_batches(course_external_ids: Sequence[str]) -> list[list[str]]:
    """중복·빈 값을 뺀 과목 id를 10개씩 묶는다(순서 유지)."""
    ids: list[str] = []
    for value in course_external_ids:
        text = str(value).strip()
        if text and text not in ids:
            ids.append(text)
    return [ids[i : i + CONTEXT_BATCH] for i in range(0, len(ids), CONTEXT_BATCH)]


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
            # 11/19: Canvas 공식 API. eClass가 학생 토큰에 주는지는 실측 전이다. 주지 않으면 동기화가 그 단계만
            # 오류로 적고 계속한다(401은 권한 부족으로 본다). 끄려면 아래 두 줄을 빼면 된다(홈은 직접 넣은 일정만 보임)
            LmsCapability.CALENDAR,
            LmsCapability.ANNOUNCEMENTS,
            # 12/6: 주차 항목 외부 도구(LearningX) 안의 강의 자료. LearningX 항목이 없는 과목은 도메인이 부르지 않는다
            LmsCapability.LECTURE_MATERIALS,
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
        self._transport = transport  # 강의 자료 접속(learningx.py)도 같은 transport를 쓴다(시험)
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

    def open_lecture_materials(self, course_external_id: str, tool_id: str, tool_url: str) -> LearningXSession:
        """주차 항목 하나로 LearningX에 런치해 강의 자료 접속을 연다(learningx.py, 12/6 실측 경로)."""
        return open_learningx(
            lambda path, params: self._client.get_json(path, params), self.base_url, course_external_id, tool_id, tool_url,
            transport=self._transport,
        )

    def list_calendar_events(
        self, course_external_ids: Sequence[str], start: datetime, end: datetime
    ) -> list[LmsCalendarEvent]:
        """과목 달력 일정(type=event: 과제 마감은 빼고 교수가 넣은 일정만). 과목 10개씩 나눠 부른다.

        401은 권한 부족으로 본다(permission_scoped): 학생에게 막힌 기능이 토큰 만료처럼 동기화 전체를 멈추지 않게.
        """
        events: list[LmsCalendarEvent] = []
        seen: set[str] = set()
        for batch in _context_batches(course_external_ids):
            params: list[tuple[str, str]] = [("type", "event")]
            params += [("context_codes[]", f"course_{course_id}") for course_id in batch]
            params += [("start_date", _iso(start)), ("end_date", _iso(end)), ("per_page", "50")]
            rows = self._client.get_paginated(f"{API}/calendar_events", params, permission_scoped=True)
            for row in rows:
                if not isinstance(row, Mapping) or str(row.get("workflow_state") or "") == "deleted":
                    continue
                event = mapper.map_calendar_event(row)
                if event.external_id and event.external_id not in seen:
                    seen.add(event.external_id)
                    events.append(event)
        return events

    def list_announcements(
        self, course_external_ids: Sequence[str], start: datetime, end: datetime
    ) -> list[LmsAnnouncement]:
        """과목 공지(제목·올린 시각·링크). 과목 10개씩 나눠 부른다. 401은 권한 부족으로 본다."""
        announcements: list[LmsAnnouncement] = []
        seen: set[str] = set()
        for batch in _context_batches(course_external_ids):
            params = [("context_codes[]", f"course_{course_id}") for course_id in batch]
            params += [("start_date", _iso(start)), ("end_date", _iso(end)), ("per_page", "50")]
            rows = self._client.get_paginated(f"{API}/announcements", params, permission_scoped=True)
            for row in rows:
                if not isinstance(row, Mapping):
                    continue
                item = mapper.map_announcement(row)
                if item.external_id and item.external_id not in seen:
                    seen.add(item.external_id)
                    announcements.append(item)
        return announcements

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
