"""Check the mounted promotion helper's real generated runtime configuration."""

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def test_promotion_has_immutable_application_import_root(tmp_path):
    spec = importlib.util.spec_from_file_location(
        "prepare_snapshot_release", ROOT / "ops/kubernetes/prepare-snapshot-release.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    context = b"synthetic bounded release context"
    digest = hashlib.sha256(context).hexdigest()
    release = "sha-" + digest[:40]
    (tmp_path / "context.tar.gz").write_bytes(context)
    helper = "ops/kubernetes/promote-existing-evidence.py"
    (tmp_path / "source-snapshot.json").write_text(
        json.dumps(
            {
                "release_id": release,
                "context_tar_sha256": digest,
                "files": {
                    path: hashlib.sha256((ROOT / path).read_bytes()).hexdigest()
                    for path in (
                        helper,
                        "ops/kubernetes/image-import.yaml",
                        "ops/kubernetes/image-import-web.yaml",
                        "ops/kubernetes/dagster.yaml",
                    )
                },
            }
        )
    )
    for name in ("api", "dagster", "web"):
        (tmp_path / f"{name}.image.tar.gz").write_bytes(b"synthetic image archive")
        (tmp_path / f"{name}.inspect.json").write_text(
            json.dumps(
                [
                    {
                        "RepoTags": [module.PREFIX + name + ":" + release],
                        "Id": "sha256:" + "a" * 64,
                        "Architecture": "amd64",
                        "Os": "linux",
                        "Config": {"Labels": {"io.cpdi.source.context-sha256": digest}},
                    }
                ]
            )
        )
    old_release = "sha-" + "b" * 40
    old_manifest = (
        f"/srv/cpdi/work/release-evidence/{old_release}/activation-manifest-with-dane.json"
    )
    with pytest.raises(ValueError, match="EXPLICIT_PRIOR_RELEASE_BINDING_REQUIRED"):
        module.prepare(ROOT, tmp_path, old_release=old_release, old_manifest="/unrelated.json")
    assert not (tmp_path / "release-identity.json").exists()
    module.prepare(ROOT, tmp_path, old_release=old_release, old_manifest=old_manifest)
    job = json.loads((tmp_path / "promotion-template.json").read_text())["job"]
    assert not (tmp_path / "promote.json").exists()
    container = job["spec"]["template"]["spec"]["containers"][0]
    env = {entry["name"]: entry["value"] for entry in container["env"]}
    assert env["PYTHONPATH"] == "/app"
    assert container["args"][1].startswith("/srv/cpdi/work/release-inputs/")
    assert container["image"] == module.PREFIX + "dagster:" + release
    assert container["securityContext"]["readOnlyRootFilesystem"] is True
    assert job["spec"]["backoffLimit"] == 0
    assert container["args"][container["args"].index("--old-release") + 1] == old_release
    assert container["args"][container["args"].index("--old-manifest") + 1] == old_manifest
