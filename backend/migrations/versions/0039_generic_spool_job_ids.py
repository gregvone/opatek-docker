"""Use platform-neutral names for CUPS and other print queue identifiers."""
from alembic import op

revision = '0039_generic_spool_job_ids'
down_revision = '0038_agar_transfer_discard'
branch_labels = None
depends_on = None


def upgrade():
    op.execute('ALTER TABLE label_job RENAME COLUMN windows_job_id TO spool_job_id')
    op.execute('ALTER TABLE label_job RENAME COLUMN windows_status TO spool_status')


def downgrade():
    raise RuntimeError('Downgrade is not supported; use a validated recovery copy.')
