import base64
from io import BytesIO
from uuid import uuid4

from fastapi.testclient import TestClient
from PIL import Image

from opatek.main import create_app
from opatek.persistence.backup import create_backup, inspect_archive, restore_backup
from opatek.persistence.database import Database
from opatek.services import collection, cultures, grows, recipes
from opatek.services.culture_photos import save_photo


def image_bytes(color):
    output = BytesIO()
    Image.new('RGB', (16, 12), color).save(output, format='PNG')
    return output.getvalue()


def test_fresh_collection_profile_and_retired_encyclopedia_routes(tmp_path):
    database = Database(tmp_path)
    database.initialize()
    base = 'http://127.0.0.1'
    headers = {'Origin': base, 'X-OpaTEK-Client': 'web'}
    request_id = str(uuid4())
    photo = image_bytes('olive')
    fields = {'name': 'Panel sample', 'characteristics': 'Sample appearance',
              'origin': 'Sample source', 'notes': 'Sample notes'}
    path = '/api/v1/collection'
    try:
        with TestClient(create_app(database=database), base_url=base) as client:
            assert client.post(path, headers=headers, json=fields).status_code == 403
            headers['X-OpaTEK-CSRF'] = client.get('/api/v1/session', headers=headers).json()['csrf_token']
            assert client.get(path, headers=headers).json() == {'items': []}
            body = {'request_id': request_id, **fields, 'picture': base64.b64encode(photo).decode()}
            assert client.post(path, headers=headers, json={**body, 'picture': 'dGVzdA=='}).status_code == 422
            assert client.get('/api/v1/storage').json()['record_count'] == 0

            saved = client.post(path, headers=headers, json=body)
            assert saved.status_code == 200
            entry = saved.json()
            assert {name: entry[name] for name in fields} == fields
            assert entry['culture_count'] == 0 and entry['has_picture'] == 1
            assert client.post(path, headers=headers, json=body).json() == entry
            alternate = image_bytes('orange')
            alternate_encoded = base64.b64encode(alternate).decode()
            assert client.post(path, headers=headers, json={**body, 'picture': alternate_encoded}).status_code == 409
            detail = path + '/' + entry['id']
            assert client.get(detail + '/picture', headers={'Sec-Fetch-Site': 'cross-site'}).status_code == 403
            assert client.get(detail + '/picture').content == photo
            response = client.put(detail, headers=headers, json={**fields, 'notes': 'Edited', 'revision': 1})
            assert response.status_code == 200 and response.json()['revision'] == 2
            assert client.get(detail + '/picture').content == photo
            response = client.put(detail, headers=headers, json={**fields, 'revision': 1, 'picture': alternate_encoded})
            assert response.status_code == 409 and client.get(detail + '/picture').content == photo
            response = client.put(detail, headers=headers, json={**fields, 'revision': 2, 'picture': alternate_encoded})
            assert response.status_code == 200 and client.get(detail + '/picture').content == alternate
            assert client.get(detail, headers=headers).json()['photos'] == []
            assert client.get('/api/v1/cultures', headers=headers).json() == {'items': []}
            assert client.get('/api/v1/storage').json()['record_count'] == 1

            assert client.delete(detail + '/picture', params={'revision': 2}, headers=headers).status_code == 409
            removed = client.delete(detail + '/picture', params={'revision': 3}, headers=headers)
            assert removed.status_code == 200, removed.text
            assert (removed.json()['revision'], removed.json()['has_picture']) == (4, 0)
            assert client.delete(detail + '/picture', params={'revision': 3}, headers=headers).json() == removed.json()
            assert client.get(detail + '/picture').status_code == 404
            refreshed = client.get(detail, headers=headers).json()
            assert refreshed['history'][0]['snapshot']['picture_removed'] is True
            assert refreshed['name'] == fields['name'] and refreshed['notes'] == fields['notes']

            assert client.get('/api/v1/reference', headers=headers).status_code == 404
            assert client.post('/api/v1/reference', headers=headers, json=body).status_code in (404, 405)
            assert client.post(path, headers=headers, json={**body, 'reference_id': str(uuid4())}).status_code == 422
            assert client.post('/api/v1/cultures', headers=headers, json={
                'request_id': str(uuid4()), 'name': 'Fixture', 'culture_type': 'agar', 'form': 'Plate',
                'acquired_on': '2026-11-17', 'origin': 'Fixture', 'reference_id': str(uuid4()),
            }).status_code == 422

        archive = tmp_path / 'profile.zip'
        create_backup(database.root, archive)
        preview = inspect_archive(archive, database.root)
        database.close()
        restore_backup(database.root, archive, confirmed=True, expected_sha256=preview['sha256'])
        database.initialize()
        restored = collection.get_strain(database, entry['id'])
        assert (restored['revision'], restored['has_picture']) == (4, 0)
    finally:
        database.close()


def test_gallery_links_exact_strain_and_preserves_originals(tmp_path):
    database = Database(tmp_path)
    database.initialize()
    try:
        first, second = [collection.create_strain(database, {'name': 'Same name', 'request_id': str(uuid4())})
                         for _ in range(2)]
        original = image_bytes('olive')

        def register(strain, name):
            [item] = cultures.register_cultures(database, {
                'request_id': str(uuid4()), 'name': name, 'strain_id': strain['id'], 'culture_type': 'spawn',
                'form': 'Bag', 'acquired_on': '2026-11-17', 'origin': 'Fixture',
            })
            photo = str(uuid4())
            save_photo(database, item['id'], photo, None, original)
            return item, photo

        first_record, first_photo = register(first, 'First bag')
        second_record, second_photo = register(second, 'Other bag')
        cultures.change_lifecycle(database, first_record['id'], {
            'revision': 1, 'confirmed': True, 'lifecycle': 'ready',
        })
        recipe = recipes.create_recipe(database, {
            'request_id': str(uuid4()), 'category': 'substrate', 'name': 'Sample mix', 'mix': 'Fixture',
        })
        [container] = grows.register_independent_containers(database, {
            'request_id': str(uuid4()), 'quantity': 1, 'source_id': first_record['id'],
            'recipe_id': recipe['id'], 'ratio': '1:2',
        })['items']
        container_photo = str(uuid4())
        save_photo(database, container, container_photo, None, original,
                   get_record=grows.get_container_row, details=grows.container_details)
        assert {(item['id'], item['record_id'], item['kind']) for item in collection.get_strain(
            database, first['id'])['photos']} == {
            (first_photo, first_record['id'], 'culture'), (container_photo, container, 'container'),
        }
        [other] = collection.get_strain(database, second['id'])['photos']
        assert (other['id'], other['record_id']) == (second_photo, second_record['id'])
    finally:
        database.close()
