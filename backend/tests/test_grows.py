import sqlite3
from contextlib import closing
from hashlib import sha256
from io import BytesIO
from datetime import date
from uuid import uuid4

import pytest
from alembic import command
from fastapi.testclient import TestClient
from PIL import Image
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
import pillow_heif

from opatek.main import create_app
from opatek.persistence.backup import create_backup, culture_original_name, inspect_archive, restore_backup
from opatek.persistence.database import Database, StaleSetting, make_engine, migration_config
from opatek.services import cultures, grows, inventory, lineage, recipes
from test_inventory import adjust, balance, confirm, consumable, registration


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path)
    database.initialize()
    try:
        yield database
    finally:
        database.close()


def request_fields(**fields):
    return {'request_id': str(uuid4()), **fields}


def batch(db):
    body = request_fields(name='Test grow', opened_on='2026-01-02', notes='Fixture')
    result = grows.create_batch(db, body)
    assert grows.create_batch(db, body) == result
    return result['id']


def ready_spawn(db, **fields):
    [item] = cultures.register_cultures(db, registration(db, culture_type='spawn', form='Bag', **fields))
    return cultures.change_lifecycle(db, item['id'], {'revision': 1, 'confirmed': True, 'lifecycle': 'ready'})


def container_command(source, **fields):
    return request_fields(name='Test container', location='Shelf A', quantity=2,
                          sources=[{'source_id': source['id'], 'certainty': 'possible', 'evidence': 'Fixture note'}],
                          **fields)


def update_state(db, identifier, state, revision=1):
    if state == 'discarded':
        with db.engine.connect() as connection:
            preview = grows.container_discard_preview(connection, identifier)
        if preview['revision'] != revision:
            raise StaleSetting('This test requested a stale discard revision.')
        return grows.discard_container(db, identifier, {
            'revision': revision, 'confirmed': True, 'preview': preview['preview'],
            'reason': 'contaminated', 'observed_on': date.today().isoformat(),
        })
    return grows.change_container_lifecycle(db, identifier,
                                            {'revision': revision, 'confirmed': True, 'lifecycle': state})


def harvest(**fields):
    return request_fields(occurred_on='2026-01-06', **fields)


def test_bulk_rollback_source_validation_and_inventory_dependency(db, monkeypatch):
    item = consumable(db)
    adjust(db, item, '2.5')
    source = ready_spawn(db, inventory={'items': [{'stock_id': item, 'quantity': '0.125'}]})
    [other] = cultures.register_cultures(db, registration(db))
    identifier = batch(db)
    body = container_command(source)

    insert = grows.insert_edge

    def fail_second(connection, edge, child, link, now, **kwargs):
        insert(connection, edge, child, link, now, **kwargs)
        if connection.exec_driver_sql('SELECT COUNT(*) FROM container').scalar_one() == 2:
            raise RuntimeError('Injected after second edge')

    with monkeypatch.context() as patch:
        patch.setattr(grows, 'insert_edge', fail_second)
        with pytest.raises(RuntimeError, match='second edge'):
            grows.register_containers(db, identifier, body)
    assert grows.get_batch(db, identifier)['containers'] == []
    with db.engine.connect() as connection:
        for table in ('container_registration', 'container_lineage'):
            assert connection.exec_driver_sql(f'SELECT count(*) FROM {table}').scalar_one() == 0
        assert connection.exec_driver_sql("SELECT next_value FROM code_counter WHERE kind='container'").scalar_one() == 1

    wrong_strain = {'source_id': other['id'], 'certainty': 'confirmed'}
    with pytest.raises(StaleSetting, match='different strain'):
        grows.register_containers(db, identifier, {**body, 'sources': body['sources'] + [wrong_strain]})
    result = grows.register_containers(db, identifier, body)
    assert len(set(result['items'])) == 2
    assert grows.register_containers(db, identifier, body) == result
    with pytest.raises(StaleSetting, match='different values'):
        grows.register_containers(db, identifier, {**body, 'quantity': 1})
    detail = grows.get_batch(db, identifier)
    assert [(row['code'], row['strain_id'], row['location']) for row in detail['containers']] == [
        ('FC-000001', source['strain_id'], 'Shelf A'), ('FC-000002', source['strain_id'], 'Shelf A'),
    ]
    graph = lineage.read_lineage(db, source['id'])
    assert {edge['child_id'] for edge in graph['edges']} == set(result['items'])
    assert all(edge['evidence'] == 'Fixture note' and edge['certainty'] == 'possible' for edge in graph['edges'])
    assert {node['batch_id'] for node in graph['nodes']} == {identifier, None}
    with pytest.raises(StaleSetting, match='later lineage'):
        inventory.correct_stock(db, source['inventory_activity_id'], confirm())
    assert balance(db) == '2.375'
    cultures.change_archive(db, source['id'], {'revision': 2, 'confirmed': True, 'archived': True, 'reason': 'Test'})
    assert grows.register_containers(db, identifier, body) == result
    with pytest.raises(StaleSetting, match='archived'):
        grows.register_containers(db, identifier, {**body, 'request_id': str(uuid4())})
    assert any(node['archived_at'] for node in lineage.read_lineage(db, result['items'][0])['nodes'])
    with pytest.raises(IntegrityError, match='Wrong grow record kind'), db.write() as connection:
        connection.exec_driver_sql('INSERT INTO grow_batch (record_id, request_id, opened_on, notes) VALUES (?,?,?,?)',
                                   (source['id'], str(uuid4()), '2026-01-02', 'Wrong kind'))


