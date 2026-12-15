"""Validated settings for the independent Culture Library tabs."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


CultureTab = Literal['all', 'agar', 'liquid', 'spores', 'slant', 'spawn', 'liquid-jars', 'liquid-syringes']
CULTURE_TABS = ('all', 'agar', 'liquid', 'spores', 'slant', 'spawn', 'liquid-jars', 'liquid-syringes')


class CulturePreferences(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    view: Literal['table', 'cards'] = 'cards'
    sort: Literal['recent', 'code', 'name'] = 'recent'
    archive: Literal['current', 'archived', 'all'] = 'current'
    query: str = Field(default='', max_length=200)
    lifecycle: Literal['', 'registered', 'growing', 'testing', 'ready', 'stored', 'available',
                       'consumed', 'completed', 'discarded', 'saved'] = ''


class CulturePreferenceUpdate(CulturePreferences):
    revision: int = Field(strict=True, ge=0)
