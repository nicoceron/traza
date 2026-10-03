"""Standalone stdlib helper embedded in prior/new image Jobs by the operators.

No application imports, DuckDB attachment, network access or configurable live
database paths. The caller must prove writer absence before backup or restore.
"""

# ruff: noqa: S603 -- exact frozen promotion command supplied by guarded operator.

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
from pathlib import Path

STATES = {name: Path(f"/srv/cpdi/state/{name}.sqlite") for name in ("app", "catalog")}
LAKE = Path("/srv/cpdi/state/ducklake_catalog.sqlite")
BACKUPS = Path("/srv/cpdi/work/release-backups")
RUNTIME = Path("/app")
GENERATIONS = Path("/srv/cpdi/state/company-directory/generations")
SIDECARS = ("", "-wal", "-shm", "-journal")


def require(ok, code):
    if not ok:
        raise RuntimeError("PAIRED_STATE_REFUSED:" + code)


def safe(path, *, exists=True):
    path = Path(path)
    require(path.is_absolute() and path.resolve() == path, "PATH_NOT_CANONICAL")
    require(not any(p.is_symlink() for p in (path, *path.parents)), "SYMLINK")
    if exists:
        require(path.is_file(), "FILE_MISSING:" + path.name)
    return path


def digest(path):
    with safe(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def durable(*paths):
    for path in paths:
        fd = os.open(safe(path, exists=False), os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def write_new(path, value):
    with safe(path, exists=False).open("x") as stream:
        json.dump(value, stream, sort_keys=True)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    durable(path.parent)


def content(path, *, migrations=True):
    path = safe(path)
    for suffix in SIDECARS[1:]:
        safe(Path(str(path) + suffix), exists=False)
    connection = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    try:
        connection.execute("BEGIN")
        integrity = connection.execute("PRAGMA integrity_check").fetchall()
        require(integrity == [("ok",)], "INTEGRITY:" + path.name)
        require(
            connection.execute("PRAGMA foreign_key_check").fetchone() is None,
            "FOREIGN_KEY_INTEGRITY:" + path.name,
        )
        # Keep the exact historical newline-joined fingerprint without retaining
        # the complete SQL dump and its encoded copy in the bounded helper.
        fingerprint = hashlib.sha256()
        separator = b""
        for statement in connection.iterdump():
            fingerprint.update(separator)
            fingerprint.update(statement.encode())
            separator = b"\n"
        value = {"content_sha256": fingerprint.hexdigest()}
        if migrations:
            rows = connection.execute(
                "SELECT migration_id, sha256 FROM schema_migration ORDER BY migration_id"
            ).fetchall()
            require(rows and len(dict(rows)) == len(rows), "MIGRATION_INVENTORY")
            value["migration_sha256"] = dict(rows)
        return value
    finally:
        connection.close()


def private_list_purges(path):
    """Verify receipt-bound tombstones before trusting a restoration candidate.

    This inventory contains identifiers and receipt hashes only. It cannot prove
    that an independently retained inventory is the latest or erase backup bytes.
    """
    path = safe(path)
    connection = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA query_only=ON")
        connection.execute("BEGIN")
        exists = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='private_list_purge'"
        ).fetchone()
        if exists is None:
            require(
                not connection.execute(
                    "SELECT 1 FROM schema_migration WHERE migration_id='p05_0036'"
                ).fetchone(),
                "PURGE_TABLE_MISSING",
            )
            return {}
        result = {}
        for row in connection.execute(
            "SELECT * FROM private_list_purge ORDER BY tenant_id,list_id LIMIT 100001"
        ):
            require(len(result) < 100000, "PURGE_INVENTORY_LIMIT")
            value = json.loads(row["payload_json"])
            claimed = value.pop("sha256")
            calculated = hashlib.sha256(
                json.dumps(
                    value,
                    sort_keys=True,
                    ensure_ascii=False,
                    allow_nan=False,
                    separators=(",", ":"),
                ).encode("utf-8")
            ).hexdigest()
            require(claimed == calculated == row["sha256"], "PURGE_RECEIPT_HASH")
            require(
                value["schema_version"] == "private-list-purge-receipt/1"
                and value["scope"] == "current_sqlite_entry_payloads_and_match_keys"
                and value["tenant_id"] == row["tenant_id"]
                and value["list_id"] == row["list_id"]
                and value["list_revision"] == row["list_revision"]
                and value["removed_by"] == row["principal_id"],
                "PURGE_RECEIPT_BINDING",
            )
            args = (row["tenant_id"], row["list_id"])
            head = connection.execute(
                "SELECT sha256 FROM private_list_revision "
                "WHERE tenant_id=? AND list_id=? AND revision=?",
                (*args, row["list_revision"]),
            ).fetchone()
            require(head and head[0] == value["list_sha256"], "PURGE_LIST_BINDING")
            counts = connection.execute(
                "SELECT count(*),coalesce(sum(payload_json<>'{\"purged\":true}'),0) "
                "FROM private_list_entry_revision WHERE tenant_id=? AND list_id=?",
                args,
            ).fetchone()
            require(
                tuple(counts) == (value["entry_payloads_removed"], 0)
                and connection.execute(
                    "SELECT count(*) FROM private_list_match_key WHERE tenant_id=? AND list_id=?",
                    args,
                ).fetchone()[0]
                == 0,
                "PURGED_CONTENT_RETURNED",
            )
            result[row["tenant_id"] + "/" + row["list_id"]] = claimed
        return result
    finally:
        connection.close()


def require_retained_purges(required, candidate):
    require(
        isinstance(required, dict)
        and all(candidate.get(key) == value for key, value in required.items()),
        "RESTORE_WOULD_FORGET_PRIVATE_LIST_PURGE",
    )


def document_purges(path):
    """Metadata-only submitted-document removal inventory from a healthy DB/candidate.

    This is never called on the failed live database during restore. A candidate's
    own inventory cannot establish freshness; compare an independently pinned export.
    """
    connection = sqlite3.connect(safe(path).as_uri() + "?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA query_only=ON")
        connection.execute("BEGIN")
        exists = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='document_revision'"
        ).fetchone()
        if exists is None:
            require(
                not connection.execute(
                    "SELECT 1 FROM schema_migration WHERE migration_id='p05_0020'"
                ).fetchone(),
                "DOCUMENT_PURGE_TABLE_MISSING",
            )
            return {}
        result = {}
        for item in connection.execute(
            "SELECT tenant_id,document_id,min(revision) AS revision FROM document_revision "
            "WHERE json_type(payload_json,'$.deletion.retention')='object' "
            "GROUP BY tenant_id,document_id ORDER BY tenant_id,document_id LIMIT 100001"
        ):
            require(len(result) < 100000, "DOCUMENT_PURGE_INVENTORY_LIMIT")
            args = (item["tenant_id"], item["document_id"])

            def retained(revision, args=args):
                row = connection.execute(
                    "SELECT * FROM document_revision WHERE tenant_id=? AND document_id=? "
                    "AND revision=?",
                    (*args, revision),
                ).fetchone()
                require(row is not None, "DOCUMENT_PURGE_REVISION_MISSING")
                value = json.loads(row["payload_json"])
                claimed = value.pop("sha256")
                require(canonical_hash(value) == claimed == row["sha256"], "DOCUMENT_PURGE_HASH")
                require(
                    value["schema_version"] == "tenant-document/1"
                    and (value["tenant_id"], value["document_id"]) == args
                    and value["case_id"] == row["case_id"]
                    and value["revision"] == row["revision"]
                    and value["quarantine"] == row["quarantine"],
                    "DOCUMENT_PURGE_BINDING",
                )
                previous = connection.execute(
                    "SELECT sha256 FROM document_revision WHERE tenant_id=? AND document_id=? "
                    "AND revision=?",
                    (*args, revision - 1),
                ).fetchone()
                require(
                    previous is not None and value["previous_sha256"] == previous[0],
                    "DOCUMENT_PURGE_PREVIOUS",
                )
                return value, claimed

            admission, admission_hash = retained(item["revision"])
            deletion = admission["deletion"]
            binding = deletion["retention"]
            require(
                admission["quarantine"] == "deletion_pending"
                and deletion["object_deleted"] is False
                and deletion["object_deleted_at"] is None
                and binding["document_revision"] == item["revision"] - 1
                and binding["document_sha256"] == admission["previous_sha256"]
                and deletion["object_sha256"] == admission["object"]["sha256"]
                and deletion["object_size_bytes"] == admission["object"]["size_bytes"],
                "DOCUMENT_PURGE_ADMISSION",
            )
            command = connection.execute(
                "SELECT 1 FROM document_operation WHERE tenant_id=? AND resource_id=? "
                "AND resource_type='document' AND action='document.retention' "
                "AND revision=? AND actor_id=?",
                (*args, item["revision"], deletion["requested_by"]),
            ).fetchone()
            submission = connection.execute(
                "SELECT case_id,sha256 FROM kyb_submission WHERE tenant_id=? AND receipt_id=?",
                (args[0], binding["submission_id"]),
            ).fetchone()
            require(
                command
                and submission
                and tuple(submission) == (admission["case_id"], binding["submission_sha256"]),
                "DOCUMENT_PURGE_SUBMISSION",
            )
            require(
                not connection.execute(
                    "SELECT 1 FROM document_content WHERE tenant_id=? AND document_id=? LIMIT 1",
                    args,
                ).fetchone(),
                "DOCUMENT_PURGED_CONTENT_RETURNED",
            )
            state = connection.execute(
                "SELECT revision,quarantine FROM document_state "
                "WHERE tenant_id=? AND document_id=?",
                args,
            ).fetchone()
            require(state and state["revision"] >= item["revision"], "DOCUMENT_PURGE_HEAD")
            head, head_hash = retained(state["revision"])
            current = dict(head["deletion"])
            complete, completed_at = current.pop("object_deleted"), current.pop("object_deleted_at")
            original = {
                key: value
                for key, value in deletion.items()
                if key not in {"object_deleted", "object_deleted_at"}
            }
            require(
                current == original
                and head["object"] == admission["object"]
                and head["case_id"] == admission["case_id"]
                and head["quarantine"] == state["quarantine"]
                and (
                    (complete is True and completed_at and state["quarantine"] == "deleted")
                    or (
                        complete is False
                        and completed_at is None
                        and state["quarantine"] == "deletion_pending"
                    )
                ),
                "DOCUMENT_PURGE_HEAD",
            )
            result[args[0] + "/" + args[1]] = {
                "admission_revision": item["revision"],
                "admission_sha256": admission_hash,
                "completion_sha256": head_hash if complete else None,
            }
        return result
    finally:
        connection.close()


