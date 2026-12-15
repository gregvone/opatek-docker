"""Inventory ledger, equipment allocations and immutable materials lists."""
from alembic import op
import sqlalchemy as sa

revision = '0007_inventory'
down_revision = '0006_culture_lineage'
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        'stock_item',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('name', sa.String, nullable=False),
        sa.Column('unit', sa.String, nullable=False),
        sa.CheckConstraint("unit IN ('each', 'g', 'mL')", name='ck_stock_unit'),
    )
    op.create_table(
        'equipment',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('name', sa.String, nullable=False),
        sa.Column('notes', sa.String, nullable=False),
    )
    op.create_table('material_list', sa.Column('id', sa.String(36), primary_key=True))
    op.create_table(
        'material_list_revision',
        sa.Column('list_id', sa.String(36), sa.ForeignKey('material_list.id', ondelete='RESTRICT'), primary_key=True),
        sa.Column('revision', sa.Integer, primary_key=True),
        sa.Column('request_id', sa.String(36), nullable=False, unique=True),
        sa.Column('name', sa.String, nullable=False),
        sa.Column('payload_hash', sa.String(64), nullable=False),
        sa.Column('recorded_at', sa.String, nullable=False),
        sa.CheckConstraint('revision > 0', name='ck_material_revision'),
    )
    op.create_table(
        'material_list_component',
        sa.Column('list_id', sa.String(36), primary_key=True),
        sa.Column('revision', sa.Integer, primary_key=True),
        sa.Column('stock_id', sa.String(36), sa.ForeignKey('stock_item.id', ondelete='RESTRICT'), primary_key=True),
        sa.Column('subunits', sa.Integer, nullable=False),
        sa.ForeignKeyConstraint(['list_id', 'revision'], ['material_list_revision.list_id', 'material_list_revision.revision'], ondelete='RESTRICT'),
        sa.CheckConstraint('subunits > 0', name='ck_material_amount'),
    )
    op.create_table(
        'inventory_activity',
        sa.Column('sequence', sa.Integer, primary_key=True, autoincrement=True),
        sa.Column('id', sa.String(36), nullable=False, unique=True),
        sa.Column('kind', sa.String, nullable=False),
        sa.Column('recorded_at', sa.String, nullable=False),
        sa.Column('reason', sa.String, nullable=False),
        sa.Column('payload_hash', sa.String(64), nullable=False),
        sa.Column('registration_id', sa.String(36), sa.ForeignKey('culture_registration.id', ondelete='RESTRICT'), unique=True),
        sa.Column('reverses_id', sa.String(36), sa.ForeignKey('inventory_activity.id', ondelete='RESTRICT'), unique=True),
        sa.Column('list_id', sa.String(36)),
        sa.Column('list_revision', sa.Integer),
        sa.ForeignKeyConstraint(['list_id', 'list_revision'], ['material_list_revision.list_id', 'material_list_revision.revision'], ondelete='RESTRICT'),
        sa.CheckConstraint("kind IN ('adjustment', 'allocation', 'release', 'registration', 'correction')", name='ck_inventory_activity_kind'),
        sa.CheckConstraint("(kind='correction') = (reverses_id IS NOT NULL)", name='ck_inventory_correction_target'),
        sa.CheckConstraint("(kind='registration') = (registration_id IS NOT NULL)", name='ck_inventory_registration_target'),
        sa.CheckConstraint('(list_id IS NULL) = (list_revision IS NULL)', name='ck_inventory_list_version'),
    )
    op.create_table(
        'stock_movement',
        sa.Column('activity_id', sa.String(36), sa.ForeignKey('inventory_activity.id', ondelete='RESTRICT'), primary_key=True),
        sa.Column('stock_id', sa.String(36), sa.ForeignKey('stock_item.id', ondelete='RESTRICT'), primary_key=True),
        sa.Column('delta', sa.Integer, nullable=False),
        sa.CheckConstraint('delta <> 0', name='ck_stock_movement_nonzero'),
    )
    op.create_index('ix_stock_movement_stock', 'stock_movement', ['stock_id'])
    op.create_table(
        'equipment_allocation',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('equipment_id', sa.String(36), sa.ForeignKey('equipment.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('activity_id', sa.String(36), sa.ForeignKey('inventory_activity.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('released_activity_id', sa.String(36), sa.ForeignKey('inventory_activity.id', ondelete='RESTRICT'), unique=True),
    )
    op.create_index('ix_equipment_active', 'equipment_allocation', ['equipment_id'], unique=True,
                    sqlite_where=sa.text('released_activity_id IS NULL'))
    op.create_index('ix_equipment_activity', 'equipment_allocation', ['activity_id'])
    for table in ('stock_movement', 'inventory_activity', 'material_list_revision', 'material_list_component'):
        for action in ('UPDATE', 'DELETE'):
            op.execute(f"""
                CREATE TRIGGER {table}_no_{action.lower()} BEFORE {action} ON {table}
                BEGIN SELECT RAISE(ABORT, 'Inventory history is retained'); END
            """)


def downgrade():
    raise RuntimeError('Downgrade is not supported; use a validated recovery copy.')
