"""사용 통계(Amplitude) 보내기 동의

Revision ID: f6a7b8c9d0e1
Revises: e5f2a3b4c6d7
Create Date: 2026-11-16 22:00:00

11/16 결정: 분석 솔루션은 Amplitude, 동의는 기본 꺼짐(동의해야 보냄). 칸만 추가하고 기존 행은 비워 둔다(= 아직 묻지 않음).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'f6a7b8c9d0e1'
down_revision: Union[str, Sequence[str], None] = 'e5f2a3b4c6d7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('users') as batch:
        batch.add_column(sa.Column('analytics_consent', sa.Boolean(), nullable=True))
        batch.add_column(sa.Column('analytics_consent_at', sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('users') as batch:
        batch.drop_column('analytics_consent_at')
        batch.drop_column('analytics_consent')