def require_retained_document_purges(required, candidate):
    require(
        isinstance(required, dict) and len(required) <= 100000, "DOCUMENT_PURGE_INVENTORY_SCHEMA"
    )
    for key, value in required.items():
        require(
            isinstance(value, dict)
            and set(value) == {"admission_revision", "admission_sha256", "completion_sha256"}
            and isinstance(value["admission_revision"], int)
            and value["admission_revision"] >= 2
            and isinstance(value["admission_sha256"], str)
            and re.fullmatch(r"[a-f0-9]{64}", value["admission_sha256"])
            and (
                value["completion_sha256"] is None
                or (
                    isinstance(value["completion_sha256"], str)
                    and re.fullmatch(r"[a-f0-9]{64}", value["completion_sha256"])
                )
            ),
            "DOCUMENT_PURGE_INVENTORY_SCHEMA",
        )
        actual = candidate.get(key)
        require(
            actual
            and actual["admission_revision"] == value["admission_revision"]
            and actual["admission_sha256"] == value["admission_sha256"]
            and (
                value["completion_sha256"] is None
                or actual["completion_sha256"] == value["completion_sha256"]
            ),
            "RESTORE_WOULD_FORGET_DOCUMENT_PURGE",
        )


def runtime():
    native = list(RUNTIME.glob(".venv/lib/python3.12/site-packages/_duckdb*.so"))
    require(len(native) == 1, "DUCKDB_NATIVE_LIBRARY")
    extensions = []
    # INSTALL/LOAD sqlite is an alias; the official physical extension filename
    # in the retained linux/amd64 images is sqlite_scanner.duckdb_extension.
    for name in ("ducklake", "sqlite_scanner", "spatial"):
        files = list(RUNTIME.glob(f".duckdb/extensions/*/*/{name}.duckdb_extension"))
        require(len(files) == 1, "DUCKDB_EXTENSION:" + name)
        extensions.extend(files)
    return {str(p.relative_to(RUNTIME)): digest(p) for p in sorted(native + extensions)}


