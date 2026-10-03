"""Bounded Company 360 organization-to-counterparty projection.

This module is deliberately a pure P15 adapter.  It receives public, quality
gated Silver rows and source-revision receipts from the orchestration boundary;
it does not perform HTTP, open a lake, or write a database.  Procurement edges
require two independent exact observations: ``qmzu-gj57`` maps a normalized NIT
to a SECOP provider code, then ``jbjy-vk9h`` names that provider code on a
contract.  A contracting-entity NIT is never treated as the supplier NIT.

Names are retained as public source facts, but are never used to create an
entity or relationship edge.  Probabilistic candidates and pattern signals are
always review-only and carry opaque subject references in their safe rows.
"""

from __future__ import annotations

import hashlib
import hmac
import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any, Literal

from cpdi_contracts import ContractViolation, canonical_json_hash

from .entities import normalize_entity_name
from .entity_projection import (
    EntityAssertion,
    EntityGraphProjection,
    RelationshipAssertion,
    RelationshipSourceEvidence,
    SourceEntityFact,
    project_entity_graph,
)
from .entity_resolution import (
    ENTITY_RESOLUTION_DEFAULT_MAX_COMPARISONS,
    EntityMatchCandidateBatch,
    EntityResolutionObservation,
    resolve_entity_match_candidates,
)

COMPANY_COUNTERPARTY_MODEL_ID = "cpdi.company_counterparty"
COMPANY_COUNTERPARTY_MODEL_VERSION = "1.2.0"
COMPANY_PROFILE_DATASET_ID = "6cat-2gcs"
SECOP_PROVIDER_REGISTRY_DATASET_ID = "qmzu-gj57"
SECOP_CONTRACT_DATASET_ID = "jbjy-vk9h"
SECOP_PROVIDER_BRIDGE_DATASET_ID = SECOP_PROVIDER_REGISTRY_DATASET_ID
SECOP_PROVIDER_BRIDGE_VERSION = "1.1.0"
SECOP_PROVIDER_BRIDGE_SOURCE_SCHEME = "NIT_CO"
SECOP_PROVIDER_BRIDGE_TARGET_SCHEME = "SECOP_PROVIDER_CODE"
SOURCE_PROCUREMENT_RELATIONSHIP = "SOURCE_PROCUREMENT_COUNTERPARTY"
REVIEW_REQUIRED = "review_required"
# The P09 join contract this adapter executes (cpdi_source_socrata semantics).
COMPANY_PROCUREMENT_JOIN_ID = "secop2-company-provider-bridge/1"
COMPANY_PROCUREMENT_JOIN_VERSION = "company-procurement-join/1"
UNMATCHED_BEFORE_REGISTRATION = "contract_signed_before_provider_registration"
UNMATCHED_UNDATED = "contract_signature_date_missing"
UNRESOLVED_SHARED_CODE = "provider_code_shared_with_another_identifier"
UNRESOLVED_REVERSE_INCONSISTENT = "provider_code_reverse_lookup_inconsistent"
UNRESOLVED_REGISTRATION_DATE = "provider_registration_date_missing"
UNRESOLVED_TEMPORAL_SPLIT = "temporal_split_requires_complete_rows"
_UNRESOLVED_CODE_REASONS = (
    UNRESOLVED_SHARED_CODE,
    UNRESOLVED_REVERSE_INCONSISTENT,
    UNRESOLVED_REGISTRATION_DATE,
)

_RELEASABLE_QUALITY = frozenset({"pass", "warning"})
_NIT_PATTERN = re.compile(r"^[0-9]+(?:[.-][0-9]+)*$")
_ISO_DATE_PATTERN = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
_ISO_DATETIME_PATTERN = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:"
    r"[0-9]{2}(?:[.,][0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-9]{2})?$"
)
_PROVIDER_CODE_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$")
_FORBIDDEN_FIELD_TOKENS = frozenset(
    {
        "account",
        "address",
        "bank",
        "birth",
        "cedula",
        "contact",
        "correo",
        "document",
        "email",
        "fax",
        "phone",
        "personal",
        "representante",
        "supervisor",
        "telefono",
    }
)


class CompanyCounterpartyError(ContractViolation):
    """Safe, fail-closed error for this bounded organization-only lane."""


@dataclass(frozen=True, slots=True)
class ExactNITProviderBridge:
    """One exact public organization-to-provider observation.

    Literal values are transient inputs to the graph projection.  ``to_safe_row``
    is the representation suitable for a persisted receipt or downstream log.
    """

    company_nit: str
    provider_code: str
    provider_name: str
    source_dataset_id: str
    source_asset_id: str
    source_revision_id: str
    source_row_id: str
    evidence_id: str
    event_date: date

    def to_safe_row(self, *, identifier_key: bytes) -> dict[str, object]:
        return {
            "company_ref": _opaque_ref("NIT_CO", self.company_nit, identifier_key),
            "provider_ref": _opaque_ref(
                SECOP_PROVIDER_BRIDGE_TARGET_SCHEME, self.provider_code, identifier_key
            ),
            "provider_name": self.provider_name,
            "source_dataset_id": self.source_dataset_id,
            "source_asset_id": self.source_asset_id,
            "source_revision_id": self.source_revision_id,
            "source_row_id": self.source_row_id,
            "evidence_id": self.evidence_id,
            "event_date": self.event_date.isoformat(),
            "bridge_version": SECOP_PROVIDER_BRIDGE_VERSION,
        }


@dataclass(frozen=True, slots=True)
class CompanyCounterpartyPatternSignal:
    """Non-adverse, review-required signal derived from public evidence."""

    signal_id: str
    signal_type: str
    rule_id: str
    rule_version: str
    subject_ref: str
    reason_code: str
    summary: str
    evidence_ids: tuple[str, ...]
    source_revision_ids: tuple[str, ...]
    input_hash: str
    review_status: Literal["review_required"] = REVIEW_REQUIRED

    def to_row(self) -> dict[str, object]:
        return {
            "signal_id": self.signal_id,
            "signal_type": self.signal_type,
            "rule_id": self.rule_id,
            "rule_version": self.rule_version,
            "subject_ref": self.subject_ref,
            "reason_code": self.reason_code,
            "summary": self.summary,
            "evidence_ids": list(self.evidence_ids),
            "source_revision_ids": list(self.source_revision_ids),
            "input_hash": self.input_hash,
            "review_status": self.review_status,
        }


@dataclass(frozen=True, slots=True)
class ProcurementJoinSummary:
    """Counts-only receipt of the exact bridge join; no identifier or row value.

    Every procurement row read for a bridged code is either an evidence-backed
    edge or counted under a closed reason, so absent edges are never silent.
    """

    provider_registry_rows: int
    provider_rows_without_code: int
    provider_codes: int
    provider_codes_without_contracts: int
    contract_rows: int
    matched_contract_rows: int
    unmatched_contract_rows: tuple[tuple[str, int], ...]
    max_contract_rows_per_code: int
    matched_buyers: int
    period_start: date | None
    period_end_inclusive: date | None
    period_verified: bool
    join_id: str = COMPANY_PROCUREMENT_JOIN_ID
    provider_code_collisions: Literal["fail_closed"] = "fail_closed"
    contract_identifier_check: Literal["not_selected_by_lane"] = "not_selected_by_lane"

    def to_dict(self) -> dict[str, object]:
        return {
            "join_id": self.join_id,
            "provider_registry_rows": self.provider_registry_rows,
            "provider_rows_without_code": self.provider_rows_without_code,
            "provider_codes": self.provider_codes,
            "provider_codes_without_contracts": self.provider_codes_without_contracts,
            "provider_code_collisions": self.provider_code_collisions,
            "contract_rows": self.contract_rows,
            "matched_contract_rows": self.matched_contract_rows,
            "unmatched_contract_rows": dict(self.unmatched_contract_rows),
            "max_contract_rows_per_code": self.max_contract_rows_per_code,
            "matched_buyers": self.matched_buyers,
            "contract_identifier_check": self.contract_identifier_check,
            "period_start": self.period_start.isoformat() if self.period_start else None,
            "period_end_inclusive": (
                self.period_end_inclusive.isoformat() if self.period_end_inclusive else None
            ),
            "period_verified": self.period_verified,
        }


