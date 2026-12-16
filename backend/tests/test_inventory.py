from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from opatek.main import create_app
from opatek.persistence.backup import create_backup, inspect_archive, restore_backup
from opatek.persistence.database import Database, StaleSetting
from opatek.services import cultures, inventory
from opatek.services.collection import create_strain


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path)
    database.initialize()
    try:
        yield database
    finally:
        database.close()


def confirm(reason='Inventory test'):
    return {'request_id': str(uuid4()), 'reason': reason, 'confirmed': True}


def consumable(db, unit='g'):
    return inventory.add_stock(db, {'request_id': str(uuid4()), 'name': 'Test supply', 'unit': unit})['id']


def equipment(db):
    return inventory.add_equipment(db, {'request_id': str(uuid4()), 'name': 'Test equipment'})['id']


def adjust(db, item, quantity, direction='add'):
    return inventory.adjust_stock(db, {**confirm(), 'stock_id': item, 'quantity': quantity, 'direction': direction})['id']


def amount(item, quantity):
    return {'stock_id': item, 'quantity': quantity}


def registration(db, **values):
    strain_id = values.pop('strain_id', None)
    if strain_id is None:
        strain_id = create_strain(db, {'request_id': str(uuid4()), 'name': 'Test strain',
                                      'species_label': 'Test label'})['id']
    return {'request_id': str(uuid4()), 'strain_id': strain_id, 'culture_type': 'agar',
            'name': 'Test culture', 'form': 'Test form', 'acquired_on': '2026-01-02',
            'origin': 'Isolated registration', **values}


def balance(db):
    [item] = inventory.read_inventory(db)['stock']
    return item['balance']


def test_precise_balances_and_compensating_movements(db, monkeypatch):
    monkeypatch.setattr(inventory, 'stamp', lambda: '2026-01-02T12:00:00+00:00')
    stock = consumable(db)
    receipt = adjust(db, stock, '10.125')
    deduction = adjust(db, stock, '0.125', 'remove')
    assert balance(db) == '10'
    with pytest.raises(StaleSetting, match='Insufficient stock'):
        inventory.correct_stock(db, receipt, confirm())
    correction = confirm('Incorrect adjustment')
    result = inventory.correct_stock(db, deduction, correction)
    assert inventory.correct_stock(db, deduction, correction) == result
    assert balance(db) == '10.125'
    with pytest.raises(StaleSetting, match='already has a correction'):
        inventory.correct_stock(db, deduction, confirm())
    inventory.correct_stock(db, receipt, confirm())
    assert balance(db) == '0'
    rows = inventory.read_history(db)['items']
    assert [(item['kind'], item['movements'][0]['delta']) for item in reversed(rows)] == [
        ('adjustment', '10.125'), ('adjustment', '-0.125'), ('correction', '0.125'), ('correction', '-10.125'),
    ]
    count_stock = consumable(db, 'each')
    with pytest.raises(StaleSetting, match='whole number'):
        adjust(db, count_stock, '1.5')


def test_registration_rollback_replay_and_material_list_snapshot(db, monkeypatch):
    stock, tool = consumable(db), equipment(db)
    adjust(db, stock, '10')
    body = {'request_id': str(uuid4()), 'name': 'Saved test list', 'items': [amount(stock, '2.5')]}
    saved = inventory.save_material_list(db, None, body)
    changed = inventory.save_material_list(db, saved['id'], {
        **body, 'request_id': str(uuid4()), 'revision': 1, 'items': [amount(stock, '3')],
    })
    assert changed['revision'] == 2 and balance(db) == '10'

    parent_body = registration(db)
    [parent] = cultures.register_cultures(db, parent_body)
    cultures.change_lifecycle(db, parent['id'], {'revision': 1, 'confirmed': True, 'lifecycle': 'ready'})
    effect = {'items': [amount(stock, '2.5')], 'equipment_ids': [tool], 'material_list': saved}
    child = registration(db, strain_id=parent_body['strain_id'], quantity=2, inventory=effect,
                         sources=[{'source_id': parent['id'], 'certainty': 'confirmed'}])
    preview = {'request_id': child['request_id'], 'inventory': effect}
    assert inventory.preview_registration_inventory(db, preview)['stock'][0]['remaining'] == '7.5'
    assert balance(db) == '10'

    def fail(*_):
        raise RuntimeError('Injected allocation failure')

    with monkeypatch.context() as patch:
        patch.setattr(inventory, '_allocate', fail)
        with pytest.raises(RuntimeError, match='allocation failure'):
            cultures.register_cultures(db, child)
    assert balance(db) == '10'
    assert len(cultures.list_cultures(db)) == 1
    with db.engine.connect() as connection:
        assert connection.exec_driver_sql('SELECT count(*) FROM culture_lineage').scalar_one() == 0
        assert connection.exec_driver_sql('SELECT count(*) FROM culture_registration').scalar_one() == 1

    rows = cultures.register_cultures(db, child)
    assert [row['code'] for row in rows] == ['AG-000002', 'AG-000003']
    assert cultures.register_cultures(db, child) == rows
    assert inventory.preview_registration_inventory(db, preview)['already_recorded']
    assert balance(db) == '7.5'
    [unit] = inventory.read_inventory(db)['equipment']
    assert unit['allocation_id']
    activity = next(row for row in inventory.read_history(db)['items'] if row['kind'] == 'registration')
    assert (activity['list_name'], activity['list_revision']) == ('Saved test list', 1)
    assert activity['movements'] == [{'name': 'Test supply', 'unit': 'g', 'delta': '-2.5'}]
    assert [record['code'] for record in activity['cultures']] == ['AG-000002', 'AG-000003']
    inventory.correct_stock(db, activity['id'], confirm('Wrong stock amounts'))
    assert balance(db) == '10' and len(cultures.list_cultures(db)) == 3
    assert inventory.read_inventory(db)['equipment'][0]['allocation_id'] == unit['allocation_id']
    inventory.release_equipment(db, tool, {**confirm('Work complete'), 'allocation_id': unit['allocation_id']})
    assert inventory.read_inventory(db)['equipment'][0]['allocation_id'] is None
    assert cultures.get_culture(db, rows[0]['id'])['inventory_correction_id']


