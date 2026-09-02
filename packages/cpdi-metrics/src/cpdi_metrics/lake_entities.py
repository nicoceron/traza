"""Lake-backed, bounded reads for the P15 entity graph projection.

P06 owns the lake connection.  This module owns only the fixed SQL needed to
read P15-controlled gold surfaces through an injected reader factory.  The
internal entity index is queried for matching, but its normalized names and
HMAC tokens never cross this service boundary.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager
from datetime import date
from difflib import SequenceMatcher
from typing import Any, Literal, Protocol

import pyarrow as pa

from cpdi_contracts import (
    ContractViolation,
    CursorPage,
    CursorPageRequest,
    EntityDetail,
    EntityFact,
    EntityIdentifierSummary,
    EntityRelationship,
    EntityRelationshipQuery,
    EntitySearchRequest,
    EntitySummary,
    EvidenceRef,
    NotFound,
    ReadContext,
    ResourceLimitExceeded,
    canonical_json_hash,
)

from .cursor import CursorCodec
from .entities import identifier_search_token, normalize_entity_name
from .models import EvidenceAuthorizer

ENTITY_READ_MAX_ROWS = 1000
ENTITY_READ_TIMEOUT_SECONDS = 15
_ALLOWED_REVIEW = frozenset({"approved", "source_asserted"})
_ALLOWED_ENTITY_TYPES = frozenset({"legal_entity", "public_body"})
_FORBIDDEN_FACT_MARKERS = frozenset(
    {"address", "bank", "birth", "contact", "email", "phone", "personal", "person"}
)

# Identifiers are all bound values.  LIMITs are fixed constants so callers
# cannot turn the read service into an arbitrary SQL executor.
_GET_ENTITY_SQL = """
SELECT entity_id, entity_type, preferred_name, status, review_status, identifier_summaries,
       evidence, names, facts, source_asset_ids, warnings, source_revision_ids, updated_at
FROM gold.entity_current
WHERE entity_id = ?
  AND entity_type IN ('legal_entity', 'public_body')
  AND review_status IN ('approved', 'source_asserted')
  AND array_length(source_revision_ids) > 0
LIMIT 1
""".strip()
_SEARCH_NAME_SQL = """
SELECT entity_id, entity_type, preferred_name, status, review_status,
       identifier_summaries, evidence, names, facts, source_asset_ids, warnings,
       source_revision_ids, updated_at, normalized_names, identifier_search_tokens
FROM gold.entity_current
WHERE entity_type IN ('legal_entity', 'public_body')
  AND review_status IN ('approved', 'source_asserted')
  AND array_length(source_revision_ids) > 0
  AND EXISTS (
      SELECT 1 FROM unnest(normalized_names) AS candidate(name)
      WHERE regexp_matches(candidate.name, ?)
  )
ORDER BY preferred_name, entity_id
LIMIT 1001
""".strip()
_SEARCH_IDENTIFIER_SQL = """
SELECT entity_id, entity_type, preferred_name, status, review_status,
       identifier_summaries, evidence, names, facts, source_asset_ids, warnings,
       source_revision_ids, updated_at, normalized_names, identifier_search_tokens
FROM gold.entity_current
WHERE entity_type IN ('legal_entity', 'public_body')
  AND review_status IN ('approved', 'source_asserted')
  AND array_length(source_revision_ids) > 0
  AND list_contains(identifier_search_tokens, ?)
ORDER BY preferred_name, entity_id
LIMIT 1001
""".strip()
_RELATIONSHIPS_SQL = """
SELECT relationship.relationship_id, relationship.relationship_type,
       relationship.source_entity_id, relationship.target_entity_id,
       relationship.valid_from, relationship.valid_to, relationship.confidence,
       relationship.review_status, relationship.evidence,
       relationship.source_revision_ids,
       endpoint.entity_id AS endpoint_entity_id,
       endpoint.preferred_name AS endpoint_preferred_name,
       endpoint.entity_type AS endpoint_entity_type,
       endpoint.review_status AS endpoint_review_status,
       endpoint.evidence AS endpoint_evidence,
       endpoint.source_revision_ids AS endpoint_source_revision_ids
FROM gold.entity_relationship AS relationship
JOIN gold.entity_current AS endpoint
  ON endpoint.entity_id = CASE
       WHEN relationship.source_entity_id = ? THEN relationship.target_entity_id
       ELSE relationship.source_entity_id
     END
 AND endpoint.entity_type IN ('legal_entity', 'public_body')
 AND endpoint.review_status IN ('approved', 'source_asserted')
 AND array_length(endpoint.source_revision_ids) > 0
WHERE relationship.review_status IN ('approved', 'source_asserted')
  AND (relationship.source_entity_id = ? OR relationship.target_entity_id = ?)
