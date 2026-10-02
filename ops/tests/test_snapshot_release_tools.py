"""Offline safety gates for reusable snapshot operators; no Docker/cluster mutations."""

from __future__ import annotations

import copy
import hashlib
import io
import json
import tarfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from ops.kubernetes.snapshot_release import build_images, rollout, scan_images, verify_oci_chain
from ops.kubernetes.snapshot_release.common import (
    PREFIX,
    SERVICES,
    app_migrations,
    file_hash,
    snapshot_directory,
    validate_scan,
    write_exclusive,
)


def archive(path: Path, files: dict[str, bytes]) -> None:
    with tarfile.open(path, "w:gz") as target:
        for name, body in files.items():
            member = tarfile.TarInfo(name)
            member.size = len(body)
            target.addfile(member, io.BytesIO(body))


@pytest.fixture
def snapshot(tmp_path):
    files = {"Dockerfile.api": b"test-only context", "migrations/app/p05_0031__future.sql": b"sql"}
    archive(tmp_path / "context.tar.gz", files)
    digest = file_hash(tmp_path / "context.tar.gz")
    source = {
        "kind": "content_snapshot",
        "source_is_git_commit": False,
        "base_git_commit": "a" * 40,
        "context_tar_sha256": digest,
        "context_bytes": (tmp_path / "context.tar.gz").stat().st_size,
        "release_id": "sha-" + digest[:40],
        "files": {name: hashlib.sha256(body).hexdigest() for name, body in files.items()},
    }
    write_exclusive(tmp_path / "source-snapshot.json", source)
    return verify_oci_chain.Snapshot(str(tmp_path))


def image_fixture(snap, service="api", *, wrong_size=False, corrupt_blob=False):
    files = {}

    def blob(value):
        body = value if isinstance(value, bytes) else json.dumps(value).encode()
        digest = hashlib.sha256(body).hexdigest()
        files["blobs/sha256/" + digest] = body
        return {"digest": "sha256:" + digest, "size": len(body)}

    layer = blob(b"synthetic OCI layer")
    labels = {
        "io.cpdi.source.context-sha256": snap.context,
        "io.cpdi.source.kind": "content_snapshot",
    }
    config = blob({"os": "linux", "architecture": "amd64", "config": {"Labels": labels}})
    platform = blob({"schemaVersion": 2, "config": config, "layers": [layer]})
    if wrong_size:
        platform["size"] += 1
    platform["platform"] = {"os": "linux", "architecture": "amd64"}
    index = blob({"schemaVersion": 2, "manifests": [platform]})
    reference = PREFIX + service + ":" + snap.release
    index["annotations"] = {"io.containerd.image.name": reference}
    files["index.json"] = json.dumps({"schemaVersion": 2, "manifests": [index]}).encode()
    files["oci-layout"] = b'{"imageLayoutVersion":"1.0.0"}'
    files["manifest.json"] = json.dumps(
        [
            {
                "RepoTags": [reference],
                "Config": "blobs/sha256/" + config["digest"][7:],
                "Layers": ["blobs/sha256/" + layer["digest"][7:]],
            }
        ]
    ).encode()
    if corrupt_blob:
        files["blobs/sha256/" + layer["digest"][7:]] = b"tampered layer"
    target = snap.out / f"{service}.image.tar.gz"
    archive(target, files)
    inspection = [
        {
            "Id": index["digest"],
            "RepoTags": [reference],
            "Os": "linux",
            "Architecture": "amd64",
            "Config": {"Labels": labels},
        }
    ]
    write_exclusive(snap.out / f"{service}.inspect.json", inspection)
    write_exclusive(
        snap.out / f"{service}.build-receipt.json",
        {
            "service": service,
            "reference": reference,
            "build_exit": 0,
            "registry_push": False,
            "context_sha256": snap.context,
            "image_id": index["digest"],
            "saved": True,
            "archive_sha256": file_hash(target),
        },
    )
    return reference, index["digest"]


def test_snapshot_paths_are_explicit_and_not_symlink_aliases(tmp_path):
    assert snapshot_directory(str(tmp_path)) == tmp_path
    with pytest.raises(ValueError, match="ABSOLUTE"):
        snapshot_directory("snapshot")
    alias = tmp_path / "alias"
    alias.symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(ValueError, match="CANONICAL"):
        snapshot_directory(alias)