def test_exact_totals_replacements_and_explicit_closure(db):
    source = ready_spawn(db)
    identifier = batch(db)
    first, second = grows.register_containers(db, identifier, container_command(source))['items']
    for container in (first, second):
        update_state(db, container, 'ready')
        update_state(db, container, 'fruiting', revision=2)
    update_state(db, second, 'completed', revision=3)
    detail = grows.get_batch(db, identifier)
    close = {'confirmed': True, 'revision': detail['revision']}
    assert (detail['status'], detail['states']) == ('active', {'fruiting': 1, 'completed': 1})
    assert detail['fresh_g'] is None and detail['dry_g'] is None
    with pytest.raises(StaleSetting, match='every container'):
        grows.close_batch(db, identifier, close)
    assert grows.get_batch(db, identifier)['closed_at'] is None
    archive = {'revision': 3, 'confirmed': True, 'archived': True, 'reason': 'Archive test'}
    assert grows.change_container_archive(db, first, archive)['lifecycle'] == 'fruiting'
    with pytest.raises(StaleSetting, match='every container'):
        grows.close_batch(db, identifier, close)
    assert grows.change_container_archive(db, first, {**archive, 'revision': 4, 'archived': False})['lifecycle'] == 'fruiting'

    flush1, flush2, flush3 = (request_fields(started_on='2026-01-05') for _ in range(3))
    for container, flush in ((first, flush1), (first, flush2), (second, flush3)):
        assert grows.add_flush(db, container, flush) == grows.add_flush(db, container, flush)
    assert [row['sequence'] for row in grows.get_container(db, first)['flushes']] == [1, 2]
    flush_a, flush_b, flush_c = (flush['request_id'] for flush in (flush1, flush2, flush3))
    original = harvest(fresh_g='4.125')
    grows.add_harvest(db, first, flush_a, original)
    grows.add_harvest(db, first, flush_a, harvest(dry_g='0'))
    grows.add_harvest(db, first, flush_b, harvest(fresh_g='1.250', dry_g='0.375'))
    grows.add_harvest(db, second, flush_c, harvest(fresh_g='2.500', dry_g='0.125'))
    replacement = harvest(fresh_g='3.750', correction_of=original['request_id'], note='Corrected scale reading')
    assert grows.add_harvest(db, first, flush_a, replacement) == grows.add_harvest(db, first, flush_a, replacement)
    for invalid in ({}, {'fresh_g': '-1'}, {'dry_g': '0.0001'}, {'fresh_g': 'Infinity'}):
        with pytest.raises(ValidationError):
            grows.add_harvest(db, first, flush_a, harvest(**invalid))
    with pytest.raises(KeyError, match='on this container'):
        grows.add_harvest(db, second, flush_a, harvest(fresh_g='1'))
    with pytest.raises(KeyError, match='Current harvest'):
        grows.add_harvest(db, first, flush_a, {**replacement, 'request_id': str(uuid4())})

    detail = grows.get_batch(db, identifier)
    assert [(row['fresh_g'], row['dry_g']) for row in detail['containers']] == [('5.000', '0.375'), ('2.500', '0.125')]
    [summary] = grows.list_batches(db)
    assert (detail['fresh_g'], detail['dry_g']) == (summary['fresh_g'], summary['dry_g']) == ('7.500', '0.500')
    history = grows.get_container(db, first)['flushes'][0]['harvests']
    assert {row['fresh_g'] for row in history if row['superseded']} == {'4.125'}
    assert any(row['dry_g'] == '0.000' for row in history)
    assert update_state(db, first, 'discarded', revision=5)['archived_at'] is None
    assert grows.get_batch(db, identifier)['status'] == 'completed'
    assert grows.close_batch(db, identifier, close) == grows.close_batch(db, identifier, close)
    with pytest.raises(StaleSetting, match='closed'):
        grows.register_containers(db, identifier, container_command(source))
    with db.engine.connect() as connection:
        assert connection.exec_driver_sql('SELECT COUNT(*) FROM harvest').scalar_one() == 5
        assert connection.exec_driver_sql('PRAGMA foreign_key_check').all() == []


def png():
    image = BytesIO()
    Image.new('RGB', (32, 16), 'green').save(image, format='PNG')
    return image.getvalue()


def heic():
    image = pillow_heif.from_pillow(Image.new('RGB', (32, 16), 'green'))
    orientation = Image.Exif()
    orientation[274] = 6
    image[0].info['exif'] = orientation.tobytes()
    output = BytesIO()
    image.save(output, quality=70)
    return output.getvalue()


