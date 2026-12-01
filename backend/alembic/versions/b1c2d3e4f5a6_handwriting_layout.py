"""필기 인식 정리: file_texts.enrich_layout

Revision ID: b1c2d3e4f5a6
Revises: b0c1d2e3f4a5
Create Date: 2026-12-02 15:00:00

12/1 팀 회의 8번(손글씨 정리, 그림, 강조 표시). 사진 필기의 그림 자리(쪽 기준 비율 사각형)와 주제별로 다시 묶은 정리본을
본문(text) 밖에 둔다. 본문은 원래 순서 그대로라 분류·검색·유사 파일은 바뀌지 않는다. 기존 행은 비어 있음(화면은 본문만 보인다).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'b1c2d3e4f5a6'
down_revision: Union[str, Sequence[str], None] = 'b0c1d2e3f4a5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('file_texts') as batch:
        batch.add_column(sa.Column('enrich_layout', sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('file_texts') as batch:
        batch.drop_column('enrich_layout')
