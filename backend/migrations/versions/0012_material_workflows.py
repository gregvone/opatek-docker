"""Add measured liquid volumes, flush provenance and spawn recipes."""
from alembic import op
import sqlalchemy as sa

revision = '0012_material_workflows'
down_revision = '0011_recipes'
branch_labels = depends_on = None


def upgrade():
    connection = op.get_bind()
    connection.exec_driver_sql('PRAGMA defer_foreign_keys=ON')
    with op.batch_alter_table('recipe', recreate='always') as batch:
        batch.create_check_constraint('ck_recipe_category', "category IN ('liquid','substrate','agar','spawn')")
    triggers = connection.exec_driver_sql('''
        SELECT name, sql FROM sqlite_master WHERE type='trigger' AND name IN (
            'container_identity_insert', 'container_identity_update',
            'culture_observation_owner_insert', 'culture_observation_owner_update',
            'culture_photo_owner_insert', 'culture_photo_owner_update'
        )
    ''').all()
    for name, _ in triggers:
        op.execute(f'DROP TRIGGER {name}')
    with op.batch_alter_table('container', recreate='always') as batch:
        batch.drop_constraint('ck_container_lifecycle', type_='check')
        batch.create_check_constraint('ck_container_lifecycle',
            "lifecycle IN ('registered','growing','ready','fruiting','completed','discarded')")
    for _, sql in triggers:
        connection.exec_driver_sql(sql)
    if connection.exec_driver_sql('PRAGMA foreign_key_check').first() is not None:
        raise RuntimeError('Recipe migration left invalid relationships.')
    connection.exec_driver_sql('PRAGMA defer_foreign_keys=OFF')
    op.create_table(
        'liquid_volume',
        sa.Column('culture_id', sa.String(36), sa.ForeignKey('culture.record_id', ondelete='RESTRICT'), primary_key=True),
        sa.Column('capacity_ul', sa.Integer),
        sa.Column('remaining_ul', sa.Integer, nullable=False),
        sa.CheckConstraint('remaining_ul >= 0 AND (capacity_ul IS NULL OR (capacity_ul > 0 AND remaining_ul <= capacity_ul))'),
    )
    op.create_table(
        'liquid_draw',
        sa.Column('registration_id', sa.String(36), sa.ForeignKey('culture_registration.id', ondelete='RESTRICT'), primary_key=True),
        sa.Column('source_id', sa.String(36), sa.ForeignKey('liquid_volume.culture_id', ondelete='RESTRICT'), nullable=False),
        sa.Column('per_item_ul', sa.Integer, nullable=False),
        sa.Column('quantity', sa.Integer, nullable=False),
        sa.CheckConstraint('per_item_ul > 0 AND quantity BETWEEN 1 AND 100'),
    )
    op.create_index('ix_liquid_draw_source', 'liquid_draw', ['source_id'])
    op.create_table(
        'liquid_measurement',
        sa.Column('culture_id', sa.String(36), sa.ForeignKey('liquid_volume.culture_id', ondelete='RESTRICT'), primary_key=True),
        sa.Column('revision', sa.Integer, primary_key=True),
        sa.Column('capacity_ul', sa.Integer),
        sa.Column('remaining_ul', sa.Integer, nullable=False),
        sa.Column('recorded_at', sa.String, nullable=False),
    )
    op.create_table(
        'spore_print_source',
        sa.Column('culture_id', sa.String(36), sa.ForeignKey('culture.record_id', ondelete='RESTRICT'), primary_key=True),
        sa.Column('flush_id', sa.String(36), sa.ForeignKey('flush.id', ondelete='RESTRICT'), nullable=False),
    )
    op.create_index('ix_spore_print_source_flush', 'spore_print_source', ['flush_id'])


def downgrade():
    raise RuntimeError('Downgrade is not supported; use a validated recovery copy.')
