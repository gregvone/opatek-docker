from uuid import uuid4

import pytest
from alembic import command
from pydantic import ValidationError

from opatek.persistence.database import Database, StaleSetting, make_engine, migration_config
from opatek.services import recipes


def measurements():
    return {
        'yield': {'amount': '8', 'unit': 'qt'},
        'ingredients': [
            {'name': 'Test ingredient', 'amount': '150', 'maximum': '200', 'unit': 'g'},
            {'name': 'Test liquid', 'amount': '4.5', 'unit': 'qt'},
        ],
    }


def test_populated_recipe_upgrade_and_replay(tmp_path):
    identifier = str(uuid4())
    original = 'Original text\nQuantity kept as entered'
    database = Database(tmp_path)
    database.path.parent.mkdir(parents=True)
    engine = make_engine(database.path)
    try:
        with engine.begin() as connection:
            command.upgrade(migration_config(connection), '0030_label_receipts')
            connection.exec_driver_sql('INSERT INTO recipe (id, category, name, mix) VALUES (?, ?, ?, ?)',
                                       (identifier, 'substrate', 'Original', original))
    finally:
        engine.dispose()

    database.initialize()
    try:
        assert recipes.list_recipes(database) == [
            {'id': identifier, 'category': 'substrate', 'name': 'Original', 'mix': original, 'measurements': None},
        ]
        specification = measurements()
        saved = recipes.add_measurements(database, identifier, specification)
        assert saved['id'] == identifier and saved['mix'] == original
        assert saved['measurements']['ingredients'][0] == specification['ingredients'][0]
        assert recipes.add_measurements(database, identifier, specification) == saved
        spec_change = {**specification, 'yield': {'amount': '9', 'unit': 'qt'}}
        with pytest.raises(StaleSetting, match='already added'):
            recipes.add_measurements(database, identifier, spec_change)
        assert recipes.create_recipe(database, {'request_id': identifier, 'category': 'substrate',
                                                'name': 'Original', 'mix': original}) == saved
        assert recipes.list_recipes(database) == [saved]
    finally:
        database.close()


def test_structured_recipe_creation_and_validation(tmp_path):
    database = Database(tmp_path)
    database.initialize()
    try:
        specification = measurements()
        payload = {'request_id': uuid4(), 'name': 'Structured recipe', 'mix': 'Saved note'}
        for category in ('liquid', 'substrate', 'agar', 'spawn'):
            command = {**payload, 'request_id': uuid4(), 'category': category, 'measurements': specification}
            saved = recipes.create_recipe(database, command)
            assert saved['category'] == category
            assert saved['measurements']['yield'] == specification['yield']
            assert recipes.create_recipe(database, command) == saved
            with pytest.raises(StaleSetting, match='different measurements'):
                recipes.create_recipe(database, {**command, 'measurements': None})
        for amount, unit in [('0', 'qt'), ('NaN', 'qt'), ('0.0000001', 'qt'), ('8', 'unknown')]:
            invalid = {**specification, 'yield': {'amount': amount, 'unit': unit}}
            with pytest.raises(ValidationError):
                recipes.create_recipe(database, {**payload, 'category': 'substrate', 'measurements': invalid})
        invalid = {**specification, 'ingredients': [{'name': 'Test', 'amount': '200', 'maximum': '150', 'unit': 'g'}]}
        with pytest.raises(ValidationError, match='upper amount'):
            recipes.create_recipe(database, {**payload, 'category': 'substrate', 'measurements': invalid})
        assert len(recipes.list_recipes(database)) == 4
    finally:
        database.close()


def test_recipe_variation_is_independent_and_retry_safe(tmp_path):
    database = Database(tmp_path)
    database.initialize()
    try:
        source_id = uuid4()
        original = recipes.create_recipe(database, {
            'request_id': source_id, 'category': 'substrate', 'name': 'Original mix', 'mix': 'Original notes',
            'measurements': measurements(),
        })
        copy_command = {
            'request_id': uuid4(), 'category': original['category'], 'name': 'Original mix variation',
            'mix': original['mix'], 'measurements': original['measurements'],
        }
        variation = recipes.create_recipe(database, copy_command)
        assert variation['id'] != original['id']
        assert (variation['category'], variation['mix'], variation['measurements']) == (
            original['category'], original['mix'], original['measurements'],
        )
        assert recipes.create_recipe(database, copy_command) == variation
        legacy = recipes.create_recipe(database, {
            'request_id': uuid4(), 'category': 'substrate', 'name': 'Text-only source', 'mix': 'Use the retained text.',
        })
        legacy_copy = recipes.create_recipe(database, {
            'request_id': uuid4(), 'category': legacy['category'], 'name': 'Text-only source variation',
            'mix': legacy['mix'], 'measurements': None,
        })
        assert legacy_copy['measurements'] is None and legacy_copy['mix'] == legacy['mix']
        saved_original = next(row for row in recipes.list_recipes(database) if row['id'] == original['id'])
        assert saved_original == original
    finally:
        database.close()
