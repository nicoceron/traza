#!/usr/bin/env python3
"""Render release-specific import/promotion jobs without mutating the cluster."""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
from pathlib import Path

import yaml

PREFIX = "ghcr.io/nicoceron/col-data-engine/"


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write_json(path: Path, value: object) -> None:
    with path.open("x") as stream:
        stream.write(json.dumps(value, indent=2) + "\n")


def prepare(root: Path, output: Path, *, old_release: str, old_manifest: str) -> dict:
    if not re.fullmatch(r"sha-[a-f0-9]{40}", old_release) or old_manifest != (
        f"/srv/cpdi/work/release-evidence/{old_release}/activation-manifest-with-dane.json"
    ):
        raise ValueError("EXPLICIT_PRIOR_RELEASE_BINDING_REQUIRED")
    source = json.loads((output / "source-snapshot.json").read_text())
    context_hash = digest(output / "context.tar.gz")
    release = "sha-" + context_hash[:40]
    if source["release_id"] != release or source["context_tar_sha256"] != context_hash:
        raise ValueError("CONTEXT_HASH_MISMATCH")
    for template in ("image-import.yaml", "image-import-web.yaml", "dagster.yaml"):
        relative = "ops/kubernetes/" + template
        if digest(root / relative) != source["files"][relative]:
            raise ValueError("RELEASE_TEMPLATE_CHANGED_SINCE_FREEZE:" + template)
    provenance = "/srv/cpdi/work/release-inputs/" + release
    transfer = "/home/ceron/cpdi-image-transfer/" + release
    images = {}
    archives = {}
    for name in ("api", "dagster", "web"):
        inspect = json.loads((output / f"{name}.inspect.json").read_text())
        reference = PREFIX + name + ":" + release
        if (
            len(inspect) != 1
            or inspect[0]["RepoTags"] != [reference]
            or inspect[0]["Architecture"] != "amd64"
            or inspect[0]["Os"] != "linux"
            or inspect[0]["Config"].get("Labels", {}).get("io.cpdi.source.context-sha256")
            != context_hash
        ):
            raise ValueError("IMAGE_REFERENCE_OR_PLATFORM_MISMATCH")
        images[name] = {
            "reference": reference,
            "content_sha256": inspect[0]["Id"],
            "source_context_tar_sha256": context_hash,
        }
        archives[name] = digest(output / f"{name}.image.tar.gz")
    identity = {
        "schema_version": "1.0",
        "kind": "content_snapshot",
        "release_id": release,
        "source": {
            "context_tar_path": provenance + "/context.tar.gz",
            "context_tar_sha256": context_hash,
        },
        "images": {k: images[k] for k in ("api", "dagster")},
    }
    write_json(output / "release-identity.json", identity)
    helper = root / "ops/kubernetes/promote-existing-evidence.py"
    if digest(helper) != source["files"]["ops/kubernetes/promote-existing-evidence.py"]:
        raise ValueError("PROMOTION_HELPER_CHANGED_SINCE_FREEZE")
    with (output / "promote-existing-evidence.py").open("xb") as stream:
        stream.write(helper.read_bytes())
    jobs = []
    for name, node, template in (
        ("data", "pegasus", "image-import.yaml"),
        ("web", "thinker", "image-import-web.yaml"),
    ):
        job = yaml.safe_load((root / "ops/kubernetes" / template).read_text())
        job["metadata"]["name"] = f"cpdi-import-{name}-{context_hash[:12]}"
        spec = job["spec"]["template"]["spec"]
        if spec["nodeSelector"]["kubernetes.io/hostname"] != node:
            raise ValueError("IMPORT_NODE_MISMATCH")
        for volume in spec["volumes"]:
            if volume["name"] == "transfer":
                volume["hostPath"]["path"] = transfer
        container = spec["containers"][0]
        if name == "data":
            spec["volumes"].append(
                {
                    "name": "provenance",
                    "hostPath": {"path": provenance, "type": "DirectoryOrCreate"},
                }
            )
            container["volumeMounts"].append({"name": "provenance", "mountPath": "/provenance"})
            container["command"][-1] += "\n" + "\n".join(
                f"test ! -e /provenance/{file} && "
                f"install -m 0444 /transfer/{file} /provenance/{file}"
                for file in (
                    "context.tar.gz",
                    "release-identity.json",
                    "promote-existing-evidence.py",
                )
            )
        write_json(output / f"import-{name}.json", job)
        jobs.append(job["metadata"]["name"])
    dagster = next(
        d
        for d in yaml.safe_load_all((root / "ops/kubernetes/dagster.yaml").read_text())
        if d["kind"] == "Deployment" and d["metadata"]["name"] == "dagster-code"
    )
    spec = copy.deepcopy(dagster["spec"]["template"]["spec"])
    spec["restartPolicy"] = "Never"
    container = spec["containers"][0]
    container["image"] = images["dagster"]["reference"]
    container["name"] = "promote"
    for key in ("ports", "startupProbe", "readinessProbe", "livenessProbe"):
        container.pop(key, None)
    container["env"] += [
        # The helper is mounted outside /app; Python otherwise searches its
        # mounted directory instead of the immutable runtime's ops package.
        {"name": "PYTHONPATH", "value": "/app"},
        {"name": "CPDI_RELEASE_ID", "value": release},
        {"name": "CPDI_API_ACTIVATION_FILE", "value": ""},
    ]
    container["args"] = [
        "python",
        provenance + "/promote-existing-evidence.py",
        "--old-manifest",
        old_manifest,
        "--old-release",
        old_release,
        "--new-release",
        release,
        "--release-identity",
        provenance + "/release-identity.json",
        "--state-dir",
        "/srv/cpdi/state",
        "--work-dir",
        "/srv/cpdi/work",
    ]
    job = {
        "apiVersion": "batch/v1",
        "kind": "Job",
        "metadata": {"name": "cpdi-promote-" + context_hash[:12], "namespace": "cpdi"},
        "spec": {
            "backoffLimit": 0,
            "activeDeadlineSeconds": 600,
            "ttlSecondsAfterFinished": 3600,
            "template": {
                "metadata": {"labels": {"app.kubernetes.io/part-of": "cpdi"}},
                "spec": spec,
            },
        },
    }
    write_json(output / "promotion-template.json", {"job": job})
    receipt = {
        "prior_release_id": old_release,
        "prior_activation_manifest": old_manifest,
        "release_id": release,
        "context_sha256": context_hash,
        "images": images,
        "archive_sha256": archives,
        "transfer_dir": transfer,
        "provenance_dir": provenance,
        "import_jobs": jobs,
        "promotion_job": job["metadata"]["name"],
        "promotion_template_sha256": digest(output / "promotion-template.json"),
        "expected_activation": (
            f"/srv/cpdi/work/release-evidence/{release}/activation-manifest-with-dane.json"
        ),
    }
    write_json(output / "release-plan.json", receipt)
    return receipt


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--old-release", required=True)
    parser.add_argument("--old-manifest", required=True)
    args = parser.parse_args()
    print(
        json.dumps(
            prepare(
                args.root.resolve(),
                args.output.resolve(),
                old_release=args.old_release,
                old_manifest=args.old_manifest,
            )
        )
    )
