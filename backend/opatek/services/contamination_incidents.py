"""Explicit contamination incident history, assessment, and resolution."""

import hashlib
import json
from datetime import date
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from opatek.persistence.database import StaleSetting
from opatek.services.collection import stamp


Assessment = Literal['suspected', 'confirmed']
Outcome = Literal['still_monitoring', 'cleared_after_review', 'discarded']
DISCARD_REASONS = ('contaminated', 'accidental_damage', 'other')


def _fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


class ReportCommand(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    request_id: UUID
    incident_id: UUID | None = None
    revision: int | None = Field(default=None, strict=True, ge=1)
    observed_on: date
    assessment: Assessment
    note: str = Field(default='', max_length=10000)
    evidence_photo_id: UUID | None = None


class ResolveCommand(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    request_id: UUID
    revision: int = Field(strict=True, ge=1)
    outcome: Literal['cleared_after_review']
    note: str = Field(default='', max_length=10000)


def _record(connection, identifier):
    from opatek.services import cultures, grows
    try:
        item = cultures._get(connection, identifier)
    except KeyError:
        try:
            item = grows.get_container_row(connection, identifier)
        except KeyError:
            raise KeyError('Record not found.') from None
        return {'id': item['id'], 'code': item['code'], 'name': item['name'],
                'strain_name': item['strain_name'], 'record_type': 'container',
                'lifecycle': item['lifecycle'], 'archived_at': item['archived_at']}
    eligible = item['culture_type'] in ('agar', 'spawn', 'slant') or (
        item['culture_type'] == 'liquid' and item['form'].casefold() in ('jar', 'syringe')
    )
    if not eligible:
        raise StaleSetting('Contamination reports are available for agar, LC jars, syringes, spawn, and fruiting containers.')
    return {'id': item['id'], 'code': item['code'], 'name': item['name'],
            'strain_name': item['strain_name'], 'record_type': item['culture_type'],
            'lifecycle': item['lifecycle'], 'archived_at': item['archived_at']}


def _incident(connection, incident_id):
    row = connection.execute(text('''
        SELECT i.*, r.code, r.title AS record_name, r.kind AS record_kind,
               s.title AS strain_name
        FROM contamination_incident i JOIN record r ON r.id=i.record_id
        LEFT JOIN culture c ON c.record_id=r.id LEFT JOIN container g ON g.record_id=r.id
        LEFT JOIN record s ON s.id=COALESCE(c.strain_id,g.strain_id)
        WHERE i.id=:id
    '''), {'id': incident_id}).mappings().first()
    if row is None:
        raise KeyError('Contamination incident not found.')
    item = dict(row)
    item['events'] = [dict(event) for event in connection.execute(text('''
        SELECT id, action, recorded_at, details_json
        FROM contamination_incident_event WHERE incident_id=:id ORDER BY rowid
    '''), {'id': incident_id}).mappings()]
    return item


def _event(connection, incident_id, action, details, now=None, request_id=None, payload_hash=None):
    identifier = str(request_id or uuid4())
    payload = json.dumps(details, sort_keys=True, separators=(',', ':'), ensure_ascii=False)
    signature = payload_hash or _fingerprint(details)
    record_id = connection.execute(text('SELECT record_id FROM contamination_incident WHERE id=:id'),
                                   {'id': incident_id}).scalar_one()
    connection.execute(text('''
        INSERT INTO contamination_incident_event
            (id,record_id,incident_id,action,recorded_at,payload_hash,details_json)
        VALUES (:id,:record,:incident,:action,:now,:hash,:details)
    '''), {'id': identifier, 'record': record_id, 'incident': incident_id, 'action': action,
           'now': now or stamp(), 'hash': signature, 'details': payload})


def _replay(connection, request_id, signature):
    row = connection.execute(text('''
        SELECT incident_id, payload_hash FROM contamination_incident_event WHERE id=:id
    '''), {'id': request_id}).first()
    if row is None:
        return None
    if row.payload_hash != signature:
        raise StaleSetting('This request ID was already used with different contamination details.')
    return _incident(connection, row.incident_id)


def report(database, record_id, command):
    command = ReportCommand.model_validate(command)
    fields = command.model_dump(mode='json')
    signature = _fingerprint(fields)
    with database.write() as connection:
        replay = _replay(connection, str(command.request_id), signature)
        if replay is not None:
            return replay
        record = _record(connection, str(record_id))
        if record['archived_at']:
            raise StaleSetting('Restore the record before reporting contamination.')
        if record['lifecycle'] in ('consumed', 'completed', 'discarded'):
            raise StaleSetting('Report contamination while the record is active.')
        if command.evidence_photo_id and connection.execute(text('''
            SELECT 1 FROM culture_photo WHERE id=:photo AND culture_id=:record
        '''), {'photo': str(command.evidence_photo_id), 'record': str(record_id)}).first() is None:
            raise StaleSetting('Choose a photo attached to this record as evidence.')
        now = stamp()
        if command.incident_id is None:
            open_id = connection.execute(text('''
                SELECT id FROM contamination_incident WHERE record_id=:record AND resolved_at IS NULL
            '''), {'record': str(record_id)}).scalar_one_or_none()
            if open_id:
                raise StaleSetting('This record already has an open incident. Update that report or resolve it first.')
            incident_id = str(uuid4())
            connection.execute(text('''
                INSERT INTO contamination_incident
                    (id,record_id,observed_on,stage_at_detection,assessment,confirmed_at,outcome,resolved_at,note,
                     evidence_photo_id,revision,created_at,updated_at)
                VALUES (:id,:record,:date,:stage,:assessment,:confirmed_at,'still_monitoring',NULL,:note,:photo,1,:now,:now)
            '''), {'id': incident_id, 'record': str(record_id), 'date': command.observed_on.isoformat(),
                   'stage': record['lifecycle'], 'assessment': command.assessment,
                   'confirmed_at': now if command.assessment == 'confirmed' else None, 'note': command.note,
                   'photo': str(command.evidence_photo_id) if command.evidence_photo_id else None, 'now': now})
            _event(connection, incident_id, 'reported', {'observed_on': command.observed_on.isoformat(),
                'stage_at_detection': record['lifecycle'], 'assessment': command.assessment,
                'outcome': 'still_monitoring', 'note': command.note,
                'evidence_photo_id': str(command.evidence_photo_id) if command.evidence_photo_id else None},
                now, command.request_id, signature)
        else:
            incident_id = str(command.incident_id)
            current = connection.execute(text('''
                SELECT * FROM contamination_incident WHERE id=:id AND record_id=:record
            '''), {'id': incident_id, 'record': str(record_id)}).mappings().first()
            if current is None:
                raise KeyError('Open contamination incident not found for this record.')
            if current['resolved_at'] is not None:
                raise StaleSetting('This incident is resolved. Start a new report for a new incident.')
            if command.revision != current['revision']:
                raise StaleSetting('This incident changed in another window. Reload its history before updating it.')
            before = {key: current[key] for key in ('observed_on', 'assessment', 'note', 'evidence_photo_id')}
            after = {'observed_on': command.observed_on.isoformat(), 'assessment': command.assessment,
                     'note': command.note,
                     'evidence_photo_id': str(command.evidence_photo_id) if command.evidence_photo_id else None}
            action = 'assessment_changed' if before['assessment'] != after['assessment'] else 'updated'
            connection.execute(text('''
                UPDATE contamination_incident SET observed_on=:date,assessment=:assessment,
                    confirmed_at=CASE WHEN :assessment='confirmed' THEN COALESCE(confirmed_at,:now) ELSE NULL END,note=:note,
                    evidence_photo_id=:photo,revision=revision+1,updated_at=:now WHERE id=:id
            '''), {'date': after['observed_on'], 'assessment': after['assessment'], 'note': after['note'],
                   'photo': after['evidence_photo_id'], 'now': now, 'id': incident_id})
            _event(connection, incident_id, action, {'before': before, 'after': after},
                   now, command.request_id, signature)
        return _incident(connection, incident_id)


def resolve(database, incident_id, command):
    command = ResolveCommand.model_validate(command)
    fields = command.model_dump(mode='json')
    signature = _fingerprint(fields)
    with database.write() as connection:
        replay = _replay(connection, str(command.request_id), signature)
        if replay is not None:
            if replay['id'] != str(incident_id):
                raise StaleSetting('This request ID belongs to another contamination incident.')
            return replay
        current = connection.execute(text('SELECT * FROM contamination_incident WHERE id=:id'),
                                     {'id': str(incident_id)}).mappings().first()
        if current is None:
            raise KeyError('Contamination incident not found.')
        if current['resolved_at'] is not None:
            raise StaleSetting('This incident is already resolved.')
        if current['revision'] != command.revision:
            raise StaleSetting('This incident changed in another window. Reload its history before resolving it.')
        now = stamp()
        connection.execute(text('''
            UPDATE contamination_incident SET outcome='cleared_after_review',resolved_at=:now,
                revision=revision+1,updated_at=:now WHERE id=:id
        '''), {'now': now, 'id': str(incident_id)})
        _event(connection, str(incident_id), 'resolved',
               {'previous_outcome': current['outcome'], 'outcome': command.outcome,
                'assessment': current['assessment'], 'note': command.note}, now,
               command.request_id, signature)
        return _incident(connection, str(incident_id))


def resolve_for_contaminated_discard(connection, record_id, stage, observed_on, note, now):
    """Create or close the incident in the same transaction as a contaminated discard."""
    current = connection.execute(text('''
        SELECT * FROM contamination_incident WHERE record_id=:record AND resolved_at IS NULL
    '''), {'record': record_id}).mappings().first()
    if current is None:
        incident_id = str(uuid4())
        connection.execute(text('''
            INSERT INTO contamination_incident
                (id,record_id,observed_on,stage_at_detection,assessment,confirmed_at,outcome,resolved_at,note,
                 evidence_photo_id,revision,created_at,updated_at)
            VALUES (:id,:record,:date,:stage,'confirmed',:now,'discarded',:now,:note,NULL,2,:now,:now)
        '''), {'id': incident_id, 'record': record_id, 'date': observed_on,
               'stage': stage, 'note': note, 'now': now})
        _event(connection, incident_id, 'reported', {'observed_on': observed_on, 'stage_at_detection': stage,
            'assessment': 'confirmed', 'outcome': 'still_monitoring', 'note': note}, now)
        _event(connection, incident_id, 'discarded', {'discard_reason': 'contaminated',
            'previous_assessment': None, 'assessment': 'confirmed', 'previous_outcome': None,
            'outcome': 'discarded', 'note': note}, now)
        return incident_id
    incident_id = current['id']
    assessment = current['assessment']
    if assessment != 'confirmed':
        connection.execute(text('''UPDATE contamination_incident SET assessment='confirmed',
            confirmed_at=COALESCE(confirmed_at,:now),revision=revision+1,updated_at=:now WHERE id=:id'''), {'now': now, 'id': incident_id})
        _event(connection, incident_id, 'assessment_changed', {'previous_assessment': assessment,
            'assessment': 'confirmed', 'reason': 'Contaminated discard'}, now)
        assessment = 'confirmed'
    current_revision = current['revision'] + (1 if current['assessment'] != 'confirmed' else 0)
    connection.execute(text('''UPDATE contamination_incident SET outcome='discarded',resolved_at=:now,
        revision=:revision,updated_at=:now WHERE id=:id'''),
        {'now': now, 'revision': current_revision + 1, 'id': incident_id})
    _event(connection, incident_id, 'discarded', {'discard_reason': 'contaminated',
        'previous_assessment': assessment, 'assessment': assessment,
        'previous_outcome': current['outcome'], 'outcome': 'discarded', 'note': note}, now)
    return incident_id


def list_record_incidents(connection, record_id):
    rows = connection.execute(text('''
        SELECT id FROM contamination_incident WHERE record_id=:id ORDER BY observed_on DESC, created_at DESC
    '''), {'id': record_id}).mappings().all()
    return [_incident(connection, row['id']) for row in rows]


def related_records(connection, record_id):
    """Return one-hop sources, descendants, and records sharing a direct source."""
    identifiers = {record_id}
    sources = connection.execute(text('''
        SELECT source_id AS id FROM material_lineage WHERE child_id=:id
        UNION SELECT f.container_id FROM spore_print_source p JOIN flush f ON f.id=p.flush_id WHERE p.culture_id=:id
    '''), {'id': record_id}).scalars().all()
    descendants = connection.execute(text('''
        SELECT child_id AS id FROM material_lineage WHERE source_id=:id
        UNION SELECT p.culture_id FROM spore_print_source p JOIN flush f ON f.id=p.flush_id WHERE f.container_id=:id
    '''), {'id': record_id}).scalars().all()
    shared = connection.execute(text('''
        SELECT DISTINCT other.child_id AS id
        FROM material_lineage mine JOIN material_lineage other ON other.source_id=mine.source_id
        WHERE mine.child_id=:id AND other.child_id!=:id
        UNION SELECT DISTINCT other.culture_id FROM spore_print_source mine
        JOIN flush mf ON mf.id=mine.flush_id JOIN spore_print_source other ON other.flush_id=mf.id
        WHERE mf.container_id=:id AND other.culture_id!=:id
    '''), {'id': record_id}).scalars().all()
    identifiers.update(sources); identifiers.update(descendants); identifiers.update(shared)
    if len(identifiers) == 1:
        return {'sources': [], 'descendants': [], 'shared_source': []}
    rows = [dict(row) for row in connection.execute(text('''
        SELECT r.id,r.code,r.title AS name,r.kind,r.archived_at,
               c.culture_type,c.form,c.lifecycle AS culture_lifecycle,
               g.lifecycle AS container_lifecycle,s.title AS strain_name
        FROM record r LEFT JOIN culture c ON c.record_id=r.id LEFT JOIN container g ON g.record_id=r.id
        LEFT JOIN record s ON s.id=COALESCE(c.strain_id,g.strain_id)
        WHERE r.id IN (SELECT value FROM json_each(:ids))
    '''), {'ids': json.dumps(sorted(identifiers))}).mappings()]
    by_id = {row['id']: row for row in rows}
    def links(values):
        return [by_id[value] for value in sorted(set(values)) if value in by_id]
    return {'sources': links(sources), 'descendants': links(descendants), 'shared_source': links(shared)}


def get_record_incidents(database, record_id):
    with database.engine.connect() as connection:
        _record(connection, record_id)
        incidents = list_record_incidents(connection, record_id)
        return {'items': incidents, 'related': related_records(connection, record_id)}


def history(database, start_on=None, end_on=None, record_type=None, stage=None,
            strain_id=None, recipe_id=None, search=None):
    """Search incident and historical discard evidence, with a deduplicated event cohort."""
    start_on = date.fromisoformat(start_on).isoformat() if start_on else '0001-01-01'
    end_on = date.fromisoformat(end_on).isoformat() if end_on else '9999-12-31'
    clauses = []
    record_clauses = []
    args = {'start': start_on, 'end': end_on}
    for key, expression, value in (
        ('record_type', "COALESCE(c.culture_type,'container')", record_type),
        ('stage', 'i.stage_at_detection', stage), ('strain_id', 'COALESCE(c.strain_id,g.strain_id)', strain_id),
        ('recipe_id', 'COALESCE(registration.recipe_id,g.recipe_id)', recipe_id),
    ):
        if value:
            clauses.append(f'{expression}=:_{key}')
            args['_' + key] = value
            if key != 'stage': record_clauses.append(f'{expression}=:_{key}')
    if search:
        clauses.append('(r.code LIKE :search OR r.title LIKE :search OR s.title LIKE :search)')
        args['search'] = '%' + search[:120] + '%'
    extra = ' AND ' + ' AND '.join(clauses) if clauses else ''
    with database.engine.connect() as connection:
        incidents = [dict(row) for row in connection.execute(text(f'''
            SELECT i.id AS event_id,i.record_id,r.code,r.title AS name,s.title AS strain_name,
                   COALESCE(c.culture_type,'container') AS record_type,i.stage_at_detection AS stage,
                   i.observed_on,i.confirmed_at,i.assessment,i.outcome,i.note,'incident' AS event_type,
                   i.evidence_photo_id,i.revision
            FROM contamination_incident i JOIN record r ON r.id=i.record_id
            LEFT JOIN culture c ON c.record_id=r.id LEFT JOIN container g ON g.record_id=r.id
            LEFT JOIN record s ON s.id=COALESCE(c.strain_id,g.strain_id)
            LEFT JOIN culture_registration registration ON registration.id=c.registration_id
            WHERE (i.observed_on BETWEEN :start AND :end OR date(i.confirmed_at,'localtime') BETWEEN :start AND :end){extra}
            ORDER BY i.observed_on DESC,i.created_at DESC
        '''), args).mappings()]
        legacy = [dict(row) for row in connection.execute(text('''
            SELECT e.culture_id AS record_id,e.revision AS event_id,r.code,r.title AS name,s.title AS strain_name,
                   COALESCE(c.culture_type,'container') AS record_type,NULL AS stage,
                   date(e.recorded_at,'localtime') AS observed_on,NULL AS confirmed_at,
                   NULL AS assessment,NULL AS outcome,e.reason AS note,'discard' AS event_type,
                   NULL AS evidence_photo_id,r.revision,e.discard_reason
            FROM culture_event e JOIN record r ON r.id=e.culture_id JOIN culture c ON c.record_id=r.id
            JOIN record s ON s.id=c.strain_id
            WHERE e.action='lifecycle' AND e.new_value='discarded'
              AND date(e.recorded_at,'localtime') BETWEEN :start AND :end
            UNION ALL
            SELECT e.container_id AS record_id,e.revision AS event_id,r.code,r.title AS name,s.title AS strain_name,
                   'container' AS record_type,NULL AS stage,date(e.recorded_at,'localtime'),NULL,NULL,NULL,e.reason,
                   'discard',NULL,r.revision,e.discard_reason
            FROM container_event e JOIN record r ON r.id=e.container_id JOIN container g ON g.record_id=r.id
            JOIN record s ON s.id=g.strain_id
            WHERE e.action='lifecycle' AND e.new_value='discarded'
              AND date(e.recorded_at,'localtime') BETWEEN :start AND :end
            ORDER BY observed_on DESC
        '''), {'start': start_on, 'end': end_on}).mappings()]
        if record_type:
            legacy = [row for row in legacy if row['record_type'] == record_type]
        if stage:
            legacy = []  # older discard records did not retain stage-at-detection
        if search:
            needle = search.casefold()
            legacy = [row for row in legacy if needle in (row['code']+' '+row['name']+' '+row['strain_name']).casefold()]
        if strain_id or recipe_id:
            associated = connection.execute(text('''
                SELECT c.record_id AS id, c.strain_id, registration.recipe_id FROM culture c
                JOIN culture_registration registration ON registration.id=c.registration_id
                UNION ALL SELECT record_id,strain_id,recipe_id FROM container
            ''' )).mappings().all()
            allowed = {row['id'] for row in associated if (not strain_id or row['strain_id']==strain_id)
                       and (not recipe_id or row['recipe_id']==recipe_id)}
            legacy = [row for row in legacy if row['record_id'] in allowed]
        failed_tests = [dict(row) for row in connection.execute(text('''
            SELECT t.batch_id AS event_id,t.jar_id AS record_id,r.code,r.title AS name,s.title AS strain_name,
                   'liquid' AS record_type,'testing' AS stage,date(t.failed_at,'localtime') AS observed_on,
                   NULL AS confirmed_at,NULL AS assessment,NULL AS outcome,
                   CAST((SELECT COUNT(*) FROM culture_test_plate p WHERE p.batch_id=t.batch_id AND p.result='fail') AS TEXT)
                     || ' failed plate(s) of ' || b.plate_count AS note,'lc_test_failure' AS event_type,
                   NULL AS evidence_photo_id,r.revision,NULL AS discard_reason
            FROM jar_contamination_test t JOIN culture_test_batch b ON b.id=t.batch_id
            JOIN record r ON r.id=t.jar_id JOIN culture c ON c.record_id=r.id JOIN record s ON s.id=c.strain_id
            JOIN culture_registration registration ON registration.id=c.registration_id
            WHERE t.failed_at IS NOT NULL AND date(t.failed_at,'localtime') BETWEEN :start AND :end
        '''), {'start': start_on, 'end': end_on}).mappings()]
        if record_type:
            failed_tests = [row for row in failed_tests if row['record_type'] == record_type]
        if stage:
            failed_tests = [row for row in failed_tests if row['stage'] == stage]
        if search:
            needle = search.casefold()
            failed_tests = [row for row in failed_tests if needle in (row['code']+' '+row['name']+' '+row['strain_name']).casefold()]
        if strain_id or recipe_id:
            failed_tests = [row for row in failed_tests if row['record_id'] in allowed]
        # Historical rows only claim facts saved at the time; empty reason fields stay unknown.
        rows = sorted(incidents + legacy + failed_tests,
                      key=lambda item: (item['observed_on'] or '', str(item['event_id'])), reverse=True)
        cohort_sql = ('''
            WITH activity AS (
                SELECT e.culture_id AS id FROM culture_event e
                 WHERE e.action='lifecycle' AND date(e.recorded_at,'localtime') BETWEEN :start AND :end
                UNION SELECT e.container_id FROM container_event e
                 WHERE e.action='lifecycle' AND date(e.recorded_at,'localtime') BETWEEN :start AND :end
                UNION SELECT o.culture_id FROM culture_observation o
                 WHERE date(o.observed_on) BETWEEN :start AND :end
            )
            SELECT COUNT(DISTINCT a.id) AS denominator,
                   COUNT(DISTINCT CASE WHEN i.assessment='confirmed' AND i.confirmed_at IS NOT NULL
                       AND date(i.confirmed_at,'localtime') BETWEEN :start AND :end THEN i.record_id END) AS numerator
            FROM activity a JOIN record r ON r.id=a.id
            LEFT JOIN culture c ON c.record_id=r.id LEFT JOIN container g ON g.record_id=r.id
            LEFT JOIN record s ON s.id=COALESCE(c.strain_id,g.strain_id)
            LEFT JOIN culture_registration registration ON registration.id=c.registration_id
            LEFT JOIN contamination_incident i ON i.record_id=a.id
            WHERE 1=1
        ''' + (" AND COALESCE(c.culture_type,'container')=:type" if record_type else '')
               + (' AND COALESCE(c.lifecycle,g.lifecycle)=:stage' if stage else '')
               + (' AND COALESCE(c.strain_id,g.strain_id)=:strain_id' if strain_id else '')
            + (' AND COALESCE(registration.recipe_id,g.recipe_id)=:recipe_id' if recipe_id else '')
               + (" AND (r.code LIKE :search OR r.title LIKE :search OR s.title LIKE :search)" if search else ''))
        cohort_args = {**args, **({'type': record_type} if record_type else {}),
            **({'stage': stage} if stage else {}), **({'strain_id': strain_id} if strain_id else {}),
            **({'recipe_id': recipe_id} if recipe_id else {})}
        cohort = connection.execute(text(cohort_sql), cohort_args).mappings().one()
        record_filter = ' AND '.join(record_clauses) if record_clauses else '1=1'
        metric_filter = record_filter.replace('COALESCE(c.culture_type,\'container\')', "COALESCE(c.culture_type,'container')")
        incident_where = ''
        metric_args = {**args, **{key: value for key, value in args.items() if not key.startswith('_')},
                       '_record_type': record_type, '_strain_id': strain_id, '_recipe_id': recipe_id}
        if stage:
            incident_where = ' AND i.stage_at_detection=:_stage'
            metric_args['_stage'] = stage
        confirmed_rows = connection.execute(text(f'''
            SELECT i.record_id,i.stage_at_detection FROM contamination_incident i
            JOIN record r ON r.id=i.record_id LEFT JOIN culture c ON c.record_id=r.id
            LEFT JOIN container g ON g.record_id=r.id LEFT JOIN record s ON s.id=COALESCE(c.strain_id,g.strain_id)
            LEFT JOIN culture_registration registration ON registration.id=c.registration_id
            WHERE i.assessment='confirmed' AND i.confirmed_at IS NOT NULL
              AND date(i.confirmed_at,'localtime') BETWEEN :start AND :end AND {metric_filter}{incident_where}
        '''), metric_args).mappings().all()
        confirmed_total = len(confirmed_rows)
        affected = len({row['record_id'] for row in confirmed_rows})
        if stage and stage != 'testing':
            failed = 0
        else:
            failed = connection.execute(text(f'''
                SELECT COUNT(*) FROM jar_contamination_test t JOIN record r ON r.id=t.jar_id
                LEFT JOIN culture c ON c.record_id=r.id LEFT JOIN container g ON g.record_id=r.id
                LEFT JOIN record s ON s.id=COALESCE(c.strain_id,g.strain_id)
                LEFT JOIN culture_registration registration ON registration.id=c.registration_id
                WHERE t.failed_at IS NOT NULL AND date(t.failed_at,'localtime') BETWEEN :start AND :end AND {metric_filter}
            '''), metric_args).scalar_one()
        discard_stage_clause = ' AND e.previous_value=:_stage' if stage else ''
        if stage: metric_args['_stage'] = stage
        contaminated_discards = connection.execute(text(f'''
            SELECT COUNT(*) FROM (
              SELECT e.recorded_at,e.discard_reason,e.previous_value,e.culture_id AS record_id FROM culture_event e
              UNION ALL SELECT e.recorded_at,e.discard_reason,e.previous_value,e.container_id FROM container_event e
            ) e JOIN record r ON r.id=e.record_id
            LEFT JOIN culture c ON c.record_id=r.id LEFT JOIN container g ON g.record_id=r.id
            LEFT JOIN record s ON s.id=COALESCE(c.strain_id,g.strain_id)
            LEFT JOIN culture_registration registration ON registration.id=c.registration_id
            WHERE e.discard_reason='contaminated' AND date(e.recorded_at,'localtime') BETWEEN :start AND :end
              AND {metric_filter}{discard_stage_clause}
        '''), metric_args).scalar_one()
        rate = (cohort['numerator'] / cohort['denominator']) if cohort['denominator'] else None
        return {'items': rows, 'totals': {'confirmed_incidents': confirmed_total,
            'unique_affected_records': affected, 'failed_lc_test_attempts': failed,
            'contamination_discards': contaminated_discards},
            'rate': {'numerator': cohort['numerator'], 'denominator': cohort['denominator'],
                     'value': rate,
                     'cohort': 'Distinct records with at least one lifecycle transition or observation in the selected period; confirmed incidents among those records in the same period.'},
            'historical_coverage': 'Explicit contamination incidents and discard records are shown from available history. Older missing reasons remain unknown.',
            'filters': {'start_on': start_on, 'end_on': end_on}, 'has_cohort': bool(cohort['denominator'])}
