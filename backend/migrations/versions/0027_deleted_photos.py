"""Reserve deleted photo IDs so an upload retry cannot restore an attachment."""

from alembic import op
import sqlalchemy as sa

revision = '0027_deleted_photos'
down_revision = '0026_label_jobs'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('deleted_photo',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('record_id', sa.String(36), sa.ForeignKey('record.id'), nullable=False),
        sa.Column('mime', sa.String(), nullable=False),
    )
