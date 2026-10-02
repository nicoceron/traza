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
DAILY_ATTEMPT_CEILING = 100


class PublicReadCache:
    DAILY_ATTEMPT_CEILING = DAILY_ATTEMPT_CEILING

    def __init__(self, path: Path) -> None:
        self.path = path
        with closing(sqlite3.connect(path)) as db, db:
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
                PRAGMA user_version=1;
            """)

    def lookup(self, key: str) -> tuple[float, str] | None:
        with closing(sqlite3.connect(self.path, timeout=2)) as db:
            return db.execute("SELECT created, ref FROM cache WHERE key=?", (key,)).fetchone()

    def reserve(self, key: str, run_id: str, now: float, reservation: int, ceiling: int) -> None:
        with closing(sqlite3.connect(self.path, timeout=2)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            recent = db.execute("SELECT max(started) FROM attempts WHERE key=?", (key,)).fetchone()[
                0
            ]
            today = db.execute(
                "SELECT count(*) FROM attempts WHERE started>?", (now - 86400,)
            ).fetchone()[0]
            reserved = db.execute("SELECT coalesce(sum(reserved),0) FROM attempts").fetchone()[0]
            if (
                recent is not None and now - recent < KEY_COOLDOWN_SECONDS
            ) or today >= DAILY_ATTEMPT_CEILING:
                raise RateLimited(
                    "Presupuesto temporal de consultas alcanzado.", code="DECISION_QUERY_BUDGET"
                )
            if reserved + reservation > ceiling:
                raise DependencyUnavailable(
                    "Se requiere revisar el almacenamiento de evidencia.",
                    code="DECISION_EVIDENCE_BUDGET",
                )
            db.execute(
                "INSERT INTO attempts VALUES(?,?,?,?,?)", (run_id, key, now, "running", reservation)
            )

    def commit(self, key: str, run_id: str, now: float, reference: ObjectRef) -> None:
        with closing(sqlite3.connect(self.path, timeout=2)) as db, db:
            db.execute(
                "INSERT OR REPLACE INTO cache VALUES(?,?,?)",
                (key, now, reference.model_dump_json()),
            )
            db.execute("UPDATE attempts SET status='succeeded' WHERE id=?", (run_id,))

    def complete_validation(self, run_id: str) -> None:
        """Finish a metered metadata probe without publishing any serving cache entry."""
        with closing(sqlite3.connect(self.path, timeout=2)) as db, db:
            db.execute("UPDATE attempts SET status='schema_validated' WHERE id=?", (run_id,))

    def fail(self, run_id: str, code: str) -> None:
        with closing(sqlite3.connect(self.path, timeout=2)) as db, db:
            db.execute("UPDATE attempts SET status=? WHERE id=?", (code, run_id))

    def account(self, run_id: str, actual_bytes: int) -> None:
        with closing(sqlite3.connect(self.path, timeout=2)) as db, db:
            db.execute("UPDATE attempts SET reserved=? WHERE id=?", (actual_bytes, run_id))

    def operations_snapshot(self, now: float, limit: int = 20) -> dict:
        """Recent fills for operators, read-only; hashed request keys are never returned."""
        with closing(sqlite3.connect(f"file:{self.path}?mode=ro", uri=True, timeout=2)) as db:
            recent = db.execute(
                "SELECT id, started, status, reserved FROM attempts "
                "ORDER BY started DESC, id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            day = db.execute(
                "SELECT count(*) FROM attempts WHERE started>?", (now - 86400,)
            ).fetchone()[0]
            reserved = db.execute("SELECT coalesce(sum(reserved),0) FROM attempts").fetchone()[0]
        return {
            "recent": [
                {"run_id": row[0], "started": row[1], "status": row[2], "bytes": row[3]}
                for row in recent
            ],
            "attempts_last_day": day,
            "daily_attempt_ceiling": DAILY_ATTEMPT_CEILING,
            "reserved_bytes": reserved,
        }
