from datetime import date, timedelta
from uuid import uuid4

import pytest
from alembic import command

from opatek.persistence.database import Database, StaleSetting, allocate_identity, make_engine, migration_config
from opatek.services import cultures, dashboard, grows, lineage, material_alerts, material_workflow, recipes
from pydantic import ValidationError
from opatek.services.collection import insert_strain
from test_grows import db, ready_spawn, request_fields
from test_inventory import registration


def source(item):
    return [{'source_id': item['id'], 'certainty': 'confirmed'}]


def ready(db, item):
    return cultures.change_lifecycle(db, item['id'], {
        'revision': item['revision'], 'confirmed': True, 'lifecycle': 'ready',
    })


def test_measured_draws_recipe_and_capacity(db):
    [agar] = cultures.register_cultures(db, registration(db))
    agar = ready(db, agar)
    base = {'strain_id': agar['strain_id']}
    jar_command = registration(db, **base, culture_type='liquid', form='Jar',
                               capacity_ml='250', starting_ml='100.500', sources=source(agar))
    with pytest.raises(StaleSetting, match='capacity'):
        cultures.register_cultures(db, {**jar_command, 'starting_ml': '251'})
    [jar] = cultures.register_cultures(db, jar_command)
    assert (jar['capacity_ml'], jar['remaining_ml'], jar['lifecycle']) == (250, 100.5, 'growing')
    jar = ready(db, jar)

    draw = registration(db, **base, culture_type='liquid', form='Syringe',
                        draw_per_item_ml='5.125', quantity=2, sources=source(jar))
    with pytest.raises(StaleSetting, match='enough liquid'):
        cultures.register_cultures(db, {**draw, 'draw_per_item_ml': '60'})
    assert cultures.get_culture(db, jar['id'])['remaining_ml'] == 100.5
    syringes = cultures.register_cultures(db, draw)
    assert [item['remaining_ml'] for item in syringes] == [5.125, 5.125]
    assert cultures.register_cultures(db, draw) == syringes
    remaining = cultures.get_culture(db, jar['id'])
    assert remaining['remaining_ml'] == 90.25
    assert [(item['quantity'], item['per_item_ml']) for item in remaining['draws']] == [(2, 5.125)]

    assert {item['lifecycle'] for item in syringes} == {'ready'}
    syringe = syringes[0]
    spawn = registration(db, **base, culture_type='spawn', form='Bag', draw_per_item_ml='2',
                         quantity=2, sources=source(syringe))
    with pytest.raises(StaleSetting, match='Spawn Seed recipe'):
        cultures.register_cultures(db, spawn)
    recipe = recipes.create_recipe(db, request_fields(category='spawn', name='Bag mix', mix='Fixture notes'))
    with pytest.raises(StaleSetting, match='syringe'):
        cultures.register_cultures(db, {**spawn, 'sources': source(jar), 'recipe_id': recipe['id']})
    bags = cultures.register_cultures(db, {**spawn, 'recipe_id': recipe['id']})
    assert [(item['recipe_id'], item['lifecycle']) for item in bags] == [(recipe['id'], 'growing')] * 2
    assert cultures.get_culture(db, syringe['id'])['remaining_ml'] == 1.125
    [new_jar] = cultures.register_cultures(db, {**jar_command, 'request_id': str(uuid4()),
        'sources': source(syringe), 'draw_per_item_ml': '1.125'})
    assert new_jar['remaining_ml'] == 100.5
    assert cultures.get_culture(db, syringe['id'])['remaining_ml'] == 0


