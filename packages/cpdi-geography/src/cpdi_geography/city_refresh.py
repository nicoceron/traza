"""Immutable attempt journals under the existing geographic refresh lock."""

import fcntl
import os
import re
import stat
from contextlib import contextmanager
from datetime import UTC, datetime
from itertools import islice
from pathlib import Path
from uuid import uuid4

from cpdi_contracts import ContractViolation, IntegrityFailure, canonical_json_dumps
from cpdi_contracts.geo_refresh import GeoRefreshRecord
from cpdi_geography.city_build import CityLayerStore, revision_ref
from cpdi_geography.city_durability import (
    install_bytes,
    read_record_bytes,
    safe_directory,
    sync_directory,
    sync_file,
)
from cpdi_geography.city_layers import layer_spec

RECORD_BYTES = 16 * 1024
_RUN = re.compile(r"^geo-[a-z0-9-]{1,80}-[a-f0-9]{12}$")


def invalid(code="GEO_REFRESH_RECORD_INVALID"):
    return IntegrityFailure("Geographic refresh evidence needs operator review.", code=code)


class CityRefreshJournal:
    MAX_ATTEMPTS = 100

    def __init__(self, root: Path):
        self.root = Path(root)
        self.store = CityLayerStore(self.root)
        self._lock = None

    @contextmanager
    def locked(self):
        safe_directory(self.root, create=True)
        path = self.root / ".refresh.lock"
        descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                raise invalid("GEO_REFRESH_PATH_UNSAFE")
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ContractViolation(
                    "Geo refresh is active.", code="GEO_REFRESH_RUNNING"
                ) from None
            self._lock = descriptor
            yield self
        finally:
            self._lock = None
            os.close(descriptor)

    def _writer(self):
        if self._lock is None:
            raise invalid("GEO_REFRESH_LOCK_REQUIRED")
        held, current = os.fstat(self._lock), (self.root / ".refresh.lock").lstat()
        if (held.st_dev, held.st_ino) != (current.st_dev, current.st_ino):
            raise invalid("GEO_REFRESH_LOCK_CHANGED")
        safe_directory(self.root)

    def _base(self, layer):
        layer_spec(layer)
        return self.root / ".refresh-runs" / layer

    def _directory(self, layer, run):
        if not _RUN.fullmatch(run) or not run.startswith(f"geo-{layer}-"):
            raise invalid()
        return self._base(layer) / run

    def _read(self, path):
        try:
            return GeoRefreshRecord.model_validate_json(read_record_bytes(path, RECORD_BYTES))
        except (OSError, ValueError):
            raise invalid() from None

    def records(self, layer, run):
        base = self._directory(layer, run)
        safe_directory(base)
        names = {item.name for item in islice(base.iterdir(), 5)}
        if names - {"admission.json", "observation.json", "candidate.json", "outcome.json"} or {
            "observation.json",
            "candidate.json",
        }.issubset(names):
            # A crash during receipt installation is ambiguous and never hidden.
            raise invalid()
        first = self._read(base / "admission.json")
        if first.phase != "admitted" or first.run_id != run or first.layer_id != layer:
            raise invalid()
        result = [first]
        for name in ("observation.json", "candidate.json", "outcome.json"):
            if name not in names:
                continue
            record = self._read(base / name)
            previous = result[-1]
            if (
                record.previous_sha256 != previous.sha256
                or any(
                    getattr(first, key) != getattr(record, key)
                    for key in ("run_id", "layer_id", "spec_sha256", "started_at", "prior")
                )
                or record.recorded_at < previous.recorded_at
                or (name == "candidate.json" and record.phase != "prepared")
                or (name == "observation.json" and record.phase != "observed")
                or (name == "outcome.json" and record.phase not in {"published", "interrupted"})
                or (name == "outcome.json" and record.candidate != previous.candidate)
                or (
                    name == "outcome.json"
                    and record.source_observation != previous.source_observation
                )
            ):
                raise invalid()
            if record.source_observation:
                self._observation_binding(record.source_observation)
            result.append(record)
        return result

    def attempts(self, layer, *, limit=20):
        base = self._base(layer)
        safe_directory(self.root)
        if not base.exists():
            # A symlink to a missing target must not masquerade as absent history.
            if base.is_symlink() or base.parent.is_symlink():
                raise invalid("GEO_REFRESH_PATH_UNSAFE")
            return []
        safe_directory(base)
        paths = list(islice(base.iterdir(), self.MAX_ATTEMPTS + 1))
        if len(paths) > self.MAX_ATTEMPTS:
            raise invalid("GEO_REFRESH_CAPACITY")
        values = [self.records(layer, path.name)[-1] for path in paths]
        return sorted(values, key=lambda item: (item.started_at, item.run_id), reverse=True)[:limit]

    def _write(self, record, filename):
        self._writer()
        raw = canonical_json_dumps(record.model_dump(mode="json")).encode() + b"\n"
        if len(raw) > RECORD_BYTES:
            raise invalid()
        install_bytes(self._directory(record.layer_id, record.run_id) / filename, raw)
        return record

    def _current(self, layer):
        pointer = self.store.layer_dir(layer) / "current.json"
        if not pointer.exists():
            if pointer.is_symlink():
                raise invalid()
            return None
        safe_directory(pointer.parent)
        read_record_bytes(pointer, RECORD_BYTES)
        manifest = self.store.current(layer)
        read_record_bytes(
            self.store.revision_dir(layer, manifest.revision_id) / "manifest.json", 131072
        )
        self.store.verify(manifest, self.store.revision_dir(layer, manifest.revision_id))
        return revision_ref(manifest)

    def admit(self, layer, now=None):
        self._writer()
        previous = self.attempts(layer, limit=self.MAX_ATTEMPTS)
        if any(item.phase in {"admitted", "observed", "prepared"} for item in previous):
            raise invalid("GEO_REFRESH_RECONCILE_REQUIRED")
        if len(previous) >= self.MAX_ATTEMPTS:
            raise invalid("GEO_REFRESH_CAPACITY")
        now = now or datetime.now(UTC)
        return self._write(
            GeoRefreshRecord.sign(
                run_id=f"geo-{layer}-{uuid4().hex[:12]}",
                layer_id=layer,
                spec_sha256=layer_spec(layer).spec_sha256,
                started_at=now,
                recorded_at=now,
                phase="admitted",
                prior=self._current(layer),
                candidate=None,
                previous_sha256=None,
                code=None,
            ),
            "admission.json",
        )

    def prepare(self, admission, manifest, built):
        self._writer()
        current = self.records(admission.layer_id, admission.run_id)[-1]
        if current != admission or current.phase != "admitted":
            raise invalid()
        if (manifest.layer_id, manifest.spec_sha256) != (admission.layer_id, admission.spec_sha256):
            raise invalid()
        if self._current(admission.layer_id) != admission.prior:
            raise invalid("GEO_REFRESH_POINTER_CHANGED")
        self.store.verify(manifest, built)
        return self._next(admission, "prepared", candidate=revision_ref(manifest))

    def _observation_binding(self, observation):
        spec = layer_spec(observation.layer_id)
        if (observation.spec_sha256, observation.source_url, observation.expected) != (
            spec.spec_sha256,
            spec.source.service_url,
            spec.source_structure(),
        ):
            raise invalid("GEO_REFRESH_OBSERVATION_SPEC_BINDING")

    def observe(self, admission, observation):
        self._writer()
        current = self.records(admission.layer_id, admission.run_id)[-1]
        self._observation_binding(observation)
        if (
            current != admission
            or current.phase != "admitted"
            or self._current(admission.layer_id) != admission.prior
        ):
            raise invalid("GEO_REFRESH_OBSERVATION_ADMISSION_BINDING")
        return self._next(admission, "observed", code=observation.code, observation=observation)

    def _next(self, previous, phase, *, candidate=None, code=None, observation=None):
        body = previous.model_dump(mode="json", exclude={"sha256"})
        body.update(
            phase=phase, previous_sha256=previous.sha256, recorded_at=datetime.now(UTC), code=code
        )
        if candidate is not None:
            body["candidate"] = candidate.model_dump(mode="json")
        if observation is not None:
            body["source_observation"] = observation.model_dump(mode="json")
        return self._write(
            GeoRefreshRecord.sign(**body),
            {"prepared": "candidate.json", "observed": "observation.json"}.get(
                phase, "outcome.json"
            ),
        )

    def _sync_current(self, layer, reference):
        directory = self.store.revision_dir(layer, reference.revision_id)
        for name in ("features.parquet", "tiles.mbtiles", "manifest.json"):
            sync_file(directory / name)
        sync_directory(directory)
        sync_directory(directory.parent)
        sync_file(self.store.layer_dir(layer) / "current.json")
        sync_directory(self.store.layer_dir(layer))

    def reconcile(self, layer, run, *, code="GEO_REFRESH_INTERRUPTED"):
        self._writer()
        latest = self.records(layer, run)[-1]
        if latest.phase in {"published", "interrupted"}:
            return latest
        if latest.spec_sha256 != layer_spec(layer).spec_sha256:
            raise invalid("GEO_REFRESH_SPEC_CHANGED")
        current = self._current(layer)
        if latest.candidate is not None and current == latest.candidate:
            self._sync_current(layer, current)
            return self._next(latest, "published", code="GEO_REFRESH_RECONCILED")
        if current == latest.prior:
            return self._next(
                latest, "interrupted", code=latest.code if latest.source_observation else code
            )
        raise invalid("GEO_REFRESH_POINTER_AMBIGUOUS")

    def published(self, prepared):
        self._writer()
        if self.records(prepared.layer_id, prepared.run_id)[-1] != prepared:
            raise invalid()
        if self._current(prepared.layer_id) != prepared.candidate:
            raise invalid("GEO_REFRESH_POINTER_AMBIGUOUS")
        return self._next(prepared, "published")
