"""Guard the production-only import failure found by the coordinated rollout."""

import ast
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_web_source_declares_its_direct_runtime_dependencies():
    project = tomllib.loads((ROOT / "packages/cpdi-source-web/pyproject.toml").read_text())
    dependencies = project["project"]["dependencies"]
    assert "cpdi-contracts" in dependencies
    assert "defusedxml>=0.7,<1" in dependencies
    assert "pyarrow>=18,<30" in dependencies
    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    package = next(p for p in lock["package"] if p["name"] == "cpdi-source-web")
    assert {p["name"] for p in package["dependencies"]} == {
        "cpdi-contracts",
        "defusedxml",
        "pyarrow",
    }


def test_both_final_images_import_optional_read_services_without_dev_dependencies():
    for name in ("api", "dagster"):
        content = (ROOT / f"Dockerfile.{name}").read_text().split(" AS runtime\n", 1)[1]
        imports = {
            alias.name
            for command in re.findall(r'^RUN python -c "([^"]+)"$', content, re.MULTILINE)
            for statement in ast.parse(command).body
            if isinstance(statement, ast.Import)
            for alias in statement.names
        }
        required = {"ops.runtime.organization_reads", "ops.runtime.ontology_coverage"}
        if name == "api":
            required |= {"ops.runtime.company_directory", "ops.runtime.survey_reads"}
        assert required <= imports
