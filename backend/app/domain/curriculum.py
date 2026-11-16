"""교육과정표(과목 간 관계) 읽기와 검사. 자체 구현.

11/16 결정: A안 ⑤ "지금 과목과 연관된 지난 과목"의 근거는 학과 교육과정표를 사람이 옮겨 적은 것만 쓴다.
파일은 app/data/curriculum.json(저장소에 둠, 팀원이 고쳐 넣을 수 있음). 학교 사이트를 긁어 오지 않는다.

형식
    {"version": 1,
     "sources": [{"id": "sw-2021", "title": "소프트웨어학부 교육과정(2021학번)", "where": "어디서 보고 옮겼는지",
                  "entered_by": "입력한 사람", "entered_at": "2026-11-16"}],
     "aliases": {"선형대수학": ["선형대수"]},          # 같은 과목의 다른 이름(선택)
     "links": [{"from": "자료구조", "to": "알고리즘", "type": "PREREQUISITE", "source": "sw-2021", "note": "선수과목"}]}

- from → to: 선수과목이면 from이 먼저 듣는 과목. type은 PREREQUISITE(선수) / RELATED(연관) / OVERLAP(내용 겹침).
- 이름은 eClass 과목 이름과 같은 방식으로 맞춘다(분반·공백·기호를 빼고 비교, timeline.course_key).

검사: backend 폴더에서 `python -m app.domain.curriculum` (틀린 곳을 줄마다 출력하고 종료 코드 1).
"""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from app.domain.models import RelationType
from app.domain.services.timeline import course_key

__all__ = ["CURRICULUM_PATH", "Curriculum", "Link", "Source", "load_curriculum", "parse_curriculum"]

CURRICULUM_PATH = Path(__file__).resolve().parent.parent / "data" / "curriculum.json"
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


@dataclass(frozen=True)
class Source:
    id: str
    title: str
    where: str
    entered_by: str
    entered_at: str


@dataclass(frozen=True)
class Link:
    from_name: str
    to_name: str
    from_key: str
    to_key: str
    type: RelationType
    source: Source
    note: str | None


@dataclass(frozen=True)
class Curriculum:
    sources: tuple[Source, ...]
    links: tuple[Link, ...]
    aliases: dict[str, str]  # 다른 이름의 열쇠 → 대표 이름의 열쇠

    def key(self, name: str | None) -> str:
        k = course_key(name)
        return self.aliases.get(k, k)

    def known(self, name: str | None) -> bool:
        k = self.key(name)
        return any(link.from_key == k or link.to_key == k for link in self.links)


class CurriculumError(ValueError):
    def __init__(self, problems: list[str]):
        super().__init__("\n".join(problems))
        self.problems = problems


