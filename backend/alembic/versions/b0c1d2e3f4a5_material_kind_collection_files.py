"""자료 종류(files.material_kind)와 모음에도 넣기(collection_files)

Revision ID: b0c1d2e3f4a5
Revises: a9b0c1d2e3f4
Create Date: 2026-12-02 12:00:00

12/1 팀 회의, 12/2 최재원 선택. 과목 화면을 강의 자료 / 과제물과 필기물 / 출제 암시 세 구역으로 나누려고 파일에
자료 종류 칸을 더한다. 사용자가 직접 고른 값만 들어가고 기존 행은 NULL(화면이 추론해 보인다).
모음과 과목 연결의 '과목 파일을 모음에도 넣기'는 collection_files 표로 잇는다(파일은 원래 과목에 그대로).
'관련 과목 지정'은 이미 있는 course_relations 표를 쓰므로 여기서 바꾸지 않는다.

되돌리기: 표를 지우고 칸을 뺀다. 사용자가 고른 자료 종류와 모음 연결은 사라지고 파일은 남는다.
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'b0c1d2e3f4a5'
down_revision: Union[str, Sequence[str], None] = 'a9b0c1d2e3f4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('files') as batch:
        batch.add_column(sa.Column(
            'material_kind',
            sa.Enum('LECTURE', 'NOTE', 'ASSIGNMENT', 'OTHER', name='materialkind',
                    native_enum=False, create_constraint=False, length=32),
            nullable=True,
        ))
    op.create_table(
        'collection_files',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('user_id', sa.Uuid(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('collection_id', sa.Uuid(), sa.ForeignKey('courses.id', ondelete='CASCADE'), nullable=False),
        sa.Column('file_id', sa.Uuid(), sa.ForeignKey('files.id', ondelete='CASCADE'), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('collection_id', 'file_id'),
    )
    op.create_index('ix_collection_files_user_id', 'collection_files', ['user_id'])
    op.create_index('ix_collection_files_collection_id', 'collection_files', ['collection_id'])
    op.create_index('ix_collection_files_file_id', 'collection_files', ['file_id'])


def downgrade() -> None:
    op.drop_index('ix_collection_files_file_id', table_name='collection_files')
    op.drop_index('ix_collection_files_collection_id', table_name='collection_files')
    op.drop_index('ix_collection_files_user_id', table_name='collection_files')
    op.drop_table('collection_files')
    with op.batch_alter_table('files') as batch:
        batch.drop_column('material_kind')
