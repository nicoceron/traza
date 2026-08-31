"""Evidence-backed legal-entity graph projection without name-only merges.

The source adapters retain literal observations.  This module accepts only
reviewed, public assertions and creates the disposable graph-shaped index used
by :class:`cpdi_metrics.entities.EntityReadService`.  Plain identifiers are
used transiently to calculate keyed search tokens; the projection retains only
masked display values and HMAC-derived identities.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Literal

from cpdi_contracts import (
    ContractViolation,
    EntityDetail,
    EntityFact,
    EntityIdentifierSummary,
    EntityRelationship,
    EvidenceRef,
    canonical_json_dumps,
    canonical_json_hash,
)

from .entities import EntityReadService, identifier_search_token, normalize_entity_name
from .models import EntityIndexRecord

_FORBIDDEN_FACT_MARKERS = frozenset(
    {
        "address",
        "bank",
        "birth",
        "contact",
        "email",
        "phone",
        "personal",
        "person",
    }
)
_ALLOWED_ENTITY_TYPES = frozenset({"legal_entity", "public_body"})
_ALLOWED_REVIEW = frozenset({"reviewed", "source_asserted"})


@dataclass(frozen=True, slots=True)
class SourceEntityFact:
    """One non-personal fact tied to the assertion's source evidence."""

    fact_type: str
    value: str | int | float | bool | None
    valid_from: date | None = None
    valid_to: date | None = None
    assertion_type: Literal["SOURCE", "REVIEWED"] = "SOURCE"


@dataclass(frozen=True, slots=True)
class EntityAssertion:
    """A source or reviewer assertion with one exact public identifier."""

    source_system_id: str
    source_asset_id: str
    source_revision_id: str
    evidence_id: str
    evidence_label: str
    entity_type: Literal["legal_entity", "public_body", "person"]
    identifier_scheme: str
    identifier_value: str
    preferred_name: str
    observed_at: datetime
    status: Literal["active", "inactive", "under_review"] = "under_review"
    alternate_names: tuple[str, ...] = ()
    facts: tuple[SourceEntityFact, ...] = ()
    review_status: Literal["reviewed", "source_asserted", "proposed"] = "source_asserted"
    identifier_verified: bool = True
    access_class: str = "PUBLIC"


@dataclass(frozen=True, slots=True)
class RelationshipSourceEvidence:
    """Safe lineage for one source row supporting an exact relationship."""

    source_dataset_id: str
    source_asset_id: str
    source_revision_id: str
    source_row_id: str
    evidence_id: str
    evidence_label: str
    access_class: str = "PUBLIC"


@dataclass(frozen=True, slots=True)
class RelationshipAssertion:
    """An edge whose endpoints are exact identifiers, never source names."""

    source_scheme: str
    source_value: str
    target_scheme: str
    target_value: str
    relationship_type: str
    source_asset_id: str
    source_revision_id: str
    evidence_id: str
    evidence_label: str
    valid_from: date | None = None
    valid_to: date | None = None
    confidence: float | None = None
    review_status: Literal["reviewed", "source_asserted", "proposed"] = "source_asserted"
    access_class: str = "PUBLIC"
    supporting_evidence: tuple[RelationshipSourceEvidence, ...] = ()
    relationship_key: str | None = None


