"""Independently pin report removals before a sealed database/object restore.

Never inspect a failed live database. An inventory from the restore candidate
cannot establish freshness; retain the healthy authoritative export externally.
This tool neither restores nor removes data.
"""

import argparse
import hashlib
import json
import os
from datetime import UTC, datetime
from pathlib import Path

from ops.kubernetes.snapshot_release.paired_state import (
    canonical_hash,
    report_purges,
    require,
    require_retained_report_purges,
    safe,
)


def export_inventory(database, output):
    value = {
        "schema_version": "report-purge-inventory/1",
        "exported_at": datetime.now(UTC).isoformat(),
        "receipts": report_purges(database),
    }
    payload = (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode()
    require(len(payload) <= 32 * 1024 * 1024, "REPORT_PURGE_INVENTORY_SIZE")
    output = safe(output, exists=False)
    descriptor = os.open(output, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())
    parent = os.open(output.parent, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(parent)
    finally:
        os.close(parent)
    return {
        "receipts": len(value["receipts"]),
        "sha256": hashlib.sha256(payload).hexdigest(),
        "exported_at": value["exported_at"],
    }


def verify_restore(database, inventory, expected_sha256, object_store):
    from cpdi_contracts import ReportArtifact
    from cpdi_object_store import ReportArtifactPurgeStore

    require(isinstance(object_store, ReportArtifactPurgeStore), "REPORT_PURGE_STORE_REQUIRED")
    inventory = safe(inventory)
    require(inventory.stat().st_size <= 32 * 1024 * 1024, "REPORT_PURGE_INVENTORY_SIZE")
    payload = inventory.read_bytes()
    require(hashlib.sha256(payload).hexdigest() == expected_sha256, "REPORT_PURGE_INVENTORY_HASH")
    value = json.loads(payload)
    require(
        set(value) == {"schema_version", "exported_at", "receipts"}
        and value["schema_version"] == "report-purge-inventory/1",
        "REPORT_PURGE_INVENTORY_SCHEMA",
    )
    actual, removed = report_purges(database, objects=True)
    require_retained_report_purges(value["receipts"], actual)
    # Confirm bytes against the configured candidate object namespace, never infer absence
    # from database completion alone. This read-only check never repairs/restores/deletes.
    for report_id, artifact in removed:
        reference = object_store.validate(report_id, ReportArtifact.model_validate(artifact))
        require(
            not object_store.store.exists(reference.key), "RESTORE_RETURNED_REMOVED_REPORT_OBJECT"
        )
    return {
        "status": "pass",
        "required_receipts": len(value["receipts"]),
        "confirmed_absent_objects": len(removed),
        "inventory_exported_at": value["exported_at"],
        "inventory_sha256": expected_sha256,
        "object_namespace_sha256": canonical_hash(object_store.store.storage_identity),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    export = commands.add_parser("inventory")
    export.add_argument("--database", type=Path, required=True)
    export.add_argument("--output", type=Path, required=True)
    verify = commands.add_parser("verify-restore")
    verify.add_argument("--database", type=Path, required=True)
    verify.add_argument("--inventory", type=Path, required=True)
    verify.add_argument("--expected-sha256", required=True)
    args = parser.parse_args()
    if args.command == "inventory":
        result = export_inventory(args.database, args.output)
    else:
        from cpdi_config import load_storage_settings
        from cpdi_object_store import PyArrowS3ObjectStore, ReportArtifactPurgeStore

        store = ReportArtifactPurgeStore(
            PyArrowS3ObjectStore(
                load_storage_settings(), production=True, purgeable_prefixes=("reports/",)
            )
        )
        result = verify_restore(args.database, args.inventory, args.expected_sha256, store)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