def live():
    return {name: content(path) for name, path in STATES.items()}


def report_purges(database, *, objects=False):
    """Validate report-removal evidence in a healthy DB or sealed candidate, never failed live."""
    connection = sqlite3.connect(safe(database).as_uri() + "?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA query_only=ON")
        connection.execute("BEGIN")
        present = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='report_removal_admission'"
        ).fetchone()
        if not present:
            latest = connection.execute(
                "SELECT max(migration_id) FROM schema_migration"
            ).fetchone()[0]
            require(latest is not None and latest < "p05_0038", "REPORT_PURGE_TABLE_MISSING")
            return ({}, []) if objects else {}

        def signed(raw):
            require(isinstance(raw, dict), "REPORT_PURGE_RECEIPT_SCHEMA")
            body = dict(raw)
            claimed = body.pop("sha256", None)
            require(
                isinstance(claimed, str)
                and re.fullmatch(r"[a-f0-9]{64}", claimed)
                and canonical_hash(body) == claimed,
                "REPORT_PURGE_RECEIPT_HASH",
            )
            return raw

        result, removed = {}, []
        for row in connection.execute(
            "SELECT * FROM report_removal_admission ORDER BY sha256 LIMIT 10001"
        ):
            require(len(result) < 10000, "REPORT_PURGE_INVENTORY_LIMIT")
            admission = signed(json.loads(row["payload_json"]))
            plan = signed(admission["plan"])
            require(
                admission["schema_version"] == "report-removal-admission/1"
                and plan["schema_version"] == "report-retention-plan/1"
                and not plan["blockers"]
                and admission["created_by"] == plan["principal_id"]
                and (
                    admission["sha256"],
                    plan["tenant_id"],
                    plan["case_id"],
                    plan["selected_report_id"],
                    admission["created_by"],
                    admission["key_sha256"],
                    admission["request_sha256"],
                )
                == (
                    row["sha256"],
                    row["tenant_id"],
                    row["case_id"],
                    row["selected_report_id"],
                    row["principal_id"],
                    row["key_sha256"],
                    row["request_sha256"],
                ),
                "REPORT_PURGE_ADMISSION_BINDING",
            )
            family = plan["family"]
            require(isinstance(family, list) and 1 <= len(family) <= 21, "REPORT_PURGE_FAMILY")
            ids = [m["report_id"] for m in family]
            require(
                all(
                    isinstance(i, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,159}", i)
                    for i in ids
                )
                and ids == sorted(set(ids))
                and plan["selected_report_id"] in ids,
                "REPORT_PURGE_FAMILY",
            )
            members = [
                r[0]
                for r in connection.execute(
                    "SELECT report_id FROM report_removal_member WHERE admission_sha256=? "
                    "ORDER BY report_id",
                    (admission["sha256"],),
                )
            ]
            require(members == ids, "REPORT_PURGE_MEMBERSHIP")
            expected = {}
            for member in family:
                retained = connection.execute(
                    "SELECT r.payload_json,r.request_hash,w.revision,w.case_id,w.tenant_id "
                    "FROM reports_report_request r JOIN work_report w ON r.report_id=w.report_id "
                    "AND r.tenant_id=w.tenant_id WHERE r.report_id=?",
                    (member["report_id"],),
                ).fetchone()
                require(
                    retained
                    and canonical_hash(json.loads(retained["payload_json"]))
                    == member["report_state_sha256"]
                    and retained["request_hash"] == member["request_sha256"]
                    and (retained["revision"], retained["case_id"], retained["tenant_id"])
                    == (member["case_revision"], plan["case_id"], plan["tenant_id"]),
                    "REPORT_PURGE_RETAINED_BINDING",
                )
                artifacts = member["artifacts"]
                require(
                    isinstance(artifacts, list)
                    and len(artifacts) == 4
                    and {a["kind"] for a in artifacts}
                    == {"input_json", "evidence_json", "html", "pdf"},
                    "REPORT_PURGE_ARTIFACT_SCOPE",
                )
                for artifact in artifacts:
                    digest_value = artifact["artifact_hash"]["hex_digest"]
                    reference = artifact["object"]
                    require(
                        artifact["artifact_hash"] == reference["sha256"]
                        and artifact["artifact_hash"]["algorithm"] == "sha256"
                        and re.fullmatch(r"[a-f0-9]{64}", digest_value)
                        and reference["key"]
                        == f"reports/{member['report_id']}/{artifact['kind']}/{digest_value}"
                        and type(reference["size_bytes"]) is int
                        and 0 <= reference["size_bytes"] <= 100000000,
                        "REPORT_PURGE_ARTIFACT_SCOPE",
                    )
                    expected[(member["report_id"], artifact["kind"])] = artifact
            require(
                plan["artifact_count"] == len(expected)
                and plan["artifact_bytes"]
                == sum(a["object"]["size_bytes"] for a in expected.values())
                and plan["artifact_bytes"] <= 100000000,
                "REPORT_PURGE_ARTIFACT_SCOPE",
            )
            last, confirmed = {}, {}
            for index, outcome_row in enumerate(
                connection.execute(
                    "SELECT * FROM report_removal_outcome WHERE admission_sha256=? "
                    "ORDER BY sequence LIMIT 8401",
                    (admission["sha256"],),
                )
            ):
                require(index < 8400, "REPORT_PURGE_OUTCOME_LIMIT")
                outcome = signed(json.loads(outcome_row["payload_json"]))
                key = (outcome["report_id"], outcome["artifact_kind"])
                require(
                    key in expected
                    and (
                        outcome["admission_sha256"],
                        outcome["report_id"],
                        outcome["artifact_kind"],
                        outcome["outcome"],
                        outcome["sha256"],
                    )
                    == (
                        admission["sha256"],
                        outcome_row["report_id"],
                        outcome_row["artifact_kind"],
                        outcome_row["outcome"],
                        outcome_row["sha256"],
                    )
                    and outcome["object_sha256"] == expected[key]["artifact_hash"]["hex_digest"]
                    and outcome["outcome"] in {"deleted", "already_absent", "failed"}
                    and (outcome["outcome"] == "failed") == (outcome["safe_code"] is not None)
                    and (key not in last or last[key] == "failed"),
                    "REPORT_PURGE_OUTCOME_BINDING",
                )
                last[key] = outcome["outcome"]
                if outcome["outcome"] != "failed":
                    confirmed[outcome["report_id"] + "/" + outcome["artifact_kind"]] = outcome[
                        "sha256"
                    ]
                    removed.append((outcome["report_id"], expected[key]))
            result[admission["sha256"]] = {
                "members_sha256": canonical_hash(members),
                "confirmed": confirmed,
            }
        require(
            not connection.execute(
                "SELECT 1 FROM report_removal_member m LEFT JOIN report_removal_admission a "
                "ON m.admission_sha256=a.sha256 WHERE a.sha256 IS NULL LIMIT 1"
            ).fetchone(),
            "REPORT_PURGE_ORPHAN_MEMBER",
        )
        return (result, removed) if objects else result
    finally:
        connection.close()


