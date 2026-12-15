"""Persist explicit reminder decisions per record and triggering occurrence."""
from alembic import op
import sqlalchemy as sa

revision = '0010_reminders'
down_revision = '0009_reference_installations'
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        'reminder_state',
        sa.Column('culture_id', sa.String(36), sa.ForeignKey('culture.record_id', ondelete='RESTRICT'),
                  primary_key=True),
        sa.Column('kind', sa.String, primary_key=True),
        sa.Column('cause', sa.String(64), primary_key=True),
        sa.Column('action', sa.String, nullable=False),
        sa.Column('due_on', sa.String(10), nullable=False),
        sa.Column('until_on', sa.String(10)),
        sa.CheckConstraint("kind IN ('observation','confirmation')"),
        sa.CheckConstraint(
            "(action='snooze' AND until_on IS NOT NULL)"
            " OR (action='dismiss' AND kind='observation' AND until_on IS NOT NULL)"
            " OR (action='keep_growing' AND kind='confirmation' AND until_on IS NULL)"
        ),
    )


def downgrade():
    raise RuntimeError('Downgrade is not supported; use a validated recovery copy.')
