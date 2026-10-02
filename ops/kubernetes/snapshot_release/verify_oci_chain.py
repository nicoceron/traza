"""Independent streaming archive verification; no Docker/cluster calls or extraction.

The release id, full context digest and base commit are read from the
snapshot's own source-snapshot.json, and the frozen context is checked against
EVERY per-file SHA-256 that the packager recorded (exact member set, no extras,
no missing files, regular files only), not a hand-picked subset.

Reference: https://github.com/opencontainers/image-spec/blob/main/image-layout.md
Reference: https://github.com/opencontainers/image-spec/blob/main/descriptor.md

  python -m ops.kubernetes.snapshot_release.verify_oci_chain \
    --snapshot /absolute/snapshot --context-only
  python -m ops.kubernetes.snapshot_release.verify_oci_chain \
    --snapshot /absolute/snapshot api web dagster --finalize

Per-service results are explicit partial receipts (exclusive create); the final
oci-runtime-identity.json requires all three services and re-checks that every
archive file identity is unchanged since its own verification.
"""

import argparse
import hashlib
import json
import re
import signal
import tarfile
from datetime import UTC, datetime
from pathlib import PurePosixPath

from ops.kubernetes.snapshot_release.common import (
    PREFIX,
    SERVICES,
    file_hash,
    file_identity as identity,
    read_json,
    snapshot_directory,
    source_metadata,
    write_exclusive,
)


def require(ok, code):
    if not ok:
        raise RuntimeError(code)


class Snapshot:
    def __init__(self, name):
        self.out = snapshot_directory(name)
        self.source = source_metadata(self.out)
        self.context = self.source["context_tar_sha256"]
        self.release = self.source["release_id"]
        self.git_base = self.source["base_git_commit"]

    def read(self, name):
        return read_json(self.out / name)


def context_check(snap):
    source = snap.source
    archive = snap.out / "context.tar.gz"
    before = identity(archive)
    require(
        before[2] == source["context_bytes"] and file_hash(archive) == snap.context,
        "CONTEXT_ARCHIVE_HASH",
    )
    expected = source["files"]
    require(isinstance(expected, dict) and expected, "SOURCE_FILE_LIST")
    found = {}
    with tarfile.open(archive, "r|gz") as tar:
        for member in tar:
            name = member.name.removeprefix("./")
            path = PurePosixPath(name)
            require(not path.is_absolute() and ".." not in path.parts, "CONTEXT_MEMBER_PATH")
            require(member.isfile() and name not in found, "CONTEXT_MEMBER_TYPE_OR_DUPLICATE")
            found[name] = hashlib.file_digest(tar.extractfile(member), "sha256").hexdigest()
    require(found.keys() == expected.keys(), "CONTEXT_MEMBER_SET")
    mismatched = sorted(k for k in expected if found[k] != expected[k])
    require(not mismatched, "CONTEXT_MEMBER_HASH:" + ",".join(mismatched[:5]))
    require(identity(archive) == before, "CONTEXT_CHANGED_DURING_READ")
    manifest = hashlib.sha256(json.dumps(expected, sort_keys=True).encode()).hexdigest()
    return {
        "context_sha256": snap.context,
        "release_id": snap.release,
        "base_git_commit": snap.git_base,
        "source_is_git_commit": False,
        "archived_files_verified": len(found),
        "archived_file_manifest_sha256": manifest,
        "context_file_identity": before,
    }


