"""Time-aligned analytics and CSV for recorded Boom Room conditions."""
import csv
import math
from datetime import date, datetime, timedelta, timezone
from io import StringIO

from opatek.persistence.database import StaleSetting

DAY = 86_400_000
METRICS = ('temperature_c', 'humidity', 'controller_vpd_kpa', 'air_vpd_kpa')
ROLES = ('fan', 'humidifier')

READING_VALUES = """
    r.recorded_at, r.controller_id, r.temperature_c, r.humidity, r.controller_vpd_kpa,
    f.port AS fan_port, f.online AS fan_online, f.running AS fan_running, f.level AS fan_level,
    h.port AS humidifier_port, h.online AS humidifier_online,
    h.running AS humidifier_running, h.level AS humidifier_level
"""
READING_SOURCE = """
    FROM room_reading r
    LEFT JOIN room_equipment_reading f ON f.recorded_at=r.recorded_at AND f.role='fan'
    LEFT JOIN room_equipment_reading h ON h.recorded_at=r.recorded_at AND h.role='humidifier'
"""
CURRENT_HARVEST = """
    NOT EXISTS (SELECT 1 FROM harvest correction WHERE correction.correction_of=h.id)
"""


def midnight(day):
    return int(datetime.combine(day, datetime.min.time()).timestamp() * 1000)


def local_date(timestamp):
    return datetime.fromtimestamp(timestamp / 1000).date()


def period(connection, container, flush_id, start, end, now):
    if flush_id:
        flush = connection.exec_driver_sql("""
            SELECT f.started_on,
                   (SELECT MAX(h.occurred_on) FROM harvest h WHERE h.flush_id=f.id AND
        """ + CURRENT_HARVEST + """) AS last_harvest
            FROM flush f WHERE f.container_id=? AND f.id=?
        """, (container, flush_id)).first()
        if flush is None:
            raise KeyError('Flush not found on this container.')
        start = midnight(date.fromisoformat(flush.started_on))
        end = min(end, now) if end is not None else now
        if flush.last_harvest:
            end = min(end, midnight(date.fromisoformat(flush.last_harvest) + timedelta(days=1)))
        if end < 0:
            raise StaleSetting('Choose a valid reading period.')
        return min(start, end), end
    end = now if end is None else min(end, now)
    start = max(0, end - DAY) if start is None else start
    if not 0 <= start <= end or end - start > 31 * DAY:
        raise StaleSetting('Choose a date range of up to 31 days or select a flush.')
    return start, end


def with_air_vpd(row):
    sample = dict(row)
    celsius = sample['temperature_c']
    humidity = sample['humidity']
    # Saturation vapor pressure at the measured air temperature, in kPa.
    # FAO-56, chapter 3, equation 11.
    sample['air_vpd_kpa'] = round(0.6108 * math.exp(17.27 * celsius / (celsius + 237.3)) * (1 - humidity / 100), 4)
    return sample


def last_reading(connection, controller_id=None):
    row = connection.exec_driver_sql('SELECT ' + READING_VALUES + ', r.gap_before ' + READING_SOURCE +
                                     ' WHERE (? IS NULL OR r.controller_id=?)'
                                     ' ORDER BY r.recorded_at DESC LIMIT 1',
                                     (controller_id, controller_id)).mappings().first()
    return with_air_vpd(row) if row else None


def placements(connection, container, start, end):
    if not container:
        return [(start, end)]
    rows = connection.exec_driver_sql("""
        SELECT MAX(entered_at, ?) AS starts, MIN(COALESCE(left_at, ?), ?) AS ends
        FROM room_placement WHERE container_id=? AND entered_at<=? AND (left_at IS NULL OR left_at>?)
        ORDER BY entered_at, id
    """, (start, end, end, container, end, start))
    merged = []
    for left, right in rows:
        if merged and merged[-1][1] >= left:
            merged[-1] = (merged[-1][0], max(merged[-1][1], right))
        else:
            merged.append((left, right))
    return merged


def readings(connection, container, start, end):
    rows = connection.exec_driver_sql('SELECT ' + READING_VALUES + ', placement.rack, r.gap_before ' + READING_SOURCE + """
        LEFT JOIN room_placement placement ON placement.container_id=? AND placement.entered_at<=r.recorded_at
          AND (placement.left_at IS NULL OR placement.left_at>r.recorded_at)
        WHERE r.recorded_at BETWEEN ? AND ? AND (? IS NULL OR placement.id IS NOT NULL)
        ORDER BY r.recorded_at
    """, (container, start, end, container)).mappings()
    samples = [with_air_vpd(row) for row in rows]
    if container:
        windows = iter(placements(connection, container, start, end))
        window = next(windows, None)
        previous_window = None
        for sample in samples:
            while window and sample['recorded_at'] > window[1]:
                window = next(windows, None)
            if window != previous_window:
                sample['gap_before'] = 1
            previous_window = window
    return samples


