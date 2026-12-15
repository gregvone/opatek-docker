"""Distinguish syringe contents and store recorded usage."""

from alembic import op
import sqlalchemy as sa

revision = '0013_syringe_usage'
down_revision = '0012_material_workflows'
branch_labels = depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE culture ADD COLUMN syringe_content VARCHAR(12)
        CHECK (syringe_content IS NULL OR (
            culture_type = 'liquid' AND lower(form) = 'syringe'
            AND syringe_content IN ('culture', 'spores')
        ))
    """)
    op.execute("""
        UPDATE culture SET lifecycle = 'ready'
        WHERE culture_type = 'liquid' AND lower(form) = 'syringe'
          AND lifecycle IN ('registered', 'growing', 'stored', 'available')
    """)
    op.create_table(
        'syringe_usage',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('culture_id', sa.String(36),
                  sa.ForeignKey('culture.record_id', ondelete='RESTRICT'), nullable=False),
        sa.Column('revision', sa.Integer, nullable=False),
        sa.Column('used_ul', sa.Integer, nullable=False),
        sa.Column('recorded_at', sa.String, nullable=False),
        sa.CheckConstraint('used_ul > 0'),
        sa.UniqueConstraint('culture_id', 'revision'),
    )


def downgrade():
    raise RuntimeError('Downgrade is not supported; use a validated recovery copy.')
