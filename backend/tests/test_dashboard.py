from base64 import b64encode
from io import BytesIO
from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from PIL import Image

from opatek.main import create_app
from opatek.persistence.database import Database, StaleSetting
from opatek.services import collection, culture_photos, cultures, dashboard, grows, inventory
from test_inventory import adjust, confirm, consumable, equipment, registration


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path)
    database.initialize()
    try:
        yield database
    finally:
        database.close()


def local_stamp(day, hour=12):
    return datetime.fromisoformat(day).replace(hour=hour).astimezone(timezone.utc).isoformat()


def state(db, item, lifecycle):
    detail = cultures.get_culture(db, item['id'])
    return cultures.change_lifecycle(db, item['id'], {
        'revision': detail['revision'], 'confirmed': True, 'lifecycle': lifecycle,
    })


def observe(db, item, on, percent=None):
    return cultures.add_observation(db, item['id'], {
        'request_id': str(uuid4()), 'observed_on': on, 'observed_percent': percent,
    })


def decide(db, item, action, today):
    body = {key: item[key] for key in ('culture_id', 'kind', 'cause', 'due_on')}
    return dashboard.decide(db, {**body, 'action': action, 'confirmed': True}, today=today)


def test_dashboard_exact_membership_and_excludes_legacy_inventory(db, monkeypatch):
    for service in (collection, cultures):
        monkeypatch.setattr(service, 'stamp', lambda: local_stamp('2026-01-10'))
    monkeypatch.setattr(grows, 'stamp', lambda: local_stamp('2026-01-10', hour=13))
    monkeypatch.setattr(inventory, 'stamp', lambda: local_stamp('2026-01-10', hour=14))
    [agar] = cultures.register_cultures(db, registration(db))
    [liquid] = cultures.register_cultures(db, registration(db, culture_type='liquid', form='Syringe', starting_ml=10))
    [spawn] = cultures.register_cultures(db, registration(db, culture_type='spawn'))
    [archived] = cultures.register_cultures(db, registration(db))
    assert liquid['lifecycle'] == 'ready'
    cultures.change_archive(db, archived['id'], {'revision': 1, 'confirmed': True, 'archived': True, 'reason': 'Fixture'})
    observe(db, agar, '2026-01-10', 20)
    [donor] = cultures.register_cultures(db, registration(db, culture_type='spawn', form='Bag'))
    state(db, donor, 'ready')
    batch = grows.create_batch(db, {'request_id': str(uuid4()), 'name': 'Test batch', 'opened_on': '2026-01-10'})['id']
    [container] = grows.register_containers(db, batch, {
        'request_id': str(uuid4()), 'name': 'Test container',
        'sources': [{'source_id': donor['id'], 'certainty': 'confirmed'}],
    })['items']
    grows.change_container_lifecycle(db, container, {'revision': 1, 'lifecycle': 'ready', 'confirmed': True})
    grows.change_container_lifecycle(db, container, {'revision': 2, 'lifecycle': 'fruiting', 'confirmed': True})
    first = consumable(db)
    consumable(db)
    adjust(db, first, '3.125')
    tool = equipment(db)
    inventory.allocate_equipment(db, tool, confirm('Allocated for test'))
    result = dashboard.read_dashboard(db, today=date(2026, 1, 11))
    assert {row['id'] for row in result['active']} == {agar['id'], spawn['id']}
    assert next(row for row in result['active'] if row['id'] == agar['id'])['observed_on'] == '2026-01-10'
    assert result['ready_count'] == 1 and result['open_containers'] == 1
    assert result['culture_counts'] == {'growing': {'agar': 1, 'spawn': 1}, 'ready': {'syringes': 1}}
    assert result['container_stages'] == {'fruiting': 1}
    assert 'inventory' not in result
    assert all(item['kind'] != 'inventory' for item in result['activity'])
    assert len(inventory.read_inventory(db)['stock']) == 2
    assert result['attention'] == []
    dates = [item['occurred_at'] for item in result['activity']]
    assert dates == sorted(dates, reverse=True) and len(dates) == 12
    assert next(item for item in result['activity'] if item['kind'] == 'container')['target_id'] == container
    assert result['activity'][0]['kind'] == 'container'



def test_dashboard_card_photo_metadata_uses_saved_strain_identity(db):
    picture = BytesIO()
    Image.new('RGB', (32, 32), 'blue').save(picture, format='PNG')
    image = picture.getvalue()
    strain = collection.create_strain(db, {
        'request_id': str(uuid4()), 'name': 'Shared name', 'picture': b64encode(image).decode(),
    })
    same_name = collection.create_strain(db, {'request_id': str(uuid4()), 'name': 'Shared name'})
    records = [cultures.register_cultures(db, registration(db, strain_id=item['id']))[0]
               for item in (strain, same_name)]
    photo_id = str(uuid4())
    culture_photos.save_photo(db, records[0]['id'], photo_id, None, image)
    cards = {row['id']: row for row in dashboard.read_dashboard(db)['active']}
    first, second = (cards[item['id']] for item in records)
    assert (first['cover_id'], first['strain_id'], first['strain_revision'], first['strain_has_picture']) == (
        photo_id, strain['id'], strain['revision'], 1,
    )
    assert (second['cover_id'], second['strain_id'], second['strain_has_picture']) == (None, same_name['id'], 0)


