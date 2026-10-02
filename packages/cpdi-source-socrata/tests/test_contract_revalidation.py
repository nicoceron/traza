"""A same-record projection is not a fresh result of an old discovery query."""

import json
from copy import deepcopy
from pathlib import Path

import pytest

from cpdi_contracts import ContractViolation, canonical_json_hash
from cpdi_contracts.renewal_reviews import ContractIdentity
from cpdi_source_socrata import contract_query, normalize_contract
from cpdi_source_socrata.opportunity_discovery import normalize_observation

FIXTURE = Path(__file__).parents[3] / "fixtures/opportunities/contract-renewal-review.json"


def values():
    return json.loads(FIXTURE.read_text())


def normalize(raw, **changes):
    return normalize_contract(
        ContractIdentity.model_validate(raw["proof"]["identity"]),
        changes.get("rows", [raw["raw_row"]]),
        raw["metadata"],
        changes.get("after", raw["metadata"]),
        raw["proof"]["responses"],
    )


def test_exact_source_query_and_replay_match_shared_fixture():
    raw = values()
    identity = ContractIdentity.model_validate(raw["proof"]["identity"])
    assert [list(pair) for pair in contract_query(identity)] == raw["query"]
    assert normalize(raw).model_dump(mode="json") == raw["proof"]
    query = dict(contract_query(identity))
    assert query["$limit"] == "2"
    assert "fecha_de_firma" not in query["$where"]
    assert "like" not in query["$where"].lower()
    assert set(query) == {"$select", "$where", "$order", "$limit"}


def test_identity_literal_escaping_never_becomes_an_arbitrary_predicate():
    raw = values()
    identity = ContractIdentity.model_validate(
        {**raw["proof"]["identity"], "source_row_id": "x' OR true --", "record_id": "a'b"}
    )
    assert (
        dict(contract_query(identity))["$where"] == "(:id='x'' OR true --' OR id_contrato='a''b')"
    )
    assert not any("buyer" in key or "horizon" in key for key, _ in contract_query(identity))


@pytest.mark.parametrize(
    "fault",
    [
        "none",
        "duplicate",
        "other-row",
        "other-contract",
        "other-buyer",
        "other-name",
        "no-updated",
        "extra",
    ],
)
def test_identity_requires_one_record_with_all_original_bindings(fault):
    raw = values()
    row = deepcopy(raw["raw_row"])
    rows = [row]
    if fault == "none":
        rows = []
    elif fault == "duplicate":
        rows.append(deepcopy(row))
    elif fault == "extra":
        row["unapproved_private_field"] = "MUST-NOT-ACCEPT"
    elif fault == "no-updated":
        row.pop("source_updated_at")
    else:
        field = {
            "other-row": "source_row_id",
            "other-contract": "id_contrato",
            "other-buyer": "nit_entidad",
            "other-name": "nombre_entidad",
        }[fault]
        row[field] = "456" if field == "nit_entidad" else "different"
    with pytest.raises(ContractViolation):
        normalize(raw, rows=rows)


def test_export_revision_and_exact_used_schema_must_agree():
    raw = values()
    after = deepcopy(raw["metadata"])
    after["rowsUpdatedAt"] += 1
    with pytest.raises(ContractViolation) as error:
        normalize(raw, after=after)
    assert error.value.to_error_detail().code == "BUYER_SOURCE_CHANGED"
    after = deepcopy(raw["metadata"])
    after["columns"][0]["dataTypeName"] = "number"
    with pytest.raises(ContractViolation) as error:
        normalize(raw, after=after)
    assert error.value.to_error_detail().code == "BUYER_SCHEMA_CHANGED"


def test_new_description_year_and_malformed_end_are_preserved_without_old_search_filters():
    raw = values()
    row = deepcopy(raw["raw_row"])
    row["descripcion_del_proceso"] = "  changed literal description  "
    row["fecha_de_firma"] = "2026-01-01T00:00:00"
    row["fecha_de_fin_del_contrato"] = "date not established"
    proof = normalize(raw, rows=[row])
    assert proof.row.description == row["descripcion_del_proceso"]
    assert proof.row.end_date == "date not established"
    assert proof.row.reference_date.startswith("2026")
    assert proof.row_sha256 == canonical_json_hash(proof.row)
    # Existing discovery normalization still refuses malformed calendar fields.
    row.pop("source_updated_at")
    with pytest.raises(ContractViolation):
        normalize_observation("contracts", row)
