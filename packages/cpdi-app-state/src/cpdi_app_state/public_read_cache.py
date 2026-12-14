"""P05-owned disposable index for shared, non-personal public aggregate reads.

Objects remain immutable in P03. This index must never contain private tenant
inputs. No database handle crosses the public interface.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

from cpdi_contracts import ContractViolation, DependencyUnavailable, ObjectRef, RateLimited

# Shared per-file admission bounds for public source fills.
KEY_COOLDOWN_SECONDS = 60


class PublicReadCache:
    def __init__(self, path: Path, *, rolling_day: bool = False) -> None:
        self.rolling_day = rolling_day
        self.path = path
        with closing(self._connect()) as db, db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version not in {0, 1}:
                raise ContractViolation(
                    "Unsupported public cache version.", code="DECISION_CACHE_VERSION"
                )
            db.executescript("""
                CREATE TABLE IF NOT EXISTS cache (
                    key TEXT PRIMARY KEY, created REAL NOT NULL, ref TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS attempts (
                    id TEXT PRIMARY KEY, key TEXT NOT NULL, started REAL NOT NULL,
                    status TEXT NOT NULL, reserved INTEGER NOT NULL);
                CREATE INDEX IF NOT EXISTS attempts_key ON attempts(key, started);
                CREATE INDEX IF NOT EXISTS attempts_started ON attempts(started);
                PRAGMA user_version=1;
            """)

    def _connect(self, *, readonly: bool = False) -> sqlite3.Connection:
        if readonly:
            db = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True, timeout=5)
        else:
            db = sqlite3.connect(self.path, timeout=5)
            db.execute("PRAGMA journal_mode = WAL")
            db.execute("PRAGMA synchronous = NORMAL")
        db.execute("PRAGMA busy_timeout = 5000")
        db.execute("PRAGMA cache_size = -32000")
        db.execute("PRAGMA mmap_size = 67108864")
        db.execute("PRAGMA temp_store = MEMORY")
        return db

    def lookup(self, key: str) -> tuple[float, str] | None:
        with closing(self._connect()) as db:
            return db.execute("SELECT created, ref FROM cache WHERE key=?", (key,)).fetchone()

    def expire(self, key: str) -> None:
        """Remove a superseded lookup only. Immutable evidence remains resolvable."""
        with closing(self._connect()) as db, db:
            db.execute("DELETE FROM cache WHERE key=?", (key,))

    def _reserved_bytes(self, db: sqlite3.Connection, now: float) -> int:
        return db.execute(
            "SELECT coalesce(sum(reserved),0) FROM attempts WHERE started>?"
            if self.rolling_day
            else "SELECT coalesce(sum(reserved),0) FROM attempts",
            (now - 86400,) if self.rolling_day else (),
        ).fetchone()[0]

    def reserve(
        self,
        key: str,
        run_id: str,
        now: float,
        reservation: int,
        ceiling: int | None,
    ) -> None:
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            recent = db.execute("SELECT max(started) FROM attempts WHERE key=?", (key,)).fetchone()[
                0
            ]
            if self.rolling_day:
                db.execute("DELETE FROM attempts WHERE started <= ?", (now - 86400,))
            if recent is not None and now - recent < KEY_COOLDOWN_SECONDS:
                raise RateLimited(
                    "Espera un minuto antes de repetir esta consulta.", code="DECISION_QUERY_BUDGET"
                )
            if ceiling is not None and self._reserved_bytes(db, now) + reservation > ceiling:
                raise DependencyUnavailable(
                    "Se requiere revisar el almacenamiento de evidencia.",
                    code="DECISION_EVIDENCE_BUDGET",
                )
            db.execute(
                "INSERT INTO attempts VALUES(?,?,?,?,?)", (run_id, key, now, "running", reservation)
            )

    def commit(self, key: str, run_id: str, now: float, reference: ObjectRef) -> None:
        with closing(self._connect()) as db, db:
            db.execute(
                "INSERT OR REPLACE INTO cache VALUES(?,?,?)",
                (key, now, reference.model_dump_json()),
            )
            db.execute("UPDATE attempts SET status='succeeded' WHERE id=?", (run_id,))

    def hydrate(self, key: str, created: float, reference: ObjectRef) -> None:
        """Record a verified remote reference monotonically (never moving freshness backwards)."""
        with closing(self._connect()) as db, db:
            db.execute(
                """
                INSERT INTO cache (key, created, ref) VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET created = excluded.created, ref = excluded.ref
                WHERE excluded.created > cache.created
                """,
                (key, created, reference.model_dump_json()),
            )

    def complete_validation(self, run_id: str) -> None:
        """Finish a metered metadata probe without publishing any serving cache entry."""
        with closing(self._connect()) as db, db:
            db.execute("UPDATE attempts SET status='schema_validated' WHERE id=?", (run_id,))

    def fail(self, run_id: str, code: str) -> None:
        with closing(self._connect()) as db, db:
            db.execute("UPDATE attempts SET status=? WHERE id=?", (code, run_id))

    def account(self, run_id: str, actual_bytes: int) -> None:
        with closing(self._connect()) as db, db:
            db.execute("UPDATE attempts SET reserved=? WHERE id=?", (actual_bytes, run_id))

    def operations_snapshot(self, now: float, limit: int = 20) -> dict:
        """Recent fills for operators, read-only; hashed request keys are never returned."""
        with closing(self._connect(readonly=True)) as db:
            recent = db.execute(
                "SELECT id, started, status, reserved FROM attempts "
                "ORDER BY started DESC, id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            day = db.execute(
                "SELECT count(*) FROM attempts WHERE started>?", (now - 86400,)
            ).fetchone()[0]
            reserved = self._reserved_bytes(db, now)
        return {
            "recent": [
                {"run_id": row[0], "started": row[1], "status": row[2], "bytes": row[3]}
                for row in recent
            ],
            "attempts_last_day": day,
            "reserved_bytes": reserved,
        }
