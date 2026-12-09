"""내 파일을 강의안 항목·과제에 붙이기(11/19 4번 묶음, 팀원 피드백 6-2·6-3).

- 강의안 항목에 내 필기: files.module_item_id. 붙이면 파일을 그 항목의 과목·주차로 옮긴다(사용자가 자리를 정한
  것이므로 correct_file을 거친다. 자동 분류 기록이 있으면 확정·고침으로 M2에 들어간다). 떼면 연결만 푼다.
- 과제에 내 파일: assignment_files. 파일 자리는 바꾸지 않는다(같은 파일을 주차 칸과 과제 아래 양쪽에서 본다).
- 남의 항목·과제·파일, eClass 제출 파일, 옛 판(목록에서 빠진 파일)은 붙이지 않는다.
- 연결이 가리키는 파일·항목·과제가 지워져도 다른 쪽은 지우지 않는다(FK SET NULL / 연결 행만 CASCADE).
"""

from __future__ import annotations

import uuid

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.domain.models import Assignment, AssignmentFile, Course, CourseModule, File, FileOrigin, ModuleItem, User
from app.domain.services.uploads import correct_file, latest_event, release_item_if_moved

__all__ = [
    "AttachError",
    "attach_to_assignment",
    "attach_to_item",
    "detach_from_assignment",
    "detach_from_item",
    "own_item",
    "release_item_if_moved",
]


class AttachError(ValueError):
    """붙일 수 없는 경우. not_found면 404(남의 것이거나 없음), 아니면 400."""

    def __init__(self, message: str, not_found: bool = False) -> None:
        super().__init__(message)
        self.not_found = not_found


def own_item(session: Session, user: User, item_id: uuid.UUID) -> tuple[ModuleItem, CourseModule, Course]:
    row = session.execute(
        sa.select(ModuleItem, CourseModule, Course)
        .join(CourseModule, CourseModule.id == ModuleItem.module_id)
        .join(Course, Course.id == CourseModule.course_id)
        .where(ModuleItem.id == item_id, Course.user_id == user.id)
    ).first()
    if row is None:
        raise AttachError("강의안 항목이 없습니다", not_found=True)
    return row[0], row[1], row[2]


def _own_assignment(session: Session, user: User, assignment_id: uuid.UUID) -> Assignment:
    assignment = session.scalars(
        sa.select(Assignment).join(Course, Course.id == Assignment.course_id).where(
            Assignment.id == assignment_id, Course.user_id == user.id
        )
    ).first()
    if assignment is None:
        raise AttachError("과제가 없습니다", not_found=True)
    return assignment


def _attachable(session: Session, user: User, file_id: uuid.UUID) -> File:
    file = session.get(File, file_id)
    if file is None or file.user_id != user.id:
        raise AttachError("파일이 없습니다", not_found=True)
    if file.origin != FileOrigin.USER_UPLOAD:
        raise AttachError("내가 올린 파일만 붙일 수 있습니다(eClass 제출 파일은 과제 아래에 이미 보입니다)")
    if file.superseded_by_id is not None:
        raise AttachError("이전 버전은 붙일 수 없습니다. 먼저 되살려 주세요")
    return file


def attach_to_item(session: Session, user: User, file_id: uuid.UUID, item_id: uuid.UUID) -> File:
    """내 필기를 강의안 항목에 붙이고 그 항목의 과목·주차로 옮긴다.

    항목에 주차가 없으면(주차 없는 모듈의 항목) 같은 과목 안에서는 지금 주차를 그대로 두고, 다른 과목에서 오면 주차 미정.
    자리가 같아도 자동 분류 기록이 있고 아직 판단하지 않았으면 correct_file로 '확정'을 남긴다. 사용자가 그 자리를 맞다고
    고른 것이기 때문이다(검토에서 찾음: 다른 자리에 붙인 '고침'만 남아 M2가 고침 쪽으로 기울었다). 이미 판단한 기록은 건드리지 않는다.
    """
    file = _attachable(session, user, file_id)
    item, module, course = own_item(session, user, item_id)
    week = item.week_no if item.week_no is not None else module.week_no
    if week is None and file.course_id == course.id:
        week = file.week_no
    if file.course_id != course.id or file.week_no != week:
        correct_file(session, user, file, course.id, week)
    else:
        event = latest_event(session, file)
        if event is not None and event.decided_at is None:
            correct_file(session, user, file, course.id, week)
    file.module_item_id = item.id
    session.commit()
    return file


def detach_from_item(session: Session, user: User, file_id: uuid.UUID) -> File:
    file = session.get(File, file_id)
    if file is None or file.user_id != user.id:
        raise AttachError("파일이 없습니다", not_found=True)
    file.module_item_id = None
    session.commit()
    return file


def attach_to_assignment(session: Session, user: User, file_id: uuid.UUID, assignment_id: uuid.UUID) -> File:
    file = _attachable(session, user, file_id)
    assignment = _own_assignment(session, user, assignment_id)
    exists = session.scalar(
        sa.select(AssignmentFile.id).where(AssignmentFile.assignment_id == assignment.id, AssignmentFile.file_id == file.id)
    )
    if exists is None:
        session.add(AssignmentFile(user_id=user.id, assignment_id=assignment.id, file_id=file.id))
        session.commit()
    return file


def detach_from_assignment(session: Session, user: User, file_id: uuid.UUID, assignment_id: uuid.UUID) -> None:
    assignment = _own_assignment(session, user, assignment_id)
    deleted = session.execute(
        sa.delete(AssignmentFile).where(
            AssignmentFile.assignment_id == assignment.id,
            AssignmentFile.file_id == file_id,
            AssignmentFile.user_id == user.id,
        )
    )
    if deleted.rowcount == 0:  # type: ignore[attr-defined]
        raise AttachError("붙인 파일이 없습니다", not_found=True)
    session.commit()