@dataclass(frozen=True, slots=True)
class EntityGraphProjection:
    """Immutable output plus a deterministic identity receipt."""

    records: tuple[EntityIndexRecord, ...]
    relationships: tuple[EntityRelationship, ...]
    projection_hash: str
    relationship_source_asset_ids: dict[str, tuple[str, ...]] = field(default_factory=dict)

    def read_service(self, *, identifier_key: bytes) -> EntityReadService:
        return EntityReadService(
            self.records,
            self.relationships,
            identifier_key=identifier_key,
        )

    def entity_rows(self) -> tuple[dict[str, object], ...]:
        """Return deterministic P15 storage rows without retaining literal identifiers."""

        rows: list[dict[str, object]] = []
        for record in self.records:
            detail = record.detail
            source_revision_ids = sorted(
                {
                    str(item.source_revision_id)
                    for item in detail.evidence
                    if item.source_revision_id is not None
                }
            )
            rows.append(
                {
                    "entity_id": detail.entity_id,
                    "entity_type": detail.entity_type,
                    "preferred_name": detail.preferred_name,
                    "status": detail.status,
                    "review_status": record.review_status,
                    "identifier_summaries": canonical_json_dumps(
                        [item.model_dump(mode="json") for item in detail.identifiers]
                    ),
                    "evidence": canonical_json_dumps(
                        [item.model_dump(mode="json") for item in detail.evidence]
                    ),
                    "names": list(detail.names),
                    "facts": canonical_json_dumps(
                        [item.model_dump(mode="json") for item in detail.facts]
                    ),
                    "source_asset_ids": list(detail.source_asset_ids),
                    "warnings": list(detail.warnings),
                    "normalized_names": list(record.normalized_names),
                    "identifier_search_tokens": sorted(
                        f"{scheme.upper()}:{token}"
                        for scheme, tokens in record.identifier_tokens.items()
                        for token in tokens
                    ),
                    "source_revision_ids": source_revision_ids,
                    "updated_at": detail.updated_at,
                }
            )
        return tuple(rows)

    def relationship_rows(self) -> tuple[dict[str, object], ...]:
        """Return deterministic edge rows with source evidence and no inferred claims."""

        rows: list[dict[str, object]] = []
        for relationship in self.relationships:
            source_revision_ids = sorted(
                {
                    str(item.source_revision_id)
                    for item in relationship.evidence
                    if item.source_revision_id is not None
                }
            )
            rows.append(
                {
                    "relationship_id": relationship.relationship_id,
                    "relationship_type": relationship.relationship_type,
                    "source_entity_id": relationship.source_entity_id,
                    "target_entity_id": relationship.target_entity_id,
                    "valid_from": relationship.valid_from,
                    "valid_to": relationship.valid_to,
                    "confidence": relationship.confidence,
                    "review_status": relationship.review_status,
                    "evidence": canonical_json_dumps(
                        [item.model_dump(mode="json") for item in relationship.evidence]
                    ),
                    "source_asset_ids": list(
                        self.relationship_source_asset_ids.get(relationship.relationship_id, ())
                    ),
                    "source_revision_ids": source_revision_ids,
                }
            )
        return tuple(rows)


def _required(value: str, code: str) -> str:
    result = value.strip()
    if not result:
        raise ContractViolation("Entity assertion field is required.", code=code)
    return result


def _identifier_token(scheme: str, value: str, key: bytes) -> str:
    return identifier_search_token(
        _required(scheme, "ENTITY_IDENTIFIER_SCHEME_REQUIRED"), value, key
    )


def _entity_id(token: str) -> str:
    return f"entity-{token[:32]}"


def _mask_identifier(value: str) -> str:
    canonical = "".join(character for character in value.strip() if not character.isspace())
    if len(canonical) < 3:
        raise ContractViolation(
            "Entity identifier is too short to mask safely.",
            code="ENTITY_IDENTIFIER_INVALID",
        )
    visible = 4 if len(canonical) >= 6 else 2
    return f"***{canonical[-visible:]}"


def _evidence(
    evidence_id: str,
    revision_id: str,
    object_id: str,
    label: str,
    access_class: str,
) -> EvidenceRef:
    if access_class != "PUBLIC":
        raise ContractViolation(
            "Entity graph assertions must have public evidence.",
            code="ENTITY_EVIDENCE_NOT_PUBLIC",
        )
    return EvidenceRef(
        evidence_id=_required(evidence_id, "ENTITY_EVIDENCE_REQUIRED"),
        evidence_type="source_revision",
        object_id=object_id,
        source_revision_id=_required(revision_id, "ENTITY_REVISION_REQUIRED"),
        label=_required(label, "ENTITY_EVIDENCE_LABEL_REQUIRED"),
        access_class="PUBLIC",
    )


def _relationship_source_evidence(value: RelationshipSourceEvidence) -> EvidenceRef:
    dataset_id = _required(value.source_dataset_id, "RELATIONSHIP_DATASET_REQUIRED")
    _required(value.source_asset_id, "RELATIONSHIP_SOURCE_ASSET_REQUIRED")
    row_id = _required(value.source_row_id, "RELATIONSHIP_ROW_REQUIRED")
    return _evidence(
        value.evidence_id,
        value.source_revision_id,
        f"{dataset_id}:{row_id}",
        value.evidence_label,
        value.access_class,
    )


