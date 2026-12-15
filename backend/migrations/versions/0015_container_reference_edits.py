"""Add pinning and revision-checked encyclopedia edits."""

from alembic import op
import sqlalchemy as sa

revision = '0015_container_reference_edits'
down_revision = '0014_reference_entries'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('reference_entry', sa.Column('revision', sa.Integer(), nullable=False, server_default='1'))
    connection = op.get_bind()
    connection.exec_driver_sql('PRAGMA defer_foreign_keys=ON')
    triggers = connection.exec_driver_sql("""
        SELECT name, sql FROM sqlite_master WHERE type='trigger' AND name IN (
            'container_identity_insert', 'container_identity_update',
            'culture_observation_owner_insert', 'culture_observation_owner_update',
            'culture_photo_owner_insert', 'culture_photo_owner_update'
        )
    """).all()
    for name, _ in triggers:
        op.execute(f'DROP TRIGGER {name}')
    with op.batch_alter_table('container', recreate='always') as batch:
        batch.drop_constraint('ck_container_lifecycle', type_='check')
        batch.create_check_constraint(
            'ck_container_lifecycle',
            "lifecycle IN ('registered','growing','ready','pinning','fruiting','completed','discarded')",
        )
    for _, sql in triggers:
        connection.exec_driver_sql(sql)
    if connection.exec_driver_sql('PRAGMA foreign_key_check').first() is not None:
        raise RuntimeError('Container lifecycle migration left invalid relationships.')
    connection.exec_driver_sql('PRAGMA defer_foreign_keys=OFF')


def downgrade():
    raise RuntimeError('Downgrade is not supported; use a validated recovery copy.')
