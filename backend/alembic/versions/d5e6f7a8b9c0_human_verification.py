"""사람 검증: 유사 파일 정답 쌍과 AI 결과 항목 채점

Revision ID: d5e6f7a8b9c0
Revises: d4e5f6a7b8c9
Create Date: 2026-11-20 18:00:00

11/20 6번 묶음(결정 1 데이터 모델 일괄 승인, 결정 9 사람 검증: 유사 파일 정답 쌍과 AI 결과 채점 둘 다 팀원이 직접).
- similar_labels: 팀원이 자기 파일 두 개를 보고 고른 답(same / version / different), 그때 시스템이 그 쌍을 찾았는지와
  종류·점수, 같은 과목인지, 두 모집단 크기(재현율 어림용).
- ai_item_grades: AI 산출물 항목마다 사람 채점(correct / partial / wrong), 그때 1층 근거 확인 결과,
  scripts/judge_ai_quality.py의 Claude 채점 결과.
사람·파일·산출물이 지워져도 행은 남기고 번호만 비운다(SET NULL). 기존 행은 없다(새 표).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'd5e6f7a8b9c0'
down_revision: Union[str, Sequence[str], None] = 'd4e5f6a7b8c9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _enum(*values: str, name: str) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, create_constraint=False, length=32)


def upgrade() -> None:
    op.create_table(
        'similar_labels',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('user_id', sa.Uuid(), nullable=True),
        sa.Column('file_a_id', sa.Uuid(), nullable=True),
        sa.Column('file_b_id', sa.Uuid(), nullable=True),
        sa.Column('label', _enum('same', 'version', 'different', name='pairlabel'), nullable=False),
        sa.Column('system', sa.Boolean(), nullable=False),
        sa.Column('system_kind', _enum('same', 'similar', 'name', name='similarkind'), nullable=True),
        sa.Column('system_score', sa.Float(), nullable=True),
        sa.Column('same_course', sa.Boolean(), nullable=False),
        sa.Column('system_pool', sa.Integer(), nullable=False),
        sa.Column('other_pool', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_similar_labels_user_id_users'), ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['file_a_id'], ['files.id'], name=op.f('fk_similar_labels_file_a_id_files'), ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['file_b_id'], ['files.id'], name=op.f('fk_similar_labels_file_b_id_files'), ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_similar_labels')),
        sa.UniqueConstraint('user_id', 'file_a_id', 'file_b_id', name=op.f('uq_similar_labels_user_id_file_a_id_file_b_id')),
    )
    op.create_index(op.f('ix_similar_labels_user_id'), 'similar_labels', ['user_id'])

    op.create_table(
        'ai_item_grades',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('user_id', sa.Uuid(), nullable=True),
        sa.Column('artifact_id', sa.Uuid(), nullable=True),
        sa.Column('tool', sa.String(length=16), nullable=False),
        sa.Column('item_key', sa.String(length=64), nullable=False),
        sa.Column('grade', _enum('correct', 'partial', 'wrong', name='itemgrade'), nullable=False),
        sa.Column('grounded', sa.Boolean(), nullable=True),
        sa.Column('judge_grade', _enum('correct', 'partial', 'wrong', name='itemgrade'), nullable=True),
        sa.Column('judge_model', sa.String(length=128), nullable=True),
        sa.Column('judged_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_ai_item_grades_user_id_users'), ondelete='SET NULL'),
        sa.ForeignKeyConstraint(
            ['artifact_id'], ['artifacts.id'], name=op.f('fk_ai_item_grades_artifact_id_artifacts'), ondelete='SET NULL'
        ),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_ai_item_grades')),
        sa.UniqueConstraint('artifact_id', 'item_key', name=op.f('uq_ai_item_grades_artifact_id_item_key')),
    )
    op.create_index(op.f('ix_ai_item_grades_user_id'), 'ai_item_grades', ['user_id'])


def downgrade() -> None:
    op.drop_index(op.f('ix_ai_item_grades_user_id'), table_name='ai_item_grades')
    op.drop_table('ai_item_grades')
    op.drop_index(op.f('ix_similar_labels_user_id'), table_name='similar_labels')
    op.drop_table('similar_labels')
