"""파일럿 탐색 실험 과제 표(search_tasks)

Revision ID: d4e5f6a7b8c9
Revises: d3e4f5a6b7c8
Create Date: 2026-11-20 18:00:00

11/20 6번 묶음 후보 4(파일럿 탐색 실험). 참가자에게 낸 '자료 찾기' 과제의 상태와 힌트를 둔다.
지표는 search_events(experiment_tag='m3-task')에 남고, 이 표는 참가자 화면용이다. 힌트가 참가자 파일 본문의
일부라서 사용자를 지우면 함께 지운다(CASCADE). 모델은 app/domain/models/search_tasks.py.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'd4e5f6a7b8c9'
down_revision: Union[str, Sequence[str], None] = 'd3e4f5a6b7c8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'search_tasks',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('user_id', sa.Uuid(), nullable=False),
        sa.Column('batch_id', sa.Uuid(), nullable=False),
        sa.Column('position', sa.Integer(), nullable=False),
        sa.Column('file_id', sa.Uuid(), nullable=True),
        sa.Column('course_id', sa.Uuid(), nullable=True),
        sa.Column('week_no', sa.Integer(), nullable=True),
        sa.Column('hint', sa.String(length=200), nullable=False),
        sa.Column('status', sa.Enum(
            'waiting', 'active', 'found', 'gave_up', 'timeout', 'cancelled',
            name='searchtaskstatus', native_enum=False, create_constraint=False, length=32,
        ), nullable=False),
        sa.Column('session_key', sa.String(length=64), nullable=False),
        sa.Column('search_event_id', sa.Uuid(), nullable=True),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('deadline_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('ended_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ['user_id'], ['users.id'], name=op.f('fk_search_tasks_user_id_users'), ondelete='CASCADE'
        ),
        sa.ForeignKeyConstraint(
            ['file_id'], ['files.id'], name=op.f('fk_search_tasks_file_id_files'), ondelete='SET NULL'
        ),
        sa.ForeignKeyConstraint(
            ['course_id'], ['courses.id'], name=op.f('fk_search_tasks_course_id_courses'), ondelete='SET NULL'
        ),
        sa.ForeignKeyConstraint(
            ['search_event_id'], ['search_events.id'],
            name=op.f('fk_search_tasks_search_event_id_search_events'), ondelete='SET NULL',
        ),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_search_tasks')),
    )
    op.create_index('ix_search_tasks_user_status', 'search_tasks', ['user_id', 'status'])
    op.create_index(op.f('ix_search_tasks_batch_id'), 'search_tasks', ['batch_id'])


def downgrade() -> None:
    op.drop_index(op.f('ix_search_tasks_batch_id'), table_name='search_tasks')
    op.drop_index('ix_search_tasks_user_status', table_name='search_tasks')
    op.drop_table('search_tasks')
