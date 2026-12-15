from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

from opatek.main import create_app
from opatek.persistence.backup import create_backup, inspect_archive, restore_backup
from opatek.persistence.database import Database, StaleSetting
from opatek.services import cultures, lineage
from opatek.services.collection import create_strain


@pytest.fixture
def database(tmp_path):
    db = Database(tmp_path)
    db.initialize()
    try:
        yield db
    finally:
        db.close()


def strain(db, name='Test strain'):
    return create_strain(db, {
        'request_id': str(uuid4()), 'name': name, 'species_label': 'Synthetic test label',
    })['id']


def registration(strain_id, **values):
    return {'request_id': str(uuid4()), 'strain_id': strain_id, 'culture_type': 'agar',
            'name': 'Synthetic culture', 'form': 'Test plate', 'acquired_on': '2026-01-02',
            'origin': 'Isolated test record', **values}


def source(culture, certainty='confirmed', evidence='Test evidence'):
    return {'source_id': culture['id'], 'certainty': certainty, 'evidence': evidence}


def rows(db, query):
    with db.engine.connect() as connection:
        return connection.exec_driver_sql(query).all()


def test_atomic_multi_source_registration_and_legacy_retry(database, monkeypatch):
    strain_id = strain(database)
    prior = registration(strain_id, quantity=2)
    a, b = cultures.register_cultures(database, prior)
    assert cultures.register_cultures(database, {**prior, 'sources': []}) == [a, b]
    for parent in (a, b):
        cultures.change_lifecycle(database, parent['id'], {'revision': 1, 'confirmed': True, 'lifecycle': 'ready'})
    command = registration(strain_id, quantity=2, sources=[source(a), source(b, 'possible')])
    insert = cultures.insert_edge

    def fail_on_possible(*args):
        if args[3].certainty == 'possible':
            raise RuntimeError('Injected second edge failure')
        insert(*args)

    with monkeypatch.context() as patch:
        patch.setattr(cultures, 'insert_edge', fail_on_possible)
        with pytest.raises(RuntimeError, match='second edge'):
            cultures.register_cultures(database, command)
    assert rows(database, 'SELECT count(*) FROM culture') == [(2,)]
    assert rows(database, 'SELECT count(*) FROM culture_registration') == [(1,)]
    assert rows(database, 'SELECT count(*) FROM culture_lineage') == [(0,)]

    children = cultures.register_cultures(database, command)
    assert [item['code'] for item in children] == ['AG-000003', 'AG-000004']
    assert cultures.register_cultures(database, {**command, 'sources': list(reversed(command['sources']))}) == children
    assert rows(database, 'SELECT certainty,count(*) FROM culture_lineage GROUP BY certainty') == [
        ('confirmed', 2), ('possible', 2),
    ]
    for child in children:
        graph = lineage.read_lineage(database, child['id'])
        assert {item['source_id'] for item in graph['edges']} == {a['id'], b['id']}
        assert all(node['strain_id'] == strain_id for node in graph['nodes'])
        assert not any('hybrid' in item for item in graph['edges'])
    with pytest.raises(StaleSetting, match='different values'):
        cultures.register_cultures(database, {**command, 'sources': [source(a)]})
    assert {item['id'] for item in cultures.list_cultures(database) if item['lifecycle'] == 'growing'} == {
        item['id'] for item in children
    }


def test_graph_cycles_self_links_archive_and_eligibility(database):
    strain_id = strain(database)
    a, b, c = cultures.register_cultures(database, registration(strain_id, quantity=3))
    [other] = cultures.register_cultures(database, registration(strain(database, 'Different strain')))
    ab = {'request_id': str(uuid4()), **source(a)}
    bc = {'request_id': str(uuid4()), **source(b, 'possible')}
    assert lineage.record_source(database, b['id'], ab) == {'id': ab['request_id']}
    assert lineage.record_source(database, b['id'], ab) == {'id': ab['request_id']}
    lineage.record_source(database, c['id'], bc)
    assert len(lineage.read_lineage(database, c['id'])['edges']) == 1
    assert len(lineage.read_lineage(database, c['id'], ancestors=6)['edges']) == 2
    assert len(lineage.read_lineage(database, a['id'], descendants=6)['edges']) == 2
    for child, parent, error in [(a, c, 'cycle'), (c, c, 'own source'), (c, other, 'different strain')]:
        with pytest.raises(StaleSetting, match=error):
            lineage.record_source(database, child['id'], {'request_id': str(uuid4()), **source(parent, 'possible')})
    with pytest.raises(KeyError):
        cultures.register_cultures(database, registration(strain_id, sources=[
            {'source_id': str(uuid4()), 'certainty': 'confirmed'},
        ]))
    with pytest.raises(IntegrityError), database.write() as connection:
        connection.exec_driver_sql('DELETE FROM culture_lineage WHERE id=?', (ab['request_id'],))

    cultures.change_archive(database, a['id'], {'revision': 1, 'archived': True, 'reason': 'Test archive', 'confirmed': True})
    graph = lineage.read_lineage(database, b['id'])
    assert graph['edges'][0]['id'] == ab['request_id']
    archived = next(node for node in graph['nodes'] if node['id'] == a['id'])
    assert archived['archived_at']
    assert (archived['culture_type'], archived['material_date'], archived['photo_id']) == ('agar', '2026-01-02', None)
    assert any(event['record_id'] == a['id'] and event['action'] == 'archive'
               and event['details'] == 'Test archive' for event in graph['events'])
    with pytest.raises(StaleSetting, match='archived'):
        cultures.register_cultures(database, registration(strain_id, sources=[source(a)]))
    cultures.change_lifecycle(database, b['id'], {'revision': 1, 'confirmed': True, 'lifecycle': 'ready'})
    cultures.change_lifecycle(database, b['id'], {'revision': 2, 'confirmed': True, 'lifecycle': 'consumed'})
    with pytest.raises(StaleSetting, match='terminal'):
        cultures.register_cultures(database, registration(strain_id, sources=[source(b)]))


