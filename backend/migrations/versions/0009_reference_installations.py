"""Keep versioned species installations alongside the prior curated package."""
from alembic import op
import sqlalchemy as sa

revision = '0009_reference_installations'
down_revision = '0008_grows'
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        'reference_installation',
        sa.Column('package_id', sa.String(36), primary_key=True),
        sa.Column('species_key', sa.String, nullable=False),
        sa.Column('release', sa.Integer, nullable=False),
        sa.Column('manifest_hash', sa.String(64), nullable=False),
        sa.Column('archive_sha256', sa.String(64), nullable=False),
        sa.UniqueConstraint('species_key', 'release'),
        sa.CheckConstraint('release > 0'),
    )
    op.create_table(
        'reference_profile_owner',
        sa.Column('profile_id', sa.String(36), sa.ForeignKey('reference_identity.id', ondelete='RESTRICT'),
                  primary_key=True),
        sa.Column('species_key', sa.String, nullable=False),
    )


def downgrade():
    raise RuntimeError('Downgrade is not supported; use a validated recovery copy.')
