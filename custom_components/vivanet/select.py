"""The same source for every device of a bus."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import VivaNetConfigEntry
from .general import VivaNetGeneralEntity

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant, entry: VivaNetConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data.coordinator
    if coordinator.devices:
        async_add_entities([VivaNetAllSource(coordinator)])


class VivaNetAllSource(VivaNetGeneralEntity, SelectEntity):
    """Empty while the devices play different sources."""

    _attr_translation_key = "all_source"

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "all_source")
        self._attr_options = list(self._sources.values())

    @property
    def current_option(self) -> str | None:
        return self._source_name

    async def async_select_option(self, option: str) -> None:
        await self._async_source(option)
