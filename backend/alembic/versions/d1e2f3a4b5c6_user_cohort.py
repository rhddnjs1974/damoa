"""사용자 구분(cohort)

Revision ID: d1e2f3a4b5c6
Revises: c9d0e1f2a3b4
Create Date: 2026-11-20 12:00:00

11/20 6번 묶음(결정 1 데이터 모델 일괄 승인, 결정 11 파일럿 운영: 참가자 구분, 팀·시연 계정은 지표에서 뺌).
- users.cohort: team / pilot / demo / test(app/domain/models/enums.py UserCohort). 기존 사용자는 team.
- 시연 합성 데이터 계정(표시 이름 '시연(합성 데이터)'이면서 source=canvas, external_id가 'demo-'로 시작하는 학기가 있는 계정,
  app/api/metrics.py is_seed_demo_user와 같은 판정)은 demo로 바꾼다.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'd1e2f3a4b5c6'
down_revision: Union[str, Sequence[str], None] = 'c9d0e1f2a3b4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('users') as batch:
        batch.add_column(sa.Column('cohort', sa.Enum('team', 'pilot', 'demo', 'test', name='usercohort', native_enum=False,
                                                     create_constraint=False, length=32),
                                   server_default='team', nullable=False))
    op.execute(
        "UPDATE users SET cohort = 'demo' WHERE display_name = '시연(합성 데이터)' AND EXISTS ("
        "SELECT 1 FROM terms WHERE terms.user_id = users.id AND terms.source = 'canvas' "
        "AND terms.external_id LIKE 'demo-%')"
    )


def downgrade() -> None:
    with op.batch_alter_table('users') as batch:
        batch.drop_column('cohort')
