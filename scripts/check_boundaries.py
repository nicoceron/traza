"""Validate package DAG, import rules, and owned-path exclusivity."""

from __future__ import annotations

import argparse
import ast
import fnmatch
import sys
import tomllib
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

REQUIRED_FIELDS: tuple[str, ...] = (
    "id",
    "name",
    "depends_on",
    "owner_paths",
    "public_modules",
    "allowed_network",
    "declared_state_writes",
    "verify_command",
)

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

# Framework/engine imports are restricted to designated owner packages.
FRAMEWORK_OWNERS: dict[str, frozenset[str]] = {
    "duckdb": frozenset({"P06"}),
    "dagster": frozenset({"P21"}),
    "dagster_webserver": frozenset({"P21"}),
    "fastapi": frozenset({"P20"}),
    "lance": frozenset({"P16"}),
    "lancedb": frozenset(),
    "agents": frozenset({"P19"}),
    "splink": frozenset({"P15"}),
}

CHECK_CHOICES: tuple[str, ...] = ("dag", "imports", "paths")


@dataclass(frozen=True, slots=True)
class PackageRecord:
    """Parsed `package.toml` contract."""

    id: str
    name: str
    depends_on: tuple[str, ...]
    owner_paths: tuple[str, ...]
    public_modules: tuple[str, ...]
    allowed_network: tuple[str, ...]
    declared_state_writes: tuple[str, ...]
    verify_command: str
    path: Path


def _normalize_rel(path: str) -> str:
    """Normalize a repository-relative path for glob matching."""
    return path.replace("\\", "/").lstrip("./").lstrip("/")


def _string_list(value: object, field: str, source: Path) -> tuple[str, ...]:
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise ValueError(f"{source}: {field} must be a list of strings")
    return tuple(value)


def _is_skipped_dir(path: Path) -> bool:
    return path.name in SKIP_DIR_NAMES


def _is_foundation_fixture(root: Path, path: Path) -> bool:
    try:
        parts = path.relative_to(root).parts
    except ValueError:
        return False
    return "tests" in parts and "foundation" in parts and "fixtures" in parts


def iter_files(root: Path) -> Iterator[Path]:
    """Yield files under `root`, skipping cache, venv, and fixture trees."""

    def _walk(directory: Path) -> Iterator[Path]:
        for child in directory.iterdir():
            if child.is_dir():
                if _is_skipped_dir(child) or _is_foundation_fixture(root, child):
                    continue
                yield from _walk(child)
            elif child.is_file() and not _is_foundation_fixture(root, child):
                yield child

    yield from _walk(root)


def find_package_toml_files(root: Path) -> list[Path]:
    """Return every `package.toml` under `root`, excluding negative fixtures."""
    found = [path for path in iter_files(root) if path.name == "package.toml"]
    found.sort()
    return found


def load_package(path: Path) -> PackageRecord:
    """Parse and validate one `package.toml`."""
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    missing = [field for field in REQUIRED_FIELDS if field not in data]
    if missing:
        raise ValueError(f"{path}: missing required fields: {', '.join(missing)}")
    package_id = data["id"]
    name = data["name"]
    verify_command = data["verify_command"]
    if not isinstance(package_id, str) or not package_id:
        raise ValueError(f"{path}: id must be a non-empty string")
    if not isinstance(name, str) or not name:
        raise ValueError(f"{path}: name must be a non-empty string")
    if not isinstance(verify_command, str) or not verify_command:
        raise ValueError(f"{path}: verify_command must be a non-empty string")
    return PackageRecord(
        id=package_id,
        name=name,
        depends_on=_string_list(data["depends_on"], "depends_on", path),
        owner_paths=_string_list(data["owner_paths"], "owner_paths", path),
        public_modules=_string_list(data["public_modules"], "public_modules", path),
        allowed_network=_string_list(data["allowed_network"], "allowed_network", path),
        declared_state_writes=_string_list(
            data["declared_state_writes"], "declared_state_writes", path
        ),
        verify_command=verify_command,
        path=path,
    )