def test_slant_registration_use_and_discard(db):
    [growing] = cultures.register_cultures(db, registration(db))
    strain = {'strain_id': growing['strain_id']}
    slant_command = registration(db, **strain, name='Stored slant', culture_type='slant',
                                 form='Slant', sources=source(growing))
    with pytest.raises(ValidationError, match='one confirmed Ready agar'):
        cultures.register_cultures(db, {**slant_command, 'sources': []})
    with pytest.raises(ValidationError, match='one individual culture slant'):
        cultures.register_cultures(db, {**slant_command, 'quantity': 2})
    with pytest.raises(StaleSetting, match='Ready agar'):
        cultures.register_cultures(db, slant_command)

    agar = ready(db, growing)
    [slant] = cultures.register_cultures(db, slant_command)
    assert cultures.register_cultures(db, slant_command) == [slant]
    assert slant['code'].startswith('SL-')
    assert (slant['lifecycle'], slant['capacity_ml'], slant['remaining_ml']) == ('saved', None, None)
    assert cultures.get_culture(db, slant['id'])['next_states'] == ['discarded']
    assert not any(slant['id'] == row['id'] for row in dashboard.read_dashboard(db)['active'])

    with pytest.raises(StaleSetting, match='only.*jars'):
        cultures.register_cultures(db, registration(db, **strain, sources=source(slant)))
    with pytest.raises(StaleSetting, match='only.*jars'):
        cultures.register_cultures(db, registration(db, **strain, culture_type='liquid', form='Syringe',
                                                   starting_ml='2', sources=source(slant)))
    with pytest.raises(StaleSetting, match='only.*jars'):
        lineage.record_source(db, agar['id'], {**source(slant)[0], 'request_id': str(uuid4())})
    with pytest.raises(StaleSetting, match='single agar source'):
        lineage.record_source(db, slant['id'], {**source(agar)[0], 'request_id': str(uuid4())})

    jar_command = registration(db, **strain, culture_type='liquid', form='Jar', sources=source(slant),
                               capacity_ml='25', starting_ml='20')
    with pytest.raises(StaleSetting, match='requires a liquid culture source'):
        cultures.register_cultures(db, {**jar_command, 'draw_per_item_ml': '1'})
    [jar] = cultures.register_cultures(db, jar_command)
    stored = cultures.get_culture(db, slant['id'])
    assert (stored['lifecycle'], stored['revision'], stored['draws']) == ('saved', 1, [])
    graph = lineage.read_lineage(db, slant['id'])
    assert {(edge['source_id'], edge['child_id'], edge['certainty']) for edge in graph['edges']} == {
        (agar['id'], slant['id'], 'confirmed'), (slant['id'], jar['id'], 'confirmed'),
    }

    with db.engine.connect() as connection:
        preview = material_workflow.discard_preview(connection, slant['id'])
    discarded = material_workflow.discard(db, slant['id'], {
        'revision': preview['revision'], 'confirmed': True, 'preview': preview['preview'],
        'reason': 'accidental_damage', 'note': 'Fixture drop',
    })
    assert (discarded['lifecycle'], discarded['next_states']) == ('discarded', [])
    assert [(event['previous_value'], event['new_value']) for event in discarded['history']] == [
        ('saved', 'discarded'),
    ]
    assert lineage.read_lineage(db, slant['id'])['edges'] == graph['edges']
    with pytest.raises(StaleSetting, match='terminal'):
        cultures.register_cultures(db, {**jar_command, 'request_id': str(uuid4())})


def test_syringe_usage_origin_and_empty_alerts(db):
    [agar] = cultures.register_cultures(db, registration(db))
    agar = ready(db, agar)
    base = {'strain_id': agar['strain_id']}
    [jar] = cultures.register_cultures(db, registration(
        db, **base, culture_type='liquid', form='Jar', starting_ml='20', capacity_ml='25',
    ))
    jar = ready(db, jar)
    material_alerts.update_settings(db, {'revision': 0, 'thresholds': {'jar_low': 18}})
    received = registration(db, **base, culture_type='liquid', form='Syringe',
                            syringe_content='spores', starting_ml='1.250')
    with pytest.raises(ValidationError, match='must be received'):
        cultures.register_cultures(db, {**received, 'sources': source(jar), 'draw_per_item_ml': 1})
    with pytest.raises(ValidationError, match='must be received'):
        cultures.register_cultures(db, {**received, 'sources': source(agar)})
    [spore_syringe] = cultures.register_cultures(db, received)
    identifier = spore_syringe['id']
    assert (spore_syringe['lifecycle'], spore_syringe['syringe_content']) == ('ready', 'spores')
    assert cultures.get_culture(db, identifier)['next_states'] == []
    with pytest.raises(StaleSetting, match='unavailable'):
        cultures.change_lifecycle(db, identifier, {
            'revision': 1, 'lifecycle': 'consumed', 'confirmed': True,
        })
    with pytest.raises(StaleSetting, match='must be received'):
        lineage.record_source(db, identifier, {**source(agar)[0], 'request_id': str(uuid4())})
    with pytest.raises(StaleSetting, match='liquid culture source'):
        cultures.register_cultures(db, registration(
            db, **base, sources=source(spore_syringe), draw_per_item_ml=1,
        ))

    usage = {'revision': 1, 'request_id': str(uuid4()), 'used_ml': '1.250'}
    with pytest.raises(StaleSetting, match='remaining volume'):
        cultures.use_syringe(db, identifier, {**usage, 'used_ml': '1.251'})
    saved = cultures.use_syringe(db, identifier, usage)
    assert (saved['remaining_ml'], saved['revision'], saved['lifecycle']) == (0, 2, 'ready')
    assert [(row['id'], row['used_ml']) for row in saved['syringe_usage']] == [(usage['request_id'], 1.25)]
    assert cultures.use_syringe(db, identifier, usage) == saved
    with pytest.raises(StaleSetting, match='used with different values'):
        cultures.use_syringe(db, identifier, {**usage, 'used_ml': '1'})
    with pytest.raises(StaleSetting, match='changed'):
        cultures.use_syringe(db, identifier, {**usage, 'request_id': str(uuid4())})
    with pytest.raises(StaleSetting, match='liquid remaining'):
        lineage.record_source(db, agar['id'], {'source_id': identifier, 'certainty': 'confirmed',
                                             'request_id': str(uuid4())})
    with pytest.raises(StaleSetting, match='separate replacement'):
        cultures.measure_culture_volume(db, identifier, {'revision': 2, 'remaining_ml': 4})
    assert {item['key'] for item in dashboard.read_dashboard(db)['stage_alerts']} == {'syringe_empty'}

    draw_command = registration(db, **base, culture_type='liquid', form='Syringe',
                                draw_per_item_ml='3.125', sources=source(jar))
    [replacement] = cultures.register_cultures(db, draw_command)
    assert replacement['id'] != identifier
    assert (replacement['remaining_ml'], replacement['syringe_content'], replacement['lifecycle']) == (3.125, 'culture', 'ready')
    assert cultures.register_cultures(db, draw_command) == [replacement]
    assert cultures.get_culture(db, jar['id'])['remaining_ml'] == 16.875
    assert {(item['key'], item['id']) for item in dashboard.read_dashboard(db)['stage_alerts']} == {
        ('syringe_empty', identifier), ('jar_low', jar['id']),
    }


