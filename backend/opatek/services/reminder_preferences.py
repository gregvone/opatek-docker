"""Validated workspace and individual observation reminder settings."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Policy(BaseModel):
    model_config = ConfigDict(extra='forbid')
    agar: int | None = Field(default=None, strict=True, ge=1, le=3650)
    liquid: int | None = Field(default=None, strict=True, ge=1, le=3650)
    slant: int | None = Field(default=None, strict=True, ge=1, le=3650)
    spores: int | None = Field(default=None, strict=True, ge=1, le=3650)
    spawn: int | None = Field(default=None, strict=True, ge=1, le=3650)


class PolicyUpdate(Policy):
    revision: int = Field(strict=True, ge=0)


class Override(BaseModel):
    model_config = ConfigDict(extra='forbid')
    mode: Literal['inherit', 'off', 'custom'] = 'inherit'
    days: int | None = Field(default=None, strict=True, ge=1, le=3650)

    @model_validator(mode='after')
    def require_custom_days(self):
        if (self.mode == 'custom') != (self.days is not None):
            raise ValueError('Provide an interval only when using a custom schedule.')
        return self


class OverrideUpdate(Override):
    revision: int = Field(strict=True, ge=0)
