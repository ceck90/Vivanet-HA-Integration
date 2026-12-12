from __future__ import annotations

import pytest
from fake_device import NOW, FakeBus, FakeSlave

from vivanet_lib import protocol as p
from vivanet_lib.bus import BusTimeout, VivaNetBus, VivaNetError


def make(version=3, addresses=(1, 2), server=0, **kw):
    slaves = [FakeSlave(a) for a in addresses]
    transport = FakeBus(version, slaves, server)
    bus = VivaNetBus(transport, version, server, timeout=0.05, retries=1, **kw)
    return bus, transport, slaves


@pytest.mark.asyncio
@pytest.mark.parametrize("version", [1, 2, 3])
async def test_query_each_version(version):
    bus, _, _ = make(version)
    await bus.connect()
    st = await bus.query(1)
    assert st.power is False and st.volume == 20 and st.fm_mhz == 100.0


@pytest.mark.asyncio
async def test_two_devices_are_independent():
    bus, _, slaves = make()
    await bus.write(1, power=True, volume_with_mute=p.volume_byte(35, False))
    assert slaves[0].power and slaves[0].volume == 35
    assert not slaves[1].power
    st = await bus.query(2)
    assert st.power is False


@pytest.mark.asyncio
async def test_write_returns_new_state_and_tones():
    bus, _, slaves = make()
    st = await bus.write(1, source=14, high_tone=15, low_tone=5, mid_tone=12, fm_raw=50)
    assert (st.source, st.high_tone, st.low_tone, st.mid_tone) == (14, 15, 5, 12)
    assert st.fm_mhz == 92.5
    assert slaves[0].source == 14


@pytest.mark.asyncio
async def test_timeout_after_retries():
    bus, transport, _ = make()
    with pytest.raises(BusTimeout):
        await bus.query(99)
    assert sum(1 for f in transport.sent if f.dest == 99) == 2  # 1 try + 1 retry


@pytest.mark.asyncio
async def test_retry_recovers_from_lost_frame():
    bus, transport, _ = make()
    transport.drop_next = 1
    st = await bus.query(1)
    assert st.volume == 20
    assert sum(1 for f in transport.sent if f.dest == 1) == 2


@pytest.mark.asyncio
async def test_noise_and_echo_are_ignored():
    bus, transport, _ = make()
    transport.noise_before_reply = b"\x00\xff\x13"
    transport.echo = True
    st = await bus.query(1)
    assert st.volume == 20


@pytest.mark.asyncio
async def test_strings_media_domus():
    bus, transport, slaves = make()
    assert await bus.get_string(1, p.STRING_TYPE_STATION) == "RADIO X"
    assert await bus.get_string(1, p.STRING_TYPE_TRACK) == "TRACK"
    with pytest.raises(VivaNetError):
        await bus.get_string(1, 0)
    await bus.media(1, track=p.NEXT)
    d = await bus.domus_query(1)
    # the Domus measures nothing itself: everything is 0 until the master writes it
    assert (d.room_temp, d.humidity, d.dew_point, d.temp1, d.temp2) == (0, 0, 0, 0, 0)
    assert d.setpoint == 21.5
    d = await bus.domus_set_setpoint(1, 19.5)
    assert d.setpoint == 19.5 and slaves[0].setpoint == 19.5


@pytest.mark.asyncio
async def test_domus_write_values_to_the_node():
    bus, _, slaves = make()
    d = await bus.domus_write(1, room_temp=22.5, humidity=55, dew_point=12.25, temp1=-5.0, temp2=30)
    assert (d.room_temp, d.humidity, d.dew_point, d.temp1, d.temp2) == (22.5, 55, 12.25, -5.0, 30.0)
    assert d.setpoint == 21.5  # not flagged: untouched
    assert slaves[0].domus_value(0) == 22.5 and slaves[0].domus_value(8) == -5.0
    # writing one field leaves the others as they were
    d = await bus.domus_write(1, humidity=60)
    assert d.humidity == 60 and d.room_temp == 22.5
    assert slaves[1].domus_value(0) == 0  # the other node is not affected


@pytest.mark.asyncio
async def test_no_reply_commands():
    bus, transport, _ = make()
    await bus.send_message(1, 1, "Ciao")
    await bus.broadcast_weather(NOW, temperature=10.0)
    gp, weather = transport.sent[-2:]
    assert gp.cmd == p.CMD_GP_STRING and not gp.response_requested
    assert weather.cmd == p.CMD_WEATHER and weather.dest == p.BROADCAST_ADDRESS


@pytest.mark.asyncio
async def test_reconnect_on_demand():
    bus, transport, _ = make()
    assert not transport.is_open
    await bus.query(1)  # opens lazily
    assert transport.is_open and transport.opens == 1


@pytest.mark.asyncio
async def test_reply_from_wrong_device_is_ignored():
    # device 2 exists but we ask for device 3 -> timeout, even though 2 would answer others
    bus, _, _ = make(addresses=(2,))
    with pytest.raises(BusTimeout):
        await bus.query(3)


@pytest.mark.asyncio
async def test_stats_count_replies_retries_and_timeouts():
    bus, _, _ = make()  # retries=1
    await bus.connect()
    await bus.query(1)
    assert bus.stats.requests == 1 and bus.stats.replies == 1
    assert bus.stats.last_ok_at is not None and bus.stats.last_error is None

    with pytest.raises(BusTimeout):
        await bus.query(9)  # nobody there: 1 retry, then a timeout
    assert bus.stats.requests == 2
    assert bus.stats.retries == 1
    assert bus.stats.timeouts == 1
    assert "9" in bus.stats.last_error and bus.stats.last_error_at is not None


@pytest.mark.asyncio
async def test_probe_is_not_counted_as_error():
    bus, _, _ = make()
    await bus.connect()
    with pytest.raises(BusTimeout):
        await bus.query(9, timeout=0.02, retries=0, probe=True)
    assert bus.stats.timeouts == 0 and bus.stats.requests == 0
    assert bus.stats.last_error is None


@pytest.mark.asyncio
async def test_link_errors_are_recorded():
    from vivanet_lib.bus import BusConnectionError

    bus, transport, _ = make()
    transport.offline = True
    with pytest.raises(BusConnectionError):
        await bus.connect()
    with pytest.raises(BusConnectionError):
        await bus.query(1)
    assert bus.stats.link_errors == 2
    assert "refused" in bus.stats.last_error
    assert not bus.link_up


@pytest.mark.asyncio
async def test_every_query_carries_the_clock():
    """Date and time of Home Assistant go out in each QUERY (hour, minute, day, month, year)."""
    bus, transport, _ = make(clock=lambda: NOW)
    await bus.connect()
    await bus.query(1)
    query = [f for f in transport.sent if f.base_cmd == p.CMD_QUERY][-1]
    assert list(query.payload[2:7]) == [18, 30, 11, 12, 26]


@pytest.mark.asyncio
async def test_domus_write_heating_and_outputs():
    bus, _, slaves = make()
    d = await bus.domus_query(1)
    assert d.heating is False and d.outputs == (False, False, False, False)
    d = await bus.domus_write(1, heating=True, out2=True, out4=True)
    assert d.heating is True and d.outputs == (False, True, False, True)
    d = await bus.domus_write(1, out2=False)  # off is written, the others stay
    assert d.heating is True and d.outputs == (False, False, False, True)
    assert slaves[0].domus[7] == 1 and slaves[0].domus[15] == 1
