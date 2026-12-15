"""Explicit contamination decisions and transactional LC test registration."""
import hashlib
import json
from datetime import date
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field

from opatek.persistence.database import StaleSetting
from opatek.services.collection import stamp
from opatek.services.contamination_incidents import resolve_for_contaminated_discard
from opatek.services.contamination import direct_candidates, flag_descendants
from opatek.services.cultures import (
    ConfirmedChange, _check_revision, _details, _get, _insert_culture, _record_change,
    can_discard, discard_culture,
)
from opatek.services.lineage import SourceLink, insert_edge


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


class DiscardCommand(ConfirmedChange):
    preview: str = Field(pattern=r'^[0-9a-f]{64}$')
    children: set[UUID] = Field(default_factory=set)
    reason: Literal['contaminated', 'accidental_damage', 'other']
    observed_on: date | None = None
    note: str = Field(default='', max_length=10000)


def discard_preview(connection, identifier):
    item = _get(connection, identifier)
    if not can_discard(item) or (item['archived_at'] and not item['review_required']):
        raise StaleSetting('This culture is unavailable for discard.')
    children = direct_candidates(connection, identifier)
    return {'children': children, 'revision': item['revision'],
            'preview': fingerprint([identifier, item['revision'], children])}


def discard(database, identifier, command):
    command = DiscardCommand.model_validate(command)
    if command.reason == 'contaminated' and command.observed_on is None:
        raise ValueError('Enter the date contamination was observed.')
    with database.write() as connection:
        preview = discard_preview(connection, identifier)
        selected = {str(child) for child in command.children}
        if command.reason != 'contaminated' and selected:
            raise StaleSetting('Only a contaminated discard can include affected descendants.')
        children = {child['id'] for child in preview['children']}
        if command.revision != preview['revision'] or command.preview != preview['preview'] or not selected <= children:
            raise StaleSetting('The culture or its direct descendants changed. Review the discard again.')
        now = stamp()
        source = _get(connection, identifier)
        discard_culture(connection, source, now, command.reason, command.note)
        if command.reason == 'contaminated':
            resolve_for_contaminated_discard(connection, identifier, source['lifecycle'],
                command.observed_on.isoformat(), command.note, now)
        for child in sorted(selected):
            child_record = _get(connection, child)
            discard_culture(connection, child_record, now, command.reason, command.note)
            resolve_for_contaminated_discard(connection, child, child_record['lifecycle'],
                command.observed_on.isoformat(), command.note, now)
        if command.reason == 'contaminated':
            flag_descendants(connection, identifier, now)
        return _details(connection, identifier)


def clear_review(database, identifier, command):
    with database.write() as connection:
        item = _get(connection, identifier)
        _check_revision(item, command.revision)
        if not item['review_required']:
            raise StaleSetting('This culture no longer requires review.')
        connection.exec_driver_sql('DELETE FROM culture_review WHERE culture_id=?', (identifier,))
        connection.exec_driver_sql('UPDATE record SET revision=revision+1, updated_at=? WHERE id=?', (stamp(), identifier))
        return _details(connection, identifier)


class StartTest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    request_id: UUID
    revision: int = Field(strict=True, ge=1)
    acquired_on: date
    plate_count: int = Field(strict=True, ge=1, le=100)


def _test_records(connection, batch_id):
    ids = connection.exec_driver_sql('''
        SELECT p.culture_id FROM culture_test_plate p JOIN record r ON r.id=p.culture_id
        WHERE p.batch_id=? ORDER BY r.code
    ''', (batch_id,)).scalars().all()
    return [_get(connection, identifier) for identifier in ids]


