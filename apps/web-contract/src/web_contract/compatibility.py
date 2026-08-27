"""Conservative OpenAPI breaking-change detector for the P20 snapshot."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

HTTP_METHODS = frozenset({"get", "post", "put", "patch", "delete", "options", "head"})


@dataclass(frozen=True, slots=True)
class CompatibilityIssue:
    code: str
    location: str


def _parameter_map(operation: dict[str, Any]) -> dict[tuple[str, str], dict[str, Any]]:
    return {
        (item.get("in", ""), item.get("name", "")): item for item in operation.get("parameters", [])
    }


def _compare_operation(
    path: str,
    method: str,
    pinned: dict[str, Any],
    current: dict[str, Any],
) -> list[CompatibilityIssue]:
    location = f"{method.upper()} {path}"
    issues: list[CompatibilityIssue] = []
    if current.get("operationId") != pinned.get("operationId"):
        issues.append(CompatibilityIssue("OPERATION_ID_CHANGED", location))
    pinned_parameters = _parameter_map(pinned)
    current_parameters = _parameter_map(current)
    for key, parameter in pinned_parameters.items():
        candidate = current_parameters.get(key)
        parameter_location = f"{location} parameter {key[0]}:{key[1]}"
        if candidate is None:
            issues.append(CompatibilityIssue("PARAMETER_REMOVED", parameter_location))
            continue
        if candidate.get("required") != parameter.get("required"):
            issues.append(CompatibilityIssue("PARAMETER_REQUIREDNESS_CHANGED", parameter_location))
        if candidate.get("schema") != parameter.get("schema"):
            issues.append(CompatibilityIssue("PARAMETER_SCHEMA_CHANGED", parameter_location))
    if current.get("requestBody") != pinned.get("requestBody"):
        issues.append(CompatibilityIssue("REQUEST_BODY_CHANGED", location))
    for status, response in pinned.get("responses", {}).items():
        candidate = current.get("responses", {}).get(status)
        if candidate is None:
            issues.append(CompatibilityIssue("RESPONSE_REMOVED", f"{location} response {status}"))
            continue
        if candidate.get("content") != response.get("content"):
            issues.append(
                CompatibilityIssue("RESPONSE_CONTENT_CHANGED", f"{location} response {status}")
            )
    return issues


def compare_openapi(
    pinned: dict[str, Any], current: dict[str, Any]
) -> tuple[CompatibilityIssue, ...]:
    issues: list[CompatibilityIssue] = []
    if pinned.get("openapi", "").split(".", 1)[0] != current.get("openapi", "").split(".", 1)[0]:
        issues.append(CompatibilityIssue("OPENAPI_MAJOR_CHANGED", "openapi"))
    for path, path_item in pinned.get("paths", {}).items():
        current_path = current.get("paths", {}).get(path)
        if current_path is None:
            issues.append(CompatibilityIssue("PATH_REMOVED", path))
            continue
        for method, operation in path_item.items():
            if method not in HTTP_METHODS:
                continue
            current_operation = current_path.get(method)
            if current_operation is None:
                issues.append(CompatibilityIssue("OPERATION_REMOVED", f"{method.upper()} {path}"))
                continue
            issues.extend(_compare_operation(path, method, operation, current_operation))
    pinned_schemas = pinned.get("components", {}).get("schemas", {})
    current_schemas = current.get("components", {}).get("schemas", {})
    for name, schema in pinned_schemas.items():
        candidate = current_schemas.get(name)
        if candidate is None:
            issues.append(CompatibilityIssue("SCHEMA_REMOVED", f"schema {name}"))
            continue
        if candidate.get("type") != schema.get("type"):
            issues.append(CompatibilityIssue("SCHEMA_TYPE_CHANGED", f"schema {name}"))
        pinned_required = set(schema.get("required", []))
        current_required = set(candidate.get("required", []))
        if not pinned_required.issubset(current_required):
            issues.append(CompatibilityIssue("REQUIRED_PROPERTY_REMOVED", f"schema {name}"))
        for prop, definition in schema.get("properties", {}).items():
            current_property = candidate.get("properties", {}).get(prop)
            if current_property is None:
                issues.append(CompatibilityIssue("PROPERTY_REMOVED", f"schema {name}.{prop}"))
            elif current_property != definition:
                issues.append(CompatibilityIssue("PROPERTY_CHANGED", f"schema {name}.{prop}"))
    return tuple(sorted(set(issues), key=lambda item: (item.location, item.code)))