@dataclass(frozen=True, slots=True)
class CompanyCounterpartyGraphReceipt:
    """Stable receipt for the source-to-graph decision boundary."""

    receipt_id: str
    model_id: str
    model_version: str
    subject_ref: str
    source_revision_ids: tuple[str, ...]
    evidence_ids: tuple[str, ...]
    company_row_count: int
    provider_registry_row_count: int
    procurement_row_count: int
    bridge_count: int
    relationship_count: int
    candidate_count: int
    candidate_result_hash: str
    projection_hash: str
    signal_ids: tuple[str, ...]
    procurement_join: ProcurementJoinSummary
    name_only_auto_merge: Literal[False] = False
    candidate_auto_usable: Literal[False] = False
    receipt_hash: str = ""

    def __post_init__(self) -> None:
        if self.receipt_hash:
            return
        payload = self.to_dict()
        payload.pop("receipt_hash")
        object.__setattr__(self, "receipt_hash", canonical_json_hash(payload))

    def to_dict(self) -> dict[str, object]:
        return {
            "receipt_id": self.receipt_id,
            "model_id": self.model_id,
            "model_version": self.model_version,
            "subject_ref": self.subject_ref,
            "source_revision_ids": list(self.source_revision_ids),
            "evidence_ids": list(self.evidence_ids),
            "company_row_count": self.company_row_count,
            "provider_registry_row_count": self.provider_registry_row_count,
            "procurement_row_count": self.procurement_row_count,
            "bridge_count": self.bridge_count,
            "relationship_count": self.relationship_count,
            "candidate_count": self.candidate_count,
            "candidate_result_hash": self.candidate_result_hash,
            "projection_hash": self.projection_hash,
            "signal_ids": list(self.signal_ids),
            "procurement_join": self.procurement_join.to_dict(),
            "name_only_auto_merge": self.name_only_auto_merge,
            "candidate_auto_usable": self.candidate_auto_usable,
            "receipt_hash": self.receipt_hash,
        }


@dataclass(frozen=True, slots=True)
class CompanyCounterpartyGraph:
    """Graph, review candidates, signals, and safe deterministic receipt."""

    projection: EntityGraphProjection
    candidates: EntityMatchCandidateBatch
    bridges: tuple[ExactNITProviderBridge, ...]
    pattern_signals: tuple[CompanyCounterpartyPatternSignal, ...]
    receipt: CompanyCounterpartyGraphReceipt

    def safe_bridge_rows(self, *, identifier_key: bytes) -> tuple[dict[str, object], ...]:
        return tuple(item.to_safe_row(identifier_key=identifier_key) for item in self.bridges)

    def safe_signal_rows(self) -> tuple[dict[str, object], ...]:
        return tuple(item.to_row() for item in self.pattern_signals)


def _fail(code: str, message: str, *, field: str | None = None) -> None:
    raise CompanyCounterpartyError(message, code=code, field=field)


def normalize_company_nit(value: object) -> str:
    """Normalize punctuation while rejecting ambiguous leading-zero forms.

    The remote Socrata exact filter removes punctuation but preserves leading
    zeroes.  Rejecting those forms here keeps local matching fail-closed rather
    than making a locally normalized NIT broader than the remote lookup.
    """

    text = str(value).strip()
    if not text or not _NIT_PATTERN.fullmatch(text):
        _fail("COMPANY_COUNTERPARTY_IDENTIFIER_INVALID", "Company NIT is invalid.")
    digits = "".join(character for character in text if character.isdigit())
    if digits.startswith("0"):
        _fail(
            "COMPANY_COUNTERPARTY_LEADING_ZERO_AMBIGUOUS",
            "Company NIT leading-zero forms are rejected for exact matching.",
        )
    if not 5 <= len(digits) <= 15:
        _fail("COMPANY_COUNTERPARTY_IDENTIFIER_INVALID", "Company NIT is invalid.")
    return digits


def _text(row: Mapping[str, Any], field: str, *, required: bool = True) -> str | None:
    value = row.get(field)
    if value is None:
        if required:
            _fail(
                "COMPANY_COUNTERPARTY_FIELD_REQUIRED",
                "Required source field is missing.",
                field=field,
            )
        return None
    result = str(value).strip()
    if not result and required:
        _fail("COMPANY_COUNTERPARTY_FIELD_REQUIRED", "Required source field is empty.", field=field)
    return result or None


def _public_row(row: Mapping[str, Any]) -> None:
    for field in row:
        normalized = re.sub(r"[^a-z0-9]+", "_", str(field).casefold()).strip("_")
        if set(normalized.split("_")) & _FORBIDDEN_FIELD_TOKENS:
            _fail(
                "COMPANY_COUNTERPARTY_PERSONAL_FIELD",
                "Organization-only source rows cannot contain personal or contact fields.",
                field=str(field),
            )
    access_class = row.get("access_class")
    if access_class is not None and str(access_class).upper() != "PUBLIC":
        _fail("COMPANY_COUNTERPARTY_ACCESS_FORBIDDEN", "Only public source rows are permitted.")


def _quality(row: Mapping[str, Any]) -> str:
    value = row.get("quality_state", row.get("quality_status"))
    if not isinstance(value, str) or value.strip().casefold() not in _RELEASABLE_QUALITY:
        _fail(
            "COMPANY_COUNTERPARTY_QUALITY_NOT_RELEASABLE",
            "Company-counterparty graph requires quality-gated source rows.",
        )
    return value.strip().casefold()


def _identifier(row: Mapping[str, Any], field: str, *, pattern: re.Pattern[str]) -> str:
    value = _text(row, field)
    if value is None or not pattern.fullmatch(value):
        _fail(
            "COMPANY_COUNTERPARTY_IDENTIFIER_INVALID", "Source identifier is invalid.", field=field
        )
    return value


def _nit_identifier(row: Mapping[str, Any], field: str) -> str:
    value = _text(row, field)
    return normalize_company_nit(value)


def _revision(row: Mapping[str, Any]) -> str:
    return _text(row, "source_revision_id") or ""


def _source_identity(row: Mapping[str, Any]) -> tuple[str, str, str, str]:
    return (
        _text(row, "source_asset_id") or "",
        _revision(row),
        _text(row, "source_row_id") or "",
        _text(row, "evidence_id") or "",
    )


def _event_date(value: Any) -> date:
    if isinstance(value, datetime):
        return value.astimezone(UTC).date() if value.tzinfo else value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        text = value.strip()
        try:
            if _ISO_DATE_PATTERN.fullmatch(text):
                return date.fromisoformat(text)
            if not _ISO_DATETIME_PATTERN.fullmatch(text):
                raise ValueError
            datetime_text = f"{text[:-1]}+00:00" if text.endswith("Z") else text
            parsed = datetime.fromisoformat(datetime_text)
            return parsed.astimezone(UTC).date() if parsed.tzinfo else parsed.date()
        except ValueError:
            pass
    _fail(
        "COMPANY_COUNTERPARTY_DATE_INVALID",
        "Procurement event date is invalid.",
        field="event_date",
    )
    raise AssertionError("unreachable")


