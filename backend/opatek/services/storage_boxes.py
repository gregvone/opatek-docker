"""Automatic room membership and room-level temperature settings."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, StrictInt

from opatek.persistence.database import StaleSetting
from opatek.services.cultures import CULTURE_ROWS

Box = Literal['dark-box', 'chill-box']
BOOM_STATES = ('ready', 'pinning', 'fruiting')

RECORDS = """
    SELECT id, code, revision, strain_id, strain_name, cover_id, archived_at, lifecycle,
           culture_type, form, syringe_content, remaining_ml, test_locked,last_observed_on,review_required,
           status_since
    FROM (""" + CULTURE_ROWS + """)
    UNION ALL
    SELECT r.id, COALESCE(c.container_code, r.code), r.revision, c.strain_id, s.title,
           (SELECT id FROM culture_photo WHERE culture_id=r.id AND is_cover=1),
           r.archived_at, c.lifecycle, 'container', '', NULL, NULL, 0,
           (SELECT MAX(observed_on) FROM culture_observation o WHERE o.culture_id=r.id),
           EXISTS (SELECT 1 FROM container_review WHERE container_id=r.id),
           COALESCE((SELECT MAX(recorded_at) FROM container_event e WHERE e.container_id=r.id AND e.action='lifecycle'
             AND e.new_value=c.lifecycle), r.created_at)
    FROM container c JOIN record r ON r.id=c.record_id JOIN record s ON s.id=c.strain_id
"""


class TemperatureChange(BaseModel):
    model_config = ConfigDict(extra='forbid')
    temperature_f: FiniteFloat | None
    revision: StrictInt = Field(ge=0)


def room_for(item):
    if item['archived_at'] is not None:
        return None
    kind, state, form = item['culture_type'], item['lifecycle'], item['form'].lower()
    if kind == 'container' and state in BOOM_STATES:
        return 'boom-room'
    if state == 'growing' and (
        kind in ('agar', 'container') or (kind == 'spawn' and form in ('jar', 'bag'))
        or (kind == 'liquid' and form == 'jar')
    ):
        return 'dark-box'
    if state == 'saved' and kind in ('slant', 'spores'):
        return 'chill-box'
    if state == 'ready' and (kind == 'agar' or (kind == 'liquid' and (
        form == 'jar' or (form == 'syringe' and item['remaining_ml'] != 0)
    ))):
        return 'chill-box'
    return None


def members(connection, room):
    rows = connection.exec_driver_sql(
        'SELECT * FROM (' + RECORDS + ') ORDER BY strain_name COLLATE NOCASE, code'
    ).mappings()
    keys = ('id', 'code', 'revision', 'strain_id', 'strain_name', 'cover_id', 'culture_type', 'form',
            'syringe_content', 'test_locked', 'lifecycle', 'last_observed_on', 'status_since', 'archived_at', 'review_required')
    return [{key: row[key] for key in keys} for row in rows if room_for(row) == room]


def overview(connection):
    rooms = {room: {'count': 0, 'temperature_f': None}
             for room in ('dark-box', 'boom-room', 'chill-box')}
    rows = connection.exec_driver_sql(
        'SELECT archived_at, lifecycle, culture_type, form, remaining_ml FROM (' + RECORDS + ')'
        ' WHERE archived_at IS NULL'
    ).mappings()
    for row in rows:
        room = room_for(row)
        if room:
            rooms[room]['count'] += 1
    for room, temperature in connection.exec_driver_sql(
        'SELECT room, temperature_f FROM storage_room_temperature'
    ):
        rooms[room]['temperature_f'] = temperature
    return rooms


def snapshot(database, box):
    with database.engine.connect() as connection:
        temperature = connection.exec_driver_sql(
            'SELECT temperature_f, revision FROM storage_room_temperature WHERE room=?', (box,)
        ).mappings().one()
        return {'items': members(connection, box), 'temperature': dict(temperature)}


def set_temperature(database, box, command):
    with database.write() as connection:
        updated = connection.exec_driver_sql("""
            UPDATE storage_room_temperature SET temperature_f=?, revision=revision+1
            WHERE room=? AND revision=?
        """, (command.temperature_f, box, command.revision))
        if not updated.rowcount:
            raise StaleSetting('The room temperature changed. Review the current setting and try again.')
    return {'temperature_f': command.temperature_f, 'revision': command.revision + 1}
