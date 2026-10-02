"""Check frozen Python images offline without mounting host or live application state.

Runtime imports and migration identities come from the frozen file inventory.
The stateful API entrypoint is deliberately excluded; its normal serving startup
remains part of pretraffic acceptance. All other P22 Python modules must import.
"""

# ruff: noqa: S603, S607 -- fixed Docker CLI, validated immutable image ids, no shell.
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from ops.kubernetes.snapshot_release.common import PREFIX, app_migrations, write_exclusive
from ops.kubernetes.snapshot_release.verify_oci_chain import Snapshot, context_check, require

PROGRAM = r"""
import hashlib, importlib, json, sys, tempfile
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

expected = json.loads(sys.argv[1])
for name, digest in expected["runtime_files"].items():
    path = Path("/app") / name
    if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise RuntimeError("RUNTIME_FILE_BINDING:" + name)
for name in expected["modules"]:
    importlib.import_module(name)
from cpdi_api import export_openapi, schema_app
from cpdi_app_state import SQLiteApplicationState

with tempfile.TemporaryDirectory(prefix="cpdi-image-check-") as directory:
    root = Path(directory)
    actual = export_openapi(schema_app(), root / "openapi.json")
    if actual != expected["openapi_sha256"]:
        raise RuntimeError("IMAGE_OPENAPI_MISMATCH")
    pepper = root / "pepper"
    pepper.write_bytes(b"isolated-image-check-only-32-bytes")
    pepper.chmod(0o600)
    state = SQLiteApplicationState(
        root / "app.sqlite",
        clock=SimpleNamespace(now_utc=lambda: datetime.now(UTC)),
        id_factory=SimpleNamespace(new_uuid=lambda: str(uuid4())),
        pepper_file=pepper,
    )
    state.initialize()
    with state._database.connection() as db:
        actual = dict(db.execute(
            "SELECT migration_id, sha256 FROM schema_migration ORDER BY migration_id"
        ).fetchall())
        if actual != expected["migrations"]:
            raise RuntimeError("IMAGE_MIGRATION_MISMATCH")
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError("IMAGE_DATABASE_INTEGRITY")
print(json.dumps({"status": "pass", **expected, "isolated_new_state_only": True}))
"""


def expectations(source: dict) -> dict:
    files = source["files"]
    ids = app_migrations(source)
    migrations = {
        name.rsplit("/", 1)[1].split("__", 1)[0]: digest
        for name, digest in files.items()
        if re.fullmatch(r"migrations/app/p05_[0-9]{4}__[^/]+\.sql", name)
    }
    require(sorted(migrations) == ids, "IMAGE_MIGRATION_INVENTORY")
    runtime = {
        name: digest
        for name, digest in files.items()
        if re.fullmatch(r"ops/runtime/[a-z_][a-z_0-9]*\.py", name)
    }
    require(
        set(runtime)
        == {name for name in files if name.startswith("ops/runtime/") and name.endswith(".py")},
        "IMAGE_RUNTIME_MODULE_UNCLASSIFIED",
    )
    require("ops/runtime/api_entrypoint.py" in runtime, "IMAGE_ENTRYPOINT_MISSING")
    modules = sorted(
        name.removesuffix(".py").replace("/", ".")
        for name in runtime
        if name not in {"ops/runtime/api_entrypoint.py", "ops/runtime/__init__.py"}
    )
    require(bool(modules), "IMAGE_RUNTIME_MODULES_MISSING")
    schema = files.get("apps/api/openapi-current.json")
    require(
        isinstance(schema, str) and re.fullmatch(r"[a-f0-9]{64}", schema),
        "IMAGE_OPENAPI_INVENTORY",
    )
    return {
        "runtime_files": runtime,
        "modules": modules,
        "migrations": migrations,
        "openapi_sha256": schema,
    }


