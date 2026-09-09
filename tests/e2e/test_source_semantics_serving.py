from copy import deepcopy

import pytest
from ops.runtime.source_semantics import validate_source_semantics

from cpdi_contracts import ContractViolation
from cpdi_source_socrata import trm_mapping_contract


def scoped():
    return {
        **trm_mapping_contract(),
        "status": "validated_source_scope",
        "product_workflow_enabled": False,
    }


def test_explicit_scoped_contract_does_not_change_product_approval():
    mapping = scoped()
    assert validate_source_semantics({"source_semantic_contracts": [mapping]}) == [mapping]
    assert validate_source_semantics({}) == []


@pytest.mark.parametrize(
    "key,value",
    [
        ("whole_resource_usable", True),
        ("current_source_verified", True),
        ("product_workflow_enabled", True),
        ("source_identity", ""),
        ("status", "executable_projection"),
        ("fields", []),
        ("warnings", None),
    ],
)
def test_forged_approval_or_missing_scope_rejected(key, value):
    mapping = scoped()
    mapping[key] = value
    with pytest.raises(ContractViolation, match="Source semantic rules"):
        validate_source_semantics({"source_semantic_contracts": [mapping]})


def test_duplicate_contract_and_field_rejected():
    mapping = scoped()
    with pytest.raises(ContractViolation):
        validate_source_semantics({"source_semantic_contracts": [mapping, deepcopy(mapping)]})
    mapping["fields"].append(deepcopy(mapping["fields"][0]))
    with pytest.raises(ContractViolation):
        validate_source_semantics({"source_semantic_contracts": [mapping]})
