"""Preserve print replay identity and original page count independently of retained labels."""
import json
from hashlib import sha256

from alembic import op

revision = '0030_label_receipts'
down_revision = '0029_review_and_stock_guards'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE label_job ADD COLUMN request_fingerprint TEXT NOT NULL DEFAULT ''")
    op.execute('ALTER TABLE label_job ADD COLUMN original_page_count INTEGER NOT NULL DEFAULT 0')
    connection = op.get_bind()
    for job_id, request_json in connection.exec_driver_sql('SELECT id, request FROM label_job').all():
        request = json.loads(request_json)
        fingerprint = sha256(json.dumps(request, sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest()
        count = len(request['record_ids']) * request['copies']
        connection.exec_driver_sql('UPDATE label_job SET request_fingerprint=?, original_page_count=? WHERE id=?',
                                   (fingerprint, count, job_id))


def downgrade():
    raise RuntimeError('Downgrade is not supported; use a validated recovery copy.')
