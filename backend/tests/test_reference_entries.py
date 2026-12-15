import base64
import hashlib
from io import BytesIO
from uuid import uuid4

import pytest
from alembic import command
from PIL import Image

from opatek.persistence.backup import create_backup, inspect_archive, restore_backup
from opatek.persistence.database import Database, StaleSetting, make_engine, migration_config
from opatek.reference.entries import CreateEntry, EditEntry, create_entry, edit_entry, entry_image, linked_lab_images
from opatek.reference.library import list_reference, reference_photo, save_bookmark
from opatek.services.collection import get_strain, insert_strain
from opatek.services import grows, recipes
from opatek.services.culture_photos import save_photo
from opatek.services.cultures import change_lifecycle, register_cultures
from reference_fixture import PHOTO_A, PROFILE_A, make_package


@pytest.fixture
def database(tmp_path):
    db = Database(tmp_path / 'isolated')
    db.initialize()
    try:
        yield db
    finally:
        db.close()


def image_bytes():
    file = BytesIO()
    Image.new('RGB', (16, 12), '#586d42').save(file, format='PNG')
    return file.getvalue()


def test_legacy_entry_retry_and_registration(database):
    original = image_bytes()
    identifier = str(uuid4())
    data = {
        'request_id': identifier, 'name': 'Personal encyclopedia fixture',
        'characteristics': 'User notes on appearance', 'origins_and_habitat': 'Recorded origin',
        'potency': 'User-provided text', 'images': [base64.b64encode(original).decode()],
    }
    for _ in range(2):
        assert create_entry(database, CreateEntry.model_validate(data)) == {'id': identifier}
    with pytest.raises(StaleSetting):
        create_entry(database, CreateEntry.model_validate({**data, 'name': 'Changed'}))
    [entry] = list_reference(database, 'personal')['items']
    assert entry['authored']
    assert {key: entry[key] for key in ('name', 'characteristics', 'origins_and_habitat', 'potency')} == {
        key: data[key] for key in ('name', 'characteristics', 'origins_and_habitat', 'potency')
    }
    [photo] = entry['photos']
    assert entry_image(database, identifier, photo['id']) == (original, 'image/png')
    assert photo['credit'] is None and photo['license'] is None
    assert database.summary()['record_count'] == 0

    [culture] = register_cultures(database, {
        'request_id': str(uuid4()), 'reference_id': identifier, 'culture_type': 'agar',
        'name': 'Fixture record', 'form': 'Plate', 'acquired_on': '2026-01-05',
        'origin': 'Isolated test',
    })
    strain = get_strain(database, culture['strain_id'])
    assert (strain['reference_id'], strain['species_label'], strain['culture_count']) == (
        identifier, 'Unspecified', 1,
    )


def test_edit_entry_and_linked_cycle_photos(database):
    original = image_bytes()
    profile_id = create_entry(database, CreateEntry(request_id=uuid4(), name='Cycle fixture'))['id']
    [spawn] = register_cultures(database, {
        'request_id': str(uuid4()), 'reference_id': profile_id, 'culture_type': 'spawn',
        'name': 'Linked donor', 'form': 'Bag', 'acquired_on': '2026-01-05', 'origin': 'Fixture',
    })
    change_lifecycle(database, spawn['id'], {'revision': 1, 'confirmed': True, 'lifecycle': 'ready'})
    recipe = recipes.create_recipe(database, {'request_id': str(uuid4()), 'category': 'substrate',
                                               'name': 'Synthetic mix', 'mix': 'Fixture'})
    [container_id] = grows.register_independent_containers(database, {
        'request_id': str(uuid4()), 'quantity': 1, 'source_id': spawn['id'],
        'recipe_id': recipe['id'], 'ratio': '1:2',
    })['items']
    culture_photo_id, container_photo_id = str(uuid4()), str(uuid4())
    save_photo(database, spawn['id'], culture_photo_id, None, original)
    save_photo(database, container_id, container_photo_id, None, original,
               get_record=grows.get_container_row, details=grows.container_details)
    unlinked_id = create_entry(database, CreateEntry(request_id=uuid4(), name='Unlinked fixture'))['id']
    edited = EditEntry(revision=1, name='Edited cycle fixture', characteristics='Edited notes')
    assert edit_entry(database, profile_id, edited) == {'id': profile_id}
    with pytest.raises(StaleSetting):
        edit_entry(database, profile_id, edited)
    [profile] = list_reference(database, 'Edited')['items']
    assert (profile['id'], profile['characteristics'], profile['revision'], profile['photos']) == (
        profile_id, 'Edited notes', 2, [],
    )
    assert {(item['id'], item['record_id'], item['kind']) for item in linked_lab_images(database, profile_id)} == {
        (culture_photo_id, spawn['id'], 'culture'), (container_photo_id, container_id, 'container'),
    }
    assert linked_lab_images(database, unlinked_id) == []