ORDER BY relationship.relationship_type, relationship.relationship_id
LIMIT 1001
""".strip()


class LakeEntityReader(Protocol):
    """P06 read capability required by this service."""

    def execute_arrow_bounded(
        self,
        sql: str,
        parameters: Sequence[object],
        *,
        timeout_seconds: float,
    ) -> pa.Table: ...


class LakeEntityReaderFactory(Protocol):
    """Factory boundary; no lake connection or cursor crosses P15."""

    def open(
        self,
        context: ReadContext,
        *,
        purpose: Literal["query", "search"],
    ) -> AbstractContextManager[LakeEntityReader]: ...


def _public_only(_context: ReadContext, evidence: EvidenceRef) -> bool:
    return evidence.access_class == "PUBLIC"


def _malformed() -> ContractViolation:
    """Return a safe error that cannot echo a lake row or identifier."""

    return ContractViolation("Entity storage row is malformed.", code="ENTITY_ROW_MALFORMED")


def _json_value(value: Any) -> Any:
    if isinstance(value, bytes):
        value = value.decode("utf-8")
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (TypeError, ValueError, json.JSONDecodeError):
            raise _malformed() from None
    return value


def _list_value(value: Any) -> list[Any]:
    value = _json_value(value)
    if not isinstance(value, (list, tuple)):
        raise _malformed()
    return list(value)


def _parse_evidence(value: Any) -> list[EvidenceRef]:
    try:
        return [EvidenceRef.model_validate(item) for item in _list_value(value)]
    except (ContractViolation, TypeError, ValueError):
        raise _malformed() from None


def _parse_entity_row(row: Mapping[str, Any], *, default_review_status: str) -> EntityDetail | None:
    review_status = row.get("review_status", default_review_status)
    if review_status not in _ALLOWED_REVIEW:
        return None
    try:
        if row["entity_type"] not in _ALLOWED_ENTITY_TYPES:
            raise _malformed()
        evidence = _parse_evidence(row["evidence"])
        identifiers = [
            EntityIdentifierSummary.model_validate(item)
            for item in _list_value(row["identifier_summaries"])
        ]
        for identifier in identifiers:
            if not identifier.value_masked.startswith("***"):
                raise _malformed()
        facts = [EntityFact.model_validate(item) for item in _list_value(row["facts"])]
        for fact in facts:
            if set(normalize_entity_name(fact.fact_type).split()).intersection(
                _FORBIDDEN_FACT_MARKERS
            ):
                raise _malformed()
        source_revision_ids = _list_value(row["source_revision_ids"])
        if not source_revision_ids or any(
            not isinstance(item, str) or not item for item in source_revision_ids
        ):
            raise _malformed()
        detail = EntityDetail(
            entity_id=str(row["entity_id"]),
            entity_type=row["entity_type"],
            preferred_name=str(row["preferred_name"]),
            status=row["status"],
            identifiers=identifiers,
            evidence=evidence,
            updated_at=row["updated_at"],
            names=_list_value(row["names"]),
            facts=facts,
            source_asset_ids=_list_value(row["source_asset_ids"]),
            warnings=_list_value(row["warnings"]),
        )
    except ContractViolation:
        raise
    except (KeyError, TypeError, ValueError):
        raise _malformed() from None
    if not detail.entity_id or not detail.preferred_name or not detail.names:
        raise _malformed()
    return detail


def _parse_relationship_row(row: Mapping[str, Any]) -> EntityRelationship | None:
    if row.get("review_status") not in _ALLOWED_REVIEW:
        return None
    try:
        return EntityRelationship(
            relationship_id=str(row["relationship_id"]),
            relationship_type=str(row["relationship_type"]),
            source_entity_id=str(row["source_entity_id"]),
            target_entity_id=str(row["target_entity_id"]),
            valid_from=row["valid_from"],
            valid_to=row["valid_to"],
            confidence=row["confidence"],
            review_status=row["review_status"],
            evidence=_parse_evidence(row["evidence"]),
        )
    except (KeyError, TypeError, ValueError, ContractViolation):
        raise _malformed() from None


def _active(start: date | None, end: date | None, as_of: date | None) -> bool:
    return as_of is None or ((start is None or start <= as_of) and (end is None or as_of <= end))


class LakeEntityReadService:
    """Bounded entity reads backed only by P15-controlled gold surfaces."""

    def __init__(
        self,
        reader_factory: LakeEntityReaderFactory,
        *,
        identifier_key: bytes,
        cursor_secret: bytes = b"cpdi-lake-entity-read-cursor-secret",
        evidence_authorizer: EvidenceAuthorizer = _public_only,
        fuzzy_threshold: float = 0.6,
        max_rows: int = ENTITY_READ_MAX_ROWS,
        timeout_seconds: float = ENTITY_READ_TIMEOUT_SECONDS,
    ) -> None:
        if len(identifier_key) < 16:
            raise ContractViolation(
                "Identifier token key is too short.", code="ENTITY_IDENTIFIER_KEY_WEAK"
            )
        if not 0 < fuzzy_threshold <= 1 or not 1 <= max_rows <= ENTITY_READ_MAX_ROWS:
            raise ContractViolation(
                "Entity read limits are invalid.", code="ENTITY_READ_LIMIT_INVALID"
            )
        if not 1 <= timeout_seconds <= 60:
            raise ContractViolation(
                "Entity read timeout is invalid.", code="ENTITY_READ_TIMEOUT_INVALID"
            )
        self._reader_factory = reader_factory
        self._identifier_key = identifier_key
        self._cursor = CursorCodec(cursor_secret)
        self._authorize = evidence_authorizer
        self._fuzzy_threshold = fuzzy_threshold
        self._max_rows = max_rows
        self._timeout_seconds = timeout_seconds
        identifier_search_token("healthcheck", "healthcheck", identifier_key)

    def _execute(
        self,
        sql: str,
        parameters: Sequence[object],
        context: ReadContext,
        *,
        purpose: Literal["query", "search"],
    ) -> list[dict[str, Any]]:
        try:
            with self._reader_factory.open(context, purpose=purpose) as reader:
                table = reader.execute_arrow_bounded(
                    sql,
                    parameters,
                    timeout_seconds=self._timeout_seconds,
                )
        except ResourceLimitExceeded:
            raise
        except Exception:
            raise ContractViolation(
                "Entity lake read failed.", code="ENTITY_LAKE_READ_FAILED"
            ) from None
        if not isinstance(table, pa.Table):
            raise ContractViolation(
                "Entity lake reader returned an invalid result.",
                code="ENTITY_READER_RESULT_INVALID",
            )
        if table.num_rows > self._max_rows:
            raise ResourceLimitExceeded(
                "Entity read exceeded its row limit.", code="ENTITY_READ_ROW_LIMIT_EXCEEDED"
            )
        return table.to_pylist()

    @staticmethod
    def _visible_detail(
        detail: EntityDetail,
        context: ReadContext,
        authorize: Callable[[ReadContext, EvidenceRef], bool],
    ) -> EntityDetail | None:
        evidence = [item for item in detail.evidence if authorize(context, item)]
        if not evidence:
            return None
        identifiers = []
        for identifier in detail.identifiers:
            visible = [item for item in identifier.evidence if authorize(context, item)]
            if visible:
                identifiers.append(identifier.model_copy(update={"evidence": visible}))
        facts = []
        for fact in detail.facts:
            visible = [item for item in fact.evidence if authorize(context, item)]
            if visible:
                facts.append(fact.model_copy(update={"evidence": visible}))
        return detail.model_copy(
            update={"evidence": evidence, "identifiers": identifiers, "facts": facts}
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

    def _paginate(
        self, items: Sequence[Any], page: CursorPageRequest, fingerprint: str
    ) -> tuple[list[Any], str | None]:
        offset = self._cursor.decode(page.cursor, fingerprint) if page.cursor else 0
        selected = list(items[offset : offset + page.limit])
        next_offset = offset + len(selected)
        next_cursor = (
            self._cursor.encode(next_offset, fingerprint) if next_offset < len(items) else None
        )
        return selected, next_cursor

    def search(
        self,
        request: EntitySearchRequest,
        page: CursorPageRequest,
        context: ReadContext,
    ) -> CursorPage[EntitySummary]:
        fingerprint = canonical_json_hash(
            {
                "request": request.model_dump(mode="json"),
                "tenant": context.tenant_id,
                "principal": context.principal_id,
            }
        )
        if request.identifier_scheme:
            scheme = request.identifier_scheme.strip().upper()
            token = identifier_search_token(scheme, request.query, self._identifier_key)
            rows = self._execute(
                _SEARCH_IDENTIFIER_SQL,
                (f"{scheme}:{token}",),
                context,
                purpose="search",
            )
        else:
            query = normalize_entity_name(request.query)
            if not query:
                selected, next_cursor = self._paginate([], page, fingerprint)
                return CursorPage[EntitySummary](items=selected, next_cursor=next_cursor)
            rows = self._execute(
                _SEARCH_NAME_SQL,
                (rf".*{re.escape(query)}.*",),
                context,
                purpose="search",
            )
        ranked: list[tuple[float, EntityDetail]] = []
        for row in rows:
            detail = _parse_entity_row(row, default_review_status="approved")
            if detail is None:
                continue
            detail = self._visible_detail(detail, context, self._authorize)
            if detail is None:
                continue
            if request.entity_types and detail.entity_type not in request.entity_types:
                continue
            if request.statuses and detail.status not in request.statuses:
                continue
            if request.identifier_scheme:
                score = 1.0
            else:
                normalized_names = _list_value(row.get("normalized_names"))
                if not normalized_names or any(
                    not isinstance(name, str) for name in normalized_names
                ):
                    raise _malformed()
                score = (
                    1.0
                    if query in normalized_names
                    else 0.9
                    if any(query in name for name in normalized_names)
                    else max(
                        SequenceMatcher(None, query, name).ratio() for name in normalized_names
                    )
                )
                if score < self._fuzzy_threshold:
                    continue
            ranked.append((score, detail))
        ranked.sort(key=lambda item: (-item[0], item[1].preferred_name, item[1].entity_id))
        selected, next_cursor = self._paginate([item[1] for item in ranked], page, fingerprint)
        return CursorPage[EntitySummary](
            items=[self._summary(item) for item in selected], next_cursor=next_cursor
        )

    def get(self, entity_id: str, context: ReadContext) -> EntityDetail:
        rows = self._execute(_GET_ENTITY_SQL, (entity_id,), context, purpose="query")
        if not rows:
            raise NotFound("Entity was not found.", code="ENTITY_NOT_FOUND")
        detail = _parse_entity_row(rows[0], default_review_status="approved")
        if detail is None:
            raise NotFound("Entity was not found.", code="ENTITY_NOT_FOUND")
        visible = self._visible_detail(detail, context, self._authorize)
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
        subject = self.get(entity_id, context)
        rows = self._execute(
            _RELATIONSHIPS_SQL,
            (entity_id, entity_id, entity_id),
            context,
            purpose="query",
        )
        visible: list[EntityRelationship] = []
        for row in rows:
            relationship = _parse_relationship_row(row)
            if relationship is None:
                continue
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
            evidence = [item for item in relationship.evidence if self._authorize(context, item)]
            if not evidence:
                continue
            other_id = relationship.target_entity_id if outgoing else relationship.source_entity_id
            try:
                endpoint_revision_ids = _list_value(row["endpoint_source_revision_ids"])
                endpoint_evidence = _parse_evidence(row["endpoint_evidence"])
                endpoint_is_visible = (
                    str(row["endpoint_entity_id"]) == other_id
                    and isinstance(row["endpoint_preferred_name"], str)
                    and bool(row["endpoint_preferred_name"].strip())
                    and row["endpoint_entity_type"] in _ALLOWED_ENTITY_TYPES
                    and row["endpoint_review_status"] in _ALLOWED_REVIEW
                    and bool(endpoint_revision_ids)
                    and all(isinstance(item, str) and bool(item) for item in endpoint_revision_ids)
                    and any(self._authorize(context, item) for item in endpoint_evidence)
                )
            except (KeyError, TypeError, ValueError, ContractViolation):
                raise _malformed() from None
            if endpoint_is_visible:
                endpoint_name = row["endpoint_preferred_name"].strip()
                visible.append(
                    relationship.model_copy(
                        update={
                            "evidence": evidence,
                            "source_entity_name": (
                                subject.preferred_name if outgoing else endpoint_name
                            ),
                            "target_entity_name": (
                                endpoint_name if outgoing else subject.preferred_name
                            ),
                        }
                    )
                )
        visible.sort(key=lambda item: (item.relationship_type, item.relationship_id))
        fingerprint = canonical_json_hash(
            {
                "entity_id": entity_id,
                "request": request.model_dump(mode="json"),
                "tenant": context.tenant_id,
                "principal": context.principal_id,
            }
        )
        selected, next_cursor = self._paginate(visible, page, fingerprint)
        return CursorPage[EntityRelationship](items=selected, next_cursor=next_cursor)


def build_entity_read_service(
    reader_factory: LakeEntityReaderFactory,
    *,
    identifier_key: bytes,
    cursor_secret: bytes = b"cpdi-lake-entity-read-cursor-secret",
    evidence_authorizer: EvidenceAuthorizer = _public_only,
    fuzzy_threshold: float = 0.6,
    max_rows: int = ENTITY_READ_MAX_ROWS,
    timeout_seconds: float = ENTITY_READ_TIMEOUT_SECONDS,
) -> LakeEntityReadService:
    """Create the P22-injectable lake-backed implementation."""

    return LakeEntityReadService(
        reader_factory,
        identifier_key=identifier_key,
        cursor_secret=cursor_secret,
        evidence_authorizer=evidence_authorizer,
        fuzzy_threshold=fuzzy_threshold,
        max_rows=max_rows,
        timeout_seconds=timeout_seconds,
    )


__all__ = [
    "ENTITY_READ_MAX_ROWS",
    "ENTITY_READ_TIMEOUT_SECONDS",
    "LakeEntityReadService",
    "LakeEntityReader",
    "LakeEntityReaderFactory",
    "build_entity_read_service",
]
