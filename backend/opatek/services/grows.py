"""Transactional grow records and exact measured harvest summaries."""
import hashlib
import json
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import text

from opatek.persistence.database import StaleSetting, allocate_identity
from opatek.services.boom_room import sync_membership
from opatek.services.collection import stamp
from opatek.services.culture_photos import store_photo
from opatek.services.cultures import (
    ArchiveChange, ConfirmedChange, LifecycleChange, apply_lifecycle, read_observations, read_photos,
)
from opatek.services.lineage import SourceLink, insert_edge, validate_source
from opatek.services.contamination import direct_candidates, flag_descendants
from opatek.services.recipes import require_recipe


class GrowInput(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True, allow_inf_nan=False)
    request_id: UUID


class NewBatch(GrowInput):
    name: str = Field(min_length=1, max_length=160)
    opened_on: date
    notes: str = Field(default='', max_length=10000)


class NewContainers(GrowInput):
    name: str = Field(min_length=1, max_length=160)
    location: str = Field(default='', max_length=160)
    quantity: int = Field(default=1, ge=1, le=100, strict=True)
    sources: list[SourceLink] = Field(min_length=1, max_length=10)

    @model_validator(mode='after')
    def unique_sources(self):
        if len({link.source_id for link in self.sources}) != len(self.sources):
            raise ValueError('Choose each source culture once.')
        return self


class NewIndependentContainers(GrowInput):
    quantity: int = Field(ge=1, le=100, strict=True)
    source_id: UUID | None = None
    source_ids: list[UUID] | None = Field(default=None, min_length=1)
    recipe_id: UUID
    ratio: Literal['1:1', '1:1.25', '1:1.5', '1:1.75', '1:2']
    reuse_code: str | None = Field(default=None, pattern=r'^FC-[0-9]{6,}$', max_length=40)

    @model_validator(mode='after')
    def single_container_for_reuse(self):
        if self.reuse_code and self.quantity != 1:
            raise ValueError('Choose one container to reuse an ID.')
        return self

    @model_validator(mode='after')
    def unique_sources(self):
        if (self.source_id is None) == (self.source_ids is None):
            raise ValueError('Provide either source_id or source_ids.')
        if self.source_ids and len(set(self.source_ids)) != len(self.source_ids):
            raise ValueError('Choose each spawn source once.')
        return self


ContainerState = Literal['registered', 'growing', 'ready', 'pinning', 'fruiting', 'completed', 'discarded']
NEXT_STATES = {
    'registered': ('growing', 'discarded'),
    'growing': ('ready', 'discarded'),
    'ready': ('pinning', 'fruiting', 'discarded'),
    'pinning': ('fruiting', 'discarded'),
    'fruiting': ('completed', 'discarded'),
    'completed': ('ready',),
    'discarded': (),
}


class ContainerLifecycle(ConfirmedChange):
    lifecycle: ContainerState


class ContainerDiscard(ConfirmedChange):
    reason: Literal['contaminated', 'accidental_damage', 'other']
    observed_on: date | None = None
    note: str = Field(default='', max_length=10000)
    preview: str = Field(pattern=r'^[0-9a-f]{64}$')


class NewFlush(GrowInput):
    started_on: date
    note: str = Field(default='', max_length=10000)


class NewHarvest(GrowInput):
    occurred_on: date
    fresh_g: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=3)
    dry_g: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=3)
    correction_of: UUID | None = None
    note: str = Field(default='', max_length=10000)

    @model_validator(mode='after')
    def require_measurement(self):
        if self.fresh_g is None and self.dry_g is None:
            raise ValueError('Enter a measured fresh or dry mass.')
        if self.correction_of and not self.note:
            raise ValueError('Explain the harvest correction.')
        return self


class EditHarvest(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True, allow_inf_nan=False)
    occurred_on: date
    fresh_g: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=3)
    dry_g: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=3)
    note: str = Field(default='', max_length=10000)

    @model_validator(mode='after')
    def require_measurement(self):
        if self.fresh_g is None and self.dry_g is None:
            raise ValueError('Enter a measured fresh or dry mass.')
        return self


class FinishHarvest(NewHarvest):
    fresh_g: Decimal = Field(ge=0, max_digits=12, decimal_places=3)
    revision: int = Field(ge=1)
    more_flushes: bool

    @model_validator(mode='after')
    def new_measurement_only(self):
        if self.correction_of:
            raise ValueError('Use the harvest correction form to update an existing measurement.')
        return self


BATCH_ROWS = """
    SELECT r.id, r.code, r.title AS name, r.revision, b.opened_on, b.notes, b.closed_at
    FROM grow_batch b JOIN record r ON r.id=b.record_id
"""
CONTAINER_ROWS = """
    SELECT r.id, COALESCE(c.container_code, r.code) AS code, r.kind, r.title AS name,
           r.revision, r.archived_at, r.created_at, c.released_at,
           c.batch_id, c.strain_id, c.lifecycle, c.location, c.recipe_id, c.ratio, recipe.name AS recipe_name,
           s.title AS strain_name, p.reference_id, i.cached_name AS reference_name,
           (SELECT id FROM culture_photo WHERE culture_id=r.id AND is_cover=1) AS cover_id,
           EXISTS (SELECT 1 FROM container_review WHERE container_id=r.id) AS review_required
    FROM container c JOIN record r ON r.id=c.record_id
    JOIN record s ON s.id=c.strain_id JOIN personal_strain p ON p.record_id=c.strain_id
    LEFT JOIN reference_identity i ON i.id=p.reference_id
    LEFT JOIN recipe ON recipe.id=c.recipe_id
"""
CURRENT_HARVESTS = """
    SELECT h.* FROM harvest h
    WHERE h.deleted_at IS NULL
      AND NOT EXISTS (SELECT 1 FROM harvest replacement WHERE replacement.correction_of=h.id AND replacement.deleted_at IS NULL)
"""


