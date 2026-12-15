"""Boom Room membership history and environmental readings."""
import time
from opatek.services import room_analysis, storage_boxes


def now_ms():
    return time.time_ns() // 1_000_000


CONTAINERS = """
    SELECT r.id, COALESCE(c.container_code, r.code) AS code, r.title AS name,
           c.lifecycle, r.archived_at, s.title AS strain_name,
           (SELECT id FROM culture_photo WHERE culture_id=r.id AND is_cover=1) AS cover_id
    FROM container c JOIN record r ON r.id=c.record_id JOIN record s ON s.id=c.strain_id
"""


def sync_membership(connection, container_id, lifecycle, archived):
    if not archived and lifecycle in storage_boxes.BOOM_STATES:
        connection.exec_driver_sql("""
            INSERT INTO room_placement (container_id, entered_at)
            SELECT ?, ? WHERE NOT EXISTS (
                SELECT 1 FROM room_placement WHERE container_id=? AND left_at IS NULL
            )
        """, (container_id, now_ms(), container_id))
    else:
        connection.exec_driver_sql("""
            UPDATE room_placement SET left_at=MAX(entered_at, ?)
            WHERE container_id=? AND left_at IS NULL
        """, (now_ms(), container_id))


def save_reading(database, controller_id, temperature, humidity, interval, interrupted, *,
                 controller_vpd=None, equipment=()):
    with database.write() as connection:
        previous = connection.exec_driver_sql(
            'SELECT recorded_at, controller_id FROM room_reading ORDER BY recorded_at DESC LIMIT 1'
        ).first()
        at = now_ms()
        if previous and at <= previous.recorded_at:
            return
        gap = bool(previous and (
            interrupted or previous.controller_id != controller_id or at - previous.recorded_at > interval * 1500
        ))
        connection.exec_driver_sql("""
            INSERT INTO room_reading (recorded_at, controller_id, temperature_c, humidity, gap_before, controller_vpd_kpa)
            VALUES (?,?,?,?,?,?)
        """, (at, controller_id, temperature, humidity, int(gap), controller_vpd))
        if equipment:
            connection.exec_driver_sql('INSERT INTO room_equipment_reading VALUES (?,?,?,?,?,?)',
                                       [(at, *reading) for reading in equipment])


def snapshot(database, container_id=None, start=None, end=None, flush_id=None):
    with database.engine.connect() as connection:
        last = room_analysis.last_reading(connection)
        items = storage_boxes.members(connection, 'boom-room') if container_id is None else []
        start, end = room_analysis.period(connection, container_id, flush_id, start, end, now_ms())
        readings = room_analysis.readings(connection, container_id, start, end)
        events = room_analysis.events(connection, container_id, flush_id, start, end)
        summary = room_analysis.summary(connection, container_id, start, end, readings, events)
        history = connection.exec_driver_sql("""
            SELECT p.id, p.rack, p.entered_at, p.left_at, c.id AS container_id, c.code, c.name
            FROM room_placement p JOIN (""" + CONTAINERS + """) c ON c.id=p.container_id
            WHERE (? IS NULL OR p.container_id=?) ORDER BY p.entered_at DESC, p.id DESC LIMIT 100
        """, (container_id, container_id)).mappings().all()
        return {'last': last, 'items': items, 'readings': room_analysis.chart_points(readings),
                'events': events, 'summary': summary, 'history': [dict(row) for row in history],
                'start': start, 'end': end}