def _relationship_evidence(
    assertion: RelationshipAssertion, relationship_id: str
) -> list[EvidenceRef]:
    if not assertion.supporting_evidence:
        return [
            _evidence(
                assertion.evidence_id,
                assertion.source_revision_id,
                relationship_id,
                assertion.evidence_label,
                assertion.access_class,
            )
        ]

    by_evidence_id: dict[str, RelationshipSourceEvidence] = {}
    for item in assertion.supporting_evidence:
        existing = by_evidence_id.get(item.evidence_id)
        if existing is not None and existing != item:
            raise ContractViolation(
                "Evidence ID resolves to conflicting relationship source rows.",
                code="RELATIONSHIP_EVIDENCE_CONFLICT",
            )
        by_evidence_id[item.evidence_id] = item

    primary = [
        item for item in assertion.supporting_evidence if item.evidence_id == assertion.evidence_id
    ]
    if not primary:
        raise ContractViolation(
            "Relationship supporting evidence must include its primary source row.",
            code="RELATIONSHIP_PRIMARY_EVIDENCE_MISSING",
        )
    primary_asset_id = _required(assertion.source_asset_id, "RELATIONSHIP_ASSET_REQUIRED")
    primary_revision_id = _required(assertion.source_revision_id, "RELATIONSHIP_REVISION_REQUIRED")
    if any(
        item.source_asset_id.strip() != primary_asset_id
        or item.source_revision_id.strip() != primary_revision_id
        for item in primary
    ):
        raise ContractViolation(
            "Relationship primary evidence lineage conflicts with the assertion.",
            code="RELATIONSHIP_PRIMARY_EVIDENCE_CONFLICT",
        )
    return _dedupe_evidence(
        _relationship_source_evidence(item) for item in assertion.supporting_evidence
    )


def _validate_fact(fact: SourceEntityFact) -> None:
    normalized = normalize_entity_name(_required(fact.fact_type, "ENTITY_FACT_TYPE_REQUIRED"))
    tokens = set(normalized.split())
    if tokens.intersection(_FORBIDDEN_FACT_MARKERS):
        raise ContractViolation(
            "Personal or contact facts cannot enter the public entity graph.",
            code="ENTITY_FACT_PERSONAL_FORBIDDEN",
        )
    if fact.valid_from and fact.valid_to and fact.valid_from > fact.valid_to:
        raise ContractViolation(
            "Entity fact validity dates are reversed.",
            code="ENTITY_FACT_PERIOD_INVALID",
        )


def _validate_entity(assertion: EntityAssertion, *, allow_person_entities: bool) -> None:
    if assertion.entity_type == "person" and not allow_person_entities:
        raise ContractViolation(
            "Natural-person projection requires an explicit policy.",
            code="PERSON_ENTITY_POLICY_REQUIRED",
        )
    if assertion.entity_type not in _ALLOWED_ENTITY_TYPES and not allow_person_entities:
        raise ContractViolation("Entity type is not approved.", code="ENTITY_TYPE_FORBIDDEN")
    if assertion.review_status not in _ALLOWED_REVIEW or not assertion.identifier_verified:
        raise ContractViolation(
            "Entity projection requires a reviewed or source-asserted exact identifier.",
            code="ENTITY_IDENTIFIER_REVIEW_REQUIRED",
        )
    if assertion.observed_at.tzinfo is None:
        raise ContractViolation(
            "Entity observation timestamp must be timezone-aware.",
            code="ENTITY_OBSERVED_AT_INVALID",
        )
    _required(assertion.source_system_id, "ENTITY_SOURCE_REQUIRED")
    _required(assertion.source_asset_id, "ENTITY_ASSET_REQUIRED")
    _required(assertion.preferred_name, "ENTITY_NAME_REQUIRED")
    _mask_identifier(assertion.identifier_value)
    for fact in assertion.facts:
        _validate_fact(fact)


