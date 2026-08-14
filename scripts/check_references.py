"""Validate REFERENCE_REGISTRY.json entries and per-package reference IDs."""

from __future__ import annotations

import argparse
import json
import sys
import tomllib
from collections.abc import Iterable, Sequence
from pathlib import Path
from urllib.parse import urlparse

REQUIRED_ENTRY_FIELDS: tuple[str, ...] = (
    "id",
    "title",
    "url",
    "official_domain",
    "packages",
    "relevant_sections",
    "required_patterns",
    "forbidden_patterns",
)

DEFAULT_PACKAGE_REFERENCES: dict[str, tuple[str, ...]] = {
    "P00": (
        "pypi.pylance",
        "pytest.monkeypatch",
        "pytest.tmp-path",
        "python.pyproject",
        "ruff.configuration",
        "uv.dependency-groups",
        "uv.project-locking",
        "weasyprint.security",
    ),
    "P01": ("geoparquet.spec", "pyarrow.parquet", "pydantic.models"),
    "P02": ("pydantic.models", "pydantic.settings", "pytest.monkeypatch"),
    "P03": ("hetzner.object-credentials", "pyarrow.s3"),
    "P04": ("pytest.tmp-path", "sqlite.pragma"),
    "P05": (
        "fastapi.cookie-security",
        "owasp.csrf",
        "owasp.password-storage",
        "owasp.session-management",
        "pwdlib.argon2",
        "pytest.tmp-path",
        "python.getpass",
        "python.secrets",
        "sqlite.pragma",
    ),
    "P06": (
        "dagster.concurrency",
        "duckdb.security",
        "duckdb.workload-tuning",
        "ducklake.connecting",
        "ducklake.maintenance",
        "ducklake.sqlite-catalog",
        "geoparquet.spec",
        "pyarrow.parquet",
        "pyarrow.s3",
        "pytest.tmp-path",
        "sqlite.pragma",
    ),
    "P07": (
        "dlt.incremental",
        "httpx.clients",
        "httpx.extensions",
        "httpx.resource-limits",
        "httpx.streaming",
        "httpx.timeouts",
        "httpx.transports",
        "owasp.ssrf",
        "pyarrow.s3",
        "pytest.monkeypatch",
        "python.ipaddress",
        "uv.dependency-groups",
    ),
    "P08": ("polars.lazy", "polars.streaming", "pyarrow.parquet"),
    "P09": ("socrata.consumer-api",),
    "P10": ("nada.catalog-api",),
    "P11": ("arcgis.query",),
    "P12": ("httpx.clients", "httpx.timeouts", "owasp.ssrf"),
    "P13": ("polars.lazy", "polars.streaming"),
    "P14": ("geoparquet.spec", "polars.lazy", "polars.streaming", "pyarrow.parquet"),
    "P15": ("polars.lazy", "polars.streaming"),
    "P16": (
        "dagster.concurrency",
        "lance.fts",
        "lance.quickstart",
        "lance.vector",
        "pypi.pylance",
        "pytest.tmp-path",
    ),
    "P17": ("duckdb.security", "duckdb.workload-tuning", "sqlglot.ast"),
    "P18": (
        "jinja.strict-undefined",
        "owasp.ssrf",
        "weasyprint.security",
        "weasyprint.url-fetcher",
    ),
    "P19": (
        "openai.function-tools",
        "openai.guardrails",
        "openai.tracing",
        "pytest.monkeypatch",
    ),
    "P20": (
        "ducklake.sqlite-catalog",
        "fastapi.cookie-security",
        "fastapi.cors",
        "fastapi.security",
        "fastapi.strict-content-type",
        "owasp.csrf",
        "owasp.http-headers",
        "owasp.session-management",
        "pytest.monkeypatch",
    ),
    "P21": (
        "dagster.compose",
        "dagster.deployment-architecture",
        "dagster.concurrency",
        "dagster.instance",
        "dagster.run-coordinators",
        "dagster.run-executors",
        "dagster.run-launchers",
        "dagster.run-monitoring",
        "dagster.sensors",
        "dagster.workspace",
        "ducklake.maintenance",
        "ducklake.sqlite-catalog",
        "pytest.monkeypatch",
    ),
    "P22": (
        "cloudflare.full-strict",
        "cloudflare.origin-security",
        "dagster.compose",
        "dagster.deployment-architecture",
        "dagster.instance",
        "dagster.run-coordinators",
        "dagster.run-executors",
        "dagster.run-launchers",
        "dagster.run-monitoring",
        "dagster.workspace",
        "docker.compose-health",
        "hetzner.object-credentials",
        "nginx.proxy",
        "owasp.http-headers",
        "python.getpass",
        "python.ipaddress",
        "systemd.service",
        "tailscale.grants",
        "tailscale.ssh",
        "uv.dependency-groups",
        "uv.docker",
        "uv.project-locking",
        "weasyprint.security",
    ),
    "P23": ("openai.tracing",),
    "P24": (
        "fastapi.cookie-security",
        "fastapi.cors",
        "fastapi.security",
        "owasp.csrf",
        "owasp.http-headers",
        "owasp.session-management",
        "vercel.environment-variables",
    ),
    "P25": ("docker.compose-health", "uv.project-locking"),
}

