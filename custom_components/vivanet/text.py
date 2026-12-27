"""A text box per device: what is written in it is shown on the device display (V3)."""

from __future__ import annotations

from homeassistant.components.text import TextEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import VivaNetConfigEntry
from . import protocol as p
from .const import supports_v3_features
from .entity import VivaNetEntity
from .general import VivaNetGeneralEntity

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant, entry: VivaNetConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data.coordinator
    # the general purpose string command exists only in protocol V3
    if supports_v3_features(coordinator.bus.version):
        async_add_entities(VivaNetMessageText(coordinator, dev) for dev in coordinator.devices)
        if coordinator.devices:
            async_add_entities([VivaNetAllMessageText(coordinator)])


class VivaNetMessageText(VivaNetEntity, TextEntity):
    """Writing here sends the text as a pop-up; the entity keeps the last text sent.

    The device never reports what it shows, so the value is only what Home Assistant sent last
    (empty after a restart). The ``vivanet.send_message`` service allows other priorities.
    """

    _attr_translation_key = "message"
    _attr_native_max = p.GP_STRING_MAX
    _attr_native_min = 0
    _attr_native_value = ""

    def __init__(self, coordinator, device) -> None:
        super().__init__(coordinator, device, "message")

    async def async_set_value(self, value: str) -> None:
        await self.coordinator.async_send_message(self._address, p.GP_PRIO_STANDBY, value)  # priority 1: pop-up in any state
        self._attr_native_value = value
        self.async_write_ha_state()


class VivaNetAllMessageText(VivaNetGeneralEntity, TextEntity):
    """Writing here shows the text as a pop-up on every display."""

    _attr_translation_key = "all_message"
    _attr_native_max = p.GP_STRING_MAX
    _attr_native_min = 0
    _attr_native_value = ""

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "all_message")

    async def async_set_value(self, value: str) -> None:
        await self.coordinator.async_send_message(
            p.BROADCAST_ADDRESS, p.GP_PRIO_STANDBY, value
        )
        self._attr_native_value = value
        self.async_write_ha_state()
