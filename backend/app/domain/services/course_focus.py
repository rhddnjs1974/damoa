"""과목 화면 세 번째 구역 '출제 암시와 출제 예상'(12/2 최재원 선택 '종류 세 구역', 12/1 회의 7번).

회의 예시: "출제 암시 및 강의안과 필기물을 통한 출제 예상". AI를 새로 부르지 않고 이미 있는 것에서 고른다.
- 출제 암시 카드(녹음 전사본, lecture_highlights): 화면이 기존 /api/courses/{id}/highlights를 주차로 걸러 쓴다
- 강의 자료와 내 필기에 함께 나온 개념: 같은 주차의 강의 자료 파일과 필기·과제 파일의 핵심 개념(file_texts.concepts)이 겹치는 것.
  교수님 자료에도 있고 내가 따로 적어 둔 개념이라 중요하다고 본다(근거가 이것뿐이라 '예상'이라 부르고 확률을 붙이지 않는다)
- 필기에서 강조한 곳: 손글씨 필기 인식 결과의 ⟦강조: …⟧(형광펜·밑줄·별표·동그라미). 인식 규칙이 이 표시를 넣은 뒤 처리한 필기만 있다
"""

from __future__ import annotations

import re
import uuid
from collections import defaultdict
from dataclasses import dataclass, field

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.domain.models import Course, File, FileText, MaterialKind, User
from app.domain.enrich.terms import GENERIC_CONCEPTS
from app.domain.services.enrich import ensure_concepts
from app.domain.services.material_kind import kinds_for

EMPHASIS = re.compile(r"⟦강조:\s*([^⟧]{1,200})⟧")
MAX_CONCEPTS = 8  # 주차마다 보이는 함께 나온 개념 수
MAX_EMPHASIS = 12  # 주차마다 보이는 강조 수


@dataclass
class SharedConcept:
    concept: str
    lecture_files: list[str] = field(default_factory=list)  # 파일 이름
    my_files: list[str] = field(default_factory=list)


@dataclass
class Emphasis:
    text: str
    file_id: uuid.UUID
    filename: str


@dataclass
class WeekFocus:
    week_no: int | None  # None: 주차 미정
    shared: list[SharedConcept]
    emphasis: list[Emphasis]


def course_focus(session: Session, user: User, course: Course) -> list[WeekFocus]:
    files = session.scalars(
        sa.select(File).where(File.user_id == user.id, File.course_id == course.id, File.superseded_by_id.is_(None))
    ).all()
    if not files:
        return []
    kinds = kinds_for(session, files)
    concepts, concept_df, _ = ensure_concepts(session, user.id)
    texts = dict(session.execute(
        sa.select(FileText.file_id, FileText.text).where(FileText.file_id.in_([f.id for f in files]))
    ).all())

    by_week: dict[int | None, list[File]] = defaultdict(list)
    for f in files:
        by_week[f.week_no].append(f)

    out: list[WeekFocus] = []
    for week_no in sorted(by_week, key=lambda w: (w is None, w or 0)):
        group = by_week[week_no]
        lecture = [f for f in group if kinds[f.id].kind == MaterialKind.LECTURE]
        mine = [f for f in group if kinds[f.id].kind != MaterialKind.LECTURE]
        shared: dict[str, SharedConcept] = {}
        for lf in lecture:
            lc = {c for c in concepts.get(lf.id, []) if c not in GENERIC_CONCEPTS}
            for mf in mine:
                for c in lc & set(concepts.get(mf.id, [])):
                    item = shared.setdefault(c, SharedConcept(c))
                    if lf.filename not in item.lecture_files:
                        item.lecture_files.append(lf.filename)
                    if mf.filename not in item.my_files:
                        item.my_files.append(mf.filename)
        # 여러 파일에 함께 나온 것 먼저, 같으면 이 사용자 자료 전체에서 드문 개념 먼저
        ranked = sorted(shared.values(), key=lambda s: (-(len(s.lecture_files) + len(s.my_files)),
                                                        concept_df.get(s.concept, 0), s.concept))[:MAX_CONCEPTS]
        emphasis: list[Emphasis] = []
        for f in group:
            for m in EMPHASIS.finditer(texts.get(f.id) or ""):
                emphasis.append(Emphasis(m.group(1).strip(), f.id, f.filename))
                if len(emphasis) >= MAX_EMPHASIS:
                    break
            if len(emphasis) >= MAX_EMPHASIS:
                break
        if ranked or emphasis:
            out.append(WeekFocus(week_no, ranked, emphasis))
    return out
