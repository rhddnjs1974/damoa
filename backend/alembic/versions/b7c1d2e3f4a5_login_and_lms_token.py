"""로그인(비밀번호 해시)과 사용자별 eClass 토큰(암호문)

Revision ID: b7c1d2e3f4a5
Revises: 94835059aa48
Create Date: 2026-11-15 12:00:00

11/15 결정: 팀원별 로그인, 각자 자기 eClass 토큰. 토큰은 암호문으로만 둔다(app/domain/services/token_box.py).
열 추가만 하므로 SQLite에서도 그대로 돈다.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'b7c1d2e3f4a5'
down_revision: Union[str, Sequence[str], None] = '94835059aa48'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('users', sa.Column('password_hash', sa.String(length=255), nullable=True))
    op.add_column('lms_connections', sa.Column('token_ciphertext', sa.Text(), nullable=True))
    op.add_column('lms_connections', sa.Column('token_set_at', sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('lms_connections') as batch:
        batch.drop_column('token_set_at')
        batch.drop_column('token_ciphertext')
    with op.batch_alter_table('users') as batch:
        batch.drop_column('password_hash')
