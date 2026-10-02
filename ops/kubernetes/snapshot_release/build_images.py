"""Operator orchestration of documented local-tar Docker builds; never pushes.

Builds ONE service image from the frozen content-snapshot
archive (Docker's documented stdin tarball context), tags it with the exact
release id derived from that archive, and records exclusive-create receipts:

  <snapshot>/<service>[.<attempt>].build.json   buildx metadata
  <snapshot>/<service>[.<attempt>].build.log    full build log
  <snapshot>/<service>.inspect.json             docker image inspect (exact tag)
  <snapshot>/<service>.image.tar.gz             docker save, gzip level 1, mtime 0
  <snapshot>/<service>.build-receipt.json       written last, only on success

Every output is opened with mode "x": nothing is overwritten. A failed attempt
keeps its log; rerun with --attempt retryN. --no-save is for the isolated trial
only; `--save-existing` later saves that exact already-built image (its Id must
still equal the receipt's image_id) into <service>.image.tar.gz and records a
separate <service>.save-receipt.json, never rewriting the build receipt.

Reference: https://docs.docker.com/build/concepts/context/#local-tarballs
"""

# ruff: noqa: S603, S607 -- operator-installed tools; validated argument lists, no shell.

import argparse
import gzip
import json
import os
import re
import subprocess
from datetime import UTC, datetime

from ops.kubernetes.snapshot_release.common import (
    PREFIX,
    file_hash,
    file_identity as identity,
    snapshot_directory,
    source_metadata,
)


def require(ok, code):
    if not ok:
        raise SystemExit(code)


def save(ref, target_path):
    with target_path.open("xb") as stream:
        process = subprocess.Popen(["docker", "save", ref], stdout=subprocess.PIPE)
        try:
            with gzip.GzipFile(fileobj=stream, mode="wb", compresslevel=1, mtime=0) as target:
                while block := process.stdout.read(1024 * 1024):
                    target.write(block)
            require(process.wait() == 0, "DOCKER_SAVE_FAILED")
            stream.flush()
            os.fsync(stream.fileno())
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
            process.stdout.close()
    return file_hash(target_path)


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("service", choices=["api", "dagster", "web"])
    parser.add_argument("--snapshot", required=True, help="absolute frozen snapshot directory")
    parser.add_argument("--attempt", default="initial", help="initial | retry1..retry9")
    parser.add_argument("--no-save", action="store_true", help="trial only: skip docker save")
    parser.add_argument(
        "--save-existing",
        action="store_true",
        help="save the image recorded by an earlier --no-save build receipt",
    )
    parser.add_argument("--timeout", type=int, default=3600)
    args = parser.parse_args()
    require(re.fullmatch(r"initial|retry[1-9]", args.attempt), "ATTEMPT_INVALID")
    require(1 <= args.timeout <= 14400, "BUILD_TIMEOUT_INVALID")
    require(not (args.no_save and args.save_existing), "SAVE_MODE_CONFLICT")
    snapshot = snapshot_directory(args.snapshot)

    source = source_metadata(snapshot)
    archive = snapshot / "context.tar.gz"
    before = identity(archive)
    context = file_hash(archive)
    require(
        source["kind"] == "content_snapshot" and source["source_is_git_commit"] is False,
        "SOURCE_KIND",
    )
    require(
        context == source["context_tar_sha256"] and before[2] == source["context_bytes"],
        "CONTEXT_ARCHIVE_HASH",
    )
    release = source["release_id"]
    require(release == "sha-" + context[:40], "RELEASE_ID_BINDING")
    name = args.service
    ref = f"{PREFIX}{name}:{release}"
    prefix = name if args.attempt == "initial" else name + "." + args.attempt

    if args.save_existing:
        receipt = json.loads((snapshot / f"{name}.build-receipt.json").read_text())
        require(
            receipt["reference"] == ref
            and receipt["saved"] is False
            and receipt["context_sha256"] == context,
            "SAVE_EXISTING_BINDING",
        )
        current = json.loads(subprocess.check_output(["docker", "image", "inspect", ref]))
        require(
            len(current) == 1 and current[0]["Id"] == receipt["image_id"],
            "IMAGE_CHANGED_SINCE_BUILD",
        )
        digest = save(ref, snapshot / f"{name}.image.tar.gz")
        current = json.loads(subprocess.check_output(["docker", "image", "inspect", ref]))
        require(current[0]["Id"] == receipt["image_id"], "IMAGE_CHANGED_DURING_SAVE")
        saved = {
            "service": name,
            "reference": ref,
            "image_id": receipt["image_id"],
            "archive_sha256": digest,
            "saved_at": datetime.now(UTC).isoformat(),
            "registry_push": False,
        }
        with (snapshot / f"{name}.save-receipt.json").open("x") as stream:
            json.dump(saved, stream, indent=2)
            stream.write("\n")
        print(json.dumps(saved), flush=True)
        return

    existing = subprocess.run(["docker", "image", "inspect", ref], capture_output=True)
    # A tag left by an earlier successful attempt must never be silently reused.
    require(existing.returncode != 0 or args.attempt != "initial", "TAG_ALREADY_PRESENT_USE_RETRY")

    command = [
        "docker",
        "buildx",
        "build",
        "--platform",
        "linux/amd64",
        "--load",
        "--file",
        f"Dockerfile.{name}",
        "--tag",
        ref,
        "--metadata-file",
        str(snapshot / f"{prefix}.build.json"),
        "--label",
        "io.cpdi.source.context-sha256=" + context,
        "--label",
        "io.cpdi.source.kind=content_snapshot",
        "--build-arg",
        "CPDI_RELEASE_ID=" + release,
        "-",
    ]
    require(not (snapshot / f"{prefix}.build.json").exists(), "BUILD_METADATA_EXISTS")
    started = datetime.now(UTC).isoformat()
    with archive.open("rb") as stream, (snapshot / f"{prefix}.build.log").open("xb") as log:
        subprocess.run(
            command,
            stdin=stream,
            stdout=log,
            stderr=subprocess.STDOUT,
            check=True,
            timeout=args.timeout,
        )
    require(identity(archive) == before, "CONTEXT_CHANGED_DURING_BUILD")

    inspection = subprocess.check_output(["docker", "image", "inspect", ref])
    inspected = json.loads(inspection)
    require(len(inspected) == 1 and inspected[0]["RepoTags"] == [ref], "INSPECT_REFERENCE")
    require(
        inspected[0]["Os"] == "linux" and inspected[0]["Architecture"] == "amd64",
        "INSPECT_PLATFORM",
    )
    labels = inspected[0]["Config"].get("Labels") or {}
    require(
        labels.get("io.cpdi.source.context-sha256") == context
        and labels.get("io.cpdi.source.kind") == "content_snapshot",
        "INSPECT_CONTEXT_LABEL",
    )
    with (snapshot / f"{name}.inspect.json").open("xb") as stream:
        stream.write(inspection)

    archive_sha256 = None if args.no_save else save(ref, snapshot / f"{name}.image.tar.gz")

    receipt = {
        "service": name,
        "reference": ref,
        "attempt": args.attempt,
        "image_id": inspected[0]["Id"],
        "context_sha256": context,
        "archive_sha256": archive_sha256,
        "saved": not args.no_save,
        "build_exit": 0,
        "registry_push": False,
        "started_at": started,
        "completed_at": datetime.now(UTC).isoformat(),
    }
    with (snapshot / f"{name}.build-receipt.json").open("x") as stream:
        json.dump(receipt, stream, indent=2)
        stream.write("\n")
    print(json.dumps(receipt), flush=True)


if __name__ == "__main__":
    main()
