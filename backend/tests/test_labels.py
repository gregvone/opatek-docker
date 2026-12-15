from contextlib import contextmanager
from io import BytesIO
import json
from uuid import uuid4
from base64 import b64decode

import pytest
import qrcode
from alembic import command
from PIL import Image, ImageChops, ImageDraw

from opatek.platform.printing import PageGeometry
from opatek.persistence.database import Database, StaleSetting, make_engine, migration_config
from opatek.services import cultures, labels, material_deletion
from test_inventory import registration


def test_label_rotates_only_larger_text_and_formats_date(monkeypatch):
    item = {'strain_name': 'Pearl Oyster', 'created_at': '2026-01-02T23:45:00+00:00'}
    url = 'http://192.0.2.10:8086/r/0295aad1-5781-48ee-b21d-1e23d47e4faa'
    drawn = []
    draw_text = ImageDraw.ImageDraw.text

    def capture(draw, position, value, **kwargs):
        draw_text(draw, position, value, **kwargs)
        drawn.append((value, kwargs['font'].size, draw._image.copy()))

    monkeypatch.setattr(ImageDraw.ImageDraw, 'text', capture)
    label = Image.open(BytesIO(labels.label_png(item, url, labels.Stock())))
    assert label.size == (320, 240)
    assert ' '.join(value for value, _, _ in drawn[:-1]) == 'Pearl Oyster'
    assert all(size > 24 for _, size, _ in drawn[:-1])
    date_text, date_size, panel = drawn[-1]
    assert (date_text, date_size) == ('01-02-26', 26)

    qr = qrcode.QRCode(box_size=4, border=4)
    qr.add_data(url)
    upright = qr.make_image().get_image().convert('RGB')
    top = (label.height - upright.height) // 2
    actual_qr = label.crop((16, top, 16 + upright.width, top + upright.height))
    assert ImageChops.difference(actual_qr, upright).getbbox() is None

    actual_text = label.crop((16 + upright.width + 4, 16, 304, 224))
    assert ImageChops.difference(actual_text, panel.transpose(Image.Transpose.ROTATE_90)).getbbox() is None


def purge(db, record_id):
    with db.engine.connect() as connection:
        preview = material_deletion.delete_preview(connection, record_id)
    material_deletion.delete_material(db, record_id, material_deletion.DeleteMaterial(
        confirmed=True, revision=preview['revision'], preview=preview['preview'],
    ))


def test_render_submit_deduplicate_and_reuse_exact_label(tmp_path, monkeypatch):
    database = Database(tmp_path)
    database.initialize()
    try:
        [item] = cultures.register_cultures(database, registration(database))
        [other] = cultures.register_cultures(database, registration(database, name='A second record'))
        address = 'https://192.168.1.10:8443'
        request = labels.LabelRequest(record_ids=[item['id'], other['id']])
        geometry = PageGeometry((203, 203), (320, 240), (320, 240), (0, 0))
        sent = []

        @contextmanager
        def printer(queue, stock):
            assert queue == 'M100'
            yield object(), geometry

        def submit(_dc, _geometry, _title, images, on_start):
            sent.append([image.tobytes() for image in images])
            on_start(17)
            return 17

        monkeypatch.setattr(labels, 'printer_context', printer)
        monkeypatch.setattr(labels, 'submit_pages', submit)
        monkeypatch.setattr(labels, 'cups_job_status', lambda *_: 'processing')
        preview = labels.preview_labels(database, request, address)['items']
        assert [record['id'] for record in preview] == [item['id'], other['id']]
        expected = [Image.open(BytesIO(b64decode(page['image'].split(',')[1]))).tobytes() for page in preview]
        with pytest.raises(StaleSetting, match='permanent Opa TEK URL'):
            labels.print_labels(database, uuid4(), request, None)
        operation = uuid4()
        first = labels.print_labels(database, operation, request, address)
        assert first['state'] == 'queued' and first['spool_job_id'] == 17
        assert labels.print_labels(database, operation, request, address) == first
        assert sent == [expected]
        changed_address = labels.LabelRequest(record_ids=[other['id']], purpose='replacement')
        with pytest.raises(StaleSetting, match='another Opa TEK URL'):
            labels.print_labels(database, uuid4(), changed_address, 'http://192.168.1.10:8086')
        with pytest.raises(StaleSetting, match='already has a print request'):
            labels.print_labels(database, uuid4(), request, address)
        duplicate = labels.LabelRequest(record_ids=[other['id']], purpose='replacement', reason='Torn label',
                                        previous_job=operation, copies=2)
        monkeypatch.setattr(labels, 'cups_job_status', lambda *_: None)
        reprint_id = uuid4()
        reprint = labels.print_labels(database, reprint_id, duplicate, address)
        assert reprint['state'] == 'queued'
        assert labels.job_status(database, reprint_id)['queue_status'] is None
        assert sent[-1] == [expected[1], expected[1]]
        monkeypatch.setattr(labels, 'cups_job_status', lambda *_: 'processing')
        jobs = labels.history(database, other['id'])
        assert jobs[0]['request']['reason'] == 'Torn label' and jobs[1]['id'] == str(operation)

        purge(database, item['id'])
        replay = labels.print_labels(database, operation, request, address)
        assert replay['request']['record_ids'] == [other['id']]
        assert replay['original_page_count'] == 2 and replay['spool_job_id'] == 17
        assert replay == labels.history(database, other['id'])[1]
        assert labels.job_status(database, operation)['queue_status'] == 'processing'
        assert labels.history(database, item['id']) == []
        with pytest.raises(StaleSetting, match='different labels'):
            labels.print_labels(database, operation, labels.LabelRequest(record_ids=[other['id']]), address)
        assert len(sent) == 2

        def submit_then_purge(dc, geometry, title, images, on_start):
            printer_id = submit(dc, geometry, title, images, on_start)
            purge(database, other['id'])
            return printer_id

        monkeypatch.setattr(labels, 'submit_pages', submit_then_purge)
        last_id = uuid4()
        last = labels.print_labels(database, last_id, duplicate, address)
        assert last['spool_job_id'] == 17 and last['state'] == 'queued'
        assert last['request']['record_ids'] == [] and last['request']['reason'] == ''
        assert last['original_page_count'] == 2
        assert labels.print_labels(database, last_id, duplicate, address) == last
        assert len(sent) == 3
        assert labels.history(database, other['id']) == []
        with database.engine.connect() as connection:
            assert connection.exec_driver_sql('SELECT count(*) FROM label_job_page').scalar_one() == 0
    finally:
        database.close()