def test_event_photo_heic_and_container_timeline(db):
    from opatek.services.culture_photos import PhotoMetadata, read_photo, save_photo

    source = ready_spawn(db)
    batch_id = batch(db)
    command = container_command(source)
    command['quantity'] = 1
    [container] = grows.register_containers(db, batch_id, command)['items']
    flush_command = request_fields(started_on='2026-01-05', note='First flush')
    grows.add_flush(db, container, flush_command)
    harvest_command = harvest(fresh_g='12.500', dry_g='1.250')
    grows.add_harvest(db, container, flush_command['request_id'], harvest_command)
    photo_id = str(uuid4())
    original = heic()
    metadata = PhotoMetadata(flush_id=flush_command['request_id'], caption='Surface at first flush',
                             captured_at='2026-01-05T12:30:00Z')
    saved = save_photo(db, container, photo_id, None, original, metadata=metadata,
                       get_record=grows.get_container_row, details=grows.container_details)
    assert saved['flushes'][0]['photos'][0]['id'] == photo_id
    harvest_photo_id = str(uuid4())
    harvest_metadata = PhotoMetadata(harvest_id=harvest_command['request_id'], caption='Harvest detail')
    saved = save_photo(db, container, harvest_photo_id, None, original, metadata=harvest_metadata,
                       get_record=grows.get_container_row, details=grows.container_details)
    assert saved['flushes'][0]['harvests'][0]['photos'][0]['id'] == harvest_photo_id
    with db.engine.connect() as connection:
        photo = connection.exec_driver_sql(
            'SELECT mime, original_mime, flush_id, harvest_id FROM culture_photo WHERE id=?', (photo_id,)
        ).one()
    assert tuple(photo) == ('image/jpeg', 'image/heic', flush_command['request_id'], None)
    path, mime = read_photo(db, photo_id, thumbnail=False)
    assert mime == 'image/heic' and path.read_bytes() == original
    thumbnail, thumb_mime = read_photo(db, photo_id, thumbnail=True)
    with Image.open(thumbnail) as image:
        assert thumb_mime == 'image/jpeg' and image.size == (16, 32)
    timeline = grows.get_container(db, container)['timeline']
    assert [event['kind'] for event in timeline[:2]] == ['flush', 'harvest']
    harvest_event = next(event for event in timeline if event['kind'] == 'harvest')
    assert harvest_event['values'] == 'Fresh 12.500 g, Dry 1.250 g'
    assert harvest_event['tab'] == 'Flushes & harvests'
    with db.engine.connect() as connection:
        assert connection.exec_driver_sql('PRAGMA foreign_key_check').all() == []
    db.close()
    archive = db.root.parent / 'heif-event-photos.zip'
    create_backup(db.root, archive)
    preview = inspect_archive(archive, db.root)
    assert preview['photo_count'] == 2
    restore_backup(db.root, archive, confirmed=True, expected_sha256=preview['sha256'])
    db.initialize()
    for identifier in (photo_id, harvest_photo_id):
        restored, original_mime = read_photo(db, identifier, thumbnail=False)
        assert original_mime == 'image/heic' and restored.read_bytes() == original


def test_heic_event_photo_upload_api_and_retry(db):
    source = ready_spawn(db)
    batch_id = batch(db)
    command = container_command(source)
    command['quantity'] = 1
    [container] = grows.register_containers(db, batch_id, command)['items']
    flush_command = request_fields(started_on='2026-01-05')
    grows.add_flush(db, container, flush_command)
    harvest_command = harvest(fresh_g='3.125')
    grows.add_harvest(db, container, flush_command['request_id'], harvest_command)
    original = heic()
    photo_id = str(uuid4())
    path = f'/api/v1/containers/{container}/photos/{photo_id}'
    headers = {'X-OpaTEK-Client': 'web', 'Origin': 'http://127.0.0.1'}
    with TestClient(create_app(database=db), base_url='http://127.0.0.1') as client:
        headers['X-OpaTEK-CSRF'] = client.get('/api/v1/session', headers=headers).json()['csrf_token']
        params = {'flush_id': flush_command['request_id'], 'caption': 'A rotated phone photo',
                  'captured_at': '2026-01-05T12:30:00Z'}
        response = client.put(path, params=params, headers=headers, content=original)
        assert response.status_code == 200, response.text
        assert response.json()['flushes'][0]['photos'][0]['caption'] == 'A rotated phone photo'
        assert client.put(path, params=params, headers=headers, content=original).json() == response.json()
        saved = client.get('/api/v1/culture-photos/' + photo_id, headers=headers)
        assert saved.status_code == 200 and saved.headers['content-type'] == 'image/heic'
        assert saved.content == original
        preview = client.get('/api/v1/culture-photos/' + photo_id + '?thumbnail=true', headers=headers)
        assert preview.status_code == 200 and preview.headers['content-type'] == 'image/jpeg'
        with Image.open(BytesIO(preview.content)) as image:
            assert image.size == (16, 32)


def test_guarded_container_media_and_backup(db):
    source = ready_spawn(db)
    identifier = batch(db)
    [container, _] = grows.register_containers(db, identifier, container_command(source))['items']
    flush = request_fields(started_on='2026-01-05')
    grows.add_flush(db, container, flush)
    grows.add_harvest(db, container, flush['request_id'], harvest(dry_g='1.125'))
    original = png()
    observation = request_fields(observed_on='2026-01-05', note='Recorded observation', observed_percent=100)
    photo_id = str(uuid4())
    with TestClient(create_app(database=db), base_url='http://127.0.0.1') as client:
        headers = {'X-OpaTEK-Client': 'web', 'Origin': 'http://127.0.0.1'}
        token = client.get('/api/v1/session', headers=headers).json()['csrf_token']
        path = '/api/v1/containers/' + container
        assert client.post(path + '/observations', headers=headers, json=observation).status_code == 403
        headers['X-OpaTEK-CSRF'] = token
        observed = client.post(path + '/observations', headers=headers, json=observation)
        assert observed.status_code == 200 and observed.json()['lifecycle'] == 'growing'
        upload = path + f"/photos/{photo_id}?observation_id={observation['request_id']}"
        photo = client.put(upload, headers=headers, content=original)
        assert photo.status_code == 200, photo.text
        assert photo.json()['cover_id'] == photo_id
        assert photo.json()['photos'][0]['observation_id'] == observation['request_id']
        assert client.get('/api/v1/culture-photos/' + photo_id).content == original
    grows.change_container_archive(db, container, {'revision': 1, 'confirmed': True, 'archived': True, 'reason': 'Test'})
    before = grows.get_batch(db, identifier)
    db.close()
    archive = db.root / 'm10.zip'
    create_backup(db.root, archive)
    preview = inspect_archive(archive, db.root)
    assert preview['photo_count'] == 1
    restore_backup(db.root, archive, confirmed=True, expected_sha256=preview['sha256'])
    db.initialize()
    assert grows.get_batch(db, identifier) == before
    restored = grows.get_container(db, container)
    assert restored['archived_at'] and restored['photos'][0]['observation_id'] == observation['request_id']
    path = db.root / culture_original_name(photo_id, 'image/png')
    assert sha256(path.read_bytes()).digest() == sha256(original).digest()
    assert before['dry_g'] == '1.125'


