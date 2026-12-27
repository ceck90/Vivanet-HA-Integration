"""Domus heating status and spare outputs: On/Off values written by Home Assistant."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import VivaNetConfigEntry
from .const import CONF_DOMUS
from .coordinator import DeviceData
from .entity import VivaNetEntity
from .general import VivaNetGeneralEntity

PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class VivaNetSwitchDescription(SwitchEntityDescription):
    #: key of the field in the Domus write command (``protocol.DOMUS_WRITABLE``)
    field: str
    #: index of the output in ``DomusStatus.outputs``; None for the heating status
    output: int | None = None


#: Like the other Domus values these are written by the master and read back from the
#: device; they stay off until something writes them. Link them to entities in the options.
DOMUS_SWITCHES = (
    VivaNetSwitchDescription(key="heating", translation_key="heating", field="heating"),
    *(
        VivaNetSwitchDescription(
            key=f"output_{i + 1}",
            translation_key=f"output_{i + 1}",
            field=f"out{i + 1}",
            output=i,
            entity_registry_enabled_default=False,
        )
        for i in range(4)
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: VivaNetConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data.coordinator
    async_add_entities(
        VivaNetDomusSwitch(coordinator, dev, d)
        for dev in coordinator.devices
        if dev.get(CONF_DOMUS)
        for d in DOMUS_SWITCHES
    )
    if coordinator.devices:
        async_add_entities([VivaNetAllMute(coordinator)])


class VivaNetDomusSwitch(VivaNetEntity, SwitchEntity):
    _room_controller = True
    entity_description: VivaNetSwitchDescription

    def __init__(self, coordinator, device, description: VivaNetSwitchDescription) -> None:
        super().__init__(coordinator, device, description.key)
        self.entity_description = description

    @property
    def available(self) -> bool:
        return super().available and self.data.domus is not None

    @property
    def is_on(self) -> bool | None:
        domus = self.data.domus
        if domus is None:
            return None
        index = self.entity_description.output
        return domus.heating if index is None else domus.outputs[index]

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.async_set_domus(
            self._address, **{self.entity_description.field: True}
        )

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_set_domus(
            self._address, **{self.entity_description.field: False}
        )


class VivaNetAllMute(VivaNetGeneralEntity, SwitchEntity):
    """Mute every device; on only if all of them are muted."""

    _attr_translation_key = "all_mute"

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "all_mute")

    @property
    def is_on(self) -> bool | None:
        return self._muted

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._async_mute(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._async_mute(False)