def load_packages(root: Path) -> list[PackageRecord]:
    """Load every package contract under `root`."""
    paths = find_package_toml_files(root)
    if not paths:
        raise ValueError(f"no package.toml files found under {root}")
    packages = [load_package(path) for path in paths]
    by_id: dict[str, Path] = {}
    duplicates: list[str] = []
    for package in packages:
        previous = by_id.get(package.id)
        if previous is not None:
            duplicates.append(f"{package.id} declared in {previous} and {package.path}")
        else:
            by_id[package.id] = package.path
    if duplicates:
        raise ValueError("duplicate package ids: " + "; ".join(duplicates))
    return packages


def matches_owner_path(pattern: str, rel_path: str) -> bool:
    """Return True when `rel_path` is covered by an owner_paths glob."""
    normalized_pattern = _normalize_rel(pattern)
    normalized_path = _normalize_rel(rel_path)
    if normalized_pattern.endswith("/**"):
        prefix = normalized_pattern[:-3]
        return normalized_path == prefix or normalized_path.startswith(f"{prefix}/")
    if any(char in normalized_pattern for char in "*?[]"):
        return fnmatch.fnmatch(normalized_path, normalized_pattern)
    return normalized_path == normalized_pattern


def owners_for_path(packages: Sequence[PackageRecord], rel_path: str) -> list[PackageRecord]:
    """Return packages whose owner_paths cover `rel_path`."""
    return [
        package
        for package in packages
        if any(matches_owner_path(p, rel_path) for p in package.owner_paths)
    ]


def _rel_to_root(root: Path, path: Path) -> str:
    return _normalize_rel(str(path.relative_to(root)))


def check_dag(packages: Sequence[PackageRecord]) -> list[str]:
    """Detect missing dependencies and cycles in the package graph."""
    violations: list[str] = []
    known = {package.id for package in packages}
    graph: dict[str, tuple[str, ...]] = {package.id: package.depends_on for package in packages}

    for package in packages:
        missing = [dep for dep in package.depends_on if dep not in known]
        for dep in missing:
            violations.append(f"missing dependency: {package.id} depends_on {dep} (not found)")

    visiting: set[str] = set()
    visited: set[str] = set()
    stack: list[str] = []

    def visit(node: str) -> None:
        if node in visited or node not in graph:
            return
        if node in visiting:
            cycle_start = stack.index(node)
            cycle = [*stack[cycle_start:], node]
            violations.append("DAG cycle detected: " + " -> ".join(cycle))
            return
        visiting.add(node)
        stack.append(node)
        for dep in graph[node]:
            visit(dep)
        stack.pop()
        visiting.remove(node)
        visited.add(node)

    for package_id in sorted(graph):
        visit(package_id)
    return violations


def _iter_import_statements(tree: ast.AST) -> Iterator[tuple[str, tuple[str, ...]]]:
    """Yield ``(module_path, imported_names)`` for absolute imports.

    ``import pkg.mod`` yields ``("pkg.mod", ())``.
    ``from pkg.mod import Name`` yields ``("pkg.mod", ("Name",))``.
    Relative imports are ignored.
    """
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name, ()
        elif isinstance(node, ast.ImportFrom):
            if node.level and node.level > 0:
                continue
            if node.module is None:
                continue
            imported = tuple(alias.name for alias in node.names if alias.name != "*")
            yield node.module, imported


def _module_to_package(packages: Sequence[PackageRecord]) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for package in packages:
        for module in package.public_modules:
            mapping[module] = package.id
    return mapping


def _resolve_workspace_import(dotted: str, module_map: dict[str, str]) -> tuple[str, str] | None:
    parts = dotted.split(".")
    for index in range(len(parts), 0, -1):
        prefix = ".".join(parts[:index])
        package_id = module_map.get(prefix)
        if package_id is not None:
            return package_id, prefix
    return None


def _is_private_cross_package(
    dotted: str,
    public_module: str,
    imported_names: tuple[str, ...] = (),
) -> bool:
    remainder = dotted[len(public_module) :].lstrip(".")
    parts = [part for part in remainder.split(".") if part]
    parts.extend(imported_names)
    return any(part.startswith("_") for part in parts)


