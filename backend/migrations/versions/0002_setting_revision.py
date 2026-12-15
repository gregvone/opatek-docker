"""Add optimistic concurrency revisions to persisted preferences."""
from alembic import op
import sqlalchemy as sa

revision = '0002_setting_revision'
down_revision = '0001_foundation'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('setting', sa.Column('revision', sa.Integer, nullable=False, server_default='1'))
    op.execute('CREATE TRIGGER setting_revision_insert BEFORE INSERT ON setting WHEN NEW.revision < 1 BEGIN SELECT RAISE(ABORT, "Setting revision must be positive"); END')
    op.execute('CREATE TRIGGER setting_revision_update BEFORE UPDATE ON setting WHEN NEW.revision < 1 BEGIN SELECT RAISE(ABORT, "Setting revision must be positive"); END')
    op.execute('CREATE TRIGGER record_identity_immutable BEFORE UPDATE OF id, code, kind ON record WHEN NEW.id != OLD.id OR NEW.code != OLD.code OR NEW.kind != OLD.kind BEGIN SELECT RAISE(ABORT, "Record identity is permanent"); END')


def downgrade():
    raise RuntimeError('Downgrade is not supported; use a validated recovery copy.')
