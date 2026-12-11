"""Byte transports for a VivaNET bus: local serial port or TCP gateway."""

from __future__ import annotations

import asyncio
import contextlib
from abc import ABC, abstractmethod

BAUDRATE = 57600


class TransportError(Exception):
    """Cannot open, read or write the underlying link."""


class Transport(ABC):
    """Minimal async byte pipe."""

    @abstractmethod
    async def open(self) -> None: ...

    @abstractmethod
    async def close(self) -> None: ...

    @abstractmethod
    async def write(self, data: bytes) -> None: ...

    @abstractmethod
    async def read(self, timeout: float) -> bytes:
        """Return available bytes, or ``b""`` if nothing arrived in ``timeout``."""

    @property
    @abstractmethod
    def is_open(self) -> bool: ...

    @property
    @abstractmethod
    def description(self) -> str: ...

    async def drain_input(self) -> None:
        """Discard anything already received (echo, late replies, noise)."""
        while await self.read(0.002):
            pass


class _StreamTransport(Transport):
    def __init__(self) -> None:
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None

    @property
    def is_open(self) -> bool:
        return self._writer is not None and not self._writer.is_closing()

    async def close(self) -> None:
        writer, self._reader, self._writer = self._writer, None, None
        if writer is not None:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()

    async def write(self, data: bytes) -> None:
        if not self.is_open or self._writer is None:
            raise TransportError("link is not open")
        try:
            self._writer.write(data)
            await self._writer.drain()
        except (OSError, ConnectionError) as err:
            raise TransportError(str(err)) from err

    async def read(self, timeout: float) -> bytes:
        if not self.is_open or self._reader is None:
            raise TransportError("link is not open")
        try:
            data = await asyncio.wait_for(self._reader.read(512), timeout)
        except TimeoutError:
            return b""
        except (OSError, ConnectionError) as err:
            raise TransportError(str(err)) from err
        if not data:  # EOF: the peer closed the connection
            raise TransportError("connection closed by peer")
        return data


class SerialTransport(_StreamTransport):
    """Local serial port (USB-RS485 adapter), 57600 8N1."""

    def __init__(self, port: str) -> None:
        super().__init__()
        self._port = port

    @property
    def description(self) -> str:
        return f"serial:{self._port}"

    async def open(self) -> None:
        import serial_asyncio_fast  # noqa: PLC0415 - optional at import time

        try:
            self._reader, self._writer = await serial_asyncio_fast.open_serial_connection(
                url=self._port,
                baudrate=BAUDRATE,
                bytesize=8,
                parity="N",
                stopbits=1,
            )
        except Exception as err:  # serial.SerialException, OSError, ...
            raise TransportError(f"cannot open {self._port}: {err}") from err


class TcpTransport(_StreamTransport):
    """RS485 <-> Ethernet gateway in transparent TCP mode."""

    def __init__(self, host: str, port: int, connect_timeout: float = 5.0) -> None:
        super().__init__()
        self._host = host
        self._port = port
        self._connect_timeout = connect_timeout

    @property
    def description(self) -> str:
        return f"tcp:{self._host}:{self._port}"

    async def open(self) -> None:
        try:
            self._reader, self._writer = await asyncio.wait_for(
                asyncio.open_connection(self._host, self._port), self._connect_timeout
            )
        except (OSError, TimeoutError) as err:
            raise TransportError(f"cannot connect to {self._host}:{self._port}: {err}") from err