def test_m9_upgrade_preserves_existing_attachments_and_ledger(tmp_path):
    path = tmp_path / 'data/app.sqlite3'
    path.parent.mkdir()
    engine = make_engine(path)
    strain_id, culture_id, registration_id, observation_id, photo_id = (str(uuid4()) for _ in range(5))
    original = png()
    checksum = sha256(original).hexdigest()
    media = tmp_path / culture_original_name(photo_id, 'image/png')
    media.parent.mkdir(parents=True)
    media.write_bytes(original)
    try:
        with engine.begin() as connection:
            command.upgrade(migration_config(connection), '0007_inventory')
            for identifier, code, kind in ((strain_id, 'ST-000001', 'personal_strain'), (culture_id, 'CU-000001', 'culture')):
                connection.exec_driver_sql("""
                    INSERT INTO record (id, code, kind, title, created_at, updated_at)
                    VALUES (?, ?, ?, 'M9 fixture', 'now', 'now')
                """, (identifier, code, kind))
            connection.exec_driver_sql('INSERT INTO personal_strain VALUES (?, ?, ?, NULL)', (strain_id, 'Fixture', ''))
            connection.exec_driver_sql('INSERT INTO culture_registration VALUES (?, ?, ?)', (registration_id, 'hash', 'now'))
            connection.exec_driver_sql("""
                INSERT INTO culture (record_id, strain_id, registration_id, culture_type, form, acquired_on, origin, supplier, location, notes)
                VALUES (?, ?, ?, 'agar', 'form', '2026-01-01', 'origin', '', '', '')
            """, (culture_id, strain_id, registration_id))
            connection.exec_driver_sql("INSERT INTO culture_observation VALUES (?,?, '2026-01-05','now','M9 observation',75,'[]')",
                                       (observation_id, culture_id))
            connection.exec_driver_sql("INSERT INTO culture_photo (id,culture_id,observation_id,mime,sha256,size_bytes,width,height,imported_at,is_cover) VALUES (?,?,?,'image/png',?,?,32,16,'now',1)",
                                       (photo_id, culture_id, observation_id, checksum, len(original)))
        prior = Database(tmp_path)
        prior.engine = engine
        prior.ready = True
        adjust(prior, consumable(prior), '4.250')
    finally:
        engine.dispose()
    db = Database(tmp_path)
    try:
        db.initialize()
        result = cultures.get_culture(db, culture_id)
        assert result['cover_id'] == photo_id
        assert result['photos'][0]['observation_id'] == observation_id
        assert result['observations'][0]['note'] == 'M9 observation'
        assert result['observations'][0]['observed_percent'] == 75
        assert media.read_bytes() == original
        assert balance(db) == '4.25' and grows.list_batches(db) == []
        [copy] = (tmp_path / 'backups/upgrades').glob('*.sqlite3')
        with closing(sqlite3.connect(copy)) as saved:
            assert saved.execute('SELECT version_num FROM alembic_version').fetchone() == ('0007_inventory',)
            assert saved.execute('SELECT sha256, observation_id FROM culture_photo').fetchone() == (checksum, observation_id)
            assert saved.execute('SELECT delta FROM stock_movement').fetchone() == (4250,)
    finally:
        db.close()



