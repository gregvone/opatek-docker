import sqlite3
import time
from contextlib import closing
from csv import DictReader
from datetime import datetime
from io import StringIO
from uuid import uuid4
from zipfile import ZipFile

from alembic import command
from fastapi.testclient import TestClient

from opatek.main import create_app
from opatek.persistence.backup import create_backup
from opatek.persistence.database import Database, make_engine, migration_config
from opatek.services import ac_infinity, boom_room, cultures, grows, recipes, room_analysis
from opatek.services.collection import create_strain, stamp
from test_grows import db, ready_spawn, request_fields, update_state


def wait_for(check):
    for _ in range(100):
        result = check()
        if result:
            return result
        time.sleep(0.03)
    raise AssertionError('Timed out waiting for the requested monitor state.')


def test_boom_room_survives_cloud_outage_and_keeps_private_connection(db, monkeypatch):
    token = 'synthetic123private'
    secret = 'test-only-password'
    now = 1_800_000_000_000
    online = True

    def vendor(path, fields, auth=None):
        if path == '/api/user/appUserLogin':
            assert fields == {'appEmail': 'test@example.org', 'appPasswordl': secret}
            assert auth is None
            return {'appId': token}
        assert path == '/api/user/devInfoListAll'
        assert fields == {'userId': token} and auth == token
        if not online:
            raise ac_infinity.CloudError('AC Infinity connection unavailable.')
        return [{'devId': 'controller-1', 'devName': 'Fixture controller', 'online': 1,
                 'deviceInfo': {'temperature': 2112, 'humidity': 8645}}]

    monkeypatch.setattr(ac_infinity, 'cloud_post', vendor)
    monkeypatch.setattr(boom_room, 'now_ms', lambda: now)
    mix = recipes.create_recipe(db, request_fields(category='substrate', name='Fixture mix', mix='Fixture'))
    [grow, sibling, extra] = grows.register_independent_containers(db, request_fields(
        source_id=ready_spawn(db)['id'], quantity=3, ratio='1:2', recipe_id=mix['id'],
    ))['items']
    path = '/api/v1/'
    key_path = db.root / 'fixture-ac-infinity-key'
    key_path.write_bytes(b'k' * 32)
    monitor = ac_infinity.Monitor(db, store=ac_infinity.DockerSecretStore(db.root, key_path))
    with TestClient(create_app(database=db, monitor=monitor), base_url='http://127.0.0.1') as client:
        headers = {'X-OpaTEK-Client': 'web', 'Origin': 'http://127.0.0.1'}
        csrf = client.get(path + 'session', headers=headers).json()['csrf_token']
        assert client.put(path + 'containers/' + grow + '/lifecycle', headers=headers, json={}).status_code in (403, 422)
        headers['X-OpaTEK-CSRF'] = csrf

        def get(route):
            response = client.get(path + route, headers=headers)
            assert response.status_code == 200, response.text
            return response.json()

        assert get('boom-room')['connection']['status'] == 'disconnected'
        assert get('boom-room/current') == {'status': 'disconnected', 'last': None}
        assert get('boom-room')['items'] == []
        update_state(db, grow, 'ready')
        update_state(db, sibling, 'ready')
        assert {row['id'] for row in get('boom-room')['items']} == {grow, sibling}
        assert {row['id'] for row in get('storage-boxes/dark-box')['items']} == {extra}

        bad = client.post(path + 'ac-infinity/discover', headers=headers, json={'email': '', 'password': secret})
        assert bad.status_code == 422 and secret not in bad.text
        response = client.post(path + 'ac-infinity/discover', headers=headers,
                               json={'email': 'test@example.org', 'password': secret})
        assert response.status_code == 200 and token not in response.text
        setup = response.json()
        assert setup['controllers'] == [{'id': 'controller-1', 'name': 'Fixture controller'}]
        now += 1
        saved = client.put(path + 'ac-infinity', headers=headers, json={
            'setup_id': setup['setup_id'], 'controller_id': 'controller-1', 'interval': 60,
        })
        assert saved.status_code == 200 and token not in saved.text
        first = wait_for(lambda: get('boom-room')['last'])
        assert (first['temperature_c'], first['humidity'], first['gap_before']) == (21.12, 86.45, 0)

        current = {'recorded_at': now, 'temperature_c': 21.12, 'humidity': 86.45}
        wait_for(lambda: get('boom-room/current')['status'] == 'connected')
        assert get('boom-room/current') == {'status': 'connected', 'last': current}

        online = False
        now += 60_000
        assert client.post(path + 'ac-infinity/test', headers=headers).status_code == 200
        wait_for(lambda: get('ac-infinity')['status'] == 'unavailable')
        assert get('boom-room')['last'] == first
        assert get('boom-room/current') == {'status': 'unavailable', 'last': current}
        update_state(db, grow, 'pinning', 2)
        assert {row['id'] for row in get('boom-room')['items']} == {grow, sibling}

        online = True
        now += 10_000
        assert client.post(path + 'ac-infinity/test', headers=headers).status_code == 200
        wait_for(lambda: get('ac-infinity')['status'] == 'connected')
        results = get('boom-room?container_id=' + grow)
        assert [reading['gap_before'] for reading in results['readings']] == [1, 1]
        assert [placement['rack'] for placement in results['history']] == [None]
        assert results['history'][0]['left_at'] is None

        now += 10_000
        update_state(db, grow, 'discarded', 3)
        assert [row['id'] for row in get('boom-room')['items']] == [sibling]
        assert get('boom-room?container_id=' + grow)['history'][0]['left_at'] == now
        assert client.delete(path + 'ac-infinity', headers=headers).json()['status'] == 'disconnected'
        assert len(get('boom-room')['readings']) == 2
        assert get('boom-room/current') == {'status': 'disconnected', 'last': None}

    store = ac_infinity.DockerSecretStore(db.root, key_path)
    store.save(ac_infinity.Connection(token, 'controller-1', 'Fixture controller', 60))
    assert store.load().token == token and token.encode() not in store.path.read_bytes()
    with closing(sqlite3.connect(db.path)) as connection:
        assert connection.execute('SELECT COUNT(*) FROM room_reading').fetchone() == (2,)
        assert connection.execute('PRAGMA foreign_key_check').fetchall() == []
    db.close()
    assert token.encode() not in db.path.read_bytes()
    backup = db.root / 'fixture.opatek.zip'
    create_backup(db.root, backup)
    with ZipFile(backup) as archive:
        assert not any('ac-infinity' in name or 'fixture-ac-infinity-key' in name for name in archive.namelist())


