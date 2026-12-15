from io import BytesIO
from datetime import date
from uuid import uuid4
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from opatek.persistence.backup import create_backup, culture_original_name, restore_backup
from opatek.persistence.database import StaleSetting
from opatek.main import create_app
from opatek.services import cultures, dashboard, grows, inventory, lineage, material_deletion, material_workflow as workflow, recipes, storage_boxes
from opatek.services.culture_photos import save_photo
from opatek.services.liquid_volume import draw
from test_grows import db, ready_spawn, request_fields
from test_inventory import adjust, amount, balance, confirm, consumable, registration


def discard_culture(db, identifier, *, children=()):
    with db.engine.connect() as connection:
        preview = workflow.discard_preview(connection, identifier)
    return workflow.discard(db, identifier, workflow.DiscardCommand(
        revision=preview['revision'], confirmed=True, preview=preview['preview'], children=set(children),
        reason='contaminated', observed_on=date.today(),
    ))


def source(record):
    return {'source_id': record['id'], 'certainty': 'confirmed'}


def legacy_test(db, jar, plate_count=2):
    batch_id = str(uuid4())
    now = workflow.stamp()
    common = {'strain_id': jar['strain_id'], 'acquired_on': '2026-12-10', 'origin': 'Legacy test',
              'supplier': '', 'location': '', 'notes': '', 'now': now, 'registration_id': batch_id}
    with db.write() as connection:
        connection.exec_driver_sql(
            'INSERT INTO culture_registration (id, payload_hash, recorded_at) VALUES (?, ?, ?)',
            (batch_id, '0' * 64, now),
        )
        syringe = cultures._insert_culture(connection, {**common, 'name': 'Legacy test syringe',
            'culture_type': 'liquid', 'form': 'Syringe', 'lifecycle': 'ready', 'syringe_content': 'culture'})
        cultures.insert_volume(connection, syringe, None, 5000)
        connection.exec_driver_sql('INSERT INTO culture_test_batch VALUES (?, ?, ?, NULL)',
                                   (batch_id, syringe, plate_count))
        identifiers = [syringe]
        for _ in range(plate_count):
            plate = cultures._insert_culture(connection, {**common, 'name': 'Legacy test plate',
                'culture_type': 'agar', 'form': 'Plate', 'lifecycle': 'growing', 'syringe_content': None})
            connection.exec_driver_sql('INSERT INTO culture_test_plate VALUES (?, ?, NULL)', (plate, batch_id))
            identifiers.append(plate)
        for identifier in identifiers:
            lineage.insert_edge(connection, str(uuid4()), identifier, lineage.SourceLink(**source(jar)), now)
        return [cultures._get(connection, identifier) for identifier in identifiers]


def register_test_jar(db, capacity_ml='25', starting_ml='20'):
    [jar] = cultures.register_cultures(db, registration(
        db, culture_type='liquid', form='Jar', capacity_ml=capacity_ml, starting_ml=starting_ml,
    ))
    return jar


def new_test_request(jar, plate_count=2):
    return workflow.StartTest(request_id=uuid4(), revision=jar['revision'], acquired_on='2026-12-11',
                              plate_count=plate_count)


def record_result(db, plate, result):
    return workflow.record_test_result(db, plate['id'], workflow.TestResult(
        confirmed=True, revision=plate['revision'], result=result,
    ))


def test_normal_agar_transfer_rolls_back_destinations_and_discard_together(db, monkeypatch):
    [plate] = cultures.register_cultures(db, registration(db, form='Plate'))
    plate = cultures.change_lifecycle(db, plate['id'], {
        'revision': plate['revision'], 'confirmed': True, 'lifecycle': 'ready',
    })
    transfer = registration(db, strain_id=plate['strain_id'], form='Jar', culture_type='liquid',
                            capacity_ml='25', starting_ml='20', sources=[source(plate)], quantity=2)
    discard = cultures.discard_culture

    def fail_after_discard(*args, **kwargs):
        discard(*args, **kwargs)
        raise RuntimeError('Simulated registration failure')

    with monkeypatch.context() as patch:
        patch.setattr(cultures, 'discard_culture', fail_after_discard)
        with pytest.raises(RuntimeError, match='registration failure'):
            cultures.register_cultures(db, transfer)

    assert cultures.get_culture(db, plate['id']) == plate
    assert [item['id'] for item in cultures.list_cultures(db)] == [plate['id']]
    jars = cultures.register_cultures(db, transfer)
    assert len(jars) == 2 and all(jar['culture_type'] == 'liquid' for jar in jars)
    assert cultures.get_culture(db, plate['id'])['history'][0]['discard_reason'] == 'used_for_transfer'