def test_recipe_links_and_independent_container_comparison(db):
    agar = recipes.create_recipe(db, request_fields(category='agar', name='Agar fixture', mix='Test notes'))
    first = recipes.create_recipe(db, request_fields(category='substrate', name='Mix A', mix='First fixture'))
    second = recipes.create_recipe(db, request_fields(category='substrate', name='Mix B', mix='Second fixture'))
    with pytest.raises(StaleSetting, match='matching mix category'):
        cultures.register_cultures(db, {**registration(db), 'recipe_id': first['id']})
    [source] = cultures.register_cultures(db, {**registration(db), 'recipe_id': agar['id']})
    assert (source['recipe_id'], source['recipe_name'], source['lifecycle']) == (agar['id'], agar['name'], 'growing')
    assert set(cultures.get_culture(db, source['id'])['next_states']) == {'ready', 'discarded'}
    command = request_fields(quantity=2, source_id=source['id'], recipe_id=first['id'], ratio='1:1.75')
    with pytest.raises(ValidationError, match='ratio'):
        grows.register_independent_containers(db, {**command, 'ratio': '0:2'})
    with pytest.raises(StaleSetting, match='Ready spawn bag or jar'):
        grows.register_independent_containers(db, command)
    [unready] = cultures.register_cultures(db, registration(db, culture_type='spawn', form='Jar'))
    with pytest.raises(StaleSetting, match='Ready spawn bag or jar'):
        grows.register_independent_containers(db, {**command, 'source_id': unready['id']})
    source = cultures.change_lifecycle(db, unready['id'], {'revision': 1, 'confirmed': True, 'lifecycle': 'ready'})
    command['source_id'] = source['id']
    with pytest.raises(StaleSetting, match='matching mix category'):
        grows.register_independent_containers(db, {**command, 'recipe_id': agar['id']})
    result = grows.register_independent_containers(db, command)
    items = result['items']
    assert result['records'] == [{'id': identifier, 'code': f'FC-{index:06d}'}
                                 for index, identifier in enumerate(items, 1)]
    assert grows.register_independent_containers(db, command) == result
    assert len(items) == len(set(items)) == 2
    with pytest.raises(StaleSetting, match='different values'):
        grows.register_independent_containers(db, {**command, 'ratio': '1:2'})
    assert grows.list_batches(db) == []
    assert len(grows.list_containers(db)) == 2
    for identifier in items:
        item = grows.get_container(db, identifier)
        assert (item['batch_id'], item['recipe_id'], item['ratio'], item['lifecycle']) == (
            None, first['id'], '1:1.75', 'growing',
        )
        [edge] = lineage.read_lineage(db, identifier)['edges']
        assert (edge['source_id'], edge['child_id'], edge['certainty']) == (source['id'], identifier, 'confirmed')
    flush = request_fields(started_on='2026-01-05')
    grows.add_flush(db, items[0], flush)
    original = harvest(fresh_g='12.500')
    grows.add_harvest(db, items[0], flush['request_id'], original)
    grows.add_harvest(db, items[0], flush['request_id'],
                      harvest(fresh_g='10.125', dry_g='0', correction_of=original['request_id'], note='Corrected'))
    recipes.add_measurements(db, first['id'], {
        'yield': {'amount': '8', 'unit': 'qt'},
        'ingredients': [{'name': 'Fixture ingredient', 'amount': '4', 'unit': 'qt'}],
    })
    assert grows.get_container(db, items[0])['recipe_id'] == first['id']
    comparisons = grows.substrate_results(db)
    assert [(r['id'], r['container_count'], r['fresh_count'], r['dry_count'], r['fresh_g'], r['dry_g'])
            for r in comparisons] == [
        (first['id'], 2, 1, 1, '10.125', '0.000'), (second['id'], 0, 0, 0, None, None),
    ]
    assert [(r['fresh_average_g'], r['dry_average_g']) for r in comparisons] == [('10.13', '0.00'), (None, None)]
    assert comparisons[0]['completed']['container_count'] == 0
    result_rows = grows.substrate_result_detail(db, first['id'])['items']
    assert len(result_rows) == 2
    assert sum(row['fresh_included'] for row in result_rows) == comparisons[0]['fresh_count']
    assert sum(row['dry_included'] for row in result_rows) == comparisons[0]['dry_count']
    corrected = next(row for row in result_rows if row['container_id'] == items[0])
    assert corrected['fresh_g'] == '10.125' and corrected['dry_g'] == '0.000'
    assert corrected['fresh_included'] and corrected['dry_included']
    assert next(row for row in result_rows if row['container_id'] == items[1])['fresh_reason'] == 'No harvest recorded yet.'
    with TestClient(create_app(database=db), base_url='http://127.0.0.1') as client:
        headers = {'X-OpaTEK-Client': 'web', 'Origin': 'http://127.0.0.1'}
        headers['X-OpaTEK-CSRF'] = client.get('/api/v1/session', headers=headers).json()['csrf_token']
        response = client.get(f"/api/v1/recipes/{first['id']}/substrate-results", headers=headers)
        assert response.status_code == 200
        assert response.json() == {'recipe_id': first['id'], 'recipe_name': first['name'],
                                   'view': 'to_date', 'items': result_rows}
    with pytest.raises(StaleSetting, match='unavailable'):
        update_state(db, items[0], 'completed')
    update_state(db, items[0], 'ready')
    update_state(db, items[0], 'fruiting', revision=2)
    update_state(db, items[0], 'completed', revision=3)
    grows.add_harvest(db, items[0], flush['request_id'], harvest(fresh_g='2.000'))
    done = grows.substrate_results(db)[0]['completed']
    assert done == {
        'container_count': 1, 'fresh_count': 1, 'dry_count': 0,
        'fresh_g': '12.125', 'fresh_average_g': '12.13', 'dry_g': None, 'dry_average_g': None,
    }
    completed_rows = grows.substrate_result_detail(db, first['id'], completed_only=True)['items']
    assert sum(row['fresh_included'] for row in completed_rows) == done['fresh_count']
    assert sum(row['dry_included'] for row in completed_rows) == done['dry_count']
    assert next(row for row in completed_rows if row['container_id'] == items[0])['dry_reason'] == 'At least one harvest is missing this weight.'
    with TestClient(create_app(database=db), base_url='http://127.0.0.1') as client:
        headers = {'X-OpaTEK-Client': 'web', 'Origin': 'http://127.0.0.1'}
        headers['X-OpaTEK-CSRF'] = client.get('/api/v1/session', headers=headers).json()['csrf_token']
        response = client.get(f"/api/v1/recipes/{first['id']}/substrate-results?completed=true",
                              headers=headers)
        assert response.status_code == 200 and response.json()['items'] == completed_rows
    update_state(db, items[1], 'ready')
    update_state(db, items[1], 'fruiting', revision=2)
    update_state(db, items[1], 'completed', revision=3)
    done = grows.substrate_results(db)[0]['completed']
    assert (done['container_count'], done['fresh_count'], done['dry_count']) == (2, 1, 0)



