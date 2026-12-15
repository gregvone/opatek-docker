"""Edible collection and independent reference bookmarks; no stock tables."""
from alembic import op
import sqlalchemy as sa
revision = '0003_collection_reference'
down_revision = '0002_setting_revision'
branch_labels = depends_on = None


def upgrade():
    op.create_table('personal_strain',
        sa.Column('record_id', sa.String(36), sa.ForeignKey('record.id', ondelete='RESTRICT'), primary_key=True),
        sa.Column('species_label', sa.String, nullable=False),
        sa.Column('notes', sa.String, nullable=False),
        sa.CheckConstraint('length(trim(species_label)) BETWEEN 1 AND 160', name='ck_strain_species'),
        sa.CheckConstraint('length(notes) <= 10000', name='ck_strain_notes'))
    op.execute("CREATE TRIGGER strain_kind_insert BEFORE INSERT ON personal_strain WHEN (SELECT kind FROM record WHERE id=NEW.record_id) != 'personal_strain' BEGIN SELECT RAISE(ABORT, 'Strain requires personal_strain identity'); END")
    op.execute("CREATE TRIGGER strain_identity_immutable BEFORE UPDATE OF record_id ON personal_strain WHEN NEW.record_id != OLD.record_id BEGIN SELECT RAISE(ABORT, 'Strain identity is permanent'); END")
    op.create_table('strain_history',
        sa.Column('record_id', sa.String(36), sa.ForeignKey('personal_strain.record_id', ondelete='RESTRICT'), primary_key=True),
        sa.Column('revision', sa.Integer, primary_key=True),
        sa.Column('snapshot_json', sa.String, nullable=False),
        sa.Column('recorded_at', sa.String, nullable=False),
        sa.CheckConstraint('revision > 0', name='ck_strain_history_revision'))
    for action in ('UPDATE', 'DELETE'):
        op.execute(f"CREATE TRIGGER strain_history_no_{action.lower()} BEFORE {action} ON strain_history BEGIN SELECT RAISE(ABORT, 'History is retained'); END")
    op.create_table('strain_command',
        sa.Column('request_id', sa.String(36), primary_key=True),
        sa.Column('payload_hash', sa.String(64), nullable=False),
        sa.Column('record_id', sa.String(36), sa.ForeignKey('personal_strain.record_id', ondelete='RESTRICT'), nullable=False))
    op.create_index('ix_strain_command_record', 'strain_command', ['record_id'])
    op.create_table('reference_identity',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('cached_name', sa.String, nullable=False),
        sa.Column('content_kind', sa.String, nullable=False),
        sa.CheckConstraint("content_kind = 'educational'", name='ck_reference_separate'))
    op.create_table('reference_bookmark',
        sa.Column('reference_id', sa.String(36), sa.ForeignKey('reference_identity.id', ondelete='RESTRICT'), primary_key=True),
        sa.Column('favorite', sa.Boolean, nullable=False),
        sa.Column('note', sa.String, nullable=False),
        sa.Column('revision', sa.Integer, nullable=False),
        sa.Column('created_at', sa.String, nullable=False), sa.Column('updated_at', sa.String, nullable=False),
        sa.CheckConstraint('favorite IN (0,1) AND revision > 0 AND length(note) <= 10000', name='ck_bookmark_values'))
    op.create_table('reference_package',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('package_id', sa.String(36), nullable=False),
        sa.Column('manifest_hash', sa.String(64), nullable=False),
        sa.CheckConstraint('id = 1', name='ck_reference_package_singleton'))


def downgrade():
    raise RuntimeError('Downgrade is not supported; use a validated recovery copy.')