def _text(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def parse_curriculum(data: Any) -> Curriculum:
    """검사하고 읽는다. 틀린 곳이 하나라도 있으면 CurriculumError(모든 문제를 모아서)."""
    problems: list[str] = []
    if not isinstance(data, dict):
        raise CurriculumError(["맨 바깥은 { } 객체여야 합니다"])
    if data.get("version") != 1:
        problems.append('"version"은 1이어야 합니다')

    sources: dict[str, Source] = {}
    for i, row in enumerate(data.get("sources") or []):
        where = f"sources[{i}]"
        if not isinstance(row, dict):
            problems.append(f"{where}: 객체여야 합니다")
            continue
        fields = {k: _text(row.get(k)) for k in ("id", "title", "where", "entered_by", "entered_at")}
        missing = [k for k, v in fields.items() if v is None]
        if missing:
            problems.append(f"{where}: {', '.join(missing)} 칸이 비어 있습니다")
            continue
        if not _DATE_RE.match(fields["entered_at"] or ""):
            problems.append(f"{where}: entered_at은 2026-11-16 꼴이어야 합니다")
        if fields["id"] in sources:
            problems.append(f"{where}: id '{fields['id']}'가 두 번 나옵니다")
        sources[fields["id"] or ""] = Source(**{k: v or "" for k, v in fields.items()})

    aliases: dict[str, str] = {}
    raw_aliases = data.get("aliases") or {}
    if not isinstance(raw_aliases, dict):
        problems.append('"aliases"는 {"대표 이름": ["다른 이름", ...]} 꼴이어야 합니다')
        raw_aliases = {}
    for main, others in raw_aliases.items():
        if not isinstance(others, list) or not all(_text(o) for o in others):
            problems.append(f"aliases['{main}']: 다른 이름 목록이어야 합니다")
            continue
        main_key = course_key(main)
        for other in others:
            other_key = course_key(other)
            if other_key == main_key:
                continue
            if other_key in aliases and aliases[other_key] != main_key:
                problems.append(f"aliases: '{other}'가 두 대표 이름에 들어 있습니다")
            aliases[other_key] = main_key

    # 다른 이름은 한 단계로만: 대표 이름이 다른 무리의 다른 이름이면(줄줄이·돌고 돎) 맞추기가 어긋난다
    for other_key, main_key in aliases.items():
        if main_key in aliases:
            problems.append(f"aliases: 대표 이름 '{main_key}'가 다른 대표 이름의 다른 이름으로도 들어 있습니다(한 단계로만 적기)")

    def canon(name: str) -> str:
        k = course_key(name)
        return aliases.get(k, k)

    links: list[Link] = []
    seen: set[tuple[str, str, str]] = set()
    for i, row in enumerate(data.get("links") or []):
        where = f"links[{i}]"
        if not isinstance(row, dict):
            problems.append(f"{where}: 객체여야 합니다")
            continue
        a, b = _text(row.get("from")), _text(row.get("to"))
        if a is None or b is None:
            problems.append(f"{where}: from·to 과목 이름이 비어 있습니다")
            continue
        try:
            kind = RelationType(str(row.get("type", "")).upper())
        except ValueError:
            problems.append(f"{where}: type은 PREREQUISITE·RELATED·OVERLAP 중 하나여야 합니다")
            continue
        source = sources.get(str(row.get("source", "")))
        if source is None:
            problems.append(f"{where}: source '{row.get('source')}'가 sources에 없습니다(어디서 옮겼는지 꼭 적기)")
            continue
        ka, kb = canon(a), canon(b)
        if not ka or not kb:
            problems.append(f"{where}: 과목 이름에 글자가 없습니다")
            continue
        if ka == kb:
            problems.append(f"{where}: from과 to가 같은 과목입니다")
            continue
        ident = (ka, kb, str(kind))
        # 방향이 없는 관계(RELATED·OVERLAP)는 거꾸로 적은 것도 같은 줄로 본다
        if ident in seen or (kind != RelationType.PREREQUISITE and (kb, ka, str(kind)) in seen):
            problems.append(f"{where}: '{a}' → '{b}' ({kind}) 줄이 이미 있습니다")
            continue
        seen.add(ident)
        note = row.get("note")
        if note is not None and not isinstance(note, str):
            problems.append(f"{where}: note는 글이어야 합니다")
            continue
        links.append(Link(a, b, ka, kb, kind, source, _text(note)))

    if problems:
        raise CurriculumError(problems)
    return Curriculum(sources=tuple(sources.values()), links=tuple(links), aliases=aliases)


@cache
def load_curriculum(path: Path = CURRICULUM_PATH) -> Curriculum:
    """파일을 한 번 읽어 둔다(배포마다 파일이 바뀌므로 프로세스 동안 그대로)."""
    return parse_curriculum(json.loads(path.read_text(encoding="utf-8")))


def main(argv: list[str]) -> int:
    path = Path(argv[1]) if len(argv) > 1 else CURRICULUM_PATH
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"읽지 못함: {path}: {exc}")
        return 1
    try:
        cur = parse_curriculum(data)
    except CurriculumError as exc:
        for p in exc.problems:
            print(f"틀림: {p}")
        return 1
    print(f"통과: 출처 {len(cur.sources)}개, 관계 {len(cur.links)}개, 다른 이름 {len(cur.aliases)}개 ({path})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
