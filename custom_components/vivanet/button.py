"""Radio / player control buttons."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import VivaNetConfigEntry
from . import protocol as p
from .entity import VivaNetEntity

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
    VivaNetButtonDescription(
        key="album_prev", translation_key="album_prev", controls={"album": p.PREVIOUS}
    ),
    VivaNetButtonDescription(
        key="album_next", translation_key="album_next", controls={"album": p.NEXT}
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
    async_add_entities(
        VivaNetButton(coordinator, dev, desc) for dev in coordinator.devices for desc in BUTTONS
    )


class VivaNetButton(VivaNetEntity, ButtonEntity):
    entity_description: VivaNetButtonDescription

    def __init__(self, coordinator, device, description: VivaNetButtonDescription) -> None:
        super().__init__(coordinator, device, description.key)
        self.entity_description = description

    async def async_press(self) -> None:
        await self.coordinator.async_media(self._address, **self.entity_description.controls)
