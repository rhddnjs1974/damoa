"""과목 화면 '시험 대비'(12/4 김민성 시안, 12/7 최재원 '이대로 만들어', docs/course-exam-prep.md).

- course_exams: 과목마다 시험 목록. 이름, 시험 범위(시작·끝 주차), 날짜. 12/5부터 쓰던 course_notes.ranges(중간·기말)는
  처음 열 때 이 표로 옮기고, 중간·기말(kind)을 고치면 ranges도 함께 고친다(통합 노트 화면이 같은 범위를 쓰게).
- course_cards: 과목 화면 오른쪽 열에 사용자가 더한 칸. 종류(수식 모음, 플래시카드, 문제·퀴즈, 링크·영상, 단어장 등),
  제목, 글, 항목 목록(앞·뒤 짝). Quizlet·Anki에서 내보낸 글을 붙여 넣어 만든 칸도 여기 둔다.
"""

import uuid
from datetime import date
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.domain.models.base import IdMixin, TimestampMixin


class CourseExam(IdMixin, TimestampMixin, Base):
    __tablename__ = "course_exams"

    user_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("users.id", ondelete="CASCADE"), index=True)
    course_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("courses.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(sa.String(16))  # midterm | final | other
    name: Mapped[str] = mapped_column(sa.String(40))  # 예: 중간고사, 기말고사, 퀴즈 2
    week_from: Mapped[int] = mapped_column(sa.Integer)
    week_to: Mapped[int] = mapped_column(sa.Integer)
    exam_date: Mapped[date | None] = mapped_column(sa.Date)
    position: Mapped[int] = mapped_column(sa.Integer, default=0)


class CourseCard(IdMixin, TimestampMixin, Base):
    __tablename__ = "course_cards"

    user_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("users.id", ondelete="CASCADE"), index=True)
    course_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("courses.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(sa.String(16))  # vocab | formula | flashcard | quiz | link | memo
    title: Mapped[str] = mapped_column(sa.String(80))
    body: Mapped[str] = mapped_column(sa.Text, default="")  # 자유 글(링크·영상 칸이면 주소 줄 목록)
    # 항목: [{"front": 앞, "back": 뒤}]. 단어장·플래시카드는 낱말·뜻, 수식은 이름·식, 퀴즈는 문제·답
    items: Mapped[list[Any]] = mapped_column(sa.JSON, default=list)
    source: Mapped[str] = mapped_column(sa.String(16), default="user")  # user | quizlet | anki | csv
    position: Mapped[int] = mapped_column(sa.Integer, default=0)
