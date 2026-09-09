"""Isolated file-safety tests, not publisher or real-release acceptance."""

import hashlib
import json
import os
from pathlib import Path

import pytest
from ops import retained_artifacts as tool


@pytest.fixture
def source(tmp_path):
    root = tmp_path / "source"
    for name in tool.REQUIRED:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"isolated non-product file fixture")
    for name in ("source-foundation", "survey-discovery"):
        (root / name / "manifest.json").write_text(json.dumps({"artifacts": {}}))
    (root / "source-foundation/coverage-matrix/manifest.json").write_text("{}")
    return root


def pin(path, value):
    path.write_text(tool.canonical(value) + "\n")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_export_hash_pin_and_verify_are_portable(source, tmp_path):
    manifest = tool.export_manifest(source)
    assert manifest["roots"] == list(tool.ROOTS)
    assert str(tmp_path) not in tool.canonical(manifest)
    path = tmp_path / "manifest.json"
    digest = tool.write_manifest(path, manifest)
    actual = tool.load_manifest(path, digest)
    assert actual == manifest
    assert tool.verify(source, actual)["files"] == len(tool.REQUIRED)
    with pytest.raises(FileExistsError):
        tool.write_manifest(path, manifest)
    with pytest.raises(tool.Refused, match="MANIFEST_HASH_MISMATCH"):
        tool.load_manifest(path, "0" * 64)


def test_hydrate_preserves_other_data_and_exact_existing_files(source, tmp_path):
    manifest = tool.export_manifest(source)
    destination = tmp_path / "clone-data"
    destination.mkdir()
    unrelated = destination / "small-tracked-aggregate.json"
    unrelated.write_text("do not change")
    first = tool.hydrate(source, destination, manifest)
    before = {n: (destination / n).stat().st_ino for n in manifest["files"]}
    second = tool.hydrate(source, destination, manifest)
    assert first["copied_files"] == len(manifest["files"])
    assert second["copied_files"] == 0
    assert second["preserved_existing_files"] == len(manifest["files"])
    assert before == {n: (destination / n).stat().st_ino for n in manifest["files"]}
    assert unrelated.read_text() == "do not change"


@pytest.mark.parametrize(
    "name",
    [
        "../resources.json",
        "/source-foundation/resources.json",
        "https://example.org/data.json",
        "source-foundation/../outside.json",
        "source-foundation//manifest.json",
        "source-foundation/a\\b.json",
        "source-foundation/credentials.json",
        "source-foundation/secret.json",
        "source-foundation/company-directory.json",
        "source-foundation/rues.sqlite",
        "source-foundation/raw.parquet",
        "source-foundation/raw.xlsx",
        "source-foundation/.env",
        "source-foundation/raw.zip",
        "source-foundation/arbitrary.sqlite3",
        "survey-discovery/search.sqlite3-wal",
        "source-foundation/token.json",
        "source-foundation/./manifest.json",
    ],
)
def test_untrusted_manifest_paths_cannot_expand_scope(source, name):
    manifest = tool.export_manifest(source)
    manifest["files"][name] = {"bytes": 0, "sha256": "0" * 64}
    with pytest.raises(tool.Refused):
        tool.validate_contract(manifest)


@pytest.mark.parametrize("kind", ["root", "ancestor", "leaf"])
def test_symlinks_fail_before_provisioning(source, tmp_path, kind):
    manifest = tool.export_manifest(source)
    destination = tmp_path / "destination"
    destination.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    if kind == "root":
        (destination / "source-foundation").symlink_to(outside, target_is_directory=True)
    elif kind == "ancestor":
        (destination / "source-foundation").mkdir()
        (destination / "source-foundation/coverage-matrix").symlink_to(
            outside, target_is_directory=True
        )
    else:
        (destination / "source-foundation").mkdir()
        (destination / "source-foundation/manifest.json").symlink_to(
            source / "source-foundation/manifest.json"
        )
    with pytest.raises((OSError, tool.Refused)):
        tool.hydrate(source, destination, manifest)
    assert list(outside.iterdir()) == []


def test_source_root_ancestor_symlink_rejected(source, tmp_path):
    link = tmp_path / "link"
    link.symlink_to(source, target_is_directory=True)
    with pytest.raises(OSError):
        tool.export_manifest(link)