def _row(connection, query, identifier, missing):
    row = connection.execute(text(query), {'id': identifier}).mappings().first()
    if row is None:
        raise KeyError(missing)
    return dict(row)


def _batch(connection, identifier):
    return _row(connection, BATCH_ROWS + ' WHERE r.id=:id', identifier, 'Grow batch not found.')


def get_container_row(connection, identifier):
    return _row(connection, CONTAINER_ROWS + ' WHERE r.id=:id', identifier, 'Container not found.')


def _summary(batch, states, fresh, dry):
    return {**batch, 'states': states, 'container_count': sum(states.values()),
            'status': 'empty' if not states else 'completed' if all(s in ('completed', 'discarded') for s in states) else 'active',
            'fresh_g': _grams(fresh), 'dry_g': _grams(dry)}


def _grams(milligrams):
    return None if milligrams is None else str(Decimal(milligrams).scaleb(-3))


def _mass_totals(rows):
    return ', '.join(f'SUM({rows}.{kind}_mg) AS {kind}_mg' for kind in ('fresh', 'dry'))


def list_batches(database):
    with database.engine.connect() as connection:
        states = {}
        for batch_id, lifecycle, count in connection.execute(text(
            'SELECT batch_id, lifecycle, count(*) FROM container GROUP BY batch_id, lifecycle'
        )):
            states.setdefault(batch_id, {})[lifecycle] = count
        masses = dict((row.batch_id, (row.fresh_mg, row.dry_mg)) for row in connection.execute(text(f"""
            SELECT c.batch_id, {_mass_totals('h')} FROM ({CURRENT_HARVESTS}) h
            JOIN flush f ON f.id=h.flush_id JOIN container c ON c.record_id=f.container_id
            GROUP BY c.batch_id
        """)))
        return [_summary(dict(row), states.get(row.id, {}), *masses.get(row.id, (None, None)))
                for row in connection.execute(text(BATCH_ROWS + ' ORDER BY b.opened_on DESC, r.code DESC')).mappings()]


def get_batch(database, identifier):
    with database.engine.connect() as connection:
        batch = _batch(connection, identifier)
        rows = connection.execute(text(f"""
            WITH masses AS (
                SELECT f.container_id, {_mass_totals('h')} FROM ({CURRENT_HARVESTS}) h
                JOIN flush f ON f.id=h.flush_id JOIN container c ON c.record_id=f.container_id
                WHERE c.batch_id=:id GROUP BY f.container_id
            )
            SELECT individual.*, m.fresh_mg, m.dry_mg FROM ({CONTAINER_ROWS} WHERE c.batch_id=:id) individual
            LEFT JOIN masses m ON m.container_id=individual.id ORDER BY individual.code
        """), {'id': identifier}).mappings()
        states, containers = {}, []
        fresh, dry = [], []
        for row in rows:
            item = dict(row)
            states[row.lifecycle] = states.get(row.lifecycle, 0) + 1
            for key, totals in (('fresh', fresh), ('dry', dry)):
                mass = item.pop(key + '_mg')
                if mass is not None:
                    totals.append(mass)
                item[key + '_g'] = _grams(mass)
            containers.append(item)
        return {**_summary(batch, states, sum(fresh) if fresh else None, sum(dry) if dry else None),
                'containers': containers}


def list_containers(database):
    with database.engine.connect() as connection:
        return [dict(row) for row in connection.execute(text(
            CONTAINER_ROWS + ' ORDER BY r.created_at DESC, r.code DESC'
        )).mappings()]


RELEASED_CODES = '''
    SELECT container_code FROM container WHERE container_code IS NOT NULL
    GROUP BY container_code HAVING COUNT(*)=COUNT(released_at)
'''


def released_container_codes(database):
    with database.engine.connect() as connection:
        return list(connection.execute(text(RELEASED_CODES + ' ORDER BY container_code')).scalars())