def test_upgrade_preserves_legacy_syringe_lineage_and_lifecycle_history(tmp_path):
    database = Database(tmp_path)
    database.path.parent.mkdir()
    engine = make_engine(database.path)
    now = '2026-01-05T00:00:00+00:00'
    try:
        with engine.begin() as connection:
            command.upgrade(migration_config(connection), '0012_material_workflows')
            strain_id = insert_strain(connection, {
                'name': 'Upgrade strain fixture', 'species_label': 'Test', 'notes': '', 'reference_id': None,
            })
            ids = {}
            for name, form, state, capacity, remaining in (
                ('jar', 'Jar', 'ready', 20000, 10000),
                ('new', 'Syringe', 'growing', None, 6000),
                ('spent', 'Syringe', 'consumed', None, 0),
            ):
                identifier, code = allocate_identity(connection, 'culture', code_prefix='LC')
                ids[name] = (identifier, code)
                registration_id = str(uuid4())
                connection.exec_driver_sql(
                    "INSERT INTO record (id, code, kind, title, created_at, updated_at, revision) "
                    "VALUES (?, ?, 'culture', ?, ?, ?, 2)", (identifier, code, name, now, now),
                )
                connection.exec_driver_sql(
                    'INSERT INTO culture_registration (id, payload_hash, recorded_at) VALUES (?, ?, ?)',
                    (registration_id, 'test', now),
                )
                connection.exec_driver_sql(
                    "INSERT INTO culture VALUES (?, ?, ?, 'liquid', ?, '2026-01-05', 'Test', '', '', '', ?)",
                    (identifier, strain_id, registration_id, form, state),
                )
                connection.exec_driver_sql('INSERT INTO liquid_volume VALUES (?, ?, ?)',
                                           (identifier, capacity, remaining))
            connection.exec_driver_sql(
                "INSERT INTO culture_lineage VALUES (?, ?, ?, 'confirmed', '', ?)",
                (str(uuid4()), ids['jar'][0], ids['new'][0], now),
            )
            connection.exec_driver_sql(
                "INSERT INTO culture_event (culture_id, revision, action, previous_value, new_value, reason, recorded_at) VALUES (?, 2, 'lifecycle', 'ready', 'consumed', '', ?)",
                (ids['spent'][0], now),
            )
    finally:
        engine.dispose()

    database.initialize()
    try:
        assert database.revision == '0039_generic_spool_job_ids'
        new = cultures.get_culture(database, ids['new'][0])
        assert (new['code'], new['lifecycle'], new['remaining_ml'], new['next_states']) == (
            ids['new'][1], 'ready', 6, [],
        )
        [edge] = lineage.read_lineage(database, new['id'])['edges']
        assert (edge['source_id'], edge['child_id']) == (ids['jar'][0], new['id'])
        spent = cultures.get_culture(database, ids['spent'][0])
        assert (spent['code'], spent['lifecycle'], spent['remaining_ml']) == (ids['spent'][1], 'consumed', 0)
        assert [(event['previous_value'], event['new_value']) for event in spent['history']] == [('ready', 'consumed')]
        assert len(list((tmp_path / 'backups/upgrades').glob('*.sqlite3'))) == 1
    finally:
        database.close()


