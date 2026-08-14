"""Tests for the cpdi_contracts.cli entry point."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from cpdi_contracts.cli import main as cli_main

REPO_ROOT = Path(__file__).resolve().parents[3]


def test_cli_generate_schemas(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """generate-schemas writes files and prints a directory hash."""
    rc = cli_main(["--root", str(tmp_path), "generate-schemas"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "directory sha256:" in out
    files = list((tmp_path / "contracts" / "jsonschema").glob("*.json"))
    assert len(files) >= 80


def test_cli_generate_arrow_schemas(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """generate-arrow-schemas writes a manifest and prints a hash."""
    rc = cli_main(["--root", str(tmp_path), "generate-arrow-schemas"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "directory sha256:" in out
    assert (tmp_path / "contracts" / "arrow" / "manifest.json").is_file()


def test_cli_generate_fixtures(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """generate-fixtures writes valid and invalid fixture files."""
    rc = cli_main(["--root", str(tmp_path), "generate-fixtures"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "valid fixtures" in out
    assert "invalid fixtures" in out
    assert len(list((tmp_path / "fixtures" / "contracts" / "valid").glob("*.json"))) >= 20
    assert len(list((tmp_path / "fixtures" / "contracts" / "invalid").glob("*.json"))) >= 10


def test_cli_run_fixtures_passes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """run-fixtures validates generated fixtures and exits 0."""
    cli_main(["--root", str(tmp_path), "generate-fixtures"])
    rc = cli_main(["--root", str(tmp_path), "run-fixtures"])
    assert rc == 0
    assert "all" in capsys.readouterr().out


def test_cli_run_fixtures_detects_bad_invalid(tmp_path: Path) -> None:
    """run-fixtures fails when an invalid fixture is actually valid."""
    cli_main(["--root", str(tmp_path), "generate-fixtures"])
    # Overwrite an invalid fixture with a valid payload so it is NOT rejected
    bad = tmp_path / "fixtures" / "contracts" / "invalid" / "HashRef_missing_required.json"
    bad.write_text(json.dumps({"algorithm": "sha256", "hex_digest": "e" * 64}), encoding="utf-8")
    rc = cli_main(["--root", str(tmp_path), "run-fixtures"])
    assert rc == 1


def test_cli_check_compatibility_additive(tmp_path: Path) -> None:
    """check-compatibility exits 0 for additive-only changes."""
    baseline = tmp_path / "contracts" / "jsonschema"
    cli_main(["--root", str(tmp_path), "generate-schemas"])
    # Add a new optional field to one schema
    target = baseline / "ErrorDetail.json"
    schema = json.loads(target.read_text(encoding="utf-8"))
    schema["properties"]["note"] = {"type": "string"}
    target.write_text(json.dumps(schema, sort_keys=True), encoding="utf-8")
    rc = cli_main(
        [
            "--root",
            str(tmp_path),
            "check-compatibility",
            "--baseline",
            str(baseline),
            "--current",
            str(baseline),
        ]
    )
    # Comparing against itself with the modification is additive only
    assert rc == 0


def test_cli_check_compatibility_breaking(tmp_path: Path) -> None:
    """check-compatibility exits 1 when a breaking change is detected."""
    cli_main(["--root", str(tmp_path), "generate-schemas"])
    current = tmp_path / "contracts" / "jsonschema"
    baseline = tmp_path / "baseline"
    import shutil

    shutil.copytree(current, baseline)
    # Remove a field from the current schema (breaking)
    target = current / "ErrorDetail.json"
    schema = json.loads(target.read_text(encoding="utf-8"))
    schema["properties"].pop("safe_message", None)
    schema["required"] = [r for r in schema.get("required", []) if r != "safe_message"]
    target.write_text(json.dumps(schema, sort_keys=True), encoding="utf-8")
    rc = cli_main(
        [
            "--root",
            str(tmp_path),
            "check-compatibility",
            "--baseline",
            str(baseline),
            "--current",
            str(current),
        ]
    )
    assert rc == 1


def test_cli_check_compatibility_missing_baseline(tmp_path: Path) -> None:
    """check-compatibility exits 2 when baseline directory is missing."""
    rc = cli_main(
        [
            "--root",
            str(tmp_path),
            "check-compatibility",
            "--baseline",
            str(tmp_path / "nonexistent"),
        ]
    )
    assert rc == 2


def test_cli_default_root_uses_repo() -> None:
    """The default root resolves to the repository root."""
    from cpdi_contracts.cli import _default_root

    assert _default_root().resolve() == REPO_ROOT.resolve()
