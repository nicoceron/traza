"""Package boundary enforcement: schema, DAG, imports, and path ownership."""

from __future__ import annotations

import subprocess
import sys
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CHECKER = REPO_ROOT / "scripts" / "check_boundaries.py"
FIXTURES = REPO_ROOT / "tests" / "foundation" / "fixtures"

REQUIRED_PACKAGE_TOML_FIELDS: tuple[str, ...] = (
    "id",
    "name",
    "depends_on",
    "owner_paths",
    "public_modules",
    "allowed_network",
    "declared_state_writes",
    "verify_command",
)

EXPECTED_PACKAGE_IDS: frozenset[str] = frozenset(f"P{index:02d}" for index in range(26))

WORKSPACE_PACKAGE_TOML: tuple[Path, ...] = (
    REPO_ROOT / "package.toml",
    REPO_ROOT / "packages" / "cpdi-contracts" / "package.toml",
    REPO_ROOT / "packages" / "cpdi-config" / "package.toml",
    REPO_ROOT / "packages" / "cpdi-object-store" / "package.toml",
    REPO_ROOT / "packages" / "cpdi-catalog-state" / "package.toml",
    REPO_ROOT / "packages" / "cpdi-app-state" / "package.toml",
    REPO_ROOT / "packages" / "cpdi-lakehouse" / "package.toml",
    REPO_ROOT / "packages" / "cpdi-ingest" / "package.toml",
    REPO_ROOT / "packages" / "cpdi-parsers" / "package.toml",
    REPO_ROOT / "packages" / "cpdi-source-socrata" / "package.toml",
    REPO_ROOT / "packages" / "cpdi-source-nada" / "package.toml",
    REPO_ROOT / "packages" / "cpdi-source-arcgis" / "package.toml",
    REPO_ROOT / "packages" / "cpdi-source-web" / "package.toml",
    REPO_ROOT / "packages" / "cpdi-quality" / "package.toml",
    REPO_ROOT / "packages" / "cpdi-geography" / "package.toml",
    REPO_ROOT / "packages" / "cpdi-metrics" / "package.toml",
    REPO_ROOT / "packages" / "cpdi-search" / "package.toml",
    REPO_ROOT / "packages" / "cpdi-query" / "package.toml",
    REPO_ROOT / "packages" / "cpdi-reports" / "package.toml",
    REPO_ROOT / "packages" / "cpdi-agent" / "package.toml",
    REPO_ROOT / "packages" / "cpdi-observability" / "package.toml",
    REPO_ROOT / "apps" / "api" / "package.toml",
    REPO_ROOT / "apps" / "dagster" / "package.toml",
    REPO_ROOT / "apps" / "web-contract" / "package.toml",
    REPO_ROOT / "ops" / "package.toml",
    REPO_ROOT / "tests" / "e2e" / "package.toml",
)


def _run_checker(*args: str, root: Path | None = None) -> subprocess.CompletedProcess[str]:
    command = [sys.executable, str(CHECKER), *args]
    if root is not None:
        command.extend(["--root", str(root)])
    return subprocess.run(
        command,
        cwd=REPO_ROOT,
        check=False,
        capture_output=True,
        text=True,
    )


def _combined_output(result: subprocess.CompletedProcess[str]) -> str:
    return f"{result.stdout}\n{result.stderr}"


def test_package_toml_exists_for_all_workspace_packages() -> None:
    """Every one of the 26 packages has a package.toml (VAL-FOUND-013)."""
    missing = [path for path in WORKSPACE_PACKAGE_TOML if not path.is_file()]
    assert not missing, f"missing package.toml files: {missing}"
    assert len(WORKSPACE_PACKAGE_TOML) == 26


def test_package_toml_declares_required_schema() -> None:
    """Each package.toml declares the required boundary-enforcement schema."""
    seen_ids: set[str] = set()
    for path in WORKSPACE_PACKAGE_TOML:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        missing = [field for field in REQUIRED_PACKAGE_TOML_FIELDS if field not in data]
        assert not missing, f"{path} missing fields: {missing}"
        assert isinstance(data["id"], str)
        assert isinstance(data["name"], str)
        assert isinstance(data["depends_on"], list)
        assert isinstance(data["owner_paths"], list)
        assert isinstance(data["public_modules"], list)
        assert isinstance(data["allowed_network"], list)
        assert isinstance(data["declared_state_writes"], list)
        assert isinstance(data["verify_command"], str)
        seen_ids.add(data["id"])
    assert seen_ids == EXPECTED_PACKAGE_IDS


