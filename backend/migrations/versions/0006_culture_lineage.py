"""Add a retained, directed provenance graph for individual cultures."""
from alembic import op
import sqlalchemy as sa

revision = '0006_culture_lineage'
down_revision = '0005_strain_reference'
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        'culture_lineage',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('source_id', sa.String(36), sa.ForeignKey('culture.record_id', ondelete='RESTRICT'), nullable=False),
        sa.Column('child_id', sa.String(36), sa.ForeignKey('culture.record_id', ondelete='RESTRICT'), nullable=False),
        sa.Column('certainty', sa.String, nullable=False),
        sa.Column('evidence', sa.String, nullable=False),
        sa.Column('recorded_at', sa.String, nullable=False),
        sa.UniqueConstraint('source_id', 'child_id', name='uq_culture_lineage_pair'),
        sa.CheckConstraint('source_id <> child_id', name='ck_culture_lineage_distinct'),
        sa.CheckConstraint("certainty IN ('confirmed', 'possible')", name='ck_culture_lineage_certainty'),
        sa.CheckConstraint('length(evidence) <= 2000', name='ck_culture_lineage_evidence'),
    )
    op.create_index('ix_culture_lineage_child', 'culture_lineage', ['child_id'])
    op.execute("""
        CREATE TRIGGER culture_lineage_no_cycle BEFORE INSERT ON culture_lineage
        WHEN EXISTS (
            WITH RECURSIVE downstream(id) AS (
                SELECT child_id FROM culture_lineage WHERE source_id=NEW.child_id
                UNION
                SELECT edge.child_id FROM culture_lineage edge JOIN downstream ON edge.source_id=downstream.id
            )
            SELECT 1 FROM downstream WHERE id=NEW.source_id
        )
        BEGIN SELECT RAISE(ABORT, 'Culture lineage cycle'); END
    """)
    for action in ('UPDATE', 'DELETE'):
        op.execute(f"""
            CREATE TRIGGER culture_lineage_no_{action.lower()} BEFORE {action} ON culture_lineage
            BEGIN SELECT RAISE(ABORT, 'Lineage history is retained'); END
        """)


def downgrade():
    raise RuntimeError('Downgrade is not supported; use a validated recovery copy.')
