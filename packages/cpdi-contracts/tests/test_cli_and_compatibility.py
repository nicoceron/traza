"""End-to-end CLI generation and schema compatibility tests."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from cpdi_contracts.cli import main as cli_main


def test_cli_generates_and_validates_all_artifacts(tmp_path: Path) -> None:
    assert cli_main(["--root", str(tmp_path), "generate-schemas"]) == 0
    assert cli_main(["--root", str(tmp_path), "generate-arrow-schemas"]) == 0
    assert cli_main(["--root", str(tmp_path), "generate-fixtures"]) == 0
    assert cli_main(["--root", str(tmp_path), "run-fixtures"]) == 0
    assert len(list((tmp_path / "contracts" / "jsonschema").glob("*.json"))) == 207
    assert len(list((tmp_path / "fixtures" / "contracts" / "valid").glob("*.json"))) == 207


def test_compatibility_checker_rejects_removed_field(tmp_path: Path) -> None:
    assert cli_main(["--root", str(tmp_path), "generate-schemas"]) == 0
    current = tmp_path / "contracts" / "jsonschema"
    baseline = tmp_path / "baseline"
    shutil.copytree(current, baseline)
    path = current / "ErrorDetail.json"
    schema = json.loads(path.read_text(encoding="utf-8"))
    del schema["properties"]["safe_message"]
    schema["required"].remove("safe_message")
    path.write_text(json.dumps(schema), encoding="utf-8")
    assert (
        cli_main(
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
        == 1
    )
