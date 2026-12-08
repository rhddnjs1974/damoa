"""파일 메타데이터와 제출물-파일 연결.

- 실물은 STORAGE_DIR 아래에 저장하고 DB에는 storage_key(상대 경로)만 둔다.
- LMS 다운로드 URL은 저장하지 않는다: 서명(verifier)이 붙어 있고 만료되며, 그 자체가 접근 권한이다.
  다시 받아야 하면 동기화 때 LMS API로 새 URL을 받는다.
- M4 저장 용량 비용은 실물이 있는 파일(storage_key가 있는 행)의 size_bytes 합으로 계산한다.
"""

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base
from app.domain.models.base import CreatedAtMixin, IdMixin, TimestampMixin, UTCDateTime, enum_type
from app.domain.models.enums import (
    FileOrigin,
    MaterialKind,
    SimilarKind,
    SimilarResolution,
    SimilarStatus,
    Source,
    SupersedeKind,
)

if TYPE_CHECKING:
    from app.domain.models.academic import Course, Term
    from app.domain.models.projects import Project


class File(IdMixin, TimestampMixin, Base):
    """업로드·동기화된 파일 한 개. course_id·week_no는 현재(사용자가 확정한) 분류 결과다."""

    __tablename__ = "files"
    __table_args__ = (
        sa.UniqueConstraint("user_id", "source", "external_id"),
        sa.Index("ix_files_user_sha256", "user_id", "sha256"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("users.id", ondelete="CASCADE"))
    origin: Mapped[FileOrigin] = mapped_column(enum_type(FileOrigin))
    filename: Mapped[str] = mapped_column(sa.String(255))  # 표시용 파일 이름
    content_type: Mapped[str | None] = mapped_column(sa.String(255))
    size_bytes: Mapped[int | None] = mapped_column(sa.BigInteger)
    storage_key: Mapped[str | None] = mapped_column(sa.String(512))  # 실물을 받지 않았으면 None
    source: Mapped[Source] = mapped_column(enum_type(Source), default=Source.MANUAL)
    external_id: Mapped[str | None] = mapped_column(sa.String(64))  # LMS 첨부 id
    sha256: Mapped[str | None] = mapped_column(sa.String(64))  # 중복 업로드 확인용(hex)
    course_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("courses.id", ondelete="SET NULL"), index=True
    )
    term_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("terms.id", ondelete="SET NULL"), index=True
    )
    week_no: Mapped[int | None] = mapped_column(sa.Integer)
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("projects.id", ondelete="SET NULL"), index=True
    )

    # 11/16 유사 파일 정리함. modified_at: 브라우저가 알려 준 파일 수정 시각(어느 쪽이 최신인지 보여 주려고).
    # superseded_by_id: 덮어쓰기(백업본)나 버전 묶기로 목록에서 빠졌으면 대신 남은 파일. 지우지 않는다.
    modified_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    superseded_by_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("files.id", ondelete="SET NULL"), index=True
    )
    supersede_kind: Mapped[SupersedeKind | None] = mapped_column(enum_type(SupersedeKind))
    superseded_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    # 11/19 4번 묶음(팀원 피드백 6-3): 이 파일이 내 필기인 강의안 항목(eClass 주차 항목). 그 사용자 과목의 항목만.
    # 항목이 지워지면 연결만 풀리고 파일은 남는다. 파일을 다른 과목으로 옮기면 연결을 푼다(services/attachments.py)
    module_item_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("module_items.id", ondelete="SET NULL"), index=True
    )

    # 12/2 자료 종류(강의 자료 / 필기 / 과제 / 그 밖). 사용자가 고른 값만. None이면 services/material_kind.py가 추론해 보인다
    material_kind: Mapped[MaterialKind | None] = mapped_column(enum_type(MaterialKind))
    # 12/8 '필요한 자료만 골라 바로 정리': 노트(요약)에 넣을지. None이면 기본값(과제물은 빼고 나머지는 넣음, course_notes.included)
    note_include: Mapped[bool | None] = mapped_column(sa.Boolean)

    course: Mapped["Course | None"] = relationship()
    term: Mapped["Term | None"] = relationship()
    project: Mapped["Project | None"] = relationship()


