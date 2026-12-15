"""Initial empty personal database and permanent identity infrastructure."""
from datetime import datetime, timezone
import uuid
from alembic import op
import sqlalchemy as sa

revision = '0001_foundation'
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('app_metadata',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('installation_id', sa.String(36), nullable=False, unique=True),
        sa.Column('created_at', sa.String, nullable=False),
        sa.CheckConstraint('id = 1', name='ck_metadata_singleton'))
    op.create_table('record_kind',
        sa.Column('name', sa.String, primary_key=True),
        sa.Column('prefix', sa.String, nullable=False, unique=True))
    kinds = sa.table('record_kind', sa.column('name'), sa.column('prefix'))
    op.bulk_insert(kinds, [{'name': k, 'prefix': p} for k,p in
        [('personal_strain','ST'),('culture','CU'),('grow_batch','GB'),('container','FC')]])
    op.create_table('code_counter',
        sa.Column('kind', sa.String, sa.ForeignKey('record_kind.name', ondelete='RESTRICT'), primary_key=True),
        sa.Column('next_value', sa.Integer, nullable=False),
        sa.CheckConstraint('next_value > 0', name='ck_counter_positive'))
    op.bulk_insert(sa.table('code_counter', sa.column('kind'), sa.column('next_value')),
        [{'kind': k, 'next_value': 1} for k in ['personal_strain','culture','grow_batch','container']])
    op.create_table('record',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('code', sa.String, nullable=False, unique=True),
        sa.Column('kind', sa.String, sa.ForeignKey('record_kind.name', ondelete='RESTRICT'), nullable=False),
        sa.Column('title', sa.String, nullable=False),
        sa.Column('revision', sa.Integer, nullable=False, server_default='1'),
        sa.Column('created_at', sa.String, nullable=False),
        sa.Column('updated_at', sa.String, nullable=False),
        sa.Column('archived_at', sa.String), sa.Column('archive_reason', sa.String),
        sa.CheckConstraint('length(id) = 36', name='ck_record_uuid_length'),
        sa.CheckConstraint('revision > 0', name='ck_record_revision'))
    op.create_index('ix_record_archive_updated', 'record', ['archived_at','updated_at'])
    op.create_table('setting',
        sa.Column('namespace', sa.String, primary_key=True),
        sa.Column('key', sa.String, primary_key=True),
        sa.Column('value_json', sa.String, nullable=False),
        sa.Column('format_version', sa.Integer, nullable=False, server_default='1'),
        sa.CheckConstraint('json_valid(value_json)', name='ck_setting_json'),
        sa.CheckConstraint('format_version = 1', name='ck_setting_format'))
    op.bulk_insert(sa.table('app_metadata', sa.column('id'), sa.column('installation_id'), sa.column('created_at')),
        [{'id': 1, 'installation_id': str(uuid.uuid4()), 'created_at': datetime.now(timezone.utc).isoformat()}])


def downgrade():
    raise RuntimeError('Downgrade is not supported; use a validated recovery copy.')