@pytest.mark.parametrize('plate_result', ['pass_before', 'pass_after', 'fail_after'])
def test_transfer_discards_test_plate_and_keeps_its_result_available(db, plate_result):
    jar = register_test_jar(db)
    first, second = workflow.start_test(db, jar['id'], new_test_request(jar))['items']
    if plate_result == 'pass_before':
        record_result(db, first, 'pass')

    transfer = registration(db, strain_id=jar['strain_id'], sources=[source(first)], quantity=3)
    children = cultures.register_cultures(db, transfer)
    assert len(children) == len({child['id'] for child in children}) == 3
    assert cultures.register_cultures(db, transfer) == children
    discarded = cultures.get_culture(db, first['id'])
    assert discarded['lifecycle'] == 'discarded' and discarded['test_result_editable']
    assert [event['discard_reason'] for event in discarded['history']] == ['used_for_transfer']
    assert discarded['history'][0]['reason'] == 'Used for transfer'
    assert {edge['child_id'] for edge in lineage.read_lineage(db, first['id'])['edges']
            if edge['source_id'] == first['id']} == {child['id'] for child in children}
    assert dashboard.read_dashboard(db)['culture_reviews'] == []
    assert dashboard.read_dashboard(db)['failed_jar_tests'] == []
    with db.engine.connect() as connection:
        assert connection.exec_driver_sql('SELECT COUNT(*) FROM contamination_incident').scalar_one() == 0
    with pytest.raises(StaleSetting, match='terminal'):
        cultures.register_cultures(db, {**transfer, 'request_id': uuid4()})

    if plate_result != 'pass_before':
        record_result(db, discarded, plate_result.split('_')[0])
    assert cultures.get_culture(db, jar['id'])['lifecycle'] == 'testing'
    record_result(db, second, 'pass')
    jar = cultures.get_culture(db, jar['id'])
    saved_test = jar['jar_tests'][0]
    if plate_result == 'fail_after':
        assert jar['lifecycle'] == 'testing' and jar['needs_retest']
        assert saved_test['failed_at'] and saved_test['failed_plate_count'] == 1
    else:
        assert jar['lifecycle'] == 'ready' and saved_test['outcome'] == 'passed'
        assert not cultures.get_culture(db, first['id'])['test_result_editable']


