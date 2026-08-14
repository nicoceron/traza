"""Workspace skeleton, lock, and default-profile import smoke tests."""

from __future__ import annotations

import json
import subprocess
import sys
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

WORKSPACE_PACKAGES: tuple[tuple[str, str, str], ...] = (
    ("packages/cpdi-contracts", "cpdi-contracts", "cpdi_contracts"),
    ("packages/cpdi-config", "cpdi-config", "cpdi_config"),
    ("packages/cpdi-object-store", "cpdi-object-store", "cpdi_object_store"),
    ("packages/cpdi-catalog-state", "cpdi-catalog-state", "cpdi_catalog_state"),
    ("packages/cpdi-app-state", "cpdi-app-state", "cpdi_app_state"),
    ("packages/cpdi-lakehouse", "cpdi-lakehouse", "cpdi_lakehouse"),
    ("packages/cpdi-ingest", "cpdi-ingest", "cpdi_ingest"),
    ("packages/cpdi-parsers", "cpdi-parsers", "cpdi_parsers"),
    ("packages/cpdi-source-socrata", "cpdi-source-socrata", "cpdi_source_socrata"),
    ("packages/cpdi-source-nada", "cpdi-source-nada", "cpdi_source_nada"),
    ("packages/cpdi-source-arcgis", "cpdi-source-arcgis", "cpdi_source_arcgis"),
    ("packages/cpdi-source-web", "cpdi-source-web", "cpdi_source_web"),
    ("packages/cpdi-quality", "cpdi-quality", "cpdi_quality"),
    ("packages/cpdi-geography", "cpdi-geography", "cpdi_geography"),
    ("packages/cpdi-metrics", "cpdi-metrics", "cpdi_metrics"),
    ("packages/cpdi-search", "cpdi-search", "cpdi_search"),
    ("packages/cpdi-query", "cpdi-query", "cpdi_query"),
    ("packages/cpdi-reports", "cpdi-reports", "cpdi_reports"),
    ("packages/cpdi-agent", "cpdi-agent", "cpdi_agent"),
    ("packages/cpdi-observability", "cpdi-observability", "cpdi_observability"),
    ("apps/api", "cpdi-api", "cpdi_api"),
    ("apps/dagster", "cpdi-orchestration", "cpdi_orchestration"),
    ("apps/web-contract", "web-contract", "web_contract"),
)

REQUIRED_MATRIX_IDS: frozenset[str] = frozenset(
    {
        "python",
        "uv",
        "ruff",
        "pytest",
        "pydantic",
        "pydantic-settings",
        "httpx",
        "dlt",
        "polars",
        "pyarrow",
        "duckdb",
        "sqlglot",
        "dagster",
        "dagster-webserver",
        "fastapi",
        "uvicorn",
        "pwdlib",
        "openai-agents",
        "jinja2",
        "weasyprint",
        "pylance",
    }
)


def test_python_version_pinned() -> None:
    """`.python-version` and root pyproject pin Python 3.12."""
    python_version = (REPO_ROOT / ".python-version").read_text(encoding="utf-8")
    assert "3.12" in python_version

    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    requires_python = pyproject["project"]["requires-python"]
    assert "3.12" in requires_python


def test_root_declares_uv_workspace() -> None:
    """Root pyproject.toml declares uv workspace members."""
    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    members = pyproject["tool"]["uv"]["workspace"]["members"]
    assert "packages/*" in members
    assert "apps/*" in members


def test_gitignore_and_editorconfig_exist() -> None:
    """Root hygiene files exist."""
    assert (REPO_ROOT / ".gitignore").is_file()
    assert (REPO_ROOT / ".editorconfig").is_file()


def test_all_package_stubs_exist() -> None:
    """Every workspace package has pyproject.toml, src module, and tests/."""
    for relpath, dist_name, module_name in WORKSPACE_PACKAGES:
        package_dir = REPO_ROOT / relpath
        pyproject_path = package_dir / "pyproject.toml"
        assert pyproject_path.is_file(), f"missing {pyproject_path}"
        data = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
        assert data["project"]["name"] == dist_name
        assert (package_dir / "src" / module_name / "__init__.py").is_file()
        assert (package_dir / "tests").is_dir()


def test_dependency_matrix_is_valid() -> None:
    """DEPENDENCY_MATRIX.toml parses and lists every approved dependency."""
    matrix_path = REPO_ROOT / "DEPENDENCY_MATRIX.toml"
    matrix = tomllib.loads(matrix_path.read_text(encoding="utf-8"))
    assert matrix["python_version"].startswith("3.12")
    assert matrix["lockfile"] == "uv.lock"
    assert matrix["lock_report"] == "artifacts/dependencies/lock-report.json"

    by_id = {entry["id"]: entry for entry in matrix["dependency"]}
    missing = REQUIRED_MATRIX_IDS - set(by_id)
    assert not missing, f"missing dependency ids: {sorted(missing)}"

    dlt = by_id["dlt"]
    assert dlt["required"] is False
    assert dlt["optional_group"] == "ingest-dlt"


def test_uv_lock_exists() -> None:
    """Committed uv.lock is present and non-empty."""
    lock_path = REPO_ROOT / "uv.lock"
    assert lock_path.is_file()
    assert lock_path.stat().st_size > 0


def test_sync_succeeds() -> None:
    """Default frozen sync excluding ingest-dlt succeeds."""
    result = subprocess.run(
        ["uv", "sync", "--frozen", "--no-group", "ingest-dlt"],
        cwd=REPO_ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def test_all_packages_importable() -> None:
    """Every default-profile workspace package imports cleanly."""
    modules = [module_name for _, _, module_name in WORKSPACE_PACKAGES]
    script = "\n".join(f"import {name}" for name in modules)
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=REPO_ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def test_dlt_excluded_default() -> None:
    """dlt is not importable in the default profile."""
    result = subprocess.run(
        [sys.executable, "-c", "import dlt"],
        cwd=REPO_ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert "ModuleNotFoundError" in result.stderr or "No module named 'dlt'" in result.stderr


def test_lock_report_valid() -> None:
    """Lock report script writes and prints parseable JSON with package metadata."""
    script = REPO_ROOT / "scripts" / "export_lock_report.py"
    result = subprocess.run(
        [sys.executable, str(script)],
        cwd=REPO_ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert "packages" in payload
    assert "python" in payload
    names = {entry["name"] for entry in payload["packages"]}
    assert "pydantic" in names
    assert "lancedb" not in names
    for entry in payload["packages"]:
        assert {"name", "version", "source", "hash"} <= set(entry)


def test_lock_report_is_environment_deterministic() -> None:
    """Lock report omits host Python/platform and uses uv.lock metadata."""
    script = REPO_ROOT / "scripts" / "export_lock_report.py"
    source_text = script.read_text(encoding="utf-8")
    assert "platform.python_version" not in source_text
    assert "sys.platform" not in source_text

    lock = tomllib.loads((REPO_ROOT / "uv.lock").read_text(encoding="utf-8"))
    result = subprocess.run(
        [sys.executable, str(script)],
        cwd=REPO_ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    requires_python = str(lock.get("requires-python", ""))
    assert payload["requires_python"] == requires_python
    assert payload["python"] == requires_python
    assert payload["python"] != sys.version.split()[0]
    assert payload.get("platform") != sys.platform