def require_retained_report_purges(required, candidate):
    require(isinstance(required, dict) and len(required) <= 10000, "REPORT_PURGE_INVENTORY_SCHEMA")
    for key, value in required.items():
        actual = candidate.get(key)
        require(
            isinstance(key, str)
            and re.fullmatch(r"[a-f0-9]{64}", key)
            and isinstance(value, dict)
            and set(value) == {"members_sha256", "confirmed"}
            and isinstance(value["members_sha256"], str)
            and re.fullmatch(r"[a-f0-9]{64}", value["members_sha256"])
            and isinstance(value["confirmed"], dict)
            and len(value["confirmed"]) <= 84
            and all(
                isinstance(k, str)
                and re.fullmatch(
                    r"[A-Za-z0-9][A-Za-z0-9._:-]{0,159}/(?:pdf|html|input_json|evidence_json)", k
                )
                and isinstance(v, str)
                and re.fullmatch(r"[a-f0-9]{64}", v)
                for k, v in value["confirmed"].items()
            ),
            "REPORT_PURGE_INVENTORY_SCHEMA",
        )
        require(
            actual
            and actual["members_sha256"] == value["members_sha256"]
            and all(actual["confirmed"].get(k) == v for k, v in value["confirmed"].items()),
            "RESTORE_WOULD_FORGET_REPORT_PURGE",
        )


