"""Register physical material through one transactional command."""
import hashlib
import json
from datetime import date
from decimal import Decimal
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator, model_validator
from sqlalchemy import text

from opatek.persistence.database import StaleSetting, allocate_identity
from opatek.reference.library import active_profile
from opatek.services.collection import find_reference_strain, insert_strain, stamp
from opatek.services.lineage import TERMINAL, SourceLink, insert_edge, validate_source
from opatek.services.inventory import apply_registration_inventory
from opatek.services.inventory_models import RegistrationInventory
from opatek.services.recipes import require_recipe
from opatek.services.contamination import direct_candidates, flag_descendants
from opatek.services.liquid_volume import (
    MeasureVolume, Milliliters, RecordSyringeUsage, draw, insert_volume, measure, microliters,
    record_syringe_usage, validate_volume,
)


CultureType = Literal['agar', 'liquid', 'spores', 'slant', 'spawn']
CULTURE_CODE_PREFIXES = {'agar': 'AG', 'liquid': 'LC', 'spores': 'SP', 'slant': 'SL', 'spawn': 'SB'}


class RegisterCultures(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    request_id: UUID
    strain_id: UUID | None = None
    reference_id: UUID | None = None
    culture_type: CultureType
    name: str = Field(min_length=1, max_length=160)
    form: str = Field(min_length=1, max_length=80)
    acquired_on: date
    origin: str = Field(min_length=1, max_length=500)
    supplier: str = Field(default='', max_length=160)
    location: str = Field(default='', max_length=160)
    notes: str = Field(default='', max_length=10000)
    quantity: int = Field(default=1, strict=True, ge=1, le=100)
    sources: list[SourceLink] = Field(default_factory=list, max_length=10)
    inventory: RegistrationInventory | None = None
    recipe_id: UUID | None = None
    flush_id: UUID | None = None
    capacity_ml: Milliliters | None = None
    starting_ml: Milliliters | None = None
    draw_per_item_ml: Milliliters | None = None
    syringe_content: Literal['culture', 'spores'] | None = None

    @model_validator(mode='after')
    def require_one_strain_source(self):
        if self.flush_id:
            if self.culture_type != 'spores' or self.strain_id or self.reference_id or self.sources:
                raise ValueError('A print takes its strain and source from the selected flush.')
        elif (self.strain_id is None) == (self.reference_id is None):
            raise ValueError('Choose a saved strain or an encyclopedia entry.')
        if self.culture_type == 'slant':
            if len(self.sources) != 1 or self.sources[0].certainty != 'confirmed':
                raise ValueError('Choose one confirmed Ready agar source for the culture slant.')
            if self.form.casefold() != 'slant' or self.quantity != 1:
                raise ValueError('Register one individual culture slant at a time.')
            if self.inventory is not None or self.recipe_id is not None:
                raise ValueError('Culture slants do not track inventory amounts or recipes.')
        syringe = self.culture_type == 'liquid' and self.form.casefold() == 'syringe'
        if syringe and self.sources:
            raise ValueError('Syringes can only be registered when received from outside the lab. Use the liquid culture jar directly.')
        if self.syringe_content is not None and not syringe:
            raise ValueError('Choose syringe contents only on a syringe record.')
        if self.syringe_content == 'spores' and (
            self.sources or self.draw_per_item_ml is not None or self.recipe_id is not None
        ):
            raise ValueError('Spore syringes must be received from outside the lab.')
        if len({link.source_id for link in self.sources}) != len(self.sources):
            raise ValueError('Choose each source culture once.')
        return self


CULTURE_ROWS = """
    SELECT r.id, r.code, r.kind, r.title AS name, r.revision, r.created_at, r.updated_at,
           r.archived_at, c.strain_id, s.title AS strain_name, c.culture_type, c.form,
           c.acquired_on, c.origin, c.supplier, c.location, c.notes,
           CASE WHEN c.culture_type='liquid' AND lower(c.form)='syringe'
                THEN COALESCE(c.syringe_content, 'culture') END AS syringe_content,
           CASE WHEN c.culture_type='spores' AND c.lifecycle IN ('registered','stored','available')
                THEN 'saved' WHEN testing.jar_id IS NOT NULL THEN 'testing' ELSE c.lifecycle END AS lifecycle,
           CASE WHEN testing.jar_id IS NOT NULL THEN NULL ELSE COALESCE((
               SELECT MAX(e.recorded_at) FROM culture_event e WHERE e.culture_id=r.id
                 AND e.action='lifecycle' AND e.new_value=c.lifecycle
           ), r.created_at) END AS status_since,
           COALESCE(testing.needs_retest, 0) AS needs_retest,
           recipe.id AS recipe_id, recipe.name AS recipe_name,
           v.capacity_ul / 1000.0 AS capacity_ml, v.remaining_ul / 1000.0 AS remaining_ml,
           print_source.flush_id, f.sequence AS flush_sequence, f.container_id AS flush_container_id,
           fruiting.code AS flush_container_code,
           p.reference_id, i.cached_name AS reference_name, a.id AS inventory_activity_id,
           correction.id AS inventory_correction_id,
           EXISTS (SELECT 1 FROM culture_review WHERE culture_id=r.id) AS review_required,
           EXISTS (SELECT 1 FROM culture_test_plate WHERE culture_id=r.id) AS is_test_plate,
           EXISTS (SELECT 1 FROM culture_test_batch WHERE syringe_id=r.id AND released_at IS NULL) AS test_locked,
           COALESCE((SELECT source_count FROM deleted_material_source WHERE child_id=r.id), 0) AS deleted_source_count,
           (SELECT id FROM culture_photo WHERE culture_id=r.id AND is_cover=1) AS cover_id,
           (SELECT observed_on FROM culture_observation WHERE culture_id=r.id
            ORDER BY observed_on DESC, recorded_at DESC, id DESC LIMIT 1) AS last_observed_on
      FROM culture c
      JOIN record r ON r.id = c.record_id
      LEFT JOIN culture_jar_testing testing ON testing.jar_id=r.id
      JOIN record s ON s.id = c.strain_id
      JOIN personal_strain p ON p.record_id = c.strain_id
      LEFT JOIN reference_identity i ON i.id = p.reference_id
      JOIN culture_registration registration ON registration.id=c.registration_id
      LEFT JOIN recipe ON recipe.id=registration.recipe_id
      LEFT JOIN liquid_volume v ON v.culture_id=c.record_id
      LEFT JOIN spore_print_source print_source ON print_source.culture_id=c.record_id
      LEFT JOIN flush f ON f.id=print_source.flush_id
      LEFT JOIN record fruiting ON fruiting.id=f.container_id
      LEFT JOIN inventory_activity a ON a.registration_id=c.registration_id
      LEFT JOIN inventory_activity correction ON correction.reverses_id=a.id
"""


def list_cultures(database):
    with database.engine.connect() as connection:
        return [dict(row) for row in connection.execute(text(
            CULTURE_ROWS + ' ORDER BY r.updated_at DESC, r.code'
        )).mappings()]


def _get(connection, identifier):
    row = connection.execute(text(CULTURE_ROWS + ' WHERE r.id=:id'), {'id': identifier}).mappings().first()
    if row is None:
        raise KeyError('Culture not found.')
    return dict(row)


def get_culture(database, identifier):
    with database.engine.connect() as connection:
        return _details(connection, identifier)


def _details(connection, identifier):
    culture = _get(connection, identifier)
    culture['observations'] = read_observations(connection, identifier)
    culture['history'] = [dict(row) for row in connection.execute(text('''
        SELECT revision, action, previous_value, new_value, reason, recorded_at, discard_reason
        FROM culture_event WHERE culture_id=:id ORDER BY revision DESC
    '''), {'id': identifier}).mappings()]
    culture['photos'] = read_photos(connection, identifier)
    culture['draws'] = [dict(row) for row in connection.execute(text('''
        SELECT d.per_item_ul / 1000.0 AS per_item_ml, d.quantity, registration.recorded_at
        FROM liquid_draw d JOIN culture_registration registration ON registration.id=d.registration_id
        WHERE d.source_id=:id ORDER BY registration.recorded_at DESC, registration.id
    '''), {'id': identifier}).mappings()]
    culture['syringe_usage'] = [dict(row) for row in connection.execute(text('''
        SELECT id, used_ul / 1000.0 AS used_ml, recorded_at
        FROM syringe_usage WHERE culture_id=:id ORDER BY revision DESC
    '''), {'id': identifier}).mappings()]
    culture['next_states'] = sorted(_next_states(culture)) if culture['archived_at'] is None else []
    culture['can_discard'] = can_discard(culture) and (not culture['archived_at'] or culture['review_required'])
    test_plate = connection.exec_driver_sql('''
        SELECT p.result, b.released_at, t.batch_id, t.jar_id AS source_jar_id, testing.jar_id,
               p.transfer_discarded
        FROM culture_test_plate_state p
        JOIN culture_test_batch b ON b.id=p.batch_id
        LEFT JOIN jar_contamination_test t ON t.batch_id=b.id
        LEFT JOIN culture_jar_testing testing ON testing.batch_id=t.batch_id
        WHERE p.culture_id=?
    ''', (identifier,)).first()
    culture['test_result'] = test_plate.result if test_plate else None
    culture['test_source_jar_id'] = test_plate.source_jar_id if test_plate else None
    culture['test_result_editable'] = bool(test_plate and not test_plate.released_at
        and (not test_plate.batch_id or (test_plate.jar_id and test_plate.result != 'fail'))
        and not culture['archived_at'] and not culture['review_required']
        and (culture['lifecycle'] != 'discarded' or test_plate.transfer_discarded))
    batch = connection.exec_driver_sql('''
        SELECT id, plate_count, released_at FROM culture_test_batch WHERE syringe_id=?
    ''', (identifier,)).mappings().first()
    culture['test_batch'] = None
    if batch:
        plates = test_plates(connection, batch['id'])
        culture['test_batch'] = {**dict(batch), 'plates': plates, 'can_release': (
            not batch['released_at'] and not culture['archived_at'] and not culture['review_required']
            and culture['lifecycle'] == 'ready' and (culture['remaining_ml'] or 0) > 0
            and len(plates) == batch['plate_count'] and all(
                plate['result'] == 'pass' and not plate['review_required']
                and (plate['lifecycle'] != 'discarded' or plate['transfer_discarded'])
                for plate in plates
            )
        )}
    culture['test_syringes'] = [dict(row) for row in connection.exec_driver_sql('''
        SELECT r.id, r.code, b.released_at FROM culture_lineage l
        JOIN culture_test_batch b ON b.syringe_id=l.child_id JOIN record r ON r.id=b.syringe_id
        WHERE l.source_id=? ORDER BY r.created_at DESC, r.code
    ''', (identifier,)).mappings()]
    culture['jar_tests'] = [{**dict(row), 'plates': test_plates(connection, row['id'])}
        for row in connection.exec_driver_sql('''
            SELECT b.id, b.plate_count, t.outcome, t.failed_at, r.recorded_at,
                   (SELECT COUNT(*) FROM jar_contamination_test failed
                    WHERE failed.jar_id=t.jar_id AND failed.outcome IS NOT NULL
                      AND failed.failed_at IS NOT NULL) AS failed_attempt_count,
                   (SELECT COUNT(*) FROM culture_test_plate p
                    WHERE p.batch_id=b.id AND p.result='fail') AS failed_plate_count
            FROM jar_contamination_test t JOIN culture_test_batch b ON b.id=t.batch_id
            JOIN culture_registration r ON r.id=b.id
            WHERE t.jar_id=? ORDER BY r.recorded_at DESC, r.rowid DESC
        ''', (identifier,)).mappings()]
    return culture


def test_plates(connection, batch_id):
    return [dict(row) for row in connection.exec_driver_sql('''
        SELECT r.id, r.code, p.result, p.lifecycle, p.transfer_discarded,
               EXISTS (SELECT 1 FROM culture_review WHERE culture_id=r.id) AS review_required
        FROM culture_test_plate_state p
        JOIN record r ON r.id=p.culture_id WHERE p.batch_id=? ORDER BY r.code
    ''', (batch_id,)).mappings()]


def measure_culture_volume(database, identifier, command: MeasureVolume):
    with database.write() as connection:
        measure(connection, _get(connection, identifier), command)
        return _details(connection, identifier)


def use_syringe(database, identifier, command: RecordSyringeUsage):
    with database.write() as connection:
        item = _get(connection, identifier)
        if item['review_required'] or item['test_locked']:
            raise StaleSetting('Clear review and release any test syringe before using it.')
        record_syringe_usage(connection, item, command)
        return _details(connection, identifier)


def read_observations(connection, identifier):
    observations = []
    for row in connection.execute(text('''
        SELECT id, observed_on, recorded_at, note, observed_percent, measurements_json
        FROM culture_observation WHERE culture_id=:id
        ORDER BY observed_on DESC, recorded_at DESC, id DESC
    '''), {'id': identifier}).mappings():
        observation = dict(row)
        observation['measurements'] = json.loads(observation.pop('measurements_json'))
        observations.append(observation)
    return observations


def read_photos(connection, identifier):
    return [dict(row) for row in connection.execute(text('''
        SELECT p.id, p.observation_id, p.imported_at, p.width, p.height, p.caption, p.captured_at,
               p.flush_id, p.harvest_id,
               CASE WHEN p.flush_id IS NOT NULL THEN 'Flush ' || f.sequence
                    WHEN p.harvest_id IS NOT NULL OR ch.harvest_id IS NOT NULL THEN 'Harvest · ' || COALESCE(h.occurred_on, saved_h.occurred_on)
                    WHEN p.observation_id IS NOT NULL THEN 'Observation' END AS event_label
        FROM culture_photo p
        LEFT JOIN flush f ON f.id=p.flush_id
        LEFT JOIN harvest h ON h.id=p.harvest_id
        LEFT JOIN container_harvest ch ON ch.photo_id=p.id
        LEFT JOIN harvest saved_h ON saved_h.id=ch.harvest_id
        WHERE p.culture_id=:id ORDER BY p.imported_at DESC, p.id DESC
    '''), {'id': identifier}).mappings()]


def _insert_culture(connection, values):
    identifier, code = allocate_identity(connection, 'culture',
                                         code_prefix=CULTURE_CODE_PREFIXES[values['culture_type']])
    parameters = {**values, 'id': identifier, 'code': code}
    connection.execute(text("""
        INSERT INTO record (id, code, kind, title, created_at, updated_at)
        VALUES (:id, :code, 'culture', :name, :now, :now)
    """), parameters)
    connection.execute(text("""
        INSERT INTO culture (record_id, strain_id, registration_id, culture_type,
                             form, acquired_on, origin, supplier, location, notes, lifecycle, syringe_content)
        VALUES (:id, :strain_id, :registration_id, :culture_type, :form,
                :acquired_on, :origin, :supplier, :location, :notes, :lifecycle, :syringe_content)
    """), parameters)
    return identifier


def _print_origin(connection, command, fields):
    if not command.flush_id:
        raise StaleSetting('Record a spore print from a fruiting container flush.')
    flush = connection.execute(text('''
        SELECT c.strain_id, c.lifecycle, f.sequence, f.started_on, r.code,
               EXISTS (SELECT 1 FROM container_review WHERE container_id=c.record_id) AS review_required
        FROM flush f JOIN container c ON c.record_id=f.container_id
        JOIN record r ON r.id=c.record_id WHERE f.id=:flush_id
    '''), fields).mappings().first()
    if flush is None:
        raise KeyError('Fruiting container flush not found.')
    if flush['review_required'] or flush['lifecycle'] == 'discarded':
        raise StaleSetting('This container is discarded or needs review before use as a source.')
    if fields['acquired_on'] < flush['started_on']:
        raise StaleSetting('The collection date must be on or after the flush start.')
    fields.update(strain_id=flush['strain_id'], form='Print', supplier='',
                  origin=f"Collected from {flush['code']} flush {flush['sequence']}")


def _registration_volumes(command, form, sources):
    capacity = microliters(command.capacity_ml)
    remaining = microliters(command.starting_ml)
    per_item = microliters(command.draw_per_item_ml)
    liquid_sources = [source for source in sources if source['culture_type'] == 'liquid']
    if len(liquid_sources) > 1:
        raise StaleSetting('Choose one liquid source for a measured transfer.')
    if per_item is not None and not liquid_sources:
        raise StaleSetting('A measured draw requires a liquid culture source.')
    if command.culture_type == 'liquid':
        if form not in {'jar', 'syringe'}:
            raise StaleSetting('Choose Jar or Syringe.')
        if form == 'syringe' and liquid_sources:
            remaining = per_item
        validate_volume(form, capacity, remaining)
    elif capacity is not None or remaining is not None:
        raise StaleSetting('Starting volume and capacity apply to liquid culture records.')
    return capacity, remaining, per_item, liquid_sources


def register_cultures(database, command):
    command = RegisterCultures.model_validate(command)
    fields = command.model_dump(mode='json', exclude={'request_id', 'sources'}, exclude_none=True)
    if command.sources:
        fields['sources'] = sorted((link.model_dump(mode='json') for link in command.sources),
                                   key=lambda link: link['source_id'])
    payload_hash = hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()
    registration_id = str(command.request_id)
    with database.write() as connection:
        saved_hash = connection.execute(text(
            'SELECT payload_hash FROM culture_registration WHERE id=:id'
        ), {'id': registration_id}).scalar_one_or_none()
        if saved_hash is not None:
            if saved_hash != payload_hash:
                raise StaleSetting('This registration request was already used with different values. Check the saved cultures before starting a new registration.')
        else:
            if command.culture_type == 'spores':
                _print_origin(connection, command, fields)
            if 'reference_id' in fields:
                reference_id = fields['reference_id']
                profile = active_profile(database, connection, reference_id)
                strain_id = find_reference_strain(connection, reference_id)
                if strain_id is None:
                    strain_id = insert_strain(connection, {
                        'name': profile['name'], 'species_label': profile['species_label'] or 'Unspecified',
                        'notes': '', 'reference_id': reference_id,
                    })
                fields['strain_id'] = strain_id
            strain = connection.execute(text("""
                SELECT r.archived_at FROM personal_strain p
                JOIN record r ON r.id=p.record_id WHERE p.record_id=:id
            """), {'id': fields['strain_id']}).first()
            if strain is None:
                raise KeyError('Strain not found.')
            if strain.archived_at is not None:
                raise StaleSetting('Choose an unarchived strain.')
            form = fields['form'].casefold()
            sources = [validate_source(connection, str(link.source_id), fields['strain_id'],
                                       destination=command.culture_type, destination_form=form)
                       for link in command.sources]
            if command.culture_type in {'liquid', 'spawn'} and len(sources) > 1:
                raise StaleSetting('Choose one source for this registration.')
            if command.culture_type == 'spawn' and sources and not command.recipe_id:
                raise StaleSetting('Choose a saved Spawn Seed recipe.')
            if command.recipe_id is not None:
                require_recipe(connection, fields['recipe_id'], command.culture_type)
            capacity, remaining, per_item, liquid_sources = _registration_volumes(command, form, sources)
            lifecycle = {'spores': 'stored', 'slant': 'saved'}.get(command.culture_type, 'growing')
            if command.culture_type == 'liquid' and form == 'syringe':
                lifecycle = 'ready'
            fields['syringe_content'] = command.syringe_content
            now = stamp()
            connection.execute(text("""
                INSERT INTO culture_registration (id, payload_hash, recorded_at, recipe_id)
                VALUES (:id, :payload_hash, :now, :recipe)
            """), {'id': registration_id, 'payload_hash': payload_hash, 'now': now,
                   'recipe': fields.get('recipe_id')})
            if liquid_sources:
                draw(connection, liquid_sources[0]['id'], registration_id, per_item, command.quantity, now)
            for _ in range(command.quantity):
                child = _insert_culture(connection, {**fields, 'registration_id': registration_id, 'now': now,
                                                     'lifecycle': lifecycle})
                if command.culture_type == 'liquid':
                    insert_volume(connection, child, capacity, remaining)
                if command.flush_id:
                    connection.exec_driver_sql('INSERT INTO spore_print_source VALUES (?,?)',
                                               (child, fields['flush_id']))
                for link in command.sources:
                    insert_edge(connection, str(uuid4()), child, link, now)
            if command.inventory is not None:
                apply_registration_inventory(connection, registration_id, command.inventory)
            for source in sources:
                if source['culture_type'] == 'agar':
                    discard_culture(connection, source, now, reason='used_for_transfer', note='Used for transfer')
        return [dict(row) for row in connection.execute(text(
            CULTURE_ROWS + ' WHERE c.registration_id=:id ORDER BY r.code'
        ), {'id': registration_id}).mappings()]


Lifecycle = Literal['registered', 'growing', 'ready', 'stored', 'available', 'consumed', 'completed', 'discarded']


def _next_states(culture):
    state = culture['lifecycle']
    if culture['culture_type'] == 'slant':
        return {'discarded'} if state == 'saved' else set()
    if state in TERMINAL or culture['culture_type'] == 'spores' or culture['syringe_content']:
        return set()
    forward = {'registered': {'growing'}, 'growing': {'ready'},
               'ready': {'consumed'}, 'stored': {'growing', 'ready'}, 'testing': set()}
    return forward[state] | {'discarded'}


def can_discard(culture):
    return 'discarded' in _next_states(culture) or bool(
        culture['syringe_content'] and culture['lifecycle'] == 'ready'
    )


class ConfirmedChange(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    revision: int = Field(strict=True, ge=1)
    confirmed: StrictBool

    @field_validator('confirmed')
    @classmethod
    def require_confirmation(cls, value):
        if not value:
            raise ValueError('Confirm the change before saving it.')
        return value


class LifecycleChange(ConfirmedChange):
    lifecycle: Lifecycle


class ArchiveChange(ConfirmedChange):
    archived: StrictBool
    reason: str = Field(min_length=1, max_length=500)


def _check_revision(culture, revision):
    if culture['revision'] != revision:
        raise StaleSetting('This culture changed in another window. Reload its details before trying again.')


def _record_change(connection, identifier, revision, now, action, previous, new, reason='', discard_reason=None):
    connection.execute(text('''
        UPDATE record SET revision=revision+1, updated_at=:now WHERE id=:id
    '''), {'id': identifier, 'now': now})
    connection.execute(text('''
        INSERT INTO culture_event
            (culture_id, revision, action, previous_value, new_value, reason, recorded_at, discard_reason)
        VALUES (:id, :revision, :action, :previous, :new, :reason, :now, :discard_reason)
    '''), {'id': identifier, 'revision': revision + 1, 'action': action,
           'previous': previous, 'new': new, 'reason': reason, 'now': now,
           'discard_reason': discard_reason})


def change_lifecycle(database, identifier, command):
    command = LifecycleChange.model_validate(command)
    with database.write() as connection:
        return apply_lifecycle(connection, identifier, command)


def apply_lifecycle(connection, identifier, command):
    culture = _get(connection, identifier)
    _check_revision(culture, command.revision)
    if command.lifecycle == 'discarded':
        raise StaleSetting('Use the reasoned discard review to discard this culture.')
    if culture['archived_at'] or (command.lifecycle not in _next_states(culture)
                                  and not (command.lifecycle == 'discarded' and can_discard(culture))):
        raise StaleSetting('This lifecycle change is unavailable for the current culture.')
    now = stamp()
    connection.execute(text('UPDATE culture SET lifecycle=:state WHERE record_id=:id'),
                       {'id': identifier, 'state': command.lifecycle})
    _record_change(connection, identifier, command.revision, now, 'lifecycle',
                   culture['lifecycle'], command.lifecycle)
    return _details(connection, identifier)


def discard_culture(connection, culture, now, reason='contaminated', note=''):
    identifier = culture['id']
    connection.exec_driver_sql("""
        UPDATE jar_contamination_test SET outcome='discarded' WHERE jar_id=? AND outcome IS NULL
    """, (identifier,))
    connection.exec_driver_sql("UPDATE culture SET lifecycle='discarded' WHERE record_id=?", (identifier,))
    connection.exec_driver_sql('DELETE FROM culture_review WHERE culture_id=?', (identifier,))
    _record_change(connection, identifier, culture['revision'], now, 'lifecycle',
                   culture['lifecycle'], 'discarded', note, discard_reason=reason)


def change_archive(database, identifier, command):
    command = ArchiveChange.model_validate(command)
    with database.write() as connection:
        culture = _get(connection, identifier)
        _check_revision(culture, command.revision)
        if bool(culture['archived_at']) == command.archived:
            raise StaleSetting('This culture already has the requested archive visibility.')
        now = stamp()
        connection.execute(text('''
            UPDATE record SET archived_at=:archived, archive_reason=:reason WHERE id=:id
        '''), {'id': identifier, 'archived': now if command.archived else None,
               'reason': command.reason if command.archived else None})
        _record_change(connection, identifier, command.revision, now,
                       'archive' if command.archived else 'restore',
                       culture['archived_at'], now if command.archived else None, command.reason)
        return _details(connection, identifier)


class Measurement(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True, allow_inf_nan=False)
    metric: str = Field(min_length=1, max_length=80)
    amount: Decimal = Field(max_digits=12, decimal_places=4)
    unit: str = Field(min_length=1, max_length=40)


class AddObservation(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    request_id: UUID
    observed_on: date
    note: str = Field(default='', max_length=10000)
    observed_percent: int | None = Field(default=None, strict=True, ge=0, le=100)
    measurements: list[Measurement] = Field(default_factory=list, max_length=20)


def add_observation(database, identifier, command, *, get_record=_get, details=_details):
    command = AddObservation.model_validate(command)
    with database.write() as connection:
        record = get_record(connection, identifier)
        store_observation(connection, record, command)
        return details(connection, identifier)


def store_observation(connection, record, command):
    identifier = record['id']
    fields = command.model_dump(mode='json', exclude={'request_id'})
    values = (identifier, fields['observed_on'], fields['note'], command.observed_percent,
              json.dumps(fields['measurements'], sort_keys=True, ensure_ascii=False))
    observation_id = str(command.request_id)
    saved = connection.execute(text('''
        SELECT culture_id, observed_on, note, observed_percent, measurements_json
        FROM culture_observation WHERE id=:id
    '''), {'id': observation_id}).first()
    if saved is not None:
        if tuple(saved) != values:
            raise StaleSetting('This observation request was already used with different values.')
        return
    if record['archived_at']:
        raise StaleSetting('Restore this record to add an observation.')
    now = stamp()
    connection.exec_driver_sql('''
        INSERT INTO culture_observation (id, recorded_at, culture_id, observed_on,
                                         note, observed_percent, measurements_json)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    ''', (observation_id, now, *values))
    connection.execute(text('UPDATE record SET updated_at=:now WHERE id=:id'), {'id': identifier, 'now': now})
