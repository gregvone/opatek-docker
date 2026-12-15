import json
import sqlite3
from contextlib import closing
import threading
import uuid
from pathlib import Path

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from opatek.main import create_app
from opatek.persistence import database as module
from opatek.persistence.database import Database, StorageUnavailable, StaleSetting, allocate_identity, make_engine, migration_config


def older_database(root):
    path = root / 'data' / 'app.sqlite3'
    path.parent.mkdir(parents=True)
    engine = make_engine(path)
    with engine.begin() as connection:
        command.upgrade(migration_config(connection), '0001_foundation')
        connection.exec_driver_sql("INSERT INTO setting(namespace,key,value_json) VALUES('appearance','sidebar_collapsed','true')")
        connection.execute(text('INSERT INTO record(id,code,kind,title,created_at,updated_at) VALUES(:id,:code,:kind,:title,:stamp,:stamp)'),
            {'id': '11111111-1111-4111-8111-111111111111', 'code': 'ST-000001', 'kind': 'personal_strain', 'title': 'Edible test fixture', 'stamp': '2026-11-09T00:00:00+00:00'})
        connection.exec_driver_sql("UPDATE code_counter SET next_value=2 WHERE kind='personal_strain'")
    engine.dispose()
    return path


def test_new_database_empty_and_settings_survive_restart(tmp_path):
    database = Database(tmp_path)
    database.initialize()
    assert database.path == tmp_path / 'data' / 'app.sqlite3'
    assert database.summary() == {'status': 'ready', 'schema_revision': '0039_generic_spool_job_ids', 'record_count': 0}
    with database.engine.connect() as connection:
        installation = connection.exec_driver_sql('SELECT installation_id FROM app_metadata').scalar_one()
        assert str(uuid.UUID(installation)) == installation
        assert connection.exec_driver_sql('SELECT count(*) FROM setting').scalar_one() == 0
        assert connection.exec_driver_sql('PRAGMA journal_mode').scalar_one() == 'delete'
    assert database.set_setting('appearance', 'sidebar_collapsed', True, 0) == 1
    with pytest.raises(StaleSetting):
        database.set_setting('appearance', 'sidebar_collapsed', False, 0)
    with pytest.raises(ValueError):
        database.set_setting('appearance', 'sidebar_collapsed', 'true', 1)
    database.close()
    restarted = Database(tmp_path)
    try:
        restarted.initialize()
        assert restarted.get_setting('appearance', 'sidebar_collapsed') == (True, 1)
        with restarted.engine.connect() as connection:
            assert connection.exec_driver_sql('SELECT installation_id FROM app_metadata').scalar_one() == installation
        assert restarted.summary()['record_count'] == 0
    finally:
        restarted.close()


def test_populated_upgrade_preserves_data_constraints_and_safety_copy(tmp_path):
    older_database(tmp_path)
    database = Database(tmp_path)
    try:
        database.initialize()
        assert database.get_setting('appearance', 'sidebar_collapsed') == (True, 1)
        with database.engine.connect() as connection:
            row = connection.exec_driver_sql('SELECT id,code,title FROM record').one()
            assert tuple(row) == ('11111111-1111-4111-8111-111111111111','ST-000001','Edible test fixture')
            assert 'ix_record_archive_updated' in {row[1] for row in connection.exec_driver_sql("PRAGMA index_list('record')")}
        backups = list((tmp_path / 'backups/upgrades').glob('*.sqlite3'))
        assert len(backups) == 1
        with closing(sqlite3.connect(backups[0])) as backup, backup:
            assert backup.execute('SELECT version_num FROM alembic_version').fetchone()[0] == '0001_foundation'
            assert backup.execute('SELECT title FROM record').fetchone()[0] == 'Edible test fixture'
        with pytest.raises(IntegrityError), database.write() as connection:
            connection.exec_driver_sql("UPDATE record SET code='changed'")
        with pytest.raises(IntegrityError), database.write() as connection:
            connection.exec_driver_sql('UPDATE setting SET revision=0')
        assert not database.marker.exists()
    finally:
        database.close()


