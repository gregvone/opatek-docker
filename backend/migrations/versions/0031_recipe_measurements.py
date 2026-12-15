"""Add structured batch yields and ingredients without rewriting saved recipes."""
from alembic import op

revision = '0031_recipe_measurements'
down_revision = '0030_label_receipts'
branch_labels = depends_on = None


def upgrade():
    op.execute('ALTER TABLE recipe ADD COLUMN measurements TEXT')
    op.execute('ALTER TABLE recipe ADD COLUMN measurements_added INTEGER NOT NULL DEFAULT 0')


def downgrade():
    raise RuntimeError('Downgrade is not supported; use a validated recovery copy.')
