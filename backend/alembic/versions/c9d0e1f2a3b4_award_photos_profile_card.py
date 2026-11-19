"""수상 사진과 프로필 카드 칸

Revision ID: c9d0e1f2a3b4
Revises: b8c9d0e1f2a3
Create Date: 2026-11-19 21:00:00

11/19 5번 묶음(결정 1 데이터 모델 일괄 승인, 결정 7 수상 사진, 후보 22 프로필 카드).
- profile_items.photo_file_id: 수상 사진(files 행, 증빙과 같은 origin=PROFILE_EVIDENCE). 파일이 지워지면 연결만 푼다.
- public_profiles.desired_role: 희망 직무.
- public_profiles.skill_tags: 기술 태그 목록(JSON). 기존 행은 빈 목록으로 시작.
기존 수상은 사진 없이 그대로 둔다(새로 등록하는 수상만 사진 필수).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'c9d0e1f2a3b4'
down_revision: Union[str, Sequence[str], None] = 'b8c9d0e1f2a3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('profile_items') as batch:
        batch.add_column(sa.Column('photo_file_id', sa.Uuid(), nullable=True))
        batch.create_foreign_key('fk_profile_items_photo_file_id_files', 'files', ['photo_file_id'], ['id'], ondelete='SET NULL')
    with op.batch_alter_table('public_profiles') as batch:
        batch.add_column(sa.Column('desired_role', sa.String(length=100), nullable=True))
        batch.add_column(sa.Column('skill_tags', sa.JSON(), server_default=sa.text("'[]'"), nullable=False))


def downgrade() -> None:
    with op.batch_alter_table('public_profiles') as batch:
        batch.drop_column('skill_tags')
        batch.drop_column('desired_role')
    with op.batch_alter_table('profile_items') as batch:
        batch.drop_constraint('fk_profile_items_photo_file_id_files', type_='foreignkey')
        batch.drop_column('photo_file_id')