def substrate_results(database):
    with database.engine.connect() as connection:
        rows = connection.execute(text(f'''
            WITH container_mass AS (
                SELECT f.container_id, {_mass_totals('h')},
                       COUNT(h.fresh_mg)=COUNT(*) AS fresh_complete,
                       COUNT(h.dry_mg)=COUNT(*) AS dry_complete
                FROM ({CURRENT_HARVESTS}) h JOIN flush f ON f.id=h.flush_id
                GROUP BY f.container_id
            )
            SELECT recipe.id, recipe.name, COUNT(c.record_id) AS container_count,
                   COUNT(m.fresh_mg) AS fresh_count, COUNT(m.dry_mg) AS dry_count,
                   {_mass_totals('m')},
                   COUNT(c.record_id) FILTER (WHERE c.lifecycle='completed') AS completed_count,
                   COUNT(m.fresh_mg) FILTER (WHERE c.lifecycle='completed' AND m.fresh_complete) AS completed_fresh_count,
                   COUNT(m.dry_mg) FILTER (WHERE c.lifecycle='completed' AND m.dry_complete) AS completed_dry_count,
                   SUM(m.fresh_mg) FILTER (WHERE c.lifecycle='completed' AND m.fresh_complete) AS completed_fresh_mg,
                   SUM(m.dry_mg) FILTER (WHERE c.lifecycle='completed' AND m.dry_complete) AS completed_dry_mg
            FROM recipe
            LEFT JOIN container c ON c.recipe_id=recipe.id
            LEFT JOIN container_mass m ON m.container_id=c.record_id
            WHERE recipe.category='substrate'
            GROUP BY recipe.id ORDER BY recipe.name COLLATE NOCASE, recipe.id
        ''')).mappings()
        results = []
        for row in rows:
            result = dict(row)
            completed = {'container_count': result.pop('completed_count')}
            for kind in ('fresh', 'dry'):
                count = kind + '_count'
                mass = kind + '_mg'
                completed[count] = result.pop('completed_' + count)
                completed[mass] = result.pop('completed_' + mass)
                for summary in (result, completed):
                    total = _grams(summary.pop(mass))
                    summary[kind + '_g'] = total
                    summary[kind + '_average_g'] = (
                        str((Decimal(total) / summary[count]).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))
                        if total is not None else None
                    )
            results.append({**result, 'completed': completed})
        return results


def substrate_result_detail(database, recipe_id, *, completed_only=False):
    """Return current container harvests using the exact inclusion rules in substrate_results."""
    with database.engine.connect() as connection:
        recipe = connection.execute(text("""
            SELECT id, name FROM recipe WHERE id=:id AND category='substrate'
        """), {'id': recipe_id}).mappings().one_or_none()
        if recipe is None:
            raise KeyError('Substrate recipe not found.')
        rows = connection.execute(text(f"""
            WITH current_harvests AS ({CURRENT_HARVESTS}), container_mass AS (
                SELECT f.container_id, {_mass_totals('h')}, COUNT(*) AS harvest_count,
                       COUNT(h.fresh_mg)=COUNT(*) AS fresh_complete,
                       COUNT(h.dry_mg)=COUNT(*) AS dry_complete
                FROM current_harvests h JOIN flush f ON f.id=h.flush_id
                GROUP BY f.container_id
            )
            SELECT r.id AS container_id, COALESCE(c.container_code,r.code) AS code,
                   r.title AS name, r.archived_at, c.lifecycle, strain.title AS strain_name,
                   m.fresh_mg, m.dry_mg, COALESCE(m.harvest_count,0) AS harvest_count,
                   COALESCE(m.fresh_complete,0) AS fresh_complete,
                   COALESCE(m.dry_complete,0) AS dry_complete
            FROM container c JOIN record r ON r.id=c.record_id
            JOIN record strain ON strain.id=c.strain_id
            LEFT JOIN container_mass m ON m.container_id=c.record_id
            WHERE c.recipe_id=:recipe_id
            ORDER BY r.code
        """), {'recipe_id': recipe_id}).mappings()
        items = []
        for row in rows:
            item = dict(row)
            item['fresh_g'] = _grams(item.pop('fresh_mg'))
            item['dry_g'] = _grams(item.pop('dry_mg'))
            completed = item['lifecycle'] == 'completed'
            for kind in ('fresh', 'dry'):
                measured = item[kind + '_g'] is not None
                complete = bool(item[kind + '_complete'])
                included = (completed and complete) if completed_only else measured
                item[kind + '_included'] = included
                if included:
                    reason = None
                elif not item['harvest_count']:
                    reason = 'No harvest recorded yet.'
                elif completed_only and not completed:
                    reason = 'Grow is not completed.'
                elif completed_only and not complete:
                    reason = 'At least one harvest is missing this weight.'
                elif not measured:
                    reason = 'No ' + kind + ' weight recorded yet.'
                else:
                    reason = 'Not included in this view.'
                item[kind + '_reason'] = reason
            item['container_included'] = completed if completed_only else True
            item['container_reason'] = None if item['container_included'] else 'Grow is not completed.'
            items.append(item)
        return {'recipe_id': recipe_id, 'recipe_name': recipe['name'],
                'view': 'completed' if completed_only else 'to_date', 'items': items}


def _insert_record(connection, kind, name, now):
    identifier, code = allocate_identity(connection, kind)
    connection.exec_driver_sql(
        'INSERT INTO record (id, code, kind, title, created_at, updated_at) VALUES (?,?,?,?,?,?)',
        (identifier, code, kind, name, now, now),
    )
    return identifier


def _check_replay(saved, expected):
    if tuple(saved) != expected:
        raise StaleSetting('This request was already used with different values.')