def test_recipes_upgrade_keeps_populated_container_relationships(tmp_path):
    path = tmp_path / 'data/app.sqlite3'
    path.parent.mkdir()
    engine = make_engine(path)
    strain, source, batch_id, container, reg, flush, sample, photo, observation = (str(uuid4()) for _ in range(9))
    agar_recipe, substrate_recipe, standalone = (str(uuid4()) for _ in range(3))
    now = '2026-01-05T12:00:00+00:00'
    original = png()
    media = tmp_path / culture_original_name(photo, 'image/png')
    media.parent.mkdir(parents=True)
    media.write_bytes(original)
    try:
        with engine.begin() as connection:
            command.upgrade(migration_config(connection), '0011_recipes')
            for identifier, code, kind in (
                (strain, 'ST-000001', 'personal_strain'), (source, 'CU-000001', 'culture'),
                (batch_id, 'GB-000001', 'grow_batch'), (container, 'FC-000001', 'container'),
                (standalone, 'FC-000002', 'container'),
            ):
                connection.exec_driver_sql(
                    'INSERT INTO record (id,code,kind,title,created_at,updated_at) VALUES (?,?,?,?,?,?)',
                    (identifier, code, kind, code, now, now),
                )
            connection.exec_driver_sql("INSERT INTO personal_strain VALUES (?, 'Test strain', '', NULL)", (strain,))
            connection.exec_driver_sql("INSERT INTO recipe VALUES (?, 'agar', 'Legacy agar mix', 'Fixture')", (agar_recipe,))
            connection.exec_driver_sql("INSERT INTO recipe VALUES (?, 'substrate', 'Legacy substrate mix', 'Fixture')", (substrate_recipe,))
            connection.exec_driver_sql("INSERT INTO culture_registration VALUES (?, 'hash', ?, ?)", (reg, now, agar_recipe))
            connection.exec_driver_sql("""
                INSERT INTO culture (record_id, strain_id, registration_id, culture_type, form, acquired_on,
                                     origin, supplier, location, notes)
                VALUES (?, ?, ?, 'agar', 'Plate', '2026-01-03', 'Fixture', '', '', '')
            """, (source, strain, reg))
            connection.exec_driver_sql("INSERT INTO grow_batch VALUES (?, ?, '2026-01-04', 'Batch notes', NULL)",
                                       (batch_id, str(uuid4())))
            connection.exec_driver_sql("INSERT INTO container_registration VALUES (?, 'hash')", (reg,))
            connection.exec_driver_sql("INSERT INTO container VALUES (?, ?, ?, ?, 'Shelf A', 'fruiting', NULL, NULL)",
                                       (container, batch_id, strain, reg))
            connection.exec_driver_sql("INSERT INTO container VALUES (?, NULL, ?, ?, '', 'growing', ?, '1:2')",
                                       (standalone, strain, reg, substrate_recipe))
            connection.exec_driver_sql("UPDATE record SET revision=2 WHERE id=?", (container,))
            connection.exec_driver_sql("INSERT INTO container_event (container_id,revision,action,previous_value,new_value,reason,recorded_at) VALUES (?,2,'lifecycle','registered','fruiting','',?)",
                                       (container, now))
            connection.exec_driver_sql("INSERT INTO container_lineage VALUES (?,?,?,'confirmed','Legacy source',?)",
                                       (str(uuid4()), source, container, now))
            connection.exec_driver_sql("INSERT INTO flush VALUES (?,?,1,'2026-01-05','Legacy flush')", (flush, container))
            connection.exec_driver_sql("INSERT INTO harvest VALUES (?,?,'2026-01-06',2375,125,NULL,'Legacy harvest',?)",
                                       (sample, flush, now))
            connection.exec_driver_sql("INSERT INTO culture_observation VALUES (?,?,'2026-01-05',?,'Legacy note',80,'[]')",
                                       (observation, container, now))
            connection.exec_driver_sql("INSERT INTO culture_photo (id,culture_id,observation_id,mime,sha256,size_bytes,width,height,imported_at,is_cover) VALUES (?,?,?,'image/png',?,?,32,16,?,1)",
                                       (photo, container, observation, sha256(original).hexdigest(), len(original), now))
            tables = ('record', 'container_lineage', 'container_event', 'flush', 'harvest',
                      'culture_observation', 'culture_photo')
            prior = {table: connection.exec_driver_sql(f'SELECT * FROM {table} ORDER BY rowid').all()
                     for table in tables}
    finally:
        engine.dispose()

    migrated = Database(tmp_path)
    try:
        migrated.initialize()
        item = grows.get_container(migrated, container)
        assert (item['batch_id'], item['location'], item['lifecycle'], item['revision'], item['recipe_id'], item['ratio']) == (
            batch_id, 'Shelf A', 'fruiting', 2, None, None,
        )
        assert cultures.get_culture(migrated, source)['code'] == 'CU-000001'
        assert cultures.get_culture(migrated, source)['recipe_id'] == agar_recipe
        assert grows.get_container(migrated, standalone)['recipe_id'] == substrate_recipe
        assert grows.get_batch(migrated, batch_id)['fresh_g'] == '2.375'
        assert media.read_bytes() == original
        with migrated.engine.connect() as connection:
            assert connection.exec_driver_sql('PRAGMA foreign_keys').scalar_one() == 1
            assert connection.exec_driver_sql('PRAGMA foreign_key_check').all() == []
            for table, rows in prior.items():
                after = connection.exec_driver_sql(f'SELECT * FROM {table} ORDER BY rowid').all()
                expected = [(*row, None, None, None, None, 'image/png', 0) for row in rows] if table == 'culture_photo' else rows
                if table == 'container_event':
                    expected = [(*row, None) for row in rows]
                if table == 'harvest':
                    expected = [(*row, None) for row in rows]
                assert after == expected
        with pytest.raises(IntegrityError, match='Attachment requires a culture or container'):
            with migrated.write() as connection:
                connection.exec_driver_sql(
                    "INSERT INTO culture_observation VALUES (?,?,'2026-01-05',?,'Invalid owner',80,'[]')",
                    (str(uuid4()), strain, now),
                )
        [copy] = (tmp_path / 'backups/upgrades').glob('*.sqlite3')
        with closing(sqlite3.connect(copy)) as saved:
            assert saved.execute('SELECT version_num FROM alembic_version').fetchone() == ('0011_recipes',)
            assert saved.execute('SELECT fresh_mg, dry_mg FROM harvest').fetchone() == (2375, 125)
    finally:
        migrated.close()


