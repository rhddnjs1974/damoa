"""개인정보 안내 동의, 비밀번호 재설정 코드, 탈퇴해도 지표 기록을 남기는 외래키

Revision ID: d2e3f4a5b6c7
Revises: d1e2f3a4b5c6
Create Date: 2026-11-20 15:00:00

11/20 6번 묶음(후보 5 계정 관리, 결정 11 파일럿 운영).
- users.privacy_agreed_at, users.privacy_version: 개인정보 처리 안내에 동의한 시각과 그때의 안내 판. 기존 사용자는 비어 있어
  로그인 뒤 동의 화면을 한 번 본다.
- users.reset_code_hash, reset_code_expires_at, reset_attempts: 관리자가 발급하는 비밀번호 재설정 코드(해시만 저장).
- sync_runs, classification_events, search_events의 user_id: 비울 수 있게 하고 외래키를 ON DELETE SET NULL로 바꾼다.
  탈퇴하면 계정 행을 지우는데, 지표용 기록은 사람 번호만 비워 남긴다(11/19 결정). ai_usage_logs, event_logs는 처음부터 SET NULL.
  외래키 이름은 첫 마이그레이션(73c283960847)이 붙인 이름 그대로다.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'd2e3f4a5b6c7'
down_revision: Union[str, Sequence[str], None] = 'd1e2f3a4b5c6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_METRIC_TABLES = ('sync_runs', 'classification_events', 'search_events')


def upgrade() -> None:
    with op.batch_alter_table('users') as batch:
        batch.add_column(sa.Column('privacy_agreed_at', sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column('privacy_version', sa.String(length=32), nullable=True))
        batch.add_column(sa.Column('reset_code_hash', sa.String(length=255), nullable=True))
        batch.add_column(sa.Column('reset_code_expires_at', sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column('reset_attempts', sa.Integer(), server_default='0', nullable=False))

    for table in _METRIC_TABLES:
        name = f'fk_{table}_user_id_users'
        with op.batch_alter_table(table) as batch:
            batch.alter_column('user_id', existing_type=sa.Uuid(), nullable=True)
            batch.drop_constraint(name, type_='foreignkey')
            batch.create_foreign_key(name, 'users', ['user_id'], ['id'], ondelete='SET NULL')


def downgrade() -> None:
    for table in _METRIC_TABLES:
        name = f'fk_{table}_user_id_users'
        # 사람 번호를 비운 기록(탈퇴한 사람의 기록)은 NOT NULL로 되돌릴 수 없어 지운다
        op.execute(f"DELETE FROM {table} WHERE user_id IS NULL")
        with op.batch_alter_table(table) as batch:
            batch.drop_constraint(name, type_='foreignkey')
            batch.create_foreign_key(name, 'users', ['user_id'], ['id'], ondelete='CASCADE')
            batch.alter_column('user_id', existing_type=sa.Uuid(), nullable=False)

    with op.batch_alter_table('users') as batch:
        batch.drop_column('reset_attempts')
        batch.drop_column('reset_code_expires_at')
        batch.drop_column('reset_code_hash')
        batch.drop_column('privacy_version')
        batch.drop_column('privacy_agreed_at')
