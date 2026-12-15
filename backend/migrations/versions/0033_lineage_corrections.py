"""Record source-link corrections without rewriting provenance history."""

from alembic import op
import sqlalchemy as sa

revision = '0033_lineage_corrections'
down_revision = '0032_jar_contamination_tests'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'lineage_correction',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('original_edge_id', sa.String(36), nullable=False, unique=True),
        sa.Column('source_id', sa.String(36), sa.ForeignKey('culture.record_id', ondelete='RESTRICT'), nullable=False),
        sa.Column('replacement_source_id', sa.String(36), sa.ForeignKey('culture.record_id', ondelete='RESTRICT'), nullable=False),
        sa.Column('child_id', sa.String(36), sa.ForeignKey('record.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('certainty', sa.String, nullable=False),
        sa.Column('evidence', sa.String, nullable=False),
        sa.Column('reason', sa.String, nullable=False),
        sa.Column('recorded_at', sa.String, nullable=False),
        sa.Column('payload_hash', sa.String(64), nullable=False),
        sa.CheckConstraint('source_id <> child_id AND replacement_source_id <> child_id'),
        sa.CheckConstraint("certainty IN ('confirmed','possible') AND length(evidence) <= 2000"),
        sa.CheckConstraint('length(reason) BETWEEN 1 AND 2000'),
    )
    op.create_index('ix_lineage_correction_child', 'lineage_correction', ['child_id', 'recorded_at'])
    op.execute('''
        CREATE VIEW current_material_lineage AS
        SELECT e.id, e.source_id, e.child_id, e.certainty, e.evidence, e.recorded_at,
               NULL AS corrected_from, NULL AS correction_reason, NULL AS corrected_at
        FROM material_lineage e
        WHERE NOT EXISTS (SELECT 1 FROM lineage_correction c WHERE c.original_edge_id=e.id)
        UNION ALL
        SELECT c.id, c.replacement_source_id AS source_id, c.child_id, c.certainty, c.evidence, c.recorded_at,
               c.source_id AS corrected_from, c.reason AS correction_reason, c.recorded_at AS corrected_at
        FROM lineage_correction c
        WHERE NOT EXISTS (SELECT 1 FROM lineage_correction later WHERE later.original_edge_id=c.id)
    ''')
    op.execute('''
        CREATE TRIGGER lineage_correction_validate BEFORE INSERT ON lineage_correction
        WHEN NOT EXISTS (SELECT 1 FROM current_material_lineage e
                         WHERE e.id=NEW.original_edge_id AND e.source_id=NEW.source_id
                           AND e.child_id=NEW.child_id AND e.certainty=NEW.certainty AND e.evidence=NEW.evidence)
          OR NOT EXISTS (SELECT 1 FROM culture WHERE record_id=NEW.replacement_source_id)
          OR COALESCE((SELECT strain_id FROM culture WHERE record_id=NEW.replacement_source_id), '') !=
             COALESCE((SELECT strain_id FROM culture WHERE record_id=NEW.child_id),
                      (SELECT strain_id FROM container WHERE record_id=NEW.child_id), '')
          OR EXISTS (SELECT 1 FROM current_material_lineage WHERE source_id=NEW.replacement_source_id AND child_id=NEW.child_id)
          OR EXISTS (
              WITH RECURSIVE downstream(id) AS (
                  SELECT child_id FROM current_material_lineage
                  WHERE source_id=NEW.child_id AND id<>NEW.original_edge_id
                  UNION
                  SELECT edge.child_id FROM current_material_lineage edge
                  JOIN downstream ON edge.source_id=downstream.id WHERE edge.id<>NEW.original_edge_id
              ) SELECT 1 FROM downstream WHERE id=NEW.replacement_source_id
          )
        BEGIN SELECT RAISE(ABORT, 'Invalid lineage source correction'); END
    ''')
    for action in ('UPDATE', 'DELETE'):
        op.execute(f'''
            CREATE TRIGGER lineage_correction_no_{action.lower()} BEFORE {action} ON lineage_correction
            BEGIN SELECT RAISE(ABORT, 'Lineage correction history is retained'); END
        ''')


def downgrade():
    raise RuntimeError('Downgrade is not supported; use a validated recovery copy.')
