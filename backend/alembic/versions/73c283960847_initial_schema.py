"""initial schema

Revision ID: 73c283960847
Revises:
Create Date: 2026-10-29 19:26:07.226595

공통 데이터 모델 23개 테이블을 처음 만든다(설계 설명: docs/data-model.md).

자동 생성(alembic revision --autogenerate) 후 손으로 고친 점:
- 시각 컬럼: 앱 코드의 UTCDateTime 대신 DB 타입 sa.DateTime(timezone=True)로 적었다.
  마이그레이션이 앱 코드에 의존하지 않게 하기 위해서다(UTC 변환은 앱의 ORM 타입이 맡는다).
- 인덱스: SQLite용 batch_alter_table 블록을 일반 op.create_index / op.drop_index로 바꿨다.
  CREATE INDEX는 SQLite와 PostgreSQL 모두 그대로 지원하므로 batch가 필요 없다.
- Enum은 native_enum=False(VARCHAR(32), CHECK 없음)라 PostgreSQL ENUM 타입을 만들지 않는다.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '73c283960847'
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('users',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('display_name', sa.String(length=100), nullable=False),
    sa.Column('email', sa.String(length=255), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_users')),
    sa.UniqueConstraint('email', name=op.f('uq_users_email'))
    )
    op.create_table('ai_usage_logs',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('user_id', sa.Uuid(), nullable=True),
    sa.Column('feature', sa.String(length=64), nullable=False),
    sa.Column('provider', sa.String(length=32), nullable=False),
    sa.Column('model', sa.String(length=128), nullable=False),
    sa.Column('input_tokens', sa.Integer(), nullable=False),
    sa.Column('output_tokens', sa.Integer(), nullable=False),
    sa.Column('cost_usd', sa.Numeric(precision=12, scale=6), nullable=True),
    sa.Column('latency_ms', sa.Integer(), nullable=True),
    sa.Column('success', sa.Boolean(), nullable=False),
    sa.Column('error', sa.String(length=500), nullable=True),
    sa.Column('request_id', sa.String(length=128), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint('input_tokens >= 0 AND output_tokens >= 0 AND cost_usd >= 0', name=op.f('ck_ai_usage_logs_non_negative')),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_ai_usage_logs_user_id_users'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_ai_usage_logs'))
    )
    op.create_index(op.f('ix_ai_usage_logs_feature'), 'ai_usage_logs', ['feature'], unique=False)
    op.create_index('ix_ai_usage_logs_user_created', 'ai_usage_logs', ['user_id', 'created_at'], unique=False)
    op.create_table('event_logs',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('user_id', sa.Uuid(), nullable=True),
    sa.Column('name', sa.String(length=100), nullable=False),
    sa.Column('props', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_event_logs_user_id_users'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_event_logs'))
    )
    op.create_index('ix_event_logs_name_created', 'event_logs', ['name', 'created_at'], unique=False)
    op.create_index(op.f('ix_event_logs_user_id'), 'event_logs', ['user_id'], unique=False)
    op.create_table('lms_connections',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('user_id', sa.Uuid(), nullable=False),
    sa.Column('provider', sa.Enum('canvas', 'moodle', name='lmsprovider', native_enum=False, length=32), nullable=False),
    sa.Column('base_url', sa.String(length=255), nullable=False),
    sa.Column('external_user_id', sa.String(length=64), nullable=True),
    sa.Column('status', sa.Enum('ACTIVE', 'ERROR', 'DISCONNECTED', name='connectionstatus', native_enum=False, length=32), nullable=False),
    sa.Column('last_synced_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_error', sa.String(length=1000), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_lms_connections_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_lms_connections')),
    sa.UniqueConstraint('user_id', 'provider', 'base_url', name=op.f('uq_lms_connections_user_id_provider_base_url'))
    )
    op.create_table('public_profiles',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('user_id', sa.Uuid(), nullable=False),
    sa.Column('slug', sa.String(length=64), nullable=False),
    sa.Column('is_enabled', sa.Boolean(), nullable=False),
    sa.Column('headline', sa.String(length=255), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_public_profiles_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_public_profiles')),
    sa.UniqueConstraint('slug', name=op.f('uq_public_profiles_slug')),
    sa.UniqueConstraint('user_id', name=op.f('uq_public_profiles_user_id'))
    )
    op.create_table('search_events',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('user_id', sa.Uuid(), nullable=False),
    sa.Column('session_key', sa.String(length=64), nullable=True),
    sa.Column('query', sa.String(length=500), nullable=False),
    sa.Column('filters', sa.JSON(), nullable=False),
    sa.Column('result_count', sa.Integer(), nullable=False),
    sa.Column('clicked_kind', sa.Enum('COURSE', 'ASSIGNMENT', 'SUBMISSION', 'FILE', 'ARTIFACT', 'PROJECT', 'PROFILE_ITEM', 'OTHER', name='searchresultkind', native_enum=False, length=32), nullable=True),
    sa.Column('clicked_id', sa.Uuid(), nullable=True),
    sa.Column('clicked_rank', sa.Integer(), nullable=True),
    sa.Column('target_kind', sa.Enum('COURSE', 'ASSIGNMENT', 'SUBMISSION', 'FILE', 'ARTIFACT', 'PROJECT', 'PROFILE_ITEM', 'OTHER', name='searchresultkind', native_enum=False, length=32), nullable=True),
    sa.Column('target_id', sa.Uuid(), nullable=True),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('ended_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('elapsed_ms', sa.Integer(), nullable=True),
    sa.Column('success', sa.Boolean(), nullable=True),
    sa.Column('experiment_tag', sa.String(length=64), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_search_events_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_search_events'))
    )
    op.create_index(op.f('ix_search_events_experiment_tag'), 'search_events', ['experiment_tag'], unique=False)
    op.create_index(op.f('ix_search_events_session_key'), 'search_events', ['session_key'], unique=False)
    op.create_index('ix_search_events_user_started', 'search_events', ['user_id', 'started_at'], unique=False)
    op.create_table('terms',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('user_id', sa.Uuid(), nullable=False),
    sa.Column('source', sa.Enum('canvas', 'moodle', 'manual', name='source', native_enum=False, length=32), nullable=False),
    sa.Column('external_id', sa.String(length=64), nullable=True),
    sa.Column('name', sa.String(length=100), nullable=False),
    sa.Column('year', sa.Integer(), nullable=True),
    sa.Column('season', sa.Enum('SPRING', 'SUMMER', 'FALL', 'WINTER', 'OTHER', name='season', native_enum=False, length=32), nullable=False),
    sa.Column('start_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('end_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('sort_key', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_terms_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_terms')),
    sa.UniqueConstraint('user_id', 'source', 'external_id', name=op.f('uq_terms_user_id_source_external_id'))
    )
    op.create_index('ix_terms_user_sort', 'terms', ['user_id', 'sort_key'], unique=False)
    op.create_table('courses',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('user_id', sa.Uuid(), nullable=False),
    sa.Column('term_id', sa.Uuid(), nullable=True),
    sa.Column('connection_id', sa.Uuid(), nullable=True),
    sa.Column('source', sa.Enum('canvas', 'moodle', 'manual', name='source', native_enum=False, length=32), nullable=False),
    sa.Column('external_id', sa.String(length=64), nullable=True),
    sa.Column('name', sa.String(length=255), nullable=False),
    sa.Column('course_code', sa.String(length=100), nullable=True),
    sa.Column('section', sa.String(length=20), nullable=True),
    sa.Column('is_credit', sa.Boolean(), nullable=True),
    sa.Column('lms_state', sa.String(length=32), nullable=True),
    sa.Column('start_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('end_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('html_url', sa.String(length=2048), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['connection_id'], ['lms_connections.id'], name=op.f('fk_courses_connection_id_lms_connections'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['term_id'], ['terms.id'], name=op.f('fk_courses_term_id_terms'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_courses_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_courses')),
    sa.UniqueConstraint('user_id', 'source', 'external_id', name=op.f('uq_courses_user_id_source_external_id'))
    )
    op.create_index(op.f('ix_courses_connection_id'), 'courses', ['connection_id'], unique=False)
    op.create_index(op.f('ix_courses_term_id'), 'courses', ['term_id'], unique=False)
    op.create_table('sync_runs',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('user_id', sa.Uuid(), nullable=False),
    sa.Column('connection_id', sa.Uuid(), nullable=True),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('status', sa.Enum('RUNNING', 'SUCCEEDED', 'PARTIAL', 'FAILED', name='syncstatus', native_enum=False, length=32), nullable=False),
    sa.Column('term_count', sa.Integer(), nullable=False),
    sa.Column('course_count', sa.Integer(), nullable=False),
    sa.Column('assignment_count', sa.Integer(), nullable=False),
    sa.Column('submission_count', sa.Integer(), nullable=False),
    sa.Column('module_count', sa.Integer(), nullable=False),
    sa.Column('file_count', sa.Integer(), nullable=False),
    sa.Column('errors', sa.JSON(), nullable=False),
    sa.Column('details', sa.JSON(), nullable=False),
    sa.Column('verified_course_count', sa.Integer(), nullable=True),
    sa.Column('verified_assignment_count', sa.Integer(), nullable=True),
    sa.Column('verified_details', sa.JSON(), nullable=True),
    sa.Column('verified_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('verification_note', sa.String(length=500), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['connection_id'], ['lms_connections.id'], name=op.f('fk_sync_runs_connection_id_lms_connections'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_sync_runs_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_sync_runs'))
    )
    op.create_index('ix_sync_runs_connection_started', 'sync_runs', ['connection_id', 'started_at'], unique=False)
    op.create_index(op.f('ix_sync_runs_user_id'), 'sync_runs', ['user_id'], unique=False)
    op.create_table('assignments',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('course_id', sa.Uuid(), nullable=False),
    sa.Column('source', sa.Enum('canvas', 'moodle', 'manual', name='source', native_enum=False, length=32), nullable=False),
    sa.Column('external_id', sa.String(length=64), nullable=True),
    sa.Column('title', sa.String(length=500), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('due_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('points_possible', sa.Float(), nullable=True),
    sa.Column('submission_types', sa.JSON(), nullable=False),
    sa.Column('html_url', sa.String(length=2048), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['course_id'], ['courses.id'], name=op.f('fk_assignments_course_id_courses'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_assignments')),
    sa.UniqueConstraint('course_id', 'source', 'external_id', name=op.f('uq_assignments_course_id_source_external_id'))
    )
    op.create_index(op.f('ix_assignments_due_at'), 'assignments', ['due_at'], unique=False)
    op.create_table('course_modules',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('course_id', sa.Uuid(), nullable=False),
    sa.Column('source', sa.Enum('canvas', 'moodle', 'manual', name='source', native_enum=False, length=32), nullable=False),
    sa.Column('external_id', sa.String(length=64), nullable=True),
    sa.Column('name', sa.String(length=255), nullable=False),
    sa.Column('position', sa.Integer(), nullable=True),
    sa.Column('week_no', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['course_id'], ['courses.id'], name=op.f('fk_course_modules_course_id_courses'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_course_modules')),
    sa.UniqueConstraint('course_id', 'source', 'external_id', name=op.f('uq_course_modules_course_id_source_external_id'))
    )
    op.create_table('course_relations',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('from_course_id', sa.Uuid(), nullable=False),
    sa.Column('to_course_id', sa.Uuid(), nullable=False),
    sa.Column('relation_type', sa.Enum('PREREQUISITE', 'OVERLAP', 'RELATED', name='relationtype', native_enum=False, length=32), nullable=False),
    sa.Column('source', sa.Enum('manual', 'catalog', 'ai', name='relationsource', native_enum=False, length=32), nullable=False),
    sa.Column('score', sa.Float(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint('from_course_id <> to_course_id', name=op.f('ck_course_relations_not_self')),
    sa.ForeignKeyConstraint(['from_course_id'], ['courses.id'], name=op.f('fk_course_relations_from_course_id_courses'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['to_course_id'], ['courses.id'], name=op.f('fk_course_relations_to_course_id_courses'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_course_relations')),
    sa.UniqueConstraint('from_course_id', 'to_course_id', 'relation_type', name=op.f('uq_course_relations_from_course_id_to_course_id_relation_type'))
    )
    op.create_index(op.f('ix_course_relations_to_course_id'), 'course_relations', ['to_course_id'], unique=False)
    op.create_table('projects',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('user_id', sa.Uuid(), nullable=False),
    sa.Column('kind', sa.Enum('TEAM_PROJECT', 'PERSONAL_PROJECT', 'EXTRACURRICULAR', 'CONTEST', name='projectkind', native_enum=False, length=32), nullable=False),
    sa.Column('title', sa.String(length=255), nullable=False),
    sa.Column('template_key', sa.String(length=64), nullable=False),
    sa.Column('summary', sa.Text(), nullable=True),
    sa.Column('role', sa.String(length=255), nullable=True),
    sa.Column('start_date', sa.Date(), nullable=True),
    sa.Column('end_date', sa.Date(), nullable=True),
    sa.Column('status', sa.Enum('PLANNED', 'IN_PROGRESS', 'COMPLETED', 'ARCHIVED', name='projectstatus', native_enum=False, length=32), nullable=False),
    sa.Column('related_course_id', sa.Uuid(), nullable=True),
    sa.Column('sections', sa.JSON(), nullable=False),
    sa.Column('is_public', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint('start_date IS NULL OR end_date IS NULL OR start_date <= end_date', name=op.f('ck_projects_date_order')),
    sa.ForeignKeyConstraint(['related_course_id'], ['courses.id'], name=op.f('fk_projects_related_course_id_courses'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_projects_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_projects'))
    )
    op.create_index(op.f('ix_projects_related_course_id'), 'projects', ['related_course_id'], unique=False)
    op.create_index(op.f('ix_projects_user_id'), 'projects', ['user_id'], unique=False)
    op.create_table('artifacts',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('user_id', sa.Uuid(), nullable=False),
    sa.Column('kind', sa.Enum('VOCAB', 'FLOWCHART', 'MINDMAP', 'OTHER', name='artifactkind', native_enum=False, length=32), nullable=False),
    sa.Column('title', sa.String(length=255), nullable=False),
    sa.Column('course_id', sa.Uuid(), nullable=True),
    sa.Column('project_id', sa.Uuid(), nullable=True),
    sa.Column('week_no', sa.Integer(), nullable=True),
    sa.Column('content', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint('course_id IS NOT NULL OR project_id IS NOT NULL', name=op.f('ck_artifacts_course_or_project')),
    sa.ForeignKeyConstraint(['course_id'], ['courses.id'], name=op.f('fk_artifacts_course_id_courses'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_artifacts_project_id_projects'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_artifacts_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_artifacts'))
    )
    op.create_index(op.f('ix_artifacts_course_id'), 'artifacts', ['course_id'], unique=False)
    op.create_index(op.f('ix_artifacts_project_id'), 'artifacts', ['project_id'], unique=False)
    op.create_index(op.f('ix_artifacts_user_id'), 'artifacts', ['user_id'], unique=False)
    op.create_table('files',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('user_id', sa.Uuid(), nullable=False),
    sa.Column('origin', sa.Enum('LMS_SUBMISSION', 'USER_UPLOAD', 'PROFILE_EVIDENCE', 'PROJECT', name='fileorigin', native_enum=False, length=32), nullable=False),
    sa.Column('filename', sa.String(length=255), nullable=False),
    sa.Column('content_type', sa.String(length=255), nullable=True),
    sa.Column('size_bytes', sa.BigInteger(), nullable=True),
    sa.Column('storage_key', sa.String(length=512), nullable=True),
    sa.Column('source', sa.Enum('canvas', 'moodle', 'manual', name='source', native_enum=False, length=32), nullable=False),
    sa.Column('external_id', sa.String(length=64), nullable=True),
    sa.Column('sha256', sa.String(length=64), nullable=True),
    sa.Column('course_id', sa.Uuid(), nullable=True),
    sa.Column('term_id', sa.Uuid(), nullable=True),
    sa.Column('week_no', sa.Integer(), nullable=True),
    sa.Column('project_id', sa.Uuid(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['course_id'], ['courses.id'], name=op.f('fk_files_course_id_courses'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_files_project_id_projects'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['term_id'], ['terms.id'], name=op.f('fk_files_term_id_terms'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_files_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_files')),
    sa.UniqueConstraint('user_id', 'source', 'external_id', name=op.f('uq_files_user_id_source_external_id'))
    )
    op.create_index(op.f('ix_files_course_id'), 'files', ['course_id'], unique=False)
    op.create_index(op.f('ix_files_project_id'), 'files', ['project_id'], unique=False)
    op.create_index(op.f('ix_files_term_id'), 'files', ['term_id'], unique=False)
    op.create_index('ix_files_user_sha256', 'files', ['user_id', 'sha256'], unique=False)
    op.create_table('module_items',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('module_id', sa.Uuid(), nullable=False),
    sa.Column('source', sa.Enum('canvas', 'moodle', 'manual', name='source', native_enum=False, length=32), nullable=False),
    sa.Column('external_id', sa.String(length=64), nullable=True),
    sa.Column('title', sa.String(length=500), nullable=False),
    sa.Column('kind', sa.Enum('FILE', 'PAGE', 'ASSIGNMENT', 'QUIZ', 'DISCUSSION', 'EXTERNAL_TOOL', 'EXTERNAL_URL', 'SUBHEADER', 'OTHER', name='moduleitemkind', native_enum=False, length=32), nullable=False),
    sa.Column('position', sa.Integer(), nullable=True),
    sa.Column('week_no', sa.Integer(), nullable=True),
    sa.Column('content_external_id', sa.String(length=64), nullable=True),
    sa.Column('external_url', sa.String(length=2048), nullable=True),
    sa.Column('html_url', sa.String(length=2048), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['module_id'], ['course_modules.id'], name=op.f('fk_module_items_module_id_course_modules'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_module_items')),
    sa.UniqueConstraint('module_id', 'source', 'external_id', name=op.f('uq_module_items_module_id_source_external_id'))
    )
    op.create_table('project_links',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('label', sa.String(length=255), nullable=False),
    sa.Column('url', sa.String(length=2048), nullable=False),
    sa.Column('position', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_project_links_project_id_projects'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_project_links'))
    )
    op.create_index(op.f('ix_project_links_project_id'), 'project_links', ['project_id'], unique=False)
    op.create_table('submissions',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('assignment_id', sa.Uuid(), nullable=False),
    sa.Column('user_id', sa.Uuid(), nullable=False),
    sa.Column('source', sa.Enum('canvas', 'moodle', 'manual', name='source', native_enum=False, length=32), nullable=False),
    sa.Column('external_id', sa.String(length=64), nullable=True),
    sa.Column('state', sa.Enum('UNSUBMITTED', 'SUBMITTED', 'GRADED', 'PENDING_REVIEW', 'OTHER', name='submissionstate', native_enum=False, length=32), nullable=False),
    sa.Column('submitted_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('graded_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('score', sa.Float(), nullable=True),
    sa.Column('grade', sa.String(length=32), nullable=True),
    sa.Column('late', sa.Boolean(), nullable=False),
    sa.Column('missing', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['assignment_id'], ['assignments.id'], name=op.f('fk_submissions_assignment_id_assignments'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_submissions_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_submissions')),
    sa.UniqueConstraint('assignment_id', 'user_id', name=op.f('uq_submissions_assignment_id_user_id')),
    sa.UniqueConstraint('user_id', 'source', 'external_id', name=op.f('uq_submissions_user_id_source_external_id'))
    )
    op.create_table('classification_events',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('user_id', sa.Uuid(), nullable=False),
    sa.Column('file_id', sa.Uuid(), nullable=True),
    sa.Column('suggested_course_id', sa.Uuid(), nullable=True),
    sa.Column('suggested_week', sa.Integer(), nullable=True),
    sa.Column('method', sa.Enum('rule', 'ai', name='classificationmethod', native_enum=False, length=32), nullable=False),
    sa.Column('confidence', sa.Float(), nullable=True),
    sa.Column('final_course_id', sa.Uuid(), nullable=True),
    sa.Column('final_week', sa.Integer(), nullable=True),
    sa.Column('accepted', sa.Boolean(), nullable=True),
    sa.Column('experiment_tag', sa.String(length=64), nullable=True),
    sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint('confidence IS NULL OR (confidence >= 0 AND confidence <= 1)', name=op.f('ck_classification_events_confidence_range')),
    sa.ForeignKeyConstraint(['file_id'], ['files.id'], name=op.f('fk_classification_events_file_id_files'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['final_course_id'], ['courses.id'], name=op.f('fk_classification_events_final_course_id_courses'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['suggested_course_id'], ['courses.id'], name=op.f('fk_classification_events_suggested_course_id_courses'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_classification_events_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_classification_events'))
    )
    op.create_index(op.f('ix_classification_events_experiment_tag'), 'classification_events', ['experiment_tag'], unique=False)
    op.create_index(op.f('ix_classification_events_file_id'), 'classification_events', ['file_id'], unique=False)
    op.create_index(op.f('ix_classification_events_user_id'), 'classification_events', ['user_id'], unique=False)
    op.create_table('profile_items',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('user_id', sa.Uuid(), nullable=False),
    sa.Column('kind', sa.Enum('AWARD', 'CERTIFICATION', 'LANGUAGE_SCORE', name='profileitemkind', native_enum=False, length=32), nullable=False),
    sa.Column('title', sa.String(length=255), nullable=False),
    sa.Column('issuer', sa.String(length=255), nullable=True),
    sa.Column('acquired_on', sa.Date(), nullable=True),
    sa.Column('expires_on', sa.Date(), nullable=True),
    sa.Column('score', sa.String(length=50), nullable=True),
    sa.Column('evidence_file_id', sa.Uuid(), nullable=True),
    sa.Column('notify_days_before', sa.Integer(), nullable=True),
    sa.Column('expiry_notified_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('is_public', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint('acquired_on IS NULL OR expires_on IS NULL OR acquired_on <= expires_on', name=op.f('ck_profile_items_date_order')),
    sa.CheckConstraint('notify_days_before IS NULL OR notify_days_before >= 0', name=op.f('ck_profile_items_notify_days_non_negative')),
    sa.ForeignKeyConstraint(['evidence_file_id'], ['files.id'], name=op.f('fk_profile_items_evidence_file_id_files'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_profile_items_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_profile_items'))
    )
    op.create_index(op.f('ix_profile_items_expires_on'), 'profile_items', ['expires_on'], unique=False)
    op.create_index(op.f('ix_profile_items_user_id'), 'profile_items', ['user_id'], unique=False)
    op.create_table('quiz_attempts',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('artifact_id', sa.Uuid(), nullable=False),
    sa.Column('user_id', sa.Uuid(), nullable=False),
    sa.Column('method', sa.Enum('rule', 'ai', name='quizmethod', native_enum=False, length=32), nullable=False),
    sa.Column('total', sa.Integer(), nullable=False),
    sa.Column('correct', sa.Integer(), nullable=False),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('details', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint('total >= 0 AND correct >= 0 AND correct <= total', name=op.f('ck_quiz_attempts_score_range')),
    sa.ForeignKeyConstraint(['artifact_id'], ['artifacts.id'], name=op.f('fk_quiz_attempts_artifact_id_artifacts'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_quiz_attempts_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_quiz_attempts'))
    )
    op.create_index(op.f('ix_quiz_attempts_artifact_id'), 'quiz_attempts', ['artifact_id'], unique=False)
    op.create_index(op.f('ix_quiz_attempts_user_id'), 'quiz_attempts', ['user_id'], unique=False)
    op.create_table('submission_files',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('submission_id', sa.Uuid(), nullable=False),
    sa.Column('file_id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['file_id'], ['files.id'], name=op.f('fk_submission_files_file_id_files'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['submission_id'], ['submissions.id'], name=op.f('fk_submission_files_submission_id_submissions'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_submission_files')),
    sa.UniqueConstraint('submission_id', 'file_id', name=op.f('uq_submission_files_submission_id_file_id'))
    )
    op.create_index(op.f('ix_submission_files_file_id'), 'submission_files', ['file_id'], unique=False)
    op.create_table('vocab_cards',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('artifact_id', sa.Uuid(), nullable=False),
    sa.Column('term', sa.String(length=500), nullable=False),
    sa.Column('definition', sa.Text(), nullable=False),
    sa.Column('example', sa.Text(), nullable=True),
    sa.Column('position', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['artifact_id'], ['artifacts.id'], name=op.f('fk_vocab_cards_artifact_id_artifacts'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_vocab_cards'))
    )
    op.create_index('ix_vocab_cards_artifact_position', 'vocab_cards', ['artifact_id', 'position'], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('ix_vocab_cards_artifact_position', table_name='vocab_cards')
    op.drop_table('vocab_cards')
    op.drop_index(op.f('ix_submission_files_file_id'), table_name='submission_files')
    op.drop_table('submission_files')
    op.drop_index(op.f('ix_quiz_attempts_user_id'), table_name='quiz_attempts')
    op.drop_index(op.f('ix_quiz_attempts_artifact_id'), table_name='quiz_attempts')
    op.drop_table('quiz_attempts')
    op.drop_index(op.f('ix_profile_items_user_id'), table_name='profile_items')
    op.drop_index(op.f('ix_profile_items_expires_on'), table_name='profile_items')
    op.drop_table('profile_items')
    op.drop_index(op.f('ix_classification_events_user_id'), table_name='classification_events')
    op.drop_index(op.f('ix_classification_events_file_id'), table_name='classification_events')
    op.drop_index(op.f('ix_classification_events_experiment_tag'), table_name='classification_events')
    op.drop_table('classification_events')
    op.drop_table('submissions')
    op.drop_index(op.f('ix_project_links_project_id'), table_name='project_links')
    op.drop_table('project_links')
    op.drop_table('module_items')
    op.drop_index('ix_files_user_sha256', table_name='files')
    op.drop_index(op.f('ix_files_term_id'), table_name='files')
    op.drop_index(op.f('ix_files_project_id'), table_name='files')
    op.drop_index(op.f('ix_files_course_id'), table_name='files')
    op.drop_table('files')
    op.drop_index(op.f('ix_artifacts_user_id'), table_name='artifacts')
    op.drop_index(op.f('ix_artifacts_project_id'), table_name='artifacts')
    op.drop_index(op.f('ix_artifacts_course_id'), table_name='artifacts')
    op.drop_table('artifacts')
    op.drop_index(op.f('ix_projects_user_id'), table_name='projects')
    op.drop_index(op.f('ix_projects_related_course_id'), table_name='projects')
    op.drop_table('projects')
    op.drop_index(op.f('ix_course_relations_to_course_id'), table_name='course_relations')
    op.drop_table('course_relations')
    op.drop_table('course_modules')
    op.drop_index(op.f('ix_assignments_due_at'), table_name='assignments')
    op.drop_table('assignments')
    op.drop_index(op.f('ix_sync_runs_user_id'), table_name='sync_runs')
    op.drop_index('ix_sync_runs_connection_started', table_name='sync_runs')
    op.drop_table('sync_runs')
    op.drop_index(op.f('ix_courses_term_id'), table_name='courses')
    op.drop_index(op.f('ix_courses_connection_id'), table_name='courses')
    op.drop_table('courses')
    op.drop_index('ix_terms_user_sort', table_name='terms')
    op.drop_table('terms')
    op.drop_index('ix_search_events_user_started', table_name='search_events')
    op.drop_index(op.f('ix_search_events_session_key'), table_name='search_events')
    op.drop_index(op.f('ix_search_events_experiment_tag'), table_name='search_events')
    op.drop_table('search_events')
    op.drop_table('public_profiles')
    op.drop_table('lms_connections')
    op.drop_index(op.f('ix_event_logs_user_id'), table_name='event_logs')
    op.drop_index('ix_event_logs_name_created', table_name='event_logs')
    op.drop_table('event_logs')
    op.drop_index('ix_ai_usage_logs_user_created', table_name='ai_usage_logs')
    op.drop_index(op.f('ix_ai_usage_logs_feature'), table_name='ai_usage_logs')
    op.drop_table('ai_usage_logs')
    op.drop_table('users')