def canonical_hash(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()


def generation_files(catalog):
    """P04_0003 retained-file closure; no application imports or artifact writes.

    Enumerating every immutable row covers current/previous pointers, promotion
    history and staged candidates. Unknown future schemas fail closed.
    """
    connection = sqlite3.connect(safe(catalog).as_uri() + "?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("BEGIN")
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name LIKE 'source_generation%'"
            )
        }
        if not tables:
            require(
                connection.execute(
                    "SELECT 1 FROM schema_migration WHERE migration_id='p04_0003'"
                ).fetchone()
                is None,
                "GENERATION_SCHEMA_MISSING",
            )
            return {}
        require(
            tables
            == {
                "source_generation",
                "source_generation_stage",
                "source_generation_head",
                "source_generation_promotion",
            },
            "GENERATION_SCHEMA_UNREVIEWED",
        )
        rows = connection.execute(
            "SELECT * FROM source_generation ORDER BY generation_id LIMIT 1001"
        ).fetchall()
        require(len(rows) <= 1000, "GENERATION_CLOSURE_COUNT_LIMIT")
        require(
            connection.execute("PRAGMA foreign_key_check").fetchone() is None,
            "GENERATION_REFERENCE_INTEGRITY",
        )
        result, verified, total = {}, {}, 0
        for row in rows:
            payload = json.loads(row["payload_json"])
            require(
                payload["schema_version"] == "source-generation/1"
                and row["projection"]
                == payload["contract"]["projection"]
                == "supersoc-company-directory/1",
                "GENERATION_CONTRACT",
            )
            body = {k: v for k, v in payload.items() if k != "sha256"}
            identity = {
                k: v
                for k, v in body.items()
                if k not in ("generation_id", "staged_at", "staged_by")
            }
            require(
                row["sha256"] == payload["sha256"] == canonical_hash(body)
                and row["generation_id"]
                == payload["generation_id"]
                == "generation-" + canonical_hash(identity)
                and row["artifact_sha256"] == payload["artifact_sha256"]
                and row["artifact_bytes"] == payload["artifact_bytes"],
                "GENERATION_ROW_BINDING",
            )
            require(
                bool(re.fullmatch(r"[a-f0-9]{64}", row["artifact_sha256"]))
                and 0 < row["artifact_bytes"] <= 100_000_000,
                "GENERATION_FILE_BINDING",
            )
            if row["artifact_sha256"] not in verified:
                total += row["artifact_bytes"]
            require(total <= 1_000_000_000, "GENERATION_CLOSURE_BYTES_LIMIT")
            path = safe(GENERATIONS / (row["artifact_sha256"] + ".sqlite"))
            require(
                not any(Path(str(path) + suffix).exists() for suffix in SIDECARS[1:]),
                "GENERATION_SIDECAR",
            )
            cached = verified.get(row["artifact_sha256"])
            if cached is not None:
                require(
                    path.stat() == cached and cached.st_size == row["artifact_bytes"],
                    "GENERATION_BYTES_CHANGED",
                )
            else:
                with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as stream:
                    before = os.fstat(stream.fileno())
                    require(
                        stat.S_ISREG(before.st_mode) and before.st_size == row["artifact_bytes"],
                        "GENERATION_SIZE",
                    )
                    digest, consumed = hashlib.sha256(), 0
                    while chunk := stream.read(1024 * 1024):
                        consumed += len(chunk)
                        require(consumed <= row["artifact_bytes"], "GENERATION_SIZE_CHANGED")
                        digest.update(chunk)

                    def identity_of(value):
                        return (
                            value.st_dev,
                            value.st_ino,
                            value.st_size,
                            value.st_mtime_ns,
                            value.st_ctime_ns,
                        )

                    require(
                        identity_of(before)
                        == identity_of(os.fstat(stream.fileno()))
                        == identity_of(path.stat())
                        and digest.hexdigest() == row["artifact_sha256"],
                        "GENERATION_BYTES_CHANGED",
                    )
                verified[row["artifact_sha256"]] = path.stat()
            result[row["generation_id"]] = {
                "generation_sha256": row["sha256"],
                "artifact_sha256": row["artifact_sha256"],
                "artifact_bytes": row["artifact_bytes"],
            }
        return result
    finally:
        connection.close()


