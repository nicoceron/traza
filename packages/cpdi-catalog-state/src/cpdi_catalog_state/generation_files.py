"""Bounded immutable directory generation files; no accepted/previous deletion."""

import fcntl
import hashlib
import json
import os
import re
import sqlite3
import stat
import tempfile
import time
from contextlib import closing, contextmanager
from pathlib import Path

from cpdi_catalog_state.company_directory import (
    MAX_BYTES,
    CompanyDirectoryStore,
    require,
    validate_manifest,
)
from cpdi_catalog_state.sqlite import utc_text
from cpdi_contracts import IntegrityFailure, canonical_json_hash
from cpdi_contracts.source_generations import GenerationContract, SourceGeneration

MAX_GENERATIONS = 100
MAX_RETAINED_BYTES = 1_000_000_000


def _no_sidecars(path):
    require(
        not any(os.path.lexists(str(path) + suffix) for suffix in ("-wal", "-shm", "-journal")),
        "SOURCE_GENERATION_SIDECAR_INVALID",
    )


class _RetainedDirectoryStore(CompanyDirectoryStore):
    """Only verified retained bytes may participate in a serving transaction."""

    def __init__(self, files, generation, *, read_timeout_seconds=5.0):
        self.files, self.generation = files, generation
        super().__init__(
            files._path(generation.artifact_sha256),
            immutable=True,
            read_timeout_seconds=read_timeout_seconds,
        )

    def with_read_timeout(self, seconds):
        return type(self)(self.files, self.generation, read_timeout_seconds=seconds)

    @contextmanager
    def _read(self):
        self.files.verify(self.generation)
        with super()._read() as db:
            yield db
        # Refuse a late sidecar or changed main file before a result is returned.
        self.files.verify(self.generation)


