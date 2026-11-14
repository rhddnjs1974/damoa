"""artifacts.is_public 추가

Revision ID: 5d60bc81a7b0
Revises: 73c283960847
Create Date: 2026-10-29 23:00:00.000000

산출물(단어장·순서도 등)을 공개 프로필(포트폴리오)에 보일 수 있게 한다.
인수인계 5.3 "쌓인 내용이 포트폴리오로 이어지는 형태", 6절 C안 4단계 "쌓인 것들로 프로필이 만들어진다".
기본값은 비공개(false). 이미 있는 행도 false로 채우기 위해 server_default를 둔다.
설계 설명: docs/data-model.md 4.4, 4.6절.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '5d60bc81a7b0'
down_revision: Union[str, Sequence[str], None] = '73c283960847'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        'artifacts',
        sa.Column('is_public', sa.Boolean(), server_default=sa.false(), nullable=False),
    )


def downgrade() -> None:
    """Downgrade schema."""
    # SQLite 3.35 이상은 DROP COLUMN을 직접 지원한다(Python 3.11+ 기본 포함)
    op.drop_column('artifacts', 'is_public')
