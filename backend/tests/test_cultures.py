from hashlib import sha256
from io import BytesIO
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from pydantic import ValidationError

from opatek.main import create_app
from opatek.persistence.backup import BackupError, create_backup, culture_original_name, inspect_archive, restore_backup
from opatek.persistence.database import Database, StaleSetting, make_engine, migration_config
from opatek.services import cultures
from opatek.services.collection import create_strain, get_strain


@pytest.fixture
def database(tmp_path):
    db = Database(tmp_path)
    db.initialize()
    try:
        yield db
    finally:
        db.close()


def strain(database):
    return create_strain(database, {
        'request_id': str(uuid4()), 'name': 'Test edible strain',
        'species_label': 'User-provided label', 'edible_confirmed': True,
    })


def registration(strain_id, **overrides):
    return {
        'request_id': str(uuid4()), 'strain_id': strain_id,
        'culture_type': 'agar', 'name': 'Isolated culture',
        'form': 'Plate', 'acquired_on': '2026-01-02', 'origin': 'External test material',
        'supplier': 'Test supplier', 'location': 'Shelf A', 'notes': 'Registration notes',
        'quantity': 1, **overrides,
    }


def test_atomic_bulk_registration_and_retry(database, monkeypatch):
    source = strain(database)
    assert source['culture_count'] == 0
    body = registration(source['id'], quantity=3)
    insert = cultures._insert_culture
    attempts = 0

    def fail_on_second(connection, values):
        nonlocal attempts
        attempts += 1
        if attempts == 2:
            raise RuntimeError('Injected second item failure')
        insert(connection, values)

    with monkeypatch.context() as patch:
        patch.setattr(cultures, '_insert_culture', fail_on_second)
        with pytest.raises(RuntimeError, match='second item'):
            cultures.register_cultures(database, body)
    with database.engine.connect() as connection:
        assert connection.exec_driver_sql('SELECT count(*) FROM culture_registration').scalar_one() == 0
        assert connection.exec_driver_sql("SELECT next_value FROM code_counter WHERE kind='culture'").scalar_one() == 1
        assert connection.exec_driver_sql("SELECT kind FROM record").all() == [('personal_strain',)]

    records = cultures.register_cultures(database, body)
    assert [row['code'] for row in records] == ['AG-000001', 'AG-000002', 'AG-000003']
    assert len({row['id'] for row in records}) == 3
    assert cultures.register_cultures(database, body) == records
    assert all(row['origin'] == 'External test material' and row['supplier'] == 'Test supplier' for row in records)
    assert get_strain(database, source['id'])['culture_count'] == 3
    with pytest.raises(StaleSetting):
        cultures.register_cultures(database, {**body, 'quantity': 2})
    with pytest.raises(KeyError):
        cultures.register_cultures(database, registration(str(uuid4())))
    with pytest.raises(ValidationError):
        cultures.register_cultures(database, registration(source['id'], quantity=True))
    assert len(cultures.list_cultures(database)) == 3


def test_observation_lifecycle_and_manual_archive(database):
    source = strain(database)
    [culture] = cultures.register_cultures(database, registration(source['id']))
    identifier = culture['id']
    observation = {
        'request_id': str(uuid4()), 'observed_on': '2026-01-03', 'observed_percent': 100,
        'note': 'Observed directly', 'measurements': [{'metric': 'Width', 'amount': '1.25', 'unit': 'mm'}],
    }
    result = cultures.add_observation(database, identifier, observation)
    assert result['lifecycle'] == 'growing'
    assert result['observations'][0]['measurements'] == observation['measurements']
    assert len(cultures.add_observation(database, identifier, observation)['observations']) == 1
    with pytest.raises(ValidationError):
        cultures.change_lifecycle(database, identifier, {'revision': 1, 'confirmed': False, 'lifecycle': 'consumed'})
    with pytest.raises(StaleSetting):
        cultures.change_lifecycle(database, identifier, {'revision': 1, 'confirmed': True, 'lifecycle': 'consumed'})
    cultures.change_lifecycle(database, identifier, {'revision': 1, 'confirmed': True, 'lifecycle': 'ready'})
    completed = cultures.change_lifecycle(database, identifier, {'revision': 2, 'confirmed': True, 'lifecycle': 'consumed'})
    assert completed['lifecycle'] == 'consumed' and completed['archived_at'] is None
    command = {'revision': 3, 'archived': True, 'reason': 'Keep the records out of the current view', 'confirmed': True}
    archived = cultures.change_archive(database, identifier, command)
    assert archived['archived_at'] and archived['observations'] == completed['observations']
    with pytest.raises(StaleSetting):
        cultures.change_archive(database, identifier, command)
    result = cultures.change_archive(database, identifier, {**command, 'revision': 4, 'archived': False})
    assert result['archived_at'] is None and result['lifecycle'] == 'consumed'
    assert [event['action'] for event in result['history']] == ['restore', 'archive', 'lifecycle', 'lifecycle']

    with pytest.raises(StaleSetting, match='from a fruiting container flush'):
        cultures.register_cultures(database, registration(source['id'], culture_type='spores'))


