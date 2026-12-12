from __future__ import annotations

import pytest
from fake_device import NOW

from vivanet_lib import protocol as p


# -- checksums ---------------------------------------------------------------


def test_crc8_v2_is_dallas_maxim():
    # CRC-8/MAXIM check value for "123456789" is 0xA1
    assert p.checksum(p.VERSION_2, b"123456789") == 0xA1


def test_crc8_v3_differs_only_by_seed():
    data = bytes([0x05, 0x20, 0x0C, 0x00, 0x01, 1, 2, 3])
    assert p.checksum(p.VERSION_3, data) != p.checksum(p.VERSION_2, data)
    # reference implementation transcribed from the manual (section 18)
    def ref(buf: bytes) -> int:
        crc = 0x59
        for b in buf:
            e = b
            for _ in range(8):
                s = (crc ^ e) & 1
                crc >>= 1
                if s:
                    crc ^= 0x8C
                e >>= 1
        return crc

    assert p.checksum(p.VERSION_3, data) == ref(data)


def test_xor_v1():
    assert p.checksum(p.VERSION_1, b"") == 0x55
    assert p.checksum(p.VERSION_1, bytes([1, 2, 4])) == 0x55 ^ 1 ^ 2 ^ 4


# -- frames --------------------------------------------------------------------


@pytest.mark.parametrize("version", [1, 2, 3])
def test_frame_roundtrip(version):
    f = p.Frame(dest=7, sender=0, cmd=p.CMD_QUERY, payload=bytes(range(9)), response_requested=True)
    raw = f.encode(version)
    assert len(raw) == 5 + 9 + 1
    assert raw[0] == 7
    assert raw[1] & 0x20  # response requested
    assert (raw[1] & 0x1F, raw[2]) == (0, 9 + 3)  # length counts sender+cmd+payload+checksum
    (parsed,) = p.FrameParser(version).feed(raw)
    assert parsed == f


def test_length_high_bits_and_retry_flags():
    f = p.Frame(dest=1, sender=0, cmd=1, payload=bytes(300), retry_flags=2)
    raw = f.encode(3)
    assert raw[1] >> 6 == 2
    assert ((raw[1] & 0x1F) << 8 | raw[2]) == 303


def test_parser_resyncs_after_garbage_and_split_reads():
    good = p.Frame(dest=0, sender=5, cmd=0x81, payload=bytes(16)).encode(3)
    parser = p.FrameParser(3)
    out = parser.feed(b"\xff\x00\x13" + good[:7])
    assert out == []
    out = parser.feed(good[7:] + good)
    assert len(out) == 2 and all(f.sender == 5 for f in out)


def test_parser_rejects_bad_checksum():
    raw = bytearray(p.Frame(dest=0, sender=5, cmd=0x81, payload=bytes(16)).encode(3))
    raw[-1] ^= 0xFF
    assert p.FrameParser(3).feed(bytes(raw)) == []


def test_reply_helpers():
    f = p.Frame(dest=0, sender=3, cmd=0x82)
    assert f.is_reply and f.base_cmd == p.CMD_WRITE
    assert p.Frame(dest=p.BROADCAST_ADDRESS, sender=0, cmd=p.CMD_WEATHER).is_broadcast


# -- query / write -----------------------------------------------------------


def test_query_payload():
    pl = p.build_query_payload(NOW)
    assert pl == bytes([0, 0, 18, 30, 11, 12, 26, 0, 0])


def test_decode_status():
    raw = bytes([1, 0x80 | 33, 12, 8, 14, 0, 0, 0, 0, 125, 10, 0b101, 0, 61, 0xAB, 0xCD])
    s = p.decode_status(raw)
    assert (s.power, s.volume, s.muted) == (True, 33, True)
    assert (s.high_tone, s.low_tone, s.mid_tone) == (12, 8, 10)
    assert s.source == 14 and s.source_name == "Bluetooth"
    assert s.fm_mhz == 100.0
    assert s.inputs == (True, False, True)
    assert s.call_dest == 61 and s.call_flags == 0xABCD


def test_decode_status_wrong_length():
    with pytest.raises(p.ProtocolError):
        p.decode_status(bytes(15))


def test_write_payload_flags():
    pl = p.build_write_payload(NOW, power=True, volume_with_mute=p.volume_byte(30, True))
    assert len(pl) == 27
    assert pl[0] == 0 and pl[1] == 0b00000011
    assert pl[2] == 1 and pl[3] == 0x80 | 30
    assert pl[20:25] == bytes([18, 30, 11, 12, 26])

    pl = p.build_write_payload(NOW, high_tone=5, low_tone=15, mid_tone=10, source=11, fm_raw=40)
    assert pl[1] == (1 << 2) | (1 << 3) | (1 << 4)
    assert pl[0] == (1 << 1) | (1 << 2)
    assert (pl[4], pl[5], pl[6], pl[11], pl[12]) == (5, 15, 11, 40, 10)


def test_fm_conversion():
    assert p.fm_mhz_to_raw(87.5) == 0
    assert p.fm_mhz_to_raw(108.0) == 205
    assert p.fm_mhz_to_raw(99.7) == 122
    with pytest.raises(ValueError):
        p.fm_mhz_to_raw(109.0)


# -- strings / media ---------------------------------------------------------


def test_string_request_and_decode():
    assert p.build_string_request_payload(2) == bytes([0, 0, 2, 0, 0, 0, 0, 0, 0])
    assert p.decode_string(b"RAI 1   ") == "RAI 1"
    with pytest.raises(p.ProtocolError):
        p.decode_string(b"REQ.ERROR")


