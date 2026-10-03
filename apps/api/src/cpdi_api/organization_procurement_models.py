"""Closed DTO for the receipt-backed company procurement join; frozen R1 unchanged.

The producer (P22 organization reads + P15 join) is untrusted at this boundary:
every count, total and contract classification is re-checked for coherence so
an inconsistent receipt fails as ``ORGANIZATION_RESPONSE_INVALID`` instead of
reaching a customer. The registered contract value is never revenue or payment.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, field_validator, model_validator

from cpdi_api.organization_models import ClosedModel
from cpdi_contracts import canonical_json_hash

REGISTRY_SOURCE = "www.datos.gov.co:qmzu-gj57"
CONTRACTS_SOURCE = "www.datos.gov.co:jbjy-vk9h"
SOURCE_URLS = {
    "registry_metadata_before": "https://www.datos.gov.co/api/views/qmzu-gj57.json",
    "contracts_metadata_before": "https://www.datos.gov.co/api/views/jbjy-vk9h.json",
    "provider_registry": "https://www.datos.gov.co/resource/qmzu-gj57.json",
    "provider_reverse": "https://www.datos.gov.co/resource/qmzu-gj57.json",
    "contract_groups": "https://www.datos.gov.co/resource/jbjy-vk9h.json",
    "undated_contract_groups": "https://www.datos.gov.co/resource/jbjy-vk9h.json",
    "contract_rows": "https://www.datos.gov.co/resource/jbjy-vk9h.json",
    "registry_metadata_after": "https://www.datos.gov.co/api/views/qmzu-gj57.json",
    "contracts_metadata_after": "https://www.datos.gov.co/api/views/jbjy-vk9h.json",
}
CodeResolution = Literal[
    "exact",
    "provider_code_shared_with_another_identifier",
    "provider_code_reverse_lookup_inconsistent",
    "provider_registration_date_missing",
]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
# A plain decimal literal (the producer strips trailing zeros); never a float.
Amount = Annotated[str, Field(pattern=r"^(?:0|[1-9][0-9]{0,20})(?:\.[0-9]{0,11}[1-9])?$")]


class ProcurementDirectoryIdentity(ClosedModel):
    candidate_id: str = Field(pattern=r"^company-candidate-[a-f0-9]{64}$")
    identifier_scheme: Literal["NIT_CO_BASE"]
    identifier_masked: str = Field(pattern=r"^\*{6}[0-9]{3}$")
    source_ids: list[str] = Field(min_length=1, max_length=5)
    directory_revision_id: Digest
    directory_observed_at: str = Field(min_length=10, max_length=64)
    literal_name_conflict: bool
    binding: Literal["exact_nit_base_of_accepted_directory_candidate"]


class ProcurementCohort(ClosedModel):
    field: Literal["fecha_de_firma"]
    basis: Literal["contract_signature_date"]
    start_inclusive: date
    end_exclusive: date
    temporal_mode: Literal["as_observed_source_snapshot"]

    @model_validator(mode="after")
    def calendar_year(self):
        start = self.start_inclusive
        if (start.month, start.day) != (1, 1) or self.end_exclusive != date(start.year + 1, 1, 1):
            raise ValueError("PROCUREMENT_COHORT_NOT_A_CALENDAR_YEAR")
        return self


class ProcurementAccount(ClosedModel):
    account: int = Field(ge=1, le=10)
    resolution: CodeResolution
    registered_on: date | None
    records_in_cohort: int = Field(ge=0)
    undated_records: int = Field(ge=0)

    @model_validator(mode="after")
    def dated_exact_code(self):
        if (self.resolution == "exact") != (self.registered_on is not None):
            raise ValueError("PROCUREMENT_ACCOUNT_REGISTRATION_INCONSISTENT")
        return self


class ProcurementCardinality(ClosedModel):
    provider_registry_rows: int = Field(ge=0, le=50)
    provider_rows_without_code: int = Field(ge=0)
    provider_rows_unsupported_code: int = Field(ge=0)
    provider_codes: int = Field(ge=0, le=50)
    provider_codes_shared: int | None = Field(ge=0)
    provider_codes_without_contracts_in_cohort: int | None = Field(ge=0)
    contract_records_in_cohort: int | None = Field(ge=0)
    contract_rows_returned: int | None = Field(ge=0, le=1000)
    max_records_per_provider_code: int | None = Field(ge=0)
    matched_buyers: int | None = Field(ge=0)
    rows_complete: bool | None


class ProcurementUnmatched(ClosedModel):
    contract_signed_before_provider_registration: int = Field(ge=0)
    contract_signature_date_missing: int = Field(ge=0)


class ProcurementUnresolved(ClosedModel):
    provider_code_shared_with_another_identifier: int = Field(ge=0)
    provider_code_reverse_lookup_inconsistent: int = Field(ge=0)
    provider_registration_date_missing: int = Field(ge=0)
    temporal_split_requires_complete_rows: int = Field(ge=0)


class ProcurementCounts(ClosedModel):
    matched_records: int = Field(ge=0)
    unmatched: ProcurementUnmatched
    unresolved: ProcurementUnresolved


class RegisteredContractValue(ClosedModel):
    """Sum of the source's registered contract amounts; never revenue or payment."""

    status: Literal["computed", "withheld", "no_matched_contracts", "not_applicable"]
    amount: Amount | None
    currency: Literal["COP"]
    contracts: int | None = Field(ge=0)
    withheld_reasons: list[
        Literal[
            "PARTITION_EXCEEDS_VERIFIABLE_ROWS",
            "AGGREGATE_ROW_COUNT_MISMATCH",
            "MISSING_CONTRACT_ID",
            "DUPLICATE_CONTRACT_ID",
            "INCOMPLETE_REGISTERED_VALUE",
            "AGGREGATE_ROW_VALUE_MISMATCH",
        ]
    ] = Field(max_length=6)

    @model_validator(mode="after")
    def coherent(self):
        if (self.status == "computed") != (self.amount is not None):
            raise ValueError("PROCUREMENT_VALUE_STATUS_INCONSISTENT")
        if (self.status == "withheld") != bool(self.withheld_reasons):
            raise ValueError("PROCUREMENT_VALUE_REASONS_INCONSISTENT")
        if self.status in {"computed", "withheld"} and not self.contracts:
            raise ValueError("PROCUREMENT_VALUE_CONTRACTS_REQUIRED")
        if self.status == "not_applicable" and self.contracts is not None:
            raise ValueError("PROCUREMENT_VALUE_CONTRACTS_INCONSISTENT")
        return self