def create_batch(database, command):
    command = NewBatch.model_validate(command)
    fields = command.model_dump(mode='json')
    with database.write() as connection:
        saved = connection.execute(text("""
            SELECT b.record_id, r.title, b.opened_on, b.notes FROM grow_batch b
            JOIN record r ON r.id=b.record_id WHERE b.request_id=:request_id
        """), fields).first()
        if saved:
            _check_replay(saved[1:], (command.name, fields['opened_on'], command.notes))
            return {'id': saved.record_id}
        identifier = _insert_record(connection, 'grow_batch', command.name, stamp())
        connection.execute(text("""
            INSERT INTO grow_batch (record_id, request_id, opened_on, notes)
            VALUES (:id, :request_id, :opened_on, :notes)
        """), {**fields, 'id': identifier})
        return {'id': identifier}


def register_containers(database, batch_id, command):
    command = NewContainers.model_validate(command)
    fields = command.model_dump(mode='json', exclude={'request_id'})
    fields['sources'].sort(key=lambda link: link['source_id'])
    return _register(database, batch_id, command, fields, command.sources)


def register_independent_containers(database, command):
    command = NewIndependentContainers.model_validate(command)
    fields = command.model_dump(mode='json', exclude={'request_id', 'source_id', 'source_ids'}, exclude_none=True)
    source_ids = sorted(command.source_ids or [command.source_id])
    # Preserve the receipt signature for existing single-source requests.
    if len(source_ids) == 1:
        fields['source_id'] = str(source_ids[0])
    else:
        fields['source_ids'] = [str(identifier) for identifier in source_ids]
    sources = [SourceLink(source_id=identifier, certainty='confirmed') for identifier in source_ids]
    return _register(database, None, command, fields, sources)


def _register(database, batch_id, command, fields, sources):
    signature = hashlib.sha256(json.dumps([batch_id, fields], sort_keys=True).encode()).hexdigest()
    registration_id = str(command.request_id)
    with database.write() as connection:
        batch = _batch(connection, batch_id) if batch_id else None
        saved = connection.execute(text(
            'SELECT payload_hash FROM container_registration WHERE id=:id'
        ), {'id': registration_id}).scalar_one_or_none()
        if saved is not None:
            _check_replay((saved,), (signature,))
        else:
            if batch and batch['closed_at']:
                raise StaleSetting('This batch is closed.')
            first, *remaining = sources
            primary = validate_source(connection, str(first.source_id), None, destination='container')
            strain_id = primary['strain_id']
            validated = [primary]
            for link in remaining:
                validated.append(validate_source(connection, str(link.source_id), strain_id, destination='container'))
            reuse_code = fields.get('reuse_code')
            if reuse_code and connection.execute(text(
                'SELECT 1 FROM (' + RELEASED_CODES + ') WHERE container_code=:code'
            ), {'code': reuse_code}).first() is None:
                raise StaleSetting('This container ID is no longer available. Reload the creation form.')
            recipe_id = fields.get('recipe_id')
            if recipe_id is not None:
                require_recipe(connection, recipe_id, 'substrate')
            now = stamp()
            connection.exec_driver_sql('INSERT INTO container_registration VALUES (?,?)',
                                       (registration_id, signature))
            for _ in range(command.quantity):
                child = _insert_record(connection, 'container', fields.get('name', 'Fruiting container'), now)
                connection.exec_driver_sql('''
                    INSERT INTO container (record_id, batch_id, strain_id, registration_id, location,
                                           recipe_id, ratio, lifecycle, container_code)
                    VALUES (?,?,?,?,?,?,?,'growing', COALESCE(?, (SELECT code FROM record WHERE id=?)))
                ''', (child, batch_id, strain_id, registration_id, fields.get('location', ''),
                      recipe_id, fields.get('ratio'), reuse_code, child))
                for link in sources:
                    insert_edge(connection, str(uuid4()), child, link, now, container=True)
            for source, link in zip(validated, sources, strict=True):
                if link.certainty == 'confirmed':
                    apply_lifecycle(connection, source['id'], LifecycleChange(
                        revision=source['revision'], confirmed=True, lifecycle='consumed',
                    ))
            if batch:
                _touch_record(connection, batch_id, now, revise=True)
        records = connection.execute(text('''
            SELECT c.record_id AS id, COALESCE(c.container_code, r.code) AS code
            FROM container c JOIN record r ON r.id=c.record_id
            WHERE c.registration_id=:id ORDER BY r.code
        '''), {'id': registration_id}).mappings().all()
        result = {'items': [row['id'] for row in records]}
        if batch_id is None:
            result['records'] = [dict(row) for row in records]
        return result


def _touch_record(connection, identifier, now, *, revise=False):
    connection.execute(text("""
        UPDATE record SET updated_at=:now, revision=revision+:revise WHERE id=:id
    """), {'id': identifier, 'now': now, 'revise': int(revise)})


def _require_revision(record, revision):
    if record['revision'] != revision:
        raise StaleSetting('This grow record changed in another window. Reload its details.')


def close_batch(database, identifier, command):
    command = ConfirmedChange.model_validate(command)
    with database.write() as connection:
        batch = _batch(connection, identifier)
        if batch['closed_at']:
            return {'closed_at': batch['closed_at']}
        _require_revision(batch, command.revision)
        total, active = connection.execute(text("""
            SELECT COUNT(*), SUM(lifecycle NOT IN ('completed','discarded'))
            FROM container WHERE batch_id=:id
        """), {'id': identifier}).one()
        if not total or active:
            raise StaleSetting('A batch needs at least one container and every container must be completed or discarded before closing.')
        now = stamp()
        connection.execute(text('UPDATE grow_batch SET closed_at=:now WHERE record_id=:id'),
                           {'now': now, 'id': identifier})
        _touch_record(connection, identifier, now, revise=True)
        return {'closed_at': now}


