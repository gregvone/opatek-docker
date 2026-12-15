"""Individual grow containers, measured harvests and shared lab attachments."""
from alembic import op
import sqlalchemy as sa

revision = '0008_grows'
down_revision = '0007_inventory'
branch_labels = depends_on = None


def record_fk(name, target='record.id', **kwargs):
    return sa.Column(name, sa.String(36), sa.ForeignKey(target, ondelete='RESTRICT'), **kwargs)


def upgrade():
    op.create_table(
        'grow_batch',
        record_fk('record_id', primary_key=True),
        sa.Column('request_id', sa.String(36), nullable=False, unique=True),
        sa.Column('opened_on', sa.String(10), nullable=False),
        sa.Column('notes', sa.String, nullable=False),
        sa.Column('closed_at', sa.String),
    )
    op.create_table(
        'container_registration',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('payload_hash', sa.String(64), nullable=False),
    )
    op.create_table(
        'container',
        record_fk('record_id', primary_key=True),
        record_fk('batch_id', 'grow_batch.record_id', nullable=False),
        record_fk('strain_id', 'personal_strain.record_id', nullable=False),
        record_fk('registration_id', 'container_registration.id', nullable=False),
        sa.Column('location', sa.String, nullable=False),
        sa.Column('lifecycle', sa.String, nullable=False, server_default='registered'),
        sa.CheckConstraint("lifecycle IN ('registered','growing','fruiting','completed','discarded')"),
    )
    op.create_index('ix_container_batch', 'container', ['batch_id'])
    op.create_index('ix_container_registration', 'container', ['registration_id'])
    for kind in ('grow_batch', 'container'):
        op.execute(f"""
            CREATE TRIGGER {kind}_identity_insert BEFORE INSERT ON {kind}
            WHEN (SELECT kind FROM record WHERE id=NEW.record_id) != '{kind}'
            BEGIN SELECT RAISE(ABORT, 'Wrong grow record kind'); END
        """)
        op.execute(f"""
            CREATE TRIGGER {kind}_identity_update BEFORE UPDATE OF record_id ON {kind}
            WHEN NEW.record_id != OLD.record_id
            BEGIN SELECT RAISE(ABORT, 'Grow identity is permanent'); END
        """)
    op.create_table(
        'container_lineage',
        sa.Column('id', sa.String(36), primary_key=True),
        record_fk('source_id', 'culture.record_id', nullable=False),
        record_fk('child_id', 'container.record_id', nullable=False),
        sa.Column('certainty', sa.String, nullable=False),
        sa.Column('evidence', sa.String, nullable=False),
        sa.Column('recorded_at', sa.String, nullable=False),
        sa.UniqueConstraint('source_id', 'child_id'),
        sa.CheckConstraint("certainty IN ('confirmed','possible') AND length(evidence) <= 2000"),
    )
    op.create_index('ix_container_lineage_child', 'container_lineage', ['child_id'])
    op.execute("""
        CREATE VIEW material_lineage AS
        SELECT id, source_id, child_id, certainty, evidence, recorded_at FROM culture_lineage
        UNION ALL
        SELECT id, source_id, child_id, certainty, evidence, recorded_at FROM container_lineage
    """)
    op.create_table(
        'container_event',
        record_fk('container_id', 'container.record_id', primary_key=True),
        sa.Column('revision', sa.Integer, primary_key=True),
        sa.Column('action', sa.String, nullable=False),
        sa.Column('previous_value', sa.String),
        sa.Column('new_value', sa.String),
        sa.Column('reason', sa.String, nullable=False),
        sa.Column('recorded_at', sa.String, nullable=False),
        sa.CheckConstraint("action IN ('lifecycle','archive','restore')"),
    )
    op.create_table(
        'flush',
        sa.Column('id', sa.String(36), primary_key=True),
        record_fk('container_id', 'container.record_id', nullable=False),
        sa.Column('sequence', sa.Integer, nullable=False),
        sa.Column('started_on', sa.String(10), nullable=False),
        sa.Column('note', sa.String, nullable=False),
        sa.UniqueConstraint('container_id', 'sequence'),
        sa.CheckConstraint('sequence > 0'),
    )
    op.create_table(
        'harvest',
        sa.Column('id', sa.String(36), primary_key=True),
        record_fk('flush_id', 'flush.id', nullable=False),
        sa.Column('occurred_on', sa.String(10), nullable=False),
        sa.Column('fresh_mg', sa.Integer),
        sa.Column('dry_mg', sa.Integer),
        record_fk('correction_of', 'harvest.id', unique=True),
        sa.Column('note', sa.String, nullable=False),
        sa.Column('recorded_at', sa.String, nullable=False),
        sa.CheckConstraint('fresh_mg IS NOT NULL OR dry_mg IS NOT NULL'),
        sa.CheckConstraint("fresh_mg IS NULL OR (typeof(fresh_mg)='integer' AND fresh_mg BETWEEN 0 AND 999999999999)"),
        sa.CheckConstraint("dry_mg IS NULL OR (typeof(dry_mg)='integer' AND dry_mg BETWEEN 0 AND 999999999999)"),
    )
    op.create_index('ix_harvest_flush', 'harvest', ['flush_id'])
    op.execute("""
        CREATE TRIGGER harvest_same_flush BEFORE INSERT ON harvest
        WHEN NEW.correction_of IS NOT NULL
          AND (NEW.correction_of=NEW.id
               OR (SELECT flush_id FROM harvest WHERE id=NEW.correction_of) != NEW.flush_id)
        BEGIN SELECT RAISE(ABORT, 'Harvest correction requires an earlier measurement in this flush'); END
    """)
    for table in ('container_lineage', 'container_event', 'flush', 'harvest'):
        for action in ('UPDATE', 'DELETE'):
            op.execute(f"""
                CREATE TRIGGER {table}_no_{action.lower()} BEFORE {action} ON {table}
                BEGIN SELECT RAISE(ABORT, 'Grow history is retained'); END
            """)
    _share_lab_attachments()