class ProcurementContract(ClosedModel):
    source_row_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._~-]{0,127}$")
    contract_id: str | None = Field(min_length=1, max_length=500)
    provider_account: int = Field(ge=1, le=10)
    classification: (
        Literal["matched", "contract_signed_before_provider_registration"] | CodeResolution
    )
    signature_date: date
    buyer_identifier: str | None = Field(pattern=r"^[0-9]{1,20}$")
    buyer_name: str | None = Field(min_length=1, max_length=500)
    registered_value: Amount | None
    value_status: Literal["present", "missing", "invalid"]
    source_status: str | None = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def value_presence(self):
        if self.classification == "exact":
            raise ValueError("PROCUREMENT_CONTRACT_CLASSIFICATION_INVALID")
        if (self.value_status == "present") != (self.registered_value is not None):
            raise ValueError("PROCUREMENT_CONTRACT_VALUE_INCONSISTENT")
        return self


class ProcurementResponseReceipt(ClosedModel):
    role: Literal[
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
    url: str
    query_sha256: Digest | None
    # Kept as the producer's literal text: the partition hash binds these bytes.
    retrieved_at: str = Field(min_length=20, max_length=40)
    body_sha256: Digest
    size_bytes: int = Field(ge=1, le=2 * 1024 * 1024)

    @field_validator("retrieved_at")
    @classmethod
    def aware(cls, value: str) -> str:
        if datetime.fromisoformat(value).utcoffset() is None:
            raise ValueError("PROCUREMENT_RETRIEVAL_TIME_NAIVE")
        return value

    @model_validator(mode="after")
    def exact_source(self):
        if self.url != SOURCE_URLS[self.role]:
            raise ValueError("PROCUREMENT_SOURCE_URL_INVALID")
        if (self.query_sha256 is None) != ("metadata" in self.role):
            raise ValueError("PROCUREMENT_QUERY_BINDING_INVALID")
        return self


class ProcurementPartition(ClosedModel):
    accepted: Literal[True]
    temporal_mode: Literal["as_observed_source_snapshot"]
    rows_updated_at: dict[str, int]
    partition_receipt_sha256: Digest
    schema_sha256: dict[str, str]

    @model_validator(mode="after")
    def both_sources(self):
        sources = {REGISTRY_SOURCE, CONTRACTS_SOURCE}
        if set(self.rows_updated_at) != sources or set(self.schema_sha256) != sources:
            raise ValueError("PROCUREMENT_PARTITION_SOURCES_INVALID")
        if any(value <= 0 for value in self.rows_updated_at.values()):
            raise ValueError("PROCUREMENT_PARTITION_REVISION_INVALID")
        return self


class OrganizationProcurement(ClosedModel):
    version: Literal["company-procurement-join/1"]
    join_id: Literal["secop2-company-provider-bridge/1"]
    directory_identity: ProcurementDirectoryIdentity
    cohort: ProcurementCohort
    outcome: Literal[
        "matched_contracts",
        "no_matched_contracts_in_cohort",
        "ambiguous_identity",
        "no_provider_code",
        "provider_code_bound_exceeded",
    ]
    identity_resolution: Literal[
        "exact", "partially_ambiguous", "ambiguous", "not_observed", "unresolved"
    ]
    provider_accounts: list[ProcurementAccount] = Field(max_length=10)
    cardinality: ProcurementCardinality
    counts: ProcurementCounts | None
    registered_value: RegisteredContractValue
    contracts: list[ProcurementContract] = Field(max_length=1000)
    contracts_truncated: bool
    partition: ProcurementPartition
    responses: list[ProcurementResponseReceipt] = Field(min_length=5, max_length=9)
    limitations: list[str] = Field(min_length=1, max_length=12)
    checked_at: AwareDatetime
    retention: Literal["organization_projection_only"]
    name_matching_used: Literal[False]
    auto_merge: Literal[False]
    revenue_inference: Literal[False]
    cache_status: Literal["fetched", "reused"]

    @model_validator(mode="after")
    def coherent_join(self):
        responses = [item.model_dump(mode="json") for item in self.responses]
        if canonical_json_hash(responses) != self.partition.partition_receipt_sha256:
            raise ValueError("PROCUREMENT_PARTITION_RECEIPT_INVALID")
        roles = [item.role for item in self.responses]
        contract_read = "contract_rows" in roles
        expected = (
            list(SOURCE_URLS)
            if contract_read
            else [
                "registry_metadata_before",
                "contracts_metadata_before",
                "provider_registry",
                "registry_metadata_after",
                "contracts_metadata_after",
            ]
        )
        if roles != expected:
            raise ValueError("PROCUREMENT_RESPONSE_SEQUENCE_INVALID")
        cardinality, counts, value = self.cardinality, self.counts, self.registered_value
        if not contract_read:
            if (
                self.outcome not in {"no_provider_code", "provider_code_bound_exceeded"}
                or self.provider_accounts
                or counts is not None
                or self.contracts
                or value.status != "not_applicable"
                or cardinality.contract_records_in_cohort is not None
            ):
                raise ValueError("PROCUREMENT_UNREAD_CONTRACTS_INCONSISTENT")
            if (self.outcome == "no_provider_code") != (cardinality.provider_codes == 0):
                raise ValueError("PROCUREMENT_OUTCOME_INCONSISTENT")
            return self
        accounts = {item.account for item in self.provider_accounts}
        if (
            counts is None
            or len(self.provider_accounts) != cardinality.provider_codes
            or accounts != set(range(1, len(self.provider_accounts) + 1))
            or cardinality.contract_rows_returned != len(self.contracts)
            or cardinality.contract_records_in_cohort
            != sum(item.records_in_cohort for item in self.provider_accounts)
            or any(item.provider_account not in accounts for item in self.contracts)
            or value.status == "not_applicable"
        ):
            raise ValueError("PROCUREMENT_CARDINALITY_INCONSISTENT")
        unresolved = counts.unresolved.model_dump()
        total = (
            counts.matched_records
            + counts.unmatched.contract_signed_before_provider_registration
            + sum(unresolved.values())
        )
        if total != cardinality.contract_records_in_cohort:
            raise ValueError("PROCUREMENT_COUNTS_DO_NOT_PARTITION_COHORT")
        if counts.unmatched.contract_signature_date_missing != sum(
            item.undated_records for item in self.provider_accounts
        ):
            raise ValueError("PROCUREMENT_UNDATED_COUNTS_INCONSISTENT")
        if (self.outcome == "matched_contracts") != (
            counts.matched_records > 0 and self.identity_resolution != "ambiguous"
        ):
            raise ValueError("PROCUREMENT_OUTCOME_INCONSISTENT")
        if (self.outcome == "ambiguous_identity") != (self.identity_resolution == "ambiguous"):
            raise ValueError("PROCUREMENT_OUTCOME_INCONSISTENT")
        if (value.status == "no_matched_contracts") != (counts.matched_records == 0):
            raise ValueError("PROCUREMENT_VALUE_STATUS_INCONSISTENT")
        if value.status == "computed":
            matched = [item for item in self.contracts if item.classification == "matched"]
            if (
                not cardinality.rows_complete
                or not matched
                or value.contracts != len(matched)
                or len(matched) != counts.matched_records
                or any(item.registered_value is None for item in matched)
                or Decimal(value.amount or "0")
                != sum((Decimal(item.registered_value or "0") for item in matched), Decimal(0))
            ):
                raise ValueError("PROCUREMENT_VALUE_TOTAL_INCONSISTENT")
        return self


__all__ = ["OrganizationProcurement"]
