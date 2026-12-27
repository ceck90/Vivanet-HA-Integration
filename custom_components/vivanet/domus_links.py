"""Send the state of other entities to the Domus values the device cannot measure itself.

The Domus command lets the master write room temperature, humidity, dew point and two
spare temperatures. Each of them can be linked to an entity in the options of the device:
its value is sent when the entity changes, every few minutes, and when the device comes
back online.

The set point can also be changed on the device, so its link works both ways: see
:func:`async_setup_setpoint_links`.
"""

from __future__ import annotations

import asyncio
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
    DOMUS_LINK_SETPOINT,
    DOMUS_LINK_SWITCH_FIELDS,
    DOMUS_LINK_VALUE_FIELDS,
    DOMUS_PUSH_SECONDS,
    SETPOINT_MAX,
    SETPOINT_MIN,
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
                f: e
                for f, e in mapping.items()
                if f in DOMUS_LINK_VALUE_FIELDS + DOMUS_LINK_SWITCH_FIELDS and e
            }
    links = {a: m for a, m in links.items() if m}
    if not links:
        return lambda: None

    last: dict[tuple[int, str], tuple[float | bool, float]] = {}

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
                and time.monotonic() - previous[1] < DOMUS_PUSH_SECONDS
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
            timedelta(seconds=DOMUS_PUSH_SECONDS),
        ),
        coordinator.async_add_listener(_coordinator_update),
    ]
    hass.async_create_task(push_all())

    @callback
    def _stop() -> None:
        for unsub in unsubs:
            unsub()

    return _stop


def read_setpoint(hass: HomeAssistant, entity_id: str) -> float | None:
    """Set point (°C) of a climate, number or input_number; None if it cannot be used."""
    state = hass.states.get(entity_id)
    if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN, ""):
        return None
    if entity_id.startswith("climate."):
        raw = state.attributes.get("temperature")
        unit = hass.config.units.temperature_unit
    else:
        raw = state.state
        unit = state.attributes.get("unit_of_measurement") or UnitOfTemperature.CELSIUS
    if raw is None or unit not in TemperatureConverter.VALID_UNITS:
        return None
    try:
        value = TemperatureConverter.convert(float(raw), unit, UnitOfTemperature.CELSIUS)
    except ValueError:
        return None
    return value if SETPOINT_MIN <= value <= SETPOINT_MAX else None


async def write_setpoint(hass: HomeAssistant, entity_id: str, celsius: float) -> None:
    """Set the linked entity, in its own unit."""
    domain = entity_id.split(".", 1)[0]
    if domain == "climate":
        service, key, unit = "set_temperature", "temperature", hass.config.units.temperature_unit
    else:
        state = hass.states.get(entity_id)
        unit = (state and state.attributes.get("unit_of_measurement")) or UnitOfTemperature.CELSIUS
        service, key = "set_value", "value"
    value = round(TemperatureConverter.convert(celsius, UnitOfTemperature.CELSIUS, unit), 2)
    await hass.services.async_call(
        domain, service, {"entity_id": entity_id, key: value}, blocking=True
    )


def _differs(a: float, b: float | None) -> bool:
    return b is None or abs(a - b) >= 0.05


@callback
def async_setup_setpoint_links(
    hass: HomeAssistant, coordinator: VivaNetCoordinator
) -> Callable[[], None]:
    """Keep the Domus set point and the linked entity in step; returns the stop function.

    Whichever side changes is copied to the other. When both differ and there is no way to
    tell which changed (start, device back online) the linked entity wins.
    """
    links: dict[int, str] = {
        dev[CONF_ADDRESS]: entity_id
        for dev in coordinator.devices
        if dev.get(CONF_DOMUS)
        and (entity_id := dev.get(CONF_LINKS, {}).get(DOMUS_LINK_SETPOINT))
    }
    if not links:
        return lambda: None

    # last value seen on each side: (entity, device)
    seen: dict[int, tuple[float | None, float | None]] = {}
    locks = {address: asyncio.Lock() for address in links}

    async def sync(address: int) -> None:
        async with locks[address]:
            data = (coordinator.data or {}).get(address)
            if data is None or not data.available or data.domus is None:
                seen.pop(address, None)  # back online: the linked entity wins again
                return
            entity_id = links[address]
            linked = read_setpoint(hass, entity_id)
            if linked is None:
                return
            device = data.domus.setpoint
            last_linked, last_device = seen.get(address, (None, None))
            if not _differs(linked, device):
                seen[address] = (linked, device)
                return
            device_set = SETPOINT_MIN <= device <= SETPOINT_MAX
            if _differs(linked, last_linked) or not device_set:
                try:
                    await coordinator.async_set_domus(address, setpoint=linked)
                except (HomeAssistantError, ValueError) as err:
                    _LOGGER.debug("Domus %s: cannot send the set point: %s", address, err)
                    return  # retried at the next polling cycle
                seen[address] = (linked, linked)
            elif _differs(device, last_device):
                # remembered even if the entity refuses it: do not insist at every cycle
                seen[address] = (linked, device)
                try:
                    await write_setpoint(hass, entity_id, device)
                except Exception as err:  # noqa: BLE001 - any error of another integration
                    _LOGGER.warning("Cannot set %s to %s °C: %s", entity_id, device, err)

    @callback
    def _schedule(address: int) -> None:
        hass.async_create_task(sync(address))

    @callback
    def _changed(event: Event[EventStateChangedData]) -> None:
        for address, entity_id in links.items():
            if entity_id == event.data["entity_id"]:
                _schedule(address)

    @callback
    def _coordinator_update() -> None:
        for address in links:
            _schedule(address)

    unsubs = [
        async_track_state_change_event(hass, list(set(links.values())), _changed),
        coordinator.async_add_listener(_coordinator_update),
    ]
    _coordinator_update()

    @callback
    def _stop() -> None:
        for unsub in unsubs:
            unsub()

    return _stop