def test_missing_corrupt_and_extra_files_fail_truthfully(source, tmp_path):
    manifest = tool.export_manifest(source)
    missing = tmp_path / "clean-clone"
    missing.mkdir()
    with pytest.raises(tool.Refused, match="RETAINED_ROOT_MISSING_RUN_HYDRATE"):
        tool.verify(missing, manifest)
    path = source / "survey-discovery/studies.jsonl.gz"
    original = path.read_bytes()
    path.write_bytes(b"x" * len(original))
    with pytest.raises(tool.Refused, match="ARTIFACT_HASH_MISMATCH"):
        tool.hydrate(source, missing, manifest)
    assert list(missing.iterdir()) == []
    path.write_bytes(original)
    (source / "survey-discovery/unexpected.json").write_text("{}")
    with pytest.raises(tool.Refused, match="ARTIFACT_SET_MISMATCH"):
        tool.verify(source, manifest)


def test_hydrate_never_overwrites_wrong_existing_bytes(source, tmp_path):
    manifest = tool.export_manifest(source)
    destination = tmp_path / "destination"
    existing = destination / "survey-discovery/studies.jsonl.gz"
    existing.parent.mkdir(parents=True)
    existing.write_bytes(b"wrong")
    with pytest.raises(tool.Refused, match="ARTIFACT_SIZE_MISMATCH"):
        tool.hydrate(source, destination, manifest)
    assert existing.read_bytes() == b"wrong"
    assert not (destination / "source-foundation").exists()


def test_partial_copy_failure_is_not_success_or_cleaned_up(source, tmp_path, monkeypatch):
    manifest = tool.export_manifest(source)
    destination = tmp_path / "destination"
    destination.mkdir()
    actual = tool.read_file

    def fail(*args, **kwargs):
        if kwargs.get("destination_fd") is not None:
            os.write(kwargs["destination_fd"], b"partial")
            raise OSError("private path/payload must not be printed")
        return actual(*args, **kwargs)

    monkeypatch.setattr(tool, "read_file", fail)
    with pytest.raises(OSError):
        tool.hydrate(source, destination, manifest)
    partial = [p for p in destination.rglob("*") if p.is_file()]
    assert len(partial) == 1 and partial[0].read_bytes() == b"partial"


def test_declared_artifact_missing_or_mismatched_cannot_be_exported(source):
    path = source / "survey-discovery/manifest.json"
    path.write_text(json.dumps({"artifacts": {"missing.json": {"sha256": "0" * 64}}}))
    with pytest.raises(tool.Refused, match="DECLARED_ARTIFACT_MISSING"):
        tool.export_manifest(source)
    path.write_text(json.dumps({"artifacts": {"studies.jsonl.gz": {"sha256": "0" * 64}}}))
    with pytest.raises(tool.Refused, match="PRODUCER_HASH_MISMATCH"):
        tool.export_manifest(source)


def test_required_indexes_cannot_be_dropped_from_manifest(source):
    manifest = tool.export_manifest(source)
    del manifest["files"]["survey-discovery/search.sqlite3"]
    with pytest.raises(tool.Refused, match="MANIFEST_CLOSURE_INCOMPLETE"):
        tool.validate_contract(manifest)


def test_empty_documented_lock_excluded_but_nonempty_refused(source):
    lock = source / tool.TRANSIENT
    lock.parent.mkdir()
    lock.touch()
    manifest = tool.export_manifest(source)
    assert tool.TRANSIENT not in manifest["files"]
    lock.write_bytes(b"active")
    with pytest.raises(tool.Refused, match="LOCK_NOT_EMPTY"):
        tool.verify(source, manifest)


def test_non_regular_and_hardlinked_files_rejected(source, tmp_path):
    path = source / "survey-discovery/pipe.json"
    os.mkfifo(path)
    with pytest.raises(tool.Refused, match="REGULAR_FILE_REQUIRED"):
        tool.export_manifest(source)
    path.unlink()
    os.link(source / "survey-discovery/studies.jsonl.gz", tmp_path / "shared")
    with pytest.raises(tool.Refused, match="REGULAR_FILE_REQUIRED"):
        tool.export_manifest(source)


