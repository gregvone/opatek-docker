"""Attach photos to saved grow events and retain their original image MIME."""

from alembic import op

revision = '0034_event_photos_heif'
down_revision = '0033_lineage_corrections'
branch_labels = None
depends_on = None


def upgrade():
    # SQLite permits nullable REFERENCES columns through ALTER TABLE ADD COLUMN,
    # but Alembic's generic add_column emits a separate unsupported ADD CONSTRAINT.
    op.execute('ALTER TABLE culture_photo ADD COLUMN flush_id VARCHAR(36) REFERENCES flush(id) ON DELETE RESTRICT')
    op.execute('ALTER TABLE culture_photo ADD COLUMN harvest_id VARCHAR(36) REFERENCES harvest(id) ON DELETE RESTRICT')
    op.execute('ALTER TABLE culture_photo ADD COLUMN original_mime VARCHAR')
    op.execute('UPDATE culture_photo SET original_mime=mime WHERE original_mime IS NULL')
    op.execute('''
        CREATE TRIGGER culture_photo_event_owner_insert BEFORE INSERT ON culture_photo
        WHEN (NEW.flush_id IS NOT NULL AND NEW.harvest_id IS NOT NULL)
          OR ((NEW.flush_id IS NOT NULL OR NEW.harvest_id IS NOT NULL) AND NEW.observation_id IS NOT NULL)
          OR (NEW.flush_id IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM flush WHERE id=NEW.flush_id AND container_id=NEW.culture_id))
          OR (NEW.harvest_id IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM harvest h JOIN flush f ON f.id=h.flush_id
                WHERE h.id=NEW.harvest_id AND f.container_id=NEW.culture_id))
        BEGIN SELECT RAISE(ABORT, 'Photo event must belong to its container'); END
    ''')
    op.execute('''
        CREATE TRIGGER culture_photo_event_owner_update BEFORE UPDATE OF culture_id, observation_id, flush_id, harvest_id ON culture_photo
        WHEN (NEW.flush_id IS NOT NULL AND NEW.harvest_id IS NOT NULL)
          OR ((NEW.flush_id IS NOT NULL OR NEW.harvest_id IS NOT NULL) AND NEW.observation_id IS NOT NULL)
          OR (NEW.flush_id IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM flush WHERE id=NEW.flush_id AND container_id=NEW.culture_id))
          OR (NEW.harvest_id IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM harvest h JOIN flush f ON f.id=h.flush_id
                WHERE h.id=NEW.harvest_id AND f.container_id=NEW.culture_id))
        BEGIN SELECT RAISE(ABORT, 'Photo event must belong to its container'); END
    ''')
    op.create_index('ix_photo_flush', 'culture_photo', ['flush_id'])
    op.create_index('ix_photo_harvest', 'culture_photo', ['harvest_id'])


def downgrade():
    raise RuntimeError('Downgrade is not supported; use a validated recovery copy.')
