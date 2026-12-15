"""Add culture slants with Saved and Discarded lifecycles."""
from alembic import op

revision = '0020_culture_slants'
down_revision = '0019_strain_profiles'
branch_labels = depends_on = None


def upgrade():
    connection = op.get_bind()
    connection.exec_driver_sql('PRAGMA defer_foreign_keys=ON')
    triggers = connection.exec_driver_sql("""
        SELECT name, sql FROM sqlite_master WHERE type='trigger' AND name IN (
            'culture_kind_insert', 'culture_identity_immutable',
            'culture_observation_owner_insert', 'culture_observation_owner_update',
            'culture_photo_owner_insert', 'culture_photo_owner_update'
        )
    """).all()
    for name, _ in triggers:
        connection.exec_driver_sql(f'DROP TRIGGER {name}')
    with op.batch_alter_table('culture', recreate='always') as batch:
        batch.drop_constraint('ck_culture_type', type_='check')
        batch.drop_constraint('ck_culture_lifecycle', type_='check')
        batch.create_check_constraint('ck_culture_type',
            "culture_type IN ('agar', 'liquid', 'spores', 'slant', 'spawn')")
        batch.create_check_constraint('ck_culture_lifecycle', """
            (culture_type = 'slant' AND lifecycle IN ('saved', 'discarded'))
            OR (culture_type != 'slant' AND lifecycle IN ('registered', 'stored', 'consumed', 'discarded'))
            OR (culture_type = 'spores' AND lifecycle = 'available')
            OR (culture_type IN ('agar', 'liquid', 'spawn') AND lifecycle IN ('growing', 'ready', 'completed'))
        """)
        # SQLite reflection does not reliably preserve the original unnamed column check.
        batch.create_check_constraint('ck_culture_syringe_content', """
            syringe_content IS NULL OR (
                culture_type = 'liquid' AND lower(form) = 'syringe' AND syringe_content IN ('culture', 'spores')
            )
        """)
    for _, sql in triggers:
        connection.exec_driver_sql(sql)
    if connection.exec_driver_sql('PRAGMA foreign_key_check').first() is not None:
        raise RuntimeError('Culture slant migration left invalid relationships.')
    connection.exec_driver_sql('PRAGMA defer_foreign_keys=OFF')


def downgrade():
    raise NotImplementedError('Opa TEK migrations are forward-only.')
