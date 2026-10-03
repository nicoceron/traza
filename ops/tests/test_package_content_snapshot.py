import importlib.util
import json
import tarfile
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "snapshot_package", Path(__file__).parents[1] / "kubernetes/package-content-snapshot.py"
)
assert SPEC is not None and SPEC.loader is not None
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def test_filters_private_and_large_non_code_inputs():
    for name in (
        "apps/web/.env",
        "ops/runtime/production.env",
        "data/x.parquet",
        "data/x.xls",
        "data/x.xlsx",
        "releases/native_stack_r1/data/household-indicators/.scratch/receipt.json",
        "x.pem",
        "x.key",
        "x.sqlite-wal",
        "apps/web/node_modules/lib.js",
    ):
        assert not MODULE.selected(Path(name))
    assert MODULE.selected(Path("releases/native_stack_r1/data/source-foundation/manifest.json"))


def test_archive_and_full_hash_bind_exact_source(tmp_path, monkeypatch):
    root = tmp_path / "src"
    root.mkdir()
    (root / "Dockerfile.api").write_text("FROM scratch\n")
    monkeypatch.setattr(MODULE, "INPUTS", ("Dockerfile.api",))
    monkeypatch.setattr(MODULE.subprocess, "check_output", lambda *a, **k: "a" * 40)
    output = tmp_path / "release"
    result = MODULE.package(root, output)
    assert result["release_id"] == "sha-" + MODULE.digest(output / "context.tar.gz")[:40]
    assert result["source_is_git_commit"] is False
    with tarfile.open(output / "context.tar.gz") as archive:
        assert archive.getnames() == ["Dockerfile.api"]
    receipt = json.loads((output / "source-snapshot.json").read_text())
    assert receipt["files"]["Dockerfile.api"] == MODULE.digest(root / "Dockerfile.api")
    with pytest.raises(ValueError, match="SNAPSHOT_ALREADY_EXISTS"):
        MODULE.package(root, output)


def test_symlink_cannot_expand_build_scope(tmp_path, monkeypatch):
    root = tmp_path / "src"
    root.mkdir()
    outside = tmp_path / "private"
    outside.write_text("synthetic fixture")
    (root / "Dockerfile.api").symlink_to(outside)
    monkeypatch.setattr(MODULE, "INPUTS", ("Dockerfile.api",))
    with pytest.raises(ValueError, match="SYMLINK_BUILD_INPUT"):
        MODULE.package(root, tmp_path / "release")
