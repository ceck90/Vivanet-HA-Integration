"""End-to-end tests against a real Home Assistant core and simulated slaves."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from unittest.mock import patch

import pytest
from fake_device import FakeBus, FakeSlave
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
    async_mock_service,
)

from custom_components.vivanet import protocol as p
from custom_components.vivanet.transport import TransportError as HaTransportError
from custom_components.vivanet.const import (
    CONF_ADDRESS,
    CONF_AUTO_DISCOVERY,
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
    CONF_WEATHER_ENTITY,
    DOMAIN,
    MODEL_FREE_MK4,
)

DATA = {
    CONF_CONNECTION: "tcp",
    "host": "192.168.2.10",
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
    }


@pytest.fixture(autouse=True)
def _enable(enable_custom_integrations):
    # the simulated devices apply a write at once
    with patch("custom_components.vivanet.coordinator.WRITE_SETTLE_SECONDS", 0):
        yield


async def _setup(hass: HomeAssistant, devices, slaves, offline=False, version=3, options=None):
    fake = FakeBus(version, slaves)
    fake.error_cls = HaTransportError
    fake.offline = offline
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={**DATA, CONF_PROTOCOL_VERSION: version},
        title="VivaNET",
        unique_id="192.0.2.10:8899",
        options={
            CONF_DEVICES: devices,
            CONF_POLL_INTERVAL: 5,
            CONF_TIMEOUT_MS: 100,
            CONF_RETRIES: 0,
            **(options or {}),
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

        # Domus values are inputs: 0 until Home Assistant writes them
        assert hass.states.get("number.soggiorno_room_controller_room_temperature").state == "0.0"
        assert hass.states.get("number.soggiorno_room_controller_room_humidity").state == "0"
        assert hass.states.get("climate.soggiorno_room_controller_room_thermostat").attributes["temperature"] == 21.5
        assert hass.states.get("number.cucina_room_controller_room_temperature") is None  # no Domus

        call = hass.services.async_call
        await call(
            "number",
            "set_value",
            {"entity_id": "number.soggiorno_room_controller_room_temperature", "value": 22.5},
            blocking=True,
        )
        await call(
            "number",
            "set_value",
            {"entity_id": "number.soggiorno_room_controller_room_humidity", "value": 55},
            blocking=True,
        )
        assert s1.domus_value(0) == 22.5 and s1.domus[2] == 55
        assert hass.states.get("number.soggiorno_room_controller_room_temperature").state == "22.5"
        assert hass.states.get("number.soggiorno_room_controller_room_humidity").state == "55"
        assert hass.states.get("climate.soggiorno_room_controller_room_thermostat").attributes["current_temperature"] == 22.5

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
            {"entity_id": "climate.soggiorno_room_controller_room_thermostat", "temperature": 19.5},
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
    entry, fake, patcher = await _setup(hass, [dev(1, "Soggiorno")], [s1])
    try:
        st = hass.states.get("media_player.soggiorno")
        assert st.state == "on" and st.attributes["source"] == "Bluetooth"
        assert st.attributes["media_title"] == "TRACK"
        assert st.attributes["media_album_name"] == "ALBUM"
        assert st.attributes["assumed_state"] is True
        for action in ("media_previous_track", "media_next_track"):
            await hass.services.async_call(
                "media_player", action, {"entity_id": st.entity_id}, blocking=True
            )
        controls = [frame.payload[2:4] for frame in fake.sent if frame.cmd == p.CMD_MEDIA_CONTROL]
        assert controls == [bytes([0, p.PREVIOUS]), bytes([0, p.NEXT])]
    finally:
        assert await hass.config_entries.async_unload(entry.entry_id)
        patcher.stop()


@pytest.mark.parametrize("source", sorted(p.RADIO_SOURCES))
async def test_radio_player_can_seek_stations_and_recall_presets(hass: HomeAssistant, source):
    slave = FakeSlave(1)
    slave.power, slave.source = True, source
    entry, fake, patcher = await _setup(hass, [dev(1, "Radio")], [slave])
    try:
        for action in ("media_previous_track", "media_next_track"):
            await hass.services.async_call(
                "media_player", action, {"entity_id": "media_player.radio"}, blocking=True
            )
        controls = [frame.payload[2:7] for frame in fake.sent if frame.cmd == p.CMD_MEDIA_CONTROL]
        assert controls == [bytes([0, 0, 0, 0, p.SEEK_PREV]), bytes([0, 0, 0, 0, p.SEEK_NEXT])]

        fake.sent.clear()
        for preset in range(1, 7):
            await hass.services.async_call(
                DOMAIN, "recall_radio_preset", {"entity_id": "media_player.radio", "preset": preset},
                blocking=True,
            )
        assert [f.payload[5] for f in fake.sent if f.cmd == p.CMD_MEDIA_CONTROL] == list(range(1, 7))

        await hass.services.async_call(
            "media_player", "select_source",
            {"entity_id": "media_player.radio", "source": "AUX 1"}, blocking=True,
        )
        fake.sent.clear()
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(
                DOMAIN, "recall_radio_preset", {"entity_id": "media_player.radio", "preset": 1},
                blocking=True,
            )
        assert not fake.sent
    finally:
        assert await hass.config_entries.async_unload(entry.entry_id)
        patcher.stop()


@pytest.mark.parametrize("source", sorted(p.RADIO_SOURCES))
async def test_radio_metadata_and_immediate_write_reply(hass: HomeAssistant, source):
    slave = FakeSlave(1)
    slave.power, slave.source = True, source
    slave.track, slave.album = "RADIO TEST", "PROGRAM"
    entry, fake, patcher = await _setup(hass, [dev(1, "Radio")], [slave])
    try:
        entity_id = "media_player.radio"
        attrs = hass.states.get(entity_id).attributes
        assert attrs["media_title"] == attrs["media_channel"] == "RADIO TEST"
        assert attrs["media_album_name"] == "PROGRAM"
        assert [
            f.payload[2] for f in fake.sent if f.cmd == p.CMD_STRING_REQUEST
        ] == [p.STRING_TYPE_ALBUM, p.STRING_TYPE_TRACK]

        fake.sent.clear()
        await hass.services.async_call(
            "media_player", "volume_set", {"entity_id": entity_id, "volume_level": 0.6}, blocking=True
        )
        attrs = hass.states.get(entity_id).attributes
        assert attrs["volume_level"] == 0.6
        assert attrs["media_channel"] == "RADIO TEST"

        await hass.services.async_call(
            "media_player", "select_source",
            {"entity_id": entity_id, "source": "Bluetooth"}, blocking=True,
        )
        attrs = hass.states.get(entity_id).attributes
        assert attrs["source"] == "Bluetooth"
        assert not {"media_title", "media_album_name", "media_channel"} & attrs.keys()
        # apart from the confirmation queries
        assert [f.cmd for f in fake.sent if f.cmd != p.CMD_QUERY] == [p.CMD_WRITE, p.CMD_WRITE]
    finally:
        assert await hass.config_entries.async_unload(entry.entry_id)
        patcher.stop()


async def test_free_mk4_sources_and_removed_album_buttons(hass: HomeAssistant):
    slave = FakeSlave(1)
    slave.power, slave.source = True, 11
    entry, fake, patcher = await _setup(
        hass,
        [{**dev(1, "Studio"), CONF_MODEL: MODEL_FREE_MK4}, dev(2, "Soggiorno")],
        [slave, FakeSlave(2)],
    )
    try:
        mk4 = hass.states.get("media_player.studio")
        mk3 = hass.states.get("media_player.soggiorno")
        assert set(mk3.attributes["source_list"]) - set(mk4.attributes["source_list"]) == {
            "Bus Mic Call", "USB MP3", "Mic Input", "Mic Output",
        }
        assert "source" not in mk4.attributes
        count = len(fake.sent)
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(
                "media_player", "select_source",
                {"entity_id": mk4.entity_id, "source": "USB MP3"}, blocking=True,
            )
        assert len(fake.sent) == count

        registry = er.async_get(hass)
        obsolete = [
            registry.async_get_or_create("button", DOMAIN, f"{entry.entry_id}_1_{key}", config_entry=entry)
            for key in ("album_prev", "album_next")
        ]
        assert await hass.config_entries.async_reload(entry.entry_id)
        assert all(registry.async_get(item.entity_id) is None for item in obsolete)
        assert hass.states.get("button.studio_next_station") is not None
    finally:
        assert await hass.config_entries.async_unload(entry.entry_id)
        patcher.stop()


async def test_weather_rebroadcasts_without_entity_changes(hass: HomeAssistant):
    hass.states.async_set(
        "weather.casa", "sunny", {"temperature": 10, "temperature_unit": "°C"}
    )
    entry, fake, patcher = await _setup(
        hass, [], [], options={CONF_WEATHER_ENTITY: "weather.casa", CONF_AUTO_DISCOVERY: False}
    )
    try:
        assert len([f for f in fake.sent if f.cmd == p.CMD_WEATHER]) == 1
        now = dt_util.utcnow()
        async_fire_time_changed(hass, now + timedelta(seconds=28))
        await hass.async_block_till_done(wait_background_tasks=True)
        assert len([f for f in fake.sent if f.cmd == p.CMD_WEATHER]) == 1

        async_fire_time_changed(hass, now + timedelta(seconds=31))
        await hass.async_block_till_done(wait_background_tasks=True)
        frames = [f for f in fake.sent if f.cmd == p.CMD_WEATHER]
        assert len(frames) == 2
        assert all(f.dest == 0xFE and f.is_broadcast and not f.response_requested for f in frames)
        assert frames[0].payload[7:] == frames[1].payload[7:]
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
            {"name": "Piano terra", "protocol_version": "3", "server_address": 0.0},
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    # the number selector returns a float: it must be stored as an integer
    assert result["data"][CONF_SERVER_ADDRESS] == 0
    assert isinstance(result["data"][CONF_SERVER_ADDRESS], int)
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
            result["flow_id"], {"next_step_id": "edit_device"}
        )
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"address": "4"}
        )
        assert result["step_id"] == "edit_device_details"
        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            {"name": "Studio", "model": "FREESource MK3", "domus": True},
        )
        assert result["step_id"] == "domus_links"  # a Domus can be linked to entities
        result = await hass.config_entries.options.async_configure(result["flow_id"], {})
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


async def _refresh(hass: HomeAssistant, entry):
    """Run the next polling cycle now (skipping the link retry delay)."""
    coordinator = entry.runtime_data.coordinator
    coordinator._next_link_try = 0
    await coordinator.async_refresh()
    await hass.async_block_till_done()


async def test_setup_with_bus_offline_then_recovers(hass: HomeAssistant):
    """An unreachable bus must not block the setup; everything recovers when it comes up."""
    entry, fake, patcher = await _setup(
        hass, [dev(1, "Soggiorno")], [FakeSlave(1)], offline=True
    )
    try:
        assert entry.state is ConfigEntryState.LOADED
        assert hass.states.get("media_player.soggiorno").state == "unavailable"
        assert hass.states.get("sensor.vivanet_bus_status").state == "offline"
        assert hass.states.get("binary_sensor.vivanet_connection").state == "off"
        assert "refused" in hass.states.get("sensor.vivanet_last_error").state
        assert int(hass.states.get("sensor.vivanet_link_errors").state) >= 1
        # the node diagnostics stay readable while the device is unavailable
        assert hass.states.get("binary_sensor.soggiorno_online").state == "off"

        fake.offline = False
        await _refresh(hass, entry)
        assert hass.states.get("sensor.vivanet_bus_status").state == "online"
        assert hass.states.get("binary_sensor.vivanet_connection").state == "on"
        assert hass.states.get("media_player.soggiorno").state == "off"
        assert hass.states.get("binary_sensor.soggiorno_online").state == "on"
        assert hass.states.get("sensor.soggiorno_last_seen").state != "unknown"
    finally:
        assert await hass.config_entries.async_unload(entry.entry_id)
        patcher.stop()


async def test_bus_status_with_offline_nodes(hass: HomeAssistant):
    entry, fake, patcher = await _setup(
        hass, [dev(1, "Soggiorno"), dev(9, "Assente")], [FakeSlave(1)]
    )
    try:
        # two failed polls are needed before a node is declared offline
        await _refresh(hass, entry)
        assert hass.states.get("sensor.vivanet_bus_status").state == "degraded"
        assert hass.states.get("sensor.vivanet_devices_online").state == "1"
        assert hass.states.get("sensor.vivanet_devices_offline").state == "1"
        node = hass.states.get("binary_sensor.assente_online")
        assert node.state == "off" and node.attributes["failures"] >= 2
        assert "9" in node.attributes["last_error"]
        assert int(hass.states.get("sensor.vivanet_timeouts").state) >= 2
        assert hass.states.get("binary_sensor.soggiorno_online").state == "on"

        # nobody answers any more: the link is fine but the bus is silent
        fake.slaves.clear()
        for _ in range(3):
            await _refresh(hass, entry)
        assert hass.states.get("sensor.vivanet_bus_status").state == "no_response"
        assert hass.states.get("binary_sensor.vivanet_connection").state == "on"
    finally:
        assert await hass.config_entries.async_unload(entry.entry_id)
        patcher.stop()


async def test_config_flow_saves_an_offline_bus(hass: HomeAssistant):
    fake = FakeBus(3, [])
    fake.error_cls = HaTransportError
    fake.offline = True
    with patch("custom_components.vivanet.config_flow.build_transport", return_value=fake):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"next_step_id": "tcp"}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"host": "192.0.2.60", "port": 8899}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {"name": "Cantina", "protocol_version": "3", "server_address": 0},
        )
        assert result["type"] is FlowResultType.MENU and result["step_id"] == "offline"
        assert "refused" in result["description_placeholders"]["error"]

        # still offline: retry brings the same menu back
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"next_step_id": "retry"}
        )
        assert result["type"] is FlowResultType.MENU and result["step_id"] == "offline"

        # the bus comes up: retry creates the entry
        fake.offline = False
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"next_step_id": "retry"}
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY

    # and the explicit "save anyway" path
    fake = FakeBus(3, [])
    fake.error_cls = HaTransportError
    fake.offline = True
    with patch("custom_components.vivanet.config_flow.build_transport", return_value=fake):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"next_step_id": "tcp"}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"host": "192.0.2.61", "port": 8899}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {"name": "Garage", "protocol_version": "3", "server_address": 0},
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"next_step_id": "save_offline"}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Garage"
    assert result["data"]["host"] == "192.0.2.61"


async def test_auto_discovery_adds_answering_nodes(hass: HomeAssistant):
    """An empty bus fills itself: addresses are probed with QUERY and the ones that answer
    are added with a default name."""
    entry, fake, patcher = await _setup(
        hass, [], [FakeSlave(1), FakeSlave(4), FakeSlave(7)]
    )
    try:
        # 8 probes per cycle while the bus is empty: 1..8 contain all three
        await entry.runtime_data.coordinator.async_refresh()
        await hass.async_block_till_done()
        assert [d[CONF_ADDRESS] for d in entry.options[CONF_DEVICES]] == [1, 4, 7]
        assert entry.options[CONF_DEVICES][0][CONF_NAME] == "VivaNET 1"
        assert hass.states.get("media_player.vivanet_4") is not None
        assert hass.states.get("sensor.vivanet_devices_online").state == "3"
        # probing silent addresses is not an error of the bus
        assert hass.states.get("sensor.vivanet_timeouts").state == "0"
        assert hass.states.get("sensor.vivanet_last_error").state == "unknown"
    finally:
        await hass.config_entries.async_unload(entry.entry_id)
        patcher.stop()


async def test_auto_discovery_respects_options_and_removed_nodes(hass: HomeAssistant):
    entry, fake, patcher = await _setup(
        hass, [dev(1, "Soggiorno")], [FakeSlave(1), FakeSlave(4), FakeSlave(7)]
    )
    try:
        with (
            patch("custom_components.vivanet.coordinator.DISCOVERY_PROBES_PER_CYCLE", 127),
            patch("custom_components.vivanet.coordinator.DISCOVERY_TIMEOUT", 0.005),
        ):
            # switched off: nothing is added
            hass.config_entries.async_update_entry(
                entry, options={**entry.options, "auto_discovery": False}
            )
            await hass.async_block_till_done()
            await entry.runtime_data.coordinator.async_refresh()
            await hass.async_block_till_done()
            assert [d[CONF_ADDRESS] for d in entry.options[CONF_DEVICES]] == [1]

            # switched on: both are found in one lap
            hass.config_entries.async_update_entry(
                entry, options={**entry.options, "auto_discovery": True}
            )
            await hass.async_block_till_done()
            await entry.runtime_data.coordinator.async_refresh()
            await hass.async_block_till_done()
            assert [d[CONF_ADDRESS] for d in entry.options[CONF_DEVICES]] == [1, 4, 7]

            # removing a device keeps it out, even though it still answers
            result = await hass.config_entries.options.async_init(entry.entry_id)
            result = await hass.config_entries.options.async_configure(
                result["flow_id"], {"next_step_id": "remove_device"}
            )
            await hass.config_entries.options.async_configure(
                result["flow_id"], {"addresses": ["7"]}
            )
            await hass.async_block_till_done()
            assert entry.options["ignored_addresses"] == [7]
            await entry.runtime_data.coordinator.async_refresh()
            await hass.async_block_till_done()
            assert [d[CONF_ADDRESS] for d in entry.options[CONF_DEVICES]] == [1, 4]

            # an explicit scan brings it back and clears the ignore list
            result = await hass.config_entries.options.async_init(entry.entry_id)
            result = await hass.config_entries.options.async_configure(
                result["flow_id"], {"next_step_id": "scan"}
            )
            result = await hass.config_entries.options.async_configure(
                result["flow_id"], {"first": 1, "last": 10}
            )
            await hass.config_entries.options.async_configure(result["flow_id"], {})
            await hass.async_block_till_done()
            assert [d[CONF_ADDRESS] for d in entry.options[CONF_DEVICES]] == [1, 4, 7]
            assert entry.options["ignored_addresses"] == []
    finally:
        await hass.config_entries.async_unload(entry.entry_id)
        patcher.stop()


async def _options(hass, entry, step, *inputs):
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": step}
    )
    for user_input in inputs:
        result = await hass.config_entries.options.async_configure(result["flow_id"], user_input)
    return result


async def test_add_device_by_address_with_custom_name(hass: HomeAssistant):
    """Nodes can be added by hand even while they are offline; the name is mandatory."""
    entry, _, patcher = await _setup(hass, [dev(1, "Soggiorno")], [FakeSlave(1)])
    try:
        form = {"model": "FREENET MK3", "domus": False}

        # an existing address, an empty name and a name already taken are rejected
        result = await _options(hass, entry, "add_device", {"address": 1, "name": "Altro", **form})
        assert result["errors"] == {"address": "address_exists"}
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"address": 5, "name": "   ", **form}
        )
        assert result["errors"] == {"name": "name_required"}
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"address": 5, "name": "soggiorno", **form}
        )
        assert result["errors"] == {"name": "name_exists"}

        # valid: node 5 is not even on the bus, it is configured anyway
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"address": 5, "name": "  Camera  ", **form}
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()
        assert [(d[CONF_ADDRESS], d[CONF_NAME]) for d in entry.options[CONF_DEVICES]] == [
            (1, "Soggiorno"),
            (5, "Camera"),
        ]
        assert hass.states.get("media_player.camera").state == "unavailable"
        assert hass.states.get("binary_sensor.camera_online").state == "off"
    finally:
        await hass.config_entries.async_unload(entry.entry_id)
        patcher.stop()


async def test_edit_device_renames_and_keeps_name_unique(hass: HomeAssistant):
    entry, _, patcher = await _setup(
        hass, [dev(1, "Soggiorno"), dev(2, "Cucina")], [FakeSlave(1), FakeSlave(2)]
    )
    try:
        result = await _options(hass, entry, "edit_device", {"address": "2"})
        assert result["step_id"] == "edit_device_details"
        # the current values are proposed
        keys = {str(k): k for k in result["data_schema"].schema}
        assert keys["name"].description["suggested_value"] == "Cucina"
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"name": "SOGGIORNO", "model": "FREENET MK3"}
        )
        assert result["errors"] == {"name": "name_exists"}
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"name": "Cucina grande", "model": "FREENET MK3", "domus": True}
        )
        assert result["step_id"] == "domus_links"
        result = await hass.config_entries.options.async_configure(result["flow_id"], {})
        assert result["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()
        # Home Assistant keeps the entity_id and shows the new name
        assert hass.states.get("media_player.cucina").attributes["friendly_name"] == "Cucina grande"
        assert hass.states.get("number.cucina_grande_room_controller_room_temperature") is not None
    finally:
        await hass.config_entries.async_unload(entry.entry_id)
        patcher.stop()


async def test_discovered_nodes_ask_for_a_name_until_renamed(hass: HomeAssistant):
    """A node found automatically keeps a placeholder name and a Repairs notice until the
    user gives it a name of their own."""
    from homeassistant.helpers import issue_registry as ir

    entry, _, patcher = await _setup(hass, [], [FakeSlave(4)])
    try:
        await entry.runtime_data.coordinator.async_refresh()
        await hass.async_block_till_done()
        registry = ir.async_get(hass)
        issue_id = f"{entry.entry_id}_unnamed_4"
        issue = registry.async_get_issue(DOMAIN, issue_id)
        assert issue is not None and issue.translation_placeholders["address"] == "4"
        assert hass.states.get("media_player.vivanet_4") is not None

        await _options(hass, entry, "edit_device", {"address": "4"}, {"name": "Studio", "model": "FREENET MK3"})
        await hass.async_block_till_done()
        assert hass.states.get("media_player.vivanet_4").attributes["friendly_name"] == "Studio"
        assert registry.async_get_issue(DOMAIN, issue_id) is None
    finally:
        await hass.config_entries.async_unload(entry.entry_id)
        patcher.stop()


async def _set_source(hass, entity_id, value, unit=None):
    attrs = {"unit_of_measurement": unit} if unit else {}
    hass.states.async_set(entity_id, str(value), attrs)
    await hass.async_block_till_done()


async def test_domus_values_follow_linked_entities(hass: HomeAssistant):
    """A Domus cannot measure temperature or humidity: Home Assistant sends the state of the
    linked entities, converted to °C, and sends it again when the device comes back."""
    domus = {
        **dev(1, "Soggiorno", domus=True),
        "links": {
            "room_temp": "sensor.sala_temp",
            "humidity": "sensor.sala_umidita",
            "dew_point": "sensor.sala_rugiada",
            "temp1": "sensor.pavimento",
        },
    }
    s1 = FakeSlave(1)
    # the sources exist before the setup: they are sent right away
    hass.states.async_set("sensor.sala_temp", "21.5", {"unit_of_measurement": "°C"})
    hass.states.async_set("sensor.sala_umidita", "48", {"unit_of_measurement": "%"})
    entry, fake, patcher = await _setup(hass, [domus], [s1])
    try:
        await hass.async_block_till_done()
        assert s1.domus_value(0) == 21.5 and s1.domus[2] == 48
        assert hass.states.get("number.soggiorno_room_controller_room_temperature").state == "21.5"
        assert hass.states.get("climate.soggiorno_room_controller_room_thermostat").attributes["current_humidity"] == 48

        # a change is sent; °F is converted
        await _set_source(hass, "sensor.sala_temp", 72.5, "°F")
        assert abs(s1.domus_value(0) - 22.5) < 0.01
        # an unlinked value stays 0 and the source that is not ready is not sent
        assert s1.domus_value(3) == 0 and s1.domus_value(10) == 0
        await _set_source(hass, "sensor.pavimento", -3.25, "°C")
        assert s1.domus_value(8) == -3.25

        # unusable states are ignored: the device keeps the last value
        await _set_source(hass, "sensor.sala_temp", "unavailable")
        await _set_source(hass, "sensor.sala_umidita", "not a number")
        await _set_source(hass, "sensor.sala_umidita", 130)  # out of range
        assert abs(s1.domus_value(0) - 22.5) < 0.01 and s1.domus[2] == 48
        await _set_source(hass, "sensor.sala_umidita", 50, "%")  # valid again: sent
        assert s1.domus[2] == 50

        # the device loses its values (reboot) and comes back: they are sent again
        s1.domus[:] = bytes(16)
        fake.slaves.clear()
        await entry.runtime_data.coordinator.async_refresh()
        await entry.runtime_data.coordinator.async_refresh()
        assert not entry.runtime_data.coordinator.data[1].available
        fake.slaves[1] = s1
        await _set_source(hass, "sensor.sala_temp", 20.0, "°C")  # not sent while offline
        await entry.runtime_data.coordinator.async_refresh()
        await hass.async_block_till_done()
        assert entry.runtime_data.coordinator.data[1].available
        assert s1.domus_value(0) == 20.0 and s1.domus[2] == 50
    finally:
        assert await hass.config_entries.async_unload(entry.entry_id)
        patcher.stop()


async def test_domus_links_step_saves_and_keeps_links(hass: HomeAssistant):
    entry, _, patcher = await _setup(hass, [dev(1, "Soggiorno", domus=True)], [FakeSlave(1)])
    try:
        result = await _options(hass, entry, "edit_device", {"address": "1"})
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"name": "Soggiorno", "model": "FREENET MK3", "domus": True}
        )
        assert result["step_id"] == "domus_links"
        assert {str(k) for k in result["data_schema"].schema} == {
            "setpoint",
            "room_temp",
            "humidity",
            "dew_point",
            "temp1",
            "temp2",
            "heating",
            "out1",
            "out2",
            "out3",
            "out4",
        }
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"room_temp": "sensor.sala_temp"}
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()
        assert entry.options[CONF_DEVICES][0]["links"] == {"room_temp": "sensor.sala_temp"}

        # editing the name keeps the links
        result = await _options(hass, entry, "edit_device", {"address": "1"})
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"name": "Salotto", "model": "FREENET MK3", "domus": True}
        )
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"room_temp": "sensor.sala_temp"}
        )
        await hass.async_block_till_done()
        assert entry.options[CONF_DEVICES][0]["links"] == {"room_temp": "sensor.sala_temp"}

        # switching Domus off drops them
        result = await _options(hass, entry, "edit_device", {"address": "1"})
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"name": "Salotto", "model": "FREENET MK3", "domus": False}
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()
        assert "links" not in entry.options[CONF_DEVICES][0]
    finally:
        await hass.config_entries.async_unload(entry.entry_id)
        patcher.stop()


async def test_domus_heating_and_outputs_are_switches(hass: HomeAssistant):
    s1 = FakeSlave(1)
    entry, _, patcher = await _setup(hass, [dev(1, "Soggiorno", domus=True)], [s1])
    try:
        assert hass.states.get("switch.soggiorno_room_controller_heating").state == "off"
        # the spare outputs exist but are disabled by default
        assert hass.states.get("switch.soggiorno_room_controller_spare_output_1") is None
        call = hass.services.async_call
        await call("switch", "turn_on", {"entity_id": "switch.soggiorno_room_controller_heating"}, blocking=True)
        assert s1.domus[7] == 1
        assert hass.states.get("switch.soggiorno_room_controller_heating").state == "on"
        assert hass.states.get("climate.soggiorno_room_controller_room_thermostat").attributes["hvac_action"] == "heating"
        await call("switch", "turn_off", {"entity_id": "switch.soggiorno_room_controller_heating"}, blocking=True)
        assert s1.domus[7] == 0
        # no Domus: no switches
    finally:
        await hass.config_entries.async_unload(entry.entry_id)
        patcher.stop()


async def test_domus_switches_follow_linked_entities(hass: HomeAssistant):
    domus = {
        **dev(1, "Soggiorno", domus=True),
        "links": {"heating": "binary_sensor.caldaia", "out1": "input_boolean.luce"},
    }
    s1 = FakeSlave(1)
    hass.states.async_set("binary_sensor.caldaia", "on")
    entry, _, patcher = await _setup(hass, [domus], [s1])
    try:
        await hass.async_block_till_done()
        assert s1.domus[7] == 1 and s1.domus[12] == 0  # out1 source not ready yet
        hass.states.async_set("input_boolean.luce", "on")
        await hass.async_block_till_done()
        assert s1.domus[12] == 1
        hass.states.async_set("binary_sensor.caldaia", "off")
        await hass.async_block_till_done()
        assert s1.domus[7] == 0
        # unusable states are ignored: the device keeps the last value
        hass.states.async_set("input_boolean.luce", "unavailable")
        hass.states.async_set("binary_sensor.caldaia", "unknown")
        await hass.async_block_till_done()
        assert s1.domus[12] == 1 and s1.domus[7] == 0
    finally:
        await hass.config_entries.async_unload(entry.entry_id)
        patcher.stop()


async def test_room_controller_is_a_separate_sub_device(hass: HomeAssistant):
    from homeassistant.helpers import device_registry as dr, entity_registry as er

    entry, _, patcher = await _setup(
        hass, [dev(1, "Soggiorno", domus=True), dev(2, "Cucina")], [FakeSlave(1), FakeSlave(2)]
    )
    try:
        devices, entities = dr.async_get(hass), er.async_get(hass)
        node = devices.async_get_device(identifiers={(DOMAIN, f"{entry.entry_id}_1")})
        room = devices.async_get_device(identifiers={(DOMAIN, f"{entry.entry_id}_1_room")})
        assert room is not None and room.name == "Soggiorno Room controller"
        assert room.via_device_id == node.id
        # only the nodes with a Domus get the sub-device
        assert devices.async_get_device(identifiers={(DOMAIN, f"{entry.entry_id}_2_room")}) is None
        by_device = lambda d: {e.entity_id.split(".")[0] for e in er.async_entries_for_device(entities, d.id)}
        assert {"climate", "number", "switch"} <= by_device(room)
        assert "climate" not in by_device(node) and "media_player" in by_device(node)
    finally:
        await hass.config_entries.async_unload(entry.entry_id)
        patcher.stop()


async def test_v3_only_features_are_filtered_on_older_protocols(hass: HomeAssistant):
    from homeassistant.exceptions import ServiceValidationError

    s1 = FakeSlave(1)
    # a stored Domus flag (e.g. a V3 bus changed to V2 by mistake) must not create entities
    entry, _, patcher = await _setup(hass, [dev(1, "Soggiorno", domus=True)], [s1], version=2)
    try:
        assert hass.states.get("media_player.soggiorno") is not None
        assert hass.states.get("text.soggiorno_message") is None  # V3 only
        for entity_id in (
            "climate.soggiorno_room_controller_room_thermostat",
            "number.soggiorno_room_controller_room_temperature",
            "switch.soggiorno_room_controller_heating",
        ):
            assert hass.states.get(entity_id) is None, entity_id
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(
                DOMAIN,
                "send_message",
                {"entity_id": "media_player.soggiorno", "message": "ciao"},
                blocking=True,
            )

        # the options flow hides the room controller and the weather broadcast
        result = await _options(hass, entry, "edit_device", {"address": "1"})
        assert "domus" not in {str(k) for k in result["data_schema"].schema}
        result = await _options(hass, entry, "settings")
        assert "weather_entity" not in {str(k) for k in result["data_schema"].schema}
    finally:
        await hass.config_entries.async_unload(entry.entry_id)
        patcher.stop()


async def test_message_text_entity_sends_a_popup(hass: HomeAssistant):
    s1 = FakeSlave(1)
    entry, fake, patcher = await _setup(hass, [dev(1, "Soggiorno")], [s1])
    try:
        entity_id = "text.soggiorno_message"
        assert hass.states.get(entity_id).state == ""
        await hass.services.async_call(
            "text", "set_value", {"entity_id": entity_id, "value": "Cena pronta"}, blocking=True
        )
        gp = [f for f in fake.sent if f.cmd == 0x06][-1]
        assert gp.payload[0] == 1 and gp.payload[3:] == b"Cena pronta"  # pop-up
        assert hass.states.get(entity_id).state == "Cena pronta"
        # the service stays available for automations, with a choice of priority
        await hass.services.async_call(
            DOMAIN,
            "send_message",
            {"entity_id": "media_player.soggiorno", "message": "Ciao", "priority": 0},
            blocking=True,
        )
        assert [f for f in fake.sent if f.cmd == 0x06][-1].payload[0] == 0
        # over 40 characters is refused by the entity
        with pytest.raises(Exception):
            await hass.services.async_call(
                "text", "set_value", {"entity_id": entity_id, "value": "x" * 41}, blocking=True
            )
    finally:
        assert await hass.config_entries.async_unload(entry.entry_id)
        patcher.stop()


async def _reconfigure(hass, entry, step, user_input):
    result = await entry.start_reconfigure_flow(hass)
    assert result["type"] is FlowResultType.MENU and result["step_id"] == "reconfigure"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": step}
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], user_input)
    await hass.async_block_till_done()
    return result


async def test_reconfigure_switches_connection_and_keeps_the_bus(hass: HomeAssistant):
    entry, fake, patcher = await _setup(hass, [dev(1, "Soggiorno")], [FakeSlave(1)])
    try:
        with patch("custom_components.vivanet.config_flow.build_transport", return_value=fake):
            result = await _reconfigure(hass, entry, "tcp", {"host": "192.0.2.77", "port": 502})
            assert result["reason"] == "reconfigure_successful"
            assert entry.data == {**DATA, "host": "192.0.2.77", "port": 502}
            assert entry.unique_id == "192.0.2.77:502"

            result = await _reconfigure(hass, entry, "serial", {"serial_port": "/dev/ttyUSB0"})
            assert result["reason"] == "reconfigure_successful"
        assert entry.data == {
            CONF_CONNECTION: "serial",
            "serial_port": "/dev/ttyUSB0",
            CONF_PROTOCOL_VERSION: 3,
            CONF_SERVER_ADDRESS: 0,
        }
        assert entry.unique_id == "/dev/ttyUSB0"
        assert entry.state is ConfigEntryState.LOADED
        assert hass.states.get("media_player.soggiorno").state == "off"
    finally:
        patcher.stop()


async def test_reconfigure_offline_and_duplicate(hass: HomeAssistant):
    entry, fake, patcher = await _setup(hass, [], [])
    MockConfigEntry(domain=DOMAIN, data=DATA, unique_id="192.0.2.99:8899").add_to_hass(hass)
    down = FakeBus(3, [])
    down.error_cls = HaTransportError
    down.offline = True
    try:
        with patch("custom_components.vivanet.config_flow.build_transport", return_value=down):
            # the unchanged connection is not opened a second time
            result = await _reconfigure(hass, entry, "tcp", {"host": DATA["host"], "port": 8899})
            assert result["reason"] == "reconfigure_successful"

            result = await _reconfigure(hass, entry, "tcp", {"host": "192.0.2.99", "port": 8899})
            assert result["reason"] == "already_configured"

            result = await _reconfigure(hass, entry, "tcp", {"host": "192.0.2.88", "port": 8899})
            assert result["step_id"] == "offline"
            assert entry.data["host"] == DATA["host"]  # nothing saved yet
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], {"next_step_id": "save_offline"}
            )
            await hass.async_block_till_done()
        assert result["reason"] == "reconfigure_successful"
        assert entry.data["host"] == "192.0.2.88"
        assert entry.unique_id == "192.0.2.88:8899"
    finally:
        patcher.stop()


async def _cycle(hass, entry):
    await entry.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()


async def test_setpoint_is_synced_both_ways(hass: HomeAssistant):
    assert await async_setup_component(
        hass, "input_number", {"input_number": {"sala": {"min": 0, "max": 40, "initial": 19}}}
    )
    domus = {**dev(1, "Soggiorno", domus=True), "links": {"setpoint": "input_number.sala"}}
    s1 = FakeSlave(1)
    entry, fake, patcher = await _setup(hass, [domus], [s1])
    try:
        await hass.async_block_till_done()
        assert s1.setpoint == 19  # at start the entity wins over the device (21.5)

        s1.setpoint = 22.5  # changed on the device
        await _cycle(hass, entry)
        assert float(hass.states.get("input_number.sala").state) == 22.5

        await hass.services.async_call(
            "input_number",
            "set_value",
            {"entity_id": "input_number.sala", "value": 18.5},
            blocking=True,
        )
        await hass.async_block_till_done()
        assert s1.setpoint == 18.5

        s1.setpoint = 0  # not set: never copied, the entity value is sent again
        await _cycle(hass, entry)
        assert s1.setpoint == 18.5
        assert float(hass.states.get("input_number.sala").state) == 18.5

        # offline: the entity changes, the device too; when it is back the entity wins
        fake.slaves.clear()
        await _cycle(hass, entry)
        await _cycle(hass, entry)
        await hass.services.async_call(
            "input_number",
            "set_value",
            {"entity_id": "input_number.sala", "value": 20},
            blocking=True,
        )
        s1.setpoint = 25
        fake.slaves[1] = s1
        await _cycle(hass, entry)
        assert s1.setpoint == 20
    finally:
        assert await hass.config_entries.async_unload(entry.entry_id)
        patcher.stop()


async def test_setpoint_is_synced_with_a_thermostat(hass: HomeAssistant):
    hass.states.async_set("climate.sala", "heat", {"temperature": 20.0})
    domus = {**dev(1, "Soggiorno", domus=True), "links": {"setpoint": "climate.sala"}}
    s1 = FakeSlave(1)
    entry, _, patcher = await _setup(hass, [domus], [s1])
    # after the setup, which registers the real climate services
    calls = async_mock_service(hass, "climate", "set_temperature")
    try:
        await hass.async_block_till_done()
        assert s1.setpoint == 20 and not calls

        s1.setpoint = 23
        await _cycle(hass, entry)
        await _cycle(hass, entry)  # a slow thermostat is not overwritten with its old value
        assert [c.data["temperature"] for c in calls] == [23]
        assert s1.setpoint == 23

        hass.states.async_set("climate.sala", "heat", {"temperature": 23.0})
        await hass.async_block_till_done()
        hass.states.async_set("climate.sala", "heat", {"temperature": 17.5})
        await hass.async_block_till_done()
        assert s1.setpoint == 17.5 and len(calls) == 1
    finally:
        assert await hass.config_entries.async_unload(entry.entry_id)
        patcher.stop()


async def test_state_follows_a_command_although_the_reply_is_stale(hass: HomeAssistant):
    s1 = FakeSlave(1)
    s1.stale_write_reply = True
    entry, _, patcher = await _setup(hass, [dev(1, "Soggiorno")], [s1])
    player = {"entity_id": "media_player.soggiorno"}
    try:
        with patch("custom_components.vivanet.coordinator.WRITE_SETTLE_SECONDS", 0.2):
            await hass.services.async_call("media_player", "turn_on", player, blocking=True)
            assert hass.states.get("media_player.soggiorno").state == "on"
            s1.power = False  # a reply that is still old does not flip the state back
            await _cycle(hass, entry)
            assert hass.states.get("media_player.soggiorno").state == "on"
            # after the settle time the confirmation query tells what the device did
            await asyncio.sleep(0.4)
            await hass.async_block_till_done()
            assert hass.states.get("media_player.soggiorno").state == "off"
    finally:
        assert await hass.config_entries.async_unload(entry.entry_id)
        patcher.stop()


async def test_general_commands_are_broadcast(hass: HomeAssistant):
    s1, s2 = FakeSlave(1), FakeSlave(2)
    s1.volume, s2.volume = 10, 30
    entry, fake, patcher = await _setup(hass, [dev(1, "Soggiorno"), dev(2, "Cucina")], [s1, s2])
    everything = "media_player.vivanet_all_devices"

    async def call(service, **data):
        await hass.services.async_call(
            "media_player", service, {"entity_id": everything, **data}, blocking=True
        )
        await hass.async_block_till_done()

    try:
        state = hass.states.get(everything)
        assert state.state == "off"

        fake.sent.clear()
        await call("turn_on")
        writes = [f for f in fake.sent if f.cmd == p.CMD_WRITE]
        assert [(f.dest, f.response_requested) for f in writes] == [(p.BROADCAST_ADDRESS, False)]
        assert s1.power and s2.power
        assert hass.states.get(everything).state == "on"
        assert hass.states.get("media_player.cucina").state == "on"
        assert hass.states.get(everything).attributes["volume_level"] == 0.4  # the average

        await call("volume_set", volume_level=0.5)
        assert s1.volume == s2.volume == 25
        await call("volume_mute", is_volume_muted=True)
        assert s1.muted and s2.muted and s1.volume == 25
        await call("select_source", source="AUX 1")
        assert s1.source == s2.source == 9
        assert hass.states.get(everything).attributes["source"] == "AUX 1"
        await call("turn_off")
        assert not s1.power and not s2.power

        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(
                DOMAIN, "recall_radio_preset", {"entity_id": everything, "preset": 1}, blocking=True
            )

        # text messages: broadcast from "All devices", or with the flag on any device
        for data, dest in (
            ({"entity_id": everything}, p.BROADCAST_ADDRESS),
            ({"entity_id": "media_player.cucina", "broadcast": True}, p.BROADCAST_ADDRESS),
            ({"entity_id": "media_player.cucina"}, 2),
        ):
            fake.sent.clear()
            await hass.services.async_call(
                DOMAIN, "send_message", {**data, "message": "Cena"}, blocking=True
            )
            sent = [f for f in fake.sent if f.cmd == p.CMD_GP_STRING]
            assert [(f.dest, f.response_requested) for f in sent] == [(dest, False)]
    finally:
        assert await hass.config_entries.async_unload(entry.entry_id)
        patcher.stop()


async def test_general_entities_broadcast(hass: HomeAssistant):
    s1, s2 = FakeSlave(1), FakeSlave(2)
    s1.volume, s2.volume = 10, 30
    entry, fake, patcher = await _setup(hass, [dev(1, "Soggiorno"), dev(2, "Cucina")], [s1, s2])

    async def call(domain, service, entity, **data):
        fake.sent.clear()
        await hass.services.async_call(
            domain, service, {"entity_id": f"{domain}.vivanet_{entity}", **data}, blocking=True
        )
        await hass.async_block_till_done()
        sent = [f for f in fake.sent if f.cmd in (p.CMD_WRITE, p.CMD_GP_STRING)]
        assert [f.dest for f in sent] == [p.BROADCAST_ADDRESS]

    try:
        assert hass.states.get("number.vivanet_general_volume").state == "20"
        await call("button", "press", "turn_everything_on")
        assert s1.power and s2.power
        await call("number", "set_value", "general_volume", value=15)
        assert s1.volume == s2.volume == 15
        await call("switch", "turn_on", "general_mute")
        assert s1.muted and s2.muted
        assert hass.states.get("switch.vivanet_general_mute").state == "on"
        await call("switch", "turn_off", "general_mute")
        assert not s1.muted and s1.volume == 15
        await call("select", "select_option", "general_source", option="AUX 1")
        assert s1.source == s2.source == 9
        assert hass.states.get("select.vivanet_general_source").state == "AUX 1"
        await call("text", "set_value", "message_to_all", value="Cena")
        await call("button", "press", "turn_everything_off")
        assert not s1.power and not s2.power
    finally:
        assert await hass.config_entries.async_unload(entry.entry_id)
        patcher.stop()


async def test_ca20_inputs_are_gone(hass: HomeAssistant):
    s1 = FakeSlave(1)
    s1.power, s1.source = True, 7
    # an entry saved by an older version still has the option
    entry, _, patcher = await _setup(hass, [{**dev(1, "Soggiorno"), "ca20_mode": True}], [s1])
    try:
        attrs = hass.states.get("media_player.soggiorno").attributes
        assert attrs.get("source") is None  # a device may still report one
        assert not any(name.startswith("CA20") for name in attrs["source_list"])
    finally:
        assert await hass.config_entries.async_unload(entry.entry_id)
        patcher.stop()