@pytest.mark.parametrize('already_ready', [False, True])
def test_agar_only_testing_holds_jar_until_every_plate_passes(db, already_ready):
    jar = register_test_jar(db)
    jar_id = jar['id']
    if already_ready:
        jar = cultures.change_lifecycle(db, jar_id, {'revision': jar['revision'], 'lifecycle': 'ready',
                                                    'confirmed': True})
    else:
        with db.write() as connection:
            connection.exec_driver_sql('DELETE FROM liquid_volume WHERE culture_id=?', (jar_id,))
        jar = cultures.get_culture(db, jar_id)
    request = new_test_request(jar)
    run = workflow.start_test(db, jar_id, request)
    [first, second] = run['items']
    assert workflow.start_test(db, jar_id, request) == run
    held = run['source']
    assert held['lifecycle'] == 'testing' and held['next_states'] == ['discarded']
    assert held['remaining_ml'] == jar['remaining_ml'] and held['draws'] == []
    assert all(item['is_test_plate'] and item['culture_type'] == 'agar' for item in run['items'])
    assert set(row['id'] for row in cultures.list_cultures(db)) == {jar_id, first['id'], second['id']}
    assert {(edge['source_id'], edge['child_id']) for edge in lineage.read_lineage(db, jar_id)['edges']} == {
        (jar_id, first['id']), (jar_id, second['id']),
    }
    assert jar_id not in {item['id'] for item in storage_boxes.snapshot(db, 'chill-box')['items']}
    assert dashboard.read_dashboard(db)['ready_count'] == 0
    with pytest.raises(StaleSetting, match='on hold'):
        cultures.register_cultures(db, registration(db, strain_id=jar['strain_id'], sources=[source(jar)]))
    with pytest.raises(StaleSetting, match='unavailable'):
        cultures.change_lifecycle(db, jar_id, {'revision': held['revision'], 'lifecycle': 'ready',
                                               'confirmed': True})
    with pytest.raises(StaleSetting, match='needs a retest'):
        workflow.start_test(db, jar_id, new_test_request(held))

    record_result(db, first, 'pass')
    assert cultures.get_culture(db, jar_id)['lifecycle'] == 'testing'
    assert not record_result(db, second, 'pass')['test_result_editable']
    ready = cultures.get_culture(db, jar_id)
    assert ready['lifecycle'] == 'ready' and ready['jar_tests'][0]['outcome'] == 'passed'
    assert ready['remaining_ml'] == jar['remaining_ml'] and ready['draws'] == []
    assert [(event['previous_value'], event['new_value']) for event in ready['history'][:2]] == [
        ('testing', 'ready'), (jar['lifecycle'], 'testing'),
    ]
    assert dashboard.read_dashboard(db)['ready_count'] == 1


def test_failed_agar_test_can_be_retested_or_discarded_from_attention(db):
    jar = register_test_jar(db, starting_ml='20')
    jar_id = jar['id']
    [failed, old_pending, second_pending] = workflow.start_test(db, jar_id, new_test_request(jar, 3))['items']
    failed = record_result(db, failed, 'fail')
    assert not failed['test_result_editable']
    items = dashboard.read_dashboard(db)['failed_jar_tests']
    assert len(items) == 1 and items[0]['id'] == jar_id and items[0]['can_retest'] == 1
    assert (items[0]['current_failed_plate_count'], items[0]['current_plate_count'],
            items[0]['failed_attempt_count'], items[0]['failed_plate_count']) == (1, 3, 1, 1)
    assert items[0]['last_failed_at']
    assert cultures.get_culture(db, jar_id)['lifecycle'] == 'testing'
    [retest_plate] = workflow.start_test(db, jar_id, new_test_request(items[0], 1))['items']
    assert dashboard.read_dashboard(db)['failed_jar_tests'] == []
    with pytest.raises(StaleSetting, match='open test batch'):
        record_result(db, old_pending, 'pass')
    with pytest.raises(StaleSetting, match='open test batch'):
        record_result(db, second_pending, 'pass')
    record_result(db, retest_plate, 'pass')
    ready = cultures.get_culture(db, jar_id)
    assert [batch['outcome'] for batch in ready['jar_tests']] == ['passed', 'retested']
    assert ready['jar_tests'][1]['failed_plate_count'] == 1 and ready['jar_tests'][1]['failed_at']
    [plate] = workflow.start_test(db, jar_id, new_test_request(ready, 1))['items']
    record_result(db, plate, 'fail')
    with db.engine.connect() as connection:
        preview = workflow.discard_preview(connection, jar_id)
    discarded = workflow.discard(db, jar_id, workflow.DiscardCommand(
        revision=preview['revision'], confirmed=True, preview=preview['preview'], children={plate['id']},
        reason='contaminated', observed_on=date.today(),
    ))
    assert discarded['lifecycle'] == 'discarded' and discarded['jar_tests'][0]['outcome'] == 'discarded'
    assert cultures.get_culture(db, plate['id'])['lifecycle'] == 'discarded'
    assert dashboard.read_dashboard(db)['failed_jar_tests'] == []


