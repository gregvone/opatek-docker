"""Validated quantities and inputs for inventory activity."""
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator


class InventoryInput(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True, allow_inf_nan=False)


class AddStockItem(InventoryInput):
    request_id: UUID
    name: str = Field(min_length=1, max_length=160)
    unit: Literal['each', 'g', 'mL']


class AddEquipment(InventoryInput):
    request_id: UUID
    name: str = Field(min_length=1, max_length=160)
    notes: str = Field(default='', max_length=1000)


class StockAmount(InventoryInput):
    stock_id: UUID
    quantity: Decimal = Field(gt=0, max_digits=12, decimal_places=3)


def unique_stock(items):
    if len({item.stock_id for item in items}) != len(items):
        raise ValueError('Choose each consumable once.')


class SaveMaterialList(InventoryInput):
    request_id: UUID
    name: str = Field(min_length=1, max_length=160)
    revision: int = Field(default=0, strict=True, ge=0)
    items: list[StockAmount] = Field(min_length=1, max_length=30)

    @model_validator(mode='after')
    def check_items(self):
        unique_stock(self.items)
        return self


class MaterialVersion(InventoryInput):
    id: UUID
    revision: int = Field(strict=True, ge=1)


class RegistrationInventory(InventoryInput):
    items: list[StockAmount] = Field(default_factory=list, max_length=30)
    equipment_ids: list[UUID] = Field(default_factory=list, max_length=20)
    material_list: MaterialVersion | None = None

    @model_validator(mode='after')
    def check_effects(self):
        unique_stock(self.items)
        if len(set(self.equipment_ids)) != len(self.equipment_ids):
            raise ValueError('Choose each equipment unit once.')
        if not self.items and not self.equipment_ids:
            raise ValueError('Choose at least one inventory effect.')
        if self.material_list is not None and not self.items:
            raise ValueError('A materials list must include at least one confirmed deduction.')
        return self


class ConfirmInventory(InventoryInput):
    request_id: UUID
    reason: str = Field(min_length=1, max_length=500)
    confirmed: StrictBool

    @model_validator(mode='after')
    def check_confirmation(self):
        if not self.confirmed:
            raise ValueError('Confirm the inventory change.')
        return self


class AdjustStock(ConfirmInventory, StockAmount):
    direction: Literal['add', 'remove']


class ReleaseEquipment(ConfirmInventory):
    allocation_id: UUID


class RegistrationInventoryPreview(InventoryInput):
    request_id: UUID
    inventory: RegistrationInventory