def test_flush_prints_and_manual_stage(db, monkeypatch):
    donor = ready_spawn(db)
    monkeypatch.setattr(grows, 'stamp', lambda: '2026-01-05T12:00:00+00:00')
    recipe = recipes.create_recipe(db, request_fields(category='substrate', name='Mix', mix='Fixture notes'))
    [container] = grows.register_independent_containers(db, request_fields(
        quantity=1, source_id=donor['id'], recipe_id=recipe['id'], ratio='1:2',
    ))['items']
    material_alerts.update_settings(db, {'revision': 0, 'thresholds': {'container_growing': 1, 'container_ready': 1, 'container_pinning': 1}})
    alerts = lambda: [item['key'] for item in dashboard.read_dashboard(db, today=date(2026, 1, 6))['stage_alerts']]
    assert alerts() == ['container_growing']
    with pytest.raises(StaleSetting, match='unavailable'):
        grows.change_container_lifecycle(db, container, {'revision': 1, 'confirmed': True, 'lifecycle': 'fruiting'})
    result = grows.change_container_lifecycle(db, container, {'revision': 1, 'confirmed': True, 'lifecycle': 'ready'})
    assert result['next_states'] == ('pinning', 'fruiting', 'discarded')
    assert alerts() == ['container_ready']
    result = grows.change_container_lifecycle(db, container, {'revision': 2, 'confirmed': True, 'lifecycle': 'pinning'})
    assert result['lifecycle'] == 'pinning' and result['next_states'] == ('fruiting', 'discarded')
    assert alerts() == ['container_pinning']
    grows.change_container_lifecycle(db, container, {'revision': 3, 'confirmed': True, 'lifecycle': 'fruiting'})
    assert alerts() == []
    flush = request_fields(started_on='2026-01-05')
    grows.add_flush(db, container, flush)
    with pytest.raises(StaleSetting, match='from a fruiting container flush'):
        cultures.register_cultures(db, registration(db, culture_type='spores'))
    command = request_fields(culture_type='spores', form='Print', name='Collected print',
                             origin='Recorded from flush', acquired_on='2026-01-06', flush_id=flush['request_id'])
    [print_record] = cultures.register_cultures(db, command)
    assert (print_record['strain_id'], print_record['lifecycle'], print_record['flush_sequence'],
            print_record['flush_container_id']) == (donor['strain_id'], 'saved', 1, container)
    assert grows.get_container(db, container)['flushes'][0]['prints'][0]['id'] == print_record['id']
    assert cultures.register_cultures(db, command) == [print_record]
    assert cultures.get_culture(db, print_record['id'])['next_states'] == []
    [agar] = cultures.register_cultures(db, registration(
        db, strain_id=donor['strain_id'], sources=source(print_record),
    ))
    assert agar['lifecycle'] == 'growing'


def test_alert_defaults_overrides_and_remaining_volume(db):
    [jar] = cultures.register_cultures(db, registration(db, culture_type='liquid', form='Jar',
                                                       capacity_ml='250', starting_ml='5.5'))
    material_alerts.update_settings(db, {'revision': 0, 'thresholds': {'jar_age': 3, 'jar_low': 6, 'jar_growing': 4}})
    start = date.fromisoformat(jar['acquired_on'])
    due = start + timedelta(days=4)
    assert {item['key'] for item in dashboard.read_dashboard(db, today=due)['stage_alerts']} == {
        'jar_age', 'jar_low', 'jar_growing',
    }
    material_alerts.update_settings(db, {'revision': 0, 'thresholds': {'jar_age': None, 'jar_low': 5}}, jar['id'])
    assert [item['key'] for item in dashboard.read_dashboard(db, today=due)['stage_alerts']] == ['jar_growing']
    cultures.measure_culture_volume(db, jar['id'], {'revision': 1, 'capacity_ml': 250, 'remaining_ml': 5})
    assert {item['key'] for item in dashboard.read_dashboard(db, today=due)['stage_alerts']} == {'jar_growing', 'jar_low'}