def test_legacy_syringe_tracks_lineage_and_releases_only_after_all_pass(db):
    jar = register_test_jar(db, capacity_ml='25', starting_ml='20')
    jar_id = jar['id']
    syringe, first, second = legacy_test(db, jar)
    assert syringe['remaining_ml'] == 5 and syringe['test_locked']
    chill = storage_boxes.snapshot(db, 'chill-box')['items']
    assert [(item['id'], item['test_locked']) for item in chill] == [(syringe['id'], 1)]
    assert dashboard.read_dashboard(db)['ready_count'] == 0
    assert all(plate['is_test_plate'] and plate['lifecycle'] == 'growing' for plate in (first, second))
    graph = lineage.read_lineage(db, jar_id)
    assert {(edge['source_id'], edge['child_id']) for edge in graph['edges']} == {
        (jar_id, item['id']) for item in (syringe, first, second)
    }
    with pytest.raises(StaleSetting, match='release'):
        cultures.use_syringe(db, syringe['id'], {'request_id': uuid4(), 'revision': syringe['revision'], 'used_ml': '1'})
    with pytest.raises(StaleSetting, match='test release'):
        cultures.register_cultures(db, registration(db, strain_id=jar['strain_id'], sources=[source(syringe)], draw_per_item_ml='1'))

    release = cultures.ConfirmedChange(confirmed=True, revision=syringe['revision'])
    first = record_result(db, first, 'fail')
    [transfer] = cultures.register_cultures(db, registration(db, strain_id=jar['strain_id'], sources=[source(first)]))
    assert not transfer['is_test_plate'] and transfer['lifecycle'] == 'growing'
    assert lineage.read_lineage(db, transfer['id'])['edges'][0]['source_id'] == first['id']
    second = record_result(db, second, 'pass')
    with pytest.raises(StaleSetting, match='All test plates must pass'):
        workflow.release_syringe(db, syringe['id'], release)
    record_result(db, cultures.get_culture(db, first['id']), 'pass')
    assert cultures.get_culture(db, syringe['id'])['test_batch']['can_release']
    released = workflow.release_syringe(db, syringe['id'], release)
    assert not released['test_locked'] and released['test_batch']['released_at']
    chill = storage_boxes.snapshot(db, 'chill-box')['items']
    assert [(item['id'], item['test_locked']) for item in chill] == [(syringe['id'], 0)]
    summary = dashboard.read_dashboard(db)
    assert summary['ready_count'] == 1 and summary['culture_counts']['ready']['syringes'] == 1
    assert cultures.get_culture(db, jar_id)['lifecycle'] == 'growing'
    [used] = cultures.register_cultures(db, registration(db, strain_id=jar['strain_id'],
                                                       sources=[source(released)], draw_per_item_ml='1'))
    assert lineage.read_lineage(db, used['id'])['edges'][0]['source_id'] == syringe['id']


