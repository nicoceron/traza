"""SQLite lifecycle, migrations, and deterministic serialization for P04."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from cpdi_contracts import (
    Conflict,
    HashRef,
    IntegrityCheckResult,
    IntegrityFailure,
    MigrationApplied,
    MigrationSummary,
    canonical_json_dumps,
)


def utc_text(value: datetime) -> str:
    """Return a stable UTC timestamp."""
    if value.tzinfo is None:
        raise ValueError("DATETIME_MUST_BE_TIMEZONE_AWARE")
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def hash_ref(value: Any) -> HashRef:
    """Hash a canonical JSON value."""
    digest = hashlib.sha256(canonical_json_dumps(value).encode("utf-8")).hexdigest()
    return HashRef(hex_digest=digest)


def dump_model(value: BaseModel) -> str:
    return canonical_json_dumps(value)


def load_model(model: type[BaseModel], value: str) -> Any:
    return model.model_validate_json(value)


def default_migrations_dir() -> Path:
    root = Path(__file__).resolve()
    for parent in root.parents:
        candidate = parent / "migrations" / "catalog"
        if candidate.is_dir():
            return candidate
    raise IntegrityFailure(
        "Catalog migrations directory is unavailable.",
        code="MIGRATIONS_UNAVAILABLE",
    )


class CatalogDatabase:
    """Own catalog SQLite connections and checksum-tracked migrations."""

    def __init__(
        self,
        path: Path,
        *,
        migrations_dir: Path | None = None,
        production: bool = False,
        busy_timeout_ms: int = 5_000,
    ) -> None:
        self.path = Path(path).resolve(strict=False)
        self.migrations_dir = (migrations_dir or default_migrations_dir()).resolve()
        self.production = production
        self.busy_timeout_ms = busy_timeout_ms

    def connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(
            self.path,
            timeout=self.busy_timeout_ms / 1_000,
            isolation_level=None,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute(f"PRAGMA busy_timeout = {self.busy_timeout_ms}")
        connection.execute("PRAGMA journal_mode = WAL")
        connection.execute(f"PRAGMA synchronous = {'FULL' if self.production else 'NORMAL'}")
        connection.execute("PRAGMA cache_size = -32000")
        connection.execute("PRAGMA mmap_size = 268435456")
        connection.execute("PRAGMA temp_store = MEMORY")
        return connection

    @staticmethod
    def _statements(sql: str) -> Iterator[str]:
        buffer = ""
        for line in sql.splitlines(keepends=True):
            buffer += line
            if sqlite3.complete_statement(buffer):
                statement = buffer.strip()
                buffer = ""
                if statement:
                    yield statement
        if buffer.strip():
            raise IntegrityFailure(
                "A catalog migration contains incomplete SQL.",
                code="MIGRATION_SQL_INCOMPLETE",
            )

    def initialize(self, now: datetime) -> MigrationSummary:
        migration_files = sorted(self.migrations_dir.glob("p04_*.sql"))
        if not migration_files:
            raise IntegrityFailure(
                "No catalog migrations were found.",
                code="MIGRATIONS_UNAVAILABLE",
            )
        with self.connection() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migration (
                    migration_id TEXT PRIMARY KEY,
                    sha256 TEXT NOT NULL,
                    applied_at TEXT NOT NULL
                )
                """
            )
            existing = {
                row["migration_id"]: row["sha256"]
                for row in connection.execute("SELECT migration_id, sha256 FROM schema_migration")
            }
            prior_version = max(existing, default=None)
            applied: list[MigrationApplied] = []
            for path in migration_files:
                migration_id = path.name.split("__", 1)[0]
                contents = path.read_bytes()
                digest = hashlib.sha256(contents).hexdigest()
                if migration_id in existing:
                    if existing[migration_id] != digest:
                        raise IntegrityFailure(
                            "An applied catalog migration checksum changed.",
                            code="MIGRATION_CHECKSUM_DRIFT",
                        )
                    continue
                try:
                    connection.execute("BEGIN IMMEDIATE")
                    for statement in self._statements(contents.decode("utf-8")):
                        connection.execute(statement)
                    connection.execute(
                        "INSERT INTO schema_migration VALUES (?, ?, ?)",
                        (migration_id, digest, utc_text(now)),
                    )
                    connection.execute("COMMIT")
                except Exception:
                    if connection.in_transaction:
                        connection.execute("ROLLBACK")
                    raise
                applied.append(
                    MigrationApplied(
                        migration_id=migration_id,
                        sha256=HashRef(hex_digest=digest),
                        applied_at=now,
                    )
                )
        return MigrationSummary(
            database="catalog",
            prior_version=prior_version,
            current_version=migration_files[-1].name.split("__", 1)[0],
            applied=applied,
            checksum_verified=True,
        )

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        connection = self.connect()
        try:
            yield connection
        finally:
            connection.close()

    def integrity_check(self, now: datetime, *, quick: bool = False) -> IntegrityCheckResult:
        checks: dict[str, str] = {}
        safe_codes: list[str] = []
        pragma = "PRAGMA quick_check" if quick else "PRAGMA integrity_check"
        try:
            with self.connection() as connection:
                integrity = connection.execute(pragma).fetchone()[0]
                checks["sqlite_integrity"] = "pass" if integrity == "ok" else "fail"
                if not quick:
                    foreign_keys = connection.execute("PRAGMA foreign_key_check").fetchall()
                    checks["foreign_keys"] = "pass" if not foreign_keys else "fail"
                enabled = connection.execute("PRAGMA foreign_keys").fetchone()[0]
                checks["foreign_keys_enabled"] = "pass" if enabled == 1 else "fail"
                if not quick:
                    self.initialize(now)
                    checks["migration_checksums"] = "pass"
        except IntegrityFailure as exc:
            checks.setdefault("migration_checksums", "fail")
            safe_codes.append(exc.to_error_detail().code)
        except sqlite3.DatabaseError:
            checks.setdefault("sqlite_integrity", "fail")
            safe_codes.append("SQLITE_INTEGRITY_CHECK_FAILED")
        status = "pass" if checks and all(v == "pass" for v in checks.values()) else "fail"
        return IntegrityCheckResult(
            store="catalog.sqlite",
            status=status,
            checked_at=now,
            checks=checks,
            safe_codes=safe_codes,
        )


def require_row(row: sqlite3.Row | None, object_name: str) -> sqlite3.Row:
    if row is None:
        from cpdi_contracts import NotFound

        raise NotFound(f"{object_name} was not found.")
    return row


def ensure_version(actual: int, expected: int, object_name: str) -> None:
    if actual != expected:
        raise Conflict(
            f"{object_name} was changed by another operation.",
            code="VERSION_CONFLICT",
            details={"actual_version": actual, "expected_version": expected},
        )


def canonical_mapping(value: dict[str, Any]) -> str:
    return canonical_json_dumps(value)


def parse_json(value: str) -> Any:
    return json.loads(value)
