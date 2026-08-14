"""Ruff and pytest root-policy configuration tests."""

from __future__ import annotations

import subprocess
import tomllib
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PYPROJECT_PATH = REPO_ROOT / "pyproject.toml"

REQUIRED_LIVE_MARKERS = ("live", "requires_hetzner", "requires_openai")
REQUIRED_MARKERS = (*REQUIRED_LIVE_MARKERS, "slow", "end_to_end")
REQUIRED_BANNED_APIS = ("lancedb",)


def _pyproject() -> dict[object, object]:
    return tomllib.loads(PYPROJECT_PATH.read_text(encoding="utf-8"))


def _as_table(value: object, path: str) -> dict[str, object]:
    assert isinstance(value, dict), f"missing table {path}"
    return value


def _ruff() -> dict[str, object]:
    return _as_table(_as_table(_pyproject().get("tool"), "tool").get("ruff"), "tool.ruff")


def _ruff_lint() -> dict[str, object]:
    return _as_table(_ruff().get("lint"), "tool.ruff.lint")


def _pytest_ini() -> dict[str, object]:
    tool = _as_table(_pyproject().get("tool"), "tool")
    pytest_table = _as_table(tool.get("pytest"), "tool.pytest")
    return _as_table(pytest_table.get("ini_options"), "tool.pytest.ini_options")


def test_ruff_line_length_and_target() -> None:
    """Root Ruff policy pins line length and Python 3.12."""
    ruff = _ruff()
    assert ruff["line-length"] == 100
    assert ruff["target-version"] == "py312"


def test_ruff_enables_isort() -> None:
    """Import sorting is enabled through Ruff's isort rules."""
    lint = _ruff_lint()
    selected = set(lint.get("select") or lint.get("extend-select") or [])
    assert "I" in selected
    isort = _as_table(lint.get("isort"), "tool.ruff.lint.isort")
    known_first_party = isort.get("known-first-party")
    assert isinstance(known_first_party, list)
    assert "cpdi_contracts" in known_first_party


def test_ruff_security_sensitive_exclusions() -> None:
    """Security rules apply globally, with test-only assert exclusions."""
    lint = _ruff_lint()
    selected = set(lint.get("select") or lint.get("extend-select") or [])
    assert "S" in selected
    per_file = _as_table(lint.get("per-file-ignores"), "tool.ruff.lint.per-file-ignores")
    test_ignores = set()
    for pattern, codes in per_file.items():
        assert isinstance(pattern, str)
        assert isinstance(codes, list)
        if "test" in pattern:
            test_ignores.update(str(code) for code in codes)
    assert "S101" in test_ignores


def test_ruff_banned_api_rules() -> None:
    """Banned-api rules forbid undeclared/security-sensitive imports."""
    lint = _ruff_lint()
    tidy = _as_table(lint.get("flake8-tidy-imports"), "tool.ruff.lint.flake8-tidy-imports")
    banned = _as_table(tidy.get("banned-api"), "tool.ruff.lint.flake8-tidy-imports.banned-api")
    for api in REQUIRED_BANNED_APIS:
        entry = _as_table(banned.get(api), f"banned-api.{api}")
        assert str(entry.get("msg", "")).strip()


def test_pytest_strict_markers_enabled() -> None:
    """Pytest configuration enables strict marker checking."""
    ini = _pytest_ini()
    assert ini["strict_markers"] is True


def test_pytest_declares_live_isolation_markers() -> None:
    """Live and opt-in markers are declared for isolation."""
    ini = _pytest_ini()
    raw_markers = ini.get("markers")
    assert isinstance(raw_markers, list)
    declared = {str(item).split(":", 1)[0].strip() for item in raw_markers}
    missing = set(REQUIRED_MARKERS) - declared
    assert not missing, f"missing pytest markers: {sorted(missing)}"


def test_pytest_default_addopts_isolate_live_tests() -> None:
    """Default pytest invocation excludes live/network opt-in markers."""
    ini = _pytest_ini()
    addopts = ini.get("addopts", [])
    if isinstance(addopts, str):
        joined = addopts
    else:
        assert isinstance(addopts, list)
        joined = " ".join(str(item) for item in addopts)
    for marker in REQUIRED_LIVE_MARKERS:
        assert f"not {marker}" in joined
    assert "--strict-markers" in joined or ini["strict_markers"] is True


def test_pytest_tmp_path_policy_is_deterministic() -> None:
    """Temporary-directory policy is explicit and not developer-home based."""
    ini = _pytest_ini()
    assert ini.get("tmp_path_retention_policy") in {"failed", "none"}
    addopts = ini.get("addopts", [])
    if isinstance(addopts, str):
        tokens = addopts.split()
    else:
        assert isinstance(addopts, list)
        tokens = [str(item) for item in addopts]
    basetemp = None
    for index, token in enumerate(tokens):
        if token.startswith("--basetemp="):
            basetemp = token.split("=", 1)[1]
        elif token == "--basetemp" and index + 1 < len(tokens):
            basetemp = tokens[index + 1]
    assert basetemp, "expected --basetemp in pytest addopts"
    assert not Path(basetemp).is_absolute()
    assert "home" not in basetemp.lower()


def test_tmp_path_fixture_is_isolated(tmp_path: Path) -> None:
    """pytest tmp_path is per-test and confined to the workspace temp root."""
    sample = tmp_path / "state.txt"
    sample.write_text("isolated", encoding="utf-8")
    assert sample.is_file()
    resolved = tmp_path.resolve()
    workspace_tmp = (REPO_ROOT / "artifacts" / "tmp").resolve()
    assert workspace_tmp in resolved.parents or resolved == workspace_tmp
    assert resolved != Path.home()


@pytest.mark.parametrize(
    ("command",),
    (
        (["uv", "run", "ruff", "format", "--check", "."],),
        (["uv", "run", "ruff", "check", "."],),
    ),
)
def test_ruff_commands_pass(command: list[str]) -> None:
    """Configured Ruff format and lint commands succeed on the workspace."""
    result = subprocess.run(
        command,
        cwd=REPO_ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
