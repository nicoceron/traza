"""Streaming, bounded multipart intake for quarantined customer documents.

The request body is parsed incrementally into one owner-only scratch file inside a
declared work directory. Size, part count, field names, magic bytes, extension and
declared type are checked before any state is written. The scratch file is removed
on success, rejection, client cancellation and at the next process start.
"""

from __future__ import annotations

import hashlib
import os
import re
import stat
import time
import unicodedata
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from uuid import uuid4

from python_multipart.multipart import MultipartParser, parse_options_header
from starlette.requests import Request

from cpdi_contracts import ContractViolation, ResourceLimitExceeded
from cpdi_contracts.documents import MAX_DOCUMENT_BYTES, MEDIA_EXTENSIONS

MULTIPART_OVERHEAD = 64 * 1024
MAX_MULTIPART_BYTES = MAX_DOCUMENT_BYTES + MULTIPART_OVERHEAD
MAX_FIELD_BYTES = 256
MAX_PARTS = 6
SCRATCH_PREFIX = "upload-"
_BOUNDARY = re.compile(rb"^[0-9A-Za-z'()+_,\-./:=? ]{1,70}$")
_SIGNATURES = (
    (b"%PDF-", "application/pdf"),
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
)


def sniff(prefix: bytes) -> str | None:
    """Return the allowlisted media type proven by leading bytes, if any."""
    return next((media for magic, media in _SIGNATURES if prefix.startswith(magic)), None)


def display_name(raw: str, media_type: str) -> str:
    """Server-side label only; storage keys never derive from a client file name."""
    name = unicodedata.normalize("NFC", raw).replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(ch for ch in name if unicodedata.category(ch)[0] != "C")
    name = " ".join(name.split()).strip(" .")
    if not name:
        name = "documento" + MEDIA_EXTENSIONS[media_type][0]
    if len(name) > 200:
        stem, dot, suffix = name.rpartition(".")
        name = (stem[: 190 - len(suffix)] + dot + suffix) if dot else name[:200]
    return name


def _reject(message: str, code: str) -> ContractViolation:
    return ContractViolation(message, code=code)


@dataclass
class ReceivedUpload:
    path: Path
    sha256: str
    size: int
    media_type: str
    display_name: str
    fields: dict[str, str]


@dataclass
class _Part:
    headers: dict[str, bytes] = field(default_factory=dict)
    name: str = ""
    filename: str | None = None
    content_type: str = ""
    buffer: bytearray = field(default_factory=bytearray)


