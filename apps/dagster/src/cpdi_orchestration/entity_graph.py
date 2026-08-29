"""Exact-identifier P15 graph projection from reviewed public silver rows."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime
from typing import Any

from cpdi_contracts import ContractViolation
from cpdi_metrics import (
    EntityAssertion,
    EntityGraphProjection,
    RelationshipAssertion,
    SourceEntityFact,
    project_entity_graph,
)

_RELEASABLE_QUALITY = frozenset({"pass", "warning"})
_SECOP_SCHEMES: dict[str, tuple[str, str | None]] = {
    "p6dx-8zbt": ("NIT_CO", "NIT_CO"),
    "jbjy-vk9h": ("NIT_CO", "SECOP_PROVIDER_CODE"),
    "qmzu-gj57": ("NIT_CO", None),
    "it5q-hg94": ("SECOP_ENTITY_CODE", "SECOP_PROVIDER_CODE"),
    "4n4q-k399": ("NIT_CO", None),
}


def _text(value: Any, *, field: str, required: bool = False) -> str | None:
    if value is None:
        if required:
            raise ContractViolation(
                "Entity graph source field is missing.",
                code="ENTITY_GRAPH_SOURCE_FIELD_REQUIRED",
                field=field,
            )
        return None
    result = str(value).strip()
    if not result:
        if required:
            raise ContractViolation(
                "Entity graph source field is empty.",
                code="ENTITY_GRAPH_SOURCE_FIELD_REQUIRED",
                field=field,
            )
        return None
    return result


def _observed_at(row: Mapping[str, Any], observed_by_revision: Mapping[str, datetime]) -> datetime:
    revision = _text(row.get("source_revision_id"), field="source_revision_id", required=True)
    value = observed_by_revision.get(str(revision))
    if value is None or value.tzinfo is None:
        raise ContractViolation(
            "Entity graph source revision has no pinned observation time.",
            code="ENTITY_GRAPH_REVISION_TIME_REQUIRED",
        )
    return value.astimezone(UTC)


def _quality(row: Mapping[str, Any]) -> bool:
    value = row.get("quality_state", row.get("quality_status"))
    return isinstance(value, str) and value.strip().casefold() in _RELEASABLE_QUALITY


def _source_fact(fact_type: str, value: Any, *, year: int | None = None) -> SourceEntityFact:
    valid_from = date(year, 1, 1) if year is not None else None
    valid_to = date(year, 12, 31) if year is not None else None
    return SourceEntityFact(
        fact_type=fact_type,
        value=value,
        valid_from=valid_from,
        valid_to=valid_to,
        assertion_type="SOURCE",
    )


def _event_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return None


def _company_assertion(
    row: Mapping[str, Any], observed_by_revision: Mapping[str, datetime]
) -> EntityAssertion:
    year_value = row.get("financial_year")
    year = int(year_value) if isinstance(year_value, int) else None
    facts: list[SourceEntityFact] = []
    for fact_type, column in (
        ("ciiu", "ciiu"),
        ("macrosector", "macrosector"),
        ("domicile_department", "department"),
        ("domicile_city", "city"),
    ):
        value = _text(row.get(column), field=column)
        if value is not None:
            facts.append(_source_fact(fact_type, value, year=year))
    for fact_type, column in (
        ("financial_year", "financial_year"),
        ("operating_revenue", "operating_revenue"),
        ("profit_loss", "profit_loss"),
        ("total_assets", "total_assets"),
        ("total_liabilities", "total_liabilities"),
        ("total_equity", "total_equity"),
    ):
        value = row.get(column)
        if value is not None:
            facts.append(_source_fact(fact_type, value, year=year))
    return EntityAssertion(
        source_system_id="socrata-supersociedades-company-profile",
        source_asset_id=str(
            _text(row.get("source_asset_id"), field="source_asset_id", required=True)
        ),
        source_revision_id=str(
            _text(row.get("source_revision_id"), field="source_revision_id", required=True)
        ),
        evidence_id=str(_text(row.get("evidence_id"), field="evidence_id", required=True)),
        evidence_label="Supersociedades public company profile source row",
        entity_type="legal_entity",
        identifier_scheme="NIT_CO",
        identifier_value=str(_text(row.get("company_id"), field="company_id", required=True)),
        preferred_name=str(_text(row.get("company_name"), field="company_name", required=True)),
        observed_at=_observed_at(row, observed_by_revision),
        status="under_review",
        facts=tuple(facts),
        review_status="source_asserted",
        identifier_verified=True,
        access_class="PUBLIC",
    )


def _secop_assertions(
    row: Mapping[str, Any],
    observed_by_revision: Mapping[str, datetime],
) -> tuple[tuple[EntityAssertion, ...], RelationshipAssertion | None]:
    dataset = str(_text(row.get("source_dataset_id"), field="source_dataset_id", required=True))
    schemes = _SECOP_SCHEMES.get(dataset)
    if schemes is None:
        raise ContractViolation(
            "SECOP entity identifier semantics are not registered.",
            code="ENTITY_GRAPH_IDENTIFIER_SCHEME_UNREGISTERED",
        )
    organization_scheme, counterparty_scheme = schemes
    source_asset_id = str(_text(row.get("source_asset_id"), field="source_asset_id", required=True))
    source_revision_id = str(
        _text(row.get("source_revision_id"), field="source_revision_id", required=True)
    )
    evidence_id = str(_text(row.get("evidence_id"), field="evidence_id", required=True))
    observed_at = _observed_at(row, observed_by_revision)
    organization_id = str(_text(row.get("organization_id"), field="organization_id", required=True))
    organization_name = str(
        _text(row.get("organization_name"), field="organization_name", required=True)
    )
    assertions = [
        EntityAssertion(
            source_system_id=f"socrata-secop-{dataset}",
            source_asset_id=source_asset_id,
            source_revision_id=source_revision_id,
            evidence_id=evidence_id,
            evidence_label="SECOP public contracting-entity source row",
            entity_type="legal_entity",
            identifier_scheme=organization_scheme,
            identifier_value=organization_id,
            preferred_name=organization_name,
            observed_at=observed_at,
            status="under_review",
            facts=(_source_fact("source_role", "contracting_entity"),),
            review_status="source_asserted",
            identifier_verified=True,
            access_class="PUBLIC",
        )
    ]
    counterparty_id = _text(row.get("counterparty_id"), field="counterparty_id")
    counterparty_name = _text(row.get("counterparty_name"), field="counterparty_name")
    if counterparty_id is None and counterparty_name is None:
        return tuple(assertions), None
    if counterparty_id is None or counterparty_name is None or counterparty_scheme is None:
        raise ContractViolation(
            "SECOP counterparty identity is incomplete or semantically unregistered.",
            code="ENTITY_GRAPH_COUNTERPARTY_INCOMPLETE",
        )
    assertions.append(
        EntityAssertion(
            source_system_id=f"socrata-secop-{dataset}",
            source_asset_id=source_asset_id,
            source_revision_id=source_revision_id,
            evidence_id=evidence_id,
            evidence_label="SECOP public counterparty source row",
            entity_type="legal_entity",
            identifier_scheme=counterparty_scheme,
            identifier_value=counterparty_id,
            preferred_name=counterparty_name,
            observed_at=observed_at,
            status="under_review",
            facts=(_source_fact("source_role", "procurement_counterparty"),),
            review_status="source_asserted",
            identifier_verified=True,
            access_class="PUBLIC",
        )
    )
    return tuple(assertions), RelationshipAssertion(
        source_scheme=organization_scheme,
        source_value=organization_id,
        target_scheme=counterparty_scheme,
        target_value=counterparty_id,
        relationship_type="SOURCE_PROCUREMENT_COUNTERPARTY",
        source_asset_id=source_asset_id,
        source_revision_id=source_revision_id,
        evidence_id=evidence_id,
        evidence_label="SECOP source-asserted procurement relationship",
        valid_from=_event_date(row.get("event_date")),
        valid_to=None,
        confidence=None,
        review_status="source_asserted",
        access_class="PUBLIC",
    )


def project_public_entity_graph(
    company_rows: Sequence[Mapping[str, Any]],
    procurement_rows: Sequence[Mapping[str, Any]],
    *,
    observed_by_revision: Mapping[str, datetime],
    identifier_key: bytes,
) -> EntityGraphProjection:
    """Build masked entities and source-asserted edges without name-only joins."""

    assertions: list[EntityAssertion] = []
    relationships: list[RelationshipAssertion] = []
    relationship_keys: set[tuple[str, str, str, str, str, date | None]] = set()
    for row in company_rows:
        if _quality(row):
            assertions.append(_company_assertion(row, observed_by_revision))
    for row in procurement_rows:
        if not _quality(row):
            continue
        row_assertions, relationship = _secop_assertions(row, observed_by_revision)
        assertions.extend(row_assertions)
        if relationship is None:
            continue
        key = (
            relationship.source_scheme,
            relationship.source_value,
            relationship.target_scheme,
            relationship.target_value,
            relationship.relationship_type,
            relationship.valid_from,
        )
        if key not in relationship_keys:
            relationship_keys.add(key)
            relationships.append(relationship)
    if not assertions:
        raise ContractViolation(
            "No reviewed public entity assertions are available.",
            code="ENTITY_GRAPH_SOURCE_ROWS_UNAVAILABLE",
        )
    return project_entity_graph(assertions, relationships, identifier_key=identifier_key)


__all__ = ["project_public_entity_graph"]