def test_lineage_correction_keeps_audit_and_blocks_cycles(database):
    strain_id = strain(database)
    a, b, c, d, e = cultures.register_cultures(database, registration(strain_id, quantity=5))
    [different] = cultures.register_cultures(database, registration(strain(database, 'Different source strain')))
    original = {'request_id': str(uuid4()), **source(a, 'possible', 'Original evidence')}
    unaffected = {'request_id': str(uuid4()), **source(e, 'confirmed', 'Unaffected source')}
    descendant = {'request_id': str(uuid4()), **source(b, 'confirmed', 'Existing descendant')}
    lineage.record_source(database, b['id'], original)
    lineage.record_source(database, b['id'], unaffected)
    lineage.record_source(database, d['id'], descendant)

    cycle_attempt = {'request_id': str(uuid4()), 'original_edge_id': original['request_id'],
                     'replacement_source_id': d['id'], 'reason': 'Would create a cycle'}
    with pytest.raises(StaleSetting, match='cycle'):
        lineage.correct_source(database, b['id'], cycle_attempt)
    with pytest.raises(StaleSetting, match='same strain'):
        lineage.correct_source(database, b['id'], {**cycle_attempt, 'request_id': str(uuid4()),
                                                   'replacement_source_id': different['id']})
    with pytest.raises(StaleSetting, match='own source'):
        lineage.correct_source(database, b['id'], {**cycle_attempt, 'request_id': str(uuid4()),
                                                   'replacement_source_id': b['id']})

    correction = {'request_id': str(uuid4()), 'original_edge_id': original['request_id'],
                  'replacement_source_id': c['id'], 'reason': 'The recorded donor was entered incorrectly.'}
    assert lineage.correct_source(database, b['id'], correction) == {'id': correction['request_id']}
    assert lineage.correct_source(database, b['id'], correction) == {'id': correction['request_id']}
    graph = lineage.read_lineage(database, b['id'], ancestors=6, descendants=6)
    assert {(edge['source_id'], edge['child_id']) for edge in graph['edges']} == {
        (c['id'], b['id']), (e['id'], b['id']), (b['id'], d['id']),
    }
    corrected = next(edge for edge in graph['edges'] if edge['child_id'] == b['id'] and edge['source_id'] == c['id'])
    assert corrected['corrected_from'] == a['id']
    assert corrected['correction_reason'] == correction['reason']
    audit = rows(database, 'SELECT original_edge_id,source_id,replacement_source_id,child_id,reason FROM lineage_correction')
    assert audit == [(original['request_id'], a['id'], c['id'], b['id'], correction['reason'])]
    assert any(event['action'] == 'lineage_correction' and correction['reason'] in event['details']
               for event in graph['events'])
    with pytest.raises(StaleSetting, match='changed'):
        lineage.correct_source(database, b['id'], {**correction, 'request_id': str(uuid4())})
    with pytest.raises(IntegrityError), database.write() as connection:
        connection.exec_driver_sql('DELETE FROM lineage_correction WHERE id=?', (correction['request_id'],))


def test_lineage_http_and_backup(database):
    strain_id = strain(database)
    a, b, replacement = cultures.register_cultures(database, registration(strain_id, quantity=3))
    body = {'request_id': str(uuid4()), **source(a, 'possible', 'Retained evidence')}
    path = '/api/v1/lineage/' + b['id']
    headers = {'X-OpaTEK-Client': 'web', 'Origin': 'http://127.0.0.1'}
    with TestClient(create_app(database=database), base_url='http://127.0.0.1') as client:
        csrf = client.get('/api/v1/session', headers=headers).json()['csrf_token']
        assert client.post(path, headers=headers, json=body).status_code == 403
        headers['X-OpaTEK-CSRF'] = csrf
        assert client.post(path, headers=headers, json=body).json() == {'id': body['request_id']}
        assert client.get(path + '?ancestors=7', headers=headers).status_code == 422
        correction = {'request_id': str(uuid4()), 'original_edge_id': body['request_id'],
                      'replacement_source_id': replacement['id'], 'reason': 'Corrected a data entry error.'}
        correction_path = path + '/corrections'
        expected_correction = {'id': correction['request_id']}
        assert client.post(correction_path, headers=headers, json=correction).json() == expected_correction
        assert client.post(correction_path, headers=headers, json=correction).json() == expected_correction
        expected = client.get(path, headers=headers).json()
        assert [(e['source_id'], e['child_id'], e['evidence'], e['corrected_from']) for e in expected['edges']] == [
            (replacement['id'], b['id'], 'Retained evidence', a['id']),
        ]
        assert expected['edges'][0]['correction_reason'] == correction['reason']
    root = database.root
    database.close()
    archive = root / 'lineage-backup.zip'
    create_backup(root, archive)
    preview = inspect_archive(archive, root)
    restore_backup(root, archive, confirmed=True, expected_sha256=preview['sha256'])
    database.initialize()
    assert lineage.read_lineage(database, b['id']) == expected
    assert rows(database, 'PRAGMA foreign_key_check') == []
