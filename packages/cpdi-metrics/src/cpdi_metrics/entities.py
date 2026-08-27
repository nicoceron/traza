"""Evidence-filtered entity graph read service with no silent entity merging."""

from __future__ import annotations

import hashlib
import hmac
import unicodedata
from collections.abc import Sequence
from datetime import date
from difflib import SequenceMatcher

from cpdi_contracts import (
    Conflict,
    ContractViolation,
    CursorPage,
    CursorPageRequest,
    EntityDetail,
    EntityRelationship,
    EntityRelationshipQuery,
    EntitySearchRequest,
    EntitySummary,
    EvidenceRef,
    NotFound,
    ReadContext,
    canonical_json_hash,
)

from .cursor import CursorCodec
from .models import EntityIndexRecord, EvidenceAuthorizer


def normalize_entity_name(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    plain = "".join(character for character in decomposed if not unicodedata.combining(character))
    return " ".join(
        "".join(character if character.isalnum() else " " for character in plain).split()
    )


def identifier_search_token(scheme: str, value: str, key: bytes) -> str:
    if len(key) < 16:
        raise ContractViolation(
            "Identifier token key must contain at least 16 bytes.",
            code="ENTITY_IDENTIFIER_KEY_WEAK",
        )
    canonical = f"{scheme.casefold().strip()}\x00{value.casefold().strip()}".encode()
    return hmac.new(key, canonical, hashlib.sha256).hexdigest()


def _public_only(_context: ReadContext, evidence: EvidenceRef) -> bool:
    return evidence.access_class == "PUBLIC"


def _active(start: date | None, end: date | None, as_of: date | None) -> bool:
    return as_of is None or ((start is None or start <= as_of) and (end is None or as_of <= end))


class EntityReadService:
    """Read a relational source-of-truth as a disposable graph-shaped projection."""

    def __init__(
        self,
        records: Sequence[EntityIndexRecord],
        relationships: Sequence[EntityRelationship],
        *,
        identifier_key: bytes,
        cursor_secret: bytes = b"cpdi-entity-read-cursor-secret",
        evidence_authorizer: EvidenceAuthorizer = _public_only,
        allow_person_entities: bool = False,
        fuzzy_threshold: float = 0.6,
    ) -> None:
        self._records = {item.detail.entity_id: item for item in records}
        if len(self._records) != len(records):
            raise Conflict("Entity ID is duplicated.", code="ENTITY_DUPLICATE")
        self._relationships = tuple(relationships)
        self._identifier_key = identifier_key
        identifier_search_token("healthcheck", "healthcheck", identifier_key)
        self._cursor = CursorCodec(cursor_secret)
        self._authorize = evidence_authorizer
        self._fuzzy_threshold = fuzzy_threshold
        self._validate(allow_person_entities)

    def _validate(self, allow_person_entities: bool) -> None:
        relationship_ids: set[str] = set()
        for record in self._records.values():
            detail = record.detail
            if detail.entity_type == "person" and not allow_person_entities:
                raise ContractViolation(
                    "Natural-person entities require an explicit policy-enabled composition.",
                    code="PERSON_ENTITY_POLICY_REQUIRED",
                )
            expected_names = {
                normalize_entity_name(name) for name in [detail.preferred_name, *detail.names]
            }
            if not expected_names.issubset(record.normalized_names):
                raise ContractViolation(
                    "Entity index omits a preferred or alternate name.",
                    code="ENTITY_NAME_INDEX_INCOMPLETE",
                )
            for identifier in detail.identifiers:
                if identifier.value_masked == "" or identifier.value_masked == "*":
                    raise ContractViolation(
                        "Entity identifier display mask is not useful.",
                        code="ENTITY_IDENTIFIER_MASK_INVALID",
                    )
        for relationship in self._relationships:
            if relationship.relationship_id in relationship_ids:
                raise Conflict("Relationship ID is duplicated.", code="RELATIONSHIP_DUPLICATE")
            relationship_ids.add(relationship.relationship_id)
            if relationship.source_entity_id == relationship.target_entity_id:
                raise ContractViolation(
                    "Self relationships require an explicit type policy.",
                    code="RELATIONSHIP_SELF_NOT_ALLOWED",
                )
            if (
                relationship.source_entity_id not in self._records
                or relationship.target_entity_id not in self._records
            ):
                raise ContractViolation(
                    "Relationship references an unknown entity.",
                    code="RELATIONSHIP_ENTITY_UNKNOWN",
                )

    def _filter_evidence(
        self,
        evidence: Sequence[EvidenceRef],
        context: ReadContext,
    ) -> list[EvidenceRef]:
        return [item for item in evidence if self._authorize(context, item)]

    def _visible_detail(
        self,
        record: EntityIndexRecord,
        context: ReadContext,
    ) -> EntityDetail | None:
        detail = record.detail
        evidence = self._filter_evidence(detail.evidence, context)
        if not evidence:
            return None
        identifiers = []
        for identifier in detail.identifiers:
            visible = self._filter_evidence(identifier.evidence, context)
            if visible:
                identifiers.append(identifier.model_copy(update={"evidence": visible}))
        facts = []
        for fact in detail.facts:
            visible = self._filter_evidence(fact.evidence, context)
            if visible:
                facts.append(fact.model_copy(update={"evidence": visible}))
        return detail.model_copy(
            update={"evidence": evidence, "facts": facts, "identifiers": identifiers}
        )

    @staticmethod
    def _summary(detail: EntityDetail) -> EntitySummary:
        return EntitySummary.model_validate(
            detail.model_dump(
                mode="python",
                include={
                    "entity_id",
                    "entity_type",
                    "preferred_name",
                    "status",
                    "identifiers",
                    "evidence",
                    "updated_at",
                },
            )
        )

    def search(
        self,
        request: EntitySearchRequest,
        page: CursorPageRequest,
        context: ReadContext,
    ) -> CursorPage[EntitySummary]:
        query = normalize_entity_name(request.query)
        ranked = []
        for record in self._records.values():
            detail = self._visible_detail(record, context)
            if detail is None:
                continue
            if request.entity_types and detail.entity_type not in request.entity_types:
                continue
            if request.statuses and detail.status not in request.statuses:
                continue
            if request.identifier_scheme:
                token = identifier_search_token(
                    request.identifier_scheme, request.query, self._identifier_key
                )
                if token not in record.identifier_tokens.get(request.identifier_scheme, ()):
                    continue
                score = 1.0
            else:
                if not query:
                    continue
                if query in record.normalized_names:
                    score = 1.0
                else:
                    score = max(
                        SequenceMatcher(None, query, name).ratio()
                        for name in record.normalized_names
                    )
                    if score < self._fuzzy_threshold:
                        continue
            ranked.append((score, detail))
        ranked.sort(key=lambda item: (-item[0], item[1].preferred_name, item[1].entity_id))
        fingerprint = canonical_json_hash(
            {
                "request": request.model_dump(mode="json"),
                "tenant": context.tenant_id,
                "principal": context.principal_id,
            }
        )
        offset = self._cursor.decode(page.cursor, fingerprint) if page.cursor else 0
        selected = ranked[offset : offset + page.limit]
        next_offset = offset + len(selected)
        next_cursor = (
            self._cursor.encode(next_offset, fingerprint) if next_offset < len(ranked) else None
        )
        return CursorPage[EntitySummary](
            items=[self._summary(item[1]) for item in selected],
            next_cursor=next_cursor,
        )

    def get(self, entity_id: str, context: ReadContext) -> EntityDetail:
        record = self._records.get(entity_id)
        visible = self._visible_detail(record, context) if record is not None else None
        if visible is None:
            raise NotFound("Entity was not found.", code="ENTITY_NOT_FOUND")
        return visible

    def relationships(
        self,
        entity_id: str,
        request: EntityRelationshipQuery,
        page: CursorPageRequest,
        context: ReadContext,
    ) -> CursorPage[EntityRelationship]:
        self.get(entity_id, context)
        items = []
        for relationship in self._relationships:
            outgoing = relationship.source_entity_id == entity_id
            incoming = relationship.target_entity_id == entity_id
            if request.direction == "outgoing" and not outgoing:
                continue
            if request.direction == "incoming" and not incoming:
                continue
            if request.direction == "both" and not (incoming or outgoing):
                continue
            if (
                request.relationship_types
                and relationship.relationship_type not in request.relationship_types
            ):
                continue
            if not _active(relationship.valid_from, relationship.valid_to, request.as_of):
                continue
            if relationship.review_status not in {"approved", "source_asserted"}:
                continue
            evidence = self._filter_evidence(relationship.evidence, context)
            if not evidence:
                continue
            other_id = relationship.target_entity_id if outgoing else relationship.source_entity_id
            try:
                self.get(other_id, context)
            except NotFound:
                continue
            items.append(relationship.model_copy(update={"evidence": evidence}))
        items.sort(key=lambda item: (item.relationship_type, item.relationship_id))
        fingerprint = canonical_json_hash(
            {
                "entity_id": entity_id,
                "request": request.model_dump(mode="json"),
                "tenant": context.tenant_id,
                "principal": context.principal_id,
            }
        )
        offset = self._cursor.decode(page.cursor, fingerprint) if page.cursor else 0
        selected = items[offset : offset + page.limit]
        next_offset = offset + len(selected)
        next_cursor = (
            self._cursor.encode(next_offset, fingerprint) if next_offset < len(items) else None
        )
        return CursorPage[EntityRelationship](items=selected, next_cursor=next_cursor)


__all__ = ["EntityReadService", "identifier_search_token", "normalize_entity_name"]