def _flushes(connection, identifier):
    flushes = {row.id: {**dict(row), 'harvests': [], 'prints': [], 'photos': []} for row in connection.execute(text("""
        SELECT id, sequence, started_on, note FROM flush WHERE container_id=:id ORDER BY sequence
    """), {'id': identifier}).mappings()}
    for row in connection.execute(text("""
        SELECT h.id, h.flush_id, h.occurred_on, h.fresh_mg, h.dry_mg, h.correction_of, h.note, h.recorded_at,
               hn.number AS harvest_number, h.deleted_at,
               COALESCE(ch.photo_id, original.photo_id) AS photo_id,
               EXISTS(SELECT 1 FROM harvest replacement WHERE replacement.correction_of=h.id
                      AND replacement.deleted_at IS NULL) AS superseded
        FROM harvest h JOIN flush f ON f.id=h.flush_id
        LEFT JOIN container_harvest ch ON ch.harvest_id=h.id
        LEFT JOIN container_harvest original ON original.harvest_id=h.correction_of
        LEFT JOIN harvest_number hn ON hn.harvest_id=h.id
        WHERE f.container_id=:id
        ORDER BY h.occurred_on, h.recorded_at, h.id
    """), {'id': identifier}).mappings():
        harvest = dict(row)
        for kind in ('fresh', 'dry'):
            harvest[kind + '_g'] = _grams(harvest.pop(kind + '_mg'))
        harvest['photos'] = [dict(photo) for photo in connection.execute(text('''
            SELECT p.id, p.imported_at, p.caption, p.captured_at
            FROM culture_photo p LEFT JOIN container_harvest ch ON ch.photo_id=p.id
            WHERE p.harvest_id=:id OR ch.harvest_id=:id ORDER BY p.imported_at, p.id
        '''), {'id': row.id}).mappings()]
        flushes[row.flush_id]['harvests'].append(harvest)
    for row in connection.execute(text('''
        SELECT s.flush_id, r.id, r.code, r.title AS name, r.archived_at
        FROM spore_print_source s JOIN flush f ON f.id=s.flush_id
        JOIN record r ON r.id=s.culture_id WHERE f.container_id=:id ORDER BY r.code
    '''), {'id': identifier}).mappings():
        flushes[row.flush_id]['prints'].append(dict(row))
    for flush_id, flush in flushes.items():
        flush['photos'] = [dict(photo) for photo in connection.execute(text('''
            SELECT id, imported_at, caption, captured_at FROM culture_photo
            WHERE flush_id=:id ORDER BY imported_at, id
        '''), {'id': flush_id}).mappings()]
    return list(flushes.values())


def _container_timeline(connection, identifier, item, observations, flushes, history):
    events = []
    def add(event_date, recorded_at, event_id, kind, description, **values):
        events.append({'event_date': event_date, 'recorded_at': recorded_at, 'id': event_id,
                       'kind': kind, 'description': description, **values})

    for event in history:
        if event['action'] == 'lifecycle':
            description = (container_state_label(event['previous_value']) + ' → ' + container_state_label(event['new_value']))
        elif event['action'] == 'archive':
            description = 'Container archived'
        else:
            description = 'Container visibility restored'
        note = event['reason']
        if event.get('discard_reason'):
            reason_label = {'contaminated': 'Contaminated', 'accidental_damage': 'Accidental damage', 'other': 'Other'}[event['discard_reason']]
            note = 'Discard reason: ' + reason_label + ((' · ' + note) if note else '')
        add(event['recorded_at'][:10], event['recorded_at'], 'status-' + str(event['revision']),
            'status', description, note=note)
    for observation in observations:
        measurements = ', '.join(f"{value['metric']}: {value['amount']} {value['unit']}" for value in observation['measurements'])
        add(observation['observed_on'], observation['recorded_at'], observation['id'], 'observation',
            'Observation recorded', note=observation['note'], measurements=measurements,
            tab='Observations')
    for flush in flushes:
        add(flush['started_on'], flush['started_on'], flush['id'], 'flush',
            f"Flush {flush['sequence']} started", note=flush['note'], tab='Flushes & harvests')
        for harvest in flush['harvests']:
            action = 'Harvest corrected' if harvest['correction_of'] else 'Harvest recorded'
            if harvest['superseded']:
                action = 'Harvest measurement superseded by correction'
            details = []
            if harvest['fresh_g'] is not None: details.append('Fresh ' + harvest['fresh_g'] + ' g')
            if harvest['dry_g'] is not None: details.append('Dry ' + harvest['dry_g'] + ' g')
            if harvest['correction_of']: details.append('Corrects measurement ' + harvest['correction_of'])
            add(harvest['occurred_on'], harvest.get('recorded_at', harvest['occurred_on']), harvest['id'],
                'harvest', action, values=', '.join(details), note=harvest['note'], tab='Flushes & harvests')
    events.sort(key=lambda row: (row['event_date'], row['recorded_at'], row['id']))
    return events


