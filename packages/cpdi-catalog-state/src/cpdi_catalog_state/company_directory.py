"""P04-owned shared SQLite/FTS5 directory, separate from private P05 app state.

Caller supplies a private runtime/artifacts path, never tracked raw identifiers.
Only explicit replacement/staging writes. Searches use mode=ro and never initialize a DB.
Seek generation auxiliary tables preserve schema-version-1 serving reads; there
is no in-place migration. Private ordinals record server sequence, NOT ID sort order.
https://www.sqlite.org/fts5.html (quoted tokens and prefix queries)
https://www.sqlite.org/lang_transaction.html (atomic commit/rollback)
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import shutil
import sqlite3
import tempfile
import time
from collections import Counter
from collections.abc import Sequence
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path

from cpdi_contracts import ContractViolation, DependencyUnavailable, NotFound

SOURCE_ID = "www.datos.gov.co:6cat-2gcs"
MAX_ROWS = 250_000
MAX_BYTES = 100_000_000
SCHEMA_VERSION = 1
RUES_PAGE_SIZE = 10_000
SEARCH_POOL = 200
SUGGESTION_LIMIT = 5
SEARCH_POLICY = "bounded-company-name/1"
# General Colombian legal-form spellings, never brand aliases. Normalization turns
# "S.A.S." into the tokens "s a s"; a query may type "SAS". Each spelling below
# is one canonical token for matching. Legal forms never exclude a candidate on
# their own (companies change form, sources abbreviate); they only rank.
LEGAL_FORMS = {
    "sas": (("sas",), ("s", "a", "s")),
    "sa": (("sa",), ("s", "a")),
    "ltda": (("ltda",), ("limitada",)),
    "sca": (("sca",), ("s", "c", "a")),
    "senc": (("senc",), ("s", "en", "c")),
    "sencs": (("sencs",), ("s", "en", "c", "s")),
    "eu": (("eu",), ("e", "u")),
    "esp": (("esp",), ("e", "s", "p")),
    "bic": (("bic",), ("b", "i", "c")),
    "ci": (("ci",), ("c", "i")),
}
_LEGAL_SPELLINGS = sorted(
    ((spelling, canonical) for canonical, forms in LEGAL_FORMS.items() for spelling in forms),
    key=lambda item: -len(item[0]),
)
SCHEMA = (
    "CREATE TABLE IF NOT EXISTS directory_snapshot "
    "(singleton INTEGER PRIMARY KEY CHECK(singleton=1), manifest TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS directory_candidate (candidate_id TEXT PRIMARY KEY, "
    "name TEXT NOT NULL, normalized_name TEXT NOT NULL, nit_base TEXT NOT NULL, "
    "calculated_check_digit TEXT NOT NULL)",
    "CREATE INDEX IF NOT EXISTS directory_nit ON directory_candidate(nit_base)",
    "CREATE TABLE IF NOT EXISTS directory_observation (source_row_id TEXT PRIMARY KEY, "
    "candidate_id TEXT NOT NULL REFERENCES directory_candidate(candidate_id), "
    "payload TEXT NOT NULL)",
    "CREATE INDEX IF NOT EXISTS directory_candidate_observations "
    "ON directory_observation(candidate_id)",
    "CREATE VIRTUAL TABLE IF NOT EXISTS directory_fts USING fts5(candidate_id UNINDEXED, "
    "name, tokenize='unicode61 remove_diacritics 2', prefix='2 3 4 5')",
)


def require(ok: bool, code: str = "DIRECTORY_SNAPSHOT_INVALID") -> None:
    if not ok:
        raise ContractViolation("Company directory validation failed.", code=code)


def _one_edit(left: str, right: str) -> bool:
    """One insertion/deletion/substitution or adjacent transposition; not identity."""
    if left == right or abs(len(left) - len(right)) > 1:
        return False
    if len(left) == len(right):
        different = [i for i, (a, b) in enumerate(zip(left, right, strict=True)) if a != b]
        return len(different) == 1 or (
            len(different) == 2
            and different[1] == different[0] + 1
            and left[different[0]] == right[different[1]]
            and left[different[1]] == right[different[0]]
        )
    shorter, longer = sorted((left, right), key=len)
    first = next((i for i, c in enumerate(shorter) if c != longer[i]), len(shorter))
    return shorter[first:] == longer[first + 1 :]


def legal_form_tokens(tokens: Sequence[str]) -> list[str]:
    """Collapse each listed legal-form spelling to its canonical token, longest first."""
    result, index = [], 0
    while index < len(tokens):
        for spelling, canonical in _LEGAL_SPELLINGS:
            if tuple(tokens[index : index + len(spelling)]) == spelling:
                result.append(canonical)
                index += len(spelling)
                break
        else:
            result.append(tokens[index])
            index += 1
    return result


def _query_parts(value: str) -> tuple[list[str], list[str], list[str]]:
    """Canonical tokens, required core tokens and rank-only legal-form tokens."""
    tokens = legal_form_tokens(value.split())
    core = [t for t in tokens if t not in LEGAL_FORMS]
    # A query of legal forms alone keeps them required rather than matching everything.
    return (tokens, core, [t for t in tokens if t in LEGAL_FORMS]) if core else (tokens, tokens, [])


def name_match(query: str, name: str, *, suggestion: bool = False) -> tuple | None:
    """Rank already-normalized names; never normalize stored source identities anew.

    Legal-form spellings compare canonically. Match core query tokens injectively:
    repeated tokens cannot reuse one source token. Exact tokens are consumed first,
    then longer prefixes before shorter prefixes. A legal form absent from the name
    lowers the rank but never excludes the candidate.
    """
    asked, core, legal = _query_parts(query)
    seen = legal_form_tokens(name.split())
    available = Counter(seen)
    extra = max(0, len(seen) - len(asked))
    length = abs(len(" ".join(seen)) - len(" ".join(asked)))
    if asked == seen:
        return None if suggestion else ((1, 0, extra, 0), "exact_name")
    unused = available - Counter(core)
    missing = list((Counter(core) - available).elements())
    legal_misses = sum((Counter(legal) - unused).values())
    if not missing:
        if suggestion:
            return None
        return (2, legal_misses, extra, length), "exact_tokens"
    if suggestion:
        if len(missing) != 1 or len(missing[0]) < 4:
            return None
        if any(len(t) >= 4 and _one_edit(missing[0], t) for t in unused):
            return (4, 1, extra, length), "one_edit_suggestion"
        return None
    for token in sorted(missing, key=lambda t: (-len(t), t)):
        choices = sorted(t for t in unused if unused[t] and len(token) >= 3 and t.startswith(token))
        if not choices:
            return None
        unused[choices[0]] -= 1
    return (3, len(missing) + legal_misses, extra, length), "token_prefix"


def _fts_term(token: str, *, prefix: bool = False) -> str:
    """One FTS5 term; a legal form matches any of its listed spellings as a phrase."""
    if token in LEGAL_FORMS:
        return "(" + " OR ".join(f'"{" ".join(s)}"' for s in LEGAL_FORMS[token]) + ")"
    return f'"{token}"' + ("*" if prefix and len(token) >= 3 else "")


def _core_key(value: str) -> str:
    """The distinguishing name: canonical tokens without legal forms, in order."""
    return " ".join(_query_parts(value)[1])


def _name_pool(db: sqlite3.Connection, value: str, *, suggestions: bool = False) -> tuple:
    """Existing FTS index only; bounded rank retrieval, no LIKE/full-name-table scan.

    FTS rank+LIMIT avoids the former expression-sort of every broad prefix hit:
    https://www.sqlite.org/fts5.html#sorting_by_auxiliary_function_results
    LIMIT bounds allocation, not SQLite work; the read progress deadline remains.
    """
    tokens, core, _legal = _query_parts(value)
    if suggestions:
        anchors = sorted({t for t in core if len(t) >= 3 and t not in LEGAL_FORMS})
        # Bounded recall: surviving whole tokens or unchanged first three letters.
        expressions = [(" OR ".join(f'"{t}" OR "{t[:3]}"*' for t in anchors), None)]
    else:
        exact = " AND ".join(_fts_term(t) for t in sorted(set(core)))
        prefix = " AND ".join(_fts_term(t, prefix=True) for t in sorted(set(core)))
        # Names equal apart from their legal form are always retrieved first; a query
        # of legal forms alone has no distinguishing name to compare.
        legal_only = all(t in LEGAL_FORMS for t in tokens)
        expressions = [
            (exact, None if legal_only else _core_key(value)),
            (exact, None),
            (prefix, None),
        ]
        db.create_function("cpdi_core_key", 1, _core_key, deterministic=True)
    pool, capped, scanned = {}, False, 0
    for expression, core_key in expressions:
        if len(pool) >= SEARCH_POOL:
            break
        if not expression:
            continue
        statement = (
            "SELECT candidate_id,name FROM directory_fts WHERE directory_fts MATCH ? "
            "AND cpdi_core_key(name)=? ORDER BY rank LIMIT ?"
            if core_key is not None
            else "SELECT candidate_id,name FROM directory_fts WHERE directory_fts MATCH ? "
            "ORDER BY rank LIMIT ?"
        )
        rows = db.execute(
            statement,
            (expression, core_key, SEARCH_POOL + 1)
            if core_key is not None
            else (expression, SEARCH_POOL + 1),
        ).fetchall()
        capped |= len(rows) > SEARCH_POOL
        for row in rows[:SEARCH_POOL]:
            scanned += 1
            match = name_match(value, row["name"], suggestion=suggestions)
            if match is None:
                continue
            if row["candidate_id"] not in pool and len(pool) == SEARCH_POOL:
                capped = True
                break
            pool[row["candidate_id"]] = (match, row["name"])
        if core_key is not None and any(found[0][0][0] == 1 for found in pool.values()):
            # An exact legal name must not be crowded out or delayed by prefixes. The
            # same name in another legal form is kept beside it, never a superset name.
            break
    ordered = sorted(pool, key=lambda cid: (pool[cid][0][0], pool[cid][1], cid))
    return [(cid, *pool[cid][0]) for cid in ordered], capped, scanned


def json_text(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def rues_keyset_query(contract: dict, cursor: str | None, limit: int = RUES_PAGE_SIZE) -> list:
    """Independent P04 verification of the P09 request, never client ID ordering."""
    require(type(limit) is int and 1 <= limit <= RUES_PAGE_SIZE, "DIRECTORY_PAGE_BOUND")
    require(
        isinstance(contract, dict)
        and isinstance(contract.get("select"), str)
        and isinstance(contract.get("filter"), str),
        "DIRECTORY_TRAVERSAL_INVALID",
    )
    require(
        contract.get("version") == "socrata-id-keyset/2"
        and contract.get("source_id") == RuesDirectoryStore.source_id
        and contract.get("order") == ":id"
        and contract.get("comparison") == ">"
        and contract.get("page_rows") == RUES_PAGE_SIZE
        and contract.get("resume_supported") is False
        and contract.get("cursor_hash") == "hmac-sha256-private-generation-key"
        and contract.get("query_hash") == "hmac-sha256-canonical-json-private-generation-key"
        and contract.get("ordered_row_ids_hash")
        == "hmac-sha256-canonical-json-private-generation-key"
        and hashlib.sha256(contract.get("select", "").encode()).hexdigest()
        == "25fa23184f38a980cb78d77938aa127e7982944054ca37d64ba477cbba0cfc1a"
        and hashlib.sha256(contract["filter"].encode()).hexdigest()
        == "d1e7a37e6c61f9234ba727b04eecc3e4900bd01ee9752f36222736f1b006629a"
        and contract.get("contract_sha256")
        == hashlib.sha256(
            json_text({k: v for k, v in contract.items() if k != "contract_sha256"}).encode()
        ).hexdigest(),
        "DIRECTORY_TRAVERSAL_INVALID",
    )
    where = contract["filter"]
    if cursor is not None:
        require(
            isinstance(cursor, str)
            and re.fullmatch(r"[!-~]{1,100}", cursor)
            and "\\" not in cursor,
            "DIRECTORY_CURSOR_INVALID",
        )
        quoted = "'" + cursor.replace("'", "''") + "'"
        where = f"({where}) AND :id > {quoted}"
    return [
        ("$where", where),
        ("$select", contract["select"]),
        ("$order", ":id"),
        ("$limit", str(limit)),
    ]


def validate_manifest(manifest: dict, observations: Sequence[dict]) -> None:
    """A partial/checkpoint snapshot cannot replace the last successful directory."""
    require(manifest.get("version") == "supersoc-company-directory/1")
    require(manifest.get("source_id") == SOURCE_ID)
    require(
        manifest.get("status") == "complete"
        and manifest.get("revision_rechecked") is True
        and manifest.get("terminal_empty_page") is True
    )
    expected = manifest.get("expected_rows")
    require(type(expected) is int and 0 < expected <= MAX_ROWS)
    require(manifest.get("fetched_rows") == expected == manifest.get("unique_source_rows"))
    excluded = manifest.get("excluded_rows")
    exclusions = manifest.get("exclusions", {})
    require(
        set(exclusions) == {"outside_corporate_nit_scope", "unusable_source_name"}
        and all(type(n) is int and n >= 0 for n in exclusions.values())
        and sum(exclusions.values()) == excluded
    )
    require(
        type(excluded) is int
        and 0 <= excluded < expected
        and len(observations) + excluded == expected
    )
    require(type(manifest.get("source_bytes")) is int and 0 < manifest["source_bytes"] <= MAX_BYTES)
    require(re.fullmatch(r"[a-f0-9]{64}", manifest.get("revision_id", "")) is not None)
    observed_at = datetime.fromisoformat(manifest["observed_at"])
    require(observed_at.tzinfo is not None)
    pages = manifest.get("pages")
    require(isinstance(pages, list) and 1 <= len(pages) <= MAX_ROWS)
    offset, page_hashes = 0, set()
    for page in pages:
        require(
            page.get("offset") == offset
            and type(page.get("rows")) is int
            and 0 < page["rows"] <= 5_000
        )
        require(re.fullmatch(r"[a-f0-9]{64}", page.get("sha256", "")) is not None)
        require(page["sha256"] not in page_hashes, "DIRECTORY_REPEATED_PAGE")
        page_hashes.add(page["sha256"])
        offset += page["rows"]
    require(offset == expected)
    require(len({o["source_row_id"] for o in observations}) == len(observations))
    for o in observations:
        require(
            o["source_id"] == SOURCE_ID
            and o["revision_id"] == manifest["revision_id"]
            and o["page_sha256"] in page_hashes
        )
        require(
            o["identifier_scheme"] == "NIT_CO_BASE"
            and o["check_digit"] is None
            and o["check_digit_status"] == "not_declared_by_source"
        )
        require(
            re.fullmatch(r"[89][0-9]{8}", o["nit_base"]) is not None
            and o["nit_literal"] == o["nit_base"]
        )
        require(
            o["entity_kind"] == "legal_entity_candidate"
            and type(o["source_year"]) is int
            and 2000 <= o["source_year"] <= 2099
        )
        require(isinstance(o["name"], str) and 0 < len(o["name"]) <= 500)
        expected_id = (
            "company-candidate-"
            + hashlib.sha256(json_text([SOURCE_ID, o["nit_base"], o["name"]]).encode()).hexdigest()
        )
        require(o["candidate_id"] == expected_id)


class CompanyDirectoryStore:
    source_id = SOURCE_ID
    scope = "supersoc_largest_companies_publication_only"

    def __init__(self, path: Path, *, read_timeout_seconds: float = 5.0, immutable: bool = False):
        self.path = Path(path).absolute()
        require(not self.path.is_symlink(), "DIRECTORY_PATH_UNSAFE")
        require(
            isinstance(read_timeout_seconds, (int, float)) and 0 < read_timeout_seconds <= 5,
            "DIRECTORY_READ_BOUND_INVALID",
        )
        self.read_timeout_seconds = read_timeout_seconds
        # Opt in only for retained, independently verified files. Mutable source
        # buffers must keep SQLite's ordinary journal/locking semantics.
        require(type(immutable) is bool, "DIRECTORY_READ_BOUND_INVALID")
        self.immutable = immutable

    def with_read_timeout(self, seconds: float):
        return type(self)(self.path, read_timeout_seconds=seconds, immutable=self.immutable)

    def _reader(self) -> sqlite3.Connection:
        if not self.path.is_file():
            raise DependencyUnavailable(
                "Company directory is not loaded.", code="DIRECTORY_NOT_LOADED"
            )
        require(not self.path.is_symlink(), "DIRECTORY_PATH_UNSAFE")
        deadline = time.monotonic() + self.read_timeout_seconds
        db = sqlite3.connect(
            self.path.as_uri() + "?mode=ro" + ("&immutable=1" if self.immutable else ""),
            uri=True,
            timeout=min(1.0, self.read_timeout_seconds),
        )
        try:
            db.row_factory = sqlite3.Row
            # sqlite3.Connection.set_progress_handler is the documented VM
            # cancellation mechanism, including FTS ranking/sorting and fetches.
            # https://docs.python.org/3/library/sqlite3.html#sqlite3.Connection.set_progress_handler
            db.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            if db.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
                raise DependencyUnavailable(
                    "Directory schema is unsupported.", code="DIRECTORY_SCHEMA_INVALID"
                )
            return db
        except BaseException:
            db.close()
            raise

    @contextmanager
    def _read(self):
        try:
            with closing(self._reader()) as db:
                yield db
        except sqlite3.Error as error:
            code = getattr(error, "sqlite_errorcode", None)
            raise DependencyUnavailable(
                "Directory read could not complete within its bounded resources.",
                code="DIRECTORY_READ_DEADLINE"
                if code == sqlite3.SQLITE_INTERRUPT
                else "DIRECTORY_READ_BUSY"
                if code in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}
                else "DIRECTORY_READ_FAILED",
            ) from None

    def replace_snapshot(self, observations: Sequence[dict], manifest: dict) -> dict:
        require(not self.immutable, "DIRECTORY_IMMUTABLE")
        validate_manifest(manifest, observations)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
            os.close(fd)
        require(not self.path.is_symlink(), "DIRECTORY_PATH_UNSAFE")
        with closing(sqlite3.connect(self.path, isolation_level=None, timeout=5)) as db:
            require(db.execute("PRAGMA user_version").fetchone()[0] in {0, SCHEMA_VERSION})
            # No journal-mode change: a single transaction also preserves existing readers.
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA synchronous=FULL")
            page_size = db.execute("PRAGMA page_size").fetchone()[0]
            db.execute(f"PRAGMA max_page_count={MAX_BYTES // page_size}")
            db.execute("BEGIN IMMEDIATE")
            try:
                for statement in SCHEMA:
                    db.execute(statement)
                db.execute("DELETE FROM directory_fts")
                db.execute("DELETE FROM directory_observation")
                db.execute("DELETE FROM directory_candidate")
                candidates = {}
                for row in observations:
                    candidate = (
                        row["candidate_id"],
                        row["name"],
                        row["normalized_name"],
                        row["nit_base"],
                        row["calculated_check_digit"],
                    )
                    require(
                        row["candidate_id"] not in candidates
                        or candidates[row["candidate_id"]] == candidate
                    )
                    candidates[row["candidate_id"]] = candidate
                db.executemany(
                    "INSERT INTO directory_candidate VALUES (?,?,?,?,?)", candidates.values()
                )
                db.executemany(
                    "INSERT INTO directory_fts(candidate_id,name) VALUES (?,?)",
                    [(c[0], c[2]) for c in candidates.values()],
                )
                db.executemany(
                    "INSERT INTO directory_observation VALUES (?,?,?)",
                    [(o["source_row_id"], o["candidate_id"], json_text(o)) for o in observations],
                )
                retained = {
                    **manifest,
                    "candidate_count": len(candidates),
                    "retained_observations": len(observations),
                }
                db.execute(
                    "INSERT OR REPLACE INTO directory_snapshot VALUES (1,?)", (json_text(retained),)
                )
                db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
                require(not db.execute("PRAGMA foreign_key_check").fetchall())
                db.execute("INSERT INTO directory_fts(directory_fts) VALUES ('integrity-check')")
                db.execute("COMMIT")
                return retained
            except BaseException:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise

    @staticmethod
    def _manifest(db: sqlite3.Connection) -> dict:
        row = db.execute("SELECT manifest FROM directory_snapshot WHERE singleton=1").fetchone()
        if row is None:
            raise DependencyUnavailable(
                "Company directory is not loaded.", code="DIRECTORY_NOT_LOADED"
            )
        return json.loads(row[0])

    def snapshot(self) -> dict:
        with self._read() as db:
            return self._manifest(db)

    @staticmethod
    def _candidate(db: sqlite3.Connection, row: sqlite3.Row, method: str) -> dict:
        observations = [
            json.loads(r[0])
            for r in db.execute(
                "SELECT payload FROM directory_observation WHERE candidate_id=? "
                "ORDER BY source_row_id",
                (row["candidate_id"],),
            )
        ]
        conflicts = db.execute(
            "SELECT count(*) FROM directory_candidate WHERE nit_base=?", (row["nit_base"],)
        ).fetchone()[0]
        return {
            "candidate_id": row["candidate_id"],
            "name": row["name"],
            "identifier_masked": "******" + row["nit_base"][-3:],
            "identifier_scheme": "NIT_CO_BASE",
            "check_digit": None,
            "check_digit_status": "not_declared_by_source",
            "source_ids": sorted({o["source_id"] for o in observations}),
            "source_years": sorted({o["source_year"] for o in observations}),
            "source_revision_ids": sorted({o["revision_id"] for o in observations}),
            "evidence_page_sha256": sorted({o["page_sha256"] for o in observations}),
            "observation_count": len(observations),
            "literal_name_conflict": conflicts > 1,
            "match_method": method,
            "identity_status": "source_observation_not_canonical",
        }

    def discover(
        self,
        parsed_query: dict,
        limit: int = 20,
        *,
        now: datetime | None = None,
        max_age_seconds: int = 604_800,
    ) -> dict:
        require(type(limit) is int and 1 <= limit <= 100, "DIRECTORY_LIMIT_INVALID")
        kind, value = parsed_query["kind"], parsed_query["value"]
        require(kind in {"nit", "name"}, "DIRECTORY_QUERY_INVALID")
        with self._read() as db:
            manifest = self._manifest(db)
            suggestions, pool_capped, scanned = [], False, 0
            if kind == "nit":
                require(re.fullmatch(r"[89][0-9]{8}", value) is not None, "DIRECTORY_NIT_INVALID")
                rows = db.execute(
                    "SELECT * FROM directory_candidate WHERE nit_base=? "
                    "ORDER BY name,candidate_id LIMIT ?",
                    (value, limit + 1),
                ).fetchall()
                candidates = [
                    self._candidate(db, row, "exact_nit")
                    | {
                        "match_rank": [0, 0, 0, 0],
                        "match_details": {"kind": "exact_nit", "token_edits": 0, "extra_tokens": 0},
                    }
                    for row in rows[:limit]
                ]
                matched_count, scanned = len(rows), len(rows)
            else:
                tokens = value.split()
                require(
                    1 <= len(tokens) <= 12 and all(t.isalnum() for t in tokens),
                    "DIRECTORY_QUERY_INVALID",
                )
                ranked, pool_capped, scanned = _name_pool(db, value)
                matched_count = len(ranked)
                candidates = self._ranked_candidates(db, value, ranked[:limit])
                if not ranked:
                    proposed, suggestion_capped, suggestion_scanned = _name_pool(
                        db, value, suggestions=True
                    )
                    scanned += suggestion_scanned
                    pool_capped |= suggestion_capped
                    suggestions = self._ranked_candidates(
                        db, value, proposed[:SUGGESTION_LIMIT], suggestion=True
                    )
            observed = datetime.fromisoformat(manifest["observed_at"])
            current = now or datetime.now(UTC)
            require(current.tzinfo is not None and max_age_seconds > 0, "DIRECTORY_TIME_INVALID")
            age = (current - observed).total_seconds()
            return {
                "version": "company-discovery/1",
                "query": parsed_query["public_query"],
                "kind": kind,
                "candidates": candidates,
                "suggestions": suggestions,
                "partial": False,
                "search": {
                    "policy": SEARCH_POLICY,
                    "candidate_pool_per_source": SEARCH_POOL,
                    "total_candidates_scanned": scanned,
                    "scanned_count_scope": "candidate_records_including_repeats_not_sqlite_work",
                    "pool_truncated": pool_capped,
                    "suggestions_complete": False,
                    "suggestions_not_proof": True,
                },
                "truncated": matched_count > limit or pool_capped,
                "ambiguous": matched_count > 1
                or any(c["literal_name_conflict"] for c in candidates),
                "coverage": {
                    "source_ids": [self.source_id],
                    "scope": self.scope,
                    "all_companies": False,
                    "source_rows": manifest["expected_rows"],
                    "retained_observations": manifest["retained_observations"],
                    "candidate_count": manifest["candidate_count"],
                    "excluded_rows": manifest["excluded_rows"],
                    "exclusions": manifest["exclusions"],
                    **manifest.get("scope_exclusions", {}),
                    "publication_scan_complete": True,
                    "blocked_sources": {
                        "qmzu-gj57": "unresolved_count_and_schema_drift",
                        "DANE_REE": "export_not_verified",
                    },
                },
                "freshness": {
                    "observed_at": manifest["observed_at"],
                    "age_seconds": max(0, int(age)),
                    "status": "fresh" if 0 <= age <= max_age_seconds else "stale",
                    "revision_id": manifest["revision_id"],
                },
                "warnings": [
                    "No canonical merge or RUT verification.",
                    "No result does not establish company nonexistence.",
                    "Brand aliases are not inferred.",
                    "Typo suggestions are bounded lexical hints, "
                    "not identity evidence or exhaustive results.",
                    "Before/after revision checks are not a server-side snapshot guarantee.",
                ],
                "auto_merge": False,
            }

    def _ranked_candidates(self, db, value, ranked, *, suggestion=False):
        candidates = []
        for candidate_id, rank, detail in ranked:
            row = db.execute(
                "SELECT * FROM directory_candidate WHERE candidate_id=?", (candidate_id,)
            ).fetchone()
            require(
                row is not None
                and name_match(value, row["normalized_name"], suggestion=suggestion)
                == (rank, detail),
                "DIRECTORY_SEARCH_INDEX_INCONSISTENT",
            )
            method = (
                "typo_suggestion"
                if suggestion
                else "exact_name"
                if detail == "exact_name"
                else "token_prefix"
            )
            candidates.append(
                self._candidate(db, row, method)
                | {
                    "match_rank": list(rank),
                    "match_details": {
                        "kind": detail,
                        "token_edits": int(suggestion),
                        "extra_tokens": rank[2],
                    },
                }
            )
        return candidates

    def lookup_candidate(self, candidate_id: str) -> dict:
        """INTERNAL ONLY: one selected candidate's base NIT for bounded enrichment.

        Never route this return value directly to a public/bulk response.
        Conflicting literal names remain separate selectable source candidates.
        """
        require(
            isinstance(candidate_id, str)
            and re.fullmatch(r"company-candidate-[a-f0-9]{64}", candidate_id) is not None,
            "DIRECTORY_CANDIDATE_INVALID",
        )
        with self._read() as db:
            manifest = self._manifest(db)
            row = db.execute(
                "SELECT * FROM directory_candidate WHERE candidate_id=?", (candidate_id,)
            ).fetchone()
            if row is None:
                raise NotFound("Directory candidate was not found.")
            return {
                **self._candidate(db, row, "selected_candidate"),
                "nit_base": row["nit_base"],
                "calculated_check_digit": row["calculated_check_digit"],
                "revision_id": manifest["revision_id"],
                "observed_at": manifest["observed_at"],
            }


class RuesDirectoryStore(CompanyDirectoryStore):
    """Independent RUES generation; 6cat file and candidate IDs never rewritten."""

    source_id = "www.datos.gov.co:c82u-588k"
    scope = "reviewed_company_forms_only"

    def replace_snapshot(self, observations: Sequence[dict], manifest: dict) -> dict:
        raise ContractViolation(
            "RUES requires validated streaming staging.", code="DIRECTORY_RUES_STREAMING_REQUIRED"
        )

    def _reader(self):
        db = super()._reader()
        try:
            manifest = self._manifest(db)
            require(
                manifest.get("source_id") == self.source_id
                and manifest.get("version") == "rues-corporate-directory/1"
                and manifest.get("status") == "complete",
                "DIRECTORY_SOURCE_IDENTITY",
            )
            return db
        except BaseException:
            db.close()
            raise

    @staticmethod
    def _candidate(db: sqlite3.Connection, row: sqlite3.Row, method: str) -> dict:
        manifest = CompanyDirectoryStore._manifest(db)
        # At most 20 evidence locators per returned candidate; never materialize an
        # unbounded observation history in a query response.
        observations = db.execute(
            "SELECT payload FROM directory_observation WHERE candidate_id=? LIMIT 21",
            (row["candidate_id"],),
        ).fetchall()
        pages = {json.loads(o[0])["page_offset"] for o in observations[:20]}
        hashes = [
            db.execute("SELECT sha256 FROM rues_page WHERE offset=?", (offset,)).fetchone()[0]
            for offset in sorted(pages)
        ]
        count = db.execute(
            "SELECT count(*) FROM directory_observation WHERE candidate_id=?",
            (row["candidate_id"],),
        ).fetchone()[0]
        conflict = (
            db.execute(
                "SELECT 1 FROM directory_candidate WHERE nit_base=? AND name<>? LIMIT 1",
                (row["nit_base"], row["name"]),
            ).fetchone()
            is not None
        )
        return {
            "candidate_id": row["candidate_id"],
            "name": row["name"],
            "identifier_masked": "******" + row["nit_base"][-3:],
            "identifier_scheme": "NIT_CO_BASE",
            "check_digit": row["calculated_check_digit"],
            "check_digit_status": "source_declared_checksum_valid",
            "source_ids": [RuesDirectoryStore.source_id],
            "source_years": [],
            "source_revision_ids": [manifest["revision_id"]],
            "evidence_page_sha256": hashes,
            "evidence_truncated": len(observations) > 20,
            "observation_count": count,
            "literal_name_conflict": conflict,
            "match_method": method,
            "identity_status": "source_observation_not_canonical",
        }

    def discover(self, parsed_query: dict, limit: int = 20, **kwargs) -> dict:
        require(type(limit) is int and 1 <= limit <= 20, "DIRECTORY_LIMIT_INVALID")
        result = super().discover(parsed_query, limit, **kwargs)
        result["coverage"].update(
            {"publication_scan_complete": False, "filtered_scan_complete": True}
        )
        result["warnings"].extend(
            [
                "Registration status is a literal source claim, not an active-company approval.",
                "ESAL and ambiguous/unreviewed legal forms are outside this contract.",
                "Excluded identifier shapes are not a declaration of legal invalidity; "
                "migrated/legacy NITs need separate evidence.",
                "Natural category/org marginal totals differ by 7093; no cross-tab count proven.",
            ]
        )
        return result


class RuesStaging:
    """Page-sized transactional staging, disk-backed uniqueness, atomic file promotion.

    Must be used inside the caller's exclusive refresh lock. No resume of a
    partial acquisition; context cleanup removes only this instance's private
    staging directory. The old live file stays intact until finish succeeds.
    8GiB includes current directory files, staging, journals and safety reserve.
    SQLite cache capped at 32MiB; temp storage uses files. RAM/CPU remain job limits.
    """

    MAX_DISK = 8 << 30
    RESERVE = 64 << 20

    def __init__(self, target: Path, manifest: dict, *, deadline: float):
        require(
            manifest.get("source_id") == RuesDirectoryStore.source_id
            and manifest.get("version") == "rues-corporate-directory/1"
            and manifest.get("status") == "in_progress",
            "DIRECTORY_SOURCE_IDENTITY",
        )
        require(
            type(manifest.get("expected_rows")) is int
            and 0 < manifest["expected_rows"] <= 3_000_000,
            "DIRECTORY_COUNT_BOUND",
        )
        require(
            re.fullmatch(r"[a-f0-9]{64}", manifest.get("revision_id", "")) is not None,
            "DIRECTORY_EVIDENCE_INVALID",
        )
        self.target, self.manifest, self.deadline = (
            Path(target).absolute(),
            json.loads(json_text(manifest)),
            deadline,
        )
        require(
            self.target.name == "rues.sqlite" and not self.target.is_symlink(),
            "DIRECTORY_PATH_UNSAFE",
        )
        self.traversal = self.manifest.get("traversal")
        self.cursor = None
        self.last_continuation = None
        self.terminal = None
        if self.traversal is not None:
            rues_keyset_query(self.traversal, None)
            require(
                self.traversal["filter"]
                == manifest.get("filter")
                == manifest.get("source_revision", {}).get("filter")
                and isinstance(manifest.get("worker_identity"), dict),
                "DIRECTORY_TRAVERSAL_INVALID",
            )
            worker = self.manifest["worker_identity"]
            require(
                isinstance(worker.get("context_sha256"), str)
                and re.fullmatch(r"[a-f0-9]{64}", worker["context_sha256"])
                and isinstance(worker.get("config_digest"), str)
                and re.fullmatch(r"sha256:[a-f0-9]{64}", worker["config_digest"])
                and worker.get("image_reference")
                == "ghcr.io/nicoceron/col-data-engine/api:sha-" + worker["context_sha256"][:40]
                and isinstance(worker.get("source_sha256"), dict)
                and set(worker["source_sha256"]) == {"P04", "P09", "runtime"}
                and all(
                    isinstance(v, str) and re.fullmatch(r"[a-f0-9]{64}", v)
                    for v in worker["source_sha256"].values()
                ),
                "DIRECTORY_WORKER_IDENTITY_REQUIRED",
            )
        self.cursor_key = os.urandom(32) if self.traversal is not None else None
        self.temporary = tempfile.TemporaryDirectory(prefix="rues-stage-", dir=self.target.parent)
        self.path = Path(self.temporary.name) / "rues.sqlite"
        self.db = None
        self.offset = 0
        self.exclusions = dict.fromkeys(
            ("invalid_nit", "invalid_dv", "unusable_source_name", "missing_registration"), 0
        )
        try:
            self._resources()
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.close(fd)
            self.db = sqlite3.connect(self.path, isolation_level=None)
            self.db.execute("PRAGMA foreign_keys=ON")
            self.db.execute("PRAGMA synchronous=FULL")
            self.db.execute("PRAGMA journal_mode=DELETE")
            self.db.execute("PRAGMA cache_size=-32768")
            self.db.execute("PRAGMA mmap_size=0")
            self.db.execute("PRAGMA temp_store=FILE")
            self.db.set_progress_handler(lambda: int(time.monotonic() >= self.deadline), 10_000)
            for statement in SCHEMA:
                self.db.execute(statement)
            self.db.execute(
                "CREATE TABLE rues_seen (source_row_id TEXT PRIMARY KEY"
                + (", ordinal INTEGER NOT NULL UNIQUE" if self.traversal is not None else "")
                + ") WITHOUT ROWID"
            )
            self.db.execute(
                "CREATE TABLE rues_page (offset INTEGER PRIMARY KEY, rows INTEGER "
                "NOT NULL, sha256 TEXT NOT NULL UNIQUE)"
            )
            if self.traversal is not None:
                # New-generation-only auxiliary tables; old R2 readers ignore them.
                # Raw boundary IDs + per-generation HMAC key NEVER enter manifests,
                # status/checkpoints, discovery or operator stdout.
                self.db.execute("CREATE TABLE rues_traversal_key (key BLOB NOT NULL)")
                self.db.execute("INSERT INTO rues_traversal_key VALUES (?)", (self.cursor_key,))
                self.db.execute(
                    "CREATE TABLE rues_continuation (offset INTEGER PRIMARY KEY, "
                    "cursor_in TEXT, cursor_out TEXT, receipt TEXT NOT NULL)"
                )
            # Reserve room for a rollback journal as large as the database, old
            # generation and spools. Conservative rather than relying on free space alone.
            old_size = sum(p.stat().st_size for p in self.target.parent.rglob("*") if p.is_file())
            budget = (self.MAX_DISK - old_size - self.RESERVE) // 2
            require(budget > self.RESERVE, "DIRECTORY_DISK_BOUND")
            page_size = self.db.execute("PRAGMA page_size").fetchone()[0]
            self.db.execute(f"PRAGMA max_page_count={budget // page_size}")
        except BaseException:
            self.close()
            raise

    def _resources(self):
        require(time.monotonic() < self.deadline, "DIRECTORY_DEADLINE")
        used = 0
        for p in self.target.parent.rglob("*"):
            require(not p.is_symlink(), "DIRECTORY_PATH_UNSAFE")
            if p.is_file():
                used += p.stat().st_size
        require(used + self.RESERVE <= self.MAX_DISK, "DIRECTORY_DISK_BOUND")
        require(shutil.disk_usage(self.target.parent).free > self.RESERVE, "DIRECTORY_DISK_FULL")

    def _cursor_hash(self, value):
        return (
            None
            if value is None
            else hmac.new(self.cursor_key, value.encode(), hashlib.sha256).hexdigest()
        )

    def _continuation(self, rows, query, sha256, *, terminal=False):
        return {
            "version": "socrata-id-keyset/2",
            "traversal_contract_sha256": self.traversal["contract_sha256"],
            "source_id": self.manifest["source_id"],
            "revision_id": self.manifest["revision_id"],
            "logical_offset": self.offset,
            "rows": len(rows),
            "body_sha256": sha256,
            "order": ":id",
            "cursor_in_hmac_sha256": self._cursor_hash(self.cursor),
            "cursor_out_hmac_sha256": self._cursor_hash(rows[-1] if rows else self.cursor),
            "query_hmac_sha256": hmac.new(
                self.cursor_key, json_text(query).encode(), hashlib.sha256
            ).hexdigest(),
            "ordered_row_ids_hmac_sha256": hmac.new(
                self.cursor_key, json_text(rows).encode(), hashlib.sha256
            ).hexdigest(),
            "terminal": terminal,
        }

    def record_terminal(self, payload, *, cursor, query, sha256):
        self._resources()
        require(
            self.traversal is not None
            and self.terminal is None
            and self.offset == self.manifest["expected_rows"]
            and payload == []
            and cursor == self.cursor
            and query == rues_keyset_query(self.traversal, self.cursor, 1)
            and re.fullmatch(r"[a-f0-9]{64}", sha256),
            "DIRECTORY_TERMINAL_INVALID",
        )
        receipt = self._continuation([], query, sha256, terminal=True)
        self.db.execute(
            "INSERT INTO rues_continuation VALUES (?,?,?,?)",
            (self.offset, self.cursor, self.cursor, json_text(receipt)),
        )
        self.terminal = receipt
        return dict(receipt)

    def add_page(
        self,
        projected: dict,
        *,
        offset: int,
        sha256: str,
        cursor: str | None = None,
        query: list | None = None,
    ) -> None:
        self._resources()
        rows, observations = projected["row_ids"], projected["observations"]
        row_set = set(rows)
        page_rows = RUES_PAGE_SIZE if self.traversal is not None else 5000
        require(
            offset == self.offset
            and len(rows) == min(page_rows, self.manifest["expected_rows"] - offset)
            and 0 < len(rows) <= page_rows,
            "DIRECTORY_SHORT_PAGE",
        )
        require(
            len(rows) == len(row_set)
            and all(isinstance(r, str) and re.fullmatch(r"[!-~]{1,100}", r) for r in rows),
            "DIRECTORY_DUPLICATE_SOURCE_ROW",
        )
        require(re.fullmatch(r"[a-f0-9]{64}", sha256) is not None, "DIRECTORY_EVIDENCE_INVALID")
        continuation = None
        if self.traversal is not None:
            require(
                self.terminal is None
                and cursor == self.cursor
                and query == rues_keyset_query(self.traversal, self.cursor)
                and cursor not in row_set,
                "DIRECTORY_CONTINUATION_INVALID",
            )
            # Also validate the NEXT cursor without converting/sorting it.
            rues_keyset_query(self.traversal, rows[-1])
            continuation = self._continuation(rows, query, sha256)
        else:
            require(cursor is None and query is None, "DIRECTORY_TRAVERSAL_INVALID")
        exclusions = projected["exclusions"]
        require(
            set(exclusions) == set(self.exclusions)
            and all(type(n) is int and n >= 0 for n in exclusions.values())
            and sum(exclusions.values()) == projected["excluded_rows"]
            and len(observations) + sum(exclusions.values()) == len(rows),
            "DIRECTORY_COUNT_INVALID",
        )
        self.db.execute("BEGIN IMMEDIATE")
        try:
            if continuation is None:
                self.db.executemany("INSERT INTO rues_seen VALUES (?)", ((r,) for r in rows))
            else:
                self.db.executemany(
                    "INSERT INTO rues_seen VALUES (?,?)",
                    ((r, offset + i) for i, r in enumerate(rows)),
                )
                self.db.execute(
                    "INSERT INTO rues_continuation VALUES (?,?,?,?)",
                    (offset, self.cursor, rows[-1], json_text(continuation)),
                )
            self.db.execute("INSERT INTO rues_page VALUES (?,?,?)", (offset, len(rows), sha256))
            for o in observations:
                require(
                    o["source_row_id"] in row_set
                    and o["source_id"] == self.manifest["source_id"]
                    and o["revision_id"] == self.manifest["revision_id"]
                    and o["page_sha256"] == sha256,
                    "DIRECTORY_EVIDENCE_INVALID",
                )
                fields = o["source_fields"]
                require(
                    set(fields)
                    == {
                        "codigo_camara",
                        "camara_comercio",
                        "matricula",
                        "razon_social",
                        "nit",
                        "digito_verificacion",
                        "codigo_organizacion_juridica",
                        "organizacion_juridica",
                        "codigo_categoria_matricula",
                        "categoria_matricula",
                        "codigo_estado_matricula",
                        "estado_matricula",
                    },
                    "DIRECTORY_ROW_FIELDS",
                )
                binding = self.manifest["source_revision"]
                require(
                    fields["codigo_categoria_matricula"] == binding["category_code"] == "01"
                    and fields["categoria_matricula"] == binding["category_label"]
                    and fields["codigo_organizacion_juridica"] in binding["legal_forms"]
                    and fields["organizacion_juridica"]
                    == binding["legal_forms"][fields["codigo_organizacion_juridica"]],
                    "DIRECTORY_CORPORATE_FILTER_DRIFT",
                )
                identity = [
                    self.manifest["source_id"],
                    fields["codigo_camara"],
                    fields["matricula"],
                    o["nit_base"],
                    o["check_digit"],
                    o["name"],
                ]
                require(
                    o["candidate_id"]
                    == "company-candidate-"
                    + hashlib.sha256(json_text(identity).encode()).hexdigest(),
                    "DIRECTORY_CANDIDATE_INVALID",
                )
                require(
                    fields["nit"] == o["nit_base"]
                    and fields["razon_social"] == o["name"]
                    and fields["digito_verificacion"] == o["check_digit"]
                    and o["check_digit"] == o["calculated_check_digit"]
                    and re.fullmatch(r"[89][0-9]{8}", o["nit_base"]),
                    "DIRECTORY_NIT_INVALID",
                )
                remainder = (
                    sum(
                        int(n) * w
                        for n, w in zip(
                            o["nit_base"], (41, 37, 29, 23, 19, 17, 13, 7, 3), strict=True
                        )
                    )
                    % 11
                )
                require(
                    o["check_digit"] == str(remainder if remainder < 2 else 11 - remainder),
                    "DIRECTORY_DV_INVALID",
                )
                candidate = (
                    o["candidate_id"],
                    o["name"],
                    o["normalized_name"],
                    o["nit_base"],
                    o["calculated_check_digit"],
                )
                inserted = self.db.execute(
                    "INSERT OR IGNORE INTO directory_candidate VALUES (?,?,?,?,?)", candidate
                ).rowcount
                if inserted:
                    self.db.execute(
                        "INSERT INTO directory_fts(candidate_id,name) VALUES (?,?)",
                        (candidate[0], candidate[2]),
                    )
                else:
                    require(
                        tuple(
                            self.db.execute(
                                "SELECT * FROM directory_candidate WHERE candidate_id=?",
                                (candidate[0],),
                            ).fetchone()
                        )
                        == candidate
                    )
                self.db.execute(
                    "INSERT INTO directory_observation VALUES (?,?,?)",
                    (
                        o["source_row_id"],
                        o["candidate_id"],
                        json_text({"source_fields": fields, "page_offset": offset}),
                    ),
                )
            self._resources()
            self.db.execute("COMMIT")
        except BaseException:
            if self.db.in_transaction:
                self.db.execute("ROLLBACK")
            raise
        self.offset += len(rows)
        if continuation is not None:
            self.cursor, self.last_continuation = rows[-1], continuation
        for reason, count in exclusions.items():
            self.exclusions[reason] += count

    def finish(self, manifest: dict) -> dict:
        self._resources()
        require(
            all(
                manifest.get(k) == self.manifest[k]
                for k in ("source_id", "revision_id", "expected_rows", "source_revision", "filter")
            ),
            "DIRECTORY_REVISION_DRIFT",
        )
        require(
            manifest.get("status") == "complete"
            and manifest.get("revision_rechecked") is True
            and manifest.get("terminal_empty_page") is True,
            "DIRECTORY_SNAPSHOT_INVALID",
        )
        require(
            self.offset == manifest["expected_rows"] == manifest.get("fetched_rows")
            and self.db.execute("SELECT count(*) FROM rues_seen").fetchone()[0] == self.offset
        )
        binding = manifest["source_revision"]
        require(
            binding["source_id"] == manifest["source_id"]
            and binding["filter"] == manifest["filter"]
            and binding["revision_id"]
            == manifest["revision_id"]
            == hashlib.sha256(
                json_text({k: v for k, v in binding.items() if k != "revision_id"}).encode()
            ).hexdigest(),
            "DIRECTORY_EVIDENCE_INVALID",
        )
        require(
            manifest.get("exclusions") == self.exclusions
            and manifest.get("excluded_rows") == sum(self.exclusions.values())
        )
        require(
            type(manifest.get("source_bytes")) is int and 0 < manifest["source_bytes"] <= 1 << 30,
            "DIRECTORY_BYTES_BOUND",
        )
        require(datetime.fromisoformat(manifest["observed_at"]).tzinfo is not None)
        actual_pages = [
            {"offset": r[0], "rows": r[1], "sha256": r[2]}
            for r in self.db.execute("SELECT offset,rows,sha256 FROM rues_page ORDER BY offset")
        ]
        require(
            actual_pages
            == [{k: p[k] for k in ("offset", "rows", "sha256")} for p in manifest["pages"]],
            "DIRECTORY_PAGE_EVIDENCE_INVALID",
        )
        if self.traversal is not None:
            require(
                manifest.get("traversal") == self.traversal
                and manifest.get("worker_identity") == self.manifest["worker_identity"]
                and self.terminal is not None
                and manifest.get("terminal_continuation") == self.terminal
                and manifest.get("tail_sha256") == self.terminal["body_sha256"],
                "DIRECTORY_CONTINUATION_INVALID",
            )
            require(
                self.db.execute("SELECT key FROM rues_traversal_key").fetchall()
                == [(self.cursor_key,)],
                "DIRECTORY_CONTINUATION_INVALID",
            )
            stored = self.db.execute(
                "SELECT offset,cursor_in,cursor_out,receipt FROM rues_continuation ORDER BY offset"
            ).fetchall()
            require(len(stored) == len(manifest["pages"]) + 1, "DIRECTORY_CONTINUATION_INVALID")
            previous = None
            for record, page in zip(stored, [*manifest["pages"], None], strict=True):
                self._resources()
                offset, cursor_in, cursor_out, receipt_text = record
                receipt = json.loads(receipt_text)
                terminal = page is None
                require(cursor_in == previous, "DIRECTORY_CONTINUATION_INVALID")
                # Recompute ordered ID hashes from private ordinals, not lexical IDs.
                ids = [
                    r[0]
                    for r in self.db.execute(
                        "SELECT source_row_id FROM rues_seen WHERE ordinal>=? AND ordinal<? "
                        "ORDER BY ordinal",
                        (offset, offset + (0 if terminal else page["rows"])),
                    )
                ]
                require(
                    len(ids) == (0 if terminal else page["rows"]), "DIRECTORY_CONTINUATION_INVALID"
                )
                require(
                    cursor_out == (cursor_in if terminal else ids[-1]),
                    "DIRECTORY_CONTINUATION_INVALID",
                )
                query = rues_keyset_query(
                    self.traversal, cursor_in, 1 if terminal else RUES_PAGE_SIZE
                )
                require(
                    receipt == (self.terminal if terminal else page.get("continuation"))
                    and receipt["version"] == self.traversal["version"]
                    and receipt["traversal_contract_sha256"] == self.traversal["contract_sha256"]
                    and receipt["source_id"] == self.manifest["source_id"]
                    and receipt["revision_id"] == self.manifest["revision_id"]
                    and receipt["order"] == ":id"
                    and receipt["terminal"] is terminal
                    and receipt["logical_offset"] == offset
                    and receipt["rows"] == len(ids)
                    and receipt["cursor_in_hmac_sha256"] == self._cursor_hash(cursor_in)
                    and receipt["cursor_out_hmac_sha256"] == self._cursor_hash(cursor_out)
                    and receipt["query_hmac_sha256"]
                    == hmac.new(
                        self.cursor_key, json_text(query).encode(), hashlib.sha256
                    ).hexdigest()
                    and receipt["ordered_row_ids_hmac_sha256"]
                    == hmac.new(
                        self.cursor_key, json_text(ids).encode(), hashlib.sha256
                    ).hexdigest()
                    and receipt["body_sha256"]
                    == (manifest["tail_sha256"] if terminal else page["sha256"]),
                    "DIRECTORY_CONTINUATION_INVALID",
                )
                previous = cursor_out
        retained = {
            **manifest,
            "candidate_count": self.db.execute(
                "SELECT count(*) FROM directory_candidate"
            ).fetchone()[0],
            "retained_observations": self.db.execute(
                "SELECT count(*) FROM directory_observation"
            ).fetchone()[0],
        }
        require(
            retained["retained_observations"] > 0
            and retained["retained_observations"] + sum(self.exclusions.values()) == self.offset
        )
        require(self.db.execute("PRAGMA foreign_key_check").fetchone() is None)
        self.db.execute("INSERT INTO directory_fts(directory_fts) VALUES ('integrity-check')")
        require(self.db.execute("PRAGMA integrity_check").fetchone()[0] == "ok")
        self.db.execute("INSERT INTO directory_snapshot VALUES (1,?)", (json_text(retained),))
        self.db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        self.db.close()
        self.db = None
        self._resources()
        require(not self.target.is_symlink(), "DIRECTORY_PATH_UNSAFE")
        with self.path.open("rb") as stream:
            os.fsync(stream.fileno())
        os.replace(self.path, self.target)
        fd = os.open(self.target.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        return retained

    def close(self):
        if self.db is not None:
            self.db.close()
            self.db = None
        self.temporary.cleanup()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