def test_photo_original_thumbnail_archive_and_backup(database):
    root = database.root
    source = strain(database)
    first, second = cultures.register_cultures(database, registration(source['id'], quantity=2))
    identifier, photo_id, observation_id = first['id'], str(uuid4()), str(uuid4())
    cultures.add_observation(database, identifier, {'request_id': observation_id, 'observed_on': '2026-01-03'})
    image = BytesIO()
    Image.new('RGB', (32, 16), 'green').save(image, format='PNG')
    original = image.getvalue()
    with TestClient(create_app(database=database), base_url='http://127.0.0.1') as client:
        headers = {'X-OpaTEK-Client': 'web', 'Origin': 'http://127.0.0.1'}
        token = client.get('/api/v1/session', headers=headers).json()['csrf_token']
        path = f'/api/v1/cultures/{identifier}/photos/{photo_id}?observation_id={observation_id}'
        assert client.put(path, headers=headers, content=original).status_code == 403
        headers['X-OpaTEK-CSRF'] = token
        assert client.put(path, headers=headers, content=b'not an image').status_code == 422
        other = f"/api/v1/cultures/{second['id']}/photos/{photo_id}?observation_id={observation_id}"
        assert client.put(other, headers=headers, content=original).status_code == 404
        result = client.put(path, headers=headers, content=original)
        assert result.status_code == 200, result.text
        assert result.json()['cover_id'] == photo_id
        assert result.json()['photos'][0]['observation_id'] == observation_id
        assert len(client.put(path, headers=headers, content=original).json()['photos']) == 1
        media_path = f'/api/v1/culture-photos/{photo_id}'
        assert client.get(media_path, headers={'Sec-Fetch-Site': 'cross-site'}).status_code == 403
        assert client.get(media_path).content == original
        thumbnail = client.get(media_path + '?thumbnail=true')
        assert thumbnail.headers['content-type'] == 'image/jpeg'
        with Image.open(BytesIO(thumbnail.content)) as thumb:
            assert thumb.size == (32, 16)
        assert client.put('/api/v1/preferences/cultures/agar', headers=headers, json={
            'revision': 0, 'view': 'cards', 'query': 'Test', 'sort': 'name', 'archive': 'all',
        }).json()['revision'] == 1
        assert client.get('/api/v1/preferences/cultures/spawn', headers=headers).json()['view'] == 'cards'

    cultures.change_archive(database, identifier, {'revision': 1, 'archived': True, 'reason': 'Test', 'confirmed': True})
    original_path = root / culture_original_name(photo_id, 'image/png')
    assert original_path.read_bytes() == original
    database.close()
    backup = root / 'culture-backup.zip'
    create_backup(root, backup)
    preview = inspect_archive(backup, root)
    assert preview['photo_count'] == 1
    original_path.write_bytes(b'corrupted original')
    with pytest.raises(BackupError, match='does not match'):
        create_backup(root, root / 'corrupt.zip')
    restored = restore_backup(root, backup, confirmed=True, expected_sha256=preview['sha256'])
    assert restored['safety_backup'].endswith('.rescue.zip')
    database.initialize()
    detail = cultures.get_culture(database, identifier)
    assert detail['archived_at'] and detail['photos'][0]['observation_id'] == observation_id
    assert detail['cover_id'] == photo_id
    assert sha256(original_path.read_bytes()).digest() == sha256(original).digest()
    assert database.get_setting('culture_library', 'agar')[0]['view'] == 'cards'


