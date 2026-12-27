"""Radio / player control buttons."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import VivaNetConfigEntry
from . import protocol as p
from .const import CONF_ADDRESS, DOMAIN
from .entity import VivaNetEntity
from .general import VivaNetGeneralEntity

PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class VivaNetButtonDescription(ButtonEntityDescription):
    controls: dict[str, Any] = field(default_factory=dict)


BUTTONS: tuple[VivaNetButtonDescription, ...] = (
    VivaNetButtonDescription(
        key="seek_prev", translation_key="seek_prev", controls={"seek": p.SEEK_PREV}
    ),
    VivaNetButtonDescription(
        key="seek_next", translation_key="seek_next", controls={"seek": p.SEEK_NEXT}
    ),
    *(
        VivaNetButtonDescription(
            key=f"preset_{n}",
            translation_key=f"preset_{n}",
            controls={"memory": n},
        )
        for n in range(1, 7)
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: VivaNetConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data.coordinator
    registry = er.async_get(hass)
    for dev in coordinator.devices:
        for key in ("album_prev", "album_next"):
            unique_id = f"{entry.entry_id}_{dev[CONF_ADDRESS]}_{key}"
            if entity_id := registry.async_get_entity_id(Platform.BUTTON, DOMAIN, unique_id):
                registry.async_remove(entity_id)
    async_add_entities(
        VivaNetButton(coordinator, dev, desc) for dev in coordinator.devices for desc in BUTTONS
    )
    if coordinator.devices:
        async_add_entities(
            [VivaNetAllPowerButton(coordinator, True), VivaNetAllPowerButton(coordinator, False)]
        )


class VivaNetButton(VivaNetEntity, ButtonEntity):
    entity_description: VivaNetButtonDescription

    def __init__(self, coordinator, device, description: VivaNetButtonDescription) -> None:
        super().__init__(coordinator, device, description.key)
        self.entity_description = description

    async def async_press(self) -> None:
        await self.coordinator.async_media(self._address, **self.entity_description.controls)


class VivaNetAllPowerButton(VivaNetGeneralEntity, ButtonEntity):
    """Turn every device on (or off), whatever its state is now."""

    def __init__(self, coordinator, on: bool) -> None:
        key = "all_on" if on else "all_off"
        super().__init__(coordinator, key)
        self._attr_translation_key = key
        self._on = on

    async def async_press(self) -> None:
        await self._async_power(self._on)