class FileText(IdMixin, CreatedAtMixin, Base):
    """파일에서 뽑은 본문 글자. 파일 하나당 한 행(11/14 결정: files와 분리).

    자동 분류(내용 유사도)가 쓰고, 나중에 검색(M3)과 산출물 도구도 쓴다.
    files 목록을 읽을 때 큰 본문이 같이 읽히지 않도록 테이블을 나눴다.
    method: 어떻게 읽었는지(pdf, pptx, docx, hwpx, hwp, text) 또는 none(지원하지 않는 형식·글자 없음).
    """

    __tablename__ = "file_texts"

    file_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("files.id", ondelete="CASCADE"), unique=True
    )
    method: Mapped[str] = mapped_column(sa.String(16))
    text: Mapped[str] = mapped_column(sa.Text, default="")
    char_count: Mapped[int] = mapped_column(sa.Integer, default=0)
    truncated: Mapped[bool] = mapped_column(sa.Boolean, default=False)  # 길이 상한으로 잘렸는지
    error: Mapped[str | None] = mapped_column(sa.String(200))  # 읽다가 실패한 이유(예외 종류만)
    # 유사 파일 찾기용 bottom-k 스케치(app/domain/similar/detect.py). None: 아직 안 만듦, []: 본문이 짧아 쓰지 않음
    # none_as_null: 파이썬 None을 JSON 'null'이 아니라 SQL NULL로 저장해야 "아직 안 만듦"을 IS NULL로 찾을 수 있다
    sketch: Mapped[list[int] | None] = mapped_column(sa.JSON(none_as_null=True))

    # 11/26 파일 처리 단계(docs/enrich.md): 손글씨 필기 인식(Claude가 이미지·PDF를 읽음)과 강의 녹음 전사본(브라우저 Whisper).
    # text는 늘 '가장 좋은 본문'이라 분류·검색·유사 파일이 그대로 쓴다. 처리로 본문이 바뀌면 바뀌기 전 추출을 original_text에 둔다.
    # enrich_kind: handwriting(필기 인식) | transcript(녹음 전사본). None: 처리 대상 아님
    # enrich_status: pending(할 차례) | running(쪽 나눠 처리 중) | done | failed | skipped(형식·크기 때문에 하지 않음)
    original_text: Mapped[str | None] = mapped_column(sa.Text)
    enrich_kind: Mapped[str | None] = mapped_column(sa.String(16))
    enrich_status: Mapped[str | None] = mapped_column(sa.String(16), index=True)
    enrich_model: Mapped[str | None] = mapped_column(sa.String(64))  # 실제로 응답한 모델(대체가 일어나면 그 모델)
    enrich_error: Mapped[str | None] = mapped_column(sa.String(200))  # 사용자에게 보일 이유(원문·키 없음)
    enrich_pages_done: Mapped[int] = mapped_column(sa.Integer, default=0, server_default="0")
    enrich_pages_total: Mapped[int | None] = mapped_column(sa.Integer)
    enrich_partial: Mapped[str | None] = mapped_column(sa.Text)  # 쪽 나눠 처리하는 동안 쌓는 글자
    enriched_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    # 과목 사전 교정 기록 [{"from": "사가", "to": "사과", "count": 2}]. 되돌릴 수 있게 남긴다
    corrections: Mapped[list[dict[str, object]] | None] = mapped_column(sa.JSON(none_as_null=True))
    # AI가 비어 있는 빈칸을 추측한 것 [{"context": "...", "guess": "..."}]. 본문(text)에는 넣지 않는다(믿음 정도가 다름)
    blank_guesses: Mapped[list[dict[str, object]] | None] = mapped_column(sa.JSON(none_as_null=True))
    # 12/2 필기 인식 정리(12/1 회의 8번): 본문(text) 밖에 두는 것. 본문은 원래 순서 그대로다.
    # {"figures": [{"page", "n", "caption", "box": [x, y, w, h]}], "topics": [{"title", "parts": [{"page", "text"}]}]}
    # figures: 사진 파일의 그림 자리(쪽 기준 0~1 비율, 화면이 원본 사진에서 잘라 보임). topics: 주제별로 다시 묶은 정리본.
    # None: 12/2 전에 인식했거나 필기 인식이 아닌 파일(화면은 본문만 보인다)
    enrich_layout: Mapped[dict[str, object] | None] = mapped_column(sa.JSON(none_as_null=True))
    # 핵심 개념(연관 자료·개념 검색). 뽑은 방법은 concepts_method(terms: 본문 낱말 통계)
    concepts: Mapped[list[str] | None] = mapped_column(sa.JSON(none_as_null=True))
    concepts_method: Mapped[str | None] = mapped_column(sa.String(16))
    # 녹음 전사본: 녹음 길이(초)와 녹음 파일 이름. 녹음 원본은 서버에 올리지 않는다(11/26 결정: 글자만 남김)
    media_seconds: Mapped[float | None] = mapped_column(sa.Float)
    media_name: Mapped[str | None] = mapped_column(sa.String(255))