def test_delete_photo_preserves_observation_cover_and_backup(database):
    source = strain(database)
    first, second = cultures.register_cultures(database, registration(source['id'], quantity=2))
    identifier, cover, older, newest, observation = first['id'], *(str(uuid4()) for _ in range(4))
    cultures.add_observation(database, identifier, {'request_id': observation, 'observed_on': '2026-01-03',
                                                     'note': 'Preserve this observation'})
    image = BytesIO()
    Image.new('RGB', (32, 16), 'green').save(image, format='PNG')
    original = image.getvalue()
    photos = f'/api/v1/cultures/{identifier}/photos/'
    media = '/api/v1/culture-photos/'
    with TestClient(create_app(database=database), base_url='http://127.0.0.1') as client:
        headers = {'X-OpaTEK-Client': 'web', 'Origin': 'http://127.0.0.1'}
        headers['X-OpaTEK-CSRF'] = client.get('/api/v1/session', headers=headers).json()['csrf_token']
        for photo_id in (cover, older, newest):
            response = client.put(photos + photo_id, params={'observation_id': observation},
                                  headers=headers, content=original)
            assert response.status_code == 200, response.text
        # Set distinct upload times so cover selection is deterministic on every platform.
        with database.write() as connection:
            connection.exec_driver_sql('UPDATE culture_photo SET imported_at=? WHERE id=?', ('2026-01-04', older))
            connection.exec_driver_sql('UPDATE culture_photo SET imported_at=? WHERE id=?', ('2026-01-05', newest))
        assert client.get(media + cover, params={'thumbnail': True}).status_code == 200
        assert client.delete(photos + cover, headers={'X-OpaTEK-Client': 'web'}).status_code == 403
        assert client.delete(f"/api/v1/cultures/{second['id']}/photos/{cover}", headers=headers).status_code == 404
        response = client.delete(photos + cover, headers=headers)
        assert response.status_code == 200, response.text
        result = response.json()
        assert result['cover_id'] == newest
        assert [photo['id'] for photo in result['photos']] == [newest, older]
        assert [(item['id'], item['note']) for item in result['observations']] == [(observation, 'Preserve this observation')]
        assert client.delete(photos + cover, headers=headers).json() == result
        assert client.put(photos + cover, headers=headers, content=original).status_code == 409
        assert client.get(media + cover).status_code == 404
        assert client.get(media + cover, params={'thumbnail': True}).status_code == 404
        assert client.get(media + newest).content == original
        assert [item['id'] for item in get_strain(database, source['id'])['photos']] == [newest, older]

    root = database.root
    deleted_original = root / culture_original_name(cover, 'image/png')
    assert not deleted_original.exists()
    assert not (root / 'media' / 'thumbnails' / (cover + '.jpg')).exists()
    database.close()
    # Model interrupted file cleanup. Even if the bytes remain, later backups omit the deleted image.
    deleted_original.write_bytes(original)
    backup = root / 'after-photo-delete.zip'
    create_backup(root, backup)
    preview = inspect_archive(backup, root)
    assert preview['photo_count'] == 2
    restore_backup(root, backup, confirmed=True, expected_sha256=preview['sha256'])
    database.initialize()
    assert not deleted_original.exists()
    saved = cultures.get_culture(database, identifier)
    assert saved['cover_id'] == newest
    assert [item['id'] for item in saved['photos']] == [newest, older]
    assert saved['observations'][0]['id'] == observation


def test_m6_upgrade_preserves_existing_strain(tmp_path):
    from alembic import command

    path = tmp_path / 'data/app.sqlite3'
    path.parent.mkdir()
    engine = make_engine(path)
    identifier = str(uuid4())
    try:
        with engine.begin() as connection:
            command.upgrade(migration_config(connection), '0003_collection_reference')
            connection.exec_driver_sql("""
                INSERT INTO record (id, code, kind, title, created_at, updated_at)
                VALUES (?, 'ST-000001', 'personal_strain', 'M6 strain', 'now', 'now')
            """, (identifier,))
            connection.exec_driver_sql('INSERT INTO personal_strain VALUES (?, ?, ?)',
                                       (identifier, 'Edible test label', 'M6 notes'))
    finally:
        engine.dispose()
    db = Database(tmp_path)
    try:
        db.initialize()
        assert len(list((tmp_path / 'backups/upgrades').glob('*.sqlite3'))) == 1
        assert get_strain(db, identifier)['notes'] == 'M6 notes'
        assert get_strain(db, identifier)['culture_count'] == 0
        assert cultures.list_cultures(db) == []
    finally:
        db.close()
