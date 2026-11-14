"""모든 모델이 함께 쓰는 조각: UUID 기본키, 생성·수정 시각, 타입 도우미.

규칙 요약
- 기본키는 UUID(`id`), 파이썬 쪽에서 uuid4로 만든다.
- 시각은 항상 UTC + timezone 정보가 있는 datetime. timezone 없는(naive) 값을 넣으면 오류를 낸다.
  (KST 값을 넣으면 UTC로 바꿔 저장하고, 읽을 때는 항상 UTC로 돌려준다 — SQLite·PostgreSQL 동일)
- Enum은 DB에 값 문자열(VARCHAR)로 저장한다(native_enum=False).
- JSON 컬럼은 최상위의 수정(append, 키 대입)만 자동 감지한다. 안쪽 객체를 고쳤다면 새 객체를 다시 대입할 것.
"""

import uuid
from datetime import datetime, timezone
from enum import Enum

import sqlalchemy as sa
from sqlalchemy.engine import Dialect
from sqlalchemy.ext.mutable import MutableDict, MutableList
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import TypeDecorator


def utcnow() -> datetime:
    """현재 시각(UTC, timezone 포함). datetime.utcnow()는 naive라서 쓰지 않는다."""
    return datetime.now(timezone.utc)


class UTCDateTime(TypeDecorator[datetime]):
    """UTC로 저장하고 UTC(timezone 포함)로 읽는 시각 타입.

    DB 타입은 DateTime(timezone=True) 그대로다(PostgreSQL: timestamptz, SQLite: 문자열).
    SQLite는 timezone을 저장하지 못하므로, 저장 전에 UTC로 바꾸고 읽은 뒤 UTC를 붙인다.
    """

    impl = sa.DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError(
                "timezone 정보가 없는 datetime은 저장할 수 없습니다. "
                "datetime.now(timezone.utc) 또는 app.domain.models.base.utcnow()를 쓰세요."
            )
        return value.astimezone(timezone.utc)

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)


def _enum_values(enum_cls: type[Enum]) -> list[str]:
    return [str(member.value) for member in enum_cls]


def enum_type(enum_cls: type[Enum]) -> sa.Enum:
    """DB 중립 Enum 타입. VARCHAR(32)에 멤버의 값을 저장하고, 잘못된 문자열은 저장 전에 거부한다."""
    return sa.Enum(
        enum_cls,
        native_enum=False,  # PostgreSQL ENUM 타입을 만들지 않는다(값 추가가 쉬움)
        create_constraint=False,  # CHECK도 만들지 않는다 → 값 추가 시 마이그레이션 불필요
        length=32,
        values_callable=_enum_values,
        validate_strings=True,
    )


# JSON 컬럼 타입. 최상위 dict/list 수정은 자동으로 저장 대상이 된다.
JSONDict = MutableDict.as_mutable(sa.JSON())
JSONList = MutableList.as_mutable(sa.JSON())


class IdMixin:
    """UUID 기본키."""

    id: Mapped[uuid.UUID] = mapped_column(
        sa.Uuid, primary_key=True, default=uuid.uuid4, sort_order=-100
    )

    def __repr__(self) -> str:
        return f"<{type(self).__name__} id={self.id}>"


class CreatedAtMixin:
    """생성 시각만 있는 테이블(로그성 테이블)."""

    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, sort_order=100)


class TimestampMixin(CreatedAtMixin):
    """생성·수정 시각이 있는 테이블. updated_at은 ORM으로 UPDATE할 때 자동 갱신된다."""

    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utcnow, onupdate=utcnow, sort_order=101
    )
