"""Company procurement join contract, runtime receipts and retained join evidence.

The runtime tests use the clearly labeled synthetic SECOP responses in
``company_procurement_fixture``; the retained-data test binds the contract's
field pins to the real source-foundation field inventory where it is installed.
"""

from __future__ import annotations

import asyncio
import gzip
import json
from decimal import Decimal
from pathlib import Path

import pytest
from ops.runtime.organization_reads import OrganizationReads
from tests.e2e.company_procurement_fixture import (
    SYNTHETIC_NIT,
    ProcurementSource,
    synthetic_candidate,
)

import cpdi_source_socrata as p09
from cpdi_api import OrganizationProcurement
from cpdi_contracts import ContractViolation, DependencyUnavailable
from cpdi_metrics import COMPANY_PROCUREMENT_JOIN_ID, COMPANY_PROCUREMENT_JOIN_VERSION
from cpdi_source_socrata import company_procurement

REGISTRY_SOURCE = company_procurement.PROVIDER_REGISTRY_SOURCE
CONTRACTS_SOURCE = company_procurement.CONTRACTS_SOURCE
ROLES = [
    "registry_metadata_before",
    "contracts_metadata_before",
    "provider_registry",
    "provider_reverse",
    "contract_groups",
    "undated_contract_groups",
    "contract_rows",
    "registry_metadata_after",
    "contracts_metadata_after",
]
REPO_ROOT = Path(__file__).resolve().parents[2]
SOURCE_ROOT = REPO_ROOT / "releases" / "native_stack_r1" / "data" / "source-foundation"


def _read(service: OrganizationReads, year: int = 2025, candidate: dict | None = None) -> dict:
    return asyncio.run(service.procurement(candidate or synthetic_candidate(), year))


def test_layers_share_one_join_contract_identity_and_source_bindings(tmp_path):
    contract = p09.export_company_procurement_join_contract()
    assert contract["id"] == COMPANY_PROCUREMENT_JOIN_ID == p09.COMPANY_PROVIDER_BRIDGE_JOIN_ID
    assert company_procurement.VERSION == COMPANY_PROCUREMENT_JOIN_VERSION
    assert {REGISTRY_SOURCE, CONTRACTS_SOURCE} == set(p09.COMPANY_PROCUREMENT_SCHEMA)
    # The P20 DTO binds every receipt to the exact P09 request URLs.
    served = OrganizationProcurement.model_validate(
        _read(OrganizationReads(tmp_path, fetcher=ProcurementSource()))
    )
    assert {item.url for item in served.responses} == {
        company_procurement.REGISTRY_URL,
        company_procurement.CONTRACTS_URL,
        company_procurement.REGISTRY_METADATA_URL,
        company_procurement.CONTRACTS_METADATA_URL,
    }
    assert contract["left"]["source_identity"] == "accepted_company_directory_candidate"
    assert contract["bridge"] == {
        "source_identity": REGISTRY_SOURCE,
        "key_field": "nit",
        "value_field": "codigo",
        "valid_from_field": "fecha_creacion",
    }


def test_directory_bound_join_serves_exact_receipts_without_identifier_or_codes(tmp_path):
    fetch = ProcurementSource()
    service = OrganizationReads(tmp_path, fetcher=fetch)
    result = OrganizationProcurement.model_validate(_read(service))
    assert len(fetch.calls) == 9 and result.cache_status == "fetched"
    assert result.outcome == "matched_contracts" and result.identity_resolution == "exact"
    assert result.directory_identity.candidate_id == synthetic_candidate()["candidate_id"]
    assert result.directory_identity.binding == "exact_nit_base_of_accepted_directory_candidate"
    assert result.cohort.start_inclusive.isoformat() == "2025-01-01"
    assert result.cohort.end_exclusive.isoformat() == "2026-01-01"
    assert result.counts is not None and result.counts.matched_records == 3
    assert result.counts.unmatched.contract_signed_before_provider_registration == 1
    assert result.counts.unmatched.contract_signature_date_missing == 1
    assert result.cardinality.provider_registry_rows == 3
    assert result.cardinality.provider_rows_without_code == 1
    assert result.cardinality.contract_records_in_cohort == 4
    assert result.registered_value.status == "computed"
    assert Decimal(result.registered_value.amount or "") == Decimal("4000900.5")
    assert result.partition.rows_updated_at == {
        REGISTRY_SOURCE: 1790000000,
        CONTRACTS_SOURCE: 1790000100,
    }
    assert [item.role for item in result.responses] == ROLES
    served = result.model_dump_json()
    for secret in (SYNTHETIC_NIT, "900.111.222", "70001", "70002", "METADATA_CONTACT_SENTINEL"):
        assert secret not in served
    for path in (tmp_path / "objects").rglob("*"):
        if path.is_file():
            stored = path.read_bytes()
            assert SYNTHETIC_NIT.encode() not in stored and b"70001" not in stored
            assert b"METADATA_CONTACT_SENTINEL" not in stored
    assert not list(service.scratch.iterdir())
    restarted = OrganizationReads(tmp_path, fetcher=fetch)
    reused = OrganizationProcurement.model_validate(_read(restarted))
    assert reused.cache_status == "reused" and len(fetch.calls) == 9
    assert reused.model_dump(exclude={"cache_status"}) == result.model_dump(
        exclude={"cache_status"}
    )


