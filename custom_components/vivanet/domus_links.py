"""Send the state of other entities to the Domus values the device cannot measure itself.

The Domus command lets the master write room temperature, humidity, dew point and two
spare temperatures. Each of them can be linked to an entity in the options of the device:
its value is sent when the entity changes, every few minutes, and when the device comes
back online.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import timedelta
from typing import Any

from homeassistant.const import (
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    UnitOfTemperature,
)
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_interval
from homeassistant.util.unit_conversion import TemperatureConverter

from .const import (
    CONF_ADDRESS,
    CONF_DOMUS,
    CONF_LINKS,
    DOMUS_LINK_FIELDS,
    DOMUS_LINK_SWITCH_FIELDS,
    DOMUS_PUSH_MINUTES,
)
from .coordinator import VivaNetCoordinator

_LOGGER = logging.getLogger(__name__)


def read_link_value(hass: HomeAssistant, entity_id: str, field: str) -> float | bool | None:
    """Value of the source entity (°C for temperatures, True/False for On/Off fields),
    or None if the state cannot be used."""
    state = hass.states.get(entity_id)
    if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN, ""):
        return None
    if field in DOMUS_LINK_SWITCH_FIELDS:
        return {STATE_ON: True, STATE_OFF: False}.get(state.state)
    try:
        value = float(state.state)
    except ValueError:
        return None
    if field == "humidity":
        return value if 0 <= value <= 100 else None
    unit = state.attributes.get("unit_of_measurement")
    if unit is None or unit == UnitOfTemperature.CELSIUS:
        return value
    if unit in TemperatureConverter.VALID_UNITS:
        return TemperatureConverter.convert(value, unit, UnitOfTemperature.CELSIUS)
    _LOGGER.debug("%s has unit %s, not a temperature: ignored", entity_id, unit)
    return None


@callback
def async_setup_domus_links(
    hass: HomeAssistant, coordinator: VivaNetCoordinator
) -> Callable[[], None]:
    """Start sending linked values; returns the function that stops it."""
    links: dict[int, dict[str, str]] = {}
    for dev in coordinator.devices:
        if dev.get(CONF_DOMUS) and (mapping := dev.get(CONF_LINKS)):
            links[dev[CONF_ADDRESS]] = {
                f: e for f, e in mapping.items() if f in DOMUS_LINK_FIELDS and e
            }
    links = {a: m for a, m in links.items() if m}
    if not links:
        return lambda: None

    last: dict[tuple[int, str], tuple[float | bool, float]] = {}
    resend_after = DOMUS_PUSH_MINUTES * 60

    async def push(address: int, only: str | None = None, *, force: bool = False) -> None:
        values: dict[str, Any] = {}
        for field, entity_id in links[address].items():
            if only is not None and field != only:
                continue
            value = read_link_value(hass, entity_id, field)
            if value is None:
                continue
            previous = last.get((address, field))
            if (
                not force
                and previous is not None
                and previous[0] == value
                and time.monotonic() - previous[1] < resend_after
            ):
                continue
            values[field] = value
        if not values:
            return
        try:
            await coordinator.async_set_domus(address, **values)
        except (HomeAssistantError, ValueError) as err:
            _LOGGER.debug("Domus %s: cannot send %s: %s", address, values, err)
            return
        now = time.monotonic()
        for field, value in values.items():
            last[(address, field)] = (value, now)

    async def push_all(force: bool = True) -> None:
        for address in links:
            await push(address, force=force)

    watched: dict[str, list[tuple[int, str]]] = {}
    for address, mapping in links.items():
        for field, entity_id in mapping.items():
            watched.setdefault(entity_id, []).append((address, field))

    @callback
    def _changed(event: Event[EventStateChangedData]) -> None:
        for address, field in watched.get(event.data["entity_id"], []):
            hass.async_create_task(push(address, field))

    # a device that comes back online may have lost the values: send them again
    was_available: dict[int, bool] = dict.fromkeys(links, False)

    @callback
    def _coordinator_update() -> None:
        for address in links:
            data = (coordinator.data or {}).get(address)
            now_available = bool(data and data.available)
            if now_available and not was_available[address]:
                hass.async_create_task(push(address, force=True))
            was_available[address] = now_available

    unsubs = [
        async_track_state_change_event(hass, list(watched), _changed),
        async_track_time_interval(
            hass,
            lambda _now: hass.async_create_task(push_all()),
            timedelta(minutes=DOMUS_PUSH_MINUTES),
        ),
        coordinator.async_add_listener(_coordinator_update),
    ]
    hass.async_create_task(push_all())

    @callback
    def _stop() -> None:
        for unsub in unsubs:
            unsub()

    return _stop
