"""앱 안 의견 표(feedback)

Revision ID: d3e4f5a6b7c8
Revises: d2e3f4a5b6c7
Create Date: 2026-11-20 15:00:00

11/20 6번 묶음, 후보 19(앱 안 의견 보내기). 결정 1(데이터 모델 일괄 승인: 의견 표).
- 사람 번호는 탈퇴 때 비운다(SET NULL). 보낸 때의 cohort를 복사해 두어 지표 범위를 가른다.
- 종류 inconvenience/bug/suggestion, 상태 new/seen(app/domain/models/feedback.py).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'd3e4f5a6b7c8'
down_revision: Union[str, Sequence[str], None] = 'd2e3f4a5b6c7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'feedback',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('user_id', sa.Uuid(), nullable=True),
        sa.Column('cohort', sa.Enum(
            'team', 'pilot', 'demo', 'test', name='usercohort', native_enum=False, create_constraint=False, length=32,
        ), nullable=False),
        sa.Column('kind', sa.Enum(
            'inconvenience', 'bug', 'suggestion', name='feedbackkind', native_enum=False, create_constraint=False,
            length=32,
        ), nullable=False),
        sa.Column('body', sa.String(length=2000), nullable=False),
        sa.Column('path', sa.String(length=300), nullable=True),
        sa.Column('browser', sa.String(length=64), nullable=True),
        sa.Column('status', sa.Enum(
            'new', 'seen', name='feedbackstatus', native_enum=False, create_constraint=False, length=32,
        ), server_default='new', nullable=False),
        sa.Column('seen_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ['user_id'], ['users.id'], name=op.f('fk_feedback_user_id_users'), ondelete='SET NULL'
        ),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_feedback')),
    )
    op.create_index('ix_feedback_user_created', 'feedback', ['user_id', 'created_at'])
    op.create_index('ix_feedback_created_at', 'feedback', ['created_at'])


def downgrade() -> None:
    op.drop_index('ix_feedback_created_at', table_name='feedback')
    op.drop_index('ix_feedback_user_created', table_name='feedback')
    op.drop_table('feedback')
