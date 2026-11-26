"""파일 처리 단계: 필기 인식·녹음 전사본·개념, 출제 암시 카드

Revision ID: e7f8a9b0c1d2
Revises: d5e6f7a8b9c0
Create Date: 2026-11-26 20:00:00

11/25 회의(AI 학습 도구 철회, 올린 파일을 분석해 돌려주기)와 11/26 최재원 선택(브라우저 Whisper, 녹음 원본은 남기지 않음).
- file_texts에 처리 상태·바뀌기 전 본문·교정 기록·AI 빈칸 추측·개념·녹음 길이 칸을 더한다. 기존 행은 모두 비어 있음(처리 대상 아님).
- lecture_highlights: 전사본의 출제 암시 카드. 파일이 지워지면 같이 지운다.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'e7f8a9b0c1d2'
down_revision: Union[str, Sequence[str], None] = 'd5e6f7a8b9c0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_NEW_TEXT_COLUMNS = (
    'media_name', 'media_seconds', 'concepts_method', 'concepts', 'blank_guesses', 'corrections', 'enriched_at',
    'enrich_partial', 'enrich_pages_total', 'enrich_pages_done', 'enrich_error', 'enrich_model', 'enrich_status',
    'enrich_kind', 'original_text',
)


def upgrade() -> None:
    with op.batch_alter_table('file_texts') as batch:
        batch.add_column(sa.Column('original_text', sa.Text(), nullable=True))
        batch.add_column(sa.Column('enrich_kind', sa.String(length=16), nullable=True))
        batch.add_column(sa.Column('enrich_status', sa.String(length=16), nullable=True))
        batch.add_column(sa.Column('enrich_model', sa.String(length=64), nullable=True))
        batch.add_column(sa.Column('enrich_error', sa.String(length=200), nullable=True))
        batch.add_column(sa.Column('enrich_pages_done', sa.Integer(), server_default='0', nullable=False))
        batch.add_column(sa.Column('enrich_pages_total', sa.Integer(), nullable=True))
        batch.add_column(sa.Column('enrich_partial', sa.Text(), nullable=True))
        batch.add_column(sa.Column('enriched_at', sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column('corrections', sa.JSON(), nullable=True))
        batch.add_column(sa.Column('blank_guesses', sa.JSON(), nullable=True))
        batch.add_column(sa.Column('concepts', sa.JSON(), nullable=True))
        batch.add_column(sa.Column('concepts_method', sa.String(length=16), nullable=True))
        batch.add_column(sa.Column('media_seconds', sa.Float(), nullable=True))
        batch.add_column(sa.Column('media_name', sa.String(length=255), nullable=True))
        batch.create_index('ix_file_texts_enrich_status', ['enrich_status'])

    op.create_table(
        'lecture_highlights',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('user_id', sa.Uuid(), nullable=False),
        sa.Column('file_id', sa.Uuid(), nullable=False),
        sa.Column('position', sa.Integer(), nullable=False),
        sa.Column('start_sec', sa.Float(), nullable=True),
        sa.Column('importance', sa.String(length=8), nullable=False),
        sa.Column('quote', sa.Text(), nullable=False),
        sa.Column('corrected', sa.Text(), nullable=True),
        sa.Column('reason', sa.Text(), nullable=False),
        sa.Column('concept', sa.String(length=120), nullable=True),
        sa.Column('cues', sa.JSON(), nullable=False),
        sa.Column('method', sa.String(length=16), nullable=False),
        sa.Column('verdict', sa.String(length=16), nullable=True),
        sa.Column('verdict_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['file_id'], ['files.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_lecture_highlights_user_id', 'lecture_highlights', ['user_id'])
    op.create_index('ix_lecture_highlights_file_position', 'lecture_highlights', ['file_id', 'position'])


def downgrade() -> None:
    op.drop_index('ix_lecture_highlights_file_position', table_name='lecture_highlights')
    op.drop_index('ix_lecture_highlights_user_id', table_name='lecture_highlights')
    op.drop_table('lecture_highlights')
    with op.batch_alter_table('file_texts') as batch:
        batch.drop_index('ix_file_texts_enrich_status')
        for name in _NEW_TEXT_COLUMNS:
            batch.drop_column(name)
