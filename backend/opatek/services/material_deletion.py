"""Permanently remove one material record and its owned data."""
import json
from contextlib import suppress

from pydantic import Field

from opatek.persistence.backup import BackupError, culture_original_name, no_link
from opatek.persistence.database import StaleSetting
from opatek.services.collection import stamp
from opatek.services.culture_photos import _media_folder
from opatek.services.cultures import ConfirmedChange, _get
from opatek.services.material_workflow import fingerprint


class DeleteMaterial(ConfirmedChange):
    preview: str = Field(pattern=r'^[0-9a-f]{64}$')


def delete_preview(connection, identifier):
    item = _get(connection, identifier)
    if item['culture_type'] != 'agar' and not (
        item['culture_type'] == 'liquid' and item['form'].casefold() in ('jar', 'syringe')
    ):
        raise StaleSetting('Permanent deletion is available for LC jars, syringes, and agar plates.')
    descendants = [dict(row) for row in connection.exec_driver_sql('''
        SELECT r.id, r.code, r.title AS name FROM material_lineage l
        JOIN record r ON r.id=l.child_id WHERE l.source_id=? ORDER BY r.code, r.id
    ''', (identifier,)).mappings()]
    return {'children': descendants, 'revision': item['revision'],
            'preview': fingerprint([identifier, item['revision'], descendants])}


def cleanup_pending_media(database):
    with database.write() as connection:
        pending = connection.exec_driver_sql('SELECT id, mime FROM pending_material_media').all()
        failed = False
        for photo_id, mime in pending:
            try:
                for relative in (culture_original_name(photo_id, mime), f'media/thumbnails/{photo_id}.jpg'):
                    path = database.root / relative
                    with suppress(FileNotFoundError):
                        _media_folder(database.root, path.parent.name)
                        no_link(path)
                        path.unlink(missing_ok=True)
            except (OSError, BackupError):
                failed = True
                continue
            connection.exec_driver_sql('DELETE FROM pending_material_media WHERE id=?', (photo_id,))
    return failed


def _remove_labels(connection, identifier):
    jobs = connection.exec_driver_sql('''
        SELECT j.id, j.request FROM label_job j JOIN label_job_page p ON p.job_id=j.id WHERE p.record_id=?
    ''', (identifier,)).all()
    connection.exec_driver_sql('DELETE FROM label_job_page WHERE record_id=?', (identifier,))
    connection.exec_driver_sql('DELETE FROM label_link WHERE record_id=?', (identifier,))
    for job, request_json in jobs:
        request = json.loads(request_json)
        request['record_ids'] = [record for record in request['record_ids'] if record != identifier]
        if not request['record_ids']:
            request.update(reason='', previous_job=None, preview_hash=None)
        connection.exec_driver_sql('UPDATE label_job SET request=? WHERE id=?', (json.dumps(request), job))


def _remove_record(connection, item, descendants):
    identifier = item['id']
    args = (identifier,)
    now = stamp()
    for child in descendants:
        connection.exec_driver_sql('''
            INSERT INTO deleted_material_source VALUES (?, 1)
            ON CONFLICT(child_id) DO UPDATE SET source_count=source_count+1
        ''', (child['id'],))
        connection.exec_driver_sql('UPDATE record SET revision=revision+1, updated_at=? WHERE id=?', (now, child['id']))
        connection.exec_driver_sql('''
            UPDATE culture SET origin='Source deleted' WHERE record_id=? AND origin IN (?, ?)
        ''', (child['id'], 'Created from ' + item['code'], 'Contamination test from ' + item['code']))

    connection.exec_driver_sql('''
        UPDATE culture_registration SET had_deleted_dependents=1 WHERE id IN (
            SELECT c.registration_id FROM culture_lineage l
            JOIN culture c ON c.record_id=l.source_id WHERE l.child_id=?
        )
    ''', args)
    connection.exec_driver_sql('INSERT INTO material_purge VALUES (?)', args)
    connection.exec_driver_sql('DELETE FROM contamination_incident_event WHERE record_id=?', args)
    connection.exec_driver_sql('DELETE FROM contamination_incident WHERE record_id=?', args)
    connection.exec_driver_sql('DELETE FROM culture_lineage WHERE source_id=? OR child_id=?', args * 2)
    connection.exec_driver_sql('DELETE FROM container_lineage WHERE source_id=?', args)
    connection.exec_driver_sql('DELETE FROM material_purge WHERE id=?', args)

    connection.exec_driver_sql('''
        INSERT OR IGNORE INTO pending_material_media SELECT id, COALESCE(original_mime,mime) FROM culture_photo WHERE culture_id=?
        UNION SELECT id, mime FROM deleted_photo WHERE record_id=?
    ''', args * 2)
    connection.exec_driver_sql('''
        UPDATE container_harvest SET photo_id=NULL WHERE photo_id IN (SELECT id FROM culture_photo WHERE culture_id=?)
    ''', args)
    for table, column in (
        ('culture_photo', 'culture_id'), ('deleted_photo', 'record_id'), ('culture_observation', 'culture_id'),
        ('culture_event', 'culture_id'), ('reminder_state', 'culture_id'), ('syringe_usage', 'culture_id'),
        ('liquid_measurement', 'culture_id'), ('liquid_draw', 'source_id'), ('liquid_volume', 'culture_id'),
        ('box_placement', 'record_id'),
    ):
        connection.exec_driver_sql(f'DELETE FROM {table} WHERE {column}=?', args)
    connection.exec_driver_sql("""
        DELETE FROM setting WHERE key=? AND namespace IN ('reminder_override', 'material_alert_override')
    """, args)
    _remove_labels(connection, identifier)
    connection.exec_driver_sql('''
        UPDATE culture_registration SET had_material_deleted=1 WHERE id=(SELECT registration_id FROM culture WHERE record_id=?)
    ''', args)
    connection.exec_driver_sql('DELETE FROM culture WHERE record_id=?', args)
    connection.exec_driver_sql('DELETE FROM record WHERE id=?', args)


def delete_material(database, identifier, command):
    with database.write() as connection:
        if connection.exec_driver_sql('SELECT 1 FROM record WHERE id=?', (identifier,)).first():
            current = delete_preview(connection, identifier)
            if command.revision != current['revision'] or command.preview != current['preview']:
                raise StaleSetting('The culture or its descendants changed. Review deletion again.')
            _remove_record(connection, _get(connection, identifier), current['children'])
    return {'deleted': True, 'media_cleanup_pending': cleanup_pending_media(database)}