def container_state_label(value):
    return {'registered': 'Registered', 'growing': 'Growing', 'ready': 'Ready to fruit',
            'pinning': 'Pinning', 'fruiting': 'Fruiting', 'completed': 'Completed', 'discarded': 'Discarded'}.get(value, value or 'Unknown')


def container_details(connection, identifier):
    item = get_container_row(connection, identifier)
    observations = read_observations(connection, identifier)
    flushes = _flushes(connection, identifier)
    history = [dict(row) for row in connection.execute(text("""
                SELECT revision, action, previous_value, new_value, reason, recorded_at, discard_reason
                FROM container_event WHERE container_id=:id ORDER BY revision DESC
            """), {'id': identifier}).mappings()]
    totals = connection.execute(text(f"""
        SELECT COALESCE(SUM(fresh_mg),0) AS fresh_mg, COUNT(*) AS harvest_count
        FROM ({CURRENT_HARVESTS}) h JOIN flush f ON f.id=h.flush_id WHERE f.container_id=:id
    """), {'id': identifier}).mappings().one()
    harvested = sum(1 for flush in flushes for harvest in flush['harvests']
                    if not harvest['superseded'] and harvest['deleted_at'] is None)
    total_mg = totals['fresh_mg'] or 0
    return {**item, 'harvest_statistics': {
                'total_fresh_g': _grams(total_mg), 'harvest_count': harvested,
                'average_fresh_g': _grams(int((Decimal(total_mg) / Decimal(harvested)).quantize(Decimal('1'), rounding=ROUND_HALF_UP))) if harvested else None,
            }, 'observations': observations,
            'photos': read_photos(connection, identifier), 'flushes': flushes,
            'timeline': _container_timeline(connection, identifier, item, observations, flushes, history),
            'history': history,
            'next_states': [] if item['archived_at'] else NEXT_STATES[item['lifecycle']]}


def get_container(database, identifier):
    with database.engine.connect() as connection:
        return container_details(connection, identifier)


def _container_event(connection, item, action, previous, new, reason, now, discard_reason=None):
    if action in ('archive', 'restore', 'lifecycle'):
        lifecycle = new if action == 'lifecycle' else item['lifecycle']
        sync_membership(connection, item['id'], lifecycle, archived=action == 'archive')
    _touch_record(connection, item['id'], now, revise=True)
    connection.exec_driver_sql('''INSERT INTO container_event
        (container_id,revision,action,previous_value,new_value,reason,recorded_at,discard_reason)
        VALUES (?,?,?,?,?,?,?,?)''',
        (item['id'], item['revision'] + 1, action, previous, new, reason, now, discard_reason))


def change_container_lifecycle(database, identifier, command):
    command = ContainerLifecycle.model_validate(command)
    with database.write() as connection:
        item = get_container_row(connection, identifier)
        _require_revision(item, command.revision)
        if command.lifecycle == 'discarded':
            raise StaleSetting('Use the reasoned discard review to discard this container.')
        if item['archived_at'] or command.lifecycle not in NEXT_STATES[item['lifecycle']]:
            raise StaleSetting('This lifecycle change is unavailable for the current container.')
        now = stamp()
        connection.execute(text('UPDATE container SET lifecycle=:state WHERE record_id=:id'),
                           {'id': identifier, 'state': command.lifecycle})
        if item['lifecycle'] == 'completed' and command.lifecycle == 'ready':
            # A released physical ID may since have been reassigned. Detach it
            # from this historical record before reopening to avoid a collision.
            in_use = connection.execute(text("""SELECT 1 FROM container WHERE container_code=:code
                AND released_at IS NULL AND record_id<>:id"""), {'code': item['code'], 'id': identifier}).first()
            if in_use:
                _, replacement_code = allocate_identity(connection, 'container')
                connection.exec_driver_sql('UPDATE container SET container_code=?, released_at=NULL WHERE record_id=?',
                                           (replacement_code, identifier))
            else:
                connection.exec_driver_sql('UPDATE container SET released_at=NULL WHERE record_id=?', (identifier,))
        _container_event(connection, item, 'lifecycle', item['lifecycle'], command.lifecycle, '', now)
        return container_details(connection, identifier)


def _discard_fingerprint(identifier, revision, children):
    return hashlib.sha256(json.dumps([identifier, revision, children], sort_keys=True).encode()).hexdigest()


def container_discard_preview(connection, identifier):
    item = get_container_row(connection, identifier)
    if item['archived_at'] or not NEXT_STATES[item['lifecycle']]:
        raise StaleSetting('This container is unavailable for discard.')
    children = direct_candidates(connection, identifier)
    return {'children': children, 'revision': item['revision'],
            'preview': _discard_fingerprint(identifier, item['revision'], children)}