def _observed_at(row: Mapping[str, Any], observed_by_revision: Mapping[str, datetime]) -> datetime:
    revision_id = _revision(row)
    observed_at = observed_by_revision.get(revision_id)
    if observed_at is None or observed_at.tzinfo is None:
        _fail(
            "COMPANY_COUNTERPARTY_REVISION_TIME_REQUIRED",
            "Every source revision needs a timezone-aware observation time.",
        )
    return observed_at.astimezone(UTC)


def _opaque_ref(scheme: str, value: str, identifier_key: bytes) -> str:
    if len(identifier_key) < 16:
        _fail("COMPANY_COUNTERPARTY_IDENTIFIER_KEY_WEAK", "Identifier key is too short.")
    material = f"company-counterparty:{scheme.casefold()}\x00{value.casefold()}".encode()
    return hmac.new(identifier_key, material, hashlib.sha256).hexdigest()


def _source_fact(fact_type: str, value: Any, *, year: int | None = None) -> SourceEntityFact:
    return SourceEntityFact(
        fact_type=fact_type,
        value=value,
        valid_from=date(year, 1, 1) if year is not None else None,
        valid_to=date(year, 12, 31) if year is not None else None,
        assertion_type="SOURCE",
    )


def _profile_assertion(
    row: Mapping[str, Any], observed_by_revision: Mapping[str, datetime]
) -> EntityAssertion:
    _public_row(row)
    if _text(row, "source_dataset_id") != COMPANY_PROFILE_DATASET_ID:
        _fail(
            "COMPANY_COUNTERPARTY_PROFILE_DATASET_INVALID",
            "Company profile dataset is not allowlisted.",
        )
    _quality(row)
    asset_id, revision_id, _row_id, evidence_id = _source_identity(row)
    company_nit = _nit_identifier(row, "company_id")
    name = _text(row, "company_name") or ""
    year = row.get("financial_year")
    year_value = int(year) if isinstance(year, int) and not isinstance(year, bool) else None
    facts: list[SourceEntityFact] = []
    for fact_type, field in (
        ("ciiu", "ciiu"),
        ("macrosector", "macrosector"),
        ("domicile_department", "department"),
        ("domicile_city", "city"),
        ("financial_year", "financial_year"),
        ("operating_revenue", "operating_revenue"),
        ("profit_loss", "profit_loss"),
        ("total_assets", "total_assets"),
        ("total_liabilities", "total_liabilities"),
        ("total_equity", "total_equity"),
    ):
        value = row.get(field)
        if value is not None:
            facts.append(_source_fact(fact_type, value, year=year_value))
    return EntityAssertion(
        source_system_id="socrata-supersociedades-company-profile",
        source_asset_id=asset_id,
        source_revision_id=revision_id,
        evidence_id=evidence_id,
        evidence_label="Supersociedades public company profile source row",
        entity_type="legal_entity",
        identifier_scheme=SECOP_PROVIDER_BRIDGE_SOURCE_SCHEME,
        identifier_value=company_nit,
        preferred_name=name,
        observed_at=_observed_at(row, observed_by_revision),
        status="under_review",
        facts=tuple(facts),
        review_status="source_asserted",
        identifier_verified=True,
        access_class="PUBLIC",
    )


def build_exact_nit_provider_bridge(
    provider_registry_rows: Sequence[Mapping[str, Any]],
    *,
    company_nit: str,
    allowed_dataset_ids: Sequence[str] = (SECOP_PROVIDER_REGISTRY_DATASET_ID,),
) -> tuple[ExactNITProviderBridge, ...]:
    """Return only exact normalized-NIT to provider-code registry observations."""

    requested_nit = normalize_company_nit(company_nit)
    allowed = frozenset(allowed_dataset_ids)
    if allowed != {SECOP_PROVIDER_REGISTRY_DATASET_ID}:
        _fail(
            "COMPANY_COUNTERPARTY_BRIDGE_POLICY_INVALID",
            "The NIT/provider-code bridge must use only the registered SECOP provider dataset.",
        )
    _assert_no_provider_code_collisions(provider_registry_rows)

    bridges: list[ExactNITProviderBridge] = []
    seen: set[tuple[str, str, str, str]] = set()
    for row in provider_registry_rows:
        _public_row(row)
        dataset_id = _text(row, "source_dataset_id")
        if dataset_id not in allowed:
            _fail(
                "COMPANY_COUNTERPARTY_BRIDGE_DATASET_NOT_ALLOWLISTED",
                "Procurement row is outside the exact provider-code bridge allowlist.",
            )
        if _quality(row) not in _RELEASABLE_QUALITY:
            continue
        organization_nit = _nit_identifier(row, "organization_id")
        if organization_nit != requested_nit:
            continue
        provider_code = row.get("counterparty_id")
        provider_name = row.get("counterparty_name", row.get("organization_name"))
        if provider_code is None and provider_name is None:
            continue
        if provider_code is None or provider_name is None:
            _fail(
                "COMPANY_COUNTERPARTY_COUNTERPARTY_ID_REQUIRED",
                "A provider registry bridge requires both provider code and provider name.",
            )
        provider_code_text = str(provider_code).strip()
        if not _PROVIDER_CODE_PATTERN.fullmatch(provider_code_text):
            _fail(
                "COMPANY_COUNTERPARTY_PROVIDER_CODE_INVALID",
                "SECOP provider code is invalid.",
                field="counterparty_id",
            )
        provider_name_text = str(provider_name).strip()
        if not provider_name_text:
            _fail(
                "COMPANY_COUNTERPARTY_COUNTERPARTY_NAME_REQUIRED",
                "SECOP provider name is required when a provider code is present.",
                field="counterparty_name",
            )
        asset_id, revision_id, source_row_id, evidence_id = _source_identity(row)
        event_date = _event_date(row.get("event_date"))
        identity = (revision_id, source_row_id, organization_nit, provider_code_text)
        if identity in seen:
            continue
        seen.add(identity)
        bridges.append(
            ExactNITProviderBridge(
                company_nit=requested_nit,
                provider_code=provider_code_text,
                provider_name=provider_name_text,
                source_dataset_id=dataset_id or "",
                source_asset_id=asset_id,
                source_revision_id=revision_id,
                source_row_id=source_row_id,
                evidence_id=evidence_id,
                event_date=event_date,
            )
        )
    return tuple(
        sorted(
            bridges,
            key=lambda item: (
                item.source_revision_id,
                item.source_row_id,
                item.provider_code,
            ),
        )
    )


def _assert_no_provider_code_collisions(
    provider_registry_rows: Sequence[Mapping[str, Any]],
) -> None:
    """Reject provider codes observed for more than one exact normalized NIT."""

    provider_nits: dict[str, set[str]] = defaultdict(set)
    for row in provider_registry_rows:
        if _text(row, "source_dataset_id") != SECOP_PROVIDER_REGISTRY_DATASET_ID:
            continue
        _public_row(row)
        if _quality(row) not in _RELEASABLE_QUALITY:
            continue
        provider = row.get("counterparty_id")
        organization = row.get("organization_id")
        if provider is None or organization is None:
            continue
        provider_code = str(provider).strip()
        if not _PROVIDER_CODE_PATTERN.fullmatch(provider_code):
            continue
        provider_nits[provider_code.casefold()].add(_nit_identifier(row, "organization_id"))
    if any(len(nits) > 1 for nits in provider_nits.values()):
        _fail(
            "COMPANY_COUNTERPARTY_PROVIDER_CODE_COLLISION",
            "Provider-code mapping is ambiguous across exact company identifiers.",
        )


