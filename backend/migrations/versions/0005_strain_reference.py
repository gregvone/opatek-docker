"""Allow stable encyclopedia links without rewriting existing strain records."""
from alembic import op

revision = '0005_strain_reference'
down_revision = '0004_culture_registration'
branch_labels = depends_on = None


def upgrade():
    op.execute('''
        ALTER TABLE personal_strain ADD COLUMN reference_id VARCHAR(36)
        REFERENCES reference_identity(id) ON DELETE RESTRICT
    ''')
    op.create_index('ix_personal_strain_reference', 'personal_strain', ['reference_id'], unique=True)


def downgrade():
    raise RuntimeError('Downgrade is not supported; use a validated recovery copy.')