SKIP_DIR_NAMES: frozenset[str] = frozenset(
    {
        ".git",
        ".venv",
        ".ruff_cache",
        ".pytest_cache",
        ".mypy_cache",
        "__pycache__",
        "artifacts",
        "node_modules",
        "dist",
        "build",
        ".eggs",
    }
)


def _is_foundation_fixture(root: Path, path: Path) -> bool:
    try:
        parts = path.relative_to(root).parts
    except ValueError:
        return False
    return "tests" in parts and "foundation" in parts and "fixtures" in parts


def find_package_toml_files(root: Path) -> list[Path]:
    """Return package.toml files under `root`, skipping caches and live fixtures."""
    found: list[Path] = []
    for path in root.rglob("package.toml"):
        if any(part in SKIP_DIR_NAMES for part in path.parts):
            continue
        if _is_foundation_fixture(root, path):
            continue
        found.append(path)
    found.sort()
    return found


def load_registry(path: Path) -> dict[str, object]:
    """Load and return the reference registry document."""
    if not path.is_file():
        raise ValueError(f"missing REFERENCE_REGISTRY.json: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid REFERENCE_REGISTRY.json: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError(f"{path}: registry root must be an object")
    return payload


def _as_string_list(value: object, field: str, source: str) -> list[str]:
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise ValueError(f"{source}: {field} must be a list of strings")
    return list(value)


def official_domain_matches(url: str, official_domain: str) -> bool:
    """Return True when the URL host is the declared official domain."""
    host = (urlparse(url).hostname or "").lower()
    domain = official_domain.lower().lstrip(".")
    return host == domain or host.endswith(f".{domain}")


def validate_registry_entries(payload: dict[str, object], source: Path) -> list[str]:
    """Validate registry document structure and official-domain resolution."""
    violations: list[str] = []
    references = payload.get("references")
    if not isinstance(references, list) or not references:
        return [f"{source}: references must be a non-empty list"]

    seen: dict[str, int] = {}
    for index, raw in enumerate(references):
        label = f"{source} references[{index}]"
        if not isinstance(raw, dict):
            violations.append(f"{label}: entry must be an object")
            continue
        missing = [field for field in REQUIRED_ENTRY_FIELDS if field not in raw]
        if missing:
            violations.append(f"{label}: missing fields: {', '.join(missing)}")
            continue
        ref_id = raw["id"]
        url = raw["url"]
        domain = raw["official_domain"]
        if not isinstance(ref_id, str) or not ref_id:
            violations.append(f"{label}: id must be a non-empty string")
            continue
        if ref_id in seen:
            violations.append(f"{source}: duplicate reference id {ref_id}")
        seen[ref_id] = index
        if not isinstance(url, str) or urlparse(url).scheme not in {"http", "https"}:
            violations.append(f"{label} ({ref_id}): url must be an http(s) URL")
        if not isinstance(domain, str) or not domain:
            violations.append(f"{label} ({ref_id}): official_domain must be a non-empty string")
        elif isinstance(url, str) and not official_domain_matches(url, domain):
            violations.append(
                f"{label} ({ref_id}): url host does not resolve to official_domain {domain}"
            )
        for field in (
            "packages",
            "relevant_sections",
            "required_patterns",
            "forbidden_patterns",
        ):
            try:
                _as_string_list(raw[field], field, f"{label} ({ref_id})")
            except ValueError as exc:
                violations.append(str(exc))
    last_verified = payload.get("last_verified")
    if last_verified is not None and not isinstance(last_verified, str):
        violations.append(f"{source}: last_verified must be a string")
    return violations


def required_reference_ids(package_id: str, data: dict[str, object]) -> tuple[str, ...]:
    """Return required reference IDs from package.toml or the spec defaults."""
    declared = data.get("required_reference_ids", data.get("reference_ids"))
    if isinstance(declared, list) and all(isinstance(item, str) for item in declared):
        return tuple(declared)
    return DEFAULT_PACKAGE_REFERENCES.get(package_id, ())


def load_package_references(root: Path) -> dict[str, tuple[str, ...]]:
    """Load package_id -> required reference IDs from package.toml files."""
    packages: dict[str, tuple[str, ...]] = {}
    for path in find_package_toml_files(root):
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        package_id = data.get("id")
        if not isinstance(package_id, str) or not package_id:
            raise ValueError(f"{path}: id must be a non-empty string")
        packages[package_id] = required_reference_ids(package_id, data)
    if not packages:
        # Fixture trees may contain a single package.toml next to a local registry.
        local = root / "package.toml"
        if local.is_file():
            data = tomllib.loads(local.read_text(encoding="utf-8"))
            package_id = str(data["id"])
            packages[package_id] = required_reference_ids(package_id, data)
    return packages


def check_package_references(
    package_id: str,
    required_ids: Sequence[str],
    registry_ids: set[str],
) -> list[str]:
    """Return violations for missing required reference IDs."""
    missing = [ref_id for ref_id in required_ids if ref_id not in registry_ids]
    if not missing:
        return []
    listed = ", ".join(missing)
    return [f"missing reference: {package_id} required_reference_ids not in registry: {listed}"]


def run_checks(
    root: Path,
    *,
    package_id: str | None = None,
    check_all: bool = False,
) -> list[str]:
    """Validate the registry and required references for one or all packages."""
    registry_path = root / "REFERENCE_REGISTRY.json"
    payload = load_registry(registry_path)
    violations = validate_registry_entries(payload, registry_path)
    references = payload.get("references", [])
    registry_ids = {
        str(entry["id"])
        for entry in references
        if isinstance(entry, dict) and isinstance(entry.get("id"), str)
    }
    packages = load_package_references(root)
    if package_id is not None and not check_all:
        if package_id not in packages and package_id not in DEFAULT_PACKAGE_REFERENCES:
            return [f"unknown package id: {package_id}"]
        required = packages.get(package_id, DEFAULT_PACKAGE_REFERENCES.get(package_id, ()))
        violations.extend(check_package_references(package_id, required, registry_ids))
        return violations

    targets: Iterable[str] = packages or DEFAULT_PACKAGE_REFERENCES
    for target_id in targets:
        required = packages.get(target_id, DEFAULT_PACKAGE_REFERENCES.get(target_id, ()))
        violations.extend(check_package_references(target_id, required, registry_ids))
    return violations


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for the reference checker."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "package_id",
        nargs="?",
        default=None,
        help="Optional package id whose required_reference_ids must resolve.",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Validate required references for every package.",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=None,
        help="Workspace or fixture root containing REFERENCE_REGISTRY.json.",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """Run reference validation and exit non-zero on violations."""
    args = parse_args(argv)
    root = (args.root or Path(__file__).resolve().parents[1]).resolve()
    try:
        violations = run_checks(root, package_id=args.package_id, check_all=args.all)
    except ValueError as exc:
        print(f"reference check error: {exc}", file=sys.stderr)
        return 1
    if violations:
        for violation in violations:
            print(violation, file=sys.stderr)
        print(f"{len(violations)} reference violation(s) found", file=sys.stderr)
        return 1
    print("reference checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
