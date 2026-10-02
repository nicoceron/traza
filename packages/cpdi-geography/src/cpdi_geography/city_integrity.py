"""Stable regular-file hashing; only a positive digest mismatch is typed drift."""

import hashlib
import os
import stat
import time
from pathlib import Path

from cpdi_contracts import IntegrityFailure
from cpdi_contracts.geo_integrity import GeoArtifactEvidence


class RetainedArtifactMismatch(IntegrityFailure):
    def __init__(self, evidence: GeoArtifactEvidence):
        super().__init__(
            "Retained geo layer file differs from its manifest.", code="GEO_LAYER_INTEGRITY"
        )
        self.evidence = evidence


def file_identity(path: Path):
    try:
        # A no-follow leaf open alone still follows linked parent directories.
        if path.absolute() != path.resolve(strict=True):
            raise OSError("noncanonical retained path")
        value = path.lstat()
        if not stat.S_ISREG(value.st_mode):
            raise OSError("not regular")
        return (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns)
    except OSError:
        raise IntegrityFailure(
            "Retained geo file is unavailable.", code="GEO_LAYER_INTEGRITY"
        ) from None


def verified_digest(path: Path, expected_bytes: int, deadline: float | None = None):
    before = file_identity(path)
    if before[2] != expected_bytes:
        raise IntegrityFailure("Retained geo size differs.", code="GEO_LAYER_INTEGRITY")
    digest = hashlib.sha256()
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(descriptor, "rb") as stream:
            opened = os.fstat(stream.fileno())
            if (
                opened.st_dev,
                opened.st_ino,
                opened.st_size,
                opened.st_mtime_ns,
                opened.st_ctime_ns,
            ) != before:
                raise OSError("changed before read")
            for chunk in iter(lambda: stream.read(1 << 20), b""):
                if deadline is not None and time.monotonic() >= deadline:
                    raise TimeoutError("GEO_INTEGRITY_PROOF_DEADLINE")
                digest.update(chunk)
            after = os.fstat(stream.fileno())
            if (
                after.st_dev,
                after.st_ino,
                after.st_size,
                after.st_mtime_ns,
                after.st_ctime_ns,
            ) != before:
                raise OSError("changed during read")
    except TimeoutError:
        raise
    except OSError:
        raise IntegrityFailure("Retained geo read failed.", code="GEO_LAYER_INTEGRITY") from None
    if file_identity(path) != before:
        raise IntegrityFailure("Retained geo file changed.", code="GEO_LAYER_INTEGRITY")
    return digest.hexdigest(), before
