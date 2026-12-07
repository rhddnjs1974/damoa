"""자료 종류 추론(12/2 최재원 선택 '종류 세 구역', docs/plan-2026-12-02.md).

과목 화면을 강의 자료 / 과제물과 필기물 / 출제 암시 세 구역으로 나눈다. 사용자가 고른 종류(files.material_kind)가 있으면
그것을 쓰고, 없으면 아래 규칙으로 추론한다. 규칙은 AI를 부르지 않고, 앞에서부터 처음 맞는 것을 쓴다.

1. eClass 제출물, 과제에 붙인 파일 → 과제
2. 녹음 전사본 → 강의 자료(교수님 말), 손글씨 필기 인식 → 필기
3. 파일 이름의 낱말: 과제·레포트·보고서·homework·hw1 → 과제, 강의안·강의자료·lecture·slide·chapter·lec03 → 강의 자료,
   필기·노트·정리·요약·note → 필기
4. 강의안 항목(eClass)에 붙인 파일 → 필기(11/19부터 그 자리는 '내 필기'였다)
5. 발표 파일(ppt, pptx, key) → 강의 자료(학생이 받는 강의안이 대개 슬라이드라서)
6. 나머지 → 그 밖(과제물과 필기물 구역에 함께 보인다)

추론은 화면에 보일 때마다 다시 한다(저장하지 않음). 규칙을 고치면 사용자가 고르지 않은 파일은 모두 새 규칙을 따른다.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterable
from dataclasses import dataclass

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.domain.models import AssignmentFile, File, FileOrigin, FileText, MaterialKind

LABEL = {
    MaterialKind.LECTURE: "강의 자료",
    MaterialKind.NOTE: "필기",
    MaterialKind.ASSIGNMENT: "과제",
    MaterialKind.OTHER: "그 밖",
    MaterialKind.SUMMARY: "내 요약",
}

# 이름 낱말. 영문은 단어 경계(앞뒤가 영문자가 아님)로 본다. 'note'가 'notebook'에 걸리지 않게
_ASSIGNMENT = re.compile(r"과제|레포트|리포트|보고서|제출|숙제|(?<![a-z])(?:homework|assignment|report|hw\s?\d+)(?![a-z])")
_LECTURE = re.compile(
    r"강의안|강의\s?자료|강의\s?노트|교안|(?<![a-z])(?:lecture|lec\s?\d+|slides?|chapter|ch\s?\d+)(?![a-z])"
)
_NOTE = re.compile(r"필기|노트|정리|요약|(?<![a-z])(?:notes?|summary)(?![a-z])")
_SLIDES = (".ppt", ".pptx", ".key")


@dataclass(frozen=True)
class KindOut:
    kind: MaterialKind
    auto: bool  # 사용자가 고르지 않고 추론한 것인지
    reason: str  # 왜 그렇게 봤는지(화면에 그대로 보임)


def infer(filename: str, *, origin: FileOrigin, enrich_kind: str | None, in_assignment: bool,
          module_item: bool) -> tuple[MaterialKind, str]:
    """사용자가 고르지 않은 파일의 종류와 이유 한 줄."""
    name = filename.lower()
    if origin == FileOrigin.LMS_MATERIAL:
        return MaterialKind.LECTURE, "eClass 강의 자료"
    if origin == FileOrigin.LMS_SUBMISSION:
        return MaterialKind.ASSIGNMENT, "eClass에 낸 제출물"
    if in_assignment:
        return MaterialKind.ASSIGNMENT, "과제에 붙인 파일"
    if enrich_kind == "transcript":
        return MaterialKind.LECTURE, "강의 녹음 전사본"
    if enrich_kind == "handwriting":
        return MaterialKind.NOTE, "손글씨 필기"
    if _ASSIGNMENT.search(name):
        return MaterialKind.ASSIGNMENT, "파일 이름에 과제를 뜻하는 낱말"
    if _LECTURE.search(name):
        return MaterialKind.LECTURE, "파일 이름에 강의 자료를 뜻하는 낱말"
    if _NOTE.search(name):
        return MaterialKind.NOTE, "파일 이름에 필기를 뜻하는 낱말"
    if module_item:
        return MaterialKind.NOTE, "강의안 항목에 붙인 파일"
    if name.endswith(_SLIDES):
        return MaterialKind.LECTURE, "발표 파일(강의안이 대개 슬라이드)"
    return MaterialKind.OTHER, "정해 둔 규칙에 맞는 것이 없음"


def kinds_for(session: Session, files: Iterable[File]) -> dict[uuid.UUID, KindOut]:
    """파일 여러 개의 종류를 한 번에(과목 화면). 질의는 두 번."""
    rows = list(files)
    if not rows:
        return {}
    ids = [f.id for f in rows]
    enrich = dict(session.execute(sa.select(FileText.file_id, FileText.enrich_kind).where(FileText.file_id.in_(ids))).all())
    in_assignment = set(session.scalars(sa.select(AssignmentFile.file_id).where(AssignmentFile.file_id.in_(ids))).all())
    out: dict[uuid.UUID, KindOut] = {}
    for f in rows:
        if f.material_kind is not None:
            out[f.id] = KindOut(MaterialKind(f.material_kind), False, "직접 고름")
            continue
        kind, reason = infer(f.filename, origin=f.origin, enrich_kind=enrich.get(f.id),
                             in_assignment=f.id in in_assignment, module_item=f.module_item_id is not None)
        out[f.id] = KindOut(kind, True, reason)
    return out


def kind_of(session: Session, file: File) -> KindOut:
    return kinds_for(session, [file])[file.id]
