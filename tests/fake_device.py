"""A fake RS485 line with simulated FREENET MK3 slaves, for tests."""

from __future__ import annotations

import asyncio
from datetime import datetime

from vivanet_lib import protocol as p
from vivanet_lib.transport import Transport, TransportError


class FakeSlave:
    def __init__(self, address: int) -> None:
        self.address = address
        self.power = False
        self.volume = 20
        self.muted = False
        self.high = 10
        self.low = 10
        self.mid = 10
        self.source = 1
        self.fm_raw = 125  # 100.0 MHz
        #: like the real devices: a WRITE is answered with the state from before it
        self.stale_write_reply = False
        #: the 16 data bytes of the Domus command; the device measures nothing itself, so
        #: everything is 0 until the master writes it (only the set point has a default)
        self.domus = bytearray(16)
        self.setpoint = 21.5
        self.station = "RADIO X "
        self.album = "ALBUM".ljust(13)
        self.track = "TRACK".ljust(13)

    def status_payload(self) -> bytes:
        return bytes(
            [
                1 if self.power else 0,
                p.volume_byte(self.volume, self.muted),
                self.high,
                self.low,
                self.source,
                0,
                0,
                0,
                0,
                self.fm_raw,
                self.mid,
                0b101,
                0,
                0,
                0,
                0,
            ]
        )

    def handle(self, frame: p.Frame) -> tuple[int, bytes] | None:
        cmd, pl = frame.base_cmd, frame.payload
        if cmd == p.CMD_QUERY:
            return cmd, self.status_payload()
        if cmd == p.CMD_WRITE:
            before = self.status_payload()
            flag_h, flag_l = pl[0], pl[1]
            if flag_l & 1:
                self.power = bool(pl[2])
            if flag_l & 2:
                self.volume, self.muted = pl[3] & 0x7F, bool(pl[3] & 0x80)
            if flag_l & 4:
                self.high = pl[4]
            if flag_l & 8:
                self.low = pl[5]
            if flag_l & 16:
                self.source = pl[6]
            if flag_h & 2:
                self.fm_raw = pl[11]
            if flag_h & 4:
                self.mid = pl[12]
            return cmd, before if self.stale_write_reply else self.status_payload()
        if cmd == p.CMD_STRING_REQUEST:
            kind = pl[2]
            text = {1: self.station, 2: self.album, 3: self.track}.get(kind)
            return cmd, (text or "REQ.ERROR").encode()
        if cmd == p.CMD_MEDIA_CONTROL:
            return cmd, bytes([0x80 | b if b else 0 for b in pl[2:6]])
        if cmd == p.CMD_DOMUS:
            flags = pl[0:2]
            data = pl[2:18]
            for i in range(16):
                if flags[i // 8] & (1 << (i % 8)):
                    self.domus[i] = data[i]
            return cmd, self.domus_payload()
        return None

    @property
    def setpoint(self) -> float:
        raw = (self.domus[5] << 8) | self.domus[6]
        return (raw - 0x10000 if raw & 0x8000 else raw) / 100

    @setpoint.setter
    def setpoint(self, value: float) -> None:
        raw = round(value * 100) & 0xFFFF
        self.domus[5], self.domus[6] = raw >> 8, raw & 0xFF

    def domus_value(self, offset: int, size: int = 2) -> float:
        if size == 1:
            return self.domus[offset]
        raw = (self.domus[offset] << 8) | self.domus[offset + 1]
        return (raw - 0x10000 if raw & 0x8000 else raw) / 100

    def domus_payload(self) -> bytes:
        return bytes(self.domus)


class FakeBus(Transport):
    """Master-side transport wired to simulated slaves."""

    def __init__(self, version: int, slaves: list[FakeSlave], server: int = 0) -> None:
        self.version = version
        self.slaves = {s.address: s for s in slaves}
        self.server = server
        self._rx: asyncio.Queue[bytes] = asyncio.Queue()
        self._open = False
        self.sent: list[p.Frame] = []
        self.drop_next = 0  # swallow this many requests (simulate loss)
        self.noise_before_reply = b""
        self.echo = False
        self._parser = p.FrameParser(version)
        self.opens = 0
        self.offline = False  # simulate an unreachable port / gateway
        #: the library is imported under two names in the tests (vivanet_lib and
        #: custom_components.vivanet): the integration tests set the matching error class
        self.error_cls: type[Exception] = TransportError

    async def open(self) -> None:
        if self.offline:
            raise self.error_cls("cannot connect to fake gateway: connection refused")
        self._open = True
        self.opens += 1

    async def close(self) -> None:
        self._open = False

    @property
    def is_open(self) -> bool:
        return self._open

    @property
    def description(self) -> str:
        return "fake"

    async def write(self, data: bytes) -> None:
        if self.offline:
            self._open = False
            raise self.error_cls("link is not open")
        if self.echo:
            await self._rx.put(data)
        for frame in self._parser.feed(data):
            self.sent.append(frame)
            if self.drop_next:
                self.drop_next -= 1
                continue
            if frame.is_broadcast:
                for slave in self.slaves.values():
                    slave.handle(frame)
                continue
            slave = self.slaves.get(frame.dest & 0x7F)
            if slave is None or not frame.response_requested:
                continue
            result = slave.handle(frame)
            if result is None:
                continue
            cmd, payload = result
            reply = p.Frame(
                dest=frame.sender, sender=slave.address, cmd=cmd | p.REPLY_FLAG, payload=payload
            ).encode(self.version)
            await self._rx.put(self.noise_before_reply + reply)

    async def read(self, timeout: float) -> bytes:
        try:
            return await asyncio.wait_for(self._rx.get(), timeout)
        except TimeoutError:
            return b""


NOW = datetime(2026, 12, 11, 18, 30)
