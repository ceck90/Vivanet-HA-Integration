"""VivaNET bus protocol: frames, checksums and payload codecs.

Pure Python, no I/O and no Home Assistant imports, so it can be unit tested
on its own.  Reference: "VivaNET Bus v2.0 & v3.0 - rel 3.00 20/09/2022"
(Vivaldi s.r.l.), FREENET MK3 / FREESource MK3.

Frame layout (all bytes)::

    [0] destination address (bit 7 = broadcast flag, bits 6:0 = address)
    [1] bits 7:6 retry flags | bit 5 response requested | bits 4:0 length H
    [2] length L
    [3] sender address
    [4] command (replies: command | 0x80)
    [5 .. 5+n-1] payload (n bytes)
    [5+n] checksum over bytes [0 .. 5+n-1]

"Length" counts the bytes that follow it: sender + command + payload +
checksum, i.e. ``n + 3``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import IntEnum

# --------------------------------------------------------------------------
# Constants
# --------------------------------------------------------------------------

CMD_QUERY = 0x01
CMD_WRITE = 0x02
CMD_STRING_REQUEST = 0x03
CMD_MEDIA_CONTROL = 0x04
CMD_DOMUS = 0x05
CMD_GP_STRING = 0x06
CMD_WEATHER = 0x11
CMD_FAST_CONFIG = 0x12
CMD_CA48_PRESENTATION = 0x1F
CMD_CA48_TIME_DATE = 0x20

REPLY_FLAG = 0x80
BROADCAST_FLAG = 0x80
#: "Add. 254" in the document: broadcast flag + address 0x7E.
BROADCAST_ADDRESS = 0xFE

HEADER_LEN = 5
MAX_FRAME_LEN = 320  # sanity bound used when re-synchronising on a stream

VERSION_1 = 1
VERSION_2 = 2
VERSION_3 = 3

STRING_TYPE_STATION = 0x01
STRING_TYPE_ALBUM = 0x02
STRING_TYPE_TRACK = 0x03
STRING_LENGTHS = {
    STRING_TYPE_STATION: 8,
    STRING_TYPE_ALBUM: 13,
    STRING_TYPE_TRACK: 13,
}

#: Source channel numbers (document section 4).  Reserved ids are omitted.
SOURCES: dict[int, str] = {
    1: "FM Radio",
    2: "CA20/21 Input 1",
    3: "CA20/21 Input 2",
    4: "CA20/21 Input 3",
    5: "CA20/21 Input 4",
    6: "CA20/21 Input 5",
    7: "CA20/21 Input 6",
    8: "CA20/21 MP3",
    9: "AUX 1",
    10: "Bus Mic Call",
    11: "USB MP3",
    12: "Mic Input",
    13: "Mic Output",
    14: "Bluetooth",
    15: "AUX 2",
    18: "DAB/DAB+ Radio",
}
#: inputs of the CA20/21 matrix, no longer used: shown if a device reports one, never offered
CA20_SOURCES = frozenset(range(2, 9))
FREE_MK4_HIDDEN_SOURCES = frozenset({10, 11, 12, 13})
RADIO_SOURCES = frozenset({1, 18})
PLAYER_SOURCES = frozenset({11, 14})

#: GP string priorities / special targets (document section 13).
GP_PRIO_CLEAR = 0
GP_PRIO_STANDBY = 1
GP_PRIO_MAX = 10


class WeatherIcon(IntEnum):
    NO_ICON = 0
    CLEAR_DAY = 1
    CLEAR_NIGHT = 2
    RAIN = 3
    SNOW = 4
    SLEET = 5
    WIND = 6
    FOG = 7
    CLOUDY = 8
    PARTLY_CLOUDY_DAY = 9
    PARTLY_CLOUDY_NIGHT = 10


class ProtocolError(Exception):
    """Malformed frame or payload."""


# --------------------------------------------------------------------------
# Checksums
# --------------------------------------------------------------------------


def _crc8(data: bytes, seed: int) -> int:
    """Reflected CRC-8, polynomial 0x8C (Dallas/Maxim), custom seed."""
    crc = seed
    for byte in data:
        extract = byte
        for _ in range(8):
            mix = (crc ^ extract) & 0x01
            crc >>= 1
            if mix:
                crc ^= 0x8C
            extract >>= 1
    return crc


def checksum(version: int, data: bytes) -> int:
    """Checksum of ``data`` (every frame byte before the checksum)."""
    if version == VERSION_1:
        crc = 0x55
        for byte in data:
            crc ^= byte
        return crc
    if version == VERSION_2:
        return _crc8(data, 0x00)
    if version == VERSION_3:
        return _crc8(data, 0x59)
    raise ValueError(f"unknown VivaNET protocol version {version}")


# --------------------------------------------------------------------------
# Frames
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Frame:
    """A decoded frame (or one about to be encoded)."""

    dest: int  # raw byte 0, including the broadcast flag
    sender: int
    cmd: int
    payload: bytes = b""
    retry_flags: int = 0
    response_requested: bool = False

    @property
    def is_reply(self) -> bool:
        return bool(self.cmd & REPLY_FLAG)

    @property
    def base_cmd(self) -> int:
        return self.cmd & ~REPLY_FLAG & 0xFF

    @property
    def is_broadcast(self) -> bool:
        return bool(self.dest & BROADCAST_FLAG)

    def encode(self, version: int) -> bytes:
        length = len(self.payload) + 3
        if length > 0x1FFF:
            raise ProtocolError("payload too long")
        byte1 = (
            ((self.retry_flags & 0x03) << 6)
            | (0x20 if self.response_requested else 0)
            | ((length >> 8) & 0x1F)
        )
        body = bytes([self.dest & 0xFF, byte1, length & 0xFF, self.sender & 0xFF, self.cmd & 0xFF])
        body += self.payload
        return body + bytes([checksum(version, body)])


class FrameParser:
    """Incremental parser that re-synchronises on corrupted streams."""

    def __init__(self, version: int) -> None:
        self.version = version
        self._buf = bytearray()

    def reset(self) -> None:
        self._buf.clear()

    def feed(self, data: bytes) -> list[Frame]:
        self._buf += data
        frames: list[Frame] = []
        buf = self._buf
        while len(buf) >= HEADER_LEN + 1:
            length = ((buf[1] & 0x1F) << 8) | buf[2]
            total = 3 + length
            if length < 3 or total > MAX_FRAME_LEN:
                del buf[0]
                continue
            if len(buf) < total:
                break
            if checksum(self.version, bytes(buf[: total - 1])) != buf[total - 1]:
                del buf[0]
                continue
            frames.append(
                Frame(
                    dest=buf[0],
                    sender=buf[3],
                    cmd=buf[4],
                    payload=bytes(buf[HEADER_LEN : total - 1]),
                    retry_flags=(buf[1] >> 6) & 0x03,
                    response_requested=bool(buf[1] & 0x20),
                )
            )
            del buf[:total]
        return frames


# --------------------------------------------------------------------------
# QUERY / WRITE  (cmd 0x01 / 0x02)
# --------------------------------------------------------------------------


def _time_bytes(now: datetime) -> bytes:
    return bytes([now.hour, now.minute, now.day, now.month, now.year % 100])


def build_query_payload(now: datetime, album: int = 0, track: int = 0) -> bytes:
    """9-byte QUERY payload: mask H/L (reserved), server time/date, album, track."""
    return bytes([0, 0]) + _time_bytes(now) + bytes([album & 0xFF, track & 0xFF])


@dataclass(frozen=True)
class DeviceStatus:
    """Decoded 16-byte reply of QUERY and WRITE."""

    power: bool
    volume: int  # 0..50
    muted: bool
    high_tone: int  # 0..20 (10 = 0 dB)
    low_tone: int
    mid_tone: int
    source: int
    fm_raw: int  # 0..205
    inputs: tuple[bool, bool, bool]  # OC1, OC2, OC3/IL (True = shorted to GND)
    call_dest: int
    call_flags: int  # 16 bit, ID1 = bit 0

    @property
    def fm_mhz(self) -> float:
        return (875 + self.fm_raw) / 10

    @property
    def source_name(self) -> str | None:
        return SOURCES.get(self.source)


def decode_status(payload: bytes) -> DeviceStatus:
    if len(payload) != 16:
        raise ProtocolError(f"status payload must be 16 bytes, got {len(payload)}")
    oc = payload[11]
    return DeviceStatus(
        power=bool(payload[0] & 0x01),
        volume=payload[1] & 0x7F,
        muted=bool(payload[1] & 0x80),
        high_tone=payload[2],
        low_tone=payload[3],
        source=payload[4],
        mid_tone=payload[10],
        fm_raw=payload[9],
        inputs=(bool(oc & 1), bool(oc & 2), bool(oc & 4)),
        call_dest=payload[13],
        call_flags=(payload[14] << 8) | payload[15],
    )


def volume_byte(volume: int, muted: bool) -> int:
    return (0x80 if muted else 0) | (max(0, min(50, volume)) & 0x7F)


def fm_mhz_to_raw(mhz: float) -> int:
    raw = round(mhz * 10) - 875
    if not 0 <= raw <= 205:
        raise ValueError("FM frequency out of range (87.5 - 108.0 MHz)")
    return raw


def build_write_payload(
    now: datetime,
    *,
    power: bool | None = None,
    volume_with_mute: int | None = None,
    high_tone: int | None = None,
    low_tone: int | None = None,
    mid_tone: int | None = None,
    source: int | None = None,
    fm_raw: int | None = None,
) -> bytes:
    """27-byte WRITE payload.  Only the fields passed are flagged for writing."""
    flag_h = 0
    flag_l = 0
    p = bytearray(27)
    if power is not None:
        flag_l |= 1 << 0
        p[2] = 1 if power else 0
    if volume_with_mute is not None:
        flag_l |= 1 << 1
        p[3] = volume_with_mute & 0xFF
    if high_tone is not None:
        flag_l |= 1 << 2
        p[4] = max(0, min(20, high_tone))
    if low_tone is not None:
        flag_l |= 1 << 3
        p[5] = max(0, min(20, low_tone))
    if source is not None:
        flag_l |= 1 << 4
        p[6] = source
    if fm_raw is not None:
        flag_h |= 1 << 1
        p[11] = max(0, min(205, fm_raw))
    if mid_tone is not None:
        flag_h |= 1 << 2
        p[12] = max(0, min(20, mid_tone))
    p[0] = flag_h
    p[1] = flag_l
    p[20:25] = _time_bytes(now)
    return bytes(p)


# --------------------------------------------------------------------------
# STRING REQUEST  (cmd 0x03)
# --------------------------------------------------------------------------


def build_string_request_payload(string_type: int) -> bytes:
    p = bytearray(9)
    p[2] = string_type
    return bytes(p)


def decode_string(payload: bytes) -> str:
    text = payload.decode("latin-1", errors="replace").strip(" \x00")
    if text == "REQ.ERROR":
        raise ProtocolError("device rejected the string request")
    return text


# --------------------------------------------------------------------------
# MEDIA PLAYER CONTROL  (cmd 0x04)
# --------------------------------------------------------------------------

NEXT = 0x01
PREVIOUS = 0x02
PLAY = 0x01
PAUSE = 0x02
SEEK_PREV = 0x01
SEEK_NEXT = 0x02


def build_media_payload(
    *,
    album: int = 0,
    track: int = 0,
    play_pause: int = 0,
    memory: int = 0,
    seek: int = 0,
) -> bytes:
    """9-byte payload.  Each control byte is 0 (no action) or a command code."""
    if not 0 <= memory <= 6:
        raise ValueError("radio memory must be 0..6")
    return bytes([0, 0, album, track, play_pause, memory, seek, 0, 0])


def media_reply_is_error(payload: bytes) -> bool:
    return payload == b"\x55\x55\x55\x55"


# --------------------------------------------------------------------------
# DOMUS  (cmd 0x05, protocol V3 only)
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class DomusStatus:
    room_temp: float
    humidity: int
    dew_point: float
    setpoint: float
    heating: bool
    temp1: float
    temp2: float
    outputs: tuple[bool, bool, bool, bool]


def _s16(high: int, low: int) -> int:
    value = (high << 8) | low
    return value - 0x10000 if value & 0x8000 else value


def _centi(value: float) -> tuple[int, int]:
    raw = round(value * 100) & 0xFFFF
    return raw >> 8, raw & 0xFF


def build_domus_query_payload() -> bytes:
    """Read everything: both write-flag bytes 0 and an all-zero payload."""
    return bytes(2 + 16)


#: Domus fields the master can write: name -> (first byte in the 16 byte payload, size, kind).
#: Write flags (PDF p. 24): WriteFLAG_H bit i enables data byte i (0-7), WriteFLAG_L bit i
#: enables data byte 8+i. Temperatures are signed 16 bit, °C x 100; humidity is 0-100 %.
DOMUS_WRITABLE: dict[str, tuple[int, int, str]] = {
    "room_temp": (0, 2, "temp"),
    "humidity": (2, 1, "percent"),
    "dew_point": (3, 2, "temp"),
    "setpoint": (5, 2, "temp"),
    "temp1": (8, 2, "temp"),
    "temp2": (10, 2, "temp"),
    "heating": (7, 1, "onoff"),
    "out1": (12, 1, "onoff"),
    "out2": (13, 1, "onoff"),
    "out3": (14, 1, "onoff"),
    "out4": (15, 1, "onoff"),
}


def build_domus_write_payload(
    *,
    setpoint: float | None = None,
    room_temp: float | None = None,
    humidity: float | None = None,
    dew_point: float | None = None,
    temp1: float | None = None,
    temp2: float | None = None,
    heating: bool | None = None,
    out1: bool | None = None,
    out2: bool | None = None,
    out3: bool | None = None,
    out4: bool | None = None,
) -> bytes:
    """2 write-flag bytes + 16 data bytes; only the given fields are flagged for writing.

    ``heating`` and ``out1``..``out4`` are On/Off (the protocol document calls the first one
    "read-only" in the text but defines its write flag; the spare outputs are plain On/Off).
    """
    values = {
        "setpoint": setpoint,
        "room_temp": room_temp,
        "humidity": humidity,
        "dew_point": dew_point,
        "temp1": temp1,
        "temp2": temp2,
        "heating": heating,
        "out1": out1,
        "out2": out2,
        "out3": out3,
        "out4": out4,
    }
    flags = bytearray(2)
    data = bytearray(16)
    for name, value in values.items():
        if value is None:
            continue
        offset, size, kind = DOMUS_WRITABLE[name]
        if kind == "onoff":
            data[offset] = 1 if value else 0
        elif kind == "percent":
            if not 0 <= value <= 100:
                raise ValueError(f"{name} must be 0..100 %")
            data[offset] = round(value)
        else:
            if not -327.68 <= value <= 327.67:
                raise ValueError(f"{name} must be -327.68..327.67 °C")
            data[offset], data[offset + 1] = _centi(value)
        for index in range(offset, offset + size):
            flags[index // 8] |= 1 << (index % 8)
    return bytes(flags) + bytes(data)


def decode_domus(payload: bytes) -> DomusStatus:
    if len(payload) != 16:
        raise ProtocolError(f"domus payload must be 16 bytes, got {len(payload)}")
    return DomusStatus(
        room_temp=_s16(payload[0], payload[1]) / 100,
        humidity=payload[2],
        dew_point=_s16(payload[3], payload[4]) / 100,
        setpoint=_s16(payload[5], payload[6]) / 100,
        heating=bool(payload[7]),
        temp1=_s16(payload[8], payload[9]) / 100,
        temp2=_s16(payload[10], payload[11]) / 100,
        outputs=(
            bool(payload[12]),
            bool(payload[13]),
            bool(payload[14]),
            bool(payload[15]),
        ),
    )


# --------------------------------------------------------------------------
# GENERAL PURPOSE STRING  (cmd 0x06, write only, V3)
# --------------------------------------------------------------------------

GP_STRING_MAX = 40


def build_gp_string_payload(priority: int, text: str) -> bytes:
    data = text.encode("latin-1", errors="replace")[:GP_STRING_MAX]
    return bytes([priority & 0xFF, len(data) >> 8, len(data) & 0xFF]) + data


# --------------------------------------------------------------------------
# WEATHER  (cmd 0x11, broadcast to address 254, V3)
# --------------------------------------------------------------------------


def build_weather_payload(
    now: datetime,
    *,
    icon: int | None = None,
    temperature: float | None = None,
    humidity: int | None = None,
    pressure: int | None = None,
) -> bytes:
    """Write flags H/L + 15 payload bytes.  Missing values are not flagged."""
    flag_h = 0b00011111  # time and date are always sent
    flag_l = 0
    p = bytearray(2 + 15)
    p[2:7] = _time_bytes(now)
    if icon is not None:
        flag_h |= 1 << 5
        p[7] = int(icon)
    if temperature is not None:
        flag_h |= (1 << 6) | (1 << 7)
        p[8], p[9] = _centi(temperature)
    if humidity is not None:
        flag_l |= 1 << 0
        p[10] = max(0, min(100, int(humidity)))
    if pressure is not None:
        flag_l |= (1 << 1) | (1 << 2)
        raw = max(0, min(0xFFFF, int(pressure)))
        p[11], p[12] = raw >> 8, raw & 0xFF
    p[0] = flag_h
    p[1] = flag_l
    return bytes(p)
