"""eClass(Canvas)를 연결할 수 있는 학교(12/6).

학교마다 eClass 주소가 다르다. 사용자는 이 목록에서만 고른다(주소를 직접 넣게 하지 않는다: 서버가 사용자의 토큰을
아무 주소로나 보내지 않게). 확인한 학교만 넣는다.

- 중앙대: https://eclass3.cau.ac.kr (11월부터 실제 토큰으로 확인)
- 성균관대: https://canvas.skku.edu (12/6 로그인 없이 확인: /api/v1/courses가 중앙대와 같은 Canvas 401 JSON,
  /api/v1/users/self가 같은 404 JSON. 실제 토큰으로는 아직 확인하지 않음)

한 사용자는 한 번에 한 학교만 연결한다. eClass 과목·과제·파일은 (사용자, source=CANVAS, eClass 번호)로 찾으므로
두 학교 데이터가 섞이면 번호가 겹칠 수 있다. 그래서 학교는 eClass 데이터가 없을 때만 바꾼다.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class School:
    key: str
    name: str
    base_url: str


SCHOOLS: tuple[School, ...] = (
    School("cau", "중앙대학교", "https://eclass3.cau.ac.kr"),
    School("skku", "성균관대학교", "https://canvas.skku.edu"),
)


def normalize_base_url(base_url: str) -> str:
    return base_url.strip().rstrip("/")


def school_by_key(key: str) -> School | None:
    return next((s for s in SCHOOLS if s.key == key), None)


def school_by_url(base_url: str) -> School | None:
    url = normalize_base_url(base_url)
    return next((s for s in SCHOOLS if s.base_url == url), None)


def allowed_base_urls(default_base_url: str) -> set[str]:
    """연결할 수 있는 eClass 주소. 배포 설정의 기본 주소(CANVAS_BASE_URL)도 포함한다(내 PC·테스트용 주소)."""
    return {s.base_url for s in SCHOOLS} | {normalize_base_url(default_base_url)}