def test_contamination_review_discards_selected_and_blocks_remaining_branch(db):
    jar = register_test_jar(db, starting_ml='20')
    syringe, first, second = legacy_test(db, jar)
    [branch] = cultures.register_cultures(db, registration(db, strain_id=jar['strain_id']))
    lineage.record_source(db, branch['id'], request_fields(**source(first)))
    with db.engine.connect() as connection:
        preview = workflow.discard_preview(connection, jar['id'])
    assert {item['id'] for item in preview['children']} == {syringe['id'], first['id'], second['id']}
    command = workflow.DiscardCommand(confirmed=True, revision=preview['revision'], preview=preview['preview'],
                                      children={first['id'], syringe['id']}, reason='contaminated', observed_on=date.today())
    record_result(db, second, 'pass')
    with pytest.raises(StaleSetting, match='changed'):
        workflow.discard(db, jar['id'], command)
    with db.engine.connect() as connection:
        fresh_preview = workflow.discard_preview(connection, jar['id'])
    item = workflow.discard(db, jar['id'], command.model_copy(update={'preview': fresh_preview['preview']}))
    assert item['lifecycle'] == 'discarded' and item['history'][0]['discard_reason'] == 'contaminated'
    assert cultures.get_culture(db, first['id'])['lifecycle'] == 'discarded'
    assert cultures.get_culture(db, syringe['id'])['lifecycle'] == 'discarded'
    reminders = {row['id']: row for row in dashboard.read_dashboard(db)['culture_reviews']}
    assert set(reminders) == {second['id'], branch['id']}
    new_plate = registration(db, strain_id=jar['strain_id'], sources=[source(second)])
    with pytest.raises(StaleSetting, match='needs review'):
        cultures.register_cultures(db, new_plate)
    workflow.clear_review(db, second['id'], cultures.ConfirmedChange(confirmed=True, revision=reminders[second['id']]['revision']))
    assert cultures.register_cultures(db, new_plate)[0]['lifecycle'] == 'growing'
    with db.engine.connect() as connection:
        branch_preview = workflow.discard_preview(connection, branch['id'])
    workflow.discard(db, branch['id'], workflow.DiscardCommand(confirmed=True,
        revision=branch_preview['revision'], preview=branch_preview['preview'], reason='contaminated',
        observed_on=date.today()))
    assert dashboard.read_dashboard(db)['culture_reviews'] == []


def test_review_reaches_source_capable_descendants_outside_direct_discard_choices(db):
    [syringe] = cultures.register_cultures(db, registration(db, culture_type='liquid', form='Syringe', starting_ml='5'))
    strain = syringe['strain_id']
    [jar] = cultures.register_cultures(db, registration(db, strain_id=strain, culture_type='liquid', form='Jar',
        capacity_ml='25', starting_ml='20', draw_per_item_ml='1', sources=[source(syringe)]))
    jar = cultures.change_lifecycle(db, jar['id'], {'revision': jar['revision'], 'confirmed': True, 'lifecycle': 'ready'})
    from_jar = registration(db, strain_id=strain, draw_per_item_ml='1', sources=[source(jar)])
    [plate] = cultures.register_cultures(db, from_jar)
    plate = cultures.change_lifecycle(db, plate['id'], {'revision': plate['revision'], 'confirmed': True, 'lifecycle': 'ready'})
    [slant] = cultures.register_cultures(db, registration(db, strain_id=strain, culture_type='slant', form='Slant',
                                                         sources=[source(plate)]))
    with db.engine.connect() as connection:
        preview = workflow.discard_preview(connection, syringe['id'])
    assert preview['children'] == []
    discard_culture(db, syringe['id'])
    reviews = {item['id']: item for item in dashboard.read_dashboard(db)['culture_reviews']}
    assert set(reviews) == {jar['id'], slant['id']}
    assert cultures.get_culture(db, plate['id'])['lifecycle'] == 'discarded'
    current = {**from_jar, 'request_id': uuid4()}
    with pytest.raises(StaleSetting, match='needs review'):
        cultures.register_cultures(db, current)
    workflow.clear_review(db, jar['id'], cultures.ConfirmedChange(confirmed=True, revision=reviews[jar['id']]['revision']))
    assert len(cultures.register_cultures(db, current)) == 1
    assert {row['id'] for row in dashboard.read_dashboard(db)['culture_reviews']} == {slant['id']}