def discard_container(database, identifier, command):
    from opatek.services.contamination_incidents import resolve_for_contaminated_discard
    command = ContainerDiscard.model_validate(command)
    if command.reason == 'contaminated' and command.observed_on is None:
        raise ValueError('Enter the date contamination was observed.')
    with database.write() as connection:
        preview = container_discard_preview(connection, identifier)
        item = get_container_row(connection, identifier)
        if command.revision != preview['revision'] or command.preview != preview['preview']:
            raise StaleSetting('The container or its descendants changed. Review the discard again.')
        now = stamp()
        connection.execute(text("UPDATE container SET lifecycle='discarded' WHERE record_id=:id"), {'id': identifier})
        _container_event(connection, item, 'lifecycle', item['lifecycle'], 'discarded', command.note, now,
                         command.reason)
        connection.exec_driver_sql('DELETE FROM container_review WHERE container_id=?', (identifier,))
        if command.reason == 'contaminated':
            resolve_for_contaminated_discard(connection, identifier, item['lifecycle'],
                command.observed_on.isoformat(), command.note, now)
            flag_descendants(connection, identifier, now)
        return container_details(connection, identifier)


def clear_container_review(database, identifier, command):
    with database.write() as connection:
        item = get_container_row(connection, identifier)
        _require_revision(item, command.revision)
        if not item['review_required']:
            raise StaleSetting('This container no longer requires review.')
        connection.exec_driver_sql('DELETE FROM container_review WHERE container_id=?', (identifier,))
        _touch_record(connection, identifier, stamp(), revise=True)
        return container_details(connection, identifier)


def change_container_archive(database, identifier, command):
    command = ArchiveChange.model_validate(command)
    with database.write() as connection:
        item = get_container_row(connection, identifier)
        _require_revision(item, command.revision)
        if bool(item['archived_at']) == command.archived:
            raise StaleSetting('This container already has the requested archive visibility.')
        now = stamp()
        archived = now if command.archived else None
        connection.execute(text('UPDATE record SET archived_at=:at, archive_reason=:reason WHERE id=:id'),
                           {'id': identifier, 'at': archived, 'reason': command.reason if archived else None})
        _container_event(connection, item, 'archive' if archived else 'restore',
                         item['archived_at'], archived, command.reason, now)
        return container_details(connection, identifier)


def add_flush(database, identifier, command):
    command = NewFlush.model_validate(command)
    fields = command.model_dump(mode='json')
    values = (identifier, fields['started_on'], command.note)
    with database.write() as connection:
        item = get_container_row(connection, identifier)
        saved = connection.execute(text("""
            SELECT container_id, started_on, note FROM flush WHERE id=:request_id
        """), fields).first()
        if saved:
            _check_replay(saved, values)
        else:
            if item['archived_at']:
                raise StaleSetting('Restore the container before recording a flush.')
            connection.exec_driver_sql("""
                INSERT INTO flush (id, container_id, started_on, note, sequence)
                VALUES (?, ?, ?, ?, (SELECT COALESCE(MAX(sequence), 0)+1 FROM flush WHERE container_id=?))
            """, (fields['request_id'], *values, identifier))
            _touch_record(connection, identifier, stamp())
        return container_details(connection, identifier)


def add_harvest(database, identifier, flush_id, command):
    command = NewHarvest.model_validate(command)
    fields = command.model_dump(mode='json')
    masses = tuple(None if value is None else int(value * 1000) for value in (command.fresh_g, command.dry_g))
    values = (flush_id, fields['occurred_on'], *masses, fields['correction_of'], command.note)
    with database.write() as connection:
        item = get_container_row(connection, identifier)
        flush = _row(connection, 'SELECT container_id, started_on FROM flush WHERE id=:id', flush_id, 'Flush not found.')
        if flush['container_id'] != identifier:
            raise KeyError('Flush not found on this container.')
        saved = connection.execute(text("""
            SELECT flush_id, occurred_on, fresh_mg, dry_mg, correction_of, note FROM harvest WHERE id=:request_id
        """), fields).first()
        if saved:
            _check_replay(saved, values)
        else:
            if item['archived_at']:
                raise StaleSetting('Restore the container before recording a harvest.')
            if fields['occurred_on'] < flush['started_on']:
                raise StaleSetting('Harvest date must be on or after the start of the flush.')
            if command.correction_of is not None:
                original = _row(connection, CURRENT_HARVESTS + ' AND h.id=:id',
                                fields['correction_of'], 'Current harvest measurement not found.')
                if original['flush_id'] != flush_id:
                    raise StaleSetting('Choose a harvest measurement from this flush.')
            now = stamp()
            connection.exec_driver_sql("""
                INSERT INTO harvest (id, flush_id, occurred_on, fresh_mg, dry_mg, correction_of, note, recorded_at)
                VALUES (?,?,?,?,?,?,?,?)
            """, (fields['request_id'], *values, now))
            _assign_harvest_number(connection, identifier, fields['request_id'], fields['correction_of'])
            _touch_record(connection, identifier, now)
        return container_details(connection, identifier)


def _assign_harvest_number(connection, container_id, harvest_id, correction_of=None):
    if correction_of:
        number = connection.execute(text('SELECT number FROM harvest_number WHERE harvest_id=:id'),
                                    {'id': correction_of}).scalar_one()
    else:
        number = connection.execute(text('SELECT COALESCE(MAX(number),0)+1 FROM harvest_number WHERE container_id=:id'),
                                    {'id': container_id}).scalar_one()
    connection.execute(text('INSERT INTO harvest_number (harvest_id,container_id,number) VALUES (:harvest,:container,:number)'),
                       {'harvest': harvest_id, 'container': container_id, 'number': number})


