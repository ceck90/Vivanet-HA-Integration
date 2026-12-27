"""Tone controls and FM frequency."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.number import (
    NumberDeviceClass,
    NumberEntity,
    NumberEntityDescription,
    NumberMode,
)
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import VivaNetConfigEntry
from . import protocol as p
from .const import CONF_DOMUS
from .entity import VivaNetEntity
from .general import VivaNetGeneralEntity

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


@dataclass(frozen=True, kw_only=True)
class VivaNetDomusNumberDescription(NumberEntityDescription):
    #: field of :class:`protocol.DomusStatus` that is read back and written to the device
    field: str


_TEMP = {
    "device_class": NumberDeviceClass.TEMPERATURE,
    "native_unit_of_measurement": UnitOfTemperature.CELSIUS,
    "native_step": 0.1,
    "mode": NumberMode.BOX,
}

#: The Domus does not measure these values itself: Home Assistant provides them (write
#: flags of the Domus command), so they are inputs. Until something writes them the
#: device reports 0. Link them to other entities in the options of the device.
DOMUS_NUMBERS = (
    VivaNetDomusNumberDescription(
        key="room_temperature",
        translation_key="room_temperature",
        field="room_temp",
        native_min_value=-50,
        native_max_value=100,
        **_TEMP,
    ),
    VivaNetDomusNumberDescription(
        key="room_humidity",
        translation_key="room_humidity",
        field="humidity",
        device_class=NumberDeviceClass.HUMIDITY,
        native_unit_of_measurement=PERCENTAGE,
        native_min_value=0,
        native_max_value=100,
        native_step=1,
        mode=NumberMode.BOX,
    ),
    VivaNetDomusNumberDescription(
        key="dew_point",
        translation_key="dew_point",
        field="dew_point",
        native_min_value=-50,
        native_max_value=100,
        **_TEMP,
    ),
    VivaNetDomusNumberDescription(
        key="spare_temp_1",
        translation_key="spare_temp_1",
        field="temp1",
        entity_registry_enabled_default=False,
        native_min_value=-100,
        native_max_value=300,
        **_TEMP,
    ),
    VivaNetDomusNumberDescription(
        key="spare_temp_2",
        translation_key="spare_temp_2",
        field="temp2",
        entity_registry_enabled_default=False,
        native_min_value=-100,
        native_max_value=300,
        **_TEMP,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: VivaNetConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data.coordinator
    entities: list[NumberEntity] = []
    for dev in coordinator.devices:
        entities += [VivaNetNumber(coordinator, dev, desc) for desc in NUMBERS]
        if dev.get(CONF_DOMUS):
            entities += [VivaNetDomusNumber(coordinator, dev, d) for d in DOMUS_NUMBERS]
    if coordinator.devices:
        entities.append(VivaNetAllVolume(coordinator))
    async_add_entities(entities)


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


class VivaNetDomusNumber(VivaNetEntity, NumberEntity):
    """A Domus value written to the device (and read back from it)."""

    _room_controller = True

    entity_description: VivaNetDomusNumberDescription

    def __init__(self, coordinator, device, description: VivaNetDomusNumberDescription) -> None:
        super().__init__(coordinator, device, description.key)
        self.entity_description = description

    @property
    def available(self) -> bool:
        return super().available and self.data.domus is not None

    @property
    def native_value(self) -> float | None:
        domus = self.data.domus
        return None if domus is None else getattr(domus, self.entity_description.field)

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_set_domus(
            self._address, **{self.entity_description.field: value}
        )


class VivaNetAllVolume(VivaNetGeneralEntity, NumberEntity):
    """The same volume for every device; shows the average."""

    _attr_translation_key = "all_volume"
    _attr_native_min_value = 0
    _attr_native_max_value = 50
    _attr_native_step = 1
    _attr_mode = NumberMode.SLIDER

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "all_volume")

    @property
    def native_value(self) -> int | None:
        return self._volume

    async def async_set_native_value(self, value: float) -> None:
        await self._async_volume(int(value))
