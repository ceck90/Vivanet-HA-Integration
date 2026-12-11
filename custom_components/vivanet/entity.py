"""Base entity."""

from __future__ import annotations

from typing import Any

from homeassistant.const import EntityCategory
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_ADDRESS, CONF_MODEL, CONF_NAME, DOMAIN
from .coordinator import DeviceData, VivaNetCoordinator


class VivaNetEntity(CoordinatorEntity[VivaNetCoordinator]):
    """An entity belonging to one device of a VivaNET bus."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: VivaNetCoordinator, device: dict[str, Any], key: str) -> None:
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._address: int = device[CONF_ADDRESS]
        self._device = device
        self._attr_unique_id = f"{entry.entry_id}_{self._address}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{entry.entry_id}_{self._address}")},
            name=device.get(CONF_NAME) or f"VivaNET {self._address}",
            manufacturer="Vivaldi",
            model=device.get(CONF_MODEL),
            serial_number=None,
            via_device=(DOMAIN, entry.entry_id),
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