def _bridges_valid_at_contract_date(
    bridges: Sequence[ExactNITProviderBridge],
    *,
    provider_code: str,
    contract_date: date,
) -> tuple[ExactNITProviderBridge, ...]:
    """Select all latest, unambiguous bridge observations valid at the event date."""

    candidates = tuple(
        item
        for item in bridges
        if item.provider_code == provider_code and item.event_date <= contract_date
    )
    if not candidates:
        return ()
    latest_date = max(item.event_date for item in candidates)
    latest = tuple(item for item in candidates if item.event_date == latest_date)
    if len({item.company_nit for item in latest}) != 1:
        _fail(
            "COMPANY_COUNTERPARTY_PROVIDER_CODE_COLLISION",
            "Provider-code mapping is ambiguous at the contract event date.",
        )
    return tuple(
        sorted(
            latest,
            key=lambda item: (
                item.source_dataset_id,
                item.source_revision_id,
                item.source_row_id,
                item.evidence_id,
            ),
        )
    )


def _provider_registry_assertion(
    bridge: ExactNITProviderBridge,
    row: Mapping[str, Any],
    observed_by_revision: Mapping[str, datetime],
) -> EntityAssertion:
    if _text(row, "source_dataset_id") != SECOP_PROVIDER_REGISTRY_DATASET_ID:
        _fail(
            "COMPANY_COUNTERPARTY_BRIDGE_DATASET_NOT_ALLOWLISTED",
            "Provider registry assertion is outside the allowlist.",
        )
    observed_at = _observed_at(row, observed_by_revision)
    return EntityAssertion(
        source_system_id="socrata-secop-provider-registry",
        source_asset_id=bridge.source_asset_id,
        source_revision_id=bridge.source_revision_id,
        evidence_id=bridge.evidence_id,
        evidence_label="SECOP public provider registry source row",
        entity_type="legal_entity",
        identifier_scheme=SECOP_PROVIDER_BRIDGE_SOURCE_SCHEME,
        identifier_value=bridge.company_nit,
        preferred_name=bridge.provider_name,
        observed_at=observed_at,
        status="under_review",
        # The exact provider code is used only transiently to build the bridge.
        # Persisted/API-safe graph rows expose its keyed opaque reference via
        # ``ExactNITProviderBridge.to_safe_row`` instead of the literal value.
        facts=(_source_fact("source_role", "procurement_provider_registry"),),
        review_status="source_asserted",
        identifier_verified=True,
        access_class="PUBLIC",
    )


def _procurement_assertions(
    bridge: ExactNITProviderBridge,
    row: Mapping[str, Any],
    observed_by_revision: Mapping[str, datetime],
    *,
    bridge_evidence: Sequence[ExactNITProviderBridge] = (),
) -> tuple[EntityAssertion, RelationshipAssertion]:
    if _text(row, "source_dataset_id") != SECOP_CONTRACT_DATASET_ID:
        _fail(
            "COMPANY_COUNTERPARTY_CONTRACT_DATASET_NOT_ALLOWLISTED",
            "Procurement relationship is outside the contract dataset allowlist.",
        )
    if _identifier(row, "counterparty_id", pattern=_PROVIDER_CODE_PATTERN) != bridge.provider_code:
        _fail(
            "COMPANY_COUNTERPARTY_PROVIDER_CODE_MISMATCH",
            "Contract provider code does not match the exact registry bridge.",
        )
    buyer_nit = _nit_identifier(row, "organization_id")
    buyer_name = _text(row, "organization_name") or ""
    asset_id, revision_id, source_row_id, evidence_id = _source_identity(row)
    if not source_row_id:
        _fail(
            "COMPANY_COUNTERPARTY_SOURCE_ROW_REQUIRED",
            "Every procurement relationship needs a stable contract source row.",
        )
    observed_at = _observed_at(row, observed_by_revision)
    contract_date = _event_date(row.get("event_date"))
    buyer = EntityAssertion(
        source_system_id="socrata-secop-contracts",
        source_asset_id=asset_id,
        source_revision_id=revision_id,
        evidence_id=evidence_id,
        evidence_label="SECOP public contracting entity source row",
        entity_type="public_body",
        identifier_scheme=SECOP_PROVIDER_BRIDGE_SOURCE_SCHEME,
        identifier_value=buyer_nit,
        preferred_name=buyer_name,
        observed_at=observed_at,
        status="under_review",
        facts=(_source_fact("source_role", "contracting_entity"),),
        review_status="source_asserted",
        identifier_verified=True,
        access_class="PUBLIC",
    )
    selected_bridge_evidence = tuple(bridge_evidence) or (bridge,)
    if bridge not in selected_bridge_evidence:
        selected_bridge_evidence = (*selected_bridge_evidence, bridge)
    if any(
        item.company_nit != bridge.company_nit or item.provider_code != bridge.provider_code
        for item in selected_bridge_evidence
    ):
        _fail(
            "COMPANY_COUNTERPARTY_PROVIDER_CODE_MISMATCH",
            "Relationship bridge evidence does not resolve to one exact provider mapping.",
        )
    relationship = RelationshipAssertion(
        source_scheme=SECOP_PROVIDER_BRIDGE_SOURCE_SCHEME,
        source_value=buyer_nit,
        target_scheme=SECOP_PROVIDER_BRIDGE_SOURCE_SCHEME,
        target_value=bridge.company_nit,
        relationship_type=SOURCE_PROCUREMENT_RELATIONSHIP,
        source_asset_id=asset_id,
        source_revision_id=revision_id,
        evidence_id=evidence_id,
        evidence_label="SECOP contract links an exact provider code to a contracting entity",
        valid_from=contract_date,
        confidence=None,
        review_status="source_asserted",
        access_class="PUBLIC",
        supporting_evidence=tuple(
            [
                RelationshipSourceEvidence(
                    source_dataset_id=item.source_dataset_id,
                    source_asset_id=item.source_asset_id,
                    source_revision_id=item.source_revision_id,
                    source_row_id=item.source_row_id,
                    evidence_id=item.evidence_id,
                    evidence_label="SECOP exact NIT/provider-code bridge source row",
                    access_class="PUBLIC",
                )
                for item in selected_bridge_evidence
            ]
            + [
                RelationshipSourceEvidence(
                    source_dataset_id=SECOP_CONTRACT_DATASET_ID,
                    source_asset_id=asset_id,
                    source_revision_id=revision_id,
                    source_row_id=source_row_id,
                    evidence_id=evidence_id,
                    evidence_label="SECOP exact provider-code contract source row",
                    access_class="PUBLIC",
                )
            ]
        ),
        relationship_key=f"{SECOP_CONTRACT_DATASET_ID}:{source_row_id}",
    )
    return buyer, relationship


def _observation(
    assertion: EntityAssertion,
    source_record_id: str,
    *,
    quality_status: Literal["pass", "warning"] = "pass",
) -> EntityResolutionObservation:
    facts = {item.fact_type: item.value for item in assertion.facts}
    return EntityResolutionObservation(
        source_system_id=assertion.source_system_id,
        source_asset_id=assertion.source_asset_id,
        source_revision_id=assertion.source_revision_id,
        source_record_id=source_record_id,
        evidence_id=assertion.evidence_id,
        legal_name=assertion.preferred_name,
        identifier_scheme=assertion.identifier_scheme,
        identifier_value=assertion.identifier_value,
        department=(str(facts["domicile_department"]) if "domicile_department" in facts else None),
        city=(str(facts["domicile_city"]) if "domicile_city" in facts else None),
        ciiu=(str(facts["ciiu"]) if "ciiu" in facts else None),
        quality_status=quality_status,
        access_class="PUBLIC",
    )


