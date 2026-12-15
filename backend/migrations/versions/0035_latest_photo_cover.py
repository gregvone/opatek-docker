"""Make the newest uploaded record photo the automatic cover."""

from alembic import op
import sqlalchemy as sa


revision = '0035_latest_photo_cover'
down_revision = '0034_event_photos_heif'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('culture_photo', sa.Column('manual_cover', sa.Boolean(), nullable=False,
                                             server_default=sa.false()))
    # Existing covers that are older than another attachment were explicitly
    # selected; retain those choices when automatic newest-photo selection starts.
    op.execute('''
        UPDATE culture_photo SET manual_cover=1
        WHERE is_cover=1 AND EXISTS (
            SELECT 1 FROM culture_photo newer
            WHERE newer.culture_id=culture_photo.culture_id
              AND (newer.imported_at > culture_photo.imported_at OR
                   (newer.imported_at = culture_photo.imported_at AND newer.id > culture_photo.id))
        )
    ''')


def downgrade():
    raise RuntimeError('Downgrade is not supported; use a validated recovery copy.')