def test_due_boundaries_snooze_dismiss_and_record_override(db, monkeypatch):
    monkeypatch.setattr(cultures, 'stamp', lambda: local_stamp('2026-01-10'))
    [item] = cultures.register_cultures(db, registration(db))
    dashboard.update_policy(db, {'agar': 3, 'revision': 0})
    observe(db, item, '2026-01-20', 20)  # Future-dated entry is not effective yet.
    due = date(2026, 1, 13)

    def attention(day):
        return dashboard.read_dashboard(db, today=day)['attention']

    assert attention(due - timedelta(days=1)) == []
    [entry] = attention(due)
    assert entry['due_on'] == '2026-01-13'
    decide(db, entry, 'snooze', due)
    assert attention(due) == []
    tomorrow = due + timedelta(days=1)
    assert attention(tomorrow) == [entry]
    decide(db, entry, 'dismiss', tomorrow)
    assert attention(date(2026, 1, 15)) == []
    [next_occurrence] = attention(date(2026, 1, 16))
    assert next_occurrence['due_on'] == '2026-01-16'
    with pytest.raises(StaleSetting, match='changed'):
        decide(db, entry, 'dismiss', date(2026, 1, 16))
    observe(db, item, '2026-01-15', 40)
    assert attention(date(2026, 1, 16)) == []
    assert attention(date(2026, 1, 18))[0]['due_on'] == '2026-01-18'
    dashboard.update_override(db, item['id'], {'revision': 0, 'mode': 'off'})
    assert attention(date(2026, 1, 18)) == []
    dashboard.update_override(db, item['id'], {'revision': 1, 'mode': 'custom', 'days': 1})
    assert attention(date(2026, 1, 16))[0]['due_on'] == '2026-01-16'
    assert cultures.get_culture(db, item['id'])['lifecycle'] == 'growing'
    with pytest.raises(StaleSetting):
        dashboard.update_policy(db, {'agar': 4, 'revision': 0})
    with pytest.raises(ValidationError):
        dashboard.update_override(db, item['id'], {'revision': 2, 'mode': 'custom', 'days': 0})


def test_confirmations_are_explicit_and_bound_to_observation(db, monkeypatch):
    monkeypatch.setattr(cultures, 'stamp', lambda: local_stamp('2026-01-10'))
    [item] = cultures.register_cultures(db, registration(db))
    observe(db, item, '2026-01-10', 100)
    today = date(2026, 1, 10)
    [reminder] = dashboard.read_dashboard(db, today=today)['attention']
    assert reminder['kind'] == 'confirmation'
    assert cultures.get_culture(db, item['id'])['lifecycle'] == 'growing'
    with pytest.raises(StaleSetting, match='available'):
        decide(db, reminder, 'dismiss', today)
    decide(db, reminder, 'keep_growing', today)
    assert dashboard.read_dashboard(db, today=today)['attention'] == []
    observe(db, item, '2026-01-10', 100)
    [replacement] = dashboard.read_dashboard(db, today=today)['attention']
    assert replacement['cause'] != reminder['cause']
    with pytest.raises(StaleSetting, match='changed'):
        decide(db, reminder, 'mark_ready', today)
    decide(db, replacement, 'mark_ready', today)
    result = dashboard.read_dashboard(db, today=today)
    assert result['active'] == result['attention'] == [] and result['ready_count'] == 1
    detail = cultures.get_culture(db, item['id'])
    assert detail['archived_at'] is None and detail['history'][0]['new_value'] == 'ready'


def test_reminder_mutations_require_local_session_and_csrf(db):
    with TestClient(create_app(database=db), base_url='http://127.0.0.1') as client:
        headers = {'X-OpaTEK-Client': 'web', 'Origin': 'http://127.0.0.1'}
        token = client.get('/api/v1/session', headers=headers).json()['csrf_token']
        path = '/api/v1/preferences/reminders'
        assert client.put(path, headers=headers, json={'agar': 2, 'revision': 0}).status_code == 403
        headers['X-OpaTEK-CSRF'] = token
        assert client.put(path, headers={**headers, 'Origin': 'https://example.invalid'},
                          json={'agar': 2, 'revision': 0}).status_code == 403
        response = client.put(path, headers=headers, json={'agar': 2, 'revision': 0})
        assert response.status_code == 200 and response.json()['agar'] == 2
        assert client.get('/api/v1/dashboard', headers=headers).json()['active'] == []