def _signal(
    *,
    signal_type: str,
    rule_id: str,
    subject_scheme: str,
    subject_value: str,
    reason_code: str,
    summary: str,
    evidence_ids: Sequence[str],
    source_revision_ids: Sequence[str],
    identifier_key: bytes,
    input_material: object,
) -> CompanyCounterpartyPatternSignal:
    evidence = tuple(sorted(set(evidence_ids)))
    revisions = tuple(sorted(set(source_revision_ids)))
    input_hash = canonical_json_hash(input_material)
    signal_hash = canonical_json_hash(
        {
            "model_id": COMPANY_COUNTERPARTY_MODEL_ID,
            "signal_type": signal_type,
            "rule_id": rule_id,
            "subject_ref": _opaque_ref(subject_scheme, subject_value, identifier_key),
            "evidence_ids": list(evidence),
            "source_revision_ids": list(revisions),
            "input_hash": input_hash,
        }
    )
    return CompanyCounterpartyPatternSignal(
        signal_id=f"pattern-{signal_hash[:32]}",
        signal_type=signal_type,
        rule_id=rule_id,
        rule_version=COMPANY_COUNTERPARTY_MODEL_VERSION,
        subject_ref=_opaque_ref(subject_scheme, subject_value, identifier_key),
        reason_code=reason_code,
        summary=summary,
        evidence_ids=evidence,
        source_revision_ids=revisions,
        input_hash=input_hash,
    )


def _pattern_signals(
    company_nit: str,
    company_rows: Sequence[Mapping[str, Any]],
    provider_registry_rows: Sequence[Mapping[str, Any]],
    procurement_rows: Sequence[Mapping[str, Any]],
    bridges: Sequence[ExactNITProviderBridge],
    source_receipts: Sequence[Mapping[str, Any]],
    *,
    identifier_key: bytes,
) -> tuple[CompanyCounterpartyPatternSignal, ...]:
    all_rows = (*company_rows, *provider_registry_rows, *procurement_rows)
    evidence_ids = [str(row.get("evidence_id")) for row in all_rows if row.get("evidence_id")]
    evidence_ids.extend(
        str(receipt.get(key))
        for receipt in source_receipts
        for key in ("evidence_id", "revision_evidence_id")
        if receipt.get(key)
    )
    revisions = [
        str(row.get("source_revision_id")) for row in all_rows if row.get("source_revision_id")
    ]
    signals: list[CompanyCounterpartyPatternSignal] = []
    bounded_receipts = [
        receipt
        for receipt in source_receipts
        if str(receipt.get("coverage_state", "")).casefold() != "complete"
        or receipt.get("full_coverage_claimed") is False
    ]
    if bounded_receipts or any(
        row.get("coverage_state") not in (None, "complete") for row in company_rows
    ):
        signals.append(
            _signal(
                signal_type="bounded_source_coverage",
                rule_id="company_counterparty.source_coverage",
                subject_scheme=SECOP_PROVIDER_BRIDGE_SOURCE_SCHEME,
                subject_value=company_nit,
                reason_code="coverage_is_bounded",
                summary=(
                    "The public source observations are bounded and do not claim "
                    "full historical coverage."
                ),
                evidence_ids=evidence_ids,
                source_revision_ids=revisions,
                identifier_key=identifier_key,
                input_material={
                    "company_rows": len(company_rows),
                    "provider_registry_rows": len(provider_registry_rows),
                    "procurement_rows": len(procurement_rows),
                    "receipts": [
                        {
                            "dataset_id": receipt.get("dataset_id"),
                            "coverage_state": receipt.get("coverage_state"),
                            "row_count": receipt.get("row_count"),
                        }
                        for receipt in bounded_receipts
                    ],
                },
            )
        )

    names_by_nit: dict[str, set[str]] = defaultdict(set)
    for row in company_rows:
        nit = _nit_identifier(row, "company_id")
        name = _text(row, "company_name")
        if name:
            names_by_nit[nit].add(normalize_entity_name(name))
    for row in provider_registry_rows:
        nit = _nit_identifier(row, "organization_id")
        name = _text(row, "organization_name", required=False)
        if name:
            names_by_nit[nit].add(normalize_entity_name(name))
    if len(names_by_nit.get(company_nit, set())) > 1:
        signals.append(
            _signal(
                signal_type="identifier_name_variation",
                rule_id="company_counterparty.exact_identifier_name_variation",
                subject_scheme=SECOP_PROVIDER_BRIDGE_SOURCE_SCHEME,
                subject_value=company_nit,
                reason_code="multiple_public_names_for_exact_identifier",
                summary=(
                    "Multiple public source names were observed for one exact identifier; "
                    "review is required."
                ),
                evidence_ids=evidence_ids,
                source_revision_ids=revisions,
                identifier_key=identifier_key,
                input_material={"normalized_name_count": len(names_by_nit[company_nit])},
            )
        )

    if not company_rows:
        signals.append(
            _signal(
                signal_type="company_profile_not_observed",
                rule_id="company_counterparty.company_profile_presence",
                subject_scheme=SECOP_PROVIDER_BRIDGE_SOURCE_SCHEME,
                subject_value=company_nit,
                reason_code="supersociedades_profile_not_observed",
                summary=(
                    "No Supersociedades profile row was observed in the bounded request; "
                    "this is not a legal-status conclusion."
                ),
                evidence_ids=evidence_ids,
                source_revision_ids=revisions,
                identifier_key=identifier_key,
                input_material={"company_rows": 0},
            )
        )
    if not bridges:
        signals.append(
            _signal(
                signal_type="provider_registry_not_observed",
                rule_id="company_counterparty.provider_registry_presence",
                subject_scheme=SECOP_PROVIDER_BRIDGE_SOURCE_SCHEME,
                subject_value=company_nit,
                reason_code="secop_provider_code_not_observed",
                summary=(
                    "No exact SECOP provider-code bridge was observed in the bounded request; "
                    "name-only matching was not attempted."
                ),
                evidence_ids=evidence_ids,
                source_revision_ids=revisions,
                identifier_key=identifier_key,
                input_material={"provider_registry_rows": len(provider_registry_rows)},
            )
        )
    elif not procurement_rows:
        signals.append(
            _signal(
                signal_type="procurement_contracts_not_observed",
                rule_id="company_counterparty.procurement_presence",
                subject_scheme=SECOP_PROVIDER_BRIDGE_SOURCE_SCHEME,
                subject_value=company_nit,
                reason_code="bounded_contract_query_returned_no_rows",
                summary=(
                    "No contracts were observed for the exact provider code and requested "
                    "period; bounded absence is not proof of no relationship."
                ),
                evidence_ids=evidence_ids,
                source_revision_ids=revisions,
                identifier_key=identifier_key,
                input_material={"bridge_count": len(bridges), "procurement_rows": 0},
            )
        )

    provider_nits: dict[str, set[str]] = defaultdict(set)
    for row in provider_registry_rows:
        provider = row.get("counterparty_id")
        organization = row.get("organization_id")
        if provider is not None and organization is not None:
            provider_nits[str(provider).strip()].add(normalize_company_nit(organization))
    for provider_code, nits in sorted(provider_nits.items()):
        if len(nits) <= 1:
            continue
        provider_bridges = [item for item in bridges if item.provider_code == provider_code]
        provider_evidence = [item.evidence_id for item in provider_bridges]
        provider_revisions = [item.source_revision_id for item in provider_bridges]
        signals.append(
            _signal(
                signal_type="provider_code_identifier_collision",
                rule_id="company_counterparty.provider_code_reuse",
                subject_scheme=SECOP_PROVIDER_BRIDGE_TARGET_SCHEME,
                subject_value=provider_code,
                reason_code="provider_code_observed_for_multiple_exact_nits",
                summary=(
                    "A provider code was observed against multiple exact NITs; review is required."
                ),
                evidence_ids=provider_evidence or evidence_ids,
                source_revision_ids=provider_revisions or revisions,
                identifier_key=identifier_key,
                input_material={"organization_count": len(nits)},
            )
        )
    return tuple(sorted(signals, key=lambda item: item.signal_id))