def validate_copy(record):
    path = safe(record["backup_path"])
    require(path.is_relative_to(BACKUPS), "BACKUP_OUTSIDE_ROOT")
    require(digest(path) == record["backup_sha256"], "BACKUP_HASH")
    require(path.stat().st_size == record["backup_bytes"], "BACKUP_SIZE")
    require(
        content(path) == {k: record[k] for k in ("content_sha256", "migration_sha256")},
        "BACKUP_CONTENT",
    )
    connection = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    try:
        require(
            connection.execute("PRAGMA journal_mode").fetchone() == ("delete",),
            "BACKUP_NOT_SELF_CONTAINED",
        )
    finally:
        connection.close()
    require(not any(Path(str(path) + suffix).exists() for suffix in SIDECARS[1:]), "BACKUP_SIDECAR")


def unchanged_lake(binding):
    require(content(LAKE, migrations=False) == binding["lake"], "DUCKLAKE_CHANGED")


def backup(binding):
    directory = safe(binding["directory"], exists=False)
    require(directory.parent == BACKUPS / binding["release"], "BACKUP_DIRECTORY")
    directory.parent.mkdir(parents=True, exist_ok=True)
    directory.mkdir()  # never overwrite an attempt, including an incomplete one
    durable(directory, directory.parent, BACKUPS)
    before, lake, engine = live(), content(LAKE, migrations=False), runtime()
    generations = generation_files(STATES["catalog"])
    require(
        {k: v["migration_sha256"] for k, v in before.items()} == binding["migrations"],
        "PRIOR_MIGRATIONS",
    )
    records = {}
    for name, path in STATES.items():
        target = directory / (name + ".sqlite")
        with target.open("xb"):
            pass
        source = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
        copy = sqlite3.connect(target)
        try:
            source.backup(copy)
            require(
                copy.execute("PRAGMA journal_mode=DELETE").fetchone() == ("delete",),
                "BACKUP_JOURNAL",
            )
        finally:
            copy.close()
            source.close()
        copied = content(target)
        require(copied == before[name], "COPY_CHANGED:" + name)
        target.chmod(0o440)
        durable(target, directory)
        records[name] = {
            **copied,
            "backup_path": str(target),
            "backup_sha256": digest(target),
            "backup_bytes": target.stat().st_size,
        }
        validate_copy(records[name])
    require(live() == before and content(LAKE, migrations=False) == lake, "LIVE_CHANGED")
    require(
        generation_files(STATES["catalog"])
        == generations
        == generation_files(Path(records["catalog"]["backup_path"])),
        "GENERATION_CLOSURE_CHANGED",
    )
    result = {
        "recovery_mode": "app-catalog",
        "stores": records,
        "lake": lake,
        "lake_runtime_sha256": engine,
        "generation_files": generations,
        "integrity": "ok",
        "live_unchanged_during_backup": True,
        "prior_activation_sha256": digest(binding["activation_path"]),
    }
    write_new(directory / "backup-set.json", result)
    return result