def edit_harvest(database, identifier, harvest_id, command):
    command = EditHarvest.model_validate(command)
    masses = tuple(None if value is None else int(value * 1000) for value in (command.fresh_g, command.dry_g))
    with database.write() as connection:
        _row(connection, CONTAINER_ROWS + ' WHERE r.id=:id', identifier, 'Container not found.')
        row = connection.execute(text('''SELECT h.flush_id,f.started_on FROM harvest h JOIN flush f ON f.id=h.flush_id
            WHERE h.id=:id AND f.container_id=:container AND h.deleted_at IS NULL
              AND NOT EXISTS (SELECT 1 FROM harvest replacement WHERE replacement.correction_of=h.id AND replacement.deleted_at IS NULL)'''),
            {'id': harvest_id, 'container': identifier}).first()
        if not row:
            raise KeyError('Current harvest not found.')
        if command.occurred_on.isoformat() < row.started_on:
            raise StaleSetting('Harvest date must be on or after the start of its flush.')
        connection.execute(text('''UPDATE harvest SET occurred_on=:date,fresh_mg=:fresh,dry_mg=:dry,note=:note
            WHERE id=:id'''), {'date': command.occurred_on.isoformat(), 'fresh': masses[0], 'dry': masses[1],
                                'note': command.note, 'id': harvest_id})
        _touch_record(connection, identifier, stamp())
        return container_details(connection, identifier)


def delete_harvest(database, identifier, harvest_id):
    with database.write() as connection:
        _row(connection, CONTAINER_ROWS + ' WHERE r.id=:id', identifier, 'Container not found.')
        row = connection.execute(text('''SELECT h.id FROM harvest h JOIN flush f ON f.id=h.flush_id
            WHERE h.id=:harvest AND f.container_id=:container AND h.deleted_at IS NULL
              AND NOT EXISTS (SELECT 1 FROM harvest replacement WHERE replacement.correction_of=h.id AND replacement.deleted_at IS NULL)'''),
            {'harvest': harvest_id, 'container': identifier}).first()
        if not row:
            raise KeyError('Current harvest not found.')
        now = stamp()
        connection.execute(text('UPDATE harvest SET deleted_at=:at WHERE id=:id'), {'at': now, 'id': harvest_id})
        _touch_record(connection, identifier, now)
        return container_details(connection, identifier)


def finish_harvest(database, identifier, command, photo=None):
    command = FinishHarvest.model_validate(command)
    fields = command.model_dump(mode='json')
    request_id = fields['request_id']
    photo_hash = hashlib.sha256(photo).hexdigest() if photo else None
    signature = hashlib.sha256(json.dumps([identifier, fields, photo_hash], sort_keys=True).encode()).hexdigest()

    with database.write() as connection:
        item = get_container_row(connection, identifier)
        saved = connection.execute(text(
            'SELECT payload_hash FROM container_harvest WHERE harvest_id=:id'
        ), {'id': request_id}).first()
        if saved is not None:
            _check_replay(saved, (signature,))
            return container_details(connection, identifier)
        _require_revision(item, command.revision)
        if item['archived_at'] or item['lifecycle'] != 'fruiting':
            raise StaleSetting('Only a fruiting container can be harvested.')

        occurred_on = fields['occurred_on']
        current_flush = connection.execute(text('''
            SELECT id, started_on, EXISTS(SELECT 1 FROM harvest h WHERE h.flush_id=f.id) AS measured
            FROM flush f WHERE container_id=:id ORDER BY sequence DESC LIMIT 1
        '''), {'id': identifier}).first()
        if current_flush and occurred_on < current_flush.started_on:
            raise StaleSetting('Harvest date must be on or after the start of the current flush.')
        if current_flush and not current_flush.measured:
            flush_id = current_flush.id
        else:
            flush_id = request_id
            connection.exec_driver_sql('''
                INSERT INTO flush (id, container_id, started_on, note, sequence)
                VALUES (?, ?, ?, '', (SELECT COALESCE(MAX(sequence), 0)+1 FROM flush WHERE container_id=?))
            ''', (flush_id, identifier, occurred_on, identifier))

        now = stamp()
        masses = tuple(None if value is None else int(value * 1000) for value in (command.fresh_g, command.dry_g))
        connection.exec_driver_sql('''
            INSERT INTO harvest (id, flush_id, occurred_on, fresh_mg, dry_mg, note, recorded_at)
            VALUES (?,?,?,?,?,?,?)
        ''', (request_id, flush_id, occurred_on, *masses, command.note, now))
        _assign_harvest_number(connection, identifier, request_id)
        if photo:
            store_photo(database, connection, item, request_id, None, photo)
        connection.exec_driver_sql('INSERT INTO container_harvest (harvest_id, payload_hash, photo_id) VALUES (?,?,?)',
                                   (request_id, signature, request_id if photo else None))
        state = 'ready' if command.more_flushes else 'completed'
        connection.exec_driver_sql('UPDATE container SET lifecycle=?, released_at=? WHERE record_id=?',
                                   (state, None if command.more_flushes else now, identifier))
        reason = 'More flushes expected' if command.more_flushes else 'Final harvest and container ID released'
        _container_event(connection, item, 'lifecycle', 'fruiting', state, reason, now)
        return container_details(connection, identifier)