@pytest.mark.parametrize(
    "mode,databases",
    [
        ("app-only", "app.sqlite"),
        ("app-catalog", "app.sqlite and catalog.sqlite as one bound recovery set"),
    ],
)
def test_rollback_note_names_the_selected_recovery_set(mode, databases):
    assert rollout.rollback_note(mode) == (
        "Apply ONLY via the documented rollback procedure, "
        f"after scaling writers to 0 and restoring {databases}."
    )


def test_rollback_note_refuses_an_unknown_recovery_mode():
    with pytest.raises(SystemExit, match="RECOVERY_MODE"):
        rollout.rollback_note("catalog-only")


def test_context_verification_checks_every_frozen_member(snapshot):
    result = verify_oci_chain.context_check(snapshot)
    assert result["archived_files_verified"] == 2
    snapshot.source["files"]["Dockerfile.api"] = "0" * 64
    with pytest.raises(RuntimeError, match="CONTEXT_MEMBER_HASH"):
        verify_oci_chain.context_check(snapshot)


def test_context_verification_rejects_extra_members(snapshot):
    snapshot.source["files"].pop("Dockerfile.api")
    with pytest.raises(RuntimeError, match="CONTEXT_MEMBER_SET"):
        verify_oci_chain.context_check(snapshot)


def test_oci_chain_verifies_index_platform_config_layers_and_context(snapshot):
    reference, image_id = image_fixture(snapshot)
    result = verify_oci_chain.verify(snapshot, "api", verify_oci_chain.context_check(snapshot))
    assert result["reference"] == reference and result["index_digest"] == image_id
    assert result["all_archive_blob_hashes_verified"] and result["layers_verified"] == 1
    assert result["platform"] == "linux/amd64"


@pytest.mark.parametrize(
    "fault,code", [("wrong_size", "DESCRIPTOR_HASH_OR_SIZE"), ("corrupt_blob", "BLOB_CONTENT_HASH")]
)
def test_oci_chain_fails_closed_on_size_or_content_mismatch(snapshot, fault, code):
    image_fixture(snapshot, **{fault: True})
    with pytest.raises(RuntimeError, match=code):
        verify_oci_chain.verify(snapshot, "api", verify_oci_chain.context_check(snapshot))


def report(reference="image:tag", image_id="sha256:" + "a" * 64, findings=None, kind="os-pkgs"):
    return {
        "ArtifactType": "container_image",
        "Metadata": {"RepoTags": [reference], "ImageID": image_id},
        "Results": [{"Class": kind, "Vulnerabilities": findings or []}],
    }


@pytest.mark.parametrize(
    "severity,fixed,kind,code",
    [
        ("CRITICAL", "", "os-pkgs", "CRITICAL_VULNERABILITY"),
        ("HIGH", "2.0", "os-pkgs", "FIXABLE_HIGH"),
        ("HIGH", "", "lang-pkgs", "UNFIXED_APPLICATION_HIGH"),
    ],
)
def test_scan_policy_blocks_critical_fixable_and_application_findings(severity, fixed, kind, code):
    data = report(
        findings=[
            {
                "Severity": severity,
                "FixedVersion": fixed,
                "VulnerabilityID": "CVE-test",
                "PkgName": "test",
            }
        ],
        kind=kind,
    )
    with pytest.raises(ValueError, match=code):
        validate_scan(data, reference="image:tag", image_id="sha256:" + "a" * 64)


def test_scan_policy_exposes_unfixed_os_findings_and_rejects_wrong_image():
    data = report(findings=[{"Severity": "HIGH", "VulnerabilityID": "CVE-test", "PkgName": "test"}])
    assert validate_scan(data, reference="image:tag", image_id="sha256:" + "a" * 64) == [
        {"id": "CVE-test", "package": "test"}
    ]
    with pytest.raises(ValueError, match="SCAN_IDENTITY"):
        validate_scan(data, reference="different:tag", image_id="sha256:" + "a" * 64)