def verify(snap, service, context):
    receipt = snap.read(service + ".build-receipt.json")
    inspected = snap.read(service + ".inspect.json")
    reference = f"{PREFIX}{service}:{snap.release}"
    require(
        receipt["service"] == service
        and receipt["reference"] == reference
        and receipt["build_exit"] == 0
        and receipt["registry_push"] is False,
        "BUILD_COMPLETION_BINDING",
    )
    if receipt.get("saved", True) is False:
        # Built with --no-save, archived later by --save-existing (same image Id).
        saved = snap.read(service + ".save-receipt.json")
        require(
            saved["reference"] == reference
            and saved["image_id"] == receipt["image_id"]
            and saved["registry_push"] is False,
            "SAVE_RECEIPT_BINDING",
        )
        receipt = {**receipt, "archive_sha256": saved["archive_sha256"]}
    require(bool(receipt["archive_sha256"]), "ARCHIVE_NOT_SAVED")
    require(receipt.get("context_sha256", snap.context) == snap.context, "BUILD_CONTEXT_BINDING")
    require(
        len(inspected) == 1 and inspected[0]["RepoTags"] == [reference], "SAVED_INSPECT_REFERENCE"
    )
    archive = snap.out / (service + ".image.tar.gz")
    before = identity(archive)
    archive_hash = file_hash(archive)
    require(archive_hash == receipt["archive_sha256"], "COMPRESSED_ARCHIVE_HASH")
    small, records = {}, {}
    total_bytes = 0
    with tarfile.open(archive, "r|gz") as tar:
        for member in tar:
            name = member.name.removeprefix("./")
            require(
                not PurePosixPath(name).is_absolute() and ".." not in PurePosixPath(name).parts,
                "TAR_MEMBER_PATH",
            )
            if member.isdir():
                continue
            require(
                member.isfile() and name not in records and len(records) < 10000,
                "TAR_MEMBER_TYPE_OR_DUPLICATE",
            )
            total_bytes += member.size
            require(total_bytes <= 30 << 30, "ARCHIVE_READ_BOUND")
            stream = tar.extractfile(member)
            digest, payload = hashlib.sha256(), bytearray()
            while block := stream.read(1 << 20):
                digest.update(block)
                if member.size <= 2_000_000:
                    payload.extend(block)
            sha = digest.hexdigest()
            records[name] = {"sha256": sha, "size": member.size}
            if name.startswith("blobs/"):
                require(
                    re.fullmatch(r"blobs/sha256/[a-f0-9]{64}", name)
                    and sha == name.rsplit("/", 1)[1],
                    "BLOB_CONTENT_HASH",
                )
            if member.size <= 2_000_000:
                try:
                    small[name] = json.loads(payload)
                except (ValueError, UnicodeError):
                    pass

    def resolve(descriptor):
        digest = descriptor["digest"]
        require(re.fullmatch(r"sha256:[a-f0-9]{64}", digest), "DESCRIPTOR_ALGORITHM")
        name = "blobs/sha256/" + digest[7:]
        require(
            records[name] == {"sha256": digest[7:], "size": descriptor["size"]},
            "DESCRIPTOR_HASH_OR_SIZE",
        )
        return small[name]

    require(small["oci-layout"]["imageLayoutVersion"] == "1.0.0", "OCI_LAYOUT_VERSION")
    root = small["index.json"]
    require(root["schemaVersion"] == 2 and len(root["manifests"]) == 1, "ROOT_INDEX_SCOPE")
    top = root["manifests"][0]
    require(
        top["digest"] == inspected[0]["Id"] == receipt.get("image_id", top["digest"])
        and top["annotations"]["io.containerd.image.name"] == reference,
        "INDEX_REFERENCE",
    )
    index = resolve(top)
    require(index["schemaVersion"] == 2, "INDEX_SCHEMA")
    matches = [
        m
        for m in index["manifests"]
        if m.get("platform", {}).get("os") == "linux"
        and m["platform"].get("architecture") == "amd64"
    ]
    require(len(matches) == 1, "PLATFORM_MANIFEST_SCOPE")
    platform = matches[0]
    manifest = resolve(platform)
    require(manifest["schemaVersion"] == 2, "MANIFEST_SCHEMA")
    config = resolve(manifest["config"])
    require(config["os"] == "linux" and config["architecture"] == "amd64", "CONFIG_PLATFORM")
    labels = config["config"]["Labels"]
    require(
        labels["io.cpdi.source.context-sha256"] == snap.context
        and labels["io.cpdi.source.kind"] == "content_snapshot",
        "CONFIG_CONTEXT_LABEL",
    )
    layer_paths = []
    for layer in manifest["layers"]:
        require(re.fullmatch(r"sha256:[a-f0-9]{64}", layer["digest"]), "LAYER_ALGORITHM")
        path = "blobs/sha256/" + layer["digest"][7:]
        require(
            records[path] == {"sha256": layer["digest"][7:], "size": layer["size"]},
            "LAYER_HASH_OR_SIZE",
        )
        layer_paths.append(path)
    docker = small["manifest.json"]
    require(
        len(docker) == 1
        and docker[0]["RepoTags"] == [reference]
        and docker[0]["Config"] == "blobs/sha256/" + manifest["config"]["digest"][7:]
        and docker[0]["Layers"] == layer_paths,
        "DOCKER_MANIFEST_BINDING",
    )
    require(before == identity(archive), "ARCHIVE_CHANGED_DURING_READ")
    return {
        "status": "pass",
        "reference": reference,
        "root_index_json_sha256": records["index.json"]["sha256"],
        "index_digest": top["digest"],
        "manifest_digest": platform["digest"],
        "config_digest": manifest["config"]["digest"],
        "platform": "linux/amd64",
        "archive_sha256": archive_hash,
        "archive_file_identity": before,
        "all_archive_blob_hashes_verified": True,
        "layers_verified": len(layer_paths),
        "layer_verification": "sha256_and_descriptor_size",
        "selected_config_labels": {
            k: labels[k] for k in ("io.cpdi.source.context-sha256", "io.cpdi.source.kind")
        },
        "checked_at": datetime.now(UTC).isoformat(),
        **context,
    }


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("services", nargs="*", choices=list(SERVICES))
    parser.add_argument("--snapshot", required=True, help="absolute frozen snapshot directory")
    parser.add_argument("--finalize", action="store_true")
    parser.add_argument("--context-only", action="store_true")
    args = parser.parse_args()
    require(bool(args.services) != args.context_only, "CHOOSE_CONTEXT_OR_SERVICES")
    require(not args.finalize or bool(args.services), "FINALIZE_REQUIRES_SERVICES")
    signal.signal(signal.SIGALRM, lambda *_: (_ for _ in ()).throw(RuntimeError("READ_DEADLINE")))
    signal.alarm(1200)
    snap = Snapshot(args.snapshot)
    context = context_check(snap)
    if args.context_only:
        result = {"status": "pass", "scope": "context_only_no_image_approval", **context}
        write_exclusive(snap.out / "source-context-verified.json", result)
        print(json.dumps(result), flush=True)
        return
    for service in args.services:
        result = verify(snap, service, context)
        write_exclusive(snap.out / (service + ".oci-chain-verified.json"), result)
        print(json.dumps(result), flush=True)
    if args.finalize:
        combined = {name: snap.read(name + ".oci-chain-verified.json") for name in SERVICES}
        for name, value in combined.items():
            require(
                value["status"] == "pass"
                and value["context_sha256"] == snap.context
                and value["release_id"] == snap.release
                and value["archived_file_manifest_sha256"]
                == context["archived_file_manifest_sha256"]
                and value["archive_file_identity"] == identity(snap.out / (name + ".image.tar.gz")),
                "FINAL_IDENTITY_BINDING",
            )
        write_exclusive(snap.out / "oci-runtime-identity.json", combined)
        print("OCI_RUNTIME_IDENTITY_COMPLETE", flush=True)


if __name__ == "__main__":
    main()
