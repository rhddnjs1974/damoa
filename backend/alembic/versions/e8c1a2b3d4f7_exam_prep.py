"""시험 대비 화면: 과목마다 시험 목록(course_exams)과 사용자가 더한 칸(course_cards)

Revision ID: e8c1a2b3d4f7
Revises: a9b8c7d6e5f4
Create Date: 2026-12-07 18:00:00

12/4 김민성 시안(과목 화면 '시험 대비 요약 노트'), 12/7 최재원 '이대로 만들어'(docs/course-exam-prep.md).
- course_exams: 이름, 종류(midterm | final | other), 시험 범위 주차, 날짜. course_notes.ranges(중간·기말)는 코드가 처음 열 때 옮긴다
- course_cards: 오른쪽 열 칸(종류, 제목, 글, 앞·뒤 항목, 가져온 곳)
files.material_kind에 'SUMMARY'(내 요약) 값이 하나 늘지만 VARCHAR라 바꿀 것이 없다.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'e8c1a2b3d4f7'
down_revision: Union[str, Sequence[str], None] = 'a9b8c7d6e5f4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'course_exams',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('user_id', sa.Uuid(), nullable=False),
        sa.Column('course_id', sa.Uuid(), nullable=False),
        sa.Column('kind', sa.String(length=16), nullable=False),
        sa.Column('name', sa.String(length=40), nullable=False),
        sa.Column('week_from', sa.Integer(), nullable=False),
        sa.Column('week_to', sa.Integer(), nullable=False),
        sa.Column('exam_date', sa.Date(), nullable=True),
        sa.Column('position', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['course_id'], ['courses.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_course_exams_user_id', 'course_exams', ['user_id'])
    op.create_index('ix_course_exams_course_id', 'course_exams', ['course_id'])
    op.create_table(
        'course_cards',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('user_id', sa.Uuid(), nullable=False),
        sa.Column('course_id', sa.Uuid(), nullable=False),
        sa.Column('kind', sa.String(length=16), nullable=False),
        sa.Column('title', sa.String(length=80), nullable=False),
        sa.Column('body', sa.Text(), nullable=False),
        sa.Column('items', sa.JSON(), nullable=False),
        sa.Column('source', sa.String(length=16), nullable=False),
        sa.Column('position', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['course_id'], ['courses.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_course_cards_user_id', 'course_cards', ['user_id'])
    op.create_index('ix_course_cards_course_id', 'course_cards', ['course_id'])


def downgrade() -> None:
    op.drop_index('ix_course_cards_course_id', table_name='course_cards')
    op.drop_index('ix_course_cards_user_id', table_name='course_cards')
    op.drop_table('course_cards')
    op.drop_index('ix_course_exams_course_id', table_name='course_exams')
    op.drop_index('ix_course_exams_user_id', table_name='course_exams')
    op.drop_table('course_exams')
