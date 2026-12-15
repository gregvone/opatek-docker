"""Keep a durable record of Windows label submissions and rendered copies."""

from alembic import op
import sqlalchemy as sa

revision = '0026_label_jobs'
down_revision = '0025_photo_metadata'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('label_link',
        sa.Column('record_id', sa.String(36), sa.ForeignKey('record.id'), primary_key=True),
        sa.Column('url', sa.String(), nullable=False),
    )
    op.create_table('label_job',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('request', sa.Text(), nullable=False),
        sa.Column('stock', sa.Text(), nullable=False),
        sa.Column('template_version', sa.Integer(), nullable=False),
        sa.Column('state', sa.String(), nullable=False),
        sa.Column('created_at', sa.String(), nullable=False),
        sa.Column('updated_at', sa.String(), nullable=False),
        sa.Column('windows_job_id', sa.Integer()),
        sa.Column('windows_status', sa.Integer()),
        sa.Column('message', sa.String()),
    )
    op.create_table('label_job_page',
        sa.Column('job_id', sa.String(36), sa.ForeignKey('label_job.id'), primary_key=True),
        sa.Column('sequence', sa.Integer(), primary_key=True),
        sa.Column('record_id', sa.String(36), sa.ForeignKey('record.id'), nullable=False),
        sa.Column('png', sa.LargeBinary(), nullable=False),
    )
    op.create_index('label_job_page_record', 'label_job_page', ['record_id'])


def downgrade():
    raise RuntimeError('Downgrade is not supported; use a validated recovery copy.')
