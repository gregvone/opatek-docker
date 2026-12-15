"""Individual edible cultures and retry-safe registration groups."""
from alembic import op
import sqlalchemy as sa

revision = '0004_culture_registration'
down_revision = '0003_collection_reference'
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        'culture_registration',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('payload_hash', sa.String(64), nullable=False),
        sa.Column('recorded_at', sa.String, nullable=False),
    )
    op.create_table(
        'culture',
        sa.Column('record_id', sa.String(36), sa.ForeignKey('record.id', ondelete='RESTRICT'), primary_key=True),
        sa.Column('strain_id', sa.String(36), sa.ForeignKey('personal_strain.record_id', ondelete='RESTRICT'), nullable=False),
        sa.Column('registration_id', sa.String(36), sa.ForeignKey('culture_registration.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('culture_type', sa.String, nullable=False),
        sa.Column('form', sa.String, nullable=False),
        sa.Column('acquired_on', sa.String(10), nullable=False),
        sa.Column('origin', sa.String, nullable=False),
        sa.Column('supplier', sa.String, nullable=False),
        sa.Column('location', sa.String, nullable=False),
        sa.Column('notes', sa.String, nullable=False),
        sa.Column('lifecycle', sa.String, nullable=False, server_default='registered'),
        sa.CheckConstraint("culture_type IN ('agar', 'liquid', 'spores', 'spawn')", name='ck_culture_type'),
        sa.CheckConstraint(
            "lifecycle IN ('registered', 'stored', 'consumed', 'discarded')"
            " OR (culture_type = 'spores' AND lifecycle = 'available')"
            " OR (culture_type != 'spores' AND lifecycle IN ('growing', 'ready', 'completed'))",
            name='ck_culture_lifecycle',
        ),
    )
    op.create_index('ix_culture_strain', 'culture', ['strain_id'])
    op.create_index('ix_culture_registration', 'culture', ['registration_id'])
    op.execute("""
        CREATE TRIGGER culture_kind_insert BEFORE INSERT ON culture
        WHEN (SELECT kind FROM record WHERE id=NEW.record_id) != 'culture'
        BEGIN SELECT RAISE(ABORT, 'Culture requires culture identity'); END
    """)
    op.execute("""
        CREATE TRIGGER culture_identity_immutable BEFORE UPDATE OF record_id ON culture
        WHEN NEW.record_id != OLD.record_id
        BEGIN SELECT RAISE(ABORT, 'Culture identity is permanent'); END
    """)


    op.create_table(
        'culture_event',
        sa.Column('culture_id', sa.String(36), sa.ForeignKey('culture.record_id', ondelete='RESTRICT'), primary_key=True),
        sa.Column('revision', sa.Integer, primary_key=True),
        sa.Column('action', sa.String, nullable=False),
        sa.Column('previous_value', sa.String),
        sa.Column('new_value', sa.String),
        sa.Column('reason', sa.String, nullable=False),
        sa.Column('recorded_at', sa.String, nullable=False),
        sa.CheckConstraint("action IN ('lifecycle', 'archive', 'restore')", name='ck_culture_event_action'),
    )
    op.create_table(
        'culture_observation',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('culture_id', sa.String(36), sa.ForeignKey('culture.record_id', ondelete='RESTRICT'), nullable=False),
        sa.Column('observed_on', sa.String(10), nullable=False),
        sa.Column('recorded_at', sa.String, nullable=False),
        sa.Column('note', sa.String, nullable=False),
        sa.Column('observed_percent', sa.Integer),
        sa.Column('measurements_json', sa.String, nullable=False),
        sa.CheckConstraint('observed_percent BETWEEN 0 AND 100', name='ck_observed_percent'),
        sa.CheckConstraint('json_valid(measurements_json)', name='ck_observation_measurements'),
        sa.UniqueConstraint('culture_id', 'id', name='uq_observation_culture_id'),
    )
    op.create_index('ix_observation_culture_date', 'culture_observation', ['culture_id', 'observed_on', 'recorded_at'])
    op.create_table(
        'culture_photo',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('culture_id', sa.String(36), sa.ForeignKey('culture.record_id', ondelete='RESTRICT'), nullable=False),
        sa.Column('observation_id', sa.String(36)),
        sa.Column('mime', sa.String, nullable=False),
        sa.Column('sha256', sa.String(64), nullable=False),
        sa.Column('size_bytes', sa.Integer, nullable=False),
        sa.Column('width', sa.Integer, nullable=False),
        sa.Column('height', sa.Integer, nullable=False),
        sa.Column('imported_at', sa.String, nullable=False),
        sa.Column('is_cover', sa.Boolean, nullable=False, server_default=sa.false()),
        sa.ForeignKeyConstraint(
            ['culture_id', 'observation_id'], ['culture_observation.culture_id', 'culture_observation.id'],
            ondelete='RESTRICT',
        ),
        sa.CheckConstraint("mime IN ('image/jpeg', 'image/png', 'image/webp')", name='ck_culture_photo_mime'),
        sa.CheckConstraint('width > 0 AND height > 0 AND size_bytes > 0 AND is_cover IN (0,1)', name='ck_culture_photo_values'),
    )
    op.create_index('ix_photo_culture_date', 'culture_photo', ['culture_id', 'imported_at'])
    op.create_index('ix_photo_culture_cover', 'culture_photo', ['culture_id'], unique=True,
                    sqlite_where=sa.text('is_cover=1'))


def downgrade():
    raise RuntimeError('Downgrade is not supported; use a validated recovery copy.')
