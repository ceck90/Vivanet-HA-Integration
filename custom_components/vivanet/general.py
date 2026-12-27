"""Base of the general controls: one broadcast for every device of a bus.

Devices do not report a common state, so it is summed up from the single ones: power is on if
any device is on, the volume is the average, mute and source count only if all agree.
"""

from __future__ import annotations

from typing import Any

from homeassistant.exceptions import ServiceValidationError

from . import protocol as p
from .const import CONF_CA20, CONF_MODEL, MODEL_FREE_MK4
from .coordinator import VivaNetCoordinator
from .entity import VivaNetBusEntity


def device_sources(device: dict[str, Any]) -> tuple[dict[int, str], frozenset[int]]:
    """The sources a device offers, and those its model does not have."""
    ca20 = bool(device.get(CONF_CA20))
    hidden = (
        p.FREE_MK4_HIDDEN_SOURCES
        if device.get(CONF_MODEL) == MODEL_FREE_MK4
        else frozenset()
    )
    sources = {
        sid: name
        for sid, name in p.SOURCES.items()
        if sid not in hidden and (ca20 or sid not in p.CA20_SOURCES)
    }
    return sources, hidden


class VivaNetGeneralEntity(VivaNetBusEntity):
    """A control of all the devices, on the device of the bus."""

    _attr_entity_category = None

    def __init__(self, coordinator: VivaNetCoordinator, key: str) -> None:
        super().__init__(coordinator, key)
        # only the sources every device has
        common = dict(p.SOURCES)
        for device in coordinator.devices:
            sources, _ = device_sources(device)
            common = {sid: name for sid, name in common.items() if sid in sources}
        self._sources = common
        self._by_name = {name: sid for sid, name in common.items()}

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.link_up

    def _statuses(self) -> list[p.DeviceStatus]:
        return [
            d.status for d in (self.coordinator.data or {}).values() if d.available and d.status
        ]

    @property
    def _any_on(self) -> bool | None:
        statuses = self._statuses()
        return any(s.power for s in statuses) if statuses else None

    @property
    def _volume(self) -> int | None:
        statuses = self._statuses()
        if not statuses:
            return None
        return round(sum(s.volume for s in statuses) / len(statuses))

    @property
    def _muted(self) -> bool | None:
        statuses = self._statuses()
        return all(s.muted for s in statuses) if statuses else None

    @property
    def _source_name(self) -> str | None:
        ids = {s.source for s in self._statuses()}
        return self._sources.get(ids.pop()) if len(ids) == 1 else None

    async def _async_power(self, on: bool) -> None:
        await self.coordinator.async_broadcast_write(power=on)

    async def _async_volume(self, volume: int) -> None:
        raw = p.volume_byte(volume, bool(self._muted))
        await self.coordinator.async_broadcast_write(volume_with_mute=raw)

    async def _async_mute(self, mute: bool) -> None:
        # mute shares its byte with the volume: every device gets the same level
        raw = p.volume_byte(self._volume or 0, mute)
        await self.coordinator.async_broadcast_write(volume_with_mute=raw)

    async def _async_source(self, source: str) -> None:
        source_id = self._by_name.get(source)
        if source_id is None:
            raise ServiceValidationError(f"Source {source!r} is not available on every device")
        await self.coordinator.async_broadcast_write(source=source_id)
