"""Support reusable physical container IDs and one-step harvests."""

from alembic import op
import sqlalchemy as sa

revision = '0016_container_harvest'
down_revision = '0015_container_reference_edits'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('container', sa.Column('container_code', sa.String()))
    op.add_column('container', sa.Column('released_at', sa.String()))
    op.execute("""
        UPDATE container SET container_code=(SELECT code FROM record WHERE id=container.record_id)
    """)
    op.create_index('uq_container_code_in_use', 'container', ['container_code'], unique=True,
                    sqlite_where=sa.text('released_at IS NULL'))
    op.create_table(
        'container_harvest',
        sa.Column('harvest_id', sa.String(), sa.ForeignKey('harvest.id'), primary_key=True),
        sa.Column('payload_hash', sa.String(), nullable=False),
        sa.Column('photo_id', sa.String(), sa.ForeignKey('culture_photo.id')),
    )


def downgrade():
    raise RuntimeError('Downgrade is not supported; use a validated recovery copy.')
