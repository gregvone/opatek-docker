"""Assign containers to racks and preserve original slot history."""
from alembic import op
import sqlalchemy as sa

revision = '0021_room_racks'
down_revision = '0020_culture_slants'
branch_labels = None
depends_on = None


def upgrade():
    op.rename_table('room_placement', 'room_placement_legacy')
    op.create_table(
        'room_placement',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('container_id', sa.String(), sa.ForeignKey('container.record_id'), nullable=False),
        sa.Column('rack', sa.Integer(), nullable=False),
        sa.Column('legacy_slot', sa.Integer()),
        sa.Column('entered_at', sa.BigInteger(), nullable=False),
        sa.Column('left_at', sa.BigInteger()),
        sa.CheckConstraint('rack BETWEEN 1 AND 4'),
        sa.CheckConstraint('legacy_slot IS NULL OR legacy_slot BETWEEN 1 AND 8'),
        sa.CheckConstraint('left_at IS NULL OR left_at >= entered_at'),
    )
    op.execute('''
        INSERT INTO room_placement (id, container_id, rack, legacy_slot, entered_at, left_at)
        SELECT id, container_id, (slot + 1) / 2, slot, entered_at, left_at
        FROM room_placement_legacy
    ''')
    op.drop_table('room_placement_legacy')
    op.create_index('uq_room_open_container_id', 'room_placement', ['container_id'], unique=True,
                    sqlite_where=sa.text('left_at IS NULL'))
    op.create_index('ix_room_placement_container', 'room_placement', ['container_id', 'entered_at'])


def downgrade():
    raise RuntimeError('Downgrade is not supported; use a validated recovery copy.')