def test_scan_runner_keeps_exclusive_reports_and_uses_frozen_image_id(snapshot, monkeypatch):
    images = {service: image_fixture(snapshot, service) for service in SERVICES}
    calls = []

    def trivy(command, **kwargs):
        reference = command[-1]
        service = next(name for name, values in images.items() if values[0] == reference)
        calls.append(command)
        kwargs["stdout"].write(json.dumps(report(*images[service])).encode())

    monkeypatch.setattr(scan_images.subprocess, "run", trivy)
    result = scan_images.scan(snapshot.out)
    assert result["status"] == "pass" and len(calls) == 3
    with pytest.raises(FileExistsError, match="SCAN_OUTPUT_EXISTS"):
        scan_images.scan(snapshot.out)
    assert len(calls) == 3


def test_existing_save_or_receipt_is_never_overwritten_or_starts_docker(tmp_path, monkeypatch):
    target = tmp_path / "image.tar.gz"
    target.write_bytes(b"retained")
    monkeypatch.setattr(
        build_images.subprocess, "Popen", lambda *a, **k: pytest.fail("Docker started")
    )
    with pytest.raises(FileExistsError):
        build_images.save("image:tag", target)
    assert target.read_bytes() == b"retained"
    with pytest.raises(FileExistsError):
        write_exclusive(target, {"changed": True})


def test_deployment_patches_enforce_resource_version_image_and_container_identity():
    live = {
        "metadata": {"name": "cpdi-api", "resourceVersion": "12"},
        "spec": {
            "template": {
                "spec": {
                    "containers": [{"name": "api", "image": "image:prior"}],
                    "volumes": [],
                }
            }
        },
    }
    desired = copy.deepcopy(live)
    desired["spec"]["template"]["spec"]["containers"][0]["image"] = "image:next"
    patch = rollout.deployment_patch(live, desired, None)
    assert rollout.apply_patch(live, patch) == desired
    for changed in [{"metadata": {"resourceVersion": "13"}}, {"image": "image:other"}]:
        current = copy.deepcopy(live)
        if "metadata" in changed:
            current["metadata"].update(changed["metadata"])
        else:
            current["spec"]["template"]["spec"]["containers"][0].update(changed)
        with pytest.raises(SystemExit, match="LOCAL_TEST_FAILED"):
            rollout.apply_patch(current, patch)


def test_release_apply_cannot_use_missing_scan_trial_escape(snapshot, monkeypatch):
    records = {}
    for service in SERVICES:
        image_fixture(snapshot, service)
        records[service] = verify_oci_chain.verify(
            snapshot, service, verify_oci_chain.context_check(snapshot)
        )
    prior = "sha-" + "b" * 40
    write_exclusive(snapshot.out / "oci-runtime-identity.json", records)
    write_exclusive(
        snapshot.out / "release-plan.json",
        {
            "release_id": snapshot.release,
            "prior_release_id": prior,
            "context_sha256": snapshot.context,
            "expected_activation": (
                f"/srv/cpdi/work/release-evidence/{snapshot.release}/"
                "activation-manifest-with-dane.json"
            ),
            "prior_activation_manifest": (
                f"/srv/cpdi/work/release-evidence/{prior}/activation-manifest-with-dane.json"
            ),
            "images": {
                name: {"content_sha256": record["index_digest"]} for name, record in records.items()
            },
            "archive_sha256": {name: record["archive_sha256"] for name, record in records.items()},
        },
    )
    monkeypatch.setattr(rollout, "kubectl", lambda *a, **k: pytest.fail("Cluster called"))
    args = SimpleNamespace(
        snapshot=str(snapshot.out), prior_identity="/missing/prior.json", plan_dir="plan"
    )
    with pytest.raises(SystemExit, match="SCAN_MISSING"):
        rollout.apply(args)


def test_migration_acceptance_uses_frozen_inventory_beyond_previous_release(snapshot):
    assert app_migrations(snapshot.source) == ["p05_0031"]
    snapshot.source["files"]["migrations/app/p05_0031__duplicate.sql"] = "a" * 64
    with pytest.raises(ValueError, match="FROZEN_MIGRATIONS_INVALID"):
        app_migrations(snapshot.source)
