"""Saved mix specifications referenced by individual lab records."""
import json
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import text

from opatek.persistence.database import StaleSetting

RecipeCategory = Literal['liquid', 'substrate', 'agar', 'spawn']
RecipeUnit = Literal[
    'mg', 'g', 'kg', 'oz', 'lb', 'mL', 'L', 'tsp', 'tbsp', 'fl_oz', 'cup', 'pt', 'qt',
    'gal', 'dry_qt', 'each', 'brick', 'bag', 'jar', 'plate',
]
Amount = Annotated[Decimal, Field(ge=Decimal('0.000001'), le=Decimal('1000000000'), decimal_places=6)]


class Measurement(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    amount: Amount
    unit: RecipeUnit


class Ingredient(Measurement):
    name: str = Field(min_length=1, max_length=160)
    maximum: Amount | None = None

    @model_validator(mode='after')
    def validate_range(self):
        if self.maximum is not None and self.maximum < self.amount:
            raise ValueError('The upper amount must be at least the lower amount.')
        return self


class RecipeMeasurements(BaseModel):
    model_config = ConfigDict(extra='forbid')
    yield_: Measurement = Field(alias='yield')
    ingredients: list[Ingredient] = Field(min_length=1, max_length=100)


class NewRecipe(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    request_id: UUID
    category: RecipeCategory
    name: str = Field(min_length=1, max_length=160)
    mix: str = Field(default='', max_length=10000)
    measurements: RecipeMeasurements | None = None

    @model_validator(mode='after')
    def require_contents(self):
        if not self.mix and self.measurements is None:
            raise ValueError('Enter ingredients and a batch yield, or supply recipe text.')
        return self


class EditRecipe(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=160)
    mix: str = Field(default='', max_length=10000)
    measurements: RecipeMeasurements | None = None

    @model_validator(mode='after')
    def require_contents(self):
        if not self.mix and self.measurements is None:
            raise ValueError('Enter ingredients and a batch yield, or supply recipe text.')
        return self


def read_recipe(row):
    recipe = dict(row)
    recipe.pop('measurements_added', None)
    stored = recipe['measurements']
    recipe['measurements'] = json.loads(stored) if stored is not None else None
    return recipe


def require_recipe(connection, identifier, category):
    found = connection.execute(text('SELECT category FROM recipe WHERE id=:id'),
                               {'id': identifier}).scalar_one_or_none()
    if found is None or found != category:
        raise StaleSetting('Choose a saved recipe from the matching mix category.')


def create_recipe(database, command):
    command = NewRecipe.model_validate(command)
    fields = command.model_dump(mode='json', exclude={'measurements'})
    measurements = command.measurements
    fields['measurements'] = measurements.model_dump_json(by_alias=True) if measurements else None
    with database.write() as connection:
        connection.execute(text("""
            INSERT INTO recipe (id, category, name, mix, measurements)
            VALUES (:request_id, :category, :name, :mix, :measurements) ON CONFLICT(id) DO NOTHING
        """), fields)
        row = connection.execute(text("""
            SELECT id, category, name, mix, measurements, measurements_added FROM recipe WHERE id=:request_id
        """), fields).mappings().one()
        if any(row[key] != fields[key] for key in ('category', 'name', 'mix')):
            raise StaleSetting('This recipe request was already used with different values.')
        initial_measurements = None if row['measurements_added'] else row['measurements']
        if initial_measurements != fields['measurements']:
            raise StaleSetting('This recipe request was already used with different measurements.')
        return read_recipe(row)


def add_measurements(database, identifier, command):
    measurements = RecipeMeasurements.model_validate(command).model_dump_json(by_alias=True)
    fields = {'id': identifier, 'measurements': measurements}
    with database.write() as connection:
        connection.execute(text("""
            UPDATE recipe SET measurements=:measurements, measurements_added=1
            WHERE id=:id AND measurements IS NULL
        """), fields)
        row = connection.execute(text("""
            SELECT id, category, name, mix, measurements FROM recipe WHERE id=:id
        """), fields).mappings().one_or_none()
        if row is None:
            raise StaleSetting('This recipe is no longer available.')
        if row['measurements'] != measurements:
            raise StaleSetting('Measurements were already added to this recipe. Reload Recipes to see them.')
        return read_recipe(row)


def edit_recipe(database, identifier, command):
    command = EditRecipe.model_validate(command)
    fields = command.model_dump(mode='json', exclude={'measurements'})
    measurements = command.measurements
    fields['measurements'] = measurements.model_dump_json(by_alias=True) if measurements else None
    fields['id'] = identifier
    with database.write() as connection:
        connection.execute(text("""
            UPDATE recipe
            SET name=:name, mix=:mix, measurements=:measurements,
                measurements_added=CASE WHEN measurements IS NULL AND :measurements IS NOT NULL THEN 1 ELSE measurements_added END
            WHERE id=:id
        """), fields)
        row = connection.execute(text("""
            SELECT id, category, name, mix, measurements FROM recipe WHERE id=:id
        """), fields).mappings().one_or_none()
        if row is None:
            raise StaleSetting('This recipe is no longer available.')
        return read_recipe(row)


def list_recipes(database):
    with database.engine.connect() as connection:
        return [read_recipe(row) for row in connection.execute(text("""
            SELECT id, category, name, mix, measurements FROM recipe ORDER BY name COLLATE NOCASE, id
        """)).mappings()]
