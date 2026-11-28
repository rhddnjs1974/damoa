"""모음: courses.collection_type

Revision ID: a9b0c1d2e3f4
Revises: f8a9b0c1d2e3
Create Date: 2026-11-29 01:30:00

11/28 팀 회의 '과목·프로젝트 말고도 여러 가지를 담기', 최재원 선택 '종류 몇 개 + 자유 모음 둘 다'.
과목 종류(courses.kind)에 COLLECTION(모음)을 더한다. kind는 VARCHAR(32)이고 CHECK가 없어 값만 더하면 되므로
여기서는 모음의 종류 칸(collection_type, 모음만, 나머지는 NULL) 하나만 더한다. 기존 행은 건드리지 않는다.

되돌리기: 모음 과목을 가리키는 행을 먼저 정리한다(파일·일정·분류 기록·탐색 과제·프로젝트 연결 과목 칸은 비우고,
모음에 귀속된 산출물은 지운다. 산출물은 과목·프로젝트 중 하나가 있어야 하고 모음에는 프로젝트가 없다). 그다음 모음 과목 행을 지우고 칸을 뺀다.
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'a9b0c1d2e3f4'
down_revision: Union[str, Sequence[str], None] = 'f8a9b0c1d2e3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('courses') as batch:
        batch.add_column(sa.Column(
            'collection_type',
            sa.Enum('STUDY', 'EXAM', 'CLUB', 'ACTIVITY', 'CAREER', 'OTHER', name='collectiontype',
                    native_enum=False, create_constraint=False, length=32),
            nullable=True,
        ))


def downgrade() -> None:
    conn = op.get_bind()
    courses = sa.table('courses', sa.column('id', sa.Uuid()), sa.column('kind', sa.String(32)))
    collections = sa.select(courses.c.id).where(courses.c.kind == 'COLLECTION')
    artifacts = sa.table('artifacts', sa.column('course_id', sa.Uuid()))
    conn.execute(artifacts.delete().where(artifacts.c.course_id.in_(collections)))
    files = sa.table('files', sa.column('course_id', sa.Uuid()), sa.column('week_no', sa.Integer()))
    conn.execute(files.update().where(files.c.course_id.in_(collections)).values(course_id=None, week_no=None))
    for table, column in (
        ('calendar_events', 'course_id'),
        ('classification_events', 'suggested_course_id'),
        ('classification_events', 'final_course_id'),
        ('search_tasks', 'course_id'),
        ('projects', 'related_course_id'),
    ):
        t = sa.table(table, sa.column(column, sa.Uuid()))
        conn.execute(t.update().where(t.c[column].in_(collections)).values({column: None}))
    relations = sa.table('course_relations', sa.column('from_course_id', sa.Uuid()), sa.column('to_course_id', sa.Uuid()))
    conn.execute(relations.delete().where(
        sa.or_(relations.c.from_course_id.in_(collections), relations.c.to_course_id.in_(collections))
    ))
    conn.execute(courses.delete().where(courses.c.kind == 'COLLECTION'))
    with op.batch_alter_table('courses') as batch:
        batch.drop_column('collection_type')
