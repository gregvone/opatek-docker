"""Store idempotent receipts for reviewed atomic batch status changes."""
from alembic import op

revision = '0037_batch_status_requests'
down_revision = '0036_contamination_incidents'
branch_labels = None
depends_on = None


def upgrade():
    op.execute('''CREATE TABLE batch_status_request (
        request_id TEXT PRIMARY KEY NOT NULL,
        payload_hash TEXT NOT NULL CHECK(length(payload_hash)=64),
        result_json TEXT NOT NULL CHECK(json_valid(result_json)),
        recorded_at TEXT NOT NULL
    )''')


def downgrade():
    raise RuntimeError('Downgrade is not supported; use a validated recovery copy.')
