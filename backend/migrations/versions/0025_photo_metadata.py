"""Add optional captions and capture times to existing photo originals."""

from alembic import op
import sqlalchemy as sa

revision = '0025_photo_metadata'
down_revision = '0024_phone_devices'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('culture_photo', sa.Column('caption', sa.Text()))
    op.add_column('culture_photo', sa.Column('captured_at', sa.String()))


def downgrade():
    raise RuntimeError('Downgrade is not supported; use a validated recovery copy.')
