"""Persist mix recipes and support independent fruiting containers."""
from alembic import op
import sqlalchemy as sa

revision = '0011_recipes'
down_revision = '0010_reminders'
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        'recipe',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('category', sa.String, nullable=False),
        sa.Column('name', sa.String, nullable=False),
        sa.Column('mix', sa.String, nullable=False),
        sa.CheckConstraint("category IN ('liquid','substrate','agar')"),
    )
    op.execute('ALTER TABLE culture_registration ADD COLUMN recipe_id '
               'VARCHAR(36) REFERENCES recipe(id) ON DELETE RESTRICT')

    connection = op.get_bind()
    # These triggers refer to container from other tables and must be restored
    # before the transaction commits. Batch mode recreates container's indexes.
    triggers = connection.exec_driver_sql("""
        SELECT name, sql FROM sqlite_master
        WHERE type='trigger' AND name IN (
            'container_identity_insert', 'container_identity_update',
            'culture_observation_owner_insert', 'culture_observation_owner_update',
            'culture_photo_owner_insert', 'culture_photo_owner_update'
        )
    """).all()
    connection.exec_driver_sql('PRAGMA defer_foreign_keys=ON')
    for name, _ in triggers:
        op.execute(f'DROP TRIGGER {name}')
    with op.batch_alter_table('container', recreate='always') as batch:
        batch.alter_column('batch_id', existing_type=sa.String(36), nullable=True)
        batch.alter_column('lifecycle', existing_type=sa.String, server_default='growing')
        batch.add_column(sa.Column('recipe_id', sa.String(36), sa.ForeignKey(
            'recipe.id', name='fk_container_recipe_id', ondelete='RESTRICT',
        )))
        batch.add_column(sa.Column('ratio', sa.String))
        batch.create_check_constraint('ck_container_lifecycle',
                                      "lifecycle IN ('registered','growing','fruiting','completed','discarded')")
        batch.create_check_constraint('ck_independent_container_recipe', """
            (batch_id IS NULL AND recipe_id IS NOT NULL AND ratio IS NOT NULL)
            OR (batch_id IS NOT NULL AND recipe_id IS NULL AND ratio IS NULL)
        """)
        batch.create_index('ix_container_recipe', ['recipe_id'])
    for _, sql in triggers:
        connection.exec_driver_sql(sql)
    if connection.exec_driver_sql('PRAGMA foreign_key_check').first() is not None:
        raise RuntimeError('Container migration left invalid relationships.')
    # SQLite retains deferred violations from dropping the old parent table,
    # even after its replacement satisfies all references checked above.
    connection.exec_driver_sql('PRAGMA defer_foreign_keys=OFF')


def downgrade():
    raise RuntimeError('Downgrade is not supported; use a validated recovery copy.')