class SourceGenerationFiles:
    def __init__(self, root: Path):
        self.root = Path(root).absolute()
        self._root_safe()

    def _root_safe(self):
        require(
            self.root.resolve(strict=False) == self.root and not self.root.is_symlink(),
            "SOURCE_GENERATION_PATH_UNSAFE",
        )

    def _path(self, digest):
        # Digest came from a strict public contract, not an executable URL/path.
        require(
            isinstance(digest, str) and re.fullmatch(r"[a-f0-9]{64}", digest) is not None,
            "SOURCE_GENERATION_PATH_UNSAFE",
        )
        self._root_safe()
        return self.root / (digest + ".sqlite")

    def _retain(self, staged, destination, digest, size):
        self._root_safe()
        descriptor = os.open(
            self.root / "stage.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600
        )
        with os.fdopen(descriptor, "rb") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                require(False, "SOURCE_GENERATION_STAGE_BUSY")
            if destination.exists() or destination.is_symlink():
                _no_sidecars(destination)
                require(self._hash(destination) == (digest, size), "SOURCE_GENERATION_FILE_INVALID")
                _no_sidecars(destination)
                return
            retained, total = 0, 0
            for path in self.root.glob("*.sqlite"):
                info = path.lstat()
                require(
                    stat.S_ISREG(info.st_mode) and re.fullmatch(r"[a-f0-9]{64}\.sqlite", path.name),
                    "SOURCE_GENERATION_PATH_UNSAFE",
                )
                retained += 1
                total += info.st_size
                require(
                    retained < MAX_GENERATIONS and total + size <= MAX_RETAINED_BYTES,
                    "SOURCE_GENERATION_STORAGE_BOUND",
                )
            os.link(staged, destination, follow_symlinks=False)

    @staticmethod
    def _hash(path):
        try:
            descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        except OSError:
            raise IntegrityFailure(
                "Retained generation is unavailable.", code="SOURCE_GENERATION_FILE_INVALID"
            ) from None
        with os.fdopen(descriptor, "rb") as stream:
            before = os.fstat(stream.fileno())
            require(
                stat.S_ISREG(before.st_mode) and 0 < before.st_size <= MAX_BYTES,
                "SOURCE_GENERATION_FILE_INVALID",
            )
            digest = hashlib.sha256()
            consumed = 0
            while chunk := stream.read(1024 * 1024):
                consumed += len(chunk)
                require(consumed <= MAX_BYTES, "SOURCE_GENERATION_FILE_INVALID")
                digest.update(chunk)
            after = os.fstat(stream.fileno())
            require(
                (before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns)
                == (after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns),
                "SOURCE_GENERATION_FILE_CHANGED",
            )
            return digest.hexdigest(), consumed

    @staticmethod
    def inspect(path, *, validate_observation=None):
        _no_sidecars(path)
        store = CompanyDirectoryStore(path)
        with store._read() as db:
            require(
                db.execute("PRAGMA integrity_check").fetchone()[0] == "ok",
                "SOURCE_GENERATION_FILE_INVALID",
            )
            require(
                db.execute("PRAGMA foreign_key_check").fetchone() is None,
                "SOURCE_GENERATION_FILE_INVALID",
            )
            manifest = store._manifest(db)
            observations = [
                json.loads(row[0])
                for row in db.execute("SELECT payload FROM directory_observation")
            ]
            validate_manifest(manifest, observations)
            expected = {}
            for value in observations:
                if validate_observation is not None:
                    validate_observation(value)
                row = tuple(
                    value[key]
                    for key in (
                        "candidate_id",
                        "name",
                        "normalized_name",
                        "nit_base",
                        "calculated_check_digit",
                    )
                )
                require(
                    value["candidate_id"] not in expected or expected[value["candidate_id"]] == row,
                    "SOURCE_GENERATION_READER_INVALID",
                )
                expected[value["candidate_id"]] = row
            require(
                set(expected.values())
                == {tuple(row) for row in db.execute("SELECT * FROM directory_candidate")},
                "SOURCE_GENERATION_READER_INVALID",
            )
            fts = list(db.execute("SELECT candidate_id,name FROM directory_fts"))
            require(
                len(fts) == len(expected)
                and {tuple(row) for row in fts} == {(row[0], row[2]) for row in expected.values()},
                "SOURCE_GENERATION_READER_INVALID",
            )
            require(
                db.execute("SELECT count(*) FROM directory_candidate").fetchone()[0]
                == manifest["candidate_count"],
                "SOURCE_GENERATION_FILE_INVALID",
            )
            require(
                len(observations) == manifest["retained_observations"],
                "SOURCE_GENERATION_FILE_INVALID",
            )
            revision = manifest.get("source_revision", {})
            require(
                revision.get("revision_id")
                == manifest["revision_id"]
                == canonical_json_hash(
                    {key: value for key, value in revision.items() if key != "revision_id"}
                ),
                "SOURCE_GENERATION_REVISION_INVALID",
            )
            require(
                revision.get("license_id") == "CC_40_BY_SA"
                and revision.get("source_id") == store.source_id,
                "SOURCE_GENERATION_RIGHTS_INVALID",
            )
        # Use the actual serving reader as well as structural validation. A
        # candidate isn't accepted merely because its manifest looks plausible.
        for observation in observations[:1]:
            found = store.lookup_candidate(observation["candidate_id"])
            require(
                found["candidate_id"] == observation["candidate_id"],
                "SOURCE_GENERATION_READER_INVALID",
            )
        _no_sidecars(path)
        return manifest

    def stage(self, source: Path, contract: GenerationContract, *, clock, staged_by):
        source = Path(source).absolute()
        require(
            source.resolve(strict=False) == source and source.is_file() and not source.is_symlink(),
            "SOURCE_GENERATION_PATH_UNSAFE",
        )
        require(source.stat().st_size <= MAX_BYTES, "SOURCE_GENERATION_FILE_INVALID")
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._root_safe()
        with tempfile.TemporaryDirectory(prefix="source-candidate-", dir=self.root) as scratch:
            staged = Path(scratch) / "candidate.sqlite"
            # SQLite's backup API gives one coherent retained snapshot even if a
            # legacy refresh commits while explicit initial adoption is staged.
            deadline = time.monotonic() + 30

            def progress(_status, _remaining, total):
                require(
                    time.monotonic() < deadline and total <= MAX_BYTES // 512,
                    "SOURCE_GENERATION_COPY_BOUND",
                )

            with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as original:
                with closing(sqlite3.connect(staged)) as copied:
                    original.backup(copied, pages=256, progress=progress, sleep=0.05)
                    require(
                        copied.execute("PRAGMA journal_mode=DELETE").fetchone()[0] == "delete",
                        "SOURCE_GENERATION_FILE_INVALID",
                    )
            manifest = self.inspect(staged)
            rights = canonical_json_hash(
                {
                    "source_id": contract.source_id,
                    "license_id": manifest["source_revision"]["license_id"],
                }
            )
            require(contract.rights_sha256 == rights, "SOURCE_GENERATION_RIGHTS_INVALID")
            digest, size = self._hash(staged)
            raw = dict(
                schema_version="source-generation/1",
                contract=contract.model_dump(mode="json"),
                artifact_sha256=digest,
                artifact_bytes=size,
                manifest_sha256=canonical_json_hash(manifest),
                source_revision=manifest["revision_id"],
                observed_at=manifest["observed_at"],
                candidate_count=manifest["candidate_count"],
                retained_observations=manifest["retained_observations"],
            )
            # Normalize timestamp serialization before computing immutable IDs.
            from datetime import datetime

            raw["observed_at"] = utc_text(datetime.fromisoformat(raw["observed_at"]))
            identity = "generation-" + canonical_json_hash(raw)
            raw.update(
                generation_id=identity, staged_at=utc_text(clock.now_utc()), staged_by=staged_by
            )
            value = SourceGeneration.model_validate({**raw, "sha256": canonical_json_hash(raw)})
            destination = self._path(digest)
            staged.chmod(0o400)
            with staged.open("rb") as stream:
                os.fsync(stream.fileno())
            self._retain(staged, destination, digest, size)
            directory = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
            return value

    def verify(self, generation: SourceGeneration, *, full=False):
        path = self._path(generation.artifact_sha256)
        _no_sidecars(path)
        if self._hash(path) != (generation.artifact_sha256, generation.artifact_bytes):
            raise IntegrityFailure(
                "Retained generation hash failed.", code="SOURCE_GENERATION_FILE_INVALID"
            )
        if full:
            manifest = self.inspect(path)
            require(
                canonical_json_hash(manifest) == generation.manifest_sha256
                and manifest["revision_id"] == generation.source_revision,
                "SOURCE_GENERATION_FILE_INVALID",
            )
            require(
                self._hash(path) == (generation.artifact_sha256, generation.artifact_bytes),
                "SOURCE_GENERATION_FILE_INVALID",
            )
        _no_sidecars(path)
        return path

    def reader(self, generation: SourceGeneration):
        return _RetainedDirectoryStore(self, generation)
