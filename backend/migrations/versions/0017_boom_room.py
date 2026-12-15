"""Track Boom Room container placements and environmental readings."""
from alembic import op
import sqlalchemy as sa

revision = '0017_boom_room'
down_revision = '0016_container_harvest'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'room_placement',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('container_id', sa.String(), sa.ForeignKey('container.record_id'), nullable=False),
        sa.Column('slot', sa.Integer(), nullable=False),
        sa.Column('entered_at', sa.BigInteger(), nullable=False),
        sa.Column('left_at', sa.BigInteger()),
        sa.CheckConstraint('slot BETWEEN 1 AND 8'),
        sa.CheckConstraint('left_at IS NULL OR left_at >= entered_at'),
    )
    for column in ('slot', 'container_id'):
        op.create_index(f'uq_room_open_{column}', 'room_placement', [column], unique=True,
                        sqlite_where=sa.text('left_at IS NULL'))
    op.create_index('ix_room_placement_container', 'room_placement', ['container_id', 'entered_at'])
    op.create_table(
        'room_reading',
        sa.Column('recorded_at', sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column('controller_id', sa.String(), nullable=False),
        sa.Column('temperature_c', sa.Float(), nullable=False),
        sa.Column('humidity', sa.Float(), nullable=False),
        sa.Column('gap_before', sa.Boolean(), nullable=False),
        sa.CheckConstraint('humidity BETWEEN 0 AND 100'),
    )


def downgrade():
    raise RuntimeError('Downgrade is not supported; use a validated recovery copy.')