def fingerprint(binding):
    for record in binding["stores"].values():
        validate_copy(record)
    unchanged_lake(binding)
    require(
        generation_files(STATES["catalog"]) == binding["generation_files"],
        "GENERATION_CLOSURE_CHANGED",
    )
    require(runtime() == binding["lake_runtime_sha256"], "DUCKLAKE_RUNTIME_CHANGED")
    return {
        "stores": live(),
        "lake": binding["lake"],
        "lake_runtime_sha256": binding["lake_runtime_sha256"],
        "generation_files": binding["generation_files"],
        "backup_sha256": {k: v["backup_sha256"] for k, v in binding["stores"].items()},
        "activation_sha256": digest(binding["activation_path"]),
    }


def promote(binding, command):
    # Check the new engine before invoking any new application initialization.
    require(runtime() == binding["lake_runtime_sha256"], "DUCKLAKE_RUNTIME_CHANGED")
    unchanged_lake(binding)
    require(
        generation_files(STATES["catalog"]) == binding["generation_files"],
        "GENERATION_CLOSURE_CHANGED",
    )
    for record in binding["stores"].values():
        validate_copy(record)
    require(
        live()
        == {
            name: {k: record[k] for k in ("content_sha256", "migration_sha256")}
            for name, record in binding["stores"].items()
        },
        "PRE_PROMOTION_CHANGED",
    )
    for path, expected in binding["inputs"].items():
        require(digest(path) == expected, "PROMOTION_INPUT_HASH")
    subprocess.run(command, check=True)
    result = fingerprint(binding)
    require(
        {k: v["migration_sha256"] for k, v in result["stores"].items()}
        == binding["expected_migrations"],
        "PROMOTION_MIGRATIONS",
    )
    return result


def stage(path, record):
    # The verified DELETE-mode backup is a closed, self-contained file.
    with (
        safe(record["backup_path"]).open("rb") as source,
        safe(path, exists=False).open("xb") as out,
    ):
        shutil.copyfileobj(source, out)
        out.flush()
        os.fsync(out.fileno())
    path.chmod(0o664)
    durable(path, path.parent)
    require(digest(path) == record["backup_sha256"], "STAGED_HASH")


