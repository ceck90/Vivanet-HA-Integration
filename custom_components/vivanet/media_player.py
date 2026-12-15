"""One media player per VivaNET device."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.components.media_player import (
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
    MediaPlayerState,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_platform
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import VivaNetConfigEntry
from . import protocol as p
from .const import (
    ATTR_MESSAGE,
    ATTR_PRESET,
    ATTR_PRIORITY,
    CONF_ADDRESS,
    CONF_CA20,
    CONF_MODEL,
    DOMAIN,
    MODEL_FREE_MK4,
    SERVICE_RECALL_RADIO_PRESET,
    SERVICE_SEND_MESSAGE,
)
from .entity import VivaNetEntity

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant, entry: VivaNetConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data.coordinator
    async_add_entities(VivaNetMediaPlayer(coordinator, dev) for dev in coordinator.devices)

    platform = entity_platform.async_get_current_platform()
    platform.async_register_entity_service(
        SERVICE_RECALL_RADIO_PRESET,
        {vol.Required(ATTR_PRESET): vol.All(vol.Coerce(int), vol.Range(min=1, max=6))},
        "async_recall_radio_preset",
    )
    platform.async_register_entity_service(
        SERVICE_SEND_MESSAGE,
        {
            vol.Required(ATTR_MESSAGE): cv.string,
            vol.Optional(ATTR_PRIORITY, default=p.GP_PRIO_STANDBY): vol.All(
                vol.Coerce(int), vol.Range(min=0, max=255)
            ),
        },
        "async_send_message",
    )


class VivaNetMediaPlayer(VivaNetEntity, MediaPlayerEntity):
    _attr_name = None
    _attr_volume_step = 0.04  # 2 of 50 steps
    _attr_supported_features = (
        MediaPlayerEntityFeature.TURN_ON
        | MediaPlayerEntityFeature.TURN_OFF
        | MediaPlayerEntityFeature.VOLUME_SET
        | MediaPlayerEntityFeature.VOLUME_STEP
        | MediaPlayerEntityFeature.VOLUME_MUTE
        | MediaPlayerEntityFeature.SELECT_SOURCE
        | MediaPlayerEntityFeature.PLAY
        | MediaPlayerEntityFeature.PAUSE
        | MediaPlayerEntityFeature.NEXT_TRACK
        | MediaPlayerEntityFeature.PREVIOUS_TRACK
    )

    def __init__(self, coordinator, device) -> None:
        super().__init__(coordinator, device, "media_player")
        ca20 = bool(device.get(CONF_CA20))
        self._hidden_sources = (
            p.FREE_MK4_HIDDEN_SOURCES
            if device.get(CONF_MODEL) == MODEL_FREE_MK4
            else frozenset()
        )
        self._sources = {
            sid: name
            for sid, name in p.SOURCES.items()
            if sid not in self._hidden_sources and (ca20 or sid not in p.CA20_SOURCES)
        }
        self._by_name = {name: sid for sid, name in self._sources.items()}

    # -- state -------------------------------------------------------------------

    @property
    def state(self) -> MediaPlayerState | None:
        status = self.data.status
        if status is None:
            return None
        return MediaPlayerState.ON if status.power else MediaPlayerState.OFF

    @property
    def assumed_state(self) -> bool:
        # VivaNET reports power, but not whether a media source is playing or paused.
        status = self.data.status
        return (
            status is not None
            and status.power
            and status.source in p.PLAYER_SOURCES
            and status.source in self._sources
        )

    @property
    def volume_level(self) -> float | None:
        status = self.data.status
        return None if status is None else status.volume / 50

    @property
    def is_volume_muted(self) -> bool | None:
        status = self.data.status
        return None if status is None else status.muted

    @property
    def source_list(self) -> list[str]:
        return list(self._sources.values())

    @property
    def source(self) -> str | None:
        status = self.data.status
        if status is None or status.source in self._hidden_sources:
            return None
        return self._sources.get(status.source) or p.SOURCES.get(status.source)

    @property
    def media_title(self) -> str | None:
        return self.data.track

    @property
    def media_album_name(self) -> str | None:
        return self.data.album

    @property
    def media_channel(self) -> str | None:
        return self.data.station

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        status = self.data.status
        if status is None:
            return {}
        return {
            "bus_address": self._address,
            "fm_frequency": status.fm_mhz,
            "call_destination": status.call_dest,
        }

    # -- commands ----------------------------------------------------------------

    async def async_turn_on(self) -> None:
        await self.coordinator.async_write(self._address, power=True)

    async def async_turn_off(self) -> None:
        await self.coordinator.async_write(self._address, power=False)

    async def async_set_volume_level(self, volume: float) -> None:
        muted = bool(self.data.status and self.data.status.muted)
        raw = p.volume_byte(round(volume * 50), muted)
        await self.coordinator.async_write(self._address, volume_with_mute=raw)

    async def async_mute_volume(self, mute: bool) -> None:
        level = self.data.status.volume if self.data.status else 0
        await self.coordinator.async_write(
            self._address, volume_with_mute=p.volume_byte(level, mute)
        )

    async def async_select_source(self, source: str) -> None:
        source_id = self._by_name.get(source)
        if source_id is None:
            raise ServiceValidationError(
                f"Source {source!r} is not available on VivaNET device {self._address}"
            )
        await self.coordinator.async_write(self._address, source=source_id)

    async def async_media_play(self) -> None:
        await self.coordinator.async_media(self._address, play_pause=p.PLAY)

    async def async_media_pause(self) -> None:
        await self.coordinator.async_media(self._address, play_pause=p.PAUSE)

    async def async_media_next_track(self) -> None:
        await self._async_skip(track=p.NEXT, seek=p.SEEK_NEXT)

    async def async_media_previous_track(self) -> None:
        await self._async_skip(track=p.PREVIOUS, seek=p.SEEK_PREV)

    async def _async_skip(self, *, track: int, seek: int) -> None:
        status = self.data.status
        if status is not None and status.source in p.RADIO_SOURCES:
            await self.coordinator.async_media(self._address, seek=seek)
        else:
            await self.coordinator.async_media(self._address, track=track)

    async def async_recall_radio_preset(self, preset: int) -> None:
        status = self.data.status
        if status is None or not status.power or status.source not in p.RADIO_SOURCES:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="radio_source_required"
            )
        await self.coordinator.async_media(self._address, memory=preset)

    async def async_send_message(self, message: str, priority: int) -> None:
        """Entity service: show a text on the device display."""
        await self.coordinator.async_send_message(self._address, priority, message)