def test_direct_print_reissues_windows_label_at_docker_address(tmp_path, monkeypatch):
    database = Database(tmp_path)
    database.initialize()
    try:
        [item] = cultures.register_cultures(database, registration(database))
        original = 'https://192.0.2.10:8443'
        current = 'http://192.0.2.20:8085'
        request = labels.LabelRequest(record_ids=[item['id']], purpose='direct')
        observed = []

        @contextmanager
        def printer(_queue, _stock):
            yield 'M100', PageGeometry((203, 203), (320, 240), (320, 240))

        def submit(_queue, _geometry, _title, pages, on_start):
            observed.append(pages[0].tobytes())
            on_start(1)
            return 1

        monkeypatch.setattr(labels, 'printer_context', printer)
        monkeypatch.setattr(labels, 'submit_pages', submit)
        original_job = uuid4()
        labels.print_labels(database, original_job, request, original)
        new_job = uuid4()
        expected = labels.preview_labels(database, request, current)
        operation = request.model_copy(update={'preview_hash': expected['preview_hash']})
        receipt = labels.print_labels(database, new_job, operation, current)
        assert receipt['state'] == 'queued'
        assert labels.print_labels(database, new_job, operation, current) == receipt
        expected_png = b64decode(expected['items'][0]['image'].split(',')[1])
        assert observed[1] == Image.open(BytesIO(expected_png)).tobytes()
        assert len(observed) == 2 and observed[0] != observed[1]
        assert {job['id'] for job in labels.history(database, item['id'])} == {str(original_job), str(new_job)}
        with database.engine.connect() as connection:
            assert connection.exec_driver_sql('SELECT url FROM label_link').scalar_one() == f"{original}/r/{item['id']}"
        reuse = labels.LabelRequest(record_ids=[item['id']], purpose='replacement', previous_job=new_job)
        with pytest.raises(StaleSetting, match='saved label uses another Opa TEK URL'):
            labels.print_labels(database, uuid4(), reuse, original)
    finally:
        database.close()


def test_populated_label_receipt_upgrade_preserves_exact_replay_and_count(tmp_path):
    database = Database(tmp_path)
    database.path.parent.mkdir()
    engine = make_engine(database.path)
    operation = uuid4()
    request = labels.LabelRequest(record_ids=[uuid4(), uuid4()], copies=3, purpose='replacement', reason='Révision')
    with engine.begin() as connection:
        command.upgrade(migration_config(connection), '0029_review_and_stock_guards')
        connection.exec_driver_sql('''
            INSERT INTO label_job (id, request, stock, template_version, state, created_at, updated_at, windows_job_id)
            VALUES (?, ?, ?, 1, 'outcome_unknown', 'fixture', 'fixture', 42)
        ''', (str(operation), json.dumps(request.model_dump(mode='json')), labels.Stock().model_dump_json()))
    engine.dispose()
    database.initialize()
    try:
        receipt = labels.print_labels(database, operation, request, None)
        assert receipt['spool_job_id'] == 42 and receipt['original_page_count'] == 6
        with pytest.raises(StaleSetting, match='different labels'):
            labels.print_labels(database, operation, request.model_copy(update={'reason': 'Other'}), None)
    finally:
        database.close()
