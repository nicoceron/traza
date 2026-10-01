"""Verification runner, reference registry, lock integrity, and CI tests."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = REPO_ROOT / "scripts"
FIXTURES = REPO_ROOT / "tests" / "foundation" / "fixtures"

P00_REFERENCE_IDS: frozenset[str] = frozenset(
    {
        "pypi.pylance",
        "pytest.monkeypatch",
        "pytest.tmp-path",
        "python.pyproject",
        "ruff.configuration",
        "uv.dependency-groups",
        "uv.project-locking",
        "weasyprint.security",
    }
)

REQUIRED_EVIDENCE_FIELDS: frozenset[str] = frozenset(
    {
        "package_id",
        "contract_version",
        "base_commit",
        "commands",
        "test_count",
        "schema_hashes",
        "fixture_hashes",
        "generated_at",
        "status",
    }
)

REQUIRED_CI_JOBS: tuple[str, ...] = (
    "sync",
    "format",
    "lint",
    "boundaries",
    "tests",
    "registry",
)


def _run(script: str, *args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPTS / script), *args],
        cwd=cwd or REPO_ROOT,
        check=False,
        capture_output=True,
        text=True,
    )


def _combined(result: subprocess.CompletedProcess[str]) -> str:
    return f"{result.stdout}\n{result.stderr}"


def test_reference_registry_exists_and_is_valid_json() -> None:
    """REFERENCE_REGISTRY.json exists and parses as JSON (VAL-FOUND-023)."""
    path = REPO_ROOT / "REFERENCE_REGISTRY.json"
    assert path.is_file(), "REFERENCE_REGISTRY.json is missing"
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert "references" in payload
    assert isinstance(payload["references"], list)
    assert payload["references"], "REFERENCE_REGISTRY.json has no references"


def test_reference_registry_covers_package_ids() -> None:
    """Every official P00 reference ID is present in the registry."""
    payload = json.loads((REPO_ROOT / "REFERENCE_REGISTRY.json").read_text(encoding="utf-8"))
    ids = {entry["id"] for entry in payload["references"]}
    missing = P00_REFERENCE_IDS - ids
    assert not missing, f"missing P00 reference ids: {sorted(missing)}"
    required_fields = {
        "id",
        "title",
        "url",
        "official_domain",
        "packages",
        "relevant_sections",
        "required_patterns",
        "forbidden_patterns",
    }
    for entry in payload["references"]:
        assert required_fields <= set(entry), f"{entry.get('id')} missing fields"


def test_check_references_exits_zero() -> None:
    """Reference checker exits 0 on the workspace registry (VAL-FOUND-023)."""
    result = _run("check_references.py")
    assert result.returncode == 0, _combined(result)


def test_check_references_detects_missing_reference() -> None:
    """A package required_reference_id absent from the registry is rejected."""
    result = _run("check_references.py", "--root", str(FIXTURES / "missing_reference"))
    assert result.returncode != 0, _combined(result)
    assert "missing" in _combined(result).lower()


def test_check_lock_exits_zero() -> None:
    """Lock integrity checker exits 0 on the committed lock."""
    result = _run("check_lock.py")
    assert result.returncode == 0, _combined(result)


def test_check_lock_detects_drift() -> None:
    """A planted lock-integrity violation is rejected."""
    result = _run("check_lock.py", "--root", str(FIXTURES / "lock_drift"))
    assert result.returncode != 0, _combined(result)
    output = _combined(result).lower()
    assert "lock" in output or "lancedb" in output or "drift" in output


def test_verify_package_p00_writes_evidence(tmp_path: Path) -> None:
    """verify_package.py P00 exits 0 and writes package/task evidence (VAL-FOUND-022)."""
    result = _run(
        "verify_package.py",
        "P00",
        "--task",
        "P00-VERIFY",
        "--output-root",
        str(tmp_path),
    )
    assert result.returncode == 0, _combined(result)
    package_evidence = tmp_path / "packages" / "P00.json"
    task_evidence = tmp_path / "tasks" / "P00-VERIFY.json"
    assert package_evidence.is_file(), f"missing {package_evidence}: {_combined(result)}"
    assert task_evidence.is_file(), f"missing {task_evidence}: {_combined(result)}"
    payload = json.loads(package_evidence.read_text(encoding="utf-8"))
    assert payload["status"] == "pass"


def test_evidence_has_required_fields(tmp_path: Path) -> None:
    """Evidence JSON includes the immutable verification schema fields."""
    result = _run(
        "verify_package.py",
        "P00",
        "--task",
        "P00-VERIFY",
        "--output-root",
        str(tmp_path),
    )
    assert result.returncode == 0, _combined(result)
    payload = json.loads((tmp_path / "packages" / "P00.json").read_text(encoding="utf-8"))
    missing = REQUIRED_EVIDENCE_FIELDS - set(payload)
    assert not missing, f"evidence missing fields: {sorted(missing)}"
    assert payload["package_id"] == "P00"
    assert payload["status"] in {"pass", "fail"}
    assert isinstance(payload["commands"], list)
    assert payload["commands"], "evidence commands list is empty"
    for command in payload["commands"]:
        assert "command" in command
        assert "exit_code" in command
    assert isinstance(payload["test_count"], dict)
    assert {"passed", "failed", "skipped"} <= set(payload["test_count"])
    assert payload["generated_at"]


def test_stale_evidence_is_rejected(tmp_path: Path) -> None:
    """Hand-edited or stale verification evidence fails the freshness check."""
    result = _run(
        "export_verification.py",
        "--check",
        "--evidence",
        str(FIXTURES / "stale_evidence" / "P00.json"),
        "--root",
        str(REPO_ROOT),
    )
    assert result.returncode != 0, _combined(result)
    assert "stale" in _combined(result).lower()


def test_ci_workflow_exists() -> None:
    """GitHub Actions CI workflow file exists (VAL-FOUND-024)."""
    path = REPO_ROOT / ".github" / "workflows" / "ci.yml"
    assert path.is_file()
    text = path.read_text(encoding="utf-8")
    assert text.strip(), "ci.yml is empty"
    assert "\t" not in text, "ci.yml must be valid YAML without tab indentation"


def _ci_definition_text() -> str:
    """The workflow plus every local composite action it uses (shared job setup)."""
    text = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    actions = sorted(set(re.findall(r"uses: (\./\.github/actions/[\w./-]+)", text)))
    assert actions, "CI must share its Python setup through a local composite action"
    parts = [text]
    for action in actions:
        path = REPO_ROOT / action.removeprefix("./") / "action.yml"
        assert path.is_file(), f"missing composite action: {action}"
        parts.append(path.read_text(encoding="utf-8"))
    return "\n".join(parts)


def test_ci_workflow_targets_python_312() -> None:
    """CI workflow pins Python 3.12."""
    assert 'python-version: "3.12"' in _ci_definition_text()


def test_ci_workflow_has_expected_jobs_and_steps() -> None:
    """CI workflow declares sync, format, lint, boundary, test, and registry jobs."""
    text = _ci_definition_text()
    for job in REQUIRED_CI_JOBS:
        assert f"{job}:" in text, f"missing CI job: {job}"
    assert "uv sync" in text
    assert "ruff format" in text
    assert "ruff check" in text
    assert "check_boundaries.py" in text
    assert "pytest" in text
    assert "check_references.py" in text or "REFERENCE_REGISTRY" in text