def _dedupe_evidence(values: Iterable[EvidenceRef]) -> list[EvidenceRef]:
    result: dict[str, EvidenceRef] = {}
    for value in values:
        existing = result.get(value.evidence_id)
        if existing is not None and existing != value:
            raise ContractViolation(
                "Evidence ID resolves to conflicting records.",
                code="ENTITY_EVIDENCE_CONFLICT",
            )
        result[value.evidence_id] = value
    return [result[key] for key in sorted(result)]


def _preferred(assertions: list[EntityAssertion]) -> EntityAssertion:
    """Choose deterministically: reviewed, newest, then lexical name."""

    return sorted(
        assertions,
        key=lambda item: (
            0 if item.review_status == "reviewed" else 1,
            -item.observed_at.astimezone(UTC).timestamp(),
            normalize_entity_name(item.preferred_name),
            item.source_revision_id,
        ),
    )[0]


def project_entity_graph(
    assertions: Iterable[EntityAssertion],
    relationship_assertions: Iterable[RelationshipAssertion],
    *,
    identifier_key: bytes,
    allow_person_entities: bool = False,
) -> EntityGraphProjection:
    """Project exact-identifier assertions into public graph read records.

    The operation is atomic and fail-closed.  A malformed assertion rejects the
    projection rather than silently omitting evidence or merging by name.
    """

    grouped: dict[str, list[EntityAssertion]] = defaultdict(list)
    token_by_identifier: dict[tuple[str, str], str] = {}
    for assertion in assertions:
        _validate_entity(assertion, allow_person_entities=allow_person_entities)
        scheme = assertion.identifier_scheme.strip().upper()
        value = assertion.identifier_value.strip()
        token = _identifier_token(scheme, value, identifier_key)
        token_by_identifier[(scheme, value.casefold())] = token
        grouped[token].append(assertion)
    if not grouped:
        raise ContractViolation(
            "Entity projection requires source assertions.",
            code="ENTITY_ASSERTIONS_REQUIRED",
        )

    records: list[EntityIndexRecord] = []
    for token, values in sorted(grouped.items()):
        entity_types = {item.entity_type for item in values}
        schemes = {item.identifier_scheme.strip().upper() for item in values}
        masks = {_mask_identifier(item.identifier_value) for item in values}
        if len(entity_types) != 1 or len(schemes) != 1 or len(masks) != 1:
            raise ContractViolation(
                "Exact identifier assertions conflict on entity type or identifier semantics.",
                code="ENTITY_IDENTIFIER_CONFLICT",
            )
        selected = _preferred(values)
        entity_id = _entity_id(token)
        evidence = _dedupe_evidence(
            _evidence(
                item.evidence_id,
                item.source_revision_id,
                entity_id,
                item.evidence_label,
                item.access_class,
            )
            for item in values
        )
        names = sorted(
            {
                name.strip()
                for item in values
                for name in (item.preferred_name, *item.alternate_names)
                if name.strip()
            },
            key=lambda name: (normalize_entity_name(name), name),
        )
        facts: list[EntityFact] = []
        for item in values:
            item_evidence = next(
                value for value in evidence if value.evidence_id == item.evidence_id
            )
            for fact in item.facts:
                fact_hash = canonical_json_hash(
                    [
                        entity_id,
                        fact.fact_type,
                        fact.value,
                        fact.valid_from.isoformat() if fact.valid_from else None,
                        fact.valid_to.isoformat() if fact.valid_to else None,
                        item.evidence_id,
                    ]
                )
                facts.append(
                    EntityFact(
                        fact_id=f"fact-{fact_hash[:32]}",
                        fact_type=fact.fact_type,
                        value=fact.value,
                        valid_from=fact.valid_from,
                        valid_to=fact.valid_to,
                        assertion_type=fact.assertion_type,
                        evidence=[item_evidence],
                    )
                )
        facts.sort(key=lambda item: item.fact_id)
        identifiers = [
            EntityIdentifierSummary(
                scheme=next(iter(schemes)),
                value_masked=next(iter(masks)),
                verified=True,
                evidence=evidence,
            )
        ]
        review_status = (
            "approved"
            if any(item.review_status == "reviewed" for item in values)
            else "source_asserted"
        )
        detail = EntityDetail(
            entity_id=entity_id,
            entity_type=selected.entity_type,
            preferred_name=selected.preferred_name.strip(),
            status=selected.status if review_status == "approved" else "under_review",
            identifiers=identifiers,
            evidence=evidence,
            updated_at=max(item.observed_at for item in values),
            names=names,
            facts=facts,
            source_asset_ids=sorted({item.source_asset_id for item in values}),
            warnings=[] if review_status == "approved" else ["SOURCE_ASSERTED_UNREVIEWED"],
        )
        records.append(
            EntityIndexRecord(
                detail=detail,
                normalized_names=tuple(sorted({normalize_entity_name(name) for name in names})),
                identifier_tokens={next(iter(schemes)): (token,)},
                review_status=review_status,
            )
        )

    entity_by_token = {next(iter(item.identifier_tokens.values()))[0]: item for item in records}
    relationships: list[EntityRelationship] = []
    relationship_ids: set[str] = set()
    relationship_assets: dict[str, tuple[str, ...]] = {}
    for assertion in relationship_assertions:
        if assertion.review_status not in _ALLOWED_REVIEW:
            continue
        if (
            assertion.valid_from
            and assertion.valid_to
            and assertion.valid_from > assertion.valid_to
        ):
            raise ContractViolation(
                "Entity relationship validity dates are reversed.",
                code="RELATIONSHIP_PERIOD_INVALID",
            )
        source_token = token_by_identifier.get(
            (assertion.source_scheme.strip().upper(), assertion.source_value.strip().casefold())
        )
        target_token = token_by_identifier.get(
            (assertion.target_scheme.strip().upper(), assertion.target_value.strip().casefold())
        )
        if source_token is None or target_token is None:
            raise ContractViolation(
                "Entity relationship endpoint lacks an exact reviewed identifier.",
                code="RELATIONSHIP_IDENTIFIER_UNRESOLVED",
            )
        source = entity_by_token[source_token].detail.entity_id
        target = entity_by_token[target_token].detail.entity_id
        relationship_type = _required(
            assertion.relationship_type, "RELATIONSHIP_TYPE_REQUIRED"
        ).upper()
        source_asset_id = _required(assertion.source_asset_id, "RELATIONSHIP_ASSET_REQUIRED")
        relationship_key = assertion.relationship_key
        if relationship_key is None:
            relationship_key = f"source-asset:{source_asset_id}"
        else:
            relationship_key = _required(relationship_key, "RELATIONSHIP_KEY_REQUIRED")
        relationship_hash = canonical_json_hash(
            [
                relationship_type,
                source,
                target,
                assertion.valid_from.isoformat() if assertion.valid_from else None,
                assertion.valid_to.isoformat() if assertion.valid_to else None,
                relationship_key,
            ]
        )
        relationship_id = f"relationship-{relationship_hash[:32]}"
        if relationship_id in relationship_ids:
            raise ContractViolation(
                "Entity relationship assertion is duplicated.",
                code="RELATIONSHIP_DUPLICATE",
            )
        relationship_ids.add(relationship_id)
        evidence = _relationship_evidence(assertion, relationship_id)
        relationship_assets[relationship_id] = tuple(
            sorted(
                {
                    source_asset_id,
                    *(item.source_asset_id for item in assertion.supporting_evidence),
                }
            )
        )
        relationships.append(
            EntityRelationship(
                relationship_id=relationship_id,
                relationship_type=relationship_type,
                source_entity_id=source,
                target_entity_id=target,
                valid_from=assertion.valid_from,
                valid_to=assertion.valid_to,
                confidence=assertion.confidence,
                review_status=(
                    "approved" if assertion.review_status == "reviewed" else "source_asserted"
                ),
                evidence=evidence,
            )
        )
    relationships.sort(key=lambda item: item.relationship_id)

    projection_hash = canonical_json_hash(
        {
            "entities": [item.detail.model_dump(mode="json") for item in records],
            "relationships": [item.model_dump(mode="json") for item in relationships],
            "relationship_source_asset_ids": relationship_assets,
        }
    )
    return EntityGraphProjection(
        tuple(records), tuple(relationships), projection_hash, relationship_assets
    )


__all__ = [
    "EntityAssertion",
    "EntityGraphProjection",
    "RelationshipAssertion",
    "RelationshipSourceEvidence",
    "SourceEntityFact",
    "project_entity_graph",
]