def test_foreign_keys_on_each_connection_and_unique_permanent_ids(tmp_path):
    database = Database(tmp_path)
    database.initialize()
    try:
        # Simultaneous connections prove connection hooks, not one lucky pooled connection.
        with database.engine.connect() as first, database.engine.connect() as second:
            assert first.exec_driver_sql('PRAGMA foreign_keys').scalar_one() == 1
            assert second.exec_driver_sql('PRAGMA foreign_keys').scalar_one() == 1
        for _ in range(2):
            with pytest.raises(IntegrityError), database.write() as connection:
                connection.exec_driver_sql("INSERT INTO code_counter(kind,next_value) VALUES('missing',1)")
        allocated = []
        with database.write() as connection:
            for _ in range(3):
                identity, code = allocate_identity(connection, 'culture')
                allocated.append((identity, code))
                connection.execute(text('INSERT INTO record(id,code,kind,title,created_at,updated_at) VALUES(:id,:code,\'culture\',\'Fixture\',\'date\',\'date\')'), {'id': identity, 'code': code})
        assert len({str(uuid.UUID(identity)) for identity, _ in allocated}) == 3
        assert [code for _, code in allocated] == ['CU-000001','CU-000002','CU-000003']
        with pytest.raises(IntegrityError), database.write() as connection:
            connection.execute(text("INSERT INTO record(id,code,kind,title,created_at,updated_at) VALUES(:id,'CU-000001','culture','Duplicate','date','date')"), {'id': str(uuid.uuid4())})
        database.close()
        database = Database(tmp_path)
        database.initialize()
        with database.write() as connection:
            assert allocate_identity(connection, 'culture')[1] == 'CU-000004'
    finally:
        database.close()


def test_upgrade_failure_rolls_back_ddl_preserves_backup_and_blocks_writes(tmp_path, monkeypatch):
    path = older_database(tmp_path)
    def fail(config, _target):
        config.attributes['connection'].exec_driver_sql('CREATE TABLE partial_upgrade(id INTEGER)')
        raise RuntimeError('Injected migration failure')
    monkeypatch.setattr(module.command, 'upgrade', fail)
    database = Database(tmp_path)
    with pytest.raises(StorageUnavailable):
        database.initialize()
    assert database.marker.exists()
    with pytest.raises(StorageUnavailable), database.write():
        pass
    with pytest.raises(StorageUnavailable, match='needs recovery'):
        Database(tmp_path).initialize()
    with closing(sqlite3.connect(path)) as connection, connection:
        assert connection.execute("SELECT count(*) FROM sqlite_master WHERE name='partial_upgrade'").fetchone()[0] == 0
        assert connection.execute('SELECT version_num FROM alembic_version').fetchone()[0] == '0001_foundation'
        assert connection.execute('SELECT title FROM record').fetchone()[0] == 'Edible test fixture'
    marker = json.loads(database.marker.read_text())
    assert Path(marker['safety_copy']).is_file()
    database.close()


def test_unknown_schema_is_not_modified(tmp_path):
    path = older_database(tmp_path)
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("UPDATE alembic_version SET version_num='future_revision'")
    before = path.read_bytes()
    with pytest.raises(StorageUnavailable, match='unsupported or newer'):
        Database(tmp_path).initialize()
    assert path.read_bytes() == before
    assert not (tmp_path / 'data/upgrade-pending.json').exists()


def test_maintenance_rejects_writes_and_resumes(tmp_path):
    database = Database(tmp_path)
    database.initialize()
    try:
        with database.maintenance():
            with pytest.raises(StorageUnavailable):
                database.set_setting('appearance','sidebar_collapsed',True,0)
        assert database.set_setting('appearance','sidebar_collapsed',True,0) == 1
        with pytest.raises(RuntimeError), database.write() as connection:
            allocate_identity(connection, 'culture')
            raise RuntimeError('Cancel the whole transaction')
        with database.write() as connection:
            assert allocate_identity(connection, 'culture')[1] == 'CU-000001'
    finally:
        database.close()


def test_storage_status_read_only_and_no_setting_mutation_endpoint(tmp_path):
    database = Database(tmp_path)
    database.initialize()
    try:
        with TestClient(create_app(database=database), base_url='http://127.0.0.1') as client:
            response = client.get('/api/v1/storage')
            assert response.status_code == 200
            assert response.json() == {**database.summary(), 'deployment': 'docker'}
            assert client.post('/api/v1/storage', json={}).status_code == 405
            assert client.put('/api/v1/settings', json={}).status_code == 404
    finally:
        database.close()

def test_maintenance_waits_for_active_writer_before_entering(tmp_path):
    database = Database(tmp_path)
    database.initialize()
    entered = threading.Event()
    release = threading.Event()
    errors = []
    def maintain():
        try:
            with database.maintenance():
                entered.set()
                assert release.wait(5)
        except BaseException as exc:
            errors.append(exc)
    thread = threading.Thread(target=maintain)
    try:
        with database.write():
            thread.start()
            assert not entered.wait(.2)
        assert entered.wait(5)
        with pytest.raises(StorageUnavailable), database.write():
            pass
    finally:
        release.set()
        thread.join(5)
        database.close()
    assert not thread.is_alive()
    assert not errors


def test_failed_upgrade_marker_blocks_database_initialization(tmp_path):
    from opatek.persistence.database import Database, StorageUnavailable
    root = tmp_path / 'blocked'
    (root / 'data').mkdir(parents=True)
    (root / 'data/upgrade-pending.json').write_text('{}')
    with pytest.raises(StorageUnavailable, match='needs recovery'):
        Database(root).initialize()
