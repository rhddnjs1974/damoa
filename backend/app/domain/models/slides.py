"""슬라이드별 AI 설명(12/8 최재원 '이해 과목은 강의안 슬라이드를 한 장씩 띄우고 그 밑에 필기·녹음·AI 요약').

강의안 PDF 한 쪽이 한 행이다. 화면이 보는 쪽 근처만 그때그때 부르고, 한 번 쓴 설명은 다시 쓰지 않고 보여 준다.
쪽 글은 화면(pdf.js)이 읽어 보낸다(서버에 쪽 구분 없이 저장된 본문을 다시 자르지 않음). 설명은 그 쪽 글에 있는 내용만 쓴다.
"""

import uuid

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.domain.models.base import CreatedAtMixin, IdMixin


class SlideExplanation(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "slide_explanations"
    __table_args__ = (sa.UniqueConstraint("file_id", "page"),)

    user_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("users.id", ondelete="CASCADE"), index=True)
    file_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("files.id", ondelete="CASCADE"))
    page: Mapped[int] = mapped_column(sa.Integer)  # 1부터
    text: Mapped[str] = mapped_column(sa.Text)  # 설명(마크다운, 글도 그림도 없는 쪽은 빈 글)
    terms: Mapped[list[dict[str, str]]] = mapped_column(sa.JSON, default=list)  # 이 쪽 핵심 용어 [{name, text}]
    model: Mapped[str | None] = mapped_column(sa.String(64))
    # 12/9 판 2: 한 줄 요약과 설명 방식 판(옛 판은 다시 씀, services/slides.py VERSION)
    summary: Mapped[str] = mapped_column(sa.Text, default="", server_default="")
    version: Mapped[int] = mapped_column(sa.Integer, default=1, server_default="1")
