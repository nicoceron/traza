"""Receipt and recovery-scope checks shared by snapshot operators."""

from __future__ import annotations

import os
import re
from pathlib import Path

from ops.kubernetes.snapshot_release.common import file_hash, read_json, write_exclusive

MODES = ("app-only", "app-catalog")
STATE_CONFIG = {
    "APP_DB_PATH": "/srv/cpdi/state/app.sqlite",
    "CATALOG_DB_PATH": "/srv/cpdi/state/catalog.sqlite",
    "DUCKLAKE_CATALOG_PATH": "/srv/cpdi/state/ducklake_catalog.sqlite",
}


def require(ok, code):
    if not ok:
        raise ValueError("RECOVERY_REFUSED:" + code)


def helper_source():
    return Path(__file__).with_name("paired_state.py").read_text()


def migration_map(source, store):
    prefix = {"app": "p05", "catalog": "p04", "ducklake": "p06"}[store]
    records = {
        path.rsplit("/", 1)[1].split("__", 1)[0]: digest
        for path, digest in source["files"].items()
        if re.fullmatch(rf"migrations/{store}/{prefix}_[0-9]{{4}}__[^/]+\.sql", path)
    }
    require(
        records and all(re.fullmatch(r"[a-f0-9]{64}", v) for v in records.values()),
        "MIGRATIONS_INVALID:" + store,
    )
    paths = [
        path
        for path in source["files"]
        if path.startswith(f"migrations/{store}/") and path.endswith(".sql")
    ]
    require(len(paths) == len(records), "MIGRATIONS_INVALID:" + store)
    return records


def paired_migrations(source):
    return {name: migration_map(source, name) for name in ("app", "catalog")}


def paired_compatibility(source, prior):
    current, previous = paired_migrations(source), paired_migrations(prior)
    for name in ("app", "catalog"):
        require(
            all(current[name].get(key) == digest for key, digest in previous[name].items()),
            "PRIOR_MIGRATION_CHANGED:" + name,
        )
    require(
        migration_map(source, "ducklake") == migration_map(prior, "ducklake"),
        "DUCKLAKE_MIGRATIONS_CHANGED",
    )
    for path, digest in prior["files"].items():
        if path.startswith("migrations/") and path.endswith(".sql"):
            require(source["files"].get(path) == digest, "PRIOR_MIGRATION_PATH_CHANGED")
    require(
        {p: h for p, h in source["files"].items() if p.startswith("migrations/ducklake/")}
        == {p: h for p, h in prior["files"].items() if p.startswith("migrations/ducklake/")},
        "DUCKLAKE_MIGRATIONS_CHANGED",
    )
    for prefix in ("packages/cpdi-lakehouse/src/", "uv.lock"):
        before = {p: h for p, h in prior["files"].items() if p.startswith(prefix)}
        after = {p: h for p, h in source["files"].items() if p.startswith(prefix)}
        require(before and before == after, "DUCKLAKE_RUNTIME_SOURCE_CHANGED:" + prefix)


def mode_of(release):
    return getattr(release, "recovery_mode", "app-only")


def check_plan(release, base):
    plan = read_json(base / "rollout-plan.json")
    require(plan.get("recovery_mode", "app-only") == mode_of(release), "PLAN_MODE_MISMATCH")
    if mode_of(release) == "app-catalog":
        validate_paths(plan["configmap_before"]["data"])
    return plan


def validate_paths(config):
    require(
        all(config.get(key) == value for key, value in STATE_CONFIG.items()),
        "PAIRED_STATE_CONFIG_PATHS",
    )