@pytest.mark.parametrize('quantity', [1, 2])
def test_register_containers_with_multiple_spawn_sources(db, quantity):
    mix = recipes.create_recipe(db, request_fields(category='substrate', name='Test substrate', mix='Fixture'))
    bag = ready_spawn(db)
    [jar] = cultures.register_cultures(db, registration(
        db, strain_id=bag['strain_id'], culture_type='spawn', form='Jar',
    ))
    other_strain = ready_spawn(db)
    source_ids = [bag['id'], jar['id']]
    creation = request_fields(quantity=quantity, source_ids=source_ids, recipe_id=mix['id'], ratio='1:1')
    path = '/api/v1/containers'

    with TestClient(create_app(database=db), base_url='http://127.0.0.1') as client:
        headers = {'X-OpaTEK-Client': 'web', 'Origin': 'http://127.0.0.1'}
        headers['X-OpaTEK-CSRF'] = client.get('/api/v1/session', headers=headers).json()['csrf_token']
        for invalid in ([], [bag['id'], bag['id']]):
            response = client.post(path, json={**creation, 'source_ids': invalid}, headers=headers)
            assert response.status_code == 422, response.text
        response = client.post(path, json={**creation, 'source_id': bag['id']}, headers=headers)
        assert response.status_code == 422, response.text
        response = client.post(path, json={**creation, 'source_ids': [bag['id'], other_strain['id']]}, headers=headers)
        assert response.status_code == 409, response.text
        response = client.post(path, json=creation, headers=headers)
        assert response.status_code == 409, response.text
        assert grows.list_containers(db) == []
        assert [cultures.get_culture(db, item)['lifecycle'] for item in source_ids] == ['ready', 'growing']

        jar = cultures.change_lifecycle(db, jar['id'], {'revision': 1, 'confirmed': True, 'lifecycle': 'ready'})
        response = client.post(path, json=creation, headers=headers)
        assert response.status_code == 200, response.text
        result = response.json()
        assert len(result['items']) == len(set(result['items'])) == quantity
        retry = client.post(path, json={**creation, 'source_ids': source_ids[::-1]}, headers=headers)
        assert retry.status_code == 200 and retry.json() == result
        conflict = client.post(path, json={**creation, 'source_ids': [bag['id']]}, headers=headers)
        assert conflict.status_code == 409, conflict.text
        reuse = client.post(path, json={**creation, 'request_id': str(uuid4())}, headers=headers)
        assert reuse.status_code == 409, reuse.text

    expected_edges = {(source, child, 'confirmed') for source in source_ids for child in result['items']}
    for source in (bag, jar):
        updated = cultures.get_culture(db, source['id'])
        assert (updated['lifecycle'], updated['revision']) == ('consumed', source['revision'] + 1)
    for focus in [*source_ids, *result['items']]:
        edges = lineage.read_lineage(db, focus)['edges']
        actual = {(edge['source_id'], edge['child_id'], edge['certainty']) for edge in edges}
        assert {edge for edge in actual if focus in edge[:2]} == {
            edge for edge in expected_edges if focus in edge[:2]
        }
    assert len(grows.list_containers(db)) == quantity


