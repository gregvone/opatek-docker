"""Store controller VPD and sampled equipment state with Boom Room readings."""
from alembic import op
import sqlalchemy as sa

revision = '0018_room_telemetry'
down_revision = '0017_boom_room'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('room_reading', sa.Column('controller_vpd_kpa', sa.Float()))
    op.create_table(
        'room_equipment_reading',
        sa.Column('recorded_at', sa.BigInteger(), sa.ForeignKey('room_reading.recorded_at'), primary_key=True),
        sa.Column('role', sa.String(), primary_key=True),
        sa.Column('port', sa.Integer(), nullable=False),
        sa.Column('online', sa.Boolean()),
        sa.Column('running', sa.Boolean()),
        sa.Column('level', sa.Integer()),
        sa.CheckConstraint("role IN ('fan', 'humidifier')"),
        sa.CheckConstraint('port BETWEEN 1 AND 32'),
        sa.CheckConstraint('level BETWEEN 0 AND 10'),
    )


def downgrade():
    raise RuntimeError('Downgrade is not supported; use a validated recovery copy.')