def restore(binding):
    pair = binding["backup"]
    require(set(pair["stores"]) == set(STATES), "PAIR_INCOMPLETE")
    for record in pair["stores"].values():
        validate_copy(record)
    # Validate retained tombstones in the sealed candidate. Do not open failed
    # live SQLite files: their journals may be corrupt and must be preserved.
    # The host's permanent post-traffic fence remains the temporal rollback gate.
    private_list_purges(Path(pair["stores"]["app"]["backup_path"]))
    document_purges(Path(pair["stores"]["app"]["backup_path"]))
    report_purges(Path(pair["stores"]["app"]["backup_path"]))
    unchanged_lake(pair)  # never restore either DB if the unbacked-up lake changed
    require(
        generation_files(Path(pair["stores"]["catalog"]["backup_path"]))
        == pair["generation_files"],
        "GENERATION_CLOSURE_CHANGED",
    )
    require(runtime() == pair["lake_runtime_sha256"], "DUCKLAKE_RUNTIME_CHANGED")
    aside = safe(binding["aside"], exists=False)
    require(aside.parent == BACKUPS / binding["release"], "RESTORE_DIRECTORY")
    aside.mkdir(exist_ok=True)
    durable(aside, aside.parent)
    intent = aside / "intent.json"
    # Locks supplement, never replace, Kubernetes writer-absence proof.
    lock = safe(STATES["app"].parent / ".api-runtime.lock", exists=False)
    with lock.open("a") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if intent.exists():
            require(binding["resume"] is True, "RESTORE_REQUIRES_EXPLICIT_RESUME")
            saved = json.loads(safe(intent).read_text())
            require(
                saved["binding"] == {k: v for k, v in binding.items() if k != "resume"},
                "RESTORE_BINDING_CHANGED",
            )
        else:
            # The host intent may have been fsynced before this helper ever ran.
            # Resume can initialize the PVC intent only before ANY staged/moved
            # evidence exists; otherwise a missing intent is corruption.
            require(
                not any(aside.iterdir())
                and not any(
                    (p.parent / ("." + p.name + ".paired-restoring")).exists()
                    for p in STATES.values()
                ),
                "RESTORE_INTENT_MISSING_OR_DIRECTORY_DIRTY",
            )
            failed = {}
            for path in STATES.values():
                require(path.is_file(), "FAILED_STATE_MISSING")
                for suffix in SIDECARS:
                    item = safe(Path(str(path) + suffix), exists=False)
                    if item.exists():
                        failed[item.name] = digest(item)
            saved = {
                "binding": {k: v for k, v in binding.items() if k != "resume"},
                "failed_files": failed,
            }
            write_new(intent, saved)
        # Stage BOTH stores before moving any failed state. Interrupted staging
        # is retained under a distinct attempt name before recreating the copy.
        staged = {}
        for name, path in STATES.items():
            target = path.parent / ("." + path.name + ".paired-restoring")
            staged[name] = target
            record = pair["stores"][name]
            installed = (
                (aside / path.name).exists()
                and path.exists()
                and digest(path) == record["backup_sha256"]
            )
            if installed:
                require(not target.exists(), "UNEXPECTED_STAGE_AFTER_INSTALL")
                continue
            if target.exists() and digest(target) != record["backup_sha256"]:
                require(binding["resume"], "PARTIAL_STAGE")
                index = 0
                while (aside / f"partial-{name}-{index}").exists():
                    index += 1
                os.replace(target, aside / f"partial-{name}-{index}")
                durable(target.parent, aside)
            if not target.exists():
                stage(target, record)
            require(digest(target) == record["backup_sha256"], "STAGED_HASH")
        # The immutable intent plus hashes reconcile a crash on either side of
        # each rename. Unexpected writes are never overwritten during resume.
        for name, path in STATES.items():
            for suffix in SIDECARS:
                item = Path(str(path) + suffix)
                retained = aside / item.name
                expected = saved["failed_files"].get(item.name)
                if expected is None:
                    require(not item.exists() and not retained.exists(), "UNEXPECTED_SIDECAR")
                    continue
                if retained.exists():
                    require(digest(retained) == expected, "FAILED_EVIDENCE_CHANGED")
                    if item.exists():
                        require(
                            not suffix
                            and not staged[name].exists()
                            and digest(item) == pair["stores"][name]["backup_sha256"],
                            "LIVE_WRITE_DURING_RESTORE",
                        )
                    continue
                require(digest(item) == expected, "FAILED_STATE_CHANGED")
                os.replace(item, retained)
                durable(path.parent, aside)
            if staged[name].exists():
                require(not path.exists(), "RESTORE_DESTINATION_EXISTS")
                os.replace(staged[name], path)
                durable(path, path.parent)
        require(
            live()
            == {
                name: {k: record[k] for k in ("content_sha256", "migration_sha256")}
                for name, record in pair["stores"].items()
            },
            "RESTORED_PAIR_CHANGED",
        )
        unchanged_lake(pair)
        require(
            generation_files(STATES["catalog"]) == pair["generation_files"],
            "GENERATION_CLOSURE_CHANGED",
        )
        result = {
            "status": "restored",
            "recovery_mode": "app-catalog",
            "restore_intent_sha256": digest(intent),
            "stores": live(),
            "lake": pair["lake"],
            "generation_files": pair["generation_files"],
        }
        done = aside / "restored.json"
        if done.exists():
            require(json.loads(safe(done).read_text()) == result, "RESTORE_RESULT_CHANGED")
        else:
            write_new(done, result)
        return result


def probe(binding):
    """Read only at pretraffic; content may have legitimate runtime audit writes."""
    require(
        {k: v["migration_sha256"] for k, v in live().items()} == binding["migrations"],
        "RUNTIME_MIGRATIONS",
    )
    frozen = binding.get("require_unchanged_lake", True)
    generations = generation_files(STATES["catalog"])
    require(
        generations == binding["generation_files"]
        if frozen
        else all(
            generations.get(key) == value for key, value in binding["generation_files"].items()
        ),
        "GENERATION_CLOSURE_CHANGED",
    )
    if frozen:
        unchanged_lake(binding)
    require(runtime() == binding["lake_runtime_sha256"], "DUCKLAKE_RUNTIME_CHANGED")
    return {
        "status": "pass",
        "recovery_mode": "app-catalog",
        "lake": binding["lake"] if frozen else None,
        "lake_unchanged_required": frozen,
        "generation_files": binding["generation_files"],
    }


def main():
    operation, binding = sys.argv[1], json.loads(sys.argv[2])
    if operation == "promote":
        result = promote(binding, json.loads(sys.argv[3]))
        print("CPDI_PROMOTION_STATE_RESULT:" + json.dumps(result), flush=True)
    else:
        result = {"backup": backup, "fingerprint": fingerprint, "restore": restore, "probe": probe}[
            operation
        ](binding)
        print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