def remove_failed_container(name: str, image_id: str) -> None:
    """A Docker client timeout alone does not terminate its container."""
    inspected = subprocess.run(
        ["docker", "container", "inspect", name], capture_output=True, timeout=15
    )
    if inspected.returncode:
        require(b"No such container" in inspected.stderr, "IMAGE_CHECK_CLEANUP_UNVERIFIED")
        return
    values = json.loads(inspected.stdout)
    require(len(values) == 1, "IMAGE_CHECK_CLEANUP_COUNT")
    value = values[0]
    require(
        value.get("Name") == "/" + name
        and value.get("Config", {}).get("Image") == image_id
        and value.get("Config", {}).get("Labels", {}).get("io.cpdi.offline-check") == name
        and re.fullmatch(r"[a-f0-9]{64}", value.get("Id", "")),
        "IMAGE_CHECK_CLEANUP_BINDING",
    )
    subprocess.run(
        ["docker", "container", "rm", "--force", value["Id"]],
        capture_output=True,
        check=True,
        timeout=15,
    )


def check(snapshot: Path, *, attempt: str = "initial") -> dict:
    require(bool(re.fullmatch(r"initial|retry[1-9]", attempt)), "IMAGE_CHECK_ATTEMPT")
    snap = Snapshot(str(snapshot))
    suffix = "" if attempt == "initial" else "." + attempt
    receipt_path = snapshot / f"image-runtime-check{suffix}.json"
    logs = {service: snapshot / f"{service}.runtime{suffix}.log" for service in ("api", "dagster")}
    require(
        not any(p.exists() or p.is_symlink() for p in [receipt_path, *logs.values()]),
        "IMAGE_CHECK_OUTPUT_EXISTS",
    )
    context = context_check(snap)
    expected = expectations(snap.source)
    checked = []
    for service, log in logs.items():
        reference = f"{PREFIX}{service}:{snap.release}"
        build = snap.read(service + ".build-receipt.json")
        image_id = build.get("image_id", "")
        require(
            build.get("reference") == reference
            and build.get("service") == service
            and build.get("context_sha256") == snap.context
            and build.get("build_exit") == 0
            and build.get("registry_push") is False
            and re.fullmatch(r"sha256:[a-f0-9]{64}", image_id),
            "IMAGE_CHECK_BUILD_BINDING",
        )
        images = json.loads(subprocess.check_output(["docker", "image", "inspect", image_id]))
        require(len(images) == 1, "IMAGE_CHECK_INSPECT_COUNT")
        image = images[0]
        labels = image.get("Config", {}).get("Labels") or {}
        require(
            image.get("Id") == image_id
            and image.get("Os") == "linux"
            and image.get("Architecture") == "amd64"
            and labels.get("io.cpdi.source.context-sha256") == snap.context
            and labels.get("io.cpdi.source.kind") == "content_snapshot",
            "IMAGE_CHECK_INSPECT_BINDING",
        )
        container_name = "cpdi-offline-check-" + uuid4().hex
        command = [
            "docker",
            "run",
            "--rm",
            "--name",
            container_name,
            "--label",
            "io.cpdi.offline-check=" + container_name,
            "--pull",
            "never",
            "--platform",
            "linux/amd64",
            "--network",
            "none",
            "--read-only",
            "--user",
            "10001:10001",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "--tmpfs",
            "/tmp:rw,nosuid,nodev,size=128m",  # noqa: S108 -- isolated container tmpfs, not host /tmp.
            "--entrypoint",
            "python",
            image_id,
            "-c",
            PROGRAM,
            json.dumps(expected, sort_keys=True),
        ]
        with log.open("xb") as output:
            try:
                subprocess.run(
                    command, stdout=output, stderr=subprocess.STDOUT, check=True, timeout=180
                )
            except BaseException:
                remove_failed_container(container_name, image_id)
                raise
        result = json.loads(log.read_text())
        require(
            result == {"status": "pass", **expected, "isolated_new_state_only": True},
            "IMAGE_CHECK_RESULT_BINDING",
        )
        checked.append({"service": service, "reference": reference, "image_id": image_id})
    receipt = {
        "status": "pass",
        "release_id": snap.release,
        "context_sha256": snap.context,
        "context_file_identity": context["context_file_identity"],
        "program_sha256": hashlib.sha256(PROGRAM.encode()).hexdigest(),
        "expected": expected,
        "images": checked,
        "network": "none",
        "host_mounts": [],
        "stateful_entrypoint_checked": False,
        "checked_at": datetime.now(UTC).isoformat(),
    }
    write_exclusive(receipt_path, receipt)
    return receipt


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", required=True)
    parser.add_argument("--attempt", default="initial")
    args = parser.parse_args()
    print(json.dumps(check(Path(args.snapshot), attempt=args.attempt), indent=2))


if __name__ == "__main__":
    main()
