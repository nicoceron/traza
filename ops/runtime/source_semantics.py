"""Serve independently scoped source rules without promoting product readiness."""

from cpdi_contracts import ContractViolation


def validate_source_semantics(mappings):
    rules = mappings.get("source_semantic_contracts", [])
    try:
        if not isinstance(rules, list) or len(rules) > 200:
            raise ValueError("source semantic contract bounds")
        seen = set()
        for rule in rules:
            if not isinstance(rule, dict):
                raise ValueError("source semantic object required")
            for key in ("mapping_id", "source_identity", "grain"):
                if not isinstance(rule.get(key), str) or not rule[key].strip():
                    raise ValueError("exact identity and grain required")
            if rule["mapping_id"] in seen:
                raise ValueError("duplicate source semantic contract")
            seen.add(rule["mapping_id"])
            if rule.get("status") not in {
                "validated_source_scope",
                "blocked",
                "review_only",
                "rejected",
            }:
                raise ValueError("source semantic status required")
            if any(
                rule.get(key) is not False
                for key in (
                    "whole_resource_usable",
                    "current_source_verified",
                    "product_workflow_enabled",
                )
            ):
                raise ValueError("source rules cannot promote product or whole-source approval")
            if not isinstance(rule.get("fields"), list) or not rule["fields"]:
                raise ValueError("source fields required")
            fields = set()
            for field in rule["fields"]:
                if not isinstance(field, dict) or any(
                    not isinstance(field.get(key), str) or not field[key].strip()
                    for key in ("source", "target", "rule")
                ):
                    raise ValueError("literal field mapping required")
                if field["source"] in fields:
                    raise ValueError("duplicate literal field")
                fields.add(field["source"])
                if field.get("unit") is not None and not isinstance(field["unit"], str):
                    raise ValueError("unit must be explicit text or unresolved")
            if not isinstance(rule.get("warnings"), list) or not all(
                isinstance(w, str) and w.strip() for w in rule["warnings"]
            ):
                raise ValueError("explicit warnings required")
        return rules
    except (TypeError, ValueError, KeyError):
        raise ContractViolation(
            "Source semantic rules failed verification.", code="SOURCE_SEMANTICS_INVALID"
        ) from None
