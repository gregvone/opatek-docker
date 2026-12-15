"""Track the contamination hold for agar-only liquid culture tests."""
from alembic import op

revision = '0032_jar_contamination_tests'
down_revision = '0031_recipe_measurements'
branch_labels = depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE jar_contamination_test (
            batch_id TEXT PRIMARY KEY NOT NULL REFERENCES culture_test_batch(id),
            jar_id TEXT REFERENCES culture(record_id) ON DELETE SET NULL,
            outcome TEXT CHECK (outcome IN ('passed', 'retested', 'discarded'))
        )
    """)
    op.execute('CREATE INDEX ix_jar_contamination_history ON jar_contamination_test(jar_id)')
    op.execute("""
        CREATE UNIQUE INDEX ux_jar_contamination_active ON jar_contamination_test(jar_id)
        WHERE outcome IS NULL
    """)
    op.execute("""
        CREATE VIEW culture_jar_testing AS
        SELECT t.jar_id, t.batch_id, CASE WHEN
            COUNT(p.culture_id) < b.plate_count OR
            COUNT(*) FILTER (WHERE p.result='fail' OR c.lifecycle='discarded'
                OR (p.result IS NULL AND r.archived_at IS NOT NULL)) > 0
            THEN 1 ELSE 0 END AS needs_retest
        FROM jar_contamination_test t JOIN culture_test_batch b ON b.id=t.batch_id
        LEFT JOIN culture_test_plate p ON p.batch_id=t.batch_id
        LEFT JOIN culture c ON c.record_id=p.culture_id
        LEFT JOIN record r ON r.id=p.culture_id
        WHERE t.jar_id IS NOT NULL AND t.outcome IS NULL
        GROUP BY t.jar_id, t.batch_id, b.plate_count
    """)


def downgrade():
    raise NotImplementedError('Opa TEK migrations are forward-only.')
