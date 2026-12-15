"""Track Dark Box and Chill Box placements independently of lifecycle."""
from alembic import op
import sqlalchemy as sa

revision = '0022_storage_boxes'
down_revision = '0021_room_racks'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'box_placement',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('record_id', sa.String(), sa.ForeignKey('record.id'), nullable=False),
        sa.Column('box', sa.String(), nullable=False),
        sa.Column('position', sa.Integer(), nullable=False),
        sa.Column('entered_at', sa.BigInteger(), nullable=False),
        sa.Column('left_at', sa.BigInteger()),
        sa.CheckConstraint("box IN ('dark-box', 'chill-box')"),
        sa.CheckConstraint('position BETWEEN 1 AND 3'),
        sa.CheckConstraint('left_at IS NULL OR left_at >= entered_at'),
    )
    op.create_index('uq_open_box_placement', 'box_placement', ['record_id'], unique=True,
                    sqlite_where=sa.text('left_at IS NULL'))
    op.create_table(
        'dark_box_rack',
        sa.Column('position', sa.Integer(), primary_key=True),
        sa.Column('temperature_f', sa.Float()),
        sa.Column('revision', sa.Integer(), nullable=False, server_default='0'),
        sa.CheckConstraint('position BETWEEN 1 AND 3'),
    )
    op.execute('INSERT INTO dark_box_rack (position) VALUES (1), (2), (3)')


def downgrade():
    raise RuntimeError('Downgrade is not supported; use a validated recovery copy.')