def test_harvest_action_consumes_spawn_and_releases_container_id(db):
    mix = recipes.create_recipe(db, request_fields(category='substrate', name='Test substrate', mix='Fixture'))
    donor, next_donor = ready_spawn(db), ready_spawn(db)
    creation = request_fields(quantity=2, source_id=donor['id'], recipe_id=mix['id'], ratio='1:1.25')
    result = grows.register_independent_containers(db, creation)
    assert len(result['records']) == 2
    assert grows.register_independent_containers(db, creation) == result
    assert grows.register_independent_containers(
        db, {**creation, 'source_id': None, 'source_ids': [donor['id']]},
    ) == result
    assert cultures.get_culture(db, donor['id'])['lifecycle'] == 'consumed'
    with pytest.raises(StaleSetting, match='terminal lifecycle'):
        grows.register_independent_containers(db, {**creation, 'request_id': str(uuid4())})

    first, sibling = result['records']
    identifier, code = first['id'], first['code']
    update_state(db, identifier, 'ready')
    update_state(db, identifier, 'fruiting', revision=2)
    path = '/api/v1/containers/' + identifier
    photograph = png()
    initial = harvest(revision=3, more_flushes='true', fresh_g='123.456', dry_g='12.123')
    final = harvest(revision=6, more_flushes='false', fresh_g='7.375')
    reuse = request_fields(quantity=1, source_id=next_donor['id'], recipe_id=mix['id'], ratio='1:1', reuse_code=code)

    with TestClient(create_app(database=db), base_url='http://127.0.0.1') as client:
        headers = {'X-OpaTEK-Client': 'web', 'Origin': 'http://127.0.0.1'}
        headers['X-OpaTEK-CSRF'] = client.get('/api/v1/session', headers=headers).json()['csrf_token']
        bad = client.post(path + '/harvest', params=initial, headers=headers, content=b'invalid image')
        assert bad.status_code == 422, bad.text
        assert grows.get_container(db, identifier)['flushes'] == []
        response = client.post(path + '/harvest', params=initial, headers=headers, content=photograph)
        assert response.status_code == 200, response.text
        first_cycle = response.json()
        assert (first_cycle['lifecycle'], first_cycle['revision'], first_cycle['released_at']) == ('ready', 4, None)
        assert client.post(path + '/harvest', params=initial, headers=headers, content=photograph).json() == first_cycle
        assert client.post(path + '/harvest', params={**initial, 'fresh_g': '1'}, headers=headers,
                           content=photograph).status_code == 409
        [measurement] = first_cycle['flushes'][0]['harvests']
        assert (measurement['fresh_g'], measurement['dry_g'], measurement['photo_id']) == (
            '123.456', '12.123', initial['request_id'],
        )
        assert client.get('/api/v1/culture-photos/' + initial['request_id']).content == photograph
        deleted = client.delete(path + '/photos/' + initial['request_id'], headers=headers)
        assert deleted.status_code == 200, deleted.text
        detached = deleted.json()
        assert detached['photos'] == [] and detached['cover_id'] is None
        [measurement] = detached['flushes'][0]['harvests']
        assert (measurement['fresh_g'], measurement['dry_g'], measurement['photo_id']) == ('123.456', '12.123', None)
        assert client.post(path + '/harvest', params=initial, headers=headers, content=photograph).json() == detached
        assert client.get('/api/v1/containers/released-ids', headers=headers).json() == {'items': []}
        with pytest.raises(StaleSetting, match='ID is no longer available'):
            grows.register_independent_containers(db, reuse)
        assert cultures.get_culture(db, next_donor['id'])['lifecycle'] == 'ready'

        update_state(db, identifier, 'pinning', revision=4)
        update_state(db, identifier, 'fruiting', revision=5)
        response = client.post(path + '/harvest', params=final, headers=headers)
        assert response.status_code == 200, response.text
        completed = response.json()
        assert completed['lifecycle'] == 'completed' and completed['released_at']
        assert [flush['sequence'] for flush in completed['flushes']] == [1, 2]
        assert completed['flushes'][1]['harvests'][0]['fresh_g'] == '7.375'
        assert client.get('/api/v1/containers/released-ids', headers=headers).json() == {'items': [code]}
        [new] = grows.register_independent_containers(db, reuse)['records']
        assert new['code'] == code and new['id'] != identifier
        assert client.get('/api/v1/containers/released-ids', headers=headers).json() == {'items': []}
        assert grows.get_container(db, identifier)['flushes'] == completed['flushes']
        assert grows.get_container(db, new['id'])['flushes'] == []
        assert grows.get_container(db, sibling['id'])['lifecycle'] == 'growing'
        reopened = update_state(db, identifier, 'ready', revision=completed['revision'])
        assert reopened['lifecycle'] == 'ready' and reopened['released_at'] is None
        assert reopened['code'] != new['code']
        grows.change_container_archive(db, identifier, {'revision': reopened['revision'], 'confirmed': True,
                                                         'archived': True, 'reason': 'Retired cycle'})
        for cycle in (identifier, new['id']):
            label = client.get(f'/r/{cycle}', follow_redirects=False)
            assert label.status_code == 303
            assert label.headers['location'] == f'/#/grows?container={cycle}'
        culture_label = client.get(f"/r/{donor['id']}", follow_redirects=False)
        assert culture_label.headers['location'] == f"/#/cultures?record={donor['id']}"
        assert client.get(f'/r/{uuid4()}').status_code == 404


def test_harvest_edit_delete_numbering_statistics_and_reopen(db):
    mix = recipes.create_recipe(db, request_fields(category='substrate', name='Numbered substrate', mix='Fixture'))
    donor = ready_spawn(db)
    [container] = grows.register_independent_containers(db, request_fields(
        quantity=1, source_id=donor['id'], recipe_id=mix['id'], ratio='1:1'))['records']
    identifier = container['id']
    update_state(db, identifier, 'ready')
    update_state(db, identifier, 'fruiting', revision=2)
    first = grows.finish_harvest(db, identifier, harvest(revision=3, more_flushes=True, fresh_g='2.500'))
    assert first['flushes'][0]['harvests'][0]['harvest_number'] == 1
    update_state(db, identifier, 'fruiting', revision=4)
    second = grows.finish_harvest(db, identifier, harvest(revision=5, more_flushes=False, fresh_g='3.500'))
    second_harvest = second['flushes'][1]['harvests'][0]
    assert second_harvest['harvest_number'] == 2
    edited = grows.edit_harvest(db, identifier, second_harvest['id'], {
        'occurred_on': '2026-01-07', 'fresh_g': '4.500', 'dry_g': '0.500', 'note': 'Corrected'})
    assert edited['lifecycle'] == 'completed'
    assert edited['harvest_statistics'] == {'total_fresh_g': '7.000', 'harvest_count': 2, 'average_fresh_g': '3.500'}
    deleted = grows.delete_harvest(db, identifier, first['flushes'][0]['harvests'][0]['id'])
    assert deleted['lifecycle'] == 'completed'
    assert deleted['harvest_statistics'] == {'total_fresh_g': '4.500', 'harvest_count': 1, 'average_fresh_g': '4.500'}
    reopened = update_state(db, identifier, 'ready', revision=second['revision'])
    assert reopened['lifecycle'] == 'ready' and reopened['released_at'] is None
    reopened = update_state(db, identifier, 'fruiting', revision=reopened['revision'])
    final = grows.finish_harvest(db, identifier, harvest(revision=reopened['revision'], more_flushes=False,
                                                         fresh_g='1.250'))
    assert final['flushes'][2]['harvests'][0]['harvest_number'] == 3
    assert [h['harvest_number'] for f in final['flushes'] for h in f['harvests']] == [1, 2, 3]
