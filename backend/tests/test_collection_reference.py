import json
import sqlite3
from contextlib import closing
from uuid import uuid4
import pytest
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from fastapi.testclient import TestClient
from opatek.main import create_app
from opatek.persistence.database import Database, StaleSetting, allocate_identity
from opatek.persistence.backup import create_backup, inspect_archive, restore_backup
from opatek.services import collection
from opatek.reference.library import read_package, list_reference, save_bookmark, PackageError
from reference_fixture import activate_package, make_package, PROFILE_A, PROFILE_B


@pytest.fixture
def database(tmp_path):
    db = Database(tmp_path)
    db.initialize()
    yield db
    db.close()


def strain_command(**changes):
    return {'name': 'Synthetic edible strain', 'species_label': 'User-provided edible label', 'notes': 'Synthetic test notes', 'edible_confirmed': True, 'request_id': str(uuid4()), **changes}


def counts(db):
    with db.engine.connect() as connection:
        return dict(connection.exec_driver_sql('SELECT kind,count(*) FROM record GROUP BY kind').all())


def test_create_exactly_one_strain_no_material_retry_and_edit(database):
    assert collection.list_strains(database) == []
    assert counts(database) == {}
    command = strain_command()
    first = collection.create_strain(database, command)
    assert first['code'] == 'ST-000001' and first['culture_count'] == 0
    assert collection.create_strain(database, command)['id'] == first['id']
    assert counts(database) == {'personal_strain': 1}
    with pytest.raises(StaleSetting):
        collection.create_strain(database, {**command, 'name': 'Changed payload'})
    edit = {key: value for key,value in command.items() if key != 'request_id'}
    updated = collection.edit_strain(database, first['id'], {**edit, 'name': 'Revised synthetic name', 'revision': 1})
    assert updated['revision'] == 2 and updated['code'] == first['code']
    with pytest.raises(StaleSetting):
        collection.edit_strain(database, first['id'], {**edit, 'revision': 1})
    detail = collection.get_strain(database, first['id'])
    assert [row['snapshot']['name'] for row in detail['history']] == ['Revised synthetic name','Synthetic edible strain']
    assert len(collection.list_strains(database, 'revised')) == 1
    assert collection.list_strains(database, 'no match') == []
    assert counts(database) == {'personal_strain': 1}


@pytest.mark.parametrize('changes', [{'name': ' '}, {'species_label': ' '}, {'edible_confirmed': 'true'}, {'reference_id': 'not-a-uuid'}, {'notes': 'x'*10001}])
def test_invalid_strain_is_rejected_without_records(database, changes):
    with pytest.raises(ValidationError):
        collection.create_strain(database, strain_command(**changes))
    assert counts(database) == {}


def test_atomic_failure_and_database_subtype_guards(database, monkeypatch):
    def fail(*args):
        raise RuntimeError('Injected history failure')
    with monkeypatch.context() as patch:
        patch.setattr(collection, '_history', fail)
        with pytest.raises(RuntimeError):
            collection.create_strain(database, strain_command())
    assert counts(database) == {}
    strain = collection.create_strain(database, strain_command())
    assert strain['code'] == 'ST-000001'
    with pytest.raises(IntegrityError), database.write() as connection:
        connection.execute(text('DELETE FROM strain_history WHERE record_id=:id'), {'id': strain['id']})
    with pytest.raises(IntegrityError), database.write() as connection:
        identifier,code=allocate_identity(connection,'culture')
        connection.execute(text("INSERT INTO record(id,code,kind,title,created_at,updated_at) VALUES(:id,:code,'culture','Synthetic','now','now')"),{'id':identifier,'code':code})
        connection.execute(text("INSERT INTO personal_strain (record_id,species_label,notes) VALUES(:id,'invalid','')"),{'id':identifier})
    with pytest.raises(IntegrityError), database.write() as connection:
        connection.execute(text("INSERT INTO personal_strain (record_id,species_label,notes) VALUES(:id,'invalid','')"),{'id':str(uuid4())})
    assert counts(database) == {'personal_strain': 1}


def test_offline_reader_ambiguity_unknown_sources_and_independent_favorites(database):
    assert list_reference(database) == {'package': None, 'packages': [], 'error': None, 'items': []}
    identifier,directory = make_package(database.root)
    with pytest.raises(PackageError):
        activate_package(database, identifier)
    activate_package(database, identifier, allow_synthetic=True)
    result = list_reference(database, 'SHARED SYNTHETIC ALIAS')
    assert len(result['items']) == 2
    assert all(item['ambiguous_aliases'] == ['Shared synthetic alias'] for item in result['items'])
    assert result['items'][0]['sources'][0]['author'] is None
    saved=save_bookmark(database, PROFILE_A, {'favorite': True, 'note': 'Personal test note', 'revision': 0})
    assert saved['revision'] == 1
    assert counts(database) == {}
    assert [item['id'] for item in list_reference(database, favorites_only=True)['items']] == [PROFILE_A]
    with pytest.raises(StaleSetting):
        save_bookmark(database, PROFILE_A, {'favorite': False, 'note': '', 'revision': 0})
    next_id,_ = make_package(database.root, (PROFILE_B,))
    activate_package(database, next_id, allow_synthetic=True)
    retained=list_reference(database, favorites_only=True)['items'][0]
    assert retained['id'] == PROFILE_A and retained['available'] is False and retained['note'] == 'Personal test note'
    assert directory.is_dir() and counts(database) == {}


