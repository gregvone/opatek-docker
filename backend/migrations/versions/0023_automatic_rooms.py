"""Replace rack assignment with automatic room membership."""
import time

from alembic import op
import sqlalchemy as sa

revision = '0023_automatic_rooms'
down_revision = '0022_storage_boxes'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('room_placement') as batch:
        batch.alter_column('rack', existing_type=sa.Integer(), nullable=True)
        # Unnamed checks need to be declared explicitly when Alembic copies the table.
        batch.create_check_constraint('ck_room_rack', 'rack BETWEEN 1 AND 4')
        batch.create_check_constraint('ck_room_legacy_slot', 'legacy_slot IS NULL OR legacy_slot BETWEEN 1 AND 8')
        batch.create_check_constraint('ck_room_interval', 'left_at IS NULL OR left_at >= entered_at')

    connection = op.get_bind()
    now = time.time_ns() // 1_000_000
    connection.exec_driver_sql('UPDATE box_placement SET left_at=MAX(entered_at, ?) WHERE left_at IS NULL', (now,))
    connection.exec_driver_sql('UPDATE room_placement SET left_at=MAX(entered_at, ?) WHERE left_at IS NULL', (now,))
    connection.exec_driver_sql("""
        INSERT INTO room_placement (container_id, entered_at)
        SELECT c.record_id, ? FROM container c JOIN record r ON r.id=c.record_id
        WHERE r.archived_at IS NULL AND c.lifecycle IN ('ready', 'pinning', 'fruiting')
    """, (now,))

    op.create_table(
        'storage_room_temperature',
        sa.Column('room', sa.String(), primary_key=True),
        sa.Column('temperature_f', sa.Float()),
        sa.Column('revision', sa.Integer(), nullable=False, server_default='0'),
        sa.CheckConstraint("room IN ('dark-box', 'chill-box')"),
    )
    op.execute("""
        INSERT INTO storage_room_temperature (room, temperature_f)
        SELECT 'dark-box', CASE WHEN COUNT(DISTINCT temperature_f)=1 THEN MAX(temperature_f) END FROM dark_box_rack
    """)
    op.execute("INSERT INTO storage_room_temperature (room) VALUES ('chill-box')")


def downgrade():
    raise RuntimeError('Downgrade is not supported; use a validated recovery copy.')
