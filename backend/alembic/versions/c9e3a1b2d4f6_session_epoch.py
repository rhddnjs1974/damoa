"""users.session_epoch(로그아웃하면 이전 로그인 쿠키를 모두 무효로)

Revision ID: c9e3a1b2d4f6
Revises: b7c1d2e3f4a5
Create Date: 2026-11-15 18:00:00

11/15 검토에서 찾음: 서명 쿠키만으로는 로그아웃해도 복사된 쿠키가 만료 때까지 살아 있었다.
쿠키에 세대 번호를 넣고, 로그아웃하면 사용자의 세대를 올린다.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'c9e3a1b2d4f6'
down_revision: Union[str, Sequence[str], None] = 'b7c1d2e3f4a5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('users', sa.Column('session_epoch', sa.Integer(), server_default='0', nullable=False))


def downgrade() -> None:
    with op.batch_alter_table('users') as batch:
        batch.drop_column('session_epoch')
