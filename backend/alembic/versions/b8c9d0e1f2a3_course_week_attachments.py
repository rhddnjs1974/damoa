"""과목 화면 주차 중심: 강의안 항목에 내 필기 붙이기, 과제에 내 파일 붙이기

Revision ID: b8c9d0e1f2a3
Revises: a7b8c9d0e1f2
Create Date: 2026-11-19 18:00:00

11/19 4번 묶음(결정 1 데이터 모델 일괄 승인, 결정 6 과목 화면).
- files.module_item_id: 이 파일이 내 필기인 eClass 주차 항목(팀원 피드백 6-3). 항목이 지워지면 연결만 푼다.
- assignment_files: 과제에 내가 붙인 파일(팀원 피드백 6-2). eClass 제출물(submission_files)과 따로 둔다.
기존 행은 건드리지 않는다(연결 없음으로 시작).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'b8c9d0e1f2a3'
down_revision: Union[str, Sequence[str], None] = 'a7b8c9d0e1f2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('files') as batch:
        batch.add_column(sa.Column('module_item_id', sa.Uuid(), nullable=True))
        batch.create_foreign_key('fk_files_module_item_id_module_items', 'module_items', ['module_item_id'], ['id'], ondelete='SET NULL')
        batch.create_index('ix_files_module_item_id', ['module_item_id'])
    op.create_table(
        'assignment_files',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('user_id', sa.Uuid(), nullable=False),
        sa.Column('assignment_id', sa.Uuid(), nullable=False),
        sa.Column('file_id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], name='fk_assignment_files_user_id_users', ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['assignment_id'], ['assignments.id'], name='fk_assignment_files_assignment_id_assignments', ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['file_id'], ['files.id'], name='fk_assignment_files_file_id_files', ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id', name='pk_assignment_files'),
        sa.UniqueConstraint('assignment_id', 'file_id', name='uq_assignment_files_assignment_id_file_id'),
    )
    op.create_index('ix_assignment_files_user_id', 'assignment_files', ['user_id'])
    op.create_index('ix_assignment_files_file_id', 'assignment_files', ['file_id'])


def downgrade() -> None:
    op.drop_index('ix_assignment_files_file_id', table_name='assignment_files')
    op.drop_index('ix_assignment_files_user_id', table_name='assignment_files')
    op.drop_table('assignment_files')
    with op.batch_alter_table('files') as batch:
        batch.drop_index('ix_files_module_item_id')
        batch.drop_constraint('fk_files_module_item_id_module_items', type_='foreignkey')
        batch.drop_column('module_item_id')
