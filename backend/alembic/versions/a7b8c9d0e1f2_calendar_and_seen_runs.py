"""홈 달력 일정 표와 eClass에서 사라진 과목·과제 표시 칸

Revision ID: a7b8c9d0e1f2
Revises: f6a7b8c9d0e1
Create Date: 2026-11-19 18:00:00

11/19 최재원 결정 1(데이터 모델 변경 일괄 승인)·4(달력: 개인·팀플·시험·수업, 수업은 매주 반복,
eClass 일정·공지는 제목과 링크만). 후보 15(eClass에서 사라진 과목·과제를 홈에서 빼기)는 행을 지우지 않고
'마지막으로 돌려준 동기화 실행'을 적어 두어 화면에서만 거른다. 기존 행의 새 칸은 비워 둔다(= 아직 표시한 동기화 없음,
그대로 보임).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'a7b8c9d0e1f2'
down_revision: Union[str, Sequence[str], None] = 'f6a7b8c9d0e1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_COURSE_SEEN = ('last_seen_run_id', 'assignments_seen_run_id', 'events_seen_run_id', 'announcements_seen_run_id')


def upgrade() -> None:
    op.create_table(
        'calendar_events',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('user_id', sa.Uuid(), nullable=False),
        sa.Column('kind', sa.Enum(
            'personal', 'team', 'exam', 'class', 'lms_event', 'lms_announcement',
            name='calendarkind', native_enum=False, create_constraint=False, length=32,
        ), nullable=False),
        sa.Column('title', sa.String(length=255), nullable=False),
        sa.Column('start_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('end_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('all_day', sa.Boolean(), nullable=False),
        sa.Column('repeat_days', sa.String(length=16), nullable=True),
        sa.Column('repeat_until', sa.Date(), nullable=True),
        sa.Column('course_id', sa.Uuid(), nullable=True),
        sa.Column('memo', sa.Text(), nullable=True),
        sa.Column('source', sa.Enum(
            'canvas', 'moodle', 'manual', name='source', native_enum=False, create_constraint=False, length=32,
        ), nullable=False),
        sa.Column('external_id', sa.String(length=64), nullable=True),
        sa.Column('html_url', sa.String(length=2048), nullable=True),
        sa.Column('last_seen_run_id', sa.Uuid(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ['user_id'], ['users.id'], name=op.f('fk_calendar_events_user_id_users'), ondelete='CASCADE'
        ),
        sa.ForeignKeyConstraint(
            ['course_id'], ['courses.id'], name=op.f('fk_calendar_events_course_id_courses'), ondelete='SET NULL'
        ),
        sa.ForeignKeyConstraint(
            ['last_seen_run_id'], ['sync_runs.id'],
            name=op.f('fk_calendar_events_last_seen_run_id_sync_runs'), ondelete='SET NULL',
        ),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_calendar_events')),
        sa.UniqueConstraint(
            'user_id', 'source', 'external_id', name=op.f('uq_calendar_events_user_id_source_external_id')
        ),
    )
    op.create_index('ix_calendar_events_user_start', 'calendar_events', ['user_id', 'start_at'])
    op.create_index(op.f('ix_calendar_events_course_id'), 'calendar_events', ['course_id'])

    with op.batch_alter_table('courses') as batch:
        for name in _COURSE_SEEN:
            batch.add_column(sa.Column(name, sa.Uuid(), nullable=True))
            batch.create_foreign_key(
                op.f(f'fk_courses_{name}_sync_runs'), 'sync_runs', [name], ['id'], ondelete='SET NULL'
            )
    with op.batch_alter_table('assignments') as batch:
        batch.add_column(sa.Column('last_seen_run_id', sa.Uuid(), nullable=True))
        batch.create_foreign_key(
            op.f('fk_assignments_last_seen_run_id_sync_runs'), 'sync_runs', ['last_seen_run_id'], ['id'],
            ondelete='SET NULL',
        )


def downgrade() -> None:
    with op.batch_alter_table('assignments') as batch:
        batch.drop_constraint(op.f('fk_assignments_last_seen_run_id_sync_runs'), type_='foreignkey')
        batch.drop_column('last_seen_run_id')
    with op.batch_alter_table('courses') as batch:
        for name in reversed(_COURSE_SEEN):
            batch.drop_constraint(op.f(f'fk_courses_{name}_sync_runs'), type_='foreignkey')
            batch.drop_column(name)
    op.drop_index(op.f('ix_calendar_events_course_id'), table_name='calendar_events')
    op.drop_index('ix_calendar_events_user_start', table_name='calendar_events')
    op.drop_table('calendar_events')
