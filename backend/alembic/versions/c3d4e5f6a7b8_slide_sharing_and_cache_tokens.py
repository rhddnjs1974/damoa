"""12/9 슬라이드 해설 비용 줄이기: 수강생끼리 나눠 쓰는 지문, AI 호출 기록의 캐시 토큰

최재원 '강의안 하나에 3.3달러는 현실적이지 않다'.

Revision ID: c3d4e5f6a7b8
Revises: e1f2a3b4c5d6
Create Date: 2026-12-09 20:00:00
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'c3d4e5f6a7b8'
down_revision: Union[str, Sequence[str], None] = 'e1f2a3b4c5d6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('slide_course_maps', sa.Column('share_key', sa.String(length=64), nullable=True))
    op.create_index(op.f('ix_slide_course_maps_share_key'), 'slide_course_maps', ['share_key'], unique=False)
    op.add_column('slide_deck_plans', sa.Column('share_key', sa.String(length=64), nullable=True))
    op.create_index(op.f('ix_slide_deck_plans_share_key'), 'slide_deck_plans', ['share_key'], unique=False)
    op.add_column('ai_usage_logs', sa.Column('cache_write_tokens', sa.Integer(), server_default='0', nullable=False))
    op.add_column('ai_usage_logs', sa.Column('cache_read_tokens', sa.Integer(), server_default='0', nullable=False))


def downgrade() -> None:
    with op.batch_alter_table('ai_usage_logs') as batch:
        batch.drop_column('cache_read_tokens')
        batch.drop_column('cache_write_tokens')
    op.drop_index(op.f('ix_slide_deck_plans_share_key'), table_name='slide_deck_plans')
    with op.batch_alter_table('slide_deck_plans') as batch:
        batch.drop_column('share_key')
    op.drop_index(op.f('ix_slide_course_maps_share_key'), table_name='slide_course_maps')
    with op.batch_alter_table('slide_course_maps') as batch:
        batch.drop_column('share_key')
