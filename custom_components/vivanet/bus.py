"""Master side of a VivaNET bus: one request at a time, retries, high level API."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from . import protocol as p
from .transport import Transport, TransportError

_LOGGER = logging.getLogger(__name__)


class VivaNetError(Exception):
    """Base error."""


class BusConnectionError(VivaNetError):
    """The serial port / TCP link is down."""


class BusTimeout(VivaNetError):
    """The device did not answer."""


@dataclass
class BusStats:
    """Counters of the master side of the bus, since the integration was loaded."""

    requests: int = 0  # frames sent that expect a reply
    replies: int = 0
    retries: int = 0  # extra attempts after a missing reply
    timeouts: int = 0  # requests given up after the last attempt
    link_errors: int = 0  # serial / TCP link failures
    last_error: str | None = None
    last_error_at: datetime | None = None
    last_ok_at: datetime | None = None  # last valid reply from any device


class VivaNetBus:
    """Home Assistant acts as the (only) master of the bus."""

    def __init__(
        self,
        transport: Transport,
        version: int = p.VERSION_3,
        server_address: int = 0,
        timeout: float = 0.3,
        retries: int = 2,
        clock: Callable[[], datetime] = datetime.now,
    ) -> None:
        self._clock = clock
        self.transport = transport
        self.version = version
        self.server_address = server_address
        self.timeout = timeout
        self.retries = retries
        self._parser = p.FrameParser(version)
        self._lock = asyncio.Lock()
        self.stats = BusStats()

    # -- link management -------------------------------------------------

    async def connect(self) -> None:
        try:
            await self.transport.open()
        except TransportError as err:
            self.stats.link_errors += 1
            self._record_error(str(err))
            raise BusConnectionError(str(err)) from err

    async def close(self) -> None:
        await self.transport.close()

    @property
    def link_up(self) -> bool:
        """True while the serial port / TCP connection is open."""
        return self.transport.is_open

    def _record_error(self, message: str) -> None:
        self.stats.last_error = message
        self.stats.last_error_at = datetime.now(UTC)

    # -- raw transaction ---------------------------------------------------

    async def request(
        self,
        address: int,
        cmd: int,
        payload: bytes,
        *,
        expect_reply: bool = True,
        timeout: float | None = None,
        retries: int | None = None,
        probe: bool = False,
    ) -> p.Frame | None:
        """Send one frame and (optionally) wait for the matching reply.

        ``probe`` marks a discovery attempt: a missing reply is expected there, so it is
        not counted as a timeout.
        """
        timeout = self.timeout if timeout is None else timeout
        attempts = 1 + (self.retries if retries is None else retries)
        frame = p.Frame(
            dest=address,
            sender=self.server_address,
            cmd=cmd,
            payload=payload,
            response_requested=expect_reply,
        )
        raw = frame.encode(self.version)
        stats = self.stats
        if expect_reply and not probe:
            stats.requests += 1

        async with self._lock:
            try:
                if not self.transport.is_open:
                    await self.transport.open()
                for attempt in range(1, attempts + 1):
                    await self.transport.drain_input()
                    self._parser.reset()
                    _LOGGER.debug("TX %s", raw.hex(" "))
                    await self.transport.write(raw)
                    if not expect_reply:
                        # leave the line quiet for a moment before the next frame
                        await asyncio.sleep(0.01)
                        return None
                    reply = await self._wait_reply(address, cmd, timeout)
                    if reply is not None:
                        stats.replies += 1
                        stats.last_ok_at = datetime.now(UTC)
                        return reply
                    if attempt < attempts and not probe:
                        stats.retries += 1
                    _LOGGER.debug(
                        "no reply from %s to cmd 0x%02X (attempt %s/%s)",
                        address,
                        cmd,
                        attempt,
                        attempts,
                    )
            except TransportError as err:
                await self.transport.close()
                stats.link_errors += 1
                self._record_error(str(err))
                raise BusConnectionError(str(err)) from err
        message = f"device {address} did not answer command 0x{cmd:02X}"
        if not probe:
            stats.timeouts += 1
            self._record_error(message)
        raise BusTimeout(message)

    async def _wait_reply(self, address: int, cmd: int, timeout: float) -> p.Frame | None:
        deadline = time.monotonic() + timeout
        while (remaining := deadline - time.monotonic()) > 0:
            data = await self.transport.read(remaining)
            if not data:
                continue
            _LOGGER.debug("RX %s", data.hex(" "))
            for frame in self._parser.feed(data):
                if (
                    frame.is_reply
                    and frame.cmd == (cmd | p.REPLY_FLAG)
                    and frame.sender == (address & 0x7F)
                    and (frame.dest & 0x7F) == (self.server_address & 0x7F)
                ):
                    return frame
                _LOGGER.debug("ignoring frame %s", frame)
        return None

    # -- high level API ----------------------------------------------------

    async def query(
        self,
        address: int,
        *,
        timeout: float | None = None,
        retries: int | None = None,
        probe: bool = False,
    ) -> p.DeviceStatus:
        reply = await self.request(
            address,
            p.CMD_QUERY,
            p.build_query_payload(self._clock()),
            timeout=timeout,
            retries=retries,
            probe=probe,
        )
        assert reply is not None
        return self._status(reply)

    async def write(self, address: int, **fields: object) -> p.DeviceStatus:
        """Write the given fields; see :func:`protocol.build_write_payload`."""
        reply = await self.request(
            address,
            p.CMD_WRITE,
            p.build_write_payload(self._clock(), **fields),  # type: ignore[arg-type]
        )
        assert reply is not None
        return self._status(reply)

    async def broadcast_write(self, **fields: object) -> None:
        """WRITE to every device at once (broadcast flag, no reply)."""
        await self.request(
            p.BROADCAST_ADDRESS,
            p.CMD_WRITE,
            p.build_write_payload(self._clock(), **fields),  # type: ignore[arg-type]
            expect_reply=False,
        )

    async def get_string(self, address: int, string_type: int) -> str:
        reply = await self.request(
            address, p.CMD_STRING_REQUEST, p.build_string_request_payload(string_type)
        )
        assert reply is not None
        try:
            return p.decode_string(reply.payload)
        except p.ProtocolError as err:
            raise VivaNetError(str(err)) from err

    async def media(self, address: int, **controls: int) -> None:
        reply = await self.request(address, p.CMD_MEDIA_CONTROL, p.build_media_payload(**controls))
        assert reply is not None
        if p.media_reply_is_error(reply.payload):
            raise VivaNetError("device rejected the media control command")

    async def domus_query(self, address: int) -> p.DomusStatus:
        reply = await self.request(address, p.CMD_DOMUS, p.build_domus_query_payload())
        assert reply is not None
        try:
            return p.decode_domus(reply.payload)
        except p.ProtocolError as err:
            raise VivaNetError(str(err)) from err

    async def domus_write(self, address: int, **values: float | bool) -> p.DomusStatus:
        """Write Domus fields (see :data:`protocol.DOMUS_WRITABLE`); returns the new status."""
        reply = await self.request(
            address, p.CMD_DOMUS, p.build_domus_write_payload(**values)  # type: ignore[arg-type]
        )
        assert reply is not None
        try:
            return p.decode_domus(reply.payload)
        except p.ProtocolError as err:
            raise VivaNetError(str(err)) from err

    async def domus_set_setpoint(self, address: int, celsius: float) -> p.DomusStatus:
        return await self.domus_write(address, setpoint=celsius)

    async def send_message(self, address: int, priority: int, text: str) -> None:
        """General purpose string (no reply)."""
        await self.request(
            address, p.CMD_GP_STRING, p.build_gp_string_payload(priority, text), expect_reply=False
        )

    async def broadcast_weather(self, now: datetime, **values: object) -> None:
        """Weather info to every device (address 254, no reply)."""
        await self.request(
            p.BROADCAST_ADDRESS,
            p.CMD_WEATHER,
            p.build_weather_payload(now, **values),  # type: ignore[arg-type]
            expect_reply=False,
        )

    def _status(self, reply: p.Frame) -> p.DeviceStatus:
        try:
            return p.decode_status(reply.payload)
        except p.ProtocolError as err:
            raise VivaNetError(str(err)) from err