def test_review_follows_container_and_flush_links_and_blocks_new_prints(db):
    [plate] = cultures.register_cultures(db, registration(db))
    plate = cultures.change_lifecycle(db, plate['id'], {'revision': plate['revision'], 'confirmed': True, 'lifecycle': 'ready'})
    spawn = ready_spawn(db, strain_id=plate['strain_id'])
    lineage.record_source(db, spawn['id'], request_fields(**source(plate)))
    mix = recipes.create_recipe(db, request_fields(category='substrate', name='Fixture mix', mix='Fixture'))
    [container] = grows.register_independent_containers(db, request_fields(source_id=spawn['id'], quantity=1,
                                                                           recipe_id=mix['id'], ratio='1:2'))['items']
    [flush] = grows.add_flush(db, container, request_fields(started_on='2026-12-10'))['flushes']
    print_request = request_fields(culture_type='spores', form='Print', name='Fixture print', origin='Fixture',
                                   acquired_on='2026-12-10', flush_id=flush['id'])
    [existing] = cultures.register_cultures(db, print_request)
    discard_culture(db, plate['id'])
    reviews = {item['id']: item for item in dashboard.read_dashboard(db)['culture_reviews']}
    assert set(reviews) == {container, existing['id']}
    assert reviews[container]['kind'] == 'container' and reviews[container]['can_discard']
    assert not reviews[existing['id']]['can_discard']

    origin = 'http://127.0.0.1'
    with TestClient(create_app(database=db), base_url=origin) as client:
        headers = {'X-OpaTEK-Client': 'web', 'Origin': origin}
        headers['X-OpaTEK-CSRF'] = client.get('/api/v1/session', headers=headers).json()['csrf_token']
        current = {**print_request, 'request_id': str(uuid4())}
        response = client.post('/api/v1/cultures', headers=headers, json=current)
        assert response.status_code == 409 and 'needs review' in response.json()['detail']
        clear = client.post(f'/api/v1/containers/{container}/clear-review', headers=headers,
                            json={'revision': reviews[container]['revision'], 'confirmed': True})
        assert clear.status_code == 200 and clear.json()['review_required'] == 0
        assert client.post('/api/v1/cultures', headers=headers, json=current).status_code == 200
        bypass = client.put(f'/api/v1/containers/{container}/lifecycle', headers=headers,
                             json={'revision': clear.json()['revision'], 'confirmed': True, 'lifecycle': 'discarded'})
        assert bypass.status_code == 409
        preview = client.get(f'/api/v1/containers/{container}/discard-preview', headers=headers).json()
        discard = client.post(f'/api/v1/containers/{container}/discard', headers=headers, json={
            'revision': preview['revision'], 'confirmed': True, 'preview': preview['preview'],
            'reason': 'contaminated', 'observed_on': date.today().isoformat(),
        })
        assert discard.status_code == 200
        current['request_id'] = str(uuid4())
        assert client.post('/api/v1/cultures', headers=headers, json=current).status_code == 409


def delete(db, item_id):
    with db.engine.connect() as connection:
        preview = material_deletion.delete_preview(connection, item_id)
    command = material_deletion.DeleteMaterial(confirmed=True, revision=preview['revision'], preview=preview['preview'])
    assert material_deletion.delete_material(db, item_id, command) == {'deleted': True, 'media_cleanup_pending': False}
    assert material_deletion.delete_material(db, item_id, command)['deleted']
    return preview


def test_backups_exclude_original_pending_permanent_cleanup(db, monkeypatch):
    [deleted, retained] = cultures.register_cultures(db, registration(db, quantity=2))
    deleted_photo, retained_photo = str(uuid4()), str(uuid4())
    data = BytesIO()
    Image.new('RGB', (10, 10), 'white').save(data, format='PNG')
    data = data.getvalue()
    save_photo(db, deleted['id'], deleted_photo, None, data)
    save_photo(db, retained['id'], retained_photo, None, data)
    with db.engine.connect() as connection:
        preview = material_deletion.delete_preview(connection, deleted['id'])
    with monkeypatch.context() as patch:
        def locked(*_args):
            raise PermissionError('Fixture original is still open')
        patch.setattr(material_deletion, '_media_folder', locked)
        command = material_deletion.DeleteMaterial(confirmed=True, revision=preview['revision'], preview=preview['preview'])
        assert material_deletion.delete_material(db, deleted['id'], command)['media_cleanup_pending']
    root = db.root
    forgotten = culture_original_name(deleted_photo, 'image/png')
    kept = culture_original_name(retained_photo, 'image/png')
    assert (root / forgotten).read_bytes() == data
    with pytest.raises(StaleSetting, match='was deleted'):
        save_photo(db, retained['id'], deleted_photo, None, data)
    db.close()

    archive = root / 'fixture.opatek.zip'
    backup = create_backup(root, archive)
    assert backup['photo_count'] == 1
    restored = restore_backup(root, archive, expected_sha256=backup['sha256'], confirmed=True)
    for path in (archive, restored['safety_backup']):
        with ZipFile(path) as package:
            assert forgotten not in package.namelist()
            assert package.read(kept) == data
    assert not (root / forgotten).exists()
    assert (root / kept).read_bytes() == data



