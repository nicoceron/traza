"""SQLite lifecycle, migrations, and deterministic helpers for P05."""

from __future__ import annotations

import base64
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
    ContractViolation,
    HashRef,
    IntegrityCheckResult,
    IntegrityFailure,
    MigrationApplied,
    MigrationSummary,
    NotFound,
    canonical_json_dumps,
)


def utc_text(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("DATETIME_MUST_BE_TIMEZONE_AWARE")
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def utc_deadline_key(value: datetime | str | None) -> str | None:
    """Compare retained deadlines exactly without changing historical serialization.

    SQLite's built-in date functions round fractional seconds, so register this
    deterministic scalar on P05 connections. Invalid retained deadlines expire
    closed; NULL retains its meaning of no configured deadline.
    """
    if value is None:
        return None
    retained_text = isinstance(value, str)
    if retained_text:
        try:
            if len(value) > 64:
                return ""
            value = datetime.fromisoformat(value)
        except ValueError:
            return ""
        if value.tzinfo is None:
            return ""
    if value.tzinfo is None:
        raise ValueError("DATETIME_MUST_BE_TIMEZONE_AWARE")
    try:
        return value.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")
    except (OverflowError, ValueError):
        if retained_text:
            return ""
        raise


def hash_ref(value: Any) -> HashRef:
    digest = hashlib.sha256(canonical_json_dumps(value).encode("utf-8")).hexdigest()
    return HashRef(hex_digest=digest)


def dump_model(value: BaseModel) -> str:
    return canonical_json_dumps(value)


def load_model(model: type[BaseModel], value: str) -> Any:
    return model.model_validate_json(value)


def parse_json(value: str) -> Any:
    return json.loads(value)


def cursor_encode(kind: str, values: list[str]) -> str:
    payload = canonical_json_dumps({"kind": kind, "values": values}).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def cursor_decode(cursor: str | None, kind: str) -> list[str] | None:
    if cursor is None:
        return None
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        payload = parse_json(base64.urlsafe_b64decode(padded).decode("utf-8"))
    except Exception as exc:
        raise ContractViolation("The cursor is invalid.", code="CURSOR_INVALID") from exc
    if payload.get("kind") != kind or not isinstance(payload.get("values"), list):
        raise ContractViolation(
            "The cursor does not match this query.", code="CURSOR_SCOPE_MISMATCH"
        )
    return [str(value) for value in payload["values"]]


def default_migrations_dir() -> Path:
    root = Path(__file__).resolve()
    for parent in root.parents:
        candidate = parent / "migrations" / "app"
        if candidate.is_dir():
            return candidate
    raise IntegrityFailure(
        "Application migrations directory is unavailable.",
        code="MIGRATIONS_UNAVAILABLE",
    )


class ApplicationDatabase:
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
        connection.create_function("cpdi_utc_deadline", 1, utc_deadline_key, deterministic=True)
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute(f"PRAGMA busy_timeout = {self.busy_timeout_ms}")
        connection.execute("PRAGMA journal_mode = WAL")
        connection.execute(f"PRAGMA synchronous = {'FULL' if self.production else 'NORMAL'}")
        connection.execute("PRAGMA cache_size = -32000")
        connection.execute("PRAGMA mmap_size = 67108864")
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
                "An application migration contains incomplete SQL.",
                code="MIGRATION_SQL_INCOMPLETE",
            )

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        connection = self.connect()
        try:
            yield connection
        finally:
            connection.close()

    def initialize(self, now: datetime) -> MigrationSummary:
        migration_files = sorted(self.migrations_dir.glob("p05_*.sql"))
        if not migration_files:
            raise IntegrityFailure(
                "No application migrations were found.",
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
                            "An applied application migration checksum changed.",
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
            database="app",
            prior_version=prior_version,
            current_version=migration_files[-1].name.split("__", 1)[0],
            applied=applied,
            checksum_verified=True,
        )

    def integrity_check(self, now: datetime, *, quick: bool = False) -> IntegrityCheckResult:
        checks: dict[str, str] = {}
        safe_codes: list[str] = []
        pragma = "PRAGMA quick_check" if quick else "PRAGMA integrity_check"
        try:
            with self.connection() as connection:
                checks["sqlite_integrity"] = (
                    "pass"
                    if connection.execute(pragma).fetchone()[0] == "ok"
                    else "fail"
                )
                if not quick:
                    checks["foreign_keys"] = (
                        "pass"
                        if not connection.execute("PRAGMA foreign_key_check").fetchall()
                        else "fail"
                    )
                checks["foreign_keys_enabled"] = (
                    "pass"
                    if connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
                    else "fail"
                )
                expected_sync = 2 if self.production else 1
                checks["synchronous_policy"] = (
                    "pass"
                    if connection.execute("PRAGMA synchronous").fetchone()[0] == expected_sync
                    else "fail"
                )
                if not quick:
                    # Health inspection never applies DDL. Migrations belong to
                    # trusted startup, before the new application serves requests.
                    connection.execute("PRAGMA query_only = ON")
                    expected = {
                        path.name.split("__", 1)[0]: hashlib.sha256(path.read_bytes()).hexdigest()
                        for path in sorted(self.migrations_dir.glob("p05_*.sql"))
                    }
                    if not expected:
                        raise IntegrityFailure(
                            "Migrations unavailable.", code="MIGRATIONS_UNAVAILABLE"
                        )
                    actual = dict(
                        connection.execute("SELECT migration_id,sha256 FROM schema_migration")
                    )
                    if expected.keys() != actual.keys():
                        raise IntegrityFailure(
                            "Application migrations require trusted startup.",
                            code="MIGRATION_PENDING",
                        )
                    if expected != actual:
                        raise IntegrityFailure(
                            "An applied application migration checksum changed.",
                            code="MIGRATION_CHECKSUM_DRIFT",
                        )
                    checks["migration_checksums"] = "pass"
        except IntegrityFailure as exc:
            checks.setdefault("migration_checksums", "fail")
            safe_codes.append(exc.to_error_detail().code)
        except sqlite3.DatabaseError:
            checks.setdefault("sqlite_integrity", "fail")
            safe_codes.append("SQLITE_INTEGRITY_CHECK_FAILED")
        status = "pass" if checks and all(value == "pass" for value in checks.values()) else "fail"
        return IntegrityCheckResult(
            store="app.sqlite",
            status=status,
            checked_at=now,
            checks=checks,
            safe_codes=safe_codes,
        )


def require_row(row: sqlite3.Row | None, object_name: str) -> sqlite3.Row:
    if row is None:
        raise NotFound(f"{object_name} was not found.")
    return row


def ensure_version(actual: int, expected: int, object_name: str) -> None:
    if actual != expected:
        raise Conflict(
            f"{object_name} was changed by another operation.",
            code="VERSION_CONFLICT",
            details={"actual_version": actual, "expected_version": expected},
        )
