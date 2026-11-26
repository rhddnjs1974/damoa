"""프로젝트를 과목과 동급으로: courses.kind·project_scope, projects.course_id, 기존 프로젝트의 과목 행

Revision ID: e6f7a8b9c0d1
Revises: d5e6f7a8b9c0
Create Date: 2026-11-26 12:00:00

11/26 최재원 결정: 프로젝트(팀플·개인 프로젝트·대외활동·공모전)를 과목 표(courses)에 '직접 만든 과목'으로 합친다.
포트폴리오 내용(템플릿 칸, 역할, 기간, 상태, 링크, 공개)은 projects 표가 그 과목을 가리키는 확장으로 남긴다.

올리기
- courses.kind(LECTURE / PROJECT, 기존 행은 DB 기본값 LECTURE), courses.project_scope(SCHOOL / EXTERNAL, 프로젝트만).
- projects.course_id(→ courses, CASCADE, 유일). 기존 프로젝트마다 과목 행을 하나 만들어 잇는다.
  과목 이름은 프로젝트 제목, 출처는 manual, eClass id·학기 없음. 학교 안·밖은 수업 과목을 연결했거나 팀 프로젝트면
  SCHOOL, 그 밖에는 EXTERNAL(app/domain/models/projects.py default_scope와 같은 규칙).
- 파일 옮기기: files.project_id가 그 프로젝트이거나 project_files로 그 프로젝트의 산출물인 파일 가운데
  **아직 어느 과목에도 없는 파일(course_id 없음)**만 그 프로젝트 과목으로 옮기고 주차를 비운다.
  이미 수업 과목에 있는 파일(eClass 제출 파일, 수업 과목에 올린 자료)은 옮기지 않는다. 옮기면 그 수업 과목 화면과
  과제 아래에서 사라지기 때문이다. 이런 파일은 project_files 연결이 그대로 남아 프로젝트 화면의 산출물 칸에 보인다.
  파일 하나가 여러 프로젝트의 산출물이면 먼저 만든 프로젝트로 옮긴다.
되돌리기
- 프로젝트 과목을 가리키는 행을 먼저 정리한다: 파일·일정·분류 기록·탐색 과제의 과목 칸은 비우고, 프로젝트 과목에 귀속된
  산출물(artifacts)은 그 프로젝트(project_id)에 귀속시킨 뒤 과목 칸을 비운다(산출물은 과목·프로젝트 중 하나가 있어야 함).
  그다음 프로젝트 과목 행을 지우고 칸을 뺀다. 프로젝트 행과 그 글·링크·산출물 연결은 남는다(올리기 전 모양).
  되돌리기는 올리기 뒤에 프로젝트 과목에 넣은 파일의 자리도 비운다(그 과목이 없어지므로 '분류 안 된 파일'이 된다).
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'e6f7a8b9c0d1'
down_revision: Union[str, Sequence[str], None] = 'd5e6f7a8b9c0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_CHECK = "(kind = 'PROJECT' AND project_scope IS NOT NULL) OR (kind <> 'PROJECT' AND project_scope IS NULL)"


def _enum(*values: str, name: str) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, create_constraint=False, length=32)


# 데이터 옮기기용 가벼운 표 정의(모델을 import하지 않는다. 나중에 모델이 바뀌어도 이 마이그레이션은 그대로 돈다)
_courses = sa.table(
    'courses',
    sa.column('id', sa.Uuid()),
    sa.column('user_id', sa.Uuid()),
    sa.column('source', sa.String(32)),
    sa.column('external_id', sa.String(64)),
    sa.column('kind', sa.String(32)),
    sa.column('project_scope', sa.String(32)),
    sa.column('name', sa.String(255)),
    sa.column('created_at', sa.DateTime(timezone=True)),
    sa.column('updated_at', sa.DateTime(timezone=True)),
)
_projects = sa.table(
    'projects',
    sa.column('id', sa.Uuid()),
    sa.column('user_id', sa.Uuid()),
    sa.column('course_id', sa.Uuid()),
    sa.column('kind', sa.String(32)),
    sa.column('title', sa.String(255)),
    sa.column('related_course_id', sa.Uuid()),
    sa.column('created_at', sa.DateTime(timezone=True)),
)
_files = sa.table(
    'files',
    sa.column('id', sa.Uuid()),
    sa.column('user_id', sa.Uuid()),
    sa.column('course_id', sa.Uuid()),
    sa.column('week_no', sa.Integer()),
    sa.column('project_id', sa.Uuid()),
)
_project_files = sa.table(
    'project_files',
    sa.column('project_id', sa.Uuid()),
    sa.column('file_id', sa.Uuid()),
    sa.column('position', sa.Integer()),
)
_artifacts = sa.table(
    'artifacts',
    sa.column('course_id', sa.Uuid()),
    sa.column('project_id', sa.Uuid()),
)


def _scope(kind: str | None, related_course_id: object) -> str:
    return 'SCHOOL' if related_course_id is not None or kind == 'TEAM_PROJECT' else 'EXTERNAL'


def upgrade() -> None:
    with op.batch_alter_table('courses') as batch:
        batch.add_column(sa.Column(
            'kind', _enum('LECTURE', 'PROJECT', name='coursekind'), nullable=False, server_default='LECTURE',
        ))
        batch.add_column(sa.Column('project_scope', _enum('SCHOOL', 'EXTERNAL', name='projectscope'), nullable=True))
        batch.create_check_constraint(op.f('ck_courses_project_scope_only_project'), _CHECK)
    with op.batch_alter_table('projects') as batch:
        batch.add_column(sa.Column('course_id', sa.Uuid(), nullable=True))

    conn = op.get_bind()
    now = datetime.now(UTC)
    rows = conn.execute(
        sa.select(
            _projects.c.id, _projects.c.user_id, _projects.c.kind, _projects.c.title,
            _projects.c.related_course_id, _projects.c.created_at,
        ).order_by(_projects.c.created_at, _projects.c.id)
    ).all()
    moved: set[uuid.UUID] = set()
    for project_id, user_id, kind, title, related, created_at in rows:
        course_id = uuid.uuid4()
        conn.execute(_courses.insert().values(
            id=course_id, user_id=user_id, source='manual', external_id=None, kind='PROJECT',
            project_scope=_scope(kind, related), name=(title or '프로젝트')[:255],
            created_at=created_at or now, updated_at=now,
        ))
        conn.execute(_projects.update().where(_projects.c.id == project_id).values(course_id=course_id))
        # 아직 과목이 없는 파일만 옮긴다(위 설명). 먼저 만든 프로젝트가 먼저 가져간다
        output_ids = sa.select(_project_files.c.file_id).where(_project_files.c.project_id == project_id)
        candidates = conn.execute(
            sa.select(_files.c.id).where(
                _files.c.user_id == user_id,
                _files.c.course_id.is_(None),
                sa.or_(_files.c.project_id == project_id, _files.c.id.in_(output_ids)),
            )
        ).scalars().all()
        ids = [fid for fid in candidates if fid not in moved]
        if ids:
            conn.execute(_files.update().where(_files.c.id.in_(ids)).values(course_id=course_id, week_no=None))
            moved.update(ids)

    with op.batch_alter_table('projects') as batch:
        batch.alter_column('course_id', existing_type=sa.Uuid(), nullable=False)
        batch.create_foreign_key(
            op.f('fk_projects_course_id_courses'), 'courses', ['course_id'], ['id'], ondelete='CASCADE'
        )
        batch.create_unique_constraint(op.f('uq_projects_course_id'), ['course_id'])


def downgrade() -> None:
    conn = op.get_bind()
    project_courses = sa.select(_courses.c.id).where(_courses.c.kind == 'PROJECT')
    # 프로젝트 과목에 귀속된 산출물은 그 프로젝트에 귀속시킨다(과목 칸을 비워도 CHECK course_or_project를 지키게)
    links = conn.execute(sa.select(_projects.c.id, _projects.c.course_id)).all()
    for project_id, course_id in links:
        conn.execute(
            _artifacts.update()
            .where(_artifacts.c.course_id == course_id, _artifacts.c.project_id.is_(None))
            .values(project_id=project_id)
        )
    conn.execute(_artifacts.update().where(_artifacts.c.course_id.in_(project_courses)).values(course_id=None))
    conn.execute(_files.update().where(_files.c.course_id.in_(project_courses)).values(course_id=None, week_no=None))
    for table, column in (
        ('calendar_events', 'course_id'),
        ('classification_events', 'suggested_course_id'),
        ('classification_events', 'final_course_id'),
        ('search_tasks', 'course_id'),
        ('projects', 'related_course_id'),
    ):
        t = sa.table(table, sa.column(column, sa.Uuid()))
        conn.execute(t.update().where(t.c[column].in_(project_courses)).values({column: None}))

    with op.batch_alter_table('projects') as batch:
        batch.drop_constraint(op.f('uq_projects_course_id'), type_='unique')
        batch.drop_constraint(op.f('fk_projects_course_id_courses'), type_='foreignkey')
        batch.drop_column('course_id')
    # 과목에 딸린 표(주차·과제 등)는 프로젝트 과목에 만들지 않지만, 혹시 있으면 함께 지운다(SQLite 마이그레이션은 외래키 검사를 끈다)
    for table in ('course_modules', 'assignments'):
        t = sa.table(table, sa.column('course_id', sa.Uuid()))
        conn.execute(t.delete().where(t.c.course_id.in_(project_courses)))
    relations = sa.table('course_relations', sa.column('from_course_id', sa.Uuid()), sa.column('to_course_id', sa.Uuid()))
    conn.execute(relations.delete().where(
        sa.or_(relations.c.from_course_id.in_(project_courses), relations.c.to_course_id.in_(project_courses))
    ))
    conn.execute(_courses.delete().where(_courses.c.kind == 'PROJECT'))
    with op.batch_alter_table('courses') as batch:
        batch.drop_constraint(op.f('ck_courses_project_scope_only_project'), type_='check')
        batch.drop_column('project_scope')
        batch.drop_column('kind')
