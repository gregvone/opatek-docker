"""Support editable, numbered harvest history without discarding legacy records."""
from alembic import op
import sqlalchemy as sa

revision = '0040_harvest_history'
down_revision = '0039_generic_spool_job_ids'
branch_labels = depends_on = None


def upgrade():
    op.add_column('harvest', sa.Column('deleted_at', sa.String()))
    op.execute('DROP TRIGGER IF EXISTS harvest_no_update')
    op.execute('DROP TRIGGER IF EXISTS harvest_no_delete')
    op.create_table(
        'harvest_number',
        sa.Column('harvest_id', sa.String(36), sa.ForeignKey('harvest.id'), primary_key=True),
        sa.Column('container_id', sa.String(36), sa.ForeignKey('container.record_id'), nullable=False),
        sa.Column('number', sa.Integer, nullable=False),
        sa.CheckConstraint('number > 0'),
    )
    op.create_index('ix_harvest_number_container', 'harvest_number', ['container_id', 'number'])
    # Existing corrections share the original harvest number. Allocate numbers
    # to root measurements in their original chronological order.
    bind = op.get_bind()
    roots = bind.execute(sa.text("""
        SELECT h.id, f.container_id FROM harvest h JOIN flush f ON f.id=h.flush_id
        WHERE h.correction_of IS NULL ORDER BY f.container_id, h.occurred_on, h.recorded_at, h.id
    """)).all()
    next_by_container = {}
    numbers = {}
    for harvest_id, container_id in roots:
        next_by_container[container_id] = next_by_container.get(container_id, 0) + 1
        numbers[harvest_id] = next_by_container[container_id]
    children = bind.execute(sa.text("""
        SELECT h.id, h.correction_of, f.container_id FROM harvest h
        JOIN flush f ON f.id=h.flush_id WHERE h.correction_of IS NOT NULL
    """)).all()
    for harvest_id, parent_id, container_id in children:
        parent = parent_id
        while parent not in numbers:
            row = bind.execute(sa.text('SELECT correction_of FROM harvest WHERE id=:id'), {'id': parent}).first()
            if not row or row[0] is None:
                break
            parent = row[0]
        if parent in numbers:
            numbers[harvest_id] = numbers[parent]
    for harvest_id, number in numbers.items():
        row = bind.execute(sa.text('SELECT container_id FROM flush JOIN harvest ON harvest.flush_id=flush.id WHERE harvest.id=:id'), {'id': harvest_id}).first()
        bind.execute(sa.text('INSERT INTO harvest_number (harvest_id, container_id, number) VALUES (:id,:container,:number)'),
                     {'id': harvest_id, 'container': row[0], 'number': number})


def downgrade():
    raise RuntimeError('Downgrade is not supported; use a validated recovery copy.')