def test_tampered_package_and_unsupported_contract_preserve_bookmarks(database):
    identifier,directory = make_package(database.root)
    activate_package(database, identifier, allow_synthetic=True)
    save_bookmark(database, PROFILE_A, {'favorite': True, 'note': 'Retain this', 'revision': 0})
    path=directory/'manifest.json'; manifest=json.loads(path.read_text());manifest['format_version']=999;path.write_text(json.dumps(manifest))
    with pytest.raises(PackageError):
        read_package(directory)
    result=list_reference(database)
    assert result['error'] and result['items'][0]['note'] == 'Retain this'
    with pytest.raises(PackageError):
        activate_package(database, identifier, allow_synthetic=True)
    assert counts(database) == {}


def test_collection_bookmark_and_package_backup_roundtrip(database, tmp_path):
    entry=collection.create_strain(database,strain_command())
    identifier,directory=make_package(database.root)
    activate_package(database,identifier,allow_synthetic=True)
    save_bookmark(database,PROFILE_A,{'favorite':True,'note':'Retained note','revision':0})
    expected=(directory/'reference.sqlite3').read_bytes()
    database.close()
    archive=tmp_path/'roundtrip.zip'
    create_backup(tmp_path,archive)
    preview=inspect_archive(archive,tmp_path)
    database.initialize()
    save_bookmark(database,PROFILE_A,{'favorite':False,'note':'Changed','revision':1})
    database.close()
    restore_backup(tmp_path,archive,confirmed=True,expected_sha256=preview['sha256'])
    database.initialize()
    assert collection.get_strain(database,entry['id'])['notes']=='Synthetic test notes'
    assert counts(database)=={'personal_strain':1}
    assert list_reference(database,favorites_only=True)['items'][0]['note']=='Retained note'
    assert (directory/'reference.sqlite3').read_bytes()==expected


def test_m6_api_requires_session_and_csrf(database):
    with TestClient(create_app(database=database),base_url='http://127.0.0.1') as client:
        assert client.get('/api/v1/collection').status_code==403
        assert client.post('/api/v1/collection',json=strain_command()).status_code==403
        headers={'X-OpaTEK-Client':'web','Origin':'http://127.0.0.1'}
        token=client.get('/api/v1/session',headers=headers).json()['csrf_token']
        headers['X-OpaTEK-CSRF']=token
        assert client.get('/api/v1/collection',headers=headers).json()=={'items':[]}
        response=client.post('/api/v1/collection',headers=headers,json=strain_command())
        assert response.status_code==200
        assert client.get('/api/v1/collection/'+response.json()['id'],headers=headers).json()['history'][0]['revision']==1
        assert client.get('/api/v1/reference',headers=headers).status_code==404
        assert client.put('/api/v1/reference/'+PROFILE_A+'/bookmark',headers=headers,json={'favorite':True,'note':'','revision':0}).status_code==404
        assert client.post('/api/v1/collection',headers={**headers,'Origin':'https://outside.example'},json=strain_command()).status_code==403
        assert counts(database)=={'personal_strain':1}

@pytest.mark.parametrize('corruption', ['database_hash', 'executable_url', 'missing_claim_source', 'view'])
def test_reference_contract_rejects_unsafe_content(database, corruption):
    import hashlib
    identifier, directory = make_package(database.root)
    path = directory / 'reference.sqlite3'
    manifest_path = directory / 'manifest.json'
    if corruption == 'database_hash':
        path.write_bytes(path.read_bytes() + b'changed')
    else:
        with closing(sqlite3.connect(path)) as connection, connection:
            if corruption == 'view':
                connection.execute('CREATE VIEW unexpected AS SELECT * FROM profile')
            else:
                value = json.loads(connection.execute('SELECT document_json FROM profile WHERE id=?', (PROFILE_A,)).fetchone()[0])
                if corruption == 'executable_url':
                    value['sources'][0]['url'] = 'javascript:alert(1)'
                else:
                    value['claims'][0]['source_ids'] = ['missing-source']
                connection.execute('UPDATE profile SET document_json=? WHERE id=?', (json.dumps(value), PROFILE_A))
        manifest = json.loads(manifest_path.read_text())
        manifest['database_sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
        manifest_path.write_text(json.dumps(manifest), encoding='utf-8')
    with pytest.raises(PackageError):
        activate_package(database, identifier, allow_synthetic=True)
    assert list_reference(database)['package'] is None
    assert counts(database) == {}


def test_m5_upgrade_retains_preference_and_installation(tmp_path):
    from alembic import command
    from opatek.persistence.database import make_engine, migration_config
    path=tmp_path/'data/app.sqlite3';path.parent.mkdir()
    engine=make_engine(path)
    with engine.begin() as connection:
        command.upgrade(migration_config(connection),'0002_setting_revision')
        connection.exec_driver_sql("INSERT INTO setting(namespace,key,value_json,revision) VALUES('appearance','sidebar_collapsed','true',3)")
        identifier=connection.exec_driver_sql('SELECT installation_id FROM app_metadata').scalar_one()
    engine.dispose()
    db=Database(tmp_path)
    try:
        db.initialize()
        assert db.revision=='0039_generic_spool_job_ids'
        assert db.get_setting('appearance','sidebar_collapsed')==(True,3)
        assert counts(db)=={}
        assert list_reference(db)['items']==[]
        with db.engine.connect() as connection:
            assert connection.exec_driver_sql('SELECT installation_id FROM app_metadata').scalar_one()==identifier
        assert len(list((tmp_path/'backups/upgrades').glob('*.sqlite3')))==1
    finally:db.close()
