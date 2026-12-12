"""Base entity."""

from __future__ import annotations

from typing import Any

from homeassistant.const import EntityCategory
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_ADDRESS, CONF_MODEL, CONF_NAME, DOMAIN
from .coordinator import DeviceData, VivaNetCoordinator


def node_device_info(entry_id: str, device: dict[str, Any]) -> DeviceInfo:
    """The device of a node, below the bus."""
    address = device[CONF_ADDRESS]
    return DeviceInfo(
        identifiers={(DOMAIN, f"{entry_id}_{address}")},
        name=device.get(CONF_NAME) or f"VivaNET {address}",
        manufacturer="Vivaldi",
        model=device.get(CONF_MODEL),
        via_device=(DOMAIN, entry_id),
    )


def room_controller_device_info(entry_id: str, device: dict[str, Any]) -> DeviceInfo:
    """The room controller (Domus) of a node: a separate device below the node."""
    address = device[CONF_ADDRESS]
    name = device.get(CONF_NAME) or f"VivaNET {address}"
    return DeviceInfo(
        identifiers={(DOMAIN, f"{entry_id}_{address}_room")},
        translation_key="room_controller",
        translation_placeholders={"name": name},
        manufacturer="Vivaldi",
        via_device=(DOMAIN, f"{entry_id}_{address}"),
    )


class VivaNetEntity(CoordinatorEntity[VivaNetCoordinator]):
    """An entity belonging to one device of a VivaNET bus."""

    _attr_has_entity_name = True
    # the room controller (Domus) entities live in their own sub-device of the node
    _room_controller = False

    def __init__(self, coordinator: VivaNetCoordinator, device: dict[str, Any], key: str) -> None:
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._address: int = device[CONF_ADDRESS]
        self._device = device
        self._attr_unique_id = f"{entry.entry_id}_{self._address}_{key}"
        self._attr_device_info = (
            room_controller_device_info(entry.entry_id, device)
            if self._room_controller
            else node_device_info(entry.entry_id, device)
        )

    @property
    def data(self) -> DeviceData:
        return self.coordinator.data[self._address]

    @property
    def available(self) -> bool:
        return super().available and self.data.available


class VivaNetNodeStatusEntity(VivaNetEntity):
    """Connection diagnostics of a device: they stay available while the device is offline."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def available(self) -> bool:
        return self.coordinator.last_update_success


class VivaNetBusEntity(CoordinatorEntity[VivaNetCoordinator]):
    """Diagnostics of the bus itself (the parent device of every VivaNET device)."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: VivaNetCoordinator, key: str) -> None:
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.entry_id}_bus_{key}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry.entry_id)})