def test_authored_entry_and_original_image_survive_backup(database, tmp_path):
    original = image_bytes()
    command = CreateEntry(request_id=uuid4(), name='Backup fixture', images=[base64.b64encode(original).decode()])
    identifier = create_entry(database, command)['id']
    save_bookmark(database, identifier, {'favorite': True, 'note': 'Retain this note', 'revision': 0})
    [before] = list_reference(database)['items']
    archive = tmp_path / 'reference-entries.zip'
    create_backup(database.root, archive)
    preview = inspect_archive(archive, database.root)
    database.close()
    restore_backup(database.root, archive, confirmed=True, expected_sha256=preview['sha256'])
    database.initialize()
    assert list_reference(database)['items'] == [before]
    assert entry_image(database, identifier, before['photos'][0]['id']) == (original, 'image/png')


def test_upgrade_keeps_installed_entry_link_bookmark_and_photo(tmp_path):
    package, folder = make_package(tmp_path, ids=(PROFILE_A,), with_photo=True)
    db = Database(tmp_path)
    db.path.parent.mkdir()
    engine = make_engine(db.path)
    try:
        with engine.begin() as connection:
            command.upgrade(migration_config(connection), '0013_syringe_usage')
            connection.exec_driver_sql("INSERT INTO reference_identity VALUES (?, 'Synthetic reference A', 'educational')",
                                       (PROFILE_A,))
            connection.exec_driver_sql("INSERT INTO reference_bookmark VALUES (?,1,'Old note',2,'created','updated')",
                                       (PROFILE_A,))
            manifest_hash = hashlib.sha256((folder / 'manifest.json').read_bytes()).hexdigest()
            connection.exec_driver_sql("INSERT INTO reference_installation VALUES (?, 'p. cubensis', 4, ?, ?)",
                                       (package, manifest_hash, 'a' * 64))
            strain_id = insert_strain(connection, {'name': 'Linked before upgrade', 'species_label': 'Fixture',
                                                  'notes': '', 'reference_id': PROFILE_A})
    finally:
        engine.dispose()
    db.initialize()
    try:
        assert db.revision == '0039_generic_spool_job_ids'
        create_entry(db, CreateEntry(request_id=uuid4(), name='Another entry'))
        [entry] = list_reference(db, favorites_only=True)['items']
        assert (entry['id'], entry['note'], entry['bookmark_revision']) == (PROFILE_A, 'Old note', 2)
        assert entry['photos'][0]['credit'] == 'Synthetic fixture'
        assert get_strain(db, strain_id)['reference_id'] == PROFILE_A
        edit_entry(db, PROFILE_A, EditEntry(revision=0, name='Local title', characteristics='My notes',
                                           images=[base64.b64encode(image_bytes()).decode()]))
        [edited] = list_reference(db, favorites_only=True)['items']
        assert (edited['name'], edited['characteristics'], edited['note'], edited['revision']) == (
            'Local title', 'My notes', 'Old note', 1,
        )
        assert edited['photos'][0] == entry['photos'][0]
        assert entry_image(db, PROFILE_A, edited['photos'][1]['id']) == (image_bytes(), 'image/png')
        assert get_strain(db, strain_id)['reference_id'] == PROFILE_A
        assert reference_photo(db, package, PHOTO_A) == (
            (folder / 'photos' / (PHOTO_A + '.png')).read_bytes(), 'image/png',
        )
    finally:
        db.close()
