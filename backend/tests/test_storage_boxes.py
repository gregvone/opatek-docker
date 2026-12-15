import pytest
from datetime import date

from opatek.persistence.database import StaleSetting
from opatek.services import boom_room, cultures, dashboard, grows, recipes, storage_boxes
from test_cultures import database, registration, strain
from test_grows import ready_spawn, request_fields


def members(database, room):
    return {item['id'] for item in storage_boxes.snapshot(database, room)['items']}


def test_status_change_moves_one_plate_and_preserves_all_four_histories(database):
    strain_id = strain(database)['id']
    plates = cultures.register_cultures(database, registration(strain_id, quantity=4))
    identifiers = {item['id'] for item in plates}
    histories = {identifier: cultures.get_culture(database, identifier)['history'] for identifier in identifiers}
    moved = plates[0]['id']
    assert members(database, 'dark-box') == identifiers
    assert members(database, 'chill-box') == set()

    cultures.change_lifecycle(database, moved, {'revision': 1, 'confirmed': True, 'lifecycle': 'ready'})
    assert members(database, 'dark-box') == identifiers - {moved}
    assert members(database, 'chill-box') == {moved}
    for identifier, history in histories.items():
        actual = cultures.get_culture(database, identifier)['history']
        if identifier == moved:
            assert actual[1:] == history
            assert (actual[0]['previous_value'], actual[0]['new_value']) == ('growing', 'ready')
        else:
            assert actual == history


def test_storage_types_and_room_temperature(database):
    strain_id = strain(database)['id']
    [plate] = cultures.register_cultures(database, registration(strain_id))
    [jar] = cultures.register_cultures(database, registration(strain_id, culture_type='liquid', form='Jar', starting_ml=20, capacity_ml=25))
    [syringe] = cultures.register_cultures(database, registration(
        strain_id, culture_type='liquid', form='Syringe', syringe_content='spores', starting_ml=2,
    ))
    assert members(database, 'dark-box') == {plate['id'], jar['id']}
    assert members(database, 'chill-box') == {syringe['id']}

    cultures.change_lifecycle(database, plate['id'], {'revision': 1, 'confirmed': True, 'lifecycle': 'ready'})
    assert members(database, 'chill-box') == {plate['id'], syringe['id']}
    [slant] = cultures.register_cultures(database, registration(
        strain_id, culture_type='slant', form='Slant',
        sources=[{'source_id': plate['id'], 'certainty': 'confirmed'}],
    ))
    assert members(database, 'chill-box') == {syringe['id'], slant['id']}
    with database.write() as connection:
        connection.exec_driver_sql('UPDATE liquid_volume SET remaining_ul=0 WHERE culture_id=?', (syringe['id'],))
    assert members(database, 'chill-box') == {slant['id']}

    change = storage_boxes.TemperatureChange(temperature_f=74.5, revision=0)
    assert storage_boxes.set_temperature(database, 'dark-box', change) == {'temperature_f': 74.5, 'revision': 1}
    with pytest.raises(StaleSetting, match='temperature changed'):
        storage_boxes.set_temperature(database, 'dark-box', change)
    assert storage_boxes.snapshot(database, 'chill-box')['temperature'] == {'temperature_f': None, 'revision': 0}
    assert dashboard.read_dashboard(database)['rooms'] == {
        'dark-box': {'count': 1, 'temperature_f': 74.5},
        'boom-room': {'count': 0, 'temperature_f': None},
        'chill-box': {'count': 1, 'temperature_f': None},
    }


def test_container_membership_and_saved_spore_print(database, monkeypatch):
    monkeypatch.setattr(grows, 'stamp', lambda: '2026-01-05T12:00:00+00:00')
    mix = recipes.create_recipe(database, request_fields(category='substrate', name='Fixture mix', mix='Fixture'))
    [grow] = grows.register_independent_containers(database, request_fields(
        source_id=ready_spawn(database)['id'], quantity=1, ratio='1:2', recipe_id=mix['id'],
    ))['items']
    assert members(database, 'dark-box') == {grow}
    assert boom_room.snapshot(database)['items'] == []
    for revision, lifecycle in enumerate(('ready', 'pinning', 'fruiting'), start=1):
        grows.change_container_lifecycle(database, grow, {
            'revision': revision, 'confirmed': True, 'lifecycle': lifecycle,
        })
        assert members(database, 'dark-box') == set()
        assert [item['id'] for item in boom_room.snapshot(database)['items']] == [grow]
        assert dashboard.read_dashboard(database)['rooms']['boom-room']['count'] == 1
    assert len(boom_room.snapshot(database)['history']) == 1

    flush = request_fields(started_on='2026-01-05')
    grows.add_flush(database, grow, flush)
    [print_record] = cultures.register_cultures(database, request_fields(
        culture_type='spores', form='Print', name='Collected print', origin='Recorded from flush',
        acquired_on='2026-01-06', flush_id=flush['request_id'],
    ))
    assert members(database, 'chill-box') == {print_record['id']}
    item = grows.get_container(database, grow)
    with database.engine.connect() as connection:
        preview = grows.container_discard_preview(connection, grow)
    grows.discard_container(database, grow, {'revision': item['revision'], 'confirmed': True,
        'preview': preview['preview'], 'reason': 'contaminated', 'observed_on': date.today()})
    room = boom_room.snapshot(database)
    assert room['items'] == []
    assert len(room['history']) == 1 and room['history'][0]['left_at'] is not None
