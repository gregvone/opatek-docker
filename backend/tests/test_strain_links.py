import hashlib
import json
import sqlite3
from contextlib import closing
from uuid import uuid4

import pytest
from alembic import command

from opatek.persistence.backup import create_backup, inspect_archive, restore_backup
from opatek.persistence.database import Database, StaleSetting, make_engine, migration_config
from opatek.reference.library import PackageError, list_reference, reference_photo
from opatek.services import collection, cultures
from reference_fixture import activate_package, PHOTO_A, PROFILE_A, PROFILE_B, make_package


@pytest.fixture
def database(tmp_path):
    db = Database(tmp_path)
    db.initialize()
    try:
        yield db
    finally:
        db.close()


def strain_body(**fields):
    return {'request_id': str(uuid4()), 'name': 'Personal strain', 'species_label': 'P. cubensis', **fields}


def culture_body(**fields):
    return {'request_id': str(uuid4()), 'name': 'Synthetic physical record',
            'culture_type': 'agar', 'form': 'Plate', 'acquired_on': '2026-01-02',
            'origin': 'Synthetic registration fixture', **fields}


def test_linked_strain_and_culture_share_reference(database):
    identifier, _ = make_package(database.root, with_photo=True)
    activate_package(database, identifier, allow_synthetic=True)
    body = strain_body(reference_id=PROFILE_A)
    strain = collection.create_strain(database, body)
    assert strain['reference_id'] == PROFILE_A
    assert strain['culture_count'] == 0
    assert cultures.list_cultures(database) == []
    assert collection.create_strain(database, body)['id'] == strain['id']
    with pytest.raises(StaleSetting):
        collection.create_strain(database, strain_body(reference_id=PROFILE_A))
    with pytest.raises(KeyError):
        collection.create_strain(database, strain_body(reference_id=str(uuid4())))
    [culture] = cultures.register_cultures(database, culture_body(reference_id=PROFILE_A))
    assert culture['strain_id'] == strain['id'] and culture['reference_id'] == PROFILE_A
    replacement, _ = make_package(database.root, (PROFILE_B,))
    activate_package(database, replacement, allow_synthetic=True)
    assert cultures.get_culture(database, culture['id'])['reference_name'] == 'Synthetic reference A'
    [second] = cultures.register_cultures(database, culture_body(strain_id=strain['id']))
    assert second['reference_id'] == PROFILE_A
    edited = collection.edit_strain(database, strain['id'], {
        'name': 'Updated personal strain', 'species_label': 'P. cubensis', 'revision': 1,
    })
    assert edited['reference_id'] == PROFILE_A
    assert collection.get_strain(database, strain['id'])['history'][0]['snapshot']['reference_id'] == PROFILE_A


def test_reference_only_registration_rolls_back_and_reuses_strain(database, monkeypatch):
    identifier, _ = make_package(database.root, with_photo=True)
    activate_package(database, identifier, allow_synthetic=True)
    body = culture_body(reference_id=PROFILE_A, quantity=2)

    def fail(*_):
        raise RuntimeError('Injected registration fault')

    with monkeypatch.context() as patch:
        patch.setattr(cultures, '_insert_culture', fail)
        with pytest.raises(RuntimeError, match='registration fault'):
            cultures.register_cultures(database, body)
    assert collection.list_strains(database) == []
    assert cultures.list_cultures(database) == []
    records = cultures.register_cultures(database, body)
    assert [item['code'] for item in records] == ['AG-000001', 'AG-000002']
    assert cultures.register_cultures(database, body) == records
    [strain] = collection.list_strains(database)
    assert (strain['code'], strain['species_label'], strain['reference_id'], strain['culture_count']) == (
        'ST-000001', 'P. cubensis', PROFILE_A, 2,
    )
    assert all(item['strain_id'] == strain['id'] for item in records)
    [third] = cultures.register_cultures(database, culture_body(reference_id=PROFILE_A))
    assert third['strain_id'] == strain['id'] and len(collection.list_strains(database)) == 1


def test_credited_photo_serving_tampering_and_backup(database):
    package_id, directory = make_package(database.root, with_photo=True)
    photo_file = directory / 'photos' / (PHOTO_A + '.png')
    original = photo_file.read_bytes()
    photo_file.write_bytes(b'bad photo')
    with pytest.raises(PackageError, match='checksum'):
        activate_package(database, package_id, allow_synthetic=True)
    photo_file.write_bytes(original)
    activate_package(database, package_id, allow_synthetic=True)
    strain = collection.create_strain(database, strain_body(reference_id=PROFILE_A))
    reference = list_reference(database)
    profile = next(item for item in reference['items'] if item['id'] == PROFILE_A)
    assert profile['photos'][0]['credit'] == 'Synthetic fixture'
    assert profile['photos'][0]['license'] == 'Test fixture only'
    assert reference_photo(database, package_id, PHOTO_A) == (original, 'image/png')
    photo_file.write_bytes(b'changed after activation')
    with pytest.raises(KeyError):
        reference_photo(database, package_id, PHOTO_A)
    photo_file.write_bytes(original)

    root = database.root
    database.close()
    archive = root / 'linked.zip'
    create_backup(root, archive)
    preview = inspect_archive(archive, root)
    database.initialize()
    collection.edit_strain(database, strain['id'], {
        'name': 'Temporarily unlinked', 'species_label': 'P. cubensis', 'revision': 1, 'reference_id': None,
    })
    database.close()
    restore_backup(root, archive, confirmed=True, expected_sha256=preview['sha256'])
    database.initialize()
    assert collection.get_strain(database, strain['id'])['reference_id'] == PROFILE_A
    assert photo_file.read_bytes() == original


def test_upgrade_keeps_m7_strain_identity_and_retry_receipt(tmp_path):
    path = tmp_path / 'data/app.sqlite3'
    path.parent.mkdir()
    identifier = str(uuid4())
    body = strain_body(edible_confirmed=True, notes='Saved on M7')
    fields = {key: value for key, value in body.items() if key != 'request_id'}
    payload_hash = hashlib.sha256(json.dumps(fields, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    engine = make_engine(path)
    try:
        with engine.begin() as connection:
            command.upgrade(migration_config(connection), '0004_culture_registration')
            connection.exec_driver_sql(
                "INSERT INTO record (id,code,kind,title,created_at,updated_at) VALUES (?, 'ST-000001', 'personal_strain', ?, 'now', 'now')",
                (identifier, fields['name']),
            )
            connection.exec_driver_sql('INSERT INTO personal_strain VALUES (?,?,?)',
                                       (identifier, fields['species_label'], fields['notes']))
            connection.exec_driver_sql('INSERT INTO strain_command VALUES (?,?,?)',
                                       (body['request_id'], payload_hash, identifier))
    finally:
        engine.dispose()

    db = Database(tmp_path)
    try:
        db.initialize()
        saved = collection.create_strain(db, body)
        assert (saved['id'], saved['code'], saved['reference_id'], saved['notes']) == (
            identifier, 'ST-000001', None, 'Saved on M7',
        )
        assert len(collection.list_strains(db)) == 1
        [safety] = (tmp_path / 'backups/upgrades').glob('*.sqlite3')
        with closing(sqlite3.connect(safety)) as connection:
            assert connection.execute('SELECT version_num FROM alembic_version').fetchone() == ('0004_culture_registration',)
    finally:
        db.close()