class DocumentIntake:
    """Owner-only scratch receiver bound to one declared directory."""

    def __init__(self, scratch_dir: Path, *, stale_seconds: int = 900, clock=time.time) -> None:
        self._dir = Path(scratch_dir)
        self._stale = stale_seconds
        self._clock = clock
        self._dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self._dir.is_symlink() or not self._dir.is_dir():
            raise ValueError("DOCUMENT_SCRATCH_DIRECTORY_INVALID")
        self.sweep()

    @property
    def directory(self) -> Path:
        return self._dir

    def sweep(self) -> int:
        """Remove scratch left by an abrupt stop; in-flight uploads are younger."""
        removed = 0
        cutoff = self._clock() - self._stale
        for path in self._dir.glob(SCRATCH_PREFIX + "*.part"):
            try:
                info = path.lstat()
                if stat.S_ISREG(info.st_mode) and info.st_mtime <= cutoff:
                    path.unlink()
                    removed += 1
                elif stat.S_ISLNK(info.st_mode):
                    path.unlink()
                    removed += 1
            except FileNotFoundError:
                continue
        return removed

    @asynccontextmanager
    async def receive(
        self, request: Request, text_fields: frozenset[str]
    ) -> AsyncIterator[ReceivedUpload]:
        media, options = parse_options_header(request.headers.get("content-type", ""))
        boundary = options.get(b"boundary", b"")
        if media != b"multipart/form-data" or not _BOUNDARY.fullmatch(boundary):
            raise _reject("A multipart form upload is required.", "UPLOAD_MALFORMED")
        declared = request.headers.get("content-length")
        if declared is not None and (not declared.isdigit() or int(declared) > MAX_MULTIPART_BYTES):
            raise ResourceLimitExceeded(
                "The file exceeds the upload limit.", code="UPLOAD_TOO_LARGE"
            )
        path = self._dir / f"{SCRATCH_PREFIX}{uuid4().hex}.part"
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        try:
            result = await self._parse(request, boundary, descriptor, path, text_fields)
            yield result
        finally:
            try:
                os.close(descriptor)
            except OSError:
                pass
            path.unlink(missing_ok=True)

    async def _parse(self, request, boundary, descriptor, path, text_fields) -> ReceivedUpload:
        digest = hashlib.sha256()
        state = {"size": 0, "prefix": b"", "parts": 0, "ended": False, "file": None}
        values: dict[str, str] = {}
        current: list[_Part] = []
        header_name = bytearray()
        header_value = bytearray()

        def part_begin():
            state["parts"] += 1
            if state["parts"] > MAX_PARTS:
                raise _reject("The form has too many parts.", "UPLOAD_MALFORMED")
            current[:] = [_Part()]
            header_name.clear()
            header_value.clear()

        def header_field(data, start, end):
            header_name.extend(data[start:end])

        def header_value_cb(data, start, end):
            header_value.extend(data[start:end])

        def header_end():
            current[0].headers[bytes(header_name).decode("latin-1").casefold()] = bytes(
                header_value
            )
            header_name.clear()
            header_value.clear()

        def headers_finished():
            part = current[0]
            kind, params = parse_options_header(part.headers.get("content-disposition", b""))
            if kind != b"form-data" or b"name" not in params:
                raise _reject("Each form part needs a name.", "UPLOAD_MALFORMED")
            part.name = params[b"name"].decode("utf-8", "strict")
            if b"filename" in params:
                try:
                    part.filename = params[b"filename"].decode("utf-8", "strict")
                except UnicodeDecodeError:
                    raise _reject("The file name is not valid UTF-8.", "UPLOAD_MALFORMED") from None
            part.content_type = (
                parse_options_header(part.headers.get("content-type", b""))[0]
                .decode("latin-1")
                .casefold()
            )
            if part.name == "file":
                if part.filename is None or state["file"] is not None:
                    raise _reject("Exactly one file is required.", "UPLOAD_MALFORMED")
                state["file"] = part
            elif part.name not in text_fields or part.filename is not None or part.name in values:
                raise _reject("The form contains an unexpected field.", "UPLOAD_FIELD_INVALID")

        def part_data(data, start, end):
            part = current[0]
            chunk = data[start:end]
            if part.name == "file":
                state["size"] += len(chunk)
                if state["size"] > MAX_DOCUMENT_BYTES:
                    raise ResourceLimitExceeded(
                        "The file exceeds the upload limit.", code="UPLOAD_TOO_LARGE"
                    )
                if len(state["prefix"]) < 16:
                    state["prefix"] += chunk[: 16 - len(state["prefix"])]
                digest.update(chunk)
                view = memoryview(chunk)
                while view:
                    written = os.write(descriptor, view)
                    view = view[written:]
            else:
                part.buffer.extend(chunk)
                if len(part.buffer) > MAX_FIELD_BYTES:
                    raise _reject("A form value is too long.", "UPLOAD_FIELD_INVALID")

        def part_end():
            part = current[0]
            if part.name != "file":
                try:
                    values[part.name] = part.buffer.decode("utf-8", "strict").strip()
                except UnicodeDecodeError:
                    raise _reject(
                        "A form value is not valid UTF-8.", "UPLOAD_FIELD_INVALID"
                    ) from None

        def ended():
            state["ended"] = True

        parser = MultipartParser(
            boundary,
            {
                "on_part_begin": part_begin,
                "on_part_data": part_data,
                "on_part_end": part_end,
                "on_header_field": header_field,
                "on_header_value": header_value_cb,
                "on_header_end": header_end,
                "on_headers_finished": headers_finished,
                "on_end": ended,
            },
            max_size=MAX_MULTIPART_BYTES,
            max_header_count=4,
            max_header_size=2048,
        )
        received = 0
        async for chunk in request.stream():
            received += len(chunk)
            if received > MAX_MULTIPART_BYTES:
                raise ResourceLimitExceeded(
                    "The file exceeds the upload limit.", code="UPLOAD_TOO_LARGE"
                )
            try:
                parser.write(chunk)
            except ContractViolation:
                raise
            except Exception:
                raise _reject("The upload could not be parsed.", "UPLOAD_MALFORMED") from None
        try:
            parser.finalize()
        except Exception:
            raise _reject("The upload could not be parsed.", "UPLOAD_MALFORMED") from None
        part = state["file"]
        if not state["ended"] or part is None or set(values) != set(text_fields):
            raise _reject("The upload is incomplete.", "UPLOAD_MALFORMED")
        if state["size"] < 1:
            raise _reject("The file is empty.", "UPLOAD_EMPTY")
        os.fsync(descriptor)
        detected = sniff(state["prefix"])
        name = part.filename or ""
        extension = ("." + name.rsplit(".", 1)[-1].casefold()) if "." in name else ""
        if (
            detected is None
            or part.content_type != detected
            or extension not in MEDIA_EXTENSIONS[detected]
        ):
            raise _reject(
                "Only PDF, PNG and JPEG files with a matching name and type are accepted.",
                "UPLOAD_TYPE_NOT_ALLOWED",
            )
        return ReceivedUpload(
            path=path,
            sha256=digest.hexdigest(),
            size=state["size"],
            media_type=detected,
            display_name=display_name(name, detected),
            fields=values,
        )


__all__ = [
    "MAX_MULTIPART_BYTES",
    "DocumentIntake",
    "ReceivedUpload",
    "display_name",
    "sniff",
]
