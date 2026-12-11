"""Polling coordinator: Home Assistant is the master of one VivaNET bus."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from . import protocol as p
from .bus import BusConnectionError, BusTimeout, VivaNetBus, VivaNetError
from .const import CONF_ADDRESS, CONF_DOMUS, DOMAIN, UNAVAILABLE_BACKOFF_CYCLES

_LOGGER = logging.getLogger(__name__)


@dataclass
class DeviceData:
    """Last known state of one device on the bus."""

    address: int
    available: bool = False
    failures: int = 0
    status: p.DeviceStatus | None = None
    station: str | None = None
    album: str | None = None
    track: str | None = None
    domus: p.DomusStatus | None = None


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

    # -- polling ---------------------------------------------------------------

    async def _async_update_data(self) -> dict[int, DeviceData]:
        self._cycle += 1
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
                raise UpdateFailed(f"bus link error: {err}") from err
            except VivaNetError as err:
                state.failures += 1
                if state.failures >= 2 and state.available:
                    _LOGGER.info("Device %s stopped answering: %s", state.address, err)
                if state.failures >= 2:
                    state.available = False
            else:
                if not state.available:
                    _LOGGER.debug("Device %s is online", state.address)
                state.available = True
                state.failures = 0
        return dict(self._state)

    async def _poll_device(self, dev: dict[str, Any], state: DeviceData) -> None:
        address = state.address
        state.status = status = await self.bus.query(address)

        state.station = state.album = state.track = None
        if status.power:
            if status.source in p.RADIO_SOURCES:
                state.station = await self._optional_string(address, p.STRING_TYPE_STATION)
            elif status.source in p.PLAYER_SOURCES:
                state.album = await self._optional_string(address, p.STRING_TYPE_ALBUM)
                state.track = await self._optional_string(address, p.STRING_TYPE_TRACK)

        if dev.get(CONF_DOMUS):
            try:
                state.domus = await self.bus.domus_query(address)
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

    async def async_write(self, address: int, **fields: Any) -> None:
        """Write device fields and publish the status returned by the device."""
        try:
            status = await self.bus.write(address, **fields)
        except VivaNetError as err:
            raise HomeAssistantError(f"VivaNET device {address}: {err}") from err
        state = self._state[address]
        state.status = status
        self._mark_online(state)
        self._publish()

    async def async_media(self, address: int, **controls: int) -> None:
        try:
            await self.bus.media(address, **controls)
        except VivaNetError as err:
            raise HomeAssistantError(f"VivaNET device {address}: {err}") from err
        await self.async_request_refresh()

    async def async_set_setpoint(self, address: int, celsius: float) -> None:
        try:
            domus = await self.bus.domus_set_setpoint(address, celsius)
        except VivaNetError as err:
            raise HomeAssistantError(f"VivaNET device {address}: {err}") from err
        state = self._state[address]
        state.domus = domus
        self._mark_online(state)
        self._publish()

    async def async_send_message(self, address: int, priority: int, text: str) -> None:
        try:
            await self.bus.send_message(address, priority, text)
        except VivaNetError as err:
            raise HomeAssistantError(f"VivaNET device {address}: {err}") from err

    def device_config(self, address: int) -> dict[str, Any]:
        return self._by_address[address]


__all__ = ["BusTimeout", "DeviceData", "VivaNetCoordinator"]
