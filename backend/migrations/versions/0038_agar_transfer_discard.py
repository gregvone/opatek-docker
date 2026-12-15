"""Distinguish agar plates discarded after transfers from other discards."""

from alembic import op

revision = '0038_agar_transfer_discard'
down_revision = '0037_batch_status_requests'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE new_culture_event (
            culture_id VARCHAR(36) NOT NULL REFERENCES culture(record_id) ON DELETE RESTRICT,
            revision INTEGER NOT NULL,
            action VARCHAR NOT NULL,
            previous_value VARCHAR,
            new_value VARCHAR,
            reason VARCHAR NOT NULL,
            recorded_at VARCHAR NOT NULL,
            discard_reason TEXT CHECK (
                discard_reason IN ('contaminated','accidental_damage','other','used_for_transfer')
            ),
            PRIMARY KEY (culture_id, revision),
            CONSTRAINT ck_culture_event_action CHECK (action IN ('lifecycle', 'archive', 'restore'))
        )
    """)
    op.execute("""
        INSERT INTO new_culture_event
            (culture_id, revision, action, previous_value, new_value, reason, recorded_at, discard_reason)
        SELECT culture_id, revision, action, previous_value, new_value, reason, recorded_at, discard_reason
        FROM culture_event
    """)
    op.execute('DROP TABLE culture_event')
    op.execute('ALTER TABLE new_culture_event RENAME TO culture_event')
    op.execute('DROP VIEW culture_jar_testing')
    op.execute("""
        CREATE VIEW culture_test_plate_state AS
        SELECT p.culture_id, p.batch_id, p.result, c.lifecycle, r.archived_at,
               EXISTS (SELECT 1 FROM culture_event e
                   WHERE e.culture_id=p.culture_id AND e.action='lifecycle'
                     AND e.new_value='discarded' AND e.discard_reason='used_for_transfer') AS transfer_discarded
        FROM culture_test_plate p JOIN culture c ON c.record_id=p.culture_id
        JOIN record r ON r.id=p.culture_id
    """)
    op.execute("""
        CREATE VIEW culture_jar_testing AS
        SELECT t.jar_id, t.batch_id, CASE WHEN
            COUNT(p.culture_id) < b.plate_count OR
            COUNT(*) FILTER (WHERE p.result='fail' OR (p.lifecycle='discarded' AND NOT p.transfer_discarded)
                OR (p.result IS NULL AND p.archived_at IS NOT NULL)) > 0
            THEN 1 ELSE 0 END AS needs_retest
        FROM jar_contamination_test t JOIN culture_test_batch b ON b.id=t.batch_id
        LEFT JOIN culture_test_plate_state p ON p.batch_id=t.batch_id
        WHERE t.jar_id IS NOT NULL AND t.outcome IS NULL
        GROUP BY t.jar_id, t.batch_id, b.plate_count
    """)


def downgrade():
    raise RuntimeError('Downgrade is not supported; use a validated recovery copy.')
