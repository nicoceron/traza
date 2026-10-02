"""Keep the finite audit inventory explicit as the protected API grows."""

import ast
import json
from pathlib import Path


def test_every_current_protected_operation_has_one_explicit_audit_classification():
    directory = Path(__file__).parent
    inventory = json.loads((directory / "tenant_isolation_registry.json").read_text())
    schema = json.loads((directory.parent / "openapi-current.json").read_text())
    protected = {
        definition["operationId"]
        for methods in schema["paths"].values()
        for method, definition in methods.items()
        if method in {"get", "post", "put", "patch", "delete"}
        and any(
            "BearerAuth" in security or "CustomerSession" in security
            for security in definition.get("security", [])
        )
    }
    coverage = inventory["coverage"]
    recorded = [operation for group in coverage.values() for operation in group]
    assert len(recorded) == len(set(recorded)), "An operation must have exactly one audit scope."
    assert set(recorded) == protected, "Classify added/removed routes; do not imply they passed."
    assert inventory["protected_operations"] == len(protected)

    # A source reference alone is not acceptance: setup-only commands are separate,
    # and the actual API scenarios assert owning success plus foreign refusal.
    references = {
        node.value
        for source in directory.glob("test_tenant_isolation_*.py")
        if source.name != Path(__file__).name
        for node in ast.walk(ast.parse(source.read_text()))
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    }
    exercised = protected - set(coverage["not_exercised_in_this_slice"])
    assert exercised <= references, "Audit references no longer match their scenario sources."
