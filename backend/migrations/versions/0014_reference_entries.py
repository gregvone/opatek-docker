"""Store encyclopedia entries authored in Opa TEK."""

from alembic import op
import sqlalchemy as sa

revision = '0014_reference_entries'
down_revision = '0013_syringe_usage'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'reference_entry',
        sa.Column('id', sa.String(36), sa.ForeignKey('reference_identity.id', ondelete='RESTRICT'),
                  primary_key=True),
        sa.Column('characteristics', sa.String, nullable=False),
        sa.Column('origins_and_habitat', sa.String, nullable=False),
        sa.Column('potency', sa.String, nullable=False),
        sa.Column('request_hash', sa.String(64), nullable=False),
    )
    op.create_table(
        'reference_entry_image',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('entry_id', sa.String(36), sa.ForeignKey('reference_entry.id', ondelete='RESTRICT'),
                  nullable=False),
        sa.Column('position', sa.Integer, nullable=False),
        sa.Column('mime', sa.String, nullable=False),
        sa.Column('data', sa.LargeBinary, nullable=False),
        sa.UniqueConstraint('entry_id', 'position'),
        sa.CheckConstraint("mime IN ('image/jpeg','image/png','image/webp')"),
        sa.CheckConstraint('length(data) BETWEEN 1 AND 5242880'),
    )


def downgrade():
    raise RuntimeError('Downgrade is not supported; use a validated recovery copy.')
