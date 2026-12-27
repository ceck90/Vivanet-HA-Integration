"""VivaNET Bus (Vivaldi FREENET MK3 / FREESource MK3) integration.

One config entry = one RS485 bus (serial adapter or TCP gateway) with its own
protocol version and up to 31 devices.  Home Assistant is the bus master.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.util import dt as dt_util

from .bus import BusConnectionError, VivaNetBus
from .const import (
    CONF_CONNECTION,
    CONF_DEVICES,
    CONF_POLL_INTERVAL,
    CONF_DOMUS,
    CONF_PROTOCOL_VERSION,
    CONF_RETRIES,
    CONF_SERIAL_PORT,
    CONF_SERVER_ADDRESS,
    CONF_TIMEOUT_MS,
    CONF_WEATHER_ENTITY,
    CONNECTION_SERIAL,
    DEFAULT_POLL_INTERVAL,
    DEFAULT_RETRIES,
    DEFAULT_TIMEOUT_MS,
    DOMAIN,
)
from .coordinator import VivaNetCoordinator
from .domus_links import async_setup_domus_links, async_setup_setpoint_links
from .const import supports_v3_features
from .entity import node_device_info
from .issues import async_delete_name_issues, async_sync_name_issues
from .transport import SerialTransport, TcpTransport, Transport
from .weather import async_setup_weather_push

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [
    Platform.MEDIA_PLAYER,
    Platform.NUMBER,
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.CLIMATE,
    Platform.BUTTON,
    Platform.SWITCH,
    Platform.TEXT,
    Platform.SELECT,
]


@dataclass
class VivaNetRuntimeData:
    bus: VivaNetBus
    coordinator: VivaNetCoordinator


type VivaNetConfigEntry = ConfigEntry[VivaNetRuntimeData]


def build_transport(data: dict) -> Transport:
    if data[CONF_CONNECTION] == CONNECTION_SERIAL:
        return SerialTransport(data[CONF_SERIAL_PORT])
    return TcpTransport(data[CONF_HOST], data[CONF_PORT])


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Serve the bundled Lovelace card once, even with multiple buses."""
    await hass.http.async_register_static_paths(
        [
            StaticPathConfig(
                "/vivanet/vivanet-card.js",
                str(Path(__file__).parent / "www" / "vivanet-card.js"),
                False,
            )
        ]
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: VivaNetConfigEntry) -> bool:
    options = entry.options
    bus = VivaNetBus(
        build_transport(dict(entry.data)),
        version=entry.data[CONF_PROTOCOL_VERSION],
        server_address=entry.data[CONF_SERVER_ADDRESS],
        timeout=options.get(CONF_TIMEOUT_MS, DEFAULT_TIMEOUT_MS) / 1000,
        retries=options.get(CONF_RETRIES, DEFAULT_RETRIES),
        clock=lambda: dt_util.now().replace(tzinfo=None),
    )
    try:
        await bus.connect()
    except BusConnectionError as err:
        # An offline bus must not block the setup: the coordinator keeps retrying and the
        # bus status entities report the problem until the link comes up.
        _LOGGER.warning("Bus %s is not reachable yet: %s", entry.title, err)

    v3 = supports_v3_features(entry.data[CONF_PROTOCOL_VERSION])
    devices = [
        d if v3 or not d.get(CONF_DOMUS) else {**d, CONF_DOMUS: False}
        for d in options.get(CONF_DEVICES, [])
    ]
    coordinator = VivaNetCoordinator(
        hass, entry, bus, devices, options.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL)
    )
    try:
        await coordinator.async_config_entry_first_refresh()
    except Exception:
        await bus.close()
        raise
    entry.runtime_data = VivaNetRuntimeData(bus=bus, coordinator=coordinator)

    # a registry entry for the bus itself, so devices can hang below it
    dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, entry.entry_id)},
        name=entry.title,
        manufacturer="Vivaldi",
        model="VivaNET bus",
    )

    for device in devices:
        dr.async_get(hass).async_get_or_create(
            config_entry_id=entry.entry_id, **node_device_info(entry.entry_id, device)
        )

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    async_sync_name_issues(hass, entry.entry_id, entry.title, devices)

    entry.async_on_unload(async_setup_domus_links(hass, coordinator))
    entry.async_on_unload(async_setup_setpoint_links(hass, coordinator))

    if v3 and (weather_entity := options.get(CONF_WEATHER_ENTITY)):
        entry.async_on_unload(async_setup_weather_push(hass, bus, weather_entity))

    entry.async_on_unload(entry.add_update_listener(_async_reload))
    coordinator.discovery_ready = True
    return True


async def _async_reload(hass: HomeAssistant, entry: VivaNetConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: VivaNetConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.bus.close()
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: VivaNetConfigEntry) -> None:
    async_delete_name_issues(hass, entry.entry_id)
