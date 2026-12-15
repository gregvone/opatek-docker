"""Store explicitly paired phone devices."""

from alembic import op
import sqlalchemy as sa

revision = '0024_phone_devices'
down_revision = '0023_automatic_rooms'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'phone_device',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('name', sa.String(80), nullable=False),
        sa.Column('session_hash', sa.String(64), nullable=False, unique=True),
        sa.Column('paired_at', sa.String(), nullable=False),
        sa.Column('revoked_at', sa.String()),
    )


def downgrade():
    raise RuntimeError('Downgrade is not supported; use a validated recovery copy.')
