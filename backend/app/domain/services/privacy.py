"""개인정보 처리 안내의 고정 값(11/20 6번 묶음, 후보 5).

안내 본문은 화면(frontend/src/pages/PrivacyPage.tsx)과 docs/privacy.md에 있고, 서버는 판 번호와 운영 값만 준다.
본문을 바꾸면 PRIVACY_VERSION을 새 날짜로 올린다. 올리면 모든 사용자가 다음 로그인 때 동의 화면을 다시 본다
(users.privacy_version과 다르면 막음, app/api/auth.py MeOut.privacy_required).

확정 결정(docs/plan-2026-11-19.md 3절): 운영 주체 '중앙대 캡스톤디자인 다모아 팀', 파일럿 데이터는 12/31에 지움,
문의 연락처는 배포 설정 PRIVACY_CONTACT(비면 외부 참가자 가입을 받지 않음).
"""

from __future__ import annotations

from app.config import settings

__all__ = [
    "OPERATOR",
    "PILOT_DATA_DELETE_DATE",
    "PRIVACY_VERSION",
    "privacy_contact",
]

# 안내 판 번호. 안내 본문(화면·docs/privacy.md)을 바꿀 때 함께 올린다
PRIVACY_VERSION = "2026-12-06"  # 12/6: eClass 강의 자료 원본 받기, 통합 노트·필기 인식이 Claude로 보내는 것(11/29: 파일럿도 eClass 연결)
OPERATOR = "중앙대 캡스톤디자인 다모아 팀"
# 파일럿 참가자 데이터를 지우는 날(scripts/delete_pilot_data.py를 이날 돌린다)
PILOT_DATA_DELETE_DATE = "2026-12-31"


def privacy_contact() -> str | None:
    """문의 연락처. 비어 있으면 None(그동안은 파일럿 가입을 받지 않는다)."""
    value = (settings.PRIVACY_CONTACT or "").strip()
    return value or None
