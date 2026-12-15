"""Record contamination reviews and test batches and support explicit material deletion."""
from alembic import op

revision = '0028_culture_tests'
down_revision = '0027_deleted_photos'
branch_labels = None
depends_on = None


def upgrade():
    op.execute('''ALTER TABLE culture_registration ADD COLUMN had_material_deleted
        INTEGER NOT NULL DEFAULT 0 CHECK (had_material_deleted IN (0, 1))''')
    op.execute('''CREATE TABLE culture_review (
        culture_id TEXT PRIMARY KEY NOT NULL REFERENCES culture(record_id) ON DELETE CASCADE,
        flagged_at TEXT NOT NULL
    )''')
    op.execute('''CREATE TABLE deleted_material_source (
        child_id TEXT PRIMARY KEY NOT NULL REFERENCES record(id) ON DELETE CASCADE,
        source_count INTEGER NOT NULL CHECK (source_count > 0)
    )''')
    op.execute('''CREATE TABLE culture_test_batch (
        id TEXT PRIMARY KEY NOT NULL REFERENCES culture_registration(id),
        syringe_id TEXT UNIQUE REFERENCES culture(record_id) ON DELETE SET NULL,
        plate_count INTEGER NOT NULL CHECK (plate_count BETWEEN 1 AND 100),
        released_at TEXT
    )''')
    op.execute('''CREATE TABLE culture_test_plate (
        culture_id TEXT PRIMARY KEY NOT NULL REFERENCES culture(record_id) ON DELETE CASCADE,
        batch_id TEXT NOT NULL REFERENCES culture_test_batch(id),
        result TEXT CHECK (result IN ('pass', 'fail'))
    )''')
    op.execute('CREATE INDEX ix_culture_test_plate_batch ON culture_test_plate(batch_id)')
    op.execute('''CREATE TABLE pending_material_media (
        id TEXT PRIMARY KEY NOT NULL,
        mime TEXT NOT NULL
    )''')
    op.execute('CREATE TABLE material_purge (id TEXT PRIMARY KEY NOT NULL REFERENCES record(id))')
    for table, column in (('culture_lineage', 'source_id'), ('container_lineage', 'source_id')):
        op.execute(f'DROP TRIGGER {table}_no_delete')
        condition = f'OLD.{column}' + (', OLD.child_id' if table == 'culture_lineage' else '')
        op.execute(f'''CREATE TRIGGER {table}_no_delete BEFORE DELETE ON {table}
            WHEN NOT EXISTS (SELECT 1 FROM material_purge WHERE id IN ({condition}))
            BEGIN SELECT RAISE(ABORT, 'Lineage history is retained'); END''')


def downgrade():
    raise RuntimeError('Downgrade is not supported; use a validated recovery copy.')