def test_dag_check_passes_on_clean_workspace() -> None:
    """DAG validation exits 0 on the compliant workspace (VAL-FOUND-014)."""
    result = _run_checker("--check", "dag")
    assert result.returncode == 0, _combined_output(result)


def test_imports_check_passes_on_clean_workspace() -> None:
    """Import checker exits 0 on the compliant workspace (VAL-FOUND-016)."""
    result = _run_checker("--check", "imports")
    assert result.returncode == 0, _combined_output(result)


def test_paths_check_passes_on_clean_workspace() -> None:
    """Path ownership checker exits 0 on the compliant workspace (VAL-FOUND-020)."""
    result = _run_checker("--check", "paths")
    assert result.returncode == 0, _combined_output(result)


def test_stub_packages_pass_all_boundary_checks() -> None:
    """Empty stubs pass DAG, import, and path checks (VAL-FOUND-026)."""
    result = _run_checker()
    assert result.returncode == 0, _combined_output(result)


def test_cycle_fixture_is_detected() -> None:
    """A planted circular dependency is rejected (VAL-FOUND-015)."""
    result = _run_checker("--check", "dag", root=FIXTURES / "cycle")
    assert result.returncode != 0, _combined_output(result)
    assert "cycle" in _combined_output(result).lower()


def test_undeclared_import_fixture_is_detected() -> None:
    """A planted undeclared workspace import is flagged (VAL-FOUND-017)."""
    result = _run_checker("--check", "imports", root=FIXTURES / "undeclared_import")
    assert result.returncode != 0, _combined_output(result)
    assert "undeclared" in _combined_output(result).lower()


def test_private_import_fixture_is_detected() -> None:
    """A planted private cross-package import is flagged (VAL-FOUND-018)."""
    result = _run_checker("--check", "imports", root=FIXTURES / "private_import")
    assert result.returncode != 0, _combined_output(result)
    assert "private" in _combined_output(result).lower()


def test_undocumented_submodule_import_is_detected() -> None:
    """Cross-package imports must match public_modules exactly."""
    result = _run_checker("--check", "imports", root=FIXTURES / "undocumented_submodule")
    output = _combined_output(result)
    assert result.returncode != 0, output
    lowered = output.lower()
    assert "cpdi_contracts.internal" in lowered
    assert "public" in lowered or "undocumented" in lowered


def test_documented_public_module_import_is_allowed() -> None:
    """Documented public_modules imports remain allowed."""
    result = _run_checker("--check", "imports", root=FIXTURES / "allowed_public_import")
    assert result.returncode == 0, _combined_output(result)


def test_forbidden_framework_import_fixture_is_detected() -> None:
    """A planted forbidden framework import is flagged (VAL-FOUND-019)."""
    result = _run_checker("--check", "imports", root=FIXTURES / "forbidden_import")
    assert result.returncode != 0, _combined_output(result)
    assert "forbidden" in _combined_output(result).lower()


def test_path_violation_fixture_is_detected() -> None:
    """A planted cross-package path ownership violation is flagged (VAL-FOUND-021)."""
    result = _run_checker("--check", "paths", root=FIXTURES / "path_violation")
    assert result.returncode != 0, _combined_output(result)
    output = _combined_output(result).lower()
    assert "path" in output or "owner" in output


def test_all_negative_fixtures_fail_as_expected() -> None:
    """Every negative fixture fails its targeted checker (VAL-FOUND-025)."""
    cases = (
        ("cycle", "dag", "cycle"),
        ("undeclared_import", "imports", "undeclared"),
        ("private_import", "imports", "private"),
        ("forbidden_import", "imports", "forbidden"),
        ("path_violation", "paths", "path"),
        ("undocumented_submodule", "imports", "cpdi_contracts.internal"),
    )
    for fixture_name, check, needle in cases:
        result = _run_checker("--check", check, root=FIXTURES / fixture_name)
        output = _combined_output(result).lower()
        assert result.returncode != 0, f"{fixture_name} was not detected: {output}"
        assert needle in output or (fixture_name == "path_violation" and "owner" in output)
