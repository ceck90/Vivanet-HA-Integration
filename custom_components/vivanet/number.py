"""Tone controls and FM frequency."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.number import (
    NumberEntity,
    NumberEntityDescription,
    NumberMode,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import VivaNetConfigEntry
from . import protocol as p
from .entity import VivaNetEntity

PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class VivaNetNumberDescription(NumberEntityDescription):
    value_fn: Callable[[p.DeviceStatus], float]
    write_fn: Callable[[float], dict[str, Any]]


NUMBERS = (
    VivaNetNumberDescription(
        key="tone_high",
        translation_key="tone_high",
        native_min_value=-10,
        native_max_value=10,
        native_step=1,
        native_unit_of_measurement="dB",
        entity_category=EntityCategory.CONFIG,
        mode=NumberMode.SLIDER,
        value_fn=lambda s: s.high_tone - 10,
        write_fn=lambda v: {"high_tone": int(v) + 10},
    ),
    VivaNetNumberDescription(
        key="tone_mid",
        translation_key="tone_mid",
        native_min_value=-10,
        native_max_value=10,
        native_step=1,
        native_unit_of_measurement="dB",
        entity_category=EntityCategory.CONFIG,
        mode=NumberMode.SLIDER,
        value_fn=lambda s: s.mid_tone - 10,
        write_fn=lambda v: {"mid_tone": int(v) + 10},
    ),
    VivaNetNumberDescription(
        key="tone_low",
        translation_key="tone_low",
        native_min_value=-10,
        native_max_value=10,
        native_step=1,
        native_unit_of_measurement="dB",
        entity_category=EntityCategory.CONFIG,
        mode=NumberMode.SLIDER,
        value_fn=lambda s: s.low_tone - 10,
        write_fn=lambda v: {"low_tone": int(v) + 10},
    ),
    VivaNetNumberDescription(
        key="fm_frequency",
        translation_key="fm_frequency",
        native_min_value=87.5,
        native_max_value=108.0,
        native_step=0.1,
        native_unit_of_measurement="MHz",
        mode=NumberMode.BOX,
        value_fn=lambda s: s.fm_mhz,
        write_fn=lambda v: {"fm_raw": p.fm_mhz_to_raw(v)},
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: VivaNetConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data.coordinator
    async_add_entities(
        VivaNetNumber(coordinator, dev, desc) for dev in coordinator.devices for desc in NUMBERS
    )


class VivaNetNumber(VivaNetEntity, NumberEntity):
    entity_description: VivaNetNumberDescription

    def __init__(self, coordinator, device, description: VivaNetNumberDescription) -> None:
        super().__init__(coordinator, device, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> float | None:
        status = self.data.status
        return None if status is None else self.entity_description.value_fn(status)

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_write(self._address, **self.entity_description.write_fn(value))
