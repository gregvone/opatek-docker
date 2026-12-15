"""Add explicit contamination incidents and discard reasons."""

from alembic import op

revision = '0036_contamination_incidents'
down_revision = '0035_latest_photo_cover'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE culture_event ADD COLUMN discard_reason TEXT
        CHECK (discard_reason IS NULL OR discard_reason IN ('contaminated','accidental_damage','other'))
    """)
    op.execute("""
        ALTER TABLE container_event ADD COLUMN discard_reason TEXT
        CHECK (discard_reason IS NULL OR discard_reason IN ('contaminated','accidental_damage','other'))
    """)
    op.execute('ALTER TABLE jar_contamination_test ADD COLUMN failed_at TEXT')
    op.execute("""
        CREATE TABLE contamination_incident (
            id TEXT PRIMARY KEY NOT NULL,
            record_id TEXT NOT NULL REFERENCES record(id) ON DELETE CASCADE,
            observed_on TEXT NOT NULL CHECK (date(observed_on) IS NOT NULL),
            stage_at_detection TEXT NOT NULL CHECK (length(stage_at_detection) BETWEEN 1 AND 80),
            assessment TEXT NOT NULL CHECK (assessment IN ('suspected','confirmed')),
            confirmed_at TEXT,
            outcome TEXT NOT NULL DEFAULT 'still_monitoring'
                CHECK (outcome IN ('still_monitoring','cleared_after_review','discarded')),
            resolved_at TEXT,
            note TEXT NOT NULL DEFAULT '',
            evidence_photo_id TEXT REFERENCES culture_photo(id) ON DELETE SET NULL,
            revision INTEGER NOT NULL DEFAULT 1 CHECK (revision > 0),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK ((outcome='still_monitoring' AND resolved_at IS NULL)
                OR (outcome IN ('cleared_after_review','discarded') AND resolved_at IS NOT NULL))
        )
    """)
    op.execute('CREATE INDEX ix_contamination_record ON contamination_incident(record_id, observed_on)')
    op.execute('''CREATE UNIQUE INDEX ux_contamination_one_open_per_record
        ON contamination_incident(record_id) WHERE resolved_at IS NULL''')
    op.execute("""
        CREATE TABLE contamination_incident_event (
            id TEXT PRIMARY KEY NOT NULL,
            record_id TEXT NOT NULL REFERENCES record(id) ON DELETE CASCADE,
            incident_id TEXT NOT NULL REFERENCES contamination_incident(id) ON DELETE CASCADE,
            action TEXT NOT NULL CHECK (action IN ('reported','updated','assessment_changed','resolved','discarded')),
            recorded_at TEXT NOT NULL,
            payload_hash TEXT NOT NULL CHECK (length(payload_hash)=64),
            details_json TEXT NOT NULL CHECK (json_valid(details_json))
        )
    """)
    op.execute('CREATE INDEX ix_contamination_event_incident ON contamination_incident_event(incident_id, recorded_at)')
    op.execute("""
        CREATE TRIGGER contamination_incident_record_insert
        BEFORE INSERT ON contamination_incident
        WHEN NOT EXISTS (
            SELECT 1 FROM culture c JOIN record r ON r.id=c.record_id
            WHERE c.record_id=NEW.record_id AND (
                c.culture_type IN ('agar','spawn','slant') OR
                (c.culture_type='liquid' AND lower(c.form) IN ('jar','syringe'))
            )
        ) AND NOT EXISTS (SELECT 1 FROM container c WHERE c.record_id=NEW.record_id)
        BEGIN SELECT RAISE(ABORT, 'Contamination incidents require an eligible physical record'); END
    """)
    op.execute("""
        CREATE TRIGGER contamination_incident_no_delete BEFORE DELETE ON contamination_incident
        WHEN NOT EXISTS (SELECT 1 FROM material_purge WHERE id=OLD.record_id)
        BEGIN SELECT RAISE(ABORT, 'Contamination history is retained'); END
    """)
    for table in ('contamination_incident_event',):
        for action in ('UPDATE', 'DELETE'):
            op.execute(f"""
                CREATE TRIGGER {table}_no_{action.lower()} BEFORE {action} ON {table}
                WHEN NOT EXISTS (SELECT 1 FROM material_purge WHERE id=OLD.record_id)
                BEGIN SELECT RAISE(ABORT, 'Contamination history is retained'); END
            """)


def downgrade():
    raise RuntimeError('Downgrade is not supported; use a validated recovery copy.')
