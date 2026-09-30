"""Isolated test doubles for document tests: never product data or runtime composition.

``pdf_bytes`` writes a minimal, standards-conformant text-layer PDF. ``ClamdTestServer``
speaks the documented clamd INSTREAM wire protocol on a loopback socket so the real
adapter is exercised end to end without a signature database. ``MemoryDocumentStore``
follows the P03 TenantDocumentStore contract (exact-hash put/open/purge) because P20
tests may not import P03; the real P03 store is covered in tests/e2e.
"""

from __future__ import annotations

import hashlib
import io
import socket
import struct
import threading
from pathlib import Path

from cpdi_contracts import IntegrityFailure, NotFound
from cpdi_contracts.documents import StoredObject

# The industry-standard antivirus test string, assembled at runtime so no file in the
# repository contains it verbatim.
EICAR = ("X5O!P%@AP[4\\PZX54(P^)7CC)7}$" + "EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$" + "H+H*").encode()


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def pdf_bytes(pages: list[str]) -> bytes:
    """Return a small PDF whose pages carry the given Latin-1 text layer."""
    objects: list[bytes] = []
    kids = " ".join(f"{4 + 2 * index} 0 R" for index in range(len(pages)))
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode())
    objects.append(
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
    )
    for index, text in enumerate(pages):
        lines = text.split("\n")
        body = (
            "BT /F1 11 Tf 72 720 Td 14 TL "
            + " ".join(f"({_escape(line)}) Tj T*" for line in lines)
            + " ET"
        )
        stream = body.encode("latin-1")
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2 * index} 0 R >>".encode()
        )
        objects.append(
            b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream"
        )
    output = io.BytesIO()
    output.write(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(output.tell())
        output.write(f"{number} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = output.tell()
    output.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        output.write(f"{offset:010d} 00000 n \n".encode())
    output.write(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    return output.getvalue()


PNG = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + b"\x00" * 17


class MemoryDocumentStore:
    """Exact-hash stand-in for the P03 TenantDocumentStore contract in P20 tests."""

    def __init__(self, bucket: str = "test") -> None:
        self.bucket = bucket
        self.objects: dict[str, bytes] = {}
        self.fail_put = False

    def reference(self, tenant_id, document_id, sha256, size_bytes) -> StoredObject:
        return StoredObject(
            bucket=self.bucket,
            key=f"tenant-documents/{tenant_id}/{document_id}/{sha256}.bin",
            sha256=sha256,
            size_bytes=size_bytes,
        )

    def put(self, source: Path, stored: StoredObject, media_type: str) -> StoredObject:
        del media_type
        if self.fail_put:
            raise OSError("isolated storage failure")
        data = Path(source).read_bytes()
        if hashlib.sha256(data).hexdigest() != stored.sha256 or len(data) != stored.size_bytes:
            raise IntegrityFailure("different bytes", code="DOCUMENT_STORE_INTEGRITY")
        self.objects[stored.key] = data
        return stored

    def open(self, stored: StoredObject):
        if stored.key not in self.objects:
            raise NotFound("missing", code="OBJECT_NOT_FOUND")
        return io.BytesIO(self.objects[stored.key])

    def purge(self, stored: StoredObject) -> bool:
        data = self.objects.get(stored.key)
        if data is None:
            return False
        if hashlib.sha256(data).hexdigest() != stored.sha256:
            raise IntegrityFailure("different bytes", code="OBJECT_INTEGRITY_FAILURE")
        del self.objects[stored.key]
        return True

    def check(self):
        return None


class ClamdTestServer:
    """Loopback clamd protocol peer: PING, VERSION and length-prefixed INSTREAM."""

    def __init__(self, *, mode: str = "scan") -> None:
        self.mode = mode
        self.streams: list[bytes] = []
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._socket.bind(("127.0.0.1", 0))
        self._socket.listen(8)
        self.port = self._socket.getsockname()[1]
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._socket.close()
        self._thread.join(timeout=2)

    def _serve(self):
        while not self._stop.is_set():
            try:
                connection, _ = self._socket.accept()
            except OSError:
                return
            with connection:
                connection.settimeout(5)
                try:
                    self._handle(connection)
                except OSError:
                    continue

    def _read(self, connection, size):
        data = b""
        while len(data) < size:
            chunk = connection.recv(size - len(data))
            if not chunk:
                raise OSError("closed")
            data += chunk
        return data

    def _handle(self, connection):
        command = b""
        while not command.endswith(b"\0"):
            command += self._read(connection, 1)
        if command == b"zPING\0":
            connection.sendall(b"PONG\0")
            return
        if command == b"zVERSION\0":
            connection.sendall(b"ClamAV 1.4.3/27777/Tue Sep 30 08:00:00 2026\0")
            return
        if command != b"zINSTREAM\0":
            connection.sendall(b"UNKNOWN COMMAND\0")
            return
        received = b""
        while True:
            (length,) = struct.unpack("!I", self._read(connection, 4))
            if length == 0:
                break
            received += self._read(connection, length)
        self.streams.append(received)
        if self.mode == "hang":
            self._stop.wait(3)
            return
        if self.mode == "error":
            connection.sendall(b"INSTREAM size limit exceeded. ERROR\0")
        elif EICAR in received:
            connection.sendall(b"stream: Eicar-Test-Signature FOUND\0")
        else:
            connection.sendall(b"stream: OK\0")


def multipart(fields: dict[str, str], filename: str, content_type: str, data: bytes):
    boundary = "cpdi-test-boundary-7d1f"
    parts = []
    for name, value in fields.items():
        disposition = f'Content-Disposition: form-data; name="{name}"'
        parts.append(f"--{boundary}\r\n{disposition}\r\n\r\n{value}\r\n".encode())
    parts.append(
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
            f"Content-Type: {content_type}\r\n\r\n"
        ).encode()
        + data
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"
