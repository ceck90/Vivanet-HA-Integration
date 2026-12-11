"""Text sensors (radio / track names) and Domus environment sensors."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import VivaNetConfigEntry
from .const import CONF_DOMUS
from .coordinator import DeviceData
from .entity import VivaNetEntity

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class VivaNetSensorDescription(SensorEntityDescription):
    value_fn: Callable[[DeviceData], float | str | None]


def _domus(fn: Callable) -> Callable[[DeviceData], float | str | None]:
    return lambda d: None if d.domus is None else fn(d.domus)


TEXT_SENSORS = (
    VivaNetSensorDescription(
        key="station", translation_key="station", value_fn=lambda d: d.station
    ),
    VivaNetSensorDescription(key="album", translation_key="album", value_fn=lambda d: d.album),
    VivaNetSensorDescription(key="track", translation_key="track", value_fn=lambda d: d.track),
)

_TEMP = {
    "device_class": SensorDeviceClass.TEMPERATURE,
    "native_unit_of_measurement": UnitOfTemperature.CELSIUS,
    "state_class": SensorStateClass.MEASUREMENT,
}

DOMUS_SENSORS = (
    VivaNetSensorDescription(
        key="room_temperature",
        translation_key="room_temperature",
        value_fn=_domus(lambda s: s.room_temp),
        **_TEMP,
    ),
    VivaNetSensorDescription(
        key="room_humidity",
        translation_key="room_humidity",
        device_class=SensorDeviceClass.HUMIDITY,
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=_domus(lambda s: s.humidity),
    ),
    VivaNetSensorDescription(
        key="dew_point",
        translation_key="dew_point",
        value_fn=_domus(lambda s: s.dew_point),
        **_TEMP,
    ),
    VivaNetSensorDescription(
        key="spare_temp_1",
        translation_key="spare_temp_1",
        entity_registry_enabled_default=False,
        value_fn=_domus(lambda s: s.temp1),
        **_TEMP,
    ),
    VivaNetSensorDescription(
        key="spare_temp_2",
        translation_key="spare_temp_2",
        entity_registry_enabled_default=False,
        value_fn=_domus(lambda s: s.temp2),
        **_TEMP,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: VivaNetConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data.coordinator
    entities = []
    for dev in coordinator.devices:
        descs = list(TEXT_SENSORS)
        if dev.get(CONF_DOMUS):
            descs += DOMUS_SENSORS
        entities += [VivaNetSensor(coordinator, dev, d) for d in descs]
    async_add_entities(entities)


class VivaNetSensor(VivaNetEntity, SensorEntity):
    entity_description: VivaNetSensorDescription

    def __init__(self, coordinator, device, description: VivaNetSensorDescription) -> None:
        super().__init__(coordinator, device, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> float | str | None:
        return self.entity_description.value_fn(self.data)