def build_company_counterparty_graph(
    company_rows: Sequence[Mapping[str, Any]],
    provider_registry_rows: Sequence[Mapping[str, Any]],
    procurement_rows: Sequence[Mapping[str, Any]],
    *,
    company_nit: str,
    observed_by_revision: Mapping[str, datetime],
    identifier_key: bytes,
    source_receipts: Sequence[Mapping[str, Any]] = (),
    allowed_dataset_ids: Sequence[str] = (SECOP_PROVIDER_REGISTRY_DATASET_ID,),
    max_comparisons: int = ENTITY_RESOLUTION_DEFAULT_MAX_COMPARISONS,
    procurement_period: tuple[date, date] | None = None,
) -> CompanyCounterpartyGraph:
    """Build one public organization graph from quality-gated Silver rows.

    Names never create edges. The requested NIT is normalized conservatively,
    mapped to a provider code only by the provider registry, and then linked to
    contracts only when their exact provider code matches that bridge. When the
    caller supplies its inclusive request period, every contract date must lie
    inside it; the receipt then records the verified temporal partition.
    """

    if len(identifier_key) < 16:
        _fail("COMPANY_COUNTERPARTY_IDENTIFIER_KEY_WEAK", "Identifier key is too short.")
    if procurement_period is not None and (
        len(procurement_period) != 2
        or not all(
            isinstance(item, date) and not isinstance(item, datetime) for item in procurement_period
        )
        or procurement_period[0] > procurement_period[1]
    ):
        _fail("COMPANY_COUNTERPARTY_PERIOD_INVALID", "Procurement request period is invalid.")
    requested_nit = normalize_company_nit(company_nit)
    if frozenset(allowed_dataset_ids) != {SECOP_PROVIDER_REGISTRY_DATASET_ID}:
        _fail(
            "COMPANY_COUNTERPARTY_BRIDGE_POLICY_INVALID",
            "The NIT/provider-code bridge must use only the registered SECOP provider dataset.",
        )
    _assert_no_provider_code_collisions(provider_registry_rows)

    selected_company_rows = tuple(
        row
        for row in company_rows
        if _text(row, "source_dataset_id") == COMPANY_PROFILE_DATASET_ID
        and _nit_identifier(row, "company_id") == requested_nit
        and _quality(row) in _RELEASABLE_QUALITY
    )
    selected_provider_rows = tuple(
        row
        for row in provider_registry_rows
        if _text(row, "source_dataset_id") == SECOP_PROVIDER_REGISTRY_DATASET_ID
        and _nit_identifier(row, "organization_id") == requested_nit
        and _quality(row) in _RELEASABLE_QUALITY
    )
    bridges = build_exact_nit_provider_bridge(
        selected_provider_rows,
        company_nit=requested_nit,
        allowed_dataset_ids=allowed_dataset_ids,
    )
    provider_codes = {item.provider_code for item in bridges}
    selected_procurement_rows = tuple(
        row
        for row in procurement_rows
        if _text(row, "source_dataset_id") == SECOP_CONTRACT_DATASET_ID
        and _text(row, "counterparty_id", required=False) in provider_codes
        and _quality(row) in _RELEASABLE_QUALITY
    )
    if not selected_company_rows and not bridges:
        _fail(
            "COMPANY_COUNTERPARTY_NOT_OBSERVED",
            "The requested NIT was not observed in either bounded company source.",
        )

    assertions: list[EntityAssertion] = [
        _profile_assertion(row, observed_by_revision) for row in selected_company_rows
    ]
    relationships: list[RelationshipAssertion] = []
    observations: list[EntityResolutionObservation] = []
    for index, (row, assertion) in enumerate(zip(selected_company_rows, assertions, strict=True)):
        observations.append(
            _observation(
                assertion,
                f"profile:{index}:{assertion.source_revision_id}",
                quality_status=_quality(row),
            )
        )

    provider_by_identity = {
        (
            _revision(row),
            _text(row, "source_row_id") or "",
            _identifier(row, "counterparty_id", pattern=_PROVIDER_CODE_PATTERN),
        ): row
        for row in selected_provider_rows
        if row.get("counterparty_id") is not None and row.get("counterparty_name") is not None
    }
    for index, bridge in enumerate(bridges):
        row = provider_by_identity.get(
            (bridge.source_revision_id, bridge.source_row_id, bridge.provider_code)
        )
        if row is None:
            _fail(
                "COMPANY_COUNTERPARTY_BRIDGE_ROW_MISSING",
                "Exact provider registry row was not retained for graph projection.",
            )
        provider_assertion = _provider_registry_assertion(bridge, row, observed_by_revision)
        assertions.append(provider_assertion)
        observations.append(
            _observation(
                provider_assertion,
                f"provider-registry:{index}:{bridge.source_revision_id}",
                quality_status=_quality(row),
            )
        )

    rows_per_code: dict[str, int] = defaultdict(int)
    unmatched: dict[str, int] = defaultdict(int)
    matched_buyers: set[str] = set()
    for index, row in enumerate(selected_procurement_rows):
        provider_code = _identifier(row, "counterparty_id", pattern=_PROVIDER_CODE_PATTERN)
        contract_date = _event_date(row.get("event_date"))
        if procurement_period is not None and not (
            procurement_period[0] <= contract_date <= procurement_period[1]
        ):
            _fail(
                "COMPANY_COUNTERPARTY_PROCUREMENT_PERIOD_MISMATCH",
                "A procurement row lies outside the requested period.",
                field="event_date",
            )
        rows_per_code[provider_code] += 1
        valid_bridges = _bridges_valid_at_contract_date(
            bridges,
            provider_code=provider_code,
            contract_date=contract_date,
        )
        if not valid_bridges:
            # Counted, never silently dropped: no edge exists before registration.
            unmatched[UNMATCHED_BEFORE_REGISTRATION] += 1
            continue
        matched_buyers.add(_nit_identifier(row, "organization_id"))
        buyer, relationship = _procurement_assertions(
            valid_bridges[0],
            row,
            observed_by_revision,
            bridge_evidence=valid_bridges,
        )
        assertions.append(buyer)
        relationships.append(relationship)
        observations.append(
            _observation(
                buyer,
                f"procurement:{index}:buyer",
                quality_status=_quality(row),
            )
        )

    projection = project_entity_graph(assertions, relationships, identifier_key=identifier_key)
    candidates = resolve_entity_match_candidates(
        observations,
        token_key=identifier_key,
        max_comparisons=max_comparisons,
    )
    signals = _pattern_signals(
        requested_nit,
        selected_company_rows,
        selected_provider_rows,
        selected_procurement_rows,
        bridges,
        source_receipts,
        identifier_key=identifier_key,
    )
    source_revision_ids = tuple(
        sorted(
            {
                str(row["source_revision_id"])
                for row in (
                    *selected_company_rows,
                    *selected_provider_rows,
                    *selected_procurement_rows,
                )
                if row.get("source_revision_id")
            }
        )
    )
    evidence_ids = tuple(
        sorted(
            {
                str(row["evidence_id"])
                for row in (
                    *selected_company_rows,
                    *selected_provider_rows,
                    *selected_procurement_rows,
                )
                if row.get("evidence_id")
            }
        )
    )
    subject_ref = _opaque_ref(SECOP_PROVIDER_BRIDGE_SOURCE_SCHEME, requested_nit, identifier_key)
    receipt_id = f"company-counterparty-graph-{
        canonical_json_hash(
            {
                'subject_ref': subject_ref,
                'source_revision_ids': source_revision_ids,
                'evidence_ids': evidence_ids,
                'projection_hash': projection.projection_hash,
                'candidate_result_hash': candidates.result_hash,
                'signal_ids': [item.signal_id for item in signals],
            }
        )[:32]
    }"
    receipt = CompanyCounterpartyGraphReceipt(
        receipt_id=receipt_id,
        model_id=COMPANY_COUNTERPARTY_MODEL_ID,
        model_version=COMPANY_COUNTERPARTY_MODEL_VERSION,
        subject_ref=subject_ref,
        source_revision_ids=source_revision_ids,
        evidence_ids=evidence_ids,
        company_row_count=len(selected_company_rows),
        provider_registry_row_count=len(selected_provider_rows),
        procurement_row_count=len(selected_procurement_rows),
        bridge_count=len(bridges),
        relationship_count=len(projection.relationships),
        candidate_count=len(candidates.candidates),
        candidate_result_hash=candidates.result_hash,
        projection_hash=projection.projection_hash,
        signal_ids=tuple(item.signal_id for item in signals),
        procurement_join=ProcurementJoinSummary(
            provider_registry_rows=len(selected_provider_rows),
            provider_rows_without_code=sum(
                row.get("counterparty_id") is None for row in selected_provider_rows
            ),
            provider_codes=len(provider_codes),
            provider_codes_without_contracts=len(provider_codes - set(rows_per_code)),
            contract_rows=len(selected_procurement_rows),
            matched_contract_rows=len(relationships),
            unmatched_contract_rows=tuple(sorted(unmatched.items())),
            max_contract_rows_per_code=max(rows_per_code.values(), default=0),
            matched_buyers=len(matched_buyers),
            period_start=procurement_period[0] if procurement_period else None,
            period_end_inclusive=procurement_period[1] if procurement_period else None,
            period_verified=procurement_period is not None,
        ),
    )
    return CompanyCounterpartyGraph(
        projection=projection,
        candidates=candidates,
        bridges=bridges,
        pattern_signals=signals,
        receipt=receipt,
    )