def events(connection, container, flush_id, start, end):
    first_day, last_day = local_date(start).isoformat(), local_date(end).isoformat()
    rows = connection.exec_driver_sql("""
        WITH periods AS (
            SELECT f.id, f.sequence, f.started_on, r.id AS grow_id,
                   COALESCE(c.container_code, r.code) AS container_code
            FROM flush f JOIN container c ON c.record_id=f.container_id JOIN record r ON r.id=c.record_id
            WHERE (? IS NULL OR f.container_id=?) AND (? IS NULL OR f.id=?)
              AND (? IS NOT NULL OR EXISTS (SELECT 1 FROM room_placement p WHERE p.container_id=f.container_id
                          AND p.entered_at<=? AND (p.left_at IS NULL OR p.left_at>=?)))
        )
        SELECT 'flush' AS kind, started_on AS event_date, sequence, grow_id, container_code,
               NULL AS wet_mg, NULL AS dry_mg
        FROM periods WHERE started_on BETWEEN ? AND ?
        UNION ALL
        SELECT 'harvest', h.occurred_on, f.sequence, f.grow_id, f.container_code, h.fresh_mg, h.dry_mg
        FROM periods f JOIN harvest h ON h.flush_id=f.id WHERE h.occurred_on BETWEEN ? AND ? AND
    """ + CURRENT_HARVEST + ' ORDER BY event_date, kind, container_code, sequence',
        (container, container, flush_id, flush_id, container, end, start, first_day, last_day,
         first_day, last_day)).mappings()
    return [{**dict(row), 'date_at': max(start, midnight(date.fromisoformat(row.event_date)))} for row in rows]


def summary(connection, container, start, end, samples, events):
    placed = sum(right - left for left, right in placements(connection, container, start, end))
    metrics = {}
    for metric in METRICS:
        values = [sample[metric] for sample in samples if sample[metric] is not None]
        metrics[metric] = {'count': len(values), 'minimum': min(values), 'maximum': max(values),
                           'average': sum(values) / len(values)} if values else None
    covered = 0
    equipment = {role: {'covered_ms': 0, 'running_ms': 0} for role in ROLES}
    for previous, current in zip(samples, samples[1:]):
        if current['gap_before']:
            continue
        duration = current['recorded_at'] - previous['recorded_at']
        covered += duration
        for role in ROLES:
            state = role + '_running'
            port = role + '_port'
            if previous[state] is not None and current[state] is not None and previous[port] == current[port]:
                equipment[role]['covered_ms'] += duration
                if previous[state] == 1:
                    equipment[role]['running_ms'] += duration
    weights = {}
    for key in ('wet_mg', 'dry_mg'):
        measured = [event[key] for event in events if event[key] is not None]
        weights[key] = sum(measured) if measured else None
    return {'samples': len(samples), 'placed_ms': placed, 'covered_ms': min(covered, placed),
            'equipment': equipment, 'metrics': metrics, 'weights': weights}


def chart_points(samples):
    if len(samples) <= 3000:
        return samples
    stride = math.ceil(len(samples) / 1500)
    points = [samples[0]]
    for offset in range(1, len(samples), stride):
        batch = samples[offset:offset + stride]
        before = points[-1]
        point = batch[-1]
        # Preserve a visible break when an unsampled interval contained missing data.
        gap = any(sample['gap_before'] for sample in batch)
        result = {**point, 'gap_before': int(gap)}
        if any(sample['controller_vpd_kpa'] is None for sample in batch):
            result['controller_vpd_gap'] = True
        for role in ROLES:
            for field in ('level', 'running'):
                name = role + '_' + field
                if any(sample[name] is None for sample in batch) or before[role + '_port'] != point[role + '_port']:
                    result[role + '_gap'] = True
        points.append(result)
    return points


def export_csv(database, container, flush_id, start, end, now):
    with database.engine.connect() as connection:
        start, end = period(connection, container, flush_id, start, end, now)
        samples = readings(connection, container, start, end)
        timeline = events(connection, container, flush_id, start, end)
    output = StringIO(newline='')
    fields = ['kind', 'timestamp_utc', 'event_date_local', 'grow_id', 'container_code', 'flush_number',
              'rack', 'controller_id', *METRICS, 'gap_before',
              *(role + '_' + field for role in ROLES for field in ('port', 'online', 'running', 'level')),
              'wet_grams', 'dry_grams']
    writer = csv.DictWriter(output, fieldnames=fields, extrasaction='ignore')
    writer.writeheader()
    for sample in samples:
        timestamp = datetime.fromtimestamp(sample['recorded_at'] / 1000, timezone.utc)
        # Controller ID is usually numeric. Guard unusual vendor identifiers opened in spreadsheets.
        controller = sample['controller_id']
        if controller.lstrip().startswith(('=', '+', '-', '@')):
            controller = "'" + controller
        writer.writerow({**sample, 'kind': 'reading', 'controller_id': controller,
                         'grow_id': container, 'timestamp_utc': timestamp.isoformat()})
    for event in timeline:
        writer.writerow({**event, 'event_date_local': event['event_date'], 'flush_number': event['sequence'],
                         'wet_grams': event['wet_mg'] / 1000 if event['wet_mg'] is not None else None,
                         'dry_grams': event['dry_mg'] / 1000 if event['dry_mg'] is not None else None})
    return output.getvalue()
