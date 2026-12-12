"""Contact inputs of the device and the bus / device connection state."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import VivaNetConfigEntry
from .coordinator import DeviceData, VivaNetCoordinator
from .entity import VivaNetBusEntity, VivaNetEntity, VivaNetNodeStatusEntity

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class VivaNetBinaryDescription(BinarySensorEntityDescription):
    value_fn: Callable[[DeviceData], bool | None]


def _input(i: int) -> Callable[[DeviceData], bool | None]:
    return lambda d: None if d.status is None else d.status.inputs[i]


INPUTS = tuple(
    VivaNetBinaryDescription(
        key=f"input_{i + 1}",
        translation_key=f"input_{i + 1}",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_input(i),
    )
    for i in range(3)
)

async def async_setup_entry(
    hass: HomeAssistant, entry: VivaNetConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data.coordinator
    entities: list[BinarySensorEntity] = [VivaNetBusConnection(coordinator)]
    for dev in coordinator.devices:
        entities += [VivaNetBinarySensor(coordinator, dev, d) for d in INPUTS]
        entities.append(VivaNetNodeOnline(coordinator, dev))
    async_add_entities(entities)


class VivaNetBusConnection(VivaNetBusEntity, BinarySensorEntity):
    """Whether the serial port / TCP gateway of the bus is reachable."""

    _attr_translation_key = "bus_connection"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY

    def __init__(self, coordinator: VivaNetCoordinator) -> None:
        super().__init__(coordinator, "connection")

    @property
    def is_on(self) -> bool:
        return self.coordinator.link_up

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"status": self.coordinator.bus_status, "error": self.coordinator.link_error}


class VivaNetNodeOnline(VivaNetNodeStatusEntity, BinarySensorEntity):
    """Whether the device answers on the bus."""

    _attr_translation_key = "node_online"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY

    def __init__(self, coordinator: VivaNetCoordinator, device: dict[str, Any]) -> None:
        super().__init__(coordinator, device, "online")

    @property
    def is_on(self) -> bool:
        return self.data.available

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"failures": self.data.failures, "last_error": self.data.last_error}


class VivaNetBinarySensor(VivaNetEntity, BinarySensorEntity):
    entity_description: VivaNetBinaryDescription

    def __init__(self, coordinator, device, description: VivaNetBinaryDescription) -> None:
        super().__init__(coordinator, device, description.key)
        self.entity_description = description

    @property
    def is_on(self) -> bool | None:
        return self.entity_description.value_fn(self.data)