def test_source_change_during_the_partition_is_refused_and_not_cached(tmp_path):
    clock = [1_790_000_000.0]
    fetch = ProcurementSource()
    fetch.revisions["jbjy-vk9h"] = [1790000100, 1790000200]
    service = OrganizationReads(tmp_path, fetcher=fetch, now=lambda: clock[0])
    with pytest.raises(DependencyUnavailable) as error:
        _read(service)
    detail = error.value.to_error_detail()
    assert detail.code == "COMPANY_PROCUREMENT_PARTITION_UNVERIFIED"
    assert detail.details == {"issue_codes": ["SOURCE_DATA_REVISION_UNSTABLE_OR_MISSING"]}
    assert not list(service.scratch.iterdir())
    # The refused partition left no reusable receipt: a later read fetches again.
    fetch = ProcurementSource()
    clock[0] += 61
    retried = OrganizationReads(tmp_path, fetcher=fetch, now=lambda: clock[0])
    assert _read(retried)["cache_status"] == "fetched" and len(fetch.calls) == 9


def test_shared_provider_code_stays_unresolved_in_the_served_receipt(tmp_path):
    service = OrganizationReads(tmp_path, fetcher=ProcurementSource(shared_code=True))
    result = OrganizationProcurement.model_validate(_read(service))
    assert result.identity_resolution == "partially_ambiguous"
    assert result.counts is not None
    assert result.counts.unresolved.provider_code_shared_with_another_identifier == 2
    assert result.counts.matched_records == 2
    assert Decimal(result.registered_value.amount or "") == Decimal("4000000.5")
    shared = [item for item in result.contracts if item.provider_account == 2]
    assert {item.classification for item in shared} == {
        "provider_code_shared_with_another_identifier"
    }


def test_no_provider_code_reads_only_the_registry_partition(tmp_path):
    fetch = ProcurementSource(no_codes=True)
    result = OrganizationProcurement.model_validate(
        _read(OrganizationReads(tmp_path, fetcher=fetch))
    )
    assert len(fetch.calls) == 5
    assert result.outcome == "no_provider_code" and result.counts is None
    assert result.registered_value.status == "not_applicable"
    assert result.registered_value.amount is None


@pytest.mark.parametrize(
    ("year", "candidate", "code"),
    [
        (2021, synthetic_candidate(), "COMPANY_PROCUREMENT_YEAR_UNSUPPORTED"),
        (2025, synthetic_candidate(nit_base="900111222-1"), "COMPANY_PROCUREMENT_IDENTITY_INVALID"),
        (
            2025,
            synthetic_candidate(identifier_masked="******999"),
            "COMPANY_PROCUREMENT_IDENTITY_INVALID",
        ),
        (
            2025,
            {"candidate_id": "company-candidate-" + "c" * 64},
            "COMPANY_PROCUREMENT_IDENTITY_INVALID",
        ),
    ],
)
def test_invalid_scope_or_identity_makes_no_source_request(tmp_path, year, candidate, code):
    fetch = ProcurementSource()
    with pytest.raises(ContractViolation) as error:
        _read(OrganizationReads(tmp_path, fetcher=fetch), year, candidate)
    assert error.value.to_error_detail().code == code
    assert not fetch.calls


def test_served_receipt_rejects_incoherent_totals_and_counts(tmp_path):
    payload = _read(OrganizationReads(tmp_path, fetcher=ProcurementSource()))
    tampered_total = json.loads(json.dumps(payload))
    tampered_total["registered_value"]["amount"] = "1"
    tampered_counts = json.loads(json.dumps(payload))
    tampered_counts["counts"]["matched_records"] = 4
    tampered_receipts = json.loads(json.dumps(payload))
    tampered_receipts["responses"][2]["body_sha256"] = "0" * 64
    for tampered in (tampered_total, tampered_counts, tampered_receipts):
        with pytest.raises(ValueError):
            OrganizationProcurement.model_validate(tampered)


def _jsonl(path: Path):
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        for line in stream:
            yield json.loads(line)


@pytest.mark.retained_data("source-foundation")
def test_contract_pins_match_retained_field_inventory_and_no_join_is_auto_usable():
    pins = p09.COMPANY_PROCUREMENT_SCHEMA
    observed: dict[tuple[str, str], str] = {}
    for record in _jsonl(SOURCE_ROOT / "field-ownership.jsonl.gz"):
        identity, field = record.get("source_identity"), record.get("source_field_key")
        if identity in pins and field in pins[identity]:
            assert (identity, field) not in observed, "A pinned field must have one owner"
            observed[(identity, field)] = record["declared_type"]
            assert record["auto_usable"] is False
    expected = {
        (identity, field): kind
        for identity, fields in pins.items()
        for field, kind in fields.items()
    }
    # Every pinned field is a retained source field with the same declared type.
    assert observed == expected
    dispositions = [
        record
        for record in _jsonl(SOURCE_ROOT / "join-validation" / "candidate-dispositions.jsonl.gz")
        if record.get("source_identity") in pins
    ]
    assert dispositions, "The retained join validation covers both SECOP sources"
    for record in dispositions:
        # Generic reference candidates stay review-only; only the explicit
        # contract above can join these sources, never an inferred candidate.
        assert record["auto_usable"] is False
        assert record["automatic_entity_or_relationship_creation"] is False
        assert record["semantic_auto_promoted"] is False
        assert record["join_disposition"] != "approved"