def validate_pair(release, receipt):
    require(receipt.get("recovery_mode", "app-only") == mode_of(release), "BACKUP_MODE_MISMATCH")
    if mode_of(release) != "app-catalog":
        return
    require(set(receipt["stores"]) == {"app", "catalog"}, "PAIR_INCOMPLETE")
    expected = paired_migrations(release.prior_source)
    parents = set()
    for name, store in receipt["stores"].items():
        require(store["migration_sha256"] == expected[name], "BACKUP_MIGRATIONS:" + name)
        require(
            all(
                re.fullmatch(r"[a-f0-9]{64}", store[k]) for k in ("backup_sha256", "content_sha256")
            )
            and isinstance(store["backup_bytes"], int)
            and store["backup_bytes"] > 0,
            "BACKUP_HASH_OR_SIZE",
        )
        path = Path(store["backup_path"])
        require(
            bool(
                re.fullmatch(
                    rf"/srv/cpdi/work/release-backups/{release.release}/pair\.[0-9]{{8}}T[0-9]{{6}}Z"
                    rf"\.(initial|retry[1-9])/{name}\.sqlite",
                    str(path),
                )
            ),
            "BACKUP_PATH",
        )
        parents.add(path.parent)
    require(len(parents) == 1, "MIXED_BACKUP_PAIR")
    require(re.fullmatch(r"[a-f0-9]{64}", receipt["lake"]["content_sha256"]), "LAKE_HASH")
    hashes = receipt["lake_runtime_sha256"]
    require(
        len(hashes) == 4 and all(re.fullmatch(r"[a-f0-9]{64}", v) for v in hashes.values()),
        "LAKE_RUNTIME_HASHES",
    )
    files = receipt["generation_files"]
    require(isinstance(files, dict) and len(files) <= 1000, "GENERATION_CLOSURE")
    sizes = {}
    for key, record in files.items():
        require(
            bool(re.fullmatch(r"generation-[a-f0-9]{64}", key))
            and all(
                re.fullmatch(r"[a-f0-9]{64}", record[k])
                for k in ("generation_sha256", "artifact_sha256")
            )
            and isinstance(record["artifact_bytes"], int)
            and 0 < record["artifact_bytes"] <= 100_000_000,
            "GENERATION_CLOSURE",
        )
        digest = record["artifact_sha256"]
        require(
            digest not in sizes or sizes[digest] == record["artifact_bytes"], "GENERATION_CLOSURE"
        )
        sizes[digest] = record["artifact_bytes"]
    require(sum(sizes.values()) <= 1_000_000_000, "GENERATION_CLOSURE")


def pair_binding(backup, activation):
    return {
        **{
            key: backup[key]
            for key in ("stores", "lake", "lake_runtime_sha256", "generation_files")
        },
        "activation_path": activation,
    }


def durable_new(path, value):
    write_exclusive(path, value)
    for item in (path, path.parent):
        fd = os.open(item, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def restore_binding(release, base, backup, receipt_name, stamp, *, resume=False):
    require(bool(re.fullmatch(r"[0-9]{8}T[0-9]{6}Z", stamp)), "RESTORE_STAMP")
    return {
        "release": release.release,
        "backup": pair_binding(backup, release.plan["prior_activation_manifest"]),
        "backup_receipt_sha256": file_hash(release.dir / receipt_name),
        "backup_receipt": receipt_name,
        "rollout_plan_sha256": file_hash(base / "rollout-plan.json"),
        "maintenance_receipt_sha256": file_hash(base / "maintenance.json"),
        "aside": f"/srv/cpdi/work/release-backups/{release.release}/failed-pair-{stamp}",
        "resume": resume,
    }


def begin_restore(release, base, binding):
    path = base / "paired-restore-intent.json"
    value = {k: v for k, v in binding.items() if k != "resume"}
    others = [p for p in release.dir.glob("plan*/paired-restore-intent.json") if p != path]
    require(not others, "RESTORE_ALREADY_REQUESTED_IN_ANOTHER_PLAN")
    if path.exists():
        require(binding["resume"] and read_json(path) == value, "RESTORE_INTENT_CHANGED")
    else:
        require(not binding["resume"], "RESTORE_INTENT_MISSING")
        durable_new(path, value)


def assert_restore_complete(snapshot, base, *, rollback=False):
    """Any unresolved restore in any plan prevents writes or exposure."""
    intents = list(Path(snapshot).glob("plan*/paired-restore-intent.json"))
    if not intents:
        return
    require(
        rollback and intents == [base / "paired-restore-intent.json"],
        "PAIR_RESTORE_REQUIRES_ROLLBACK",
    )
    receipt = read_json(base / "rollback-restored.json")
    intent = read_json(intents[0])
    require(
        receipt.get("paired_restore_intent_sha256") == file_hash(intents[0]),
        "PAIR_RESTORE_INCOMPLETE",
    )
    pair = receipt.get("restored_pair", {})
    expected = {
        name: {k: record[k] for k in ("content_sha256", "migration_sha256")}
        for name, record in intent["backup"]["stores"].items()
    }
    require(
        receipt.get("paired_restore_intent_sha256") == file_hash(intents[0])
        and receipt.get("recovery_mode") == "app-catalog"
        and receipt.get("status") == "restored"
        and pair.get("status") == "restored"
        and pair.get("stores") == expected
        and pair.get("lake") == intent["backup"]["lake"]
        and pair.get("generation_files") == intent["backup"]["generation_files"]
        and receipt.get("backup_receipt_sha256") == intent["backup_receipt_sha256"]
        and receipt.get("rollout_plan_sha256") == intent["rollout_plan_sha256"]
        and receipt.get("maintenance_receipt_sha256") == intent["maintenance_receipt_sha256"],
        "PAIR_RESTORE_INCOMPLETE",
    )
