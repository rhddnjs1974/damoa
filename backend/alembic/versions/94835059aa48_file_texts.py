"""file_texts 추가

Revision ID: 94835059aa48
Revises: 5d60bc81a7b0
Create Date: 2026-11-14 17:20:19.029992

업로드 파일에서 뽑은 본문 글자를 파일당 한 행으로 저장한다(11/14 결정: files와 분리).
자동 분류의 내용 유사도, 나중에 검색(M3)과 산출물 도구가 쓴다.
시각 컬럼은 첫 마이그레이션과 같이 DB 타입 sa.DateTime(timezone=True)로 적었다.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '94835059aa48'
down_revision: Union[str, Sequence[str], None] = '5d60bc81a7b0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'file_texts',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('file_id', sa.Uuid(), nullable=False),
        sa.Column('method', sa.String(length=16), nullable=False),
        sa.Column('text', sa.Text(), nullable=False),
        sa.Column('char_count', sa.Integer(), nullable=False),
        sa.Column('truncated', sa.Boolean(), nullable=False),
        sa.Column('error', sa.String(length=200), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['file_id'], ['files.id'], name=op.f('fk_file_texts_file_id_files'), ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_file_texts')),
        sa.UniqueConstraint('file_id', name=op.f('uq_file_texts_file_id')),
    )


def downgrade() -> None:
    op.drop_table('file_texts')
