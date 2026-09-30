"""ClamAV ``clamd`` INSTREAM adapter behind a typed scanner interface.

Only the operator-configured host and port are contacted. Bytes are streamed in
length-prefixed chunks with bounded connect, read and total deadlines. Every
transport, protocol or limit failure is an explicit *unavailable* outcome; nothing
here can turn an unscanned document into a clean one.
"""

from __future__ import annotations

import ipaddress
import os
import re
import socket
import struct
import time
from dataclasses import dataclass
from typing import BinaryIO, Protocol

from cpdi_contracts.documents import MAX_DOCUMENT_BYTES, ScanOutcome

_HOST = re.compile(
    r"^(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$"
)
_REPLY_LIMIT = 4096


class DocumentScanner(Protocol):
    def scan(self, reader: BinaryIO, size: int) -> ScanOutcome: ...


@dataclass(frozen=True, slots=True)
class ClamdSettings:
    host: str
    port: int
    connect_timeout: float = 5.0
    read_timeout: float = 60.0
    total_timeout: float = 120.0
    chunk_bytes: int = 64 * 1024
    max_stream_bytes: int = MAX_DOCUMENT_BYTES

    def __post_init__(self) -> None:
        try:
            ipaddress.ip_address(self.host)
        except ValueError:
            if not _HOST.fullmatch(self.host):
                raise ValueError("CLAMD_HOST_INVALID") from None
        if not 1 <= self.port <= 65535:
            raise ValueError("CLAMD_PORT_INVALID")
        if not (0 < self.connect_timeout <= 30 and 0 < self.read_timeout <= 300):
            raise ValueError("CLAMD_TIMEOUT_INVALID")
        if not 0 < self.total_timeout <= 600 or not 1024 <= self.chunk_bytes <= 1024 * 1024:
            raise ValueError("CLAMD_LIMIT_INVALID")


def _unavailable(code: str, *, retryable: bool) -> ScanOutcome:
    return ScanOutcome(outcome="unavailable", reason_code=code, retryable=retryable)


def _printable(value: str) -> str:
    return "".join(ch for ch in value if ch.isprintable())[:200]


class ClamdScanner:
    """Stateless per-call client; each scan opens and closes its own connection."""

    def __init__(self, settings: ClamdSettings, *, clock=time.monotonic) -> None:
        self.settings = settings
        self._clock = clock

    def _connect(self) -> socket.socket:
        connection = socket.create_connection(
            (self.settings.host, self.settings.port), timeout=self.settings.connect_timeout
        )
        connection.settimeout(self.settings.read_timeout)
        return connection

    def _reply(self, connection: socket.socket, deadline: float) -> str:
        data = bytearray()
        while b"\0" not in data:
            if self._clock() > deadline:
                raise TimeoutError
            chunk = connection.recv(512)
            if not chunk:
                break
            data.extend(chunk)
            if len(data) > _REPLY_LIMIT:
                raise ValueError("CLAMD_REPLY_TOO_LARGE")
        return bytes(data).split(b"\0", 1)[0].decode("utf-8", "replace").strip()

    def _command(self, command: bytes) -> str:
        deadline = self._clock() + self.settings.read_timeout
        with self._connect() as connection:
            connection.sendall(b"z" + command + b"\0")
            return self._reply(connection, deadline)

    def ping(self) -> bool:
        try:
            return self._command(b"PING") == "PONG"
        except (OSError, TimeoutError, ValueError):
            return False

    def version(self) -> str:
        try:
            reply = self._command(b"VERSION")
        except (OSError, TimeoutError, ValueError):
            return ""
        # "ClamAV 1.4.3/27777/Mon Sep 29 08:00:00 2026": keep engine and database version.
        return _printable("/".join(reply.split("/")[:2]))

    def scan(self, reader: BinaryIO, size: int) -> ScanOutcome:
        if size > self.settings.max_stream_bytes:
            return _unavailable("SCAN_LIMIT_EXCEEDED", retryable=False)
        deadline = self._clock() + self.settings.total_timeout
        sent = 0
        try:
            with self._connect() as connection:
                connection.sendall(b"zINSTREAM\0")
                while chunk := reader.read(self.settings.chunk_bytes):
                    sent += len(chunk)
                    if sent > self.settings.max_stream_bytes:
                        return _unavailable("SCAN_LIMIT_EXCEEDED", retryable=False)
                    if self._clock() > deadline:
                        raise TimeoutError
                    connection.sendall(struct.pack("!I", len(chunk)) + chunk)
                connection.sendall(struct.pack("!I", 0))
                reply = self._reply(connection, deadline)
        except TimeoutError:
            return _unavailable("SCANNER_TIMEOUT", retryable=True)
        except ValueError:
            return _unavailable("SCANNER_PROTOCOL_ERROR", retryable=True)
        except OSError:
            return _unavailable("SCANNER_UNREACHABLE", retryable=True)
        if sent != size:
            return _unavailable("SCAN_INPUT_SIZE_MISMATCH", retryable=False)
        engine = self.version()
        if reply == "stream: OK":
            return ScanOutcome(outcome="clean", engine=engine)
        if reply.startswith("stream: ") and reply.endswith(" FOUND"):
            signature = _printable(reply[len("stream: ") : -len(" FOUND")]) or "UNKNOWN"
            return ScanOutcome(outcome="infected", engine=engine, signature=signature)
        if "size limit exceeded" in reply.casefold():
            return _unavailable("SCAN_LIMIT_EXCEEDED", retryable=False)
        return _unavailable("SCANNER_ERROR", retryable=True)


def load_document_scanner(environment=None) -> ClamdScanner | None:
    """Explicit operator configuration; absence means documents stay unscanned."""
    env = os.environ if environment is None else environment
    host = env.get("CPDI_CLAMD_HOST", "").strip()
    port = env.get("CPDI_CLAMD_PORT", "").strip()
    if not host and not port:
        return None
    if not host or not port.isdigit():
        raise ValueError("CLAMD_CONFIGURATION_INCOMPLETE")
    timeout = env.get("CPDI_CLAMD_TIMEOUT_SECONDS", "").strip()
    read_timeout = float(timeout) if timeout else 60.0
    return ClamdScanner(ClamdSettings(host=host, port=int(port), read_timeout=read_timeout))


__all__ = ["ClamdScanner", "ClamdSettings", "DocumentScanner", "load_document_scanner"]