def test_sampled_equipment_vpd_flush_summary_and_csv(db, monkeypatch):
    now = int(datetime(2026, 11, 17, 12).timestamp() * 1000)
    monkeypatch.setattr(boom_room, 'now_ms', lambda: now)
    equipment = [
        {'port': 1, 'portName': 'Exhaust', 'online': 1, 'loadState': '1', 'speak': 4},
        {'port': '2', 'portName': 'Mist', 'online': '1', 'loadState': 0, 'speak': '0'},
    ]
    vpd = 95

    def vendor(path, fields, auth=None):
        if path.endswith('appUserLogin'):
            return {'appId': 'fixtureToken'}
        return [{'devId': 'fixture', 'devName': 'Wi-Fi fixture', 'online': 1,
                 'deviceInfo': {'temperature': 2000, 'humidity': 6000, 'vpdnums': vpd,
                                'ports': equipment}}]

    monkeypatch.setattr(ac_infinity, 'cloud_post', vendor)
    mix = recipes.create_recipe(db, request_fields(category='substrate', name='Analysis mix', mix='Fixture'))
    [grow] = grows.register_independent_containers(db, request_fields(
        source_id=ready_spawn(db)['id'], quantity=1, ratio='1:2', recipe_id=mix['id'],
    ))['items']
    flush = request_fields(started_on='2026-11-17')
    grows.add_flush(db, grow, flush)
    flush_id = flush['request_id']
    grows.add_harvest(db, grow, flush_id, request_fields(occurred_on='2026-11-17', fresh_g='12.875', dry_g='0'))
    update_state(db, grow, 'ready')
    boom_room.save_reading(db, 'fixture', 20, 60, 60, False)

    key_path = db.root / 'fixture-ac-infinity-key'
    key_path.write_bytes(b'k' * 32)
    monitor = ac_infinity.Monitor(db, store=ac_infinity.DockerSecretStore(db.root, key_path))
    with TestClient(create_app(database=db, monitor=monitor), base_url='http://127.0.0.1') as client:
        api = '/api/v1/'
        headers = {'X-OpaTEK-Client': 'web', 'Origin': 'http://127.0.0.1'}
        headers['X-OpaTEK-CSRF'] = client.get(api + 'session', headers=headers).json()['csrf_token']

        def get(route, **params):
            response = client.get(api + route, headers=headers, params=params)
            assert response.status_code == 200, response.text
            return response.json()

        def tick(milliseconds=60_000):
            nonlocal now
            now += milliseconds
            client.post(api + 'ac-infinity/test', headers=headers).raise_for_status()
            wait_for(lambda: get('boom-room')['last']['recorded_at'] == now)

        setup = client.post(api + 'ac-infinity/discover', headers=headers,
                            json={'email': 'fixture@example.org', 'password': 'fixture'})
        setup.raise_for_status()
        now += 60_000
        client.put(api + 'ac-infinity', headers=headers, json={
            'setup_id': setup.json()['setup_id'], 'controller_id': 'fixture', 'interval': 60,
        }).raise_for_status()
        wait_for(lambda: get('ac-infinity')['ports'])
        assert get('ac-infinity')['ports'] == [{'port': 1, 'name': 'Exhaust'}, {'port': 2, 'name': 'Mist'}]
        settings = {'controller_id': 'fixture', 'fan_port': 1, 'humidifier_port': 2}
        assert client.put(api + 'ac-infinity/equipment', headers=headers,
                          json={**settings, 'humidifier_port': 1}).status_code == 422
        now += 60_000
        client.put(api + 'ac-infinity/equipment', headers=headers, json=settings).raise_for_status()
        wait_for(lambda: get('boom-room')['last']['fan_level'] == 4)
        current = get('boom-room/current', details=True)
        assert current['status'] == 'connected'
        assert (current['fan_port'], current['humidifier_port']) == (1, 2)
        assert (current['last']['fan_level'], current['last']['humidifier_running']) == (4, 0)
        assert current['last']['controller_vpd_kpa'] == 0.95

        equipment[0].update(loadState=0, speak=0)
        equipment[1].update(loadState=1, speak=3)
        tick()
        equipment[0].update(online=0, loadState=1, speak=9)
        vpd = None
        tick()
        equipment[1].update(loadState=0, speak=0)
        tick(180_000)

        filters = {'container_id': grow, 'flush_id': flush_id}
        room = get('boom-room', **filters)
        samples = room['readings']
        assert [row['fan_running'] for row in samples] == [None, None, 1, 0, None, None]
        assert [row['fan_level'] for row in samples] == [None, None, 4, 0, None, None]
        assert [row['fan_online'] for row in samples[-2:]] == [0, 0]
        assert [row['humidifier_level'] for row in samples] == [None, None, 0, 3, 3, 0]
        assert samples[0]['controller_vpd_kpa'] is None and samples[0]['air_vpd_kpa'] == 0.9353
        assert samples[2]['controller_vpd_kpa'] == 0.95 and samples[-1]['controller_vpd_kpa'] is None
        assert samples[-1]['gap_before'] == 1
        summary = room['summary']
        assert summary['equipment'] == {'fan': {'covered_ms': 60_000, 'running_ms': 60_000},
                                         'humidifier': {'covered_ms': 120_000, 'running_ms': 60_000}}
        assert summary['weights'] == {'wet_mg': 12875, 'dry_mg': 0}
        assert [(event['kind'], event['sequence']) for event in room['events']] == [('flush', 1), ('harvest', 1)]
        assert ac_infinity.DockerSecretStore(db.root, key_path).load().fan_port == 1

        response = client.get(api + 'boom-room/export', headers=headers,
                              params={**filters, 'start': room['start'], 'end': room['end']})
        assert response.status_code == 200 and response.headers['content-type'].startswith('text/csv')
        assert 'fixtureToken' not in response.text
        rows = list(DictReader(StringIO(response.text)))
        assert len(rows) == 8 and rows[0]['fan_running'] == ''
        assert rows[3]['fan_running'] == '0' and rows[3]['fan_level'] == '0'
        assert rows[4]['fan_running'] == '' and rows[4]['fan_online'] == '0'
        assert rows[-1]['wet_grams'] == '12.875' and rows[-1]['dry_grams'] == '0.0'