def test_competing_stock_and_equipment_writes(db):
    stock, tool = consumable(db, 'each'), equipment(db)
    adjust(db, stock, '10')
    parent = registration(db)
    def race(commands):
        barrier = Barrier(2)
        def attempt(command):
            barrier.wait(timeout=3)
            try:
                return cultures.register_cultures(db, command)
            except StaleSetting as error:
                return str(error)
        with ThreadPoolExecutor(max_workers=2) as executor:
            return list(executor.map(attempt, commands))

    first = race([registration(db, strain_id=parent['strain_id'], inventory={'items': [amount(stock, '7')]}) for _ in range(2)])
    assert sum(isinstance(result, list) for result in first) == 1
    assert 'Insufficient stock' in next(item for item in first if isinstance(item, str))
    assert balance(db) == '3'
    second = race([registration(db, strain_id=parent['strain_id'], inventory={'equipment_ids': [tool]}) for _ in range(2)])
    assert sum(isinstance(result, list) for result in second) == 1
    assert 'already allocated' in next(item for item in second if isinstance(item, str))
    assert len(cultures.list_cultures(db)) == 2
    assert balance(db) == '3'


def test_legacy_inventory_is_read_only_and_survives_backup(db):
    stock = consumable(db)
    adjust(db, stock, '7.125')
    parent = registration(db, inventory={'items': [amount(stock, '1.125')]})
    [record] = cultures.register_cultures(db, parent)
    cultures.change_lifecycle(db, record['id'], {'revision': 1, 'confirmed': True, 'lifecycle': 'ready'})
    cultures.register_cultures(db, registration(
        db, strain_id=parent['strain_id'], sources=[{'source_id': record['id'], 'certainty': 'possible'}],
    ))
    with pytest.raises(StaleSetting, match='later lineage'):
        inventory.correct_stock(db, parent['request_id'], confirm())
    assert balance(db) == '6'

    with TestClient(create_app(database=db), base_url='http://127.0.0.1') as client:
        headers = {'X-OpaTEK-Client': 'web', 'Origin': 'http://127.0.0.1'}
        csrf = client.get('/api/v1/session', headers=headers).json()['csrf_token']
        assert client.post('/api/v1/inventory/adjustments', headers=headers, json={
            **confirm(), 'stock_id': stock, 'quantity': '1', 'direction': 'add',
        }).status_code == 403
        assert client.get('/api/v1/inventory', headers=headers).json()['stock'][0]['balance'] == '6'
        headers['X-OpaTEK-CSRF'] = csrf
        response = client.post('/api/v1/inventory/activities/' + parent['request_id'] + '/correct',
                               headers=headers, json=confirm())
        assert response.status_code == 410 and 'discontinued' in response.json()['detail']
        assert client.get('/api/v1/inventory/history', headers=headers).status_code == 200
        for method, endpoint in [
            ('POST', 'stock'), ('POST', 'equipment'), ('POST', 'adjustments'),
            ('POST', f'equipment/{stock}/allocate'), ('POST', f'equipment/{stock}/release'),
            ('POST', 'material-lists'), ('PUT', f'material-lists/{stock}'),
            ('POST', 'registration-preview'),
        ]:
            assert client.request(method, '/api/v1/inventory/' + endpoint, headers=headers, json={}).status_code == 410
        count = len(cultures.list_cultures(db))
        retired = registration(db, strain_id=parent['strain_id'], inventory={'items': [amount(stock, '1')]})
        assert client.post('/api/v1/cultures', headers=headers, json=retired).status_code == 410
        assert len(cultures.list_cultures(db)) == count and balance(db) == '6'
        active = registration(db, strain_id=parent['strain_id'])
        assert client.post('/api/v1/cultures', headers=headers, json=active).status_code == 200
        assert len(cultures.list_cultures(db)) == count + 1 and balance(db) == '6'

    expected = inventory.read_history(db)
    root = db.root
    db.close()
    archive = root / 'inventory-backup.zip'
    create_backup(root, archive)
    preview = inspect_archive(archive, root)
    db.initialize()
    adjust(db, stock, '1')
    db.close()
    restore_backup(root, archive, confirmed=True, expected_sha256=preview['sha256'])
    db.initialize()
    assert inventory.read_history(db) == expected and balance(db) == '6'

