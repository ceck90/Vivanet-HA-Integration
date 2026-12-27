"""Polling coordinator: Home Assistant is the master of one VivaNET bus."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from . import protocol as p
from .bus import BusConnectionError, BusTimeout, VivaNetBus, VivaNetError
from .const import (
    supports_v3_features,
    BUS_STATUS_DEGRADED,
    BUS_STATUS_NO_RESPONSE,
    BUS_STATUS_OFFLINE,
    BUS_STATUS_ONLINE,
    CONF_ADDRESS,
    CONF_AUTO_DISCOVERY,
    CONF_DEVICES,
    CONF_DOMUS,
    CONF_IGNORED,
    DISCOVERY_PROBES_EMPTY_BUS,
    DISCOVERY_PROBES_PER_CYCLE,
    DISCOVERY_TIMEOUT,
    DOMAIN,
    LINK_RETRY_MAX_SECONDS,
    MAX_ADDRESS,
    MAX_DEVICES_PER_BUS,
    UNAVAILABLE_BACKOFF_CYCLES,
    WRITE_SETTLE_SECONDS,
    new_device_entry,
)

_LOGGER = logging.getLogger(__name__)


def _metadata_key(status: p.DeviceStatus | None) -> tuple[int, int | None] | None:
    if status is None or not status.power:
        return None
    return status.source, status.fm_raw if status.source == 1 else None


def _status_with(status: p.DeviceStatus, written: dict[str, Any]) -> p.DeviceStatus:
    """``status`` as it will be once the WRITE fields are applied."""
    changes = dict(written)
    if (raw := changes.pop("volume_with_mute", None)) is not None:
        changes["volume"], changes["muted"] = raw & 0x7F, bool(raw & 0x80)
    return replace(status, **changes)


def _domus_with(domus: p.DomusStatus, written: dict[str, Any]) -> p.DomusStatus:
    """``domus`` as it will be once the Domus values are applied."""
    changes = dict(written)
    outputs = list(domus.outputs)
    for index in range(len(outputs)):
        if (value := changes.pop(f"out{index + 1}", None)) is not None:
            outputs[index] = bool(value)
    if (humidity := changes.get("humidity")) is not None:
        changes["humidity"] = round(humidity)
    return replace(domus, outputs=tuple(outputs), **changes)


@dataclass
class DeviceData:
    """Last known state of one device on the bus."""

    address: int
    available: bool = False
    failures: int = 0
    last_seen: datetime | None = None
    last_error: str | None = None
    status: p.DeviceStatus | None = None
    station: str | None = None
    album: str | None = None
    track: str | None = None
    domus: p.DomusStatus | None = None

    def apply_status(self, status: p.DeviceStatus) -> None:
        if _metadata_key(self.status) != _metadata_key(status):
            self.station = self.album = self.track = None
        self.status = status


class VivaNetCoordinator(DataUpdateCoordinator[dict[int, DeviceData]]):
    """Round-robin poller; also the single entry point for every write."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        bus: VivaNetBus,
        devices: list[dict[str, Any]],
        interval: float,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {entry.title}",
            update_interval=timedelta(seconds=interval),
        )
        self.bus = bus
        self.devices = devices
        self._by_address = {d[CONF_ADDRESS]: d for d in devices}
        self._state = {d[CONF_ADDRESS]: DeviceData(d[CONF_ADDRESS]) for d in devices}
        self._cycle = 0
        #: values just written, shown over the replies until the device has applied them:
        #: (address, is Domus) -> (deadline, fields)
        self._pending: dict[tuple[int, bool], tuple[float, dict[str, Any]]] = {}
        self._interval = interval
        #: last link error (serial port / TCP gateway); None while the link works
        self.link_error: str | None = None
        self._link_failures = 0
        self._next_link_try = 0.0
        self._last_status: str | None = None
        self._discovery_cursor = 1
        #: set once the entry reloads on option changes, so a discovery can take effect
        self.discovery_ready = False

    # -- bus status ------------------------------------------------------------

    @property
    def link_up(self) -> bool:
        return self.link_error is None and self.bus.link_up

    @property
    def devices_online(self) -> int:
        return sum(1 for d in self._state.values() if d.available)

    @property
    def devices_offline(self) -> int:
        return len(self._state) - self.devices_online

    @property
    def bus_status(self) -> str:
        """offline: link down; no_response: link up but nobody answers;
        degraded: some devices do not answer; online: everything fine."""
        if not self.link_up:
            return BUS_STATUS_OFFLINE
        if not self._state:
            return BUS_STATUS_ONLINE
        if self.devices_online == 0:
            return BUS_STATUS_NO_RESPONSE
        if self.devices_offline:
            return BUS_STATUS_DEGRADED
        return BUS_STATUS_ONLINE

    def _log_status_change(self) -> None:
        status = self.bus_status
        if status == self._last_status:
            return
        previous, self._last_status = self._last_status, status
        if status == BUS_STATUS_OFFLINE:
            _LOGGER.warning("Bus %s is offline: %s", self.config_entry.title, self.link_error)
        elif previous is not None:
            _LOGGER.info("Bus %s status: %s -> %s", self.config_entry.title, previous, status)

    def _link_failed(self, err: Exception) -> None:
        """The serial port / gateway is unreachable: every device is unavailable."""
        self.link_error = str(err)
        self._link_failures += 1
        delay = min(self._interval * 2 ** (self._link_failures - 1), LINK_RETRY_MAX_SECONDS)
        self._next_link_try = time.monotonic() + delay
        for state in self._state.values():
            state.available = False
            state.last_error = self.link_error

    def _link_ok(self) -> None:
        self.link_error = None
        self._link_failures = 0
        self._next_link_try = 0.0

    # -- polling ---------------------------------------------------------------

    async def _async_update_data(self) -> dict[int, DeviceData]:
        self._cycle += 1
        if time.monotonic() < self._next_link_try:
            # link down: do not hammer the port / gateway, retry with a growing delay
            return dict(self._state)
        for dev in self.devices:
            state = self._state[dev[CONF_ADDRESS]]
            if (
                not state.available
                and state.failures >= 2
                and self._cycle % UNAVAILABLE_BACKOFF_CYCLES
            ):
                continue
            try:
                await self._poll_device(dev, state)
            except BusConnectionError as err:
                self._link_failed(err)
                break
            except VivaNetError as err:
                self._link_ok()
                state.failures += 1
                state.last_error = str(err)
                if state.failures >= 2 and state.available:
                    _LOGGER.warning("Device %s stopped answering: %s", state.address, err)
                if state.failures >= 2:
                    state.available = False
            else:
                self._link_ok()
                if not state.available:
                    _LOGGER.info("Device %s is online", state.address)
                self._mark_online(state)
        else:
            try:
                if not self.devices and not self.bus.link_up:
                    # nothing to poll yet: still verify the link so the status is meaningful
                    await self.bus.connect()
                    self._link_ok()
                if self.link_error is None:
                    await self._discover()
            except BusConnectionError as err:
                self._link_failed(err)
        self._log_status_change()
        return dict(self._state)

    # -- automatic discovery -------------------------------------------------------

    async def _discover(self) -> None:
        """Probe a few addresses nobody is configured on with a QUERY.

        The addresses are visited in rotation, so a full lap of the bus takes a few minutes
        and costs little traffic. Devices that answer are added to the configuration with a
        default name; the integration reloads to create their entities.
        """
        options = self.config_entry.options
        if (
            not self.discovery_ready
            or not options.get(CONF_AUTO_DISCOVERY, True)
            or len(self.devices) >= MAX_DEVICES_PER_BUS
        ):
            return
        skip = (
            set(self._by_address)
            | {d[CONF_ADDRESS] for d in options.get(CONF_DEVICES, [])}
            | {int(a) for a in options.get(CONF_IGNORED, [])}
            | {self.bus.server_address}
        )
        budget = DISCOVERY_PROBES_PER_CYCLE if self.devices else DISCOVERY_PROBES_EMPTY_BUS
        found: list[int] = []
        for _ in range(MAX_ADDRESS):  # at most one lap per cycle
            if budget <= 0 or len(self.devices) + len(found) >= MAX_DEVICES_PER_BUS:
                break
            address = self._discovery_cursor
            self._discovery_cursor = address % MAX_ADDRESS + 1
            if address in skip:
                continue
            budget -= 1
            try:
                await self.bus.query(address, timeout=DISCOVERY_TIMEOUT, retries=0, probe=True)
            except BusConnectionError:
                raise
            except VivaNetError:
                continue
            found.append(address)
        if found:
            self._add_discovered(found)

    def _add_discovered(self, addresses: list[int]) -> None:
        entry = self.config_entry
        devices = list(entry.options.get(CONF_DEVICES, []))
        # the reload that creates the entities is asynchronous: never add a node twice
        known = {d[CONF_ADDRESS] for d in devices}
        addresses = [a for a in addresses if a not in known]
        if not addresses:
            return
        devices += [new_device_entry(a) for a in addresses]
        devices.sort(key=lambda d: d[CONF_ADDRESS])
        _LOGGER.info(
            "Bus %s: found %s on the bus; added as \"VivaNET <address>\" (rename them in the options)",
            entry.title,
            ", ".join(map(str, addresses)),
        )
        # the update listener reloads the entry, which creates the new devices
        self.hass.config_entries.async_update_entry(
            entry, options={**entry.options, CONF_DEVICES: devices}
        )

    async def _poll_device(self, dev: dict[str, Any], state: DeviceData) -> None:
        address = state.address
        status = self._settled(address, await self.bus.query(address))
        state.apply_status(status)

        is_radio = status.source in p.RADIO_SOURCES
        if status.power and (is_radio or status.source in p.PLAYER_SOURCES):
            album = await self._optional_string(address, p.STRING_TYPE_ALBUM)
            track = await self._optional_string(address, p.STRING_TYPE_TRACK)
            # A WRITE may have changed the source while the string requests were pending.
            if _metadata_key(state.status) == _metadata_key(status):
                state.album = album
                state.track = track
                state.station = track if is_radio else None

        if dev.get(CONF_DOMUS):
            try:
                state.domus = self._settled(address, await self.bus.domus_query(address))
            except BusConnectionError:
                raise
            except VivaNetError as err:
                _LOGGER.debug("Domus query on %s failed: %s", address, err)
                state.domus = None

    async def _optional_string(self, address: int, string_type: int) -> str | None:
        try:
            return await self.bus.get_string(address, string_type) or None
        except BusConnectionError:
            raise
        except VivaNetError as err:
            _LOGGER.debug("String %s on %s failed: %s", string_type, address, err)
            return None

    # -- writes ----------------------------------------------------------------

    def _publish(self) -> None:
        self.async_set_updated_data(dict(self._state))

    def _mark_online(self, state: DeviceData) -> None:
        state.available = True
        state.failures = 0
        state.last_error = None
        state.last_seen = dt_util.utcnow()

    async def async_write(self, address: int, **fields: Any) -> None:
        """Write device fields and publish the status returned by the device."""
        try:
            status = await self.bus.write(address, **fields)
        except VivaNetError as err:
            raise HomeAssistantError(f"VivaNET device {address}: {err}") from err
        state = self._state[address]
        self._expect(address, False, fields)
        state.apply_status(self._settled(address, status))
        self._publish_write(state)
        self._confirm_later([address], domus=False)

    async def async_broadcast_write(self, **fields: Any) -> None:
        """Write the same fields to every device of the bus. Nobody answers a broadcast:
        the values are shown at once and each device is then asked for its state."""
        try:
            await self.bus.broadcast_write(**fields)
        except VivaNetError as err:
            raise HomeAssistantError(f"VivaNET broadcast: {err}") from err
        addresses = [a for a, s in self._state.items() if s.available and s.status]
        for address in addresses:
            state = self._state[address]
            self._expect(address, False, fields)
            state.apply_status(_status_with(state.status, fields))
        self.async_update_listeners()
        self._confirm_later(addresses, domus=False)

    async def async_media(self, address: int, **controls: int) -> None:
        try:
            await self.bus.media(address, **controls)
        except VivaNetError as err:
            raise HomeAssistantError(f"VivaNET device {address}: {err}") from err
        await self.async_request_refresh()

    async def async_set_domus(self, address: int, **values: float | bool) -> None:
        """Send Domus values (temperature, humidity, heating, outputs...) to the device."""
        try:
            domus = await self.bus.domus_write(address, **values)
        except VivaNetError as err:
            raise HomeAssistantError(f"VivaNET device {address}: {err}") from err
        state = self._state[address]
        self._expect(address, True, values)
        state.domus = self._settled(address, domus)
        self._publish_write(state)
        self._confirm_later([address], domus=True)

    def _expect(self, address: int, domus: bool, written: dict[str, Any]) -> None:
        now = time.monotonic()
        deadline, fields = self._pending.get((address, domus), (0.0, {}))
        fields = {**(fields if now < deadline else {}), **written}
        self._pending[(address, domus)] = (now + WRITE_SETTLE_SECONDS, fields)

    def _settled(self, address: int, reply: Any) -> Any:
        """A status or Domus reply, with the values the device has not applied yet."""
        domus = isinstance(reply, p.DomusStatus)
        deadline, written = self._pending.get((address, domus), (0.0, {}))
        if time.monotonic() >= deadline:
            return reply
        return (_domus_with if domus else _status_with)(reply, written)

    def _confirm_later(self, addresses: list[int], *, domus: bool) -> None:
        """Ask the devices what they did, without waiting for the next polling cycle."""

        async def _confirm() -> None:
            await asyncio.sleep(WRITE_SETTLE_SECONDS)
            for address in addresses:
                state = self._state[address]
                try:
                    if domus:
                        state.domus = self._settled(address, await self.bus.domus_query(address))
                    else:
                        state.apply_status(self._settled(address, await self.bus.query(address)))
                except VivaNetError as err:
                    _LOGGER.debug("Cannot confirm the write on %s: %s", address, err)
                    continue
                # not async_set_updated_data: that would postpone the next polling cycle
                self.async_update_listeners()

        self.config_entry.async_create_background_task(
            self.hass, _confirm(), f"{DOMAIN} confirm write"
        )

    def _publish_write(self, state: DeviceData) -> None:
        self._link_ok()
        self._mark_online(state)
        self._log_status_change()
        self._publish()

    async def async_set_setpoint(self, address: int, celsius: float) -> None:
        await self.async_set_domus(address, setpoint=celsius)

    async def async_send_message(self, address: int, priority: int, text: str) -> None:
        if not supports_v3_features(self.bus.version):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="protocol_v3_required"
            )
        try:
            await self.bus.send_message(address, priority, text)
        except VivaNetError as err:
            raise HomeAssistantError(f"VivaNET device {address}: {err}") from err

    def device_config(self, address: int) -> dict[str, Any]:
        return self._by_address[address]


__all__ = ["BusTimeout", "DeviceData", "VivaNetCoordinator"]
