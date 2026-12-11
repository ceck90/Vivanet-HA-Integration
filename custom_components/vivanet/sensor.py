"""Text sensors (radio / track names) and Domus environment sensors."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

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
from .const import BUS_STATUSES, CONF_DOMUS
from .coordinator import DeviceData, VivaNetCoordinator
from .entity import VivaNetBusEntity, VivaNetEntity, VivaNetNodeStatusEntity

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


@dataclass(frozen=True, kw_only=True)
class VivaNetBusSensorDescription(SensorEntityDescription):
    value_fn: Callable[[VivaNetCoordinator], float | str | datetime | None]


BUS_SENSORS = (
    VivaNetBusSensorDescription(
        key="status",
        translation_key="bus_status",
        device_class=SensorDeviceClass.ENUM,
        options=BUS_STATUSES,
        value_fn=lambda c: c.bus_status,
    ),
    VivaNetBusSensorDescription(
        key="devices_online",
        translation_key="devices_online",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda c: c.devices_online,
    ),
    VivaNetBusSensorDescription(
        key="devices_offline",
        translation_key="devices_offline",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda c: c.devices_offline,
    ),
    VivaNetBusSensorDescription(
        key="timeouts",
        translation_key="timeouts",
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda c: c.bus.stats.timeouts,
    ),
    VivaNetBusSensorDescription(
        key="retries",
        translation_key="retries",
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_registry_enabled_default=False,
        value_fn=lambda c: c.bus.stats.retries,
    ),
    VivaNetBusSensorDescription(
        key="link_errors",
        translation_key="link_errors",
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda c: c.bus.stats.link_errors,
    ),
    VivaNetBusSensorDescription(
        key="last_error",
        translation_key="last_error",
        value_fn=lambda c: c.link_error or c.bus.stats.last_error,
    ),
    VivaNetBusSensorDescription(
        key="last_exchange",
        translation_key="last_exchange",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda c: c.bus.stats.last_ok_at,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: VivaNetConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data.coordinator
    entities: list[SensorEntity] = [VivaNetBusSensor(coordinator, d) for d in BUS_SENSORS]
    for dev in coordinator.devices:
        descs = list(TEXT_SENSORS)
        if dev.get(CONF_DOMUS):
            descs += DOMUS_SENSORS
        entities += [VivaNetSensor(coordinator, dev, d) for d in descs]
        entities.append(VivaNetLastSeenSensor(coordinator, dev))
    async_add_entities(entities)


class VivaNetBusSensor(VivaNetBusEntity, SensorEntity):
    entity_description: VivaNetBusSensorDescription

    def __init__(self, coordinator: VivaNetCoordinator, description: VivaNetBusSensorDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> float | str | datetime | None:
        return self.entity_description.value_fn(self.coordinator)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.entity_description.key != "last_error":
            return None
        stats = self.coordinator.bus.stats
        return {"at": stats.last_error_at}


class VivaNetLastSeenSensor(VivaNetNodeStatusEntity, SensorEntity):
    """When the device last answered."""

    _attr_translation_key = "last_seen"
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, coordinator: VivaNetCoordinator, device: dict[str, Any]) -> None:
        super().__init__(coordinator, device, "last_seen")

    @property
    def native_value(self) -> datetime | None:
        return self.data.last_seen


class VivaNetSensor(VivaNetEntity, SensorEntity):
    entity_description: VivaNetSensorDescription

    def __init__(self, coordinator, device, description: VivaNetSensorDescription) -> None:
        super().__init__(coordinator, device, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> float | str | None:
        return self.entity_description.value_fn(self.data)
