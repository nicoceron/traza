"""The retained table store on the data node: revisions, pointer and refresh journal.

Layout under the store root (``CPDI_RETAINED_TABLES_ROOT``)::

    <table_id>/current.json
    <table_id>/revisions/<UTC>-<sha12>/{manifest.json, raw.parquet, rows.parquet,
                                        serving.duckdb, changes.parquet}
    .refresh.lock   .runs/<table_id>/<run_id>/   .spool/   .staging/

A revision is built in ``.staging``, verified, renamed into ``revisions`` and
only then named by ``current.json`` (atomic replace). A killed or failed run
never touches ``current.json``. Two revisions are kept. Readers check the
manifest signature and each file's identity (regular, canonical, exact size);
``verify`` re-hashes every file. The journal records every attempt as
immutable, hash-chained receipts under the store's lock, so an interrupted
run is reconciled from evidence rather than guessed.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
import stat
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from itertools import islice
from pathlib import Path
from typing import Any
from uuid import uuid4

from cpdi_contracts import ContractViolation, IntegrityFailure, canonical_json_dumps
from cpdi_contracts.retained_tables import (
    FILE_NAMES,
    RetainedTableManifest,
    TableRefreshRecord,
    TableRevisionRef,
)
from cpdi_lakehouse.table_build import TableBuildResult
from cpdi_lakehouse.table_definitions import TableDefinition
from cpdi_lakehouse.table_keys import NORMALISERS_SHA256, DivipolaReference
from cpdi_object_store import DurableCodes, durable

CODES = DurableCodes(
    path_unsafe="TABLE_STORE_PATH_UNSAFE",
    record_invalid="TABLE_REFRESH_RECORD_INVALID",
    file_integrity="TABLE_FILE_INTEGRITY",
)
MANIFEST_BYTES = 4 * 1024 * 1024
RECORD_BYTES = 16 * 1024
_TABLE = re.compile(r"^[a-z][a-z0-9_]{0,30}\.[a-z][a-z0-9_]{0,40}$")
_REVISION = re.compile(r"^[0-9]{8}T[0-9]{6}Z-[a-f0-9]{12}$")
_RUN = re.compile(r"^tables-[a-z0-9_.]{3,72}-[a-f0-9]{12}$")
_RECORD_FILES = ("admission.json", "candidate.json", "outcome.json")


def _invalid(code: str = "TABLE_REFRESH_RECORD_INVALID") -> IntegrityFailure:
    return IntegrityFailure("Retained table evidence needs operator review.", code=code)


def revision_ref(manifest: RetainedTableManifest) -> TableRevisionRef:
    return TableRevisionRef(
        table_id=manifest.table_id,
        revision_id=manifest.revision_id,
        manifest_sha256=manifest.sha256,
    )


def build_manifest(
    definition: TableDefinition,
    result: TableBuildResult,
    *,
    source: dict[str, Any],
    acquisition: dict[str, Any],
    divipola: DivipolaReference,
    previous_revision_id: str | None,
    built_at: datetime,
) -> RetainedTableManifest:
    """Sign the manifest of one built revision; ``source`` describes the source revision read."""

    rows_digest = result.files["rows.parquet"].sha256
    return RetainedTableManifest.sign(
        {
            "table_id": definition.table_id,
            "revision_id": f"{built_at.astimezone(UTC):%Y%m%dT%H%M%SZ}-{rows_digest[:12]}",
            "definition_sha256": definition.definition_sha256,
            "normalisers_sha256": NORMALISERS_SHA256,
            "definition": definition.descriptor(),
            "source": source,
            "acquisition": acquisition,
            "windows": [
                {
                    "window_id": window.window_id,
                    "source_rows": window.source_rows,
                    "rows": window.rows,
                    "sha256": window.sha256,
                }
                for window in result.windows
            ],
            "references": {"divipola": divipola.descriptor()},
            "quality": {
                "source_rows": sum(window.source_rows for window in result.windows),
                "raw_rows": result.raw_rows,
                "rows": result.rows,
                "superseded": result.superseded,
                "rejected": result.rejected,
                "rejected_by_column": result.rejected_by_column,
                "missing": result.missing,
                "invalid": result.invalid,
                "nit_forms": result.nit_forms,
                "divipola_unmatched": result.divipola_unmatched,
            },
            "changes": {"previous_revision_id": previous_revision_id, **result.changes},
            "serving": {"tables": result.serving_tables, "full_text": result.full_text},
            "files": {
                name: {"bytes": item.bytes, "sha256": item.sha256, "rows": item.rows}
                for name, item in result.files.items()
            },
            "built_at": built_at,
        }
    )


def servable(
    manifest: RetainedTableManifest | None,
    definition: TableDefinition,
    divipola: DivipolaReference,
) -> bool:
    """A revision built from the current definition, normalisers and reference data.

    A revision whose definition changed is retired until a refresh rebuilds it.
    """

    return (
        manifest is not None
        and manifest.definition_sha256 == definition.definition_sha256
        and manifest.normalisers_sha256 == NORMALISERS_SHA256
        and manifest.references.get("divipola") == divipola.descriptor()
    )


def write_manifest(manifest: RetainedTableManifest, directory: Path) -> Path:
    path = directory / "manifest.json"
    path.write_text(
        json.dumps(manifest.model_dump(mode="json"), sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    return path


class RetainedTableStore:
    RETAINED_REVISIONS = 2

    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    # -- paths --

    def table_dir(self, table_id: str) -> Path:
        if not _TABLE.fullmatch(table_id):
            raise ContractViolation("Table id is invalid.", code="TABLE_UNKNOWN")
        return self.root / table_id

    def revision_dir(self, table_id: str, revision_id: str) -> Path:
        if not _REVISION.fullmatch(revision_id):
            raise IntegrityFailure("Revision id is invalid.", code="TABLE_MANIFEST_INVALID")
        return self.table_dir(table_id) / "revisions" / revision_id

    def staging_dir(self) -> Path:
        return self.root / ".staging"

    def spool_dir(self) -> Path:
        return self.root / ".spool"

    # -- reads --

    def manifest(self, table_id: str, revision_id: str) -> RetainedTableManifest:
        path = self.revision_dir(table_id, revision_id) / "manifest.json"
        try:
            manifest = RetainedTableManifest.model_validate_json(
                durable.read_record_bytes(path, MANIFEST_BYTES, codes=CODES)
            )
        except (OSError, ValueError):
            raise IntegrityFailure(
                "Retained table manifest is invalid.", code="TABLE_MANIFEST_INVALID"
            ) from None
        if (manifest.table_id, manifest.revision_id) != (table_id, revision_id):
            raise IntegrityFailure("Table manifest binding differs.", code="TABLE_MANIFEST_INVALID")
        return manifest

    def pointer(self, table_id: str) -> dict[str, str] | None:
        path = self.table_dir(table_id) / "current.json"
        if not path.exists():
            if path.is_symlink():
                raise IntegrityFailure("Table pointer is unsafe.", code="TABLE_POINTER_INVALID")
            return None
        try:
            value = json.loads(durable.read_record_bytes(path, RECORD_BYTES, codes=CODES))
            if (
                not isinstance(value, dict)
                or set(value) != {"revision_id", "manifest_sha256"}
                or not all(isinstance(item, str) for item in value.values())
                or not _REVISION.fullmatch(value["revision_id"])
            ):
                raise ValueError("pointer shape")
        except (OSError, ValueError):
            raise IntegrityFailure(
                "Published table pointer is invalid.", code="TABLE_POINTER_INVALID"
            ) from None
        return value

    def current(self, table_id: str) -> RetainedTableManifest | None:
        """The published revision, with its manifest signature and pointer binding checked."""

        reference = self.pointer(table_id)
        if reference is None:
            return None
        manifest = self.manifest(table_id, reference["revision_id"])
        if manifest.sha256 != reference["manifest_sha256"]:
            raise IntegrityFailure("Published table changed.", code="TABLE_POINTER_INVALID")
        return manifest

    def revisions(self, table_id: str) -> list[str]:
        base = self.table_dir(table_id) / "revisions"
        if not base.is_dir():
            return []
        return sorted(
            path.name for path in base.iterdir() if path.is_dir() and _REVISION.fullmatch(path.name)
        )

    @staticmethod
    def identity(manifest: RetainedTableManifest, directory: Path) -> dict[str, tuple[int, ...]]:
        """Cheap reader check: every file is regular, canonical and of the manifest's size."""

        identities = {}
        for name in FILE_NAMES:
            identity = durable.file_identity(directory / name, codes=CODES)
            if identity[2] != manifest.files[name].bytes:
                raise IntegrityFailure(
                    "Retained table file size differs.", code="TABLE_FILE_INTEGRITY"
                )
            identities[name] = identity
        return identities

    @staticmethod
    def verify(
        manifest: RetainedTableManifest, directory: Path, *, deadline: float | None = None
    ) -> dict[str, str]:
        """Re-hash every file; any difference from the manifest is an integrity failure."""

        digests = {}
        for name in FILE_NAMES:
            expected = manifest.files[name]
            digest, _ = durable.verified_digest(
                directory / name, expected.bytes, deadline, codes=CODES
            )
            if digest != expected.sha256:
                raise IntegrityFailure(
                    "Retained table file differs from its manifest.",
                    code="TABLE_FILE_INTEGRITY",
                    details={"file": name, "revision_id": manifest.revision_id},
                )
            digests[name] = digest
        return digests

    # -- writes --

    def _install_pointer(self, manifest: RetainedTableManifest) -> None:
        durable.install_bytes(
            self.table_dir(manifest.table_id) / "current.json",
            (
                json.dumps(
                    {"revision_id": manifest.revision_id, "manifest_sha256": manifest.sha256},
                    sort_keys=True,
                )
                + "\n"
            ).encode(),
            replace=True,
            codes=CODES,
        )

    def publish(
        self,
        manifest: RetainedTableManifest,
        built: Path,
        *,
        on_published: Callable[[], object] | None = None,
    ) -> Path:
        """Rename a verified build into place, then point ``current.json`` at it."""

        target = self.revision_dir(manifest.table_id, manifest.revision_id)
        if target.exists():
            raise ContractViolation("Revision already published.", code="TABLE_REVISION_EXISTS")
        retained = RetainedTableManifest.model_validate_json(
            durable.read_record_bytes(built / "manifest.json", MANIFEST_BYTES, codes=CODES)
        )
        if retained != manifest or set(os.listdir(built)) != {*FILE_NAMES, "manifest.json"}:
            raise IntegrityFailure("Built revision differs.", code="TABLE_MANIFEST_INVALID")
        self.verify(manifest, built)
        durable.safe_directory(target.parent, create=True, codes=CODES)
        for name in (*FILE_NAMES, "manifest.json"):
            durable.sync_file(built / name, codes=CODES)
        durable.sync_directory(built, codes=CODES)
        os.replace(built, target)
        durable.sync_directory(target.parent, codes=CODES)
        durable.sync_directory(built.parent, codes=CODES)
        self._install_pointer(manifest)
        # The accepted pointer is durable before outcome recording and pruning.
        if on_published is not None:
            on_published()
        self._prune(manifest.table_id, keep=manifest.revision_id)
        return target

    def rollback(self, table_id: str, revision_id: str) -> RetainedTableManifest:
        """Point ``current.json`` at another retained revision after re-hashing it."""

        manifest = self.manifest(table_id, revision_id)
        self.verify(manifest, self.revision_dir(table_id, revision_id))
        self._install_pointer(manifest)
        return manifest

    def _prune(self, table_id: str, *, keep: str) -> None:
        revisions = self.revisions(table_id)
        retained = {keep, *revisions[-self.RETAINED_REVISIONS :]}
        base = self.table_dir(table_id) / "revisions"
        for name in revisions:
            if name not in retained:
                shutil.rmtree(base / name)
        durable.sync_directory(base, codes=CODES)