def test_only_empty_scratch_is_excluded_without_reading_payload(source):
    scratch = source / "source-foundation/.scratch"
    scratch.mkdir()
    assert tool.export_manifest(source)
    (scratch / "untrusted-body").write_bytes(b"isolated fixture")
    with pytest.raises(tool.Refused, match="PRIVATE_SCRATCH_PRESENT"):
        tool.export_manifest(source)


def test_file_mutated_after_hash_invalidates_whole_inventory(source, monkeypatch):
    actual = tool.declared_closure

    def mutate(fd, files):
        actual(fd, files)
        (source / "survey-discovery/studies.jsonl.gz").write_bytes(b"changed after read")

    monkeypatch.setattr(tool, "declared_closure", mutate)
    with pytest.raises(tool.Refused, match="SOURCE_INVENTORY_CHANGED"):
        tool.export_manifest(source)


def test_streaming_read_and_copy_work_with_small_chunks(source, tmp_path, monkeypatch):
    monkeypatch.setattr(tool, "CHUNK", 7)
    manifest = tool.export_manifest(source)
    output = tmp_path / "manifest.json"
    digest = tool.write_manifest(output, manifest)
    assert tool.load_manifest(output, digest) == manifest
    destination = tmp_path / "clone"
    destination.mkdir()
    assert tool.hydrate(source, destination, manifest)["status"] == "hydrated_and_verified"


def test_gap_verification_components_use_documented_foundation_base(source):
    component = source / "source-foundation/gap-profiles/batch-0000/manifest.json"
    component.parent.mkdir(parents=True)
    component.write_text("{}")
    receipt = source / "source-foundation/gap-verification/manifest.json"
    receipt.parent.mkdir()
    receipt.write_text(
        json.dumps(
            {
                "version": "source-foundation-gap-verification/1",
                "component_manifest_sha256": {
                    "gap-profiles/batch-0000": hashlib.sha256(component.read_bytes()).hexdigest()
                },
            }
        )
    )
    assert tool.export_manifest(source)


def test_bounded_counts_sizes_and_duplicate_destination(source, monkeypatch):
    manifest = tool.export_manifest(source)
    with pytest.raises(tool.Refused, match="SOURCE_EQUALS_DESTINATION"):
        tool.hydrate(source, source, manifest)
    monkeypatch.setattr(tool, "MAX_FILES", 1)
    with pytest.raises(tool.Refused, match=r"(ENTRY_LIMIT|FILE_COUNT_LIMIT)"):
        tool.export_manifest(source)


def test_manifest_rejects_duplicate_keys_and_bool_sizes(source, tmp_path):
    path = tmp_path / "manifest.json"
    path.write_text('{"version":1,"version":2}')
    with pytest.raises(tool.Refused, match="DUPLICATE_MANIFEST_KEY"):
        tool.load_manifest(path, hashlib.sha256(path.read_bytes()).hexdigest())
    value = tool.export_manifest(source)
    next(iter(value["files"].values()))["bytes"] = True
    with pytest.raises(tool.Refused, match="FILE_SIZE_LIMIT"):
        tool.validate_contract(value)


def test_cli_missing_clean_clone_does_not_claim_success(source, tmp_path, capsys):
    path = tmp_path / "manifest.json"
    digest = pin(path, tool.export_manifest(source))
    destination = tmp_path / "clone"
    destination.mkdir()
    assert (
        tool.main(
            [
                "verify",
                "--data-root",
                str(destination),
                "--manifest",
                str(path),
                "--manifest-sha256",
                digest,
            ]
        )
        == 1
    )
    result = json.loads(capsys.readouterr().out)
    assert result["code"] == "RETAINED_ROOT_MISSING_RUN_HYDRATE"
    assert str(tmp_path) not in json.dumps(result)


def test_only_stdlib_imports_and_no_network_or_subprocess():
    import ast
    import sys

    tree = ast.parse(Path(tool.__file__).read_text())
    names = {
        node.module.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
    }
    names |= {
        alias.name.split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    }
    assert names <= sys.stdlib_module_names
    assert not names & {"subprocess", "socket", "urllib", "http", "sqlite3", "tarfile", "zipfile"}
