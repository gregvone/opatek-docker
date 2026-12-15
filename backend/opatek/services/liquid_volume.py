"""Measured liquid volumes and atomic, per-item withdrawals."""
from decimal import Decimal
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from opatek.persistence.database import StaleSetting
from opatek.services.collection import stamp

Milliliters = Annotated[Decimal, Field(ge=0, le=100000, max_digits=9, decimal_places=3)]


def microliters(value):
    return int(value * 1000) if value is not None else None


def validate_volume(form, capacity, remaining):
    if remaining is None:
        raise StaleSetting('Enter the measured liquid volume in mL.')
    if form == 'jar' and (capacity is None or capacity <= 0):
        raise StaleSetting('Enter the jar capacity in mL.')
    if capacity is not None and (capacity <= 0 or remaining > capacity):
        raise StaleSetting('The liquid volume must fit within the container capacity.')


def insert_volume(connection, identifier, capacity, remaining):
    connection.exec_driver_sql('INSERT INTO liquid_volume VALUES (?,?,?)',
                               (identifier, capacity, remaining))


def draw(connection, source_id, registration_id, per_item, quantity, now):
    if not per_item or per_item <= 0:
        raise StaleSetting('Enter a positive amount per destination in mL.')
    total = per_item * quantity
    if not _debit_volume(connection, source_id, total):
        raise StaleSetting('The source needs a recorded volume and enough liquid for every destination.')
    connection.exec_driver_sql('INSERT INTO liquid_draw VALUES (?,?,?,?)',
                               (registration_id, source_id, per_item, quantity))
    connection.exec_driver_sql('UPDATE record SET revision=revision+1, updated_at=? WHERE id=?',
                               (now, source_id))


def _debit_volume(connection, identifier, total):
    changed = connection.execute(text("""
        UPDATE liquid_volume SET remaining_ul=remaining_ul-:total
        WHERE culture_id=:id AND remaining_ul>=:total
    """), {'id': identifier, 'total': total})
    return changed.rowcount == 1


class RecordSyringeUsage(BaseModel):
    model_config = ConfigDict(extra='forbid')
    request_id: UUID
    revision: int = Field(strict=True, ge=1)
    used_ml: Milliliters = Field(gt=0)


def record_syringe_usage(connection, item, command):
    command = RecordSyringeUsage.model_validate(command)
    request_id = str(command.request_id)
    used = microliters(command.used_ml)
    saved = connection.exec_driver_sql(
        'SELECT culture_id, revision, used_ul FROM syringe_usage WHERE id=?', (request_id,),
    ).first()
    revision = command.revision + 1
    if saved is not None:
        if tuple(saved) != (item['id'], revision, used):
            raise StaleSetting('This syringe usage request was already used with different values.')
        return
    if not item['syringe_content'] or item['archived_at'] or item['lifecycle'] != 'ready':
        raise StaleSetting('Open a current Ready syringe to record usage.')
    if item['revision'] != command.revision:
        raise StaleSetting('This syringe changed. Reload its details before recording usage.')
    if not _debit_volume(connection, item['id'], used):
        raise StaleSetting('Enter an amount within the syringe’s measured remaining volume.')
    now = stamp()
    connection.exec_driver_sql(
        'INSERT INTO syringe_usage (id, culture_id, revision, used_ul, recorded_at) VALUES (?,?,?,?,?)',
        (request_id, item['id'], revision, used, now),
    )
    connection.exec_driver_sql('UPDATE record SET revision=?, updated_at=? WHERE id=?',
                               (revision, now, item['id']))


class MeasureVolume(BaseModel):
    model_config = ConfigDict(extra='forbid')
    revision: int = Field(strict=True, ge=1)
    capacity_ml: Milliliters | None = None
    remaining_ml: Milliliters


def measure(connection, item, command):
    command = MeasureVolume.model_validate(command)
    if item['archived_at'] or item['culture_type'] != 'liquid':
        raise StaleSetting('Open an active liquid culture record to measure its volume.')
    if item['revision'] != command.revision:
        raise StaleSetting('This liquid culture changed. Reload its details before measuring again.')
    if item['syringe_content'] and (item['remaining_ml'] is not None or item['lifecycle'] != 'ready'):
        raise StaleSetting('Record usage on a measured syringe. Receive or draw a separate replacement.')
    capacity, remaining = microliters(command.capacity_ml), microliters(command.remaining_ml)
    validate_volume(item['form'].casefold(), capacity, remaining)
    now = stamp()
    revision = command.revision + 1
    connection.exec_driver_sql("""
        INSERT INTO liquid_volume VALUES (?,?,?)
        ON CONFLICT(culture_id) DO UPDATE SET capacity_ul=excluded.capacity_ul, remaining_ul=excluded.remaining_ul
    """, (item['id'], capacity, remaining))
    connection.exec_driver_sql('INSERT INTO liquid_measurement VALUES (?,?,?,?,?)',
                               (item['id'], revision, capacity, remaining, now))
    connection.exec_driver_sql('UPDATE record SET revision=?, updated_at=? WHERE id=?',
                               (revision, now, item['id']))