def test_boom_room_upgrade_preserves_earlier_readings(tmp_path):
    database = Database(tmp_path)
    database.path.parent.mkdir()
    engine = make_engine(database.path)
    try:
        with engine.begin() as connection:
            command.upgrade(migration_config(connection), '0017_boom_room')
            connection.exec_driver_sql('INSERT INTO room_reading VALUES (?,?,?,?,?)',
                                       (1_700_000_000_000, 'legacy', 20, 60, 0))
    finally:
        engine.dispose()
    database.initialize()
    try:
        row = boom_room.snapshot(database, start=1_699_999_999_999, end=1_700_000_000_000)['last']
        assert row['controller_id'] == 'legacy' and row['temperature_c'] == 20 and row['humidity'] == 60
        assert row['air_vpd_kpa'] == 0.9353 and row['controller_vpd_kpa'] is None and row['fan_level'] is None
    finally:
        database.close()


def test_room_upgrade_preserves_placement_intervals_and_temperature(tmp_path):
    database = Database(tmp_path)
    database.path.parent.mkdir()
    database.engine = make_engine(database.path)
    try:
        with database.engine.begin() as connection:
            command.upgrade(migration_config(connection), '0020_culture_slants')
        database.ready = True
        recipe_id = str(uuid4())
        strain = create_strain(database, request_fields(name='Upgrade strain'))
        with database.write() as connection:
            now, registration = stamp(), str(uuid4())
            connection.exec_driver_sql(
                "INSERT INTO recipe (id, category, name, mix) VALUES (?, 'substrate', 'Upgrade mix', 'Fixture')",
                (recipe_id,),
            )
            connection.exec_driver_sql('INSERT INTO container_registration VALUES (?, ?)', (registration, 'fixture'))
            first, second, third = [grows._insert_record(connection, 'container', 'Upgrade container', now) for _ in range(3)]
            connection.exec_driver_sql('''
                INSERT INTO container (record_id, strain_id, registration_id, location, recipe_id, ratio, lifecycle, container_code)
                SELECT id, ?, ?, '', ?, '1:2', 'growing', code FROM record WHERE id IN (?, ?, ?)
            ''', (strain['id'], registration, recipe_id, first, second, third))
            connection.exec_driver_sql("UPDATE container SET lifecycle='ready' WHERE record_id=?", (first,))
            connection.exec_driver_sql(
                'INSERT INTO room_placement (id, container_id, slot, entered_at, left_at) VALUES (?,?,?,?,?)',
                [(11, first, 2, 100, 200), (12, first, 7, 200, None), (13, second, 8, 300, None)],
            )
            command.upgrade(migration_config(connection), '0022_storage_boxes')
            connection.exec_driver_sql(
                "INSERT INTO box_placement (id, record_id, box, position, entered_at) VALUES (21, ?, 'dark-box', 2, 400)",
                (second,),
            )
            connection.exec_driver_sql('UPDATE dark_box_rack SET temperature_f=74.5 WHERE position=2')
    finally:
        database.close()

    database.initialize()
    try:
        with database.engine.connect() as connection:
            rows = connection.exec_driver_sql(
                'SELECT id, container_id, rack, legacy_slot, entered_at, left_at FROM room_placement ORDER BY id'
            ).all()
            assert rows[0] == (11, first, 1, 2, 100, 200)
            cutover = rows[3].entered_at
            assert rows[1:] == [(12, first, 4, 7, 200, cutover), (13, second, 4, 8, 300, cutover),
                                (14, first, None, None, cutover, None)]
            assert connection.exec_driver_sql(
                'SELECT id, record_id, box, position, entered_at, left_at FROM box_placement'
            ).all() == [(21, second, 'dark-box', 2, 400, cutover)]
            assert connection.exec_driver_sql(
                "SELECT temperature_f FROM storage_room_temperature WHERE room='dark-box'"
            ).scalar_one() == 74.5
            assert connection.exec_driver_sql('PRAGMA foreign_key_check').all() == []
        assert [row['id'] for row in boom_room.snapshot(database)['items']] == [first]
        with database.write() as connection:
            connection.exec_driver_sql(
                'INSERT INTO room_reading (recorded_at, controller_id, temperature_c, humidity, gap_before) VALUES (?,?,?,?,?)',
                [(150, 'fixture', 20, 60, 0), (250, 'fixture', 20, 60, 0)],
            )
        readings = boom_room.snapshot(database, first, 100, 400)['readings']
        assert [(row['recorded_at'], row['rack']) for row in readings] == [(150, 1), (250, 4)]
        csv = room_analysis.export_csv(database, first, None, 100, 400, 400)
        assert [row['rack'] for row in DictReader(StringIO(csv))] == ['1', '4']

        update_state(database, third, 'ready')
        assert {row['id'] for row in boom_room.snapshot(database)['items']} == {first, third}
        update_state(database, third, 'discarded', 2)
        history = boom_room.snapshot(database, third)['history']
        assert len(history) == 1 and history[0]['rack'] is None and history[0]['left_at'] is not None

    finally:
        database.close()