def start_test(database, identifier, command):
    batch_id = str(command.request_id)
    payload = command.model_dump(mode='json', exclude={'request_id', 'revision'})
    signature = fingerprint([identifier, payload])
    with database.write() as connection:
        jar = _get(connection, identifier)
        saved = connection.exec_driver_sql('''
            SELECT r.payload_hash FROM culture_registration r
            JOIN culture_test_batch b ON b.id=r.id WHERE b.id=?
        ''', (batch_id,)).scalar_one_or_none()
        if saved is not None:
            if saved != signature:
                raise StaleSetting('This test request already belongs to a different test.')
            return {'source': _details(connection, identifier), 'items': _test_records(connection, batch_id)}
        _check_revision(jar, command.revision)
        if ((jar['culture_type'], jar['form'].casefold()) != ('liquid', 'jar')
                or jar['archived_at'] or jar['review_required']
                or (jar['lifecycle'] not in ('growing', 'ready') and not jar['needs_retest'])):
            raise StaleSetting('Choose an active Growing or Ready LC jar, or a jar that needs a retest.')
        if connection.exec_driver_sql('SELECT archived_at FROM record WHERE id=?', (jar['strain_id'],)).scalar_one():
            raise StaleSetting('Choose a jar with an unarchived strain.')
        now = stamp()
        connection.exec_driver_sql('''
            INSERT INTO culture_registration (id, payload_hash, recorded_at) VALUES (?, ?, ?)
        ''', (batch_id, signature, now))
        connection.exec_driver_sql("""
            UPDATE jar_contamination_test SET outcome='retested' WHERE jar_id=? AND outcome IS NULL
        """, (identifier,))
        connection.exec_driver_sql('''
            INSERT INTO culture_test_batch (id, plate_count) VALUES (?, ?)
        ''', (batch_id, command.plate_count))
        connection.exec_driver_sql('''
            INSERT INTO jar_contamination_test (batch_id, jar_id) VALUES (?, ?)
        ''', (batch_id, identifier))
        common = {'strain_id': jar['strain_id'], 'acquired_on': command.acquired_on.isoformat(),
                  'origin': 'Contamination test from ' + jar['code'], 'supplier': '', 'location': '',
                  'notes': '', 'now': now}
        source = SourceLink(source_id=identifier, certainty='confirmed')
        for _ in range(command.plate_count):
            plate = _insert_culture(connection, {**common, 'registration_id': batch_id,
                'name': 'Contamination test plate', 'culture_type': 'agar', 'form': 'Plate',
                'lifecycle': 'growing', 'syringe_content': None})
            connection.exec_driver_sql('INSERT INTO culture_test_plate VALUES (?, ?, NULL)', (plate, batch_id))
            insert_edge(connection, str(uuid4()), plate, source, now)
        retest = jar['lifecycle'] == 'testing'
        _record_change(connection, identifier, jar['revision'], now, 'lifecycle',
                       jar['lifecycle'], 'testing', 'Contamination retest' if retest else 'Contamination test')
        return {'source': _details(connection, identifier), 'items': _test_records(connection, batch_id)}


class TestResult(ConfirmedChange):
    result: Literal['pass', 'fail']


def record_test_result(database, identifier, command):
    with database.write() as connection:
        item = _get(connection, identifier)
        _check_revision(item, command.revision)
        if item['archived_at'] or item['review_required']:
            raise StaleSetting('Clear any review flag and open an active test plate to record its result.')
        batch = connection.exec_driver_sql('''
            SELECT b.id, b.plate_count, b.released_at, t.batch_id AS jar_batch, testing.jar_id,
                   p.result, p.transfer_discarded
            FROM culture_test_plate_state p JOIN culture_test_batch b ON b.id=p.batch_id
            LEFT JOIN jar_contamination_test t ON t.batch_id=b.id
            LEFT JOIN culture_jar_testing testing ON testing.batch_id=t.batch_id
            WHERE p.culture_id=?
        ''', (identifier,)).first()
        if (not batch or batch.released_at
                or (batch.jar_batch and (not batch.jar_id or batch.result == 'fail'))):
            raise StaleSetting('This plate is not part of an open test batch.')
        if item['lifecycle'] == 'discarded' and not batch.transfer_discarded:
            raise StaleSetting('Open an active test plate to record its result.')
        connection.exec_driver_sql('UPDATE culture_test_plate SET result=? WHERE culture_id=?',
                                   (command.result, identifier))
        now = stamp()
        if batch.jar_id and command.result == 'fail':
            connection.exec_driver_sql(
                'UPDATE jar_contamination_test SET failed_at=COALESCE(failed_at, ?) WHERE batch_id=?',
                (now, batch.id),
            )
        connection.exec_driver_sql('UPDATE record SET revision=revision+1, updated_at=? WHERE id=?', (now, identifier))
        if batch.jar_id and command.result == 'pass':
            passed = connection.exec_driver_sql("""
                SELECT COUNT(*) FROM culture_test_plate_state p
                WHERE p.batch_id=? AND p.result='pass' AND (p.lifecycle!='discarded' OR p.transfer_discarded)
            """, (batch.id,)).scalar_one()
            if passed == batch.plate_count:
                jar = _get(connection, batch.jar_id)
                connection.exec_driver_sql("UPDATE jar_contamination_test SET outcome='passed' WHERE batch_id=?",
                                           (batch.id,))
                connection.exec_driver_sql("UPDATE culture SET lifecycle='ready' WHERE record_id=?", (batch.jar_id,))
                _record_change(connection, batch.jar_id, jar['revision'], now, 'lifecycle',
                               'testing', 'ready', 'All contamination test plates passed')
        return _details(connection, identifier)


def release_syringe(database, identifier, command):
    with database.write() as connection:
        item = _details(connection, identifier)
        _check_revision(item, command.revision)
        if not item['test_batch'] or not item['test_batch']['can_release']:
            raise StaleSetting('All test plates must pass and the syringe must be clear for use.')
        now = stamp()
        connection.exec_driver_sql('UPDATE culture_test_batch SET released_at=? WHERE syringe_id=?', (now, identifier))
        connection.exec_driver_sql('UPDATE record SET revision=revision+1, updated_at=? WHERE id=?', (now, identifier))
        return _details(connection, identifier)