def test_media_payload():
    pl = p.build_media_payload(track=p.NEXT, memory=3)
    assert pl == bytes([0, 0, 0, 1, 0, 3, 0, 0, 0])
    with pytest.raises(ValueError):
        p.build_media_payload(memory=7)
    assert p.media_reply_is_error(b"\x55\x55\x55\x55")


# -- domus -------------------------------------------------------------------


def test_domus_manual_temperature_examples():
    # manual: +23.50 C -> 0x092E ; -23.50 C -> 0xF6D2
    assert p._centi(23.5) == (0x09, 0x2E)
    assert p._centi(-23.5) == (0xF6, 0xD2)
    assert p._s16(0xF6, 0xD2) == -2350


def test_domus_decode_and_write():
    raw = bytes([0x09, 0x2E, 55, 0x03, 0x39, 0x08, 0x34, 1, 0xF6, 0xD2, 0, 0, 1, 0, 0, 1])
    d = p.decode_domus(raw)
    assert d.room_temp == 23.5 and d.humidity == 55 and d.dew_point == 8.25
    assert d.setpoint == 21.0 and d.heating is True and d.temp1 == -23.5
    assert d.outputs == (True, False, False, True)

    w = p.build_domus_write_payload(setpoint=21.5)
    assert len(w) == 18 and w[0] == 0b01100000 and w[1] == 0
    assert (w[2 + 5] << 8) | w[2 + 6] == 2150
    assert p.build_domus_query_payload() == bytes(18)


def test_domus_write_flags_follow_the_manual():
    """WriteFLAG_H bit i enables data byte i, WriteFLAG_L bit i enables data byte 8+i (p. 24)."""
    expected = {
        "room_temp": (0b00000011, 0, 0),  # Room Temp. H, L
        "humidity": (0b00000100, 0, 2),
        "dew_point": (0b00011000, 0, 3),  # DewPoint H, L
        "setpoint": (0b01100000, 0, 5),  # Room SetPoint H, L
        "temp1": (0, 0b00000011, 8),
        "temp2": (0, 0b00001100, 10),
    }
    for name, (flag_h, flag_l, offset) in expected.items():
        w = p.build_domus_write_payload(**{name: 21.5 if name != "humidity" else 55})
        assert len(w) == 18, name
        assert (w[0], w[1]) == (flag_h, flag_l), name
        size = 1 if name == "humidity" else 2
        assert sum(1 for b in w[2:] if b) <= size  # only the flagged bytes are filled
        if name == "humidity":
            assert w[2 + offset] == 55
        else:
            assert (w[2 + offset] << 8) | w[2 + offset + 1] == 2150


def test_domus_write_several_fields_and_negative_temperatures():
    w = p.build_domus_write_payload(room_temp=-23.5, humidity=40, temp2=30.0)
    assert (w[0], w[1]) == (0b00000111, 0b00001100)
    assert (w[2], w[3]) == (0xF6, 0xD2)  # -23.50 C, manual example
    assert w[2 + 2] == 40
    assert (w[2 + 10] << 8) | w[2 + 11] == 3000
    assert p.build_domus_write_payload() == bytes(18)


def test_domus_write_rejects_out_of_range_values():
    for kwargs in ({"humidity": 101}, {"humidity": -1}, {"room_temp": 400}, {"temp1": -400}):
        try:
            p.build_domus_write_payload(**kwargs)
        except ValueError:
            continue
        raise AssertionError(f"{kwargs} should be rejected")


def test_domus_write_heating_and_outputs_flags():
    """Status On/Off is WriteFLAG_H bit 7 (data byte 7); On/Off 1-4 are WriteFLAG_L bits 4-7
    (data bytes 12-15), see p. 24."""
    w = p.build_domus_write_payload(heating=True)
    assert (w[0], w[1]) == (0b10000000, 0) and w[2 + 7] == 1
    for n, bit in zip((1, 2, 3, 4), (4, 5, 6, 7)):
        w = p.build_domus_write_payload(**{f"out{n}": True})
        assert (w[0], w[1]) == (0, 1 << bit), n
        assert w[2 + 11 + n] == 1 and sum(w[2:]) == 1
    # False is written too (flag set, byte 0): it switches the output off
    w = p.build_domus_write_payload(out2=False, heating=False)
    assert (w[0], w[1]) == (0b10000000, 0b00100000) and sum(w[2:]) == 0


# -- gp string / weather -----------------------------------------------------


def test_gp_string():
    pl = p.build_gp_string_payload(1, "Ciao")
    assert pl == bytes([1, 0, 4]) + b"Ciao"
    assert len(p.build_gp_string_payload(1, "x" * 100)) == 3 + 40


def test_weather_payload():
    pl = p.build_weather_payload(
        NOW, icon=p.WeatherIcon.RAIN, temperature=-1.5, humidity=80, pressure=1013
    )
    assert len(pl) == 17
    assert pl[0] == 0b11111111 and pl[1] == 0b00000111
    assert pl[2:7] == bytes([18, 30, 11, 12, 26])
    assert pl[7] == 3
    assert (pl[8] << 8 | pl[9]) == 0x10000 - 150
    assert pl[10] == 80 and (pl[11] << 8 | pl[12]) == 1013
    only_time = p.build_weather_payload(NOW)
    assert only_time[0] == 0b00011111 and only_time[1] == 0
