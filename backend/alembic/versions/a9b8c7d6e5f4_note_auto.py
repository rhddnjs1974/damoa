"""통합 노트 자동 정리: 학기 노트 하나, 시험 범위, 단원별 근거·단어장·수식, 고친 방법

Revision ID: a9b8c7d6e5f4
Revises: c2d3e4f5a6b7
Create Date: 2026-12-05 23:00:00

12/5 팀 회의와 최재원 선택(docs/meeting-2026-12-05.md 5절).
- course_notes.ranges: 시험 범위(보기 필터) {"midterm": [1, 7], "final": [9, 16]}
- course_notes.busy_until: 한 번에 한 곳만 노트를 쓰게 하는 자리 잡기(탭 여러 개, 자동 갱신과 화면이 겹칠 때)
- course_notes.last_change: 마지막으로 노트가 바뀐 내용(더한 자료와 다시 쓴 단원)
- note_sections.ekeys: 단원이 덮는 근거 문단 열쇠(파일 id:문단 번호). 새 자료가 들어온 단원만 다시 쓸 때 쓴다
- note_sections.terms, formulas: 단원의 단어장과 수식 모음(근거 인용)
- note_blocks.edit_via: 사용자가 고친 방법(hand 직접, chat AI와 대화)
중간·기말 두 노트는 코드가 과목 노트 하나로 합친다(app/domain/services/course_notes.get_or_create).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'a9b8c7d6e5f4'
down_revision: Union[str, Sequence[str], None] = 'c2d3e4f5a6b7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('course_notes') as b:
        b.add_column(sa.Column('ranges', sa.JSON(), nullable=True))
        b.add_column(sa.Column('busy_until', sa.DateTime(timezone=True), nullable=True))
        b.add_column(sa.Column('last_change', sa.JSON(), nullable=True))
    with op.batch_alter_table('note_sections') as b:
        b.add_column(sa.Column('ekeys', sa.JSON(), nullable=True))
        b.add_column(sa.Column('terms', sa.JSON(), nullable=True))
        b.add_column(sa.Column('formulas', sa.JSON(), nullable=True))
    with op.batch_alter_table('note_blocks') as b:
        b.add_column(sa.Column('edit_via', sa.String(length=8), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('note_blocks') as b:
        b.drop_column('edit_via')
    with op.batch_alter_table('note_sections') as b:
        b.drop_column('formulas')
        b.drop_column('terms')
        b.drop_column('ekeys')
    with op.batch_alter_table('course_notes') as b:
        b.drop_column('last_change')
        b.drop_column('busy_until')
        b.drop_column('ranges')