def check_imports(
    root: Path,
    packages: Sequence[PackageRecord],
    *,
    package_id: str | None = None,
) -> list[str]:
    """Detect undeclared, private, and forbidden framework imports."""
    violations: list[str] = []
    by_id = {package.id: package for package in packages}
    module_map = _module_to_package(packages)

    for path in iter_files(root):
        if path.suffix != ".py":
            continue
        rel = _rel_to_root(root, path)
        owners = owners_for_path(packages, rel)
        if len(owners) != 1:
            continue
        owner = owners[0]
        if package_id is not None and owner.id != package_id:
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except SyntaxError as exc:
            violations.append(f"syntax error in {rel}: {exc.msg}")
            continue
        allowed = set(owner.depends_on)
        for dotted, imported_names in _iter_import_statements(tree):
            top = dotted.split(".", 1)[0]
            framework_owners = FRAMEWORK_OWNERS.get(top)
            if framework_owners is not None and owner.id not in framework_owners:
                violations.append(
                    f"forbidden framework import: {owner.id} imports {dotted} in {rel}"
                )
            resolved = _resolve_workspace_import(dotted, module_map)
            if resolved is None:
                continue
            target_id, public_module = resolved
            if target_id == owner.id:
                continue
            target_name = by_id[target_id].name
            if target_id not in allowed:
                violations.append(
                    f"undeclared import: {owner.id} imports {dotted} from {target_id} in {rel}"
                )
            if dotted != public_module:
                violations.append(
                    f"undocumented import: {owner.id} imports {dotted} from {target_name} "
                    f"in {rel} (not in public_modules)"
                )
            if _is_private_cross_package(dotted, public_module, imported_names):
                imported = dotted if not imported_names else f"{dotted}.{imported_names[0]}"
                violations.append(
                    f"private import: {owner.id} imports {imported} from {target_name} in {rel}"
                )
    return violations


def check_paths(
    root: Path,
    packages: Sequence[PackageRecord],
    *,
    package_id: str | None = None,
) -> list[str]:
    """Detect files claimed by more than one package's owner_paths."""
    violations: list[str] = []
    for path in iter_files(root):
        rel = _rel_to_root(root, path)
        owners = owners_for_path(packages, rel)
        if len(owners) < 2:
            continue
        owner_ids = [owner.id for owner in owners]
        if package_id is not None and package_id not in owner_ids:
            continue
        listed = ", ".join(owner_ids)
        violations.append(f"path ownership violation: {rel} claimed by {listed}")
    return violations


def run_checks(
    root: Path,
    checks: Sequence[str],
    *,
    package_id: str | None = None,
) -> list[str]:
    """Run the requested boundary checks and return violation messages."""
    packages = load_packages(root)
    if package_id is not None and all(package.id != package_id for package in packages):
        return [f"unknown package id: {package_id}"]
    violations: list[str] = []
    if "dag" in checks:
        violations.extend(check_dag(packages))
    if "imports" in checks:
        violations.extend(check_imports(root, packages, package_id=package_id))
    if "paths" in checks:
        violations.extend(check_paths(root, packages, package_id=package_id))
    return violations


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for the boundary checker."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        choices=(*CHECK_CHOICES, "all"),
        default="all",
        help="Boundary check to run (default: all).",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=None,
        help="Workspace or fixture root containing package.toml files.",
    )
    parser.add_argument(
        "--package",
        dest="package_id",
        default=None,
        help="Optional package id to scope import and path checks.",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """Run selected boundary checks and exit non-zero on violations."""
    args = parse_args(argv)
    root = (args.root or Path(__file__).resolve().parents[1]).resolve()
    checks: Iterable[str] = CHECK_CHOICES if args.check == "all" else (args.check,)
    try:
        violations = run_checks(root, tuple(checks), package_id=args.package_id)
    except ValueError as exc:
        print(f"boundary check error: {exc}", file=sys.stderr)
        return 1
    if violations:
        for violation in violations:
            print(violation, file=sys.stderr)
        print(f"{len(violations)} boundary violation(s) found", file=sys.stderr)
        return 1
    print("boundary checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
