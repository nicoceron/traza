"""Stage recent public OFAC organization projections without a customer query."""

import asyncio
import os
import sys
import tempfile
import uuid
from pathlib import Path

from ops.runtime.organization_reads import (
    ALT_URL,
    MAX_BYTES,
    OFAC_VERSION,
    SDN_URL,
    STORAGE_BUDGET,
    OrganizationReads,
    normalize_aliases,
    normalize_sdn,
)

from cpdi_contracts import (
    ObjectKey,
    ObjectMetadata,
    ObjectRef,
    canonical_json_dumps,
    canonical_json_hash,
)
from cpdi_object_store import LocalFilesystemObjectStore

PREFIX = "ofac-refresh/"
ROOT = Path("/app/runtime/state/organizations")


def retire(reads, store):
    # These are disposable public cache copies only. Keep at least two
    # full reader lifetimes. Never purge a saved case or its evidence.
    for item in store.list_prefix(PREFIX):
        if reads.now() - item.last_modified.timestamp() < 7200:
            continue
        run_id = Path(item.key.root).stem
        if uuid.UUID(hex=run_id).hex != run_id or item.sha256 is None:
            raise ValueError("Unexpected refresh object")
        store.delete_object(
            ObjectRef(
                bucket=item.bucket, key=item.key, sha256=item.sha256, size_bytes=item.size_bytes
            )
        )
        reads.cache.account("ofac-" + run_id, 0)


async def refresh():
    reads = OrganizationReads(ROOT)
    store = LocalFilesystemObjectStore(
        ROOT / "objects", bucket="organizations", purgeable_prefixes=(PREFIX,)
    )
    retire(reads, store)

    async def snapshot(url, parser, version, timeout):
        key = canonical_json_hash({"url": url, "query": [], "version": version})
        current = reads._cached(key, 2400, url, [], version)
        if current and "--refresh" not in sys.argv[1:]:
            return current
        suffix = uuid.uuid4().hex
        run_id = "ofac-" + suffix
        # Respect the same cooldown and capacity accounting as an interactive lookup.
        # Separate staging keeps the shared foreground lock free throughout transfer.
        reads.cache.reserve(key, run_id, reads.now(), 3 * MAX_BYTES, STORAGE_BUDGET)
        size = 0
        try:
            with tempfile.TemporaryDirectory(dir=ROOT, prefix="ofac-stage-") as directory:
                stage = Path(directory)
                result = await OrganizationReads(stage)._snapshot(
                    url, [], parser, version=version, ttl=2400, timeout_seconds=timeout
                )
                path = stage / "verified.json"
                path.write_text(
                    canonical_json_dumps({k: v for k, v in result.items() if k != "cache_status"})
                )
                ref = store.put_file(
                    path,
                    ObjectKey(PREFIX + suffix + ".json"),
                    ObjectMetadata(content_type="application/json"),
                )
                size = ref.size_bytes
                reads.cache.commit(key, run_id, reads.now(), ref)
                if not reads._cached(key, 2400, url, [], version):
                    raise ValueError("Projection not published")
                return result
        except Exception:
            reads.cache.fail(run_id, "OFAC_REFRESH_FAILED")
            raise
        finally:
            reads.cache.account(run_id, size)

    # Background transfer can be slow on a cold host. Leave 110 s for aliases
    # and 30 s for imports, validation and shutdown inside the 7 minute unit.
    main = await snapshot(SDN_URL, normalize_sdn, OFAC_VERSION, 280)
    ids = {row["listing_id"] for row in main["projection"]["entries"]}
    if not ids:
        raise ValueError("Empty organization projection")
    print("SDN", main["cache_status"], len(ids), flush=True)
    aliases = await snapshot(
        ALT_URL,
        lambda body: normalize_aliases(body, ids),
        f"{OFAC_VERSION}:{main['evidence']['projection_sha256']}",
        110,
    )
    print("ALT", aliases["cache_status"], aliases["evidence"]["source_bytes"], flush=True)


if __name__ == "__main__":
    os.umask(0o077)
    try:
        asyncio.run(refresh())
    except Exception as exc:
        print("OFAC refresh failed", type(exc).__name__, getattr(exc, "code", ""), file=sys.stderr)
        sys.exit(1)
