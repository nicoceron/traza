"""Closed same-contract query and replay; no discovery scope or private inputs."""

from cpdi_contracts import canonical_json_hash
from cpdi_contracts.renewal_reviews import ContractIdentity, ContractRevalidation
from cpdi_source_socrata.opportunity_discovery import (
    invalid,
    normalize_observation,
    schema_for_stage,
    validate_schema_metadata,
)


def contract_query(identity: ContractIdentity) -> list[tuple[str, str]]:
    identity = ContractIdentity.model_validate(identity.model_dump(mode="json"))
    row = identity.source_row_id.replace("'", "''")
    record = identity.record_id.replace("'", "''")
    return [
        (
            "$select",
            ":id AS source_row_id,:updated_at AS source_updated_at,"
            + ",".join(schema_for_stage("contracts")),
        ),
        ("$where", f"(:id='{row}' OR id_contrato='{record}')"),
        ("$order", ":id ASC"),
        ("$limit", "2"),
    ]


def normalize_contract(identity, payload, metadata_before, metadata_after, responses):
    identity = ContractIdentity.model_validate(identity.model_dump(mode="json"))
    before = validate_schema_metadata("contracts", metadata_before)
    after = validate_schema_metadata("contracts", metadata_after)
    if before != after:
        raise invalid("BUYER_SOURCE_CHANGED", "contracts")
    if not isinstance(payload, list) or len(payload) != 1 or not isinstance(payload[0], dict):
        raise invalid("BUYER_CONTRACT_IDENTITY_UNRESOLVED", "contracts")
    raw = dict(payload[0])
    updated_at = raw.pop("source_updated_at", None)
    # Preserve malformed date strings as insufficient evidence, never guess a date.
    row, _withheld_url = normalize_observation("contracts", raw, parse_dates=False)
    try:
        if ContractIdentity.from_row(row) != identity:
            raise ValueError("identity")
        body = {
            "schema_version": "contract-revalidation/1",
            "dataset_id": "jbjy-vk9h",
            "identity": identity.model_dump(mode="json"),
            "row": row.model_dump(mode="json"),
            "row_sha256": canonical_json_hash(row.model_dump(mode="json")),
            "source_updated_at": updated_at,
            "source_revision": before.revision,
            "schema_sha256": before.schema_sha256,
            "query_sha256": canonical_json_hash(contract_query(identity)),
            "responses": responses,
        }
        return ContractRevalidation.model_validate(
            {**body, "proof_id": "cr-" + canonical_json_hash(body)}
        )
    except (ValueError, TypeError):
        raise invalid("BUYER_CONTRACT_IDENTITY_UNRESOLVED", "contracts") from None
