"""Culture provenance. Edges describe material records and preserve uncertainty."""
import hashlib
import json
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import bindparam, text
from sqlalchemy.exc import IntegrityError

from opatek.persistence.database import StaleSetting
from opatek.services.collection import stamp


TERMINAL = frozenset({'consumed', 'completed', 'discarded'})
MAX_GRAPH_EDGES = 200
MAX_TIMELINE_EVENTS = 400
CREATION_SOURCES = {
    'agar': ({('agar', 'ready'), ('liquid', 'ready'), ('spores', 'saved')},
             'Choose Ready agar, Ready liquid culture, or a Saved spore print.'),
    'liquid': ({('liquid', 'ready'), ('agar', 'ready'), ('slant', 'saved')},
               'Choose a source eligible for this liquid culture form.'),
    'slant': ({('agar', 'ready')}, 'Choose a Ready agar culture.'),
    'spawn': ({('liquid', 'ready'), ('agar', 'ready')},
              'Choose a Ready liquid culture jar or syringe, or a Ready agar plate.'),
    'container': ({('spawn', 'ready')}, 'Choose a Ready spawn bag or jar.'),
}
SPAWN_FRUITING_FORMS = {'bag', 'jar', 'spawn bag', 'spawn jar'}


class SourceLink(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    source_id: UUID
    certainty: Literal['confirmed', 'possible']
    evidence: str = Field(default='', max_length=2000)


class RecordSource(SourceLink):
    request_id: UUID


class CorrectSource(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    request_id: UUID
    original_edge_id: UUID
    replacement_source_id: UUID
    reason: str = Field(min_length=1, max_length=2000)


def _culture_identity(connection, identifier):
    row = connection.execute(text("""
        SELECT r.id, r.code, r.title AS name, r.archived_at, r.revision, c.culture_type, c.form, c.strain_id,
               c.syringe_content, volume.remaining_ul,
               EXISTS (SELECT 1 FROM culture_review WHERE culture_id=r.id) AS review_required,
               EXISTS (SELECT 1 FROM culture_test_plate WHERE culture_id=r.id) AS is_test_plate,
               EXISTS (SELECT 1 FROM culture_test_batch WHERE syringe_id=r.id AND released_at IS NULL) AS test_locked,
               CASE WHEN c.culture_type='spores' AND c.lifecycle IN ('registered','stored','available')
                    THEN 'saved' WHEN testing.jar_id IS NOT NULL THEN 'testing' ELSE c.lifecycle END AS lifecycle
        FROM culture c JOIN record r ON r.id=c.record_id
        LEFT JOIN culture_jar_testing testing ON testing.jar_id=r.id
        LEFT JOIN liquid_volume volume ON volume.culture_id=r.id WHERE r.id=:id
    """), {'id': identifier}).mappings().first()
    if row is None:
        raise KeyError('Culture not found.')
    return dict(row)


def validate_source(connection, source_id, strain_id, *, destination=None, destination_form=None):
    source = _culture_identity(connection, source_id)
    if source['archived_at'] or source['lifecycle'] in TERMINAL:
        raise StaleSetting('Source ' + source['code'] + ' is archived or has a terminal lifecycle status.')
    if source['review_required'] or source['test_locked']:
        raise StaleSetting('Source ' + source['code'] + ' needs review or test release before use.')
    if source['lifecycle'] == 'testing':
        raise StaleSetting('Source ' + source['code'] + ' is on hold for contamination testing.')
    if strain_id is not None and source['strain_id'] != strain_id:
        raise StaleSetting('Source ' + source['code'] + ' belongs to a different strain.')
    if source['is_test_plate']:
        if destination == 'agar':
            return source
        raise StaleSetting('Test plates can only be used to create agar plates.')
    if source['culture_type'] == 'slant' and (destination, destination_form) != ('liquid', 'jar'):
        raise StaleSetting('Culture slants can only be used as sources for liquid culture jars.')
    if source['culture_type'] == 'liquid' and source['form'].casefold() == 'syringe':
        if source['remaining_ul'] == 0:
            raise StaleSetting('Choose a syringe with liquid remaining.')
        if destination in CREATION_SOURCES and source['syringe_content'] == 'spores':
            raise StaleSetting('Choose a liquid culture source for this operation.')
    if destination in CREATION_SOURCES:
        allowed, instruction = CREATION_SOURCES[destination]
        if ((source['culture_type'], source['lifecycle']) not in allowed
                or (destination == 'container' and source['form'].casefold() not in SPAWN_FRUITING_FORMS)):
            raise StaleSetting(instruction)
    source_form = source['form'].casefold()
    if destination == 'spawn':
        valid_liquid = source['culture_type'] == 'liquid' and source_form in {'jar', 'syringe'}
        valid_agar = source['culture_type'] == 'agar' and source_form in {'plate', 'agar plate'}
        if not (valid_liquid or valid_agar):
            raise StaleSetting('Choose a Ready liquid culture jar or syringe, or a Ready agar plate.')
    if destination == 'liquid':
        if destination_form == 'syringe':
            raise StaleSetting('Syringes can only be registered when received from outside the lab. Use the liquid culture jar directly.')
        if destination_form == 'jar' and source['culture_type'] == 'liquid' and source_form != 'syringe':
            raise StaleSetting('Choose Ready agar, a Ready liquid culture syringe, or a Saved culture slant.')
    return source


def insert_edge(connection, identifier, child_id, link, now, *, container=False):
    table = 'container_lineage' if container else 'culture_lineage'
    try:
        connection.execute(text(f"""
            INSERT INTO {table}(id, source_id, child_id, certainty, evidence, recorded_at)
            VALUES (:id, :source_id, :child, :certainty, :evidence, :now)
        """), {**link.model_dump(mode='json', include={'source_id', 'certainty', 'evidence'}),
               'id': identifier, 'child': child_id, 'now': now})
    except IntegrityError as error:
        if str(error.orig) == 'Culture lineage cycle':
            raise StaleSetting('This source would create a cycle in culture lineage.') from error
        raise


def record_source(database, child_id, command):
    command = RecordSource.model_validate(command)
    identifier, source_id = str(command.request_id), str(command.source_id)
    with database.write() as connection:
        existing = connection.execute(text("""
            SELECT child_id, source_id, certainty, evidence FROM culture_lineage WHERE id=:id
        """), {'id': identifier}).first()
        if existing is not None:
            if tuple(existing) != (child_id, source_id, command.certainty, command.evidence):
                raise StaleSetting('This source request was already used with different values.')
            return {'id': identifier}
        if child_id == source_id:
            raise StaleSetting('A culture cannot be its own source.')
        child = _culture_identity(connection, child_id)
        if child['archived_at']:
            raise StaleSetting('Restore the child culture before adding a source.')
        if child['syringe_content'] == 'spores':
            raise StaleSetting('Spore syringes must be received from outside the lab.')
        if child['culture_type'] == 'slant':
            raise StaleSetting('A culture slant keeps the single agar source recorded at creation.')
        source = _culture_identity(connection, source_id)
        destination = child['culture_type'] if source['culture_type'] == 'slant' or source['is_test_plate'] else None
        validate_source(connection, source_id, child['strain_id'],
                        destination=destination, destination_form=child['form'].casefold())
        duplicate = connection.execute(text("""
            SELECT 1 FROM culture_lineage WHERE source_id=:source AND child_id=:child
        """), {'source': source_id, 'child': child_id}).first()
        if duplicate is not None:
            raise StaleSetting('This source is already linked to the culture.')
        insert_edge(connection, identifier, child_id, command, stamp())
        return {'id': identifier}


def _compatible_correction_source(connection, source_id, child_id):
    source = connection.execute(text('''
        SELECT c.culture_type, c.form, c.strain_id, c.syringe_content,
               EXISTS(SELECT 1 FROM culture_test_plate WHERE culture_id=c.record_id) AS is_test_plate
        FROM culture c WHERE c.record_id=:id
    '''), {'id': source_id}).mappings().one_or_none()
    child = connection.execute(text('''
        SELECT r.archived_at, c.culture_type, c.form, c.strain_id AS culture_strain,
               f.strain_id AS container_strain
        FROM record r LEFT JOIN culture c ON c.record_id=r.id
        LEFT JOIN container f ON f.record_id=r.id WHERE r.id=:id
    '''), {'id': child_id}).mappings().one_or_none()
    if source is None or child is None:
        raise StaleSetting('Choose an existing culture record as the replacement source.')
    strain = child['culture_strain'] or child['container_strain']
    if source['strain_id'] != strain:
        raise StaleSetting('The replacement source must belong to the same strain.')
    if child['archived_at']:
        raise StaleSetting('Restore the child record before correcting its source.')
    destination = child['culture_type'] or 'container'
    allowed = {
        'agar': {'agar', 'liquid', 'spores'},
        'liquid': {'liquid', 'agar', 'slant'},
        'slant': {'agar'},
        'spawn': {'liquid', 'agar'},
        'container': {'spawn'},
    }.get(destination, set())
    if source['culture_type'] not in allowed:
        raise StaleSetting('The replacement source type is not valid for this record.')
    source_form = (source['form'] or '').casefold()
    if destination == 'container' and source_form not in SPAWN_FRUITING_FORMS:
        raise StaleSetting('A fruiting container must keep a spawn bag or jar as its source.')
    if destination == 'spawn':
        valid_liquid = source['culture_type'] == 'liquid' and source_form in {'jar', 'syringe'}
        valid_agar = source['culture_type'] == 'agar' and source_form in {'plate', 'agar plate'}
        if not (valid_liquid or valid_agar):
            raise StaleSetting('A spawn record must keep a Ready liquid culture jar or syringe, or a Ready agar plate, as its source.')
    if source['syringe_content'] == 'spores' and destination in CREATION_SOURCES:
        raise StaleSetting('A spore syringe is not a valid source for this operation.')
    if source['is_test_plate'] and destination != 'agar':
        raise StaleSetting('A test plate can only source an agar record.')
    if source['culture_type'] == 'slant' and (destination, (child['form'] or '').casefold()) != ('liquid', 'jar'):
        raise StaleSetting('A culture slant can only source a liquid culture jar.')


def correct_source(database, child_id, command):
    command = CorrectSource.model_validate(command)
    request_id = str(command.request_id)
    edge_id = str(command.original_edge_id)
    replacement = str(command.replacement_source_id)
    payload = {'child_id': child_id, 'original_edge_id': edge_id,
               'replacement_source_id': replacement, 'reason': command.reason}
    fingerprint = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    with database.write() as connection:
        saved = connection.execute(text('''
            SELECT payload_hash FROM lineage_correction WHERE id=:id
        '''), {'id': request_id}).scalar_one_or_none()
        if saved is not None:
            if saved != fingerprint:
                raise StaleSetting('This source correction request was already used with different values.')
            return {'id': request_id}
        edge = connection.execute(text('''
            SELECT id, source_id, child_id, certainty, evidence FROM current_material_lineage
            WHERE id=:edge AND child_id=:child
        '''), {'edge': edge_id, 'child': child_id}).mappings().one_or_none()
        if edge is None:
            raise StaleSetting('This source relationship changed. Reload lineage before correcting it.')
        if replacement == child_id:
            raise StaleSetting('A record cannot be its own source.')
        if replacement == edge['source_id']:
            raise StaleSetting('Choose a different source for the correction.')
        _compatible_correction_source(connection, replacement, child_id)
        now = stamp()
        try:
            connection.execute(text('''
                INSERT INTO lineage_correction
                    (id, original_edge_id, source_id, replacement_source_id, child_id,
                     certainty, evidence, reason, recorded_at, payload_hash)
                VALUES (:id, :edge, :source, :replacement, :child, :certainty, :evidence, :reason, :now, :hash)
            '''), {'id': request_id, 'edge': edge_id, 'source': edge['source_id'],
                   'replacement': replacement, 'child': child_id, 'certainty': edge['certainty'],
                   'evidence': edge['evidence'], 'reason': command.reason, 'now': now, 'hash': fingerprint})
        except IntegrityError as error:
            raise StaleSetting('The replacement would duplicate or cycle the current lineage. Reload and review the links.') from error
        return {'id': request_id}


def _walk(connection, focus_id, depth, incoming):
    target, neighbor = ('child_id', 'source_id') if incoming else ('source_id', 'child_id')
    query = text(f"""
        SELECT id, source_id, child_id, certainty, evidence, recorded_at,
               corrected_from, correction_reason, corrected_at
        FROM current_material_lineage WHERE {target} IN :frontier
        ORDER BY recorded_at, id LIMIT :limit
    """).bindparams(bindparam('frontier', expanding=True))
    frontier = [focus_id]
    visited = {focus_id}
    edges = []
    truncated = False
    for _ in range(depth):
        if not frontier:
            break
        budget = MAX_GRAPH_EDGES - len(edges)
        rows = connection.execute(query, {'frontier': frontier, 'limit': budget + 1}).mappings().all()
        edges.extend(dict(row) for row in rows[:budget])
        if len(rows) > budget:
            truncated = True
            break
        adjacent = {row[neighbor] for row in rows}
        frontier = sorted(adjacent - visited)
        visited.update(frontier)
    return edges, truncated


MATERIAL_NODES = """
    SELECT r.id, COALESCE(f.container_code, r.code) AS code, r.title AS name, r.archived_at, r.kind,
           CASE WHEN c.culture_type='spores' AND c.lifecycle IN ('registered','stored','available')
                THEN 'saved' WHEN EXISTS (SELECT 1 FROM culture_jar_testing WHERE jar_id=r.id)
                THEN 'testing' ELSE COALESCE(c.lifecycle, f.lifecycle) END AS lifecycle,
           COALESCE(c.strain_id, f.strain_id) AS strain_id, f.batch_id, batch.code AS batch_code,
           c.culture_type, c.form, c.syringe_content, strain.title AS strain_name,
           COALESCE(c.acquired_on, substr(r.created_at, 1, 10)) AS material_date, r.created_at, c.origin,
           COALESCE((SELECT source_count FROM deleted_material_source WHERE child_id=r.id), 0) AS deleted_source_count,
           (SELECT p.id FROM culture_photo p WHERE p.culture_id=r.id ORDER BY
            p.is_cover DESC, p.imported_at DESC, p.id DESC LIMIT 1) AS photo_id
    FROM record r LEFT JOIN culture c ON c.record_id=r.id
    LEFT JOIN container f ON f.record_id=r.id
    LEFT JOIN record strain ON strain.id=COALESCE(c.strain_id, f.strain_id)
    LEFT JOIN record batch ON batch.id=f.batch_id
    WHERE (c.record_id IS NOT NULL OR f.record_id IS NOT NULL)
"""


TIMELINE = text("""
    SELECT * FROM (
        SELECT culture_id AS record_id, 'culture-' || revision AS event_id, recorded_at AS happened_on,
               action, new_value AS value, reason AS details
        FROM culture_event WHERE culture_id IN :ids
        UNION ALL
        SELECT container_id, 'container-' || revision, recorded_at, action, new_value, reason
        FROM container_event WHERE container_id IN :ids
        UNION ALL
        SELECT culture_id, id, observed_on, 'observation', NULL, note
        FROM culture_observation WHERE culture_id IN :ids
        UNION ALL
        SELECT f.container_id, h.id, h.occurred_on,
               CASE WHEN h.correction_of IS NULL THEN 'harvest' ELSE 'harvest_correction' END, NULL, h.note
        FROM flush f JOIN harvest h ON h.flush_id=f.id WHERE f.container_id IN :ids
        UNION ALL
        SELECT child_id, 'lineage-correction-' || id, recorded_at, 'lineage_correction', replacement_source_id,
               'Source ' || source_id || ' corrected to ' || replacement_source_id || ': ' || reason
        FROM lineage_correction WHERE child_id IN :ids
    ) ORDER BY happened_on DESC, record_id, event_id LIMIT :limit
""").bindparams(bindparam('ids', expanding=True))


def read_lineage(database, focus_id, ancestors=1, descendants=1):
    with database.engine.connect() as connection:
        focus = connection.execute(text(MATERIAL_NODES + ' AND r.id=:id'),
                                   {'id': focus_id}).mappings().first()
        if focus is None:
            raise KeyError('Lineage record not found.')
        incoming, incoming_limited = _walk(connection, focus_id, ancestors, incoming=True)
        outgoing, outgoing_limited = _walk(connection, focus_id, descendants, incoming=False)
        edges = incoming + outgoing
        other_ids = {edge[key] for edge in edges for key in ('source_id', 'child_id')}
        other_ids.update(edge['corrected_from'] for edge in edges if edge.get('corrected_from'))
        other_ids.discard(focus_id)
        nodes = [dict(focus)]
        if other_ids:
            query = text(MATERIAL_NODES + ' AND r.id IN :ids ORDER BY r.code').bindparams(
                bindparam('ids', expanding=True)
            )
            rows = connection.execute(query, {'ids': sorted(other_ids)})
            nodes.extend(dict(row) for row in rows.mappings())
        events = [dict(row) for row in connection.execute(TIMELINE, {
            'ids': [node['id'] for node in nodes], 'limit': MAX_TIMELINE_EVENTS + 1,
        }).mappings()]
        return {'focus': focus_id, 'nodes': nodes, 'edges': edges, 'limited': incoming_limited or outgoing_limited,
                'events': events[:MAX_TIMELINE_EVENTS], 'events_limited': len(events) > MAX_TIMELINE_EVENTS}
