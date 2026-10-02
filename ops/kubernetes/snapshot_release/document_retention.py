"""Export a known-current document removal inventory; verify a sealed restore candidate.

Never point this tool at a failed live database. Export from healthy authoritative
state and retain the returned digest independently before accepting a restore.
"""

import argparse
import hashlib
import json
import os
from datetime import UTC, datetime
from pathlib import Path

from ops.kubernetes.snapshot_release.paired_state import (
    document_purges,
    require,
    require_retained_document_purges,
    safe,
)


def export_inventory(database, output):
    value = {
        "schema_version": "document-purge-inventory/1",
        "exported_at": datetime.now(UTC).isoformat(),
        "receipts": document_purges(database),
    }
    payload = (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode()
    output = safe(output, exists=False)
    fd = os.open(output, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())
    parent = os.open(output.parent, os.O_RDONLY)
    try:
        os.fsync(parent)
    finally:
        os.close(parent)
    return {
        "receipts": len(value["receipts"]),
        "sha256": hashlib.sha256(payload).hexdigest(),
        "exported_at": value["exported_at"],
    }


def verify_restore(database, inventory, expected_sha256):
    inventory = safe(inventory)
    require(inventory.stat().st_size <= 32 * 1024 * 1024, "DOCUMENT_PURGE_INVENTORY_SIZE")
    payload = inventory.read_bytes()
    require(hashlib.sha256(payload).hexdigest() == expected_sha256, "DOCUMENT_PURGE_INVENTORY_HASH")
    value = json.loads(payload)
    require(
        set(value) == {"schema_version", "exported_at", "receipts"}
        and value["schema_version"] == "document-purge-inventory/1",
        "DOCUMENT_PURGE_INVENTORY_SCHEMA",
    )
    require_retained_document_purges(value["receipts"], document_purges(database))
    return {
        "status": "pass",
        "required_receipts": len(value["receipts"]),
        "inventory_exported_at": value["exported_at"],
        "inventory_sha256": expected_sha256,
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
    result = (
        export_inventory(args.database, args.output)
        if args.command == "inventory"
        else verify_restore(args.database, args.inventory, args.expected_sha256)
    )
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
