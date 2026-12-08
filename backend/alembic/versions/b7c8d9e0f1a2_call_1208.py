"""12/8 통화 결정: 요약에 넣을 자료 고르기, 과제 포함, 영상 출석 상태, 모음을 프로젝트로 합치기

Revision ID: b7c8d9e0f1a2
Revises: e8c1a2b3d4f7
Create Date: 2026-12-08 18:00:00

docs/meeting-2026-12-08.md, 최재원 선택(12/8): '파일마다 칸 하나', '모음을 프로젝트로 옮김', '한 줄과 날짜 두 칸'.
- files.note_include: 노트(요약)에 넣을지. 비어 있으면 기본값(과제물은 빼고 나머지는 넣음)
- courses.note_assignments: 과목마다 '과제 포함'(기본 꺼짐)
- module_items.attendance: eClass(LearningX) 강의 항목의 출석 상태와 기간(동기화 때 저장)
- projects.in_portfolio(포트폴리오에 보일지), next_todo·next_due(다음 할 일 한 줄과 날짜)
- 모음(courses.kind=COLLECTION)마다 projects 행을 만들고 과목 종류를 PROJECT로 바꾼다. 모음에도 넣은 파일(collection_files)은
  프로젝트 연결(project_files)로 옮긴다. 옮긴 프로젝트는 포트폴리오에 넣지 않는다(in_portfolio=false)
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'b7c8d9e0f1a2'
down_revision: Union[str, Sequence[str], None] = 'e8c1a2b3d4f7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# 모음 종류 → 프로젝트 종류(대외활동은 원래 있던 프로젝트 종류로)
KIND_OF_TYPE = {
    'STUDY': 'STUDY', 'EXAM': 'EXAM', 'CLUB': 'CLUB', 'ACTIVITY': 'EXTRACURRICULAR', 'CAREER': 'CAREER', 'OTHER': 'OTHER',
}
TEMPLATE_OF_KIND = {
    'STUDY': 'study_v1', 'EXAM': 'exam_v1', 'CLUB': 'club_v1', 'EXTRACURRICULAR': 'extracurricular_v1',
    'CAREER': 'career_v1', 'OTHER': 'other_v1',
}

_courses = sa.table(
    'courses', sa.column('id', sa.Uuid()), sa.column('user_id', sa.Uuid()), sa.column('kind', sa.String()),
    sa.column('collection_type', sa.String()), sa.column('project_scope', sa.String()), sa.column('name', sa.String()),
    sa.column('created_at', sa.DateTime(timezone=True)),
)
_projects = sa.table(
    'projects', sa.column('id', sa.Uuid()), sa.column('user_id', sa.Uuid()), sa.column('course_id', sa.Uuid()),
    sa.column('kind', sa.String()), sa.column('title', sa.String()), sa.column('template_key', sa.String()),
    sa.column('status', sa.String()), sa.column('sections', sa.JSON()), sa.column('is_public', sa.Boolean()),
    sa.column('in_portfolio', sa.Boolean()), sa.column('created_at', sa.DateTime(timezone=True)),
    sa.column('updated_at', sa.DateTime(timezone=True)),
)
_collection_files = sa.table(
    'collection_files', sa.column('id', sa.Uuid()), sa.column('collection_id', sa.Uuid()), sa.column('file_id', sa.Uuid()),
    sa.column('created_at', sa.DateTime(timezone=True)),
)
_project_files = sa.table(
    'project_files', sa.column('id', sa.Uuid()), sa.column('project_id', sa.Uuid()), sa.column('file_id', sa.Uuid()),
    sa.column('position', sa.Integer()), sa.column('created_at', sa.DateTime(timezone=True)),
)


def upgrade() -> None:
    with op.batch_alter_table('files') as batch:
        batch.add_column(sa.Column('note_include', sa.Boolean(), nullable=True))
    with op.batch_alter_table('courses') as batch:
        batch.add_column(sa.Column('note_assignments', sa.Boolean(), nullable=False, server_default=sa.false()))
    with op.batch_alter_table('module_items') as batch:
        batch.add_column(sa.Column('attendance', sa.JSON(), nullable=True))
    with op.batch_alter_table('projects') as batch:
        batch.add_column(sa.Column('in_portfolio', sa.Boolean(), nullable=False, server_default=sa.true()))
        batch.add_column(sa.Column('next_todo', sa.String(length=200), nullable=True))
        batch.add_column(sa.Column('next_due', sa.Date(), nullable=True))

    bind = op.get_bind()
    now = datetime.now(UTC)
    rows = bind.execute(
        sa.select(_courses.c.id, _courses.c.user_id, _courses.c.collection_type, _courses.c.name, _courses.c.created_at)
        .where(_courses.c.kind == 'COLLECTION')
    ).all()
    for course_id, user_id, ctype, name, created_at in rows:
        kind = KIND_OF_TYPE.get(str(ctype or 'OTHER'), 'OTHER')
        project_id = uuid.uuid4()
        bind.execute(_projects.insert().values(
            id=project_id, user_id=user_id, course_id=course_id, kind=kind, title=name, template_key=TEMPLATE_OF_KIND[kind],
            status='IN_PROGRESS', sections=[], is_public=False, in_portfolio=False, created_at=created_at or now, updated_at=now,
        ))
        bind.execute(_courses.update().where(_courses.c.id == course_id).values(
            kind='PROJECT', project_scope='EXTERNAL', collection_type=None))
        links = bind.execute(
            sa.select(_collection_files.c.file_id).where(_collection_files.c.collection_id == course_id)
            .order_by(_collection_files.c.created_at)
        ).scalars().all()
        for position, file_id in enumerate(dict.fromkeys(links)):
            bind.execute(_project_files.insert().values(
                id=uuid.uuid4(), project_id=project_id, file_id=file_id, position=position, created_at=now))
        bind.execute(_collection_files.delete().where(_collection_files.c.collection_id == course_id))


def downgrade() -> None:
    # 모음에서 옮긴 프로젝트(포트폴리오에 넣지 않은 것 중 모음 종류였던 것)를 되돌리지는 않는다: 프로젝트로 쓰기 시작했을 수 있다
    with op.batch_alter_table('projects') as batch:
        batch.drop_column('next_due')
        batch.drop_column('next_todo')
        batch.drop_column('in_portfolio')
    with op.batch_alter_table('module_items') as batch:
        batch.drop_column('attendance')
    with op.batch_alter_table('courses') as batch:
        batch.drop_column('note_assignments')
    with op.batch_alter_table('files') as batch:
        batch.drop_column('note_include')
