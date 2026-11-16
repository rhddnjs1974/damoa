"""포트폴리오(C안, 11/16). 자체 구현.

- 프로젝트 템플릿 4개(목업 그대로): 팀 프로젝트·개인 프로젝트·대외활동·공모전. 항목마다 어디에 적는지(source)가 다르다.
  text = sections JSON의 글, role = 내 역할 칸, period = 시작·끝 날짜, files = 고른 산출물 파일, links = 외부 링크.
  "N개 중 M개 작성"은 이 규칙으로 센다.
- 수상·자격·어학: 만료 D-day와 알림 창(만료 N일 전부터 다모아 화면에 보임. 11/16 결정: 메일 없음).
- 공개 주소: 사용자가 정함(영문 소문자·숫자·하이픈 3~30자, 예약어 금지). 처음에는 무작위 추천값.
"""

from __future__ import annotations

import re
import secrets
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

from app.domain.models import ProfileItem, ProfileItemKind, Project, ProjectKind

__all__ = [
    "DEFAULT_NOTIFY_DAYS",
    "TEMPLATES",
    "ExpiryState",
    "SlugError",
    "Template",
    "check_slug",
    "expiry_of",
    "progress_of",
    "random_slug",
    "template_for",
]

SectionSource = Literal["text", "role", "period", "files", "links"]


@dataclass(frozen=True)
class Section:
    key: str
    title: str
    source: SectionSource = "text"


@dataclass(frozen=True)
class Template:
    key: str
    kind: ProjectKind
    name: str
    description: str
    sections: tuple[Section, ...]


_OVERVIEW = Section("overview", "개요")
_PERIOD = Section("period", "기간", "period")
_FILES = Section("outputs", "산출물", "files")
_LINKS = Section("links", "링크", "links")

TEMPLATES: dict[str, Template] = {
    t.key: t
    for t in (
        Template("team_project_v1", ProjectKind.TEAM_PROJECT, "팀 프로젝트", "수업·동아리에서 함께 만든 작업", (
            _OVERVIEW, Section("role", "내 역할", "role"), _PERIOD, Section("tech", "사용 기술"), _FILES, _LINKS,
            Section("retro", "회고"),
        )),
        Template("personal_project_v1", ProjectKind.PERSONAL_PROJECT, "개인 프로젝트", "혼자 기획하고 만든 작업", (
            _OVERVIEW, _PERIOD, Section("tech", "사용 기술"), _FILES, _LINKS, Section("retro", "회고"),
        )),
        Template("extracurricular_v1", ProjectKind.EXTRACURRICULAR, "대외활동", "교내 행사·서포터즈·봉사", (
            _OVERVIEW, Section("host", "주최·기관"), Section("role", "내 역할", "role"), _PERIOD, Section("result", "결과"),
            _FILES, Section("retro", "회고"),
        )),
        Template("contest_v1", ProjectKind.CONTEST, "공모전", "공모전·경진대회 출품", (
            _OVERVIEW, Section("host", "주최"), Section("role", "팀 구성·내 역할", "role"), _PERIOD,
            Section("submission", "제출물", "files"), Section("result", "결과"), _LINKS,
        )),
    )
}


def template_for(project: Project) -> Template:
    """저장된 template_key. 모르는 키(나중에 지운 템플릿)면 같은 종류의 템플릿."""
    if project.template_key in TEMPLATES:
        return TEMPLATES[project.template_key]
    return next(t for t in TEMPLATES.values() if t.kind == project.kind)


def section_texts(project: Project) -> dict[str, str]:
    out: dict[str, str] = {}
    for row in project.sections or []:
        if isinstance(row, dict) and isinstance(row.get("key"), str):
            out[row["key"]] = str(row.get("body") or "")
    return out


def progress_of(project: Project, file_count: int, link_count: int) -> tuple[int, int, list[str]]:
    """(작성한 항목 수, 전체 항목 수, 작성한 항목 키)."""
    template = template_for(project)
    texts = section_texts(project)
    done: list[str] = []
    for s in template.sections:
        filled = {
            "text": bool(texts.get(s.key, "").strip()),
            "role": bool((project.role or "").strip()),
            "period": project.start_date is not None,
            "files": file_count > 0,
            "links": link_count > 0,
        }[s.source]
        if filled:
            done.append(s.key)
    return len(done), len(template.sections), done


# ---------- 수상·자격·어학 만료 ----------

DEFAULT_NOTIFY_DAYS = 30
SOON_DAYS = 180  # 목업: 180일 이하 남으면 주황


@dataclass(frozen=True)
class ExpiryState:
    days_left: int | None  # 만료일까지 남은 날(지났으면 음수). 만료일 없으면 None
    state: Literal["none", "ok", "soon", "notify", "expired"]
    # none: 유효기간 없음, ok: 넉넉함, soon: 180일 이하, notify: 알림 창 안(만료 N일 전부터), expired: 지남


def expiry_of(item: ProfileItem, today: date) -> ExpiryState:
    if item.expires_on is None:
        return ExpiryState(None, "none")
    left = (item.expires_on - today).days
    if left < 0:
        return ExpiryState(left, "expired")
    if item.notify_days_before is not None and left <= item.notify_days_before:
        return ExpiryState(left, "notify")
    if left <= SOON_DAYS:
        return ExpiryState(left, "soon")
    return ExpiryState(left, "ok")


def default_expiry(kind: ProfileItemKind, acquired_on: date | None) -> date | None:
    """어학 성적은 응시일 + 2년(TOEIC 등 일반적인 유효기간. 화면에서 고칠 수 있음)."""
    if kind != ProfileItemKind.LANGUAGE_SCORE or acquired_on is None:
        return None
    try:
        return acquired_on.replace(year=acquired_on.year + 2)
    except ValueError:  # 2월 29일
        return acquired_on.replace(year=acquired_on.year + 2, day=28)


# ---------- 공개 주소 ----------

_SLUG_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{1,28})[a-z0-9]$")
_RESERVED = frozenset(
    "api admin p login logout signup settings courses search similar portfolio soon static assets www root "
    "help about privacy terms damoa".split()
)


class SlugError(ValueError):
    pass


def check_slug(raw: str) -> str:
    slug = (raw or "").strip().lower()
    if not _SLUG_RE.match(slug):
        raise SlugError("주소는 영문 소문자·숫자·하이픈(-)으로 3~30자, 처음과 끝은 하이픈이 아니어야 합니다")
    if "--" in slug:
        raise SlugError("하이픈(-)을 두 번 이어 쓸 수 없습니다")
    if slug in _RESERVED:
        raise SlugError("쓸 수 없는 주소입니다. 다른 이름을 골라 주세요")
    return slug


def random_slug() -> str:
    """추측하기 어렵고 실명이 드러나지 않는 추천값(예: k3x9-a7qm)."""
    alphabet = "abcdefghijkmnpqrstuvwxyz23456789"
    part = lambda: "".join(secrets.choice(alphabet) for _ in range(4))  # noqa: E731
    return f"{part()}-{part()}"


def clean_sections(template: Template, incoming: list[dict[str, Any]]) -> list[dict[str, str]]:
    """템플릿의 글 항목만 받아 [{key, title, body}]로. 모르는 키는 버린다."""
    by_key = {str(r.get("key")): str(r.get("body") or "")[:20_000] for r in incoming if isinstance(r, dict)}
    return [
        {"key": s.key, "title": s.title, "body": by_key.get(s.key, "")}
        for s in template.sections
        if s.source == "text"
    ]