class SubmissionFile(IdMixin, CreatedAtMixin, Base):
    """제출물과 첨부 파일의 연결(다대다). 보통은 Submission.files로 다룬다."""

    __tablename__ = "submission_files"
    __table_args__ = (sa.UniqueConstraint("submission_id", "file_id"),)

    submission_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("submissions.id", ondelete="CASCADE")
    )
    file_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("files.id", ondelete="CASCADE"), index=True
    )


class SimilarPair(IdMixin, CreatedAtMixin, Base):
    """유사 파일 정리함의 한 쌍(11/16). 올릴 때 묻지 않고 전부 저장한 뒤, 여기 모아 사용자가 나중에 고른다.

    file_a_id < file_b_id(문자열 비교)로 저장해 같은 쌍이 두 번 생기지 않게 한다.
    한쪽이 백업본·이전 버전이 되면(superseded) 정리함에서 보이지 않는다.
    """

    __tablename__ = "similar_pairs"
    __table_args__ = (
        sa.UniqueConstraint("file_a_id", "file_b_id"),
        sa.Index("ix_similar_pairs_user_status", "user_id", "status"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("users.id", ondelete="CASCADE"))
    file_a_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("files.id", ondelete="CASCADE"))
    file_b_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("files.id", ondelete="CASCADE"))
    kind: Mapped[SimilarKind] = mapped_column(enum_type(SimilarKind))
    score: Mapped[float] = mapped_column(sa.Float)
    status: Mapped[SimilarStatus] = mapped_column(enum_type(SimilarStatus), default=SimilarStatus.OPEN)
    resolution: Mapped[SimilarResolution | None] = mapped_column(enum_type(SimilarResolution))
    resolved_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

    file_a: Mapped[File] = relationship(foreign_keys=[file_a_id])
    file_b: Mapped[File] = relationship(foreign_keys=[file_b_id])


class AssignmentFile(IdMixin, CreatedAtMixin, Base):
    """과제에 내가 붙인 파일(11/19 4번 묶음, 팀원 피드백 6-2). eClass 제출물(submission_files)과 따로 둔다.

    사용자 본인의 과제(본인 과목의 과제)와 본인 파일만 잇는다. 과제·파일·사용자가 지워지면 연결도 지운다.
    """

    __tablename__ = "assignment_files"
    __table_args__ = (sa.UniqueConstraint("assignment_id", "file_id"),)

    user_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("users.id", ondelete="CASCADE"), index=True)
    assignment_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("assignments.id", ondelete="CASCADE"))
    file_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("files.id", ondelete="CASCADE"), index=True)


class CollectionFile(IdMixin, CreatedAtMixin, Base):
    """모음에도 넣은 파일(12/2 최재원 선택 '모음과 과목 연결 둘 다'). 파일은 원래 과목에 그대로 있고 모음 화면에도 보인다.

    프로젝트의 project_files와 같은 생각이다. 모음에는 projects 행이 없어 따로 둔다. 모음이나 파일이 지워지면 연결만 사라진다.
    """

    __tablename__ = "collection_files"
    __table_args__ = (sa.UniqueConstraint("collection_id", "file_id"),)

    user_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("users.id", ondelete="CASCADE"), index=True)
    collection_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("courses.id", ondelete="CASCADE"), index=True)
    file_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("files.id", ondelete="CASCADE"), index=True)