def _share_lab_attachments():
    # Preserve existing column names, IDs and original file paths. Rename both
    # tables before copying so the old photo FK continues to point at old rows.
    op.rename_table('culture_photo', 'old_culture_photo')
    op.rename_table('culture_observation', 'old_culture_observation')
    op.create_table(
        'culture_observation',
        sa.Column('id', sa.String(36), primary_key=True),
        record_fk('culture_id', nullable=False),
        sa.Column('observed_on', sa.String(10), nullable=False),
        sa.Column('recorded_at', sa.String, nullable=False),
        sa.Column('note', sa.String, nullable=False),
        sa.Column('observed_percent', sa.Integer),
        sa.Column('measurements_json', sa.String, nullable=False),
        sa.CheckConstraint('observed_percent BETWEEN 0 AND 100'),
        sa.CheckConstraint('json_valid(measurements_json)'),
        sa.UniqueConstraint('culture_id', 'id'),
    )
    op.create_table(
        'culture_photo',
        sa.Column('id', sa.String(36), primary_key=True),
        record_fk('culture_id', nullable=False),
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
        sa.CheckConstraint("mime IN ('image/jpeg','image/png','image/webp')"),
        sa.CheckConstraint('width > 0 AND height > 0 AND size_bytes > 0 AND is_cover IN (0,1)'),
    )
    for table, columns in (
        ('culture_observation', 'id, culture_id, observed_on, recorded_at, note, observed_percent, measurements_json'),
        ('culture_photo', 'id, culture_id, observation_id, mime, sha256, size_bytes, width, height, imported_at, is_cover'),
    ):
        op.execute(f'INSERT INTO {table} ({columns}) SELECT {columns} FROM old_{table}')
        for action in ('INSERT', 'UPDATE OF culture_id'):
            op.execute(f"""
                CREATE TRIGGER {table}_owner_{action.split()[0].lower()} BEFORE {action} ON {table}
                WHEN NOT EXISTS (SELECT 1 FROM culture WHERE record_id=NEW.culture_id)
                 AND NOT EXISTS (SELECT 1 FROM container WHERE record_id=NEW.culture_id)
                BEGIN SELECT RAISE(ABORT, 'Attachment requires a culture or container'); END
            """)
    op.drop_table('old_culture_photo')
    op.drop_table('old_culture_observation')
    op.create_index('ix_observation_culture_date', 'culture_observation', ['culture_id', 'observed_on', 'recorded_at'])
    op.create_index('ix_photo_culture_date', 'culture_photo', ['culture_id', 'imported_at'])
    op.create_index('ix_photo_culture_cover', 'culture_photo', ['culture_id'], unique=True,
                    sqlite_where=sa.text('is_cover=1'))


def downgrade():
    raise RuntimeError('Downgrade is not supported; use a validated recovery copy.')
