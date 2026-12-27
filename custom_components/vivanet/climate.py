"""Room thermostat view of the Domus data (current temperature, humidity, set point)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import VivaNetConfigEntry
from .const import CONF_DOMUS, SETPOINT_MAX, SETPOINT_MIN
from .entity import VivaNetEntity

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant, entry: VivaNetConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data.coordinator
    async_add_entities(
        VivaNetClimate(coordinator, dev) for dev in coordinator.devices if dev.get(CONF_DOMUS)
    )


class VivaNetClimate(VivaNetEntity, ClimateEntity):
    """The bus only reports "heater on/off": the mode cannot be changed from here."""

    _room_controller = True

    _attr_translation_key = "room"
    _attr_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_supported_features = ClimateEntityFeature.TARGET_TEMPERATURE
    _attr_hvac_modes = [HVACMode.HEAT]
    _attr_hvac_mode = HVACMode.HEAT
    _attr_min_temp = SETPOINT_MIN
    _attr_max_temp = SETPOINT_MAX
    _attr_target_temperature_step = 0.5

    def __init__(self, coordinator, device) -> None:
        super().__init__(coordinator, device, "climate")

    @property
    def available(self) -> bool:
        return super().available and self.data.domus is not None

    @property
    def current_temperature(self) -> float | None:
        return None if self.data.domus is None else self.data.domus.room_temp

    @property
    def current_humidity(self) -> int | None:
        return None if self.data.domus is None else self.data.domus.humidity

    @property
    def target_temperature(self) -> float | None:
        return None if self.data.domus is None else self.data.domus.setpoint

    @property
    def hvac_action(self) -> HVACAction | None:
        if self.data.domus is None:
            return None
        return HVACAction.HEATING if self.data.domus.heating else HVACAction.IDLE

    async def async_set_temperature(self, **kwargs: Any) -> None:
        if (value := kwargs.get(ATTR_TEMPERATURE)) is not None:
            await self.coordinator.async_set_setpoint(self._address, float(value))

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Only HEAT exists; nothing to do."""