class RetainedTableJournal:
    """Immutable attempt records for every table refresh, under the store's lock."""

    KEEP_ATTEMPTS = 120

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.store = RetainedTableStore(self.root)
        self._lock: int | None = None

    @contextmanager
    def locked(self) -> Iterator[RetainedTableJournal]:
        durable.safe_directory(self.root, create=True, codes=CODES)
        path = self.root / ".refresh.lock"
        descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o640)
        try:
            if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                raise _invalid("TABLE_STORE_PATH_UNSAFE")
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ContractViolation(
                    "A retained table refresh is active.", code="TABLE_REFRESH_RUNNING"
                ) from None
            self._lock = descriptor
            yield self
        finally:
            self._lock = None
            os.close(descriptor)

    def _writer(self) -> None:
        if self._lock is None:
            raise _invalid("TABLE_REFRESH_LOCK_REQUIRED")
        held, current = os.fstat(self._lock), (self.root / ".refresh.lock").lstat()
        if (held.st_dev, held.st_ino) != (current.st_dev, current.st_ino):
            raise _invalid("TABLE_REFRESH_LOCK_CHANGED")
        durable.safe_directory(self.root, codes=CODES)

    def clear_scratch(self) -> None:
        """Remove spool and staging left by a killed run; only under the lock."""

        self._writer()
        for directory in (self.store.staging_dir(), self.store.spool_dir()):
            if directory.is_dir() and not directory.is_symlink():
                for item in directory.iterdir():
                    if item.is_dir() and not item.is_symlink():
                        shutil.rmtree(item)
                    else:
                        item.unlink()

    # -- records --

    def _base(self, table_id: str) -> Path:
        return self.root / ".runs" / self.store.table_dir(table_id).name

    def _directory(self, table_id: str, run_id: str) -> Path:
        if not _RUN.fullmatch(run_id) or not run_id.startswith(f"tables-{table_id}-"):
            raise _invalid()
        return self._base(table_id) / run_id

    def _read(self, path: Path) -> TableRefreshRecord:
        try:
            return TableRefreshRecord.model_validate_json(
                durable.read_record_bytes(path, RECORD_BYTES, codes=CODES)
            )
        except (OSError, ValueError):
            raise _invalid() from None

    def records(self, table_id: str, run_id: str) -> list[TableRefreshRecord]:
        base = self._directory(table_id, run_id)
        durable.safe_directory(base, codes=CODES)
        names = {item.name for item in islice(base.iterdir(), 4)}
        if names - set(_RECORD_FILES) or "admission.json" not in names:
            raise _invalid()
        first = self._read(base / "admission.json")
        if first.phase != "admitted" or (first.run_id, first.table_id) != (run_id, table_id):
            raise _invalid()
        result = [first]
        for name in ("candidate.json", "outcome.json"):
            if name not in names:
                continue
            record = self._read(base / name)
            previous = result[-1]
            if (
                record.previous_sha256 != previous.sha256
                or any(
                    getattr(first, key) != getattr(record, key)
                    for key in ("run_id", "table_id", "definition_sha256", "started_at", "prior")
                )
                or record.recorded_at < previous.recorded_at
                or (name == "candidate.json" and record.phase != "prepared")
                or (
                    name == "outcome.json"
                    and record.phase not in {"published", "failed", "unchanged"}
                )
                or (
                    name == "outcome.json"
                    and record.phase == "published"
                    and record.candidate != previous.candidate
                )
            ):
                raise _invalid()
            result.append(record)
        return result

    def attempts(self, table_id: str, *, limit: int = 20) -> list[TableRefreshRecord]:
        """The latest record of each attempt, newest first."""

        base = self._base(table_id)
        if not base.exists():
            if base.is_symlink():
                raise _invalid("TABLE_STORE_PATH_UNSAFE")
            return []
        durable.safe_directory(base, codes=CODES)
        latest = [self.records(table_id, path.name)[-1] for path in base.iterdir()]
        return sorted(latest, key=lambda item: (item.started_at, item.run_id), reverse=True)[:limit]

    def _write(self, record: TableRefreshRecord, filename: str) -> TableRefreshRecord:
        self._writer()
        raw = canonical_json_dumps(record.model_dump(mode="json")).encode() + b"\n"
        if len(raw) > RECORD_BYTES:
            raise _invalid()
        durable.install_bytes(
            self._directory(record.table_id, record.run_id) / filename, raw, codes=CODES
        )
        return record

    def _next(self, previous: TableRefreshRecord, phase: str, **changes: Any) -> TableRefreshRecord:
        body = previous.model_dump(mode="json", exclude={"sha256"})
        body.update(
            phase=phase,
            previous_sha256=previous.sha256,
            recorded_at=datetime.now(UTC),
            code=changes.pop("code", None),
            **changes,
        )
        filename = "candidate.json" if phase == "prepared" else "outcome.json"
        return self._write(TableRefreshRecord.sign(**body), filename)

    def _prior(self, table_id: str) -> TableRevisionRef | None:
        manifest = self.store.current(table_id)
        return None if manifest is None else revision_ref(manifest)

    # -- lifecycle --

    def admit(self, table_id: str, definition_sha256: str) -> TableRefreshRecord:
        """Start an attempt; first settle any attempt a killed run left open."""

        self._writer()
        for record in self.attempts(table_id, limit=10_000):
            if record.phase in {"admitted", "prepared"}:
                self.reconcile(table_id, record.run_id)
        self._prune_attempts(table_id)
        now = datetime.now(UTC)
        return self._write(
            TableRefreshRecord.sign(
                run_id=f"tables-{table_id}-{uuid4().hex[:12]}",
                table_id=table_id,
                definition_sha256=definition_sha256,
                started_at=now,
                recorded_at=now,
                phase="admitted",
                prior=self._prior(table_id),
                candidate=None,
                previous_sha256=None,
                code=None,
            ),
            "admission.json",
        )

    def prepare(
        self, admission: TableRefreshRecord, manifest: RetainedTableManifest, built: Path
    ) -> TableRefreshRecord:
        self._writer()
        if self.records(admission.table_id, admission.run_id)[-1] != admission:
            raise _invalid()
        if (manifest.table_id, manifest.definition_sha256) != (
            admission.table_id,
            admission.definition_sha256,
        ):
            raise _invalid()
        if self._prior(admission.table_id) != admission.prior:
            raise _invalid("TABLE_REFRESH_POINTER_CHANGED")
        RetainedTableStore.verify(manifest, built)
        return self._next(
            admission, "prepared", candidate=revision_ref(manifest).model_dump(mode="json")
        )

    def published(self, prepared: TableRefreshRecord) -> TableRefreshRecord:
        self._writer()
        if self.records(prepared.table_id, prepared.run_id)[-1] != prepared:
            raise _invalid()
        if self._prior(prepared.table_id) != prepared.candidate:
            raise _invalid("TABLE_REFRESH_POINTER_AMBIGUOUS")
        return self._next(prepared, "published")

    def unchanged(
        self, admission: TableRefreshRecord, detail: dict[str, Any]
    ) -> TableRefreshRecord:
        self._writer()
        if self.records(admission.table_id, admission.run_id)[-1] != admission:
            raise _invalid()
        return self._next(admission, "unchanged", detail=detail)

    def fail(
        self, record: TableRefreshRecord, code: str, detail: dict[str, Any] | None = None
    ) -> TableRefreshRecord:
        """Record why an attempt failed; only when the published pointer is still the prior."""

        self._writer()
        latest = self.records(record.table_id, record.run_id)[-1]
        if latest.phase in {"published", "failed", "unchanged"}:
            return latest
        if self._prior(record.table_id) != latest.prior:
            raise _invalid("TABLE_REFRESH_POINTER_AMBIGUOUS")
        return self._next(latest, "failed", code=code, detail=detail or {})

    def reconcile(self, table_id: str, run_id: str) -> TableRefreshRecord:
        """Settle an attempt left open by a killed run from the published pointer."""

        self._writer()
        latest = self.records(table_id, run_id)[-1]
        if latest.phase in {"published", "failed", "unchanged"}:
            return latest
        current = self._prior(table_id)
        if latest.candidate is not None and current == latest.candidate:
            return self._next(latest, "published", detail={"reconciled": "true"})
        if current == latest.prior:
            return self._next(latest, "failed", code="TABLE_REFRESH_INTERRUPTED")
        raise _invalid("TABLE_REFRESH_POINTER_AMBIGUOUS")

    def _prune_attempts(self, table_id: str) -> None:
        base = self._base(table_id)
        if not base.is_dir():
            return
        settled = sorted(
            (
                record
                for record in (self.records(table_id, path.name)[-1] for path in base.iterdir())
                if record.phase in {"published", "failed", "unchanged"}
            ),
            key=lambda item: (item.started_at, item.run_id),
        )
        for record in settled[: max(0, len(settled) - self.KEEP_ATTEMPTS)]:
            shutil.rmtree(base / record.run_id)