@pytest.mark.parametrize('dependency', ['draw', 'usage', 'deleted lineage'])
def test_stock_reversal_retains_recorded_use_and_deleted_dependency_evidence(db, dependency):
    stock = consumable(db, 'each')
    adjust(db, stock, '5')
    body = registration(db, culture_type='liquid', form='Syringe', starting_ml='3',
                        inventory={'items': [amount(stock, '1')]})
    [syringe] = cultures.register_cultures(db, body)
    if dependency == 'usage':
        cultures.use_syringe(db, syringe['id'], request_fields(revision=syringe['revision'], used_ml='1'))
        message = 'recorded liquid use'
    elif dependency == 'draw':
        with db.write() as connection:
            # Simulate a historical deletion that left the debit but no lineage or deletion flag.
            registration_id = str(uuid4())
            connection.exec_driver_sql('INSERT INTO culture_registration (id, payload_hash, recorded_at) VALUES (?, ?, ?)',
                                       (registration_id, 'fixture', '2026-12-10'))
            draw(connection, syringe['id'], registration_id, 1000, 1, '2026-12-10')
        message = 'recorded liquid use'
    else:
        [plate] = cultures.register_cultures(db, registration(db, strain_id=syringe['strain_id']))
        lineage.record_source(db, plate['id'], request_fields(**source(syringe)))
        with pytest.raises(StaleSetting, match='later lineage'):
            inventory.correct_stock(db, body['request_id'], confirm())
        delete(db, plate['id'])
        assert lineage.read_lineage(db, syringe['id'])['edges'] == []
        message = 'supplied permanently deleted material'
    before = inventory.read_history(db)
    with pytest.raises(StaleSetting, match=message):
        inventory.correct_stock(db, body['request_id'], confirm())
    assert balance(db) == '4' and inventory.read_history(db) == before


def test_permanent_deletion_removes_owned_data_and_keeps_children_and_stock(db):
    supply = consumable(db)
    adjust(db, supply, '10')
    request = registration(db, culture_type='liquid', form='Jar', capacity_ml='25', starting_ml='20',
                           inventory={'items': [amount(supply, '1')]})
    [jar] = cultures.register_cultures(db, request)
    jar_id = jar['id']
    syringe, plate = legacy_test(db, jar, plate_count=1)
    data = BytesIO()
    Image.new('RGB', (10, 10), 'white').save(data, format='PNG')
    photo = str(uuid4())
    save_photo(db, jar_id, photo, None, data.getvalue())
    file = db.root / culture_original_name(photo, 'image/png')
    assert file.is_file()
    preview = delete(db, jar_id)
    assert {child['id'] for child in preview['children']} == {syringe['id'], plate['id']}
    assert not file.exists()
    with pytest.raises(KeyError):
        cultures.get_culture(db, jar_id)
    assert cultures.register_cultures(db, request) == []
    assert balance(db) == '9'
    with pytest.raises(StaleSetting, match='permanently deleted'):
        inventory.correct_stock(db, jar['inventory_activity_id'], confirm())
    for child in (syringe, plate):
        graph = lineage.read_lineage(db, child['id'])
        assert graph['edges'] == [] and graph['nodes'][0]['deleted_source_count'] == 1

    delete(db, plate['id'])
    assert not cultures.get_culture(db, syringe['id'])['test_batch']['can_release']
    delete(db, syringe['id'])
    assert cultures.list_cultures(db) == []
    with db.engine.connect() as connection:
        assert connection.exec_driver_sql('PRAGMA foreign_key_check').all() == []
        assert connection.exec_driver_sql('PRAGMA integrity_check').scalar_one() == 'ok'
