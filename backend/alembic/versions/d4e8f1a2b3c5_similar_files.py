"""유사 파일 정리함(files 수정 시각·대체 상태, file_texts 스케치, similar_pairs)

Revision ID: d4e8f1a2b3c5
Revises: c9e3a1b2d4f6
Create Date: 2026-11-16 10:00:00

인수인계 9절 중복·버전 처리(11/4 회의): 올릴 때 묻지 않고 전부 저장하고, 유사 파일만 모은 탭에서
덮어쓰기 / 둘 다 남기기 / 합치기(11/16 결정: 버전으로 묶기)를 고른다. 지우지 않고 백업본으로 둔다.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'd4e8f1a2b3c5'
down_revision: Union[str, Sequence[str], None] = 'c9e3a1b2d4f6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('files') as batch:
        batch.add_column(sa.Column('modified_at', sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column('superseded_by_id', sa.Uuid(), nullable=True))
        batch.add_column(sa.Column('supersede_kind', sa.Enum('backup', 'version', name='supersedekind', native_enum=False, create_constraint=False, length=32), nullable=True))
        batch.add_column(sa.Column('superseded_at', sa.DateTime(timezone=True), nullable=True))
        batch.create_foreign_key('fk_files_superseded_by_id_files', 'files', ['superseded_by_id'], ['id'], ondelete='SET NULL')
        batch.create_index('ix_files_superseded_by_id', ['superseded_by_id'])
    with op.batch_alter_table('file_texts') as batch:
        batch.add_column(sa.Column('sketch', sa.JSON(), nullable=True))
    op.create_table(
        'similar_pairs',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('user_id', sa.Uuid(), nullable=False),
        sa.Column('file_a_id', sa.Uuid(), nullable=False),
        sa.Column('file_b_id', sa.Uuid(), nullable=False),
        sa.Column('kind', sa.Enum('same', 'similar', 'name', name='similarkind', native_enum=False, create_constraint=False, length=32), nullable=False),
        sa.Column('score', sa.Float(), nullable=False),
        sa.Column('status', sa.Enum('open', 'resolved', name='similarstatus', native_enum=False, create_constraint=False, length=32), nullable=False),
        sa.Column('resolution', sa.Enum('overwrite', 'keep_both', 'merge', name='similarresolution', native_enum=False, create_constraint=False, length=32), nullable=True),
        sa.Column('resolved_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['file_a_id'], ['files.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['file_b_id'], ['files.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('file_a_id', 'file_b_id'),
    )
    op.create_index('ix_similar_pairs_user_status', 'similar_pairs', ['user_id', 'status'])


def downgrade() -> None:
    op.drop_index('ix_similar_pairs_user_status', table_name='similar_pairs')
    op.drop_table('similar_pairs')
    with op.batch_alter_table('file_texts') as batch:
        batch.drop_column('sketch')
    with op.batch_alter_table('files') as batch:
        batch.drop_index('ix_files_superseded_by_id')
        batch.drop_constraint('fk_files_superseded_by_id_files', type_='foreignkey')
        batch.drop_column('superseded_at')
        batch.drop_column('supersede_kind')
        batch.drop_column('superseded_by_id')
        batch.drop_column('modified_at')
