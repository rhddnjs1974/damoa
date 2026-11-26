"""AI 학습 도구 숨기기(11/25 팀 회의 결정, 11/26 기본 꺼짐). 합성 데이터만.

꺼져 있으면(기본) AI 도구 API와 검증의 AI 채점은 404, /api/auth/me의 ai_tools는 false. 만든 산출물은 DB에 그대로 남는다.
판단 창의 'AI로 과목 찾기'(classify_ai)는 이 설정과 상관없다.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import settings
from app.domain.models import Artifact, Project, ProjectKind, User, UserCohort

AI_URLS = [
    ("get", "/api/ai/status"),
    ("get", "/api/ai/sources?course_id=00000000-0000-0000-0000-000000000000"),
    ("post", "/api/ai/generate"),
    ("get", "/api/artifacts"),
    ("get", "/api/artifacts/00000000-0000-0000-0000-000000000000"),
    ("patch", "/api/artifacts/00000000-0000-0000-0000-000000000000"),
    ("delete", "/api/artifacts/00000000-0000-0000-0000-000000000000"),
    ("post", "/api/artifacts/00000000-0000-0000-0000-000000000000/flags"),
    ("post", "/api/artifacts/00000000-0000-0000-0000-000000000000/attempts"),
    ("get", "/api/verification/ai/artifacts"),
    ("get", "/api/verification/ai/artifacts/00000000-0000-0000-0000-000000000000"),
    ("post", "/api/verification/ai/grades"),
]


def _artifact(session: Session, user: User) -> Artifact:
    project = Project(user_id=user.id, kind=ProjectKind.TEAM_PROJECT, title="팀 프로젝트", template_key="team_project_v1")
    session.add(project)
    session.flush()
    art = Artifact(user_id=user.id, kind="SUMMARY", title="숨기기 전에 만든 요약", project_id=project.id,
                   content={"tool": "summary", "data": {"sections": []}})
    session.add(art)
    session.commit()
    return art


def test_default_is_off() -> None:
    assert settings.AI_TOOLS_ENABLED is False


@pytest.mark.parametrize(("method", "url"), AI_URLS)
def test_ai_tool_api_is_404_when_off(client: TestClient, method: str, url: str) -> None:
    response = getattr(client, method)(url, **({"json": {}} if method in ("post", "patch") else {}))
    assert response.status_code == 404
    assert response.json()["detail"]["message"] == "AI 학습 도구는 지금 쓰지 않습니다"


def test_off_is_404_even_before_login(anon_client: TestClient) -> None:
    # 꺼져 있으면 로그인 여부와 상관없이 없는 주소처럼 보인다(401로 '있다'는 것을 알리지 않음)
    assert anon_client.get("/api/artifacts").status_code == 404


def test_me_tells_screen_off_and_on(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    assert client.get("/api/auth/me").json()["ai_tools"] is False
    monkeypatch.setattr(settings, "AI_TOOLS_ENABLED", True)
    assert client.get("/api/auth/me").json()["ai_tools"] is True


def test_artifacts_stay_and_come_back_when_on(client: TestClient, session: Session, user: User,
                                              monkeypatch: pytest.MonkeyPatch) -> None:
    art = _artifact(session, user)
    assert client.get(f"/api/artifacts/{art.id}").status_code == 404
    assert session.get(Artifact, art.id) is not None  # 숨겨도 지우지 않는다
    monkeypatch.setattr(settings, "AI_TOOLS_ENABLED", True)
    listed = client.get("/api/artifacts").json()
    assert [a["id"] for a in listed] == [str(art.id)]


def test_verification_similar_and_metrics_stay(client: TestClient, session: Session, user: User) -> None:
    user.cohort = UserCohort.TEAM
    session.commit()
    assert client.get("/api/verification/access").json() == {"allowed": True}
    assert client.get("/api/verification/similar/batch").status_code == 200


def test_classify_ai_is_not_hidden(client: TestClient) -> None:
    # 판단 창의 'AI로 과목 찾기'는 학습 도구가 아니라 그대로 둔다
    assert client.get("/api/classify-ai/status").status_code == 200
