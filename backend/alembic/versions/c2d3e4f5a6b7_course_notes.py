"""과목 통합 노트: course_notes, note_sections, note_blocks

Revision ID: c2d3e4f5a6b7
Revises: b1c2d3e4f5a6
Create Date: 2026-12-04 23:30:00

12/4 김범수 교수님 면담과 최재원 선택(docs/meeting-2026-12-04.md 8절). 과목 첫 화면의 시험 범위별 통합 노트.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'c2d3e4f5a6b7'
down_revision: Union[str, Sequence[str], None] = 'b1c2d3e4f5a6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'course_notes',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('user_id', sa.Uuid(), nullable=False),
        sa.Column('course_id', sa.Uuid(), nullable=False),
        sa.Column('scope', sa.String(length=16), nullable=False),
        sa.Column('week_from', sa.Integer(), nullable=True),
        sa.Column('week_to', sa.Integer(), nullable=True),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('error', sa.String(length=200), nullable=True),
        sa.Column('written_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('model', sa.String(length=64), nullable=True),
        sa.Column('source_files', sa.JSON(), nullable=True),
        sa.Column('plan', sa.JSON(), nullable=True),
        sa.Column('steps_done', sa.Integer(), server_default='0', nullable=False),
        sa.Column('steps_total', sa.Integer(), server_default='0', nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['course_id'], ['courses.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('user_id', 'course_id', 'scope', name='uq_course_notes_scope'),
    )
    op.create_index('ix_course_notes_user_id', 'course_notes', ['user_id'])
    op.create_index('ix_course_notes_course_id', 'course_notes', ['course_id'])
    op.create_table(
        'note_sections',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('note_id', sa.Uuid(), nullable=False),
        sa.Column('position', sa.Integer(), nullable=False),
        sa.Column('title', sa.String(length=120), nullable=False),
        sa.Column('week_from', sa.Integer(), nullable=True),
        sa.Column('week_to', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['note_id'], ['course_notes.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_note_sections_note_id', 'note_sections', ['note_id'])
    op.create_table(
        'note_blocks',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('section_id', sa.Uuid(), nullable=False),
        sa.Column('position', sa.Integer(), nullable=False),
        sa.Column('text', sa.Text(), nullable=False),
        sa.Column('origin', sa.String(length=16), nullable=False),
        sa.Column('edited', sa.Boolean(), nullable=False),
        sa.Column('sources', sa.JSON(), nullable=False),
        sa.Column('badges', sa.JSON(), nullable=False),
        sa.Column('refs', sa.JSON(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['section_id'], ['note_sections.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_note_blocks_section_id', 'note_blocks', ['section_id'])


def downgrade() -> None:
    op.drop_index('ix_note_blocks_section_id', table_name='note_blocks')
    op.drop_table('note_blocks')
    op.drop_index('ix_note_sections_note_id', table_name='note_sections')
    op.drop_table('note_sections')
    op.drop_index('ix_course_notes_course_id', table_name='course_notes')
    op.drop_index('ix_course_notes_user_id', table_name='course_notes')
    op.drop_table('course_notes')
