"""Push outdoor weather from a Home Assistant weather entity to the bus."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, timedelta

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN, UnitOfPressure, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import PressureConverter, TemperatureConverter

from . import protocol as p
from .bus import VivaNetBus, VivaNetError
from .const import WEATHER_PUSH_SECONDS

_LOGGER = logging.getLogger(__name__)

_CONDITION_ICON = {
    "sunny": p.WeatherIcon.CLEAR_DAY,
    "clear-night": p.WeatherIcon.CLEAR_NIGHT,
    "rainy": p.WeatherIcon.RAIN,
    "pouring": p.WeatherIcon.RAIN,
    "lightning-rainy": p.WeatherIcon.RAIN,
    "lightning": p.WeatherIcon.RAIN,
    "snowy": p.WeatherIcon.SNOW,
    "snowy-rainy": p.WeatherIcon.SLEET,
    "hail": p.WeatherIcon.SLEET,
    "windy": p.WeatherIcon.WIND,
    "windy-variant": p.WeatherIcon.WIND,
    "fog": p.WeatherIcon.FOG,
    "cloudy": p.WeatherIcon.CLOUDY,
}


def _icon(condition: str, is_day: bool) -> p.WeatherIcon:
    if condition == "partlycloudy":
        return p.WeatherIcon.PARTLY_CLOUDY_DAY if is_day else p.WeatherIcon.PARTLY_CLOUDY_NIGHT
    return _CONDITION_ICON.get(condition, p.WeatherIcon.NO_ICON)


def collect_values(hass: HomeAssistant, entity_id: str) -> dict[str, object]:
    """Read the weather entity and convert to °C / % / hPa."""
    state = hass.states.get(entity_id)
    if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
        return {}
    attrs = state.attributes
    values: dict[str, object] = {
        "icon": _icon(state.state, hass.states.is_state("sun.sun", "above_horizon") or hass.states.get("sun.sun") is None)
    }
    if (temp := attrs.get("temperature")) is not None:
        unit = attrs.get("temperature_unit") or hass.config.units.temperature_unit
        try:
            values["temperature"] = TemperatureConverter.convert(
                float(temp), unit, UnitOfTemperature.CELSIUS
            )
        except (ValueError, TypeError):
            pass
    if (hum := attrs.get("humidity")) is not None:
        try:
            values["humidity"] = round(float(hum))
        except (ValueError, TypeError):
            pass
    if (press := attrs.get("pressure")) is not None:
        unit = attrs.get("pressure_unit") or UnitOfPressure.HPA
        try:
            values["pressure"] = round(
                PressureConverter.convert(float(press), unit, UnitOfPressure.HPA)
            )
        except (ValueError, TypeError):
            pass
    return values


def async_setup_weather_push(
    hass: HomeAssistant, bus: VivaNetBus, entity_id: str
) -> Callable[[], None]:
    """Broadcast weather immediately and on a fixed interval; return the unsubscribe callback."""

    async def _push(_now: datetime | None = None) -> None:
        values = collect_values(hass, entity_id)
        try:
            await bus.broadcast_weather(dt_util.now().replace(tzinfo=None), **values)
        except VivaNetError as err:
            _LOGGER.debug("Weather broadcast failed: %s", err)

    hass.async_create_task(_push())
    return async_track_time_interval(hass, _push, timedelta(seconds=WEATHER_PUSH_SECONDS))
