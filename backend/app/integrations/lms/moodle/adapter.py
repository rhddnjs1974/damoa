"""Moodle 어댑터 스텁(인터페이스만, 미구현).

연세대 LearnUs, 동국대, 부산대 PLATO, 이화여대 등 Moodle 계열 학교를 붙일 자리(인수인계 4.4).
각 메서드 docstring에 대응하는 Moodle Web Service 함수 이름을 적어 두었다(미검증 — 실제 학교 서버에서
활성화돼 있는지, 학생 토큰으로 허용되는지는 확인하지 않았다). 지금은 호출하면 모두 LmsNotSupportedError.

구현 시 참고(Moodle 공개 문서 기준, 미검증)
- 호출: POST {base}/webservice/rest/server.php  wstoken=..&wsfunction=..&moodlewsrestformat=json
- 토큰: 학교가 모바일 앱 서비스(moodle_mobile_app)를 열어 두었으면 {base}/login/token.php 로 발급.
  Canvas와 마찬가지로 사용자에게 토큰을 직접 만들게 하는 방식은 학교 정책을 먼저 확인할 것.
- 오류는 HTTP 200 + {"exception": ..., "errorcode": ...} 형태로 온다 → errorcode로 LmsError 계층 매핑.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import ClassVar

from app.integrations.lms.base import (
    LmsAdapter,
    LmsAnnouncement,
    LmsAssignment,
    LmsAttachment,
    LmsCalendarEvent,
    LmsCapability,
    LmsCourse,
    LmsModule,
    LmsNotSupportedError,
    LmsProvider,
    LmsTodoItem,
    LmsUser,
)


def _not_supported(function_names: str) -> LmsNotSupportedError:
    return LmsNotSupportedError(f"Moodle 어댑터는 아직 구현되지 않았습니다(예정: {function_names})")


class MoodleAdapter(LmsAdapter):
    provider: ClassVar[LmsProvider] = LmsProvider.MOODLE
    capabilities: ClassVar[frozenset[LmsCapability]] = frozenset()  # 미구현 → 지원 기능 없음

    def __init__(self, base_url: str | None = None) -> None:
        self.base_url = base_url.rstrip("/") if base_url else None

    def get_current_user(self) -> LmsUser:
        """core_webservice_get_site_info → userid, fullname."""
        raise _not_supported("core_webservice_get_site_info")

    def list_courses(self) -> list[LmsCourse]:
        """core_enrol_get_users_courses(userid) → 과목 목록.

        Moodle에는 Canvas의 term이 없다. 학기는 과목 category(core_course_get_categories),
        startdate/enddate, 또는 과목명에서 추정해야 한다(학교마다 다름).
        """
        raise _not_supported("core_enrol_get_users_courses")

    def list_assignments(self, course_external_id: str) -> list[LmsAssignment]:
        """mod_assign_get_assignments(courseids[]) → 과제 목록,
        과제마다 mod_assign_get_submission_status(assignid) → 내 제출 상태·제출 파일.
        """
        raise _not_supported("mod_assign_get_assignments, mod_assign_get_submission_status")

    def list_modules(self, course_external_id: str) -> list[LmsModule]:
        """core_course_get_contents(courseid) → 섹션(주차) 목록과 각 섹션의 모듈(활동/자료)."""
        raise _not_supported("core_course_get_contents")

    def list_todo(self) -> list[LmsTodoItem]:
        """core_calendar_get_action_events_by_timesort(timesortfrom, timesortto) → 마감 임박 할 일."""
        raise _not_supported("core_calendar_get_action_events_by_timesort")

    def download_attachment(self, attachment: LmsAttachment) -> bytes:
        """WS 함수 없음. 제출 파일의 fileurl(…/webservice/pluginfile.php/…)에 token 파라미터를 붙여 GET."""
        raise _not_supported("webservice/pluginfile.php")

    def list_course_files(self, course_external_id: str) -> list[LmsAttachment]:
        """core_course_get_contents의 resource 모듈 contents[] (학교 설정에 따라 학생 조회 가능 여부 다름)."""
        raise _not_supported("core_course_get_contents (resource contents)")

    def list_calendar_events(
        self, course_external_ids: Sequence[str], start: datetime, end: datetime
    ) -> list[LmsCalendarEvent]:
        """core_calendar_get_calendar_events(events[courseids], options[timestart, timeend]) → 과목 일정(11/19)."""
        raise _not_supported("core_calendar_get_calendar_events")

    def list_announcements(
        self, course_external_ids: Sequence[str], start: datetime, end: datetime
    ) -> list[LmsAnnouncement]:
        """과목의 공지 포럼(news) → mod_forum_get_forums_by_courses + mod_forum_get_forum_discussions(11/19)."""
        raise _not_supported("mod_forum_get_forums_by_courses, mod_forum_get_forum_discussions")
