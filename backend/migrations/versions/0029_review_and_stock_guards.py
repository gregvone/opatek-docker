"""Track review holds on fruiting containers and retain deleted dependency evidence."""
from alembic import op

revision = '0029_review_and_stock_guards'
down_revision = '0028_culture_tests'
branch_labels = None
depends_on = None


def upgrade():
    op.execute('''ALTER TABLE culture_registration ADD COLUMN had_deleted_dependents
        INTEGER NOT NULL DEFAULT 0 CHECK (had_deleted_dependents IN (0, 1))''')
    op.execute('''CREATE TABLE container_review (
        container_id TEXT PRIMARY KEY NOT NULL REFERENCES container(record_id),
        flagged_at TEXT NOT NULL
    )''')


def downgrade():
    raise RuntimeError('Downgrade is not supported; use a validated recovery copy.')
