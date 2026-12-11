"""End-to-end tests against a real Home Assistant core and simulated slaves."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from fake_device import FakeBus, FakeSlave
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.vivanet.const import (
    CONF_ADDRESS,
    CONF_CA20,
    CONF_CONNECTION,
    CONF_DEVICES,
    CONF_DOMUS,
    CONF_MODEL,
    CONF_NAME,
    CONF_POLL_INTERVAL,
    CONF_PROTOCOL_VERSION,
    CONF_RETRIES,
    CONF_SERVER_ADDRESS,
    CONF_TIMEOUT_MS,
    DOMAIN,
)

DATA = {
    CONF_CONNECTION: "tcp",
    "host": "192.0.2.10",
    "port": 8899,
    CONF_PROTOCOL_VERSION: 3,
    CONF_SERVER_ADDRESS: 0,
}


def dev(address, name, domus=False):
    return {
        CONF_ADDRESS: address,
        CONF_NAME: name,
        CONF_MODEL: "FREENET MK3",
        CONF_DOMUS: domus,
        CONF_CA20: False,
    }


@pytest.fixture(autouse=True)
def _enable(enable_custom_integrations):
    yield


async def _setup(hass: HomeAssistant, devices, slaves):
    fake = FakeBus(3, slaves)
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=DATA,
        title="VivaNET",
        unique_id="192.0.2.10:8899",
        options={
            CONF_DEVICES: devices,
            CONF_POLL_INTERVAL: 5,
            CONF_TIMEOUT_MS: 100,
            CONF_RETRIES: 0,
        },
    )
    entry.add_to_hass(hass)
    patcher = patch("custom_components.vivanet.build_transport", return_value=fake)
    patcher.start()
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry, fake, patcher


async def test_setup_entities_and_controls(hass: HomeAssistant):
    s1, s2 = FakeSlave(1), FakeSlave(2)
    entry, fake, patcher = await _setup(
        hass, [dev(1, "Soggiorno", domus=True), dev(2, "Cucina"), dev(9, "Assente")], [s1, s2]
    )
    try:
        mp = hass.states.get("media_player.soggiorno")
        assert mp is not None and mp.state == "off"
        assert mp.attributes["fm_frequency"] == 100.0
        assert hass.states.get("media_player.cucina").state == "off"
        assert hass.states.get("media_player.assente").state == "unavailable"

        # domus data only for the device that has it
        assert hass.states.get("sensor.soggiorno_room_temperature").state == "-2.5"
        assert hass.states.get("sensor.soggiorno_room_humidity").state == "55"
        assert hass.states.get("climate.soggiorno_room_thermostat").attributes["temperature"] == 21.5
        assert hass.states.get("sensor.cucina_room_temperature") is None

        call = hass.services.async_call
        await call("media_player", "turn_on", {"entity_id": "media_player.soggiorno"}, blocking=True)
        assert s1.power and not s2.power
        assert hass.states.get("media_player.soggiorno").state == "on"
        assert hass.states.get("media_player.soggiorno").attributes["volume_level"] == 0.4

        await call(
            "media_player",
            "volume_set",
            {"entity_id": "media_player.soggiorno", "volume_level": 0.5},
            blocking=True,
        )
        assert s1.volume == 25
        await call(
            "media_player",
            "volume_mute",
            {"entity_id": "media_player.soggiorno", "is_volume_muted": True},
            blocking=True,
        )
        assert s1.muted and s1.volume == 25
        await call(
            "media_player",
            "select_source",
            {"entity_id": "media_player.soggiorno", "source": "Bluetooth"},
            blocking=True,
        )
        assert s1.source == 14

        await call(
            "number",
            "set_value",
            {"entity_id": "number.soggiorno_bass", "value": -4},
            blocking=True,
        )
        assert s1.low == 6
        await call(
            "number",
            "set_value",
            {"entity_id": "number.soggiorno_fm_frequency", "value": 99.7},
            blocking=True,
        )
        assert s1.fm_raw == 122
        await call(
            "climate",
            "set_temperature",
            {"entity_id": "climate.soggiorno_room_thermostat", "temperature": 19.5},
            blocking=True,
        )
        assert s1.setpoint == 19.5

        await call(
            "button", "press", {"entity_id": "button.soggiorno_next_station"}, blocking=True
        )
        await call(
            "vivanet",
            "send_message",
            {"entity_id": "media_player.soggiorno", "message": "Ciao", "priority": 2},
            blocking=True,
        )
        gp = [f for f in fake.sent if f.cmd == 0x06][-1]
        assert gp.payload[0] == 2 and gp.payload[3:] == b"Ciao"
    finally:
        assert await hass.config_entries.async_unload(entry.entry_id)
        patcher.stop()


async def test_bluetooth_source_shows_track_names(hass: HomeAssistant):
    s1 = FakeSlave(1)
    s1.power, s1.source = True, 14
    entry, _, patcher = await _setup(hass, [dev(1, "Soggiorno")], [s1])
    try:
        st = hass.states.get("media_player.soggiorno")
        assert st.state == "on" and st.attributes["source"] == "Bluetooth"
        assert st.attributes["media_title"] == "TRACK"
        assert st.attributes["media_album_name"] == "ALBUM"
    finally:
        assert await hass.config_entries.async_unload(entry.entry_id)
        patcher.stop()


async def test_two_buses_coexist(hass: HomeAssistant):
    """Same device address on two different buses must not collide."""
    entries = []
    patchers = []
    for host in ("192.0.2.10", "192.0.2.11"):
        fake = FakeBus(3, [FakeSlave(1)])
        entry = MockConfigEntry(
            domain=DOMAIN,
            data={**DATA, "host": host},
            title=f"Bus {host}",
            unique_id=f"{host}:8899",
            options={CONF_DEVICES: [dev(1, f"Zona {host[-2:]}")], CONF_TIMEOUT_MS: 100, CONF_RETRIES: 0},
        )
        entry.add_to_hass(hass)
        pat = patch("custom_components.vivanet.build_transport", return_value=fake)
        pat.start()
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        pat.stop()
        entries.append(entry)
    assert hass.states.get("media_player.zona_10") is not None
    assert hass.states.get("media_player.zona_11") is not None
    for e in entries:
        assert await hass.config_entries.async_unload(e.entry_id)


async def test_config_flow_tcp(hass: HomeAssistant):
    fake = FakeBus(3, [])
    with patch("custom_components.vivanet.config_flow.build_transport", return_value=fake):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
        assert result["type"] is FlowResultType.MENU
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"next_step_id": "tcp"}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"host": "192.0.2.50", "port": 8899}
        )
        assert result["step_id"] == "bus"
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {"name": "Piano terra", "protocol_version": "3", "server_address": 0},
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Piano terra"
    assert result["data"][CONF_PROTOCOL_VERSION] == 3
    assert result["data"]["host"] == "192.0.2.50"

    # the same gateway cannot be added twice
    with patch("custom_components.vivanet.config_flow.build_transport", return_value=fake):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"next_step_id": "tcp"}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"host": "192.0.2.50", "port": 8899}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {"name": "Duplicato", "protocol_version": "2", "server_address": 0},
        )
    assert result["type"] is FlowResultType.ABORT


async def test_options_flow_scan_add_remove(hass: HomeAssistant):
    entry, _, patcher = await _setup(hass, [dev(1, "Soggiorno")], [FakeSlave(1), FakeSlave(4), FakeSlave(7)])
    try:
        result = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": "scan"}
        )
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"first": 1, "last": 10}
        )
        assert result["step_id"] == "scan_done"
        assert result["description_placeholders"]["found"] == "1, 4, 7"
        result = await hass.config_entries.options.async_configure(result["flow_id"], {})
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert [d[CONF_ADDRESS] for d in entry.options[CONF_DEVICES]] == [1, 4, 7]
        assert entry.options[CONF_DEVICES][0][CONF_NAME] == "Soggiorno"  # untouched
        await hass.async_block_till_done()

        # rename + enable domus on 4
        result = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": "add_device"}
        )
        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            {"address": 4, "name": "Studio", "model": "FREESource MK3", "domus": True, "ca20_mode": False},
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()
        assert any(d[CONF_NAME] == "Studio" and d[CONF_DOMUS] for d in entry.options[CONF_DEVICES])

        result = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": "remove_device"}
        )
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"addresses": ["7"]}
        )
        await hass.async_block_till_done()
        assert [d[CONF_ADDRESS] for d in entry.options[CONF_DEVICES]] == [1, 4]
    finally:
        await hass.config_entries.async_unload(entry.entry_id)
        patcher.stop()
