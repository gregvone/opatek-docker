"""Add editable collection profiles and transactional profile pictures."""
from alembic import op
import sqlalchemy as sa

revision = '0019_strain_profiles'
down_revision = '0018_room_telemetry'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('personal_strain', sa.Column('characteristics', sa.Text(), nullable=False, server_default=''))
    op.add_column('personal_strain', sa.Column('origin', sa.Text(), nullable=False, server_default=''))
    op.create_table(
        'strain_picture',
        sa.Column('strain_id', sa.String(), sa.ForeignKey('personal_strain.record_id'), primary_key=True),
        sa.Column('mime', sa.String(), nullable=False),
        sa.Column('content', sa.LargeBinary(), nullable=False),
    )


def downgrade():
    raise NotImplementedError('Opa TEK migrations are forward-only.')
