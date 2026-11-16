"""포트폴리오(C안): 프로젝트 산출물 파일, 공개 프로필의 이름·소속, 공개 여부 기본값

Revision ID: e5f2a3b4c6d7
Revises: d4e8f1a2b3c5
Create Date: 2026-11-16 18:00:00

11/16 결정: 프로젝트는 목업 템플릿 4개 + 연결한 과목의 산출물을 가져옴, 공개 프로필은 '공개'로 표시한 항목만,
공개 주소는 사용자가 정함. 표만 추가하고 기존 행은 바꾸지 않는다.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'e5f2a3b4c6d7'
down_revision: Union[str, Sequence[str], None] = 'd4e8f1a2b3c5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'project_files',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('project_id', sa.Uuid(), nullable=False),
        sa.Column('file_id', sa.Uuid(), nullable=False),
        sa.Column('position', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['file_id'], ['files.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('project_id', 'file_id'),
    )
    op.create_index('ix_project_files_project_id', 'project_files', ['project_id'])
    op.create_index('ix_project_files_file_id', 'project_files', ['file_id'])
    with op.batch_alter_table('public_profiles') as batch:
        batch.add_column(sa.Column('public_name', sa.String(length=100), nullable=True))
        batch.add_column(sa.Column('affiliation', sa.String(length=255), nullable=True))
    # 공개 여부를 빼먹고 넣은 행이 공개되지 않도록 DB 기본값도 false(artifacts.is_public과 같게)
    with op.batch_alter_table('projects') as batch:
        batch.alter_column('is_public', existing_type=sa.Boolean(), server_default=sa.false())
    with op.batch_alter_table('profile_items') as batch:
        batch.alter_column('is_public', existing_type=sa.Boolean(), server_default=sa.false())


def downgrade() -> None:
    with op.batch_alter_table('profile_items') as batch:
        batch.alter_column('is_public', existing_type=sa.Boolean(), server_default=None)
    with op.batch_alter_table('projects') as batch:
        batch.alter_column('is_public', existing_type=sa.Boolean(), server_default=None)
    with op.batch_alter_table('public_profiles') as batch:
        batch.drop_column('affiliation')
        batch.drop_column('public_name')
    op.drop_index('ix_project_files_file_id', table_name='project_files')
    op.drop_index('ix_project_files_project_id', table_name='project_files')
    op.drop_table('project_files')