def _join_count(value: object) -> int:
    if type(value) is not int or value < 0:
        _fail("COMPANY_PROCUREMENT_JOIN_INPUT_INVALID", "Join count is invalid.")
    return value


def _join_amount(value: object) -> Decimal | None:
    if value is None:
        return None
    if not isinstance(value, Decimal) or not value.is_finite() or value < 0:
        _fail("COMPANY_PROCUREMENT_JOIN_INPUT_INVALID", "Join amount is invalid.")
    return value


def _amount_text(value: Decimal) -> str:
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def build_company_procurement_join(
    *,
    provider_rows: Sequence[Mapping[str, Any]],
    reverse_rows: Sequence[Mapping[str, Any]],
    contract_groups: Sequence[Mapping[str, Any]],
    undated_groups: Sequence[Mapping[str, Any]],
    contract_rows: Sequence[Mapping[str, Any]],
    contract_rows_truncated: bool,
    cohort_start: date,
    cohort_end: date,
    max_provider_codes: int,
) -> dict[str, Any]:
    """Join one accepted directory NIT to SECOP II contracts with exact receipts.

    Inputs are P09-validated projections of one revision-stable partition: the
    registry rows of exactly this NIT, every registry row carrying a selected
    code (reduced to a same-identifier flag), source-native grouped counts and
    sums for the signature cohort, undated counts, and the cohort's rows. A
    contract is matched only when its code belongs to this NIT alone and it was
    signed on or after that code's earliest registration. Every other record is
    counted under a closed reason. The registered-value total is computed only
    from a complete, cross-checked row set; it is never revenue or payment.
    """

    if (
        not isinstance(cohort_start, date)
        or not isinstance(cohort_end, date)
        or not cohort_start < cohort_end
        or type(contract_rows_truncated) is not bool
        or type(max_provider_codes) is not int
        or max_provider_codes < 1
    ):
        _fail("COMPANY_PROCUREMENT_JOIN_INPUT_INVALID", "Join partition bounds are invalid.")
    registrations: dict[str, list[date | None]] = defaultdict(list)
    rows_without_code = rows_unsupported_code = 0
    for row in provider_rows:
        code_status = row.get("code_status")
        registered = row.get("registered_on")
        if registered is not None and (
            not isinstance(registered, date) or isinstance(registered, datetime)
        ):
            _fail("COMPANY_PROCUREMENT_JOIN_INPUT_INVALID", "Registration date is invalid.")
        if code_status == "supported":
            code = row.get("provider_code")
            if not isinstance(code, str) or not _PROVIDER_CODE_PATTERN.fullmatch(code):
                _fail("COMPANY_PROCUREMENT_JOIN_INPUT_INVALID", "Provider code is invalid.")
            registrations[code].append(registered)
        elif code_status == "missing":
            rows_without_code += 1
        elif code_status == "unsupported":
            rows_unsupported_code += 1
        else:
            _fail("COMPANY_PROCUREMENT_JOIN_INPUT_INVALID", "Registry row status is invalid.")
    codes = sorted(registrations)
    account = {code: index + 1 for index, code in enumerate(codes)}
    registry = {
        "provider_registry_rows": len(provider_rows),
        "provider_rows_without_code": rows_without_code,
        "provider_rows_unsupported_code": rows_unsupported_code,
        "provider_codes": len(codes),
    }
    base: dict[str, Any] = {
        "join_id": COMPANY_PROCUREMENT_JOIN_ID,
        "version": COMPANY_PROCUREMENT_JOIN_VERSION,
        "cohort": {
            "field": "fecha_de_firma",
            "basis": "contract_signature_date",
            "start_inclusive": cohort_start.isoformat(),
            "end_exclusive": cohort_end.isoformat(),
            "temporal_mode": "as_observed_source_snapshot",
        },
        "name_matching_used": False,
        "auto_merge": False,
        "revenue_inference": False,
    }
    if not codes or len(codes) > max_provider_codes:
        return {
            **base,
            "outcome": "no_provider_code" if not codes else "provider_code_bound_exceeded",
            "identity_resolution": "not_observed" if not codes else "unresolved",
            "provider_accounts": [],
            # No contract source was read: every contract dimension is unknown.
            "cardinality": {
                **registry,
                "provider_codes_shared": None,
                "provider_codes_without_contracts_in_cohort": None,
                "contract_records_in_cohort": None,
                "contract_rows_returned": None,
                "max_records_per_provider_code": None,
                "matched_buyers": None,
                "rows_complete": None,
            },
            "counts": None,
            "registered_value": {
                "status": "not_applicable",
                "amount": None,
                "currency": "COP",
                "contracts": None,
                "withheld_reasons": [],
            },
            "contracts": [],
            "contracts_truncated": False,
        }

    ownership: dict[str, set[bool]] = defaultdict(set)
    for row in reverse_rows:
        code, same = row.get("provider_code"), row.get("same_identifier")
        if code not in account or type(same) is not bool:
            _fail("COMPANY_PROCUREMENT_JOIN_INPUT_INVALID", "Reverse registry row is invalid.")
        ownership[code].add(same)
    status: dict[str, str] = {}
    valid_from: dict[str, date] = {}
    for code in codes:
        dates = registrations[code]
        if False in ownership[code]:
            status[code] = UNRESOLVED_SHARED_CODE
        elif True not in ownership[code]:
            # The forward row must reappear in the reverse read of the same snapshot.
            status[code] = UNRESOLVED_REVERSE_INCONSISTENT
        elif any(item is None for item in dates):
            status[code] = UNRESOLVED_REGISTRATION_DATE
        else:
            status[code] = "exact"
            valid_from[code] = min(item for item in dates if item is not None)

    def groups(items: Sequence[Mapping[str, Any]], *, full: bool) -> dict[str, Mapping[str, Any]]:
        result: dict[str, Mapping[str, Any]] = {}
        for item in items:
            code = item.get("provider_code")
            if code not in account or code in result:
                _fail("COMPANY_PROCUREMENT_JOIN_INPUT_INVALID", "Grouped count is invalid.")
            if _join_count(item.get("records")) < 1:
                _fail("COMPANY_PROCUREMENT_JOIN_INPUT_INVALID", "Grouped count is invalid.")
            if full:
                for key in ("contract_ids", "distinct_contract_ids", "value_count"):
                    _join_count(item.get(key))
                _join_amount(item.get("value_sum"))
            result[code] = item
        return result

    cohort_groups = groups(contract_groups, full=True)
    undated = groups(undated_groups, full=False)
    rows_by_code: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for row in contract_rows:
        code = row.get("provider_code")
        signed = row.get("signature_date")
        if (
            code not in account
            or not isinstance(signed, date)
            or isinstance(signed, datetime)
            or not cohort_start <= signed < cohort_end
            or row.get("value_status") not in {"present", "missing", "invalid"}
            or (row.get("value_status") == "present") != (row.get("registered_value") is not None)
        ):
            _fail("COMPANY_PROCUREMENT_JOIN_INPUT_INVALID", "Contract row is invalid.")
        _join_amount(row.get("registered_value"))
        rows_by_code[code].append(row)
    records = {
        code: int(cohort_groups[code]["records"]) if code in cohort_groups else 0 for code in codes
    }
    rows_match_groups = all(len(rows_by_code[code]) == records[code] for code in codes)
    rows_complete = not contract_rows_truncated and rows_match_groups

    def classify(row: Mapping[str, Any]) -> str:
        code = row["provider_code"]
        if status[code] != "exact":
            return status[code]
        if row["signature_date"] >= valid_from[code]:
            return "matched"
        return UNMATCHED_BEFORE_REGISTRATION

    matched_records = before_registration = 0
    unresolved: dict[str, int] = defaultdict(int)
    accounts = []
    for code in codes:
        count = records[code]
        if status[code] != "exact":
            unresolved[status[code]] += count
        elif valid_from[code] <= cohort_start:
            matched_records += count
        elif valid_from[code] >= cohort_end:
            before_registration += count
        elif rows_complete:
            early = sum(row["signature_date"] < valid_from[code] for row in rows_by_code[code])
            before_registration += early
            matched_records += count - early
        else:
            unresolved[UNRESOLVED_TEMPORAL_SPLIT] += count
        accounts.append(
            {
                "account": account[code],
                "resolution": status[code],
                "registered_on": valid_from[code].isoformat() if code in valid_from else None,
                "records_in_cohort": count,
                "undated_records": int(undated[code]["records"]) if code in undated else 0,
            }
        )
    shared = sum(
        status[code] in {UNRESOLVED_SHARED_CODE, UNRESOLVED_REVERSE_INCONSISTENT} for code in codes
    )
    if shared == 0:
        identity = "exact"
    elif shared == len(codes):
        identity = "ambiguous"
    else:
        identity = "partially_ambiguous"
    matched_rows = [row for row in contract_rows if classify(row) == "matched"]
    reasons: list[str] = []
    if matched_records and not rows_complete:
        reasons.append(
            "PARTITION_EXCEEDS_VERIFIABLE_ROWS"
            if contract_rows_truncated
            else "AGGREGATE_ROW_COUNT_MISMATCH"
        )
    elif matched_records:
        identifiers = [row.get("contract_id") for row in matched_rows]
        if any(not isinstance(item, str) or not item for item in identifiers):
            reasons.append("MISSING_CONTRACT_ID")
        elif len(set(identifiers)) != len(identifiers):
            reasons.append("DUPLICATE_CONTRACT_ID")
        if any(row["value_status"] != "present" for row in matched_rows):
            reasons.append("INCOMPLETE_REGISTERED_VALUE")
        for code in codes:
            if code not in cohort_groups:
                continue
            group, code_rows = cohort_groups[code], rows_by_code[code]
            present = [
                row["registered_value"] for row in code_rows if row["registered_value"] is not None
            ]
            present_count = sum(row["value_status"] == "present" for row in code_rows)
            code_ids = [row.get("contract_id") for row in code_rows if row.get("contract_id")]
            if (
                group["value_count"] != present_count
                or group["contract_ids"] != len(code_ids)
                or group["distinct_contract_ids"] != len(set(code_ids))
                or (group["value_sum"] or Decimal(0)) != sum(present, Decimal(0))
            ):
                reasons.append("AGGREGATE_ROW_VALUE_MISMATCH")
                break
    if not matched_records:
        value = {"status": "no_matched_contracts", "amount": None, "contracts": 0}
    elif reasons:
        value = {"status": "withheld", "amount": None, "contracts": matched_records}
    else:
        total = sum((row["registered_value"] for row in matched_rows), Decimal(0))
        value = {
            "status": "computed",
            "amount": _amount_text(total),
            "contracts": len(matched_rows),
        }
    buyers = {row.get("buyer_identifier") for row in matched_rows if row.get("buyer_identifier")}
    return {
        **base,
        "outcome": "ambiguous_identity"
        if identity == "ambiguous"
        else "matched_contracts"
        if matched_records
        else "no_matched_contracts_in_cohort",
        "identity_resolution": identity,
        "provider_accounts": accounts,
        "cardinality": {
            **registry,
            "provider_codes_shared": shared,
            "provider_codes_without_contracts_in_cohort": sum(records[c] == 0 for c in codes),
            "contract_records_in_cohort": sum(records.values()),
            "contract_rows_returned": len(contract_rows),
            "max_records_per_provider_code": max(records.values(), default=0),
            "matched_buyers": len(buyers) if rows_complete else None,
            "rows_complete": rows_complete,
        },
        "counts": {
            "matched_records": matched_records,
            "unmatched": {
                UNMATCHED_BEFORE_REGISTRATION: before_registration,
                UNMATCHED_UNDATED: sum(int(item["records"]) for item in undated.values()),
            },
            "unresolved": {
                reason: unresolved.get(reason, 0)
                for reason in (*_UNRESOLVED_CODE_REASONS, UNRESOLVED_TEMPORAL_SPLIT)
            },
        },
        "registered_value": {**value, "currency": "COP", "withheld_reasons": sorted(reasons)},
        "contracts": [
            {
                "source_row_id": row["source_row_id"],
                "contract_id": row.get("contract_id"),
                "provider_account": account[row["provider_code"]],
                "classification": classify(row),
                "signature_date": row["signature_date"].isoformat(),
                "buyer_identifier": row.get("buyer_identifier"),
                "buyer_name": row.get("buyer_name"),
                "registered_value": _amount_text(row["registered_value"])
                if row["registered_value"] is not None
                else None,
                "value_status": row["value_status"],
                "source_status": row.get("source_status"),
            }
            for row in contract_rows
        ],
        "contracts_truncated": contract_rows_truncated,
    }


__all__ = [
    "COMPANY_COUNTERPARTY_MODEL_ID",
    "COMPANY_COUNTERPARTY_MODEL_VERSION",
    "COMPANY_PROCUREMENT_JOIN_ID",
    "COMPANY_PROCUREMENT_JOIN_VERSION",
    "COMPANY_PROFILE_DATASET_ID",
    "SECOP_CONTRACT_DATASET_ID",
    "SECOP_PROVIDER_BRIDGE_DATASET_ID",
    "SECOP_PROVIDER_BRIDGE_SOURCE_SCHEME",
    "SECOP_PROVIDER_BRIDGE_TARGET_SCHEME",
    "SECOP_PROVIDER_BRIDGE_VERSION",
    "SECOP_PROVIDER_REGISTRY_DATASET_ID",
    "SOURCE_PROCUREMENT_RELATIONSHIP",
    "CompanyCounterpartyError",
    "CompanyCounterpartyGraph",
    "CompanyCounterpartyGraphReceipt",
    "CompanyCounterpartyPatternSignal",
    "ExactNITProviderBridge",
    "ProcurementJoinSummary",
    "build_company_counterparty_graph",
    "build_company_procurement_join",
    "build_exact_nit_provider_bridge",
    "normalize_company_nit",
]
