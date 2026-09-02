from __future__ import annotations

import re
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

import pyarrow as pa
import pytest

from cpdi_contracts import (
    ContractViolation,
    CursorPageRequest,
    EntityRelationshipQuery,
    EntitySearchRequest,
    ReadContext,
    ResourceLimitExceeded,
)
from cpdi_metrics import (
    EntityAssertion,
    EntityGraphProjection,
    RelationshipAssertion,
    build_entity_read_service,
    identifier_search_token,
    project_entity_graph,
)
from cpdi_metrics.lake_entities import (
    _GET_ENTITY_SQL,
    _RELATIONSHIPS_SQL,
    _SEARCH_IDENTIFIER_SQL,
    _SEARCH_NAME_SQL,
)

KEY = b"lake-entity-test-key-32-bytes-long"
NOW = datetime(2026, 8, 27, 12, 0, tzinfo=UTC)
CONTEXT = ReadContext(trace_id="lake-entity-test", principal_id="analyst", tenant_id="tenant")


def test_entity_queries_use_duckdb_list_length_not_map_cardinality() -> None:
    for sql in (_GET_ENTITY_SQL, _SEARCH_NAME_SQL, _SEARCH_IDENTIFIER_SQL, _RELATIONSHIPS_SQL):
        assert "array_length(" in sql
        assert "source_revision_ids" in sql
        assert "cardinality(" not in sql


class FakeReader:
    def __init__(self, owner: FakeReaderFactory) -> None:
        self.owner = owner

    def execute_arrow_bounded(
        self,
        sql: str,
        parameters: list[object] | tuple[object, ...],
        *,
        timeout_seconds: float,
    ) -> pa.Table:
        self.owner.calls.append((sql, tuple(parameters), timeout_seconds))
        if "gold.entity_relationship" in sql:
            rows = self.owner.relationship_rows
        elif "gold.entity_current" in sql:
            rows = self.owner.entity_rows
        else:
            raise AssertionError("uncontrolled P15 table in query")
        if "gold.entity_relationship" in sql:
            entity_id = parameters[0]
            joined_rows = []
            entities = {row["entity_id"]: row for row in self.owner.entity_rows}
            for row in rows:
                if entity_id not in {row["source_entity_id"], row["target_entity_id"]}:
                    continue
                other_id = (
                    row["target_entity_id"]
                    if row["source_entity_id"] == entity_id
                    else row["source_entity_id"]
                )
                endpoint = entities.get(other_id)
                if endpoint is None:
                    continue
                joined_rows.append(
                    {
                        **row,
                        "endpoint_entity_id": endpoint["entity_id"],
                        "endpoint_preferred_name": endpoint["preferred_name"],
                        "endpoint_entity_type": endpoint["entity_type"],
                        "endpoint_review_status": endpoint["review_status"],
                        "endpoint_evidence": endpoint["evidence"],
                        "endpoint_source_revision_ids": endpoint["source_revision_ids"],
                    }
                )
            rows = joined_rows
        elif "entity_id = ?" in sql:
            rows = [row for row in rows if row["entity_id"] == parameters[0]]
        elif "list_contains(identifier_search_tokens" in sql:
            rows = [row for row in rows if parameters[0] in row["identifier_search_tokens"]]
        elif "regexp_matches" in sql:
            pattern = re.compile(str(parameters[0]))
            rows = [
                row for row in rows if any(pattern.search(name) for name in row["normalized_names"])
            ]
        return pa.Table.from_pylist(rows)


class FakeReaderFactory:
    def __init__(self, projection: EntityGraphProjection) -> None:
        self.entity_rows = list(projection.entity_rows())
        self.profile_rows = [
            {
                key: value
                for key, value in row.items()
                if key
                not in {
                    "review_status",
                    "normalized_names",
                    "identifier_search_tokens",
                }
            }
            for row in self.entity_rows
        ]
        self.relationship_rows = list(projection.relationship_rows())
        self.calls: list[tuple[str, tuple[object, ...], float]] = []
        self.opened: list[tuple[str, str]] = []

    @contextmanager
    def open(self, context: ReadContext, *, purpose: str):
        self.opened.append((context.trace_id, purpose))
        yield FakeReader(self)


def _assertion(
    nit: str,
    name: str,
    *,
    entity_type: str = "legal_entity",
    evidence_id: str,
) -> EntityAssertion:
    return EntityAssertion(
        source_system_id="rues-public-lookup",
        source_asset_id=f"asset-{evidence_id}",
        source_revision_id=f"revision-{evidence_id}",
        evidence_id=evidence_id,
        evidence_label="Public registry revision",
        entity_type=entity_type,
        identifier_scheme="NIT",
        identifier_value=nit,
        preferred_name=name,
        observed_at=NOW,
        status="active",
        alternate_names=(name.split(" S.A.")[0],),
    )


def projection() -> EntityGraphProjection:
    first = _assertion("900123456", "ACME Colombia S.A.S.", evidence_id="evidence-acme")
    third = _assertion("900123457", "ACME Logistics S.A.S.", evidence_id="evidence-acme-logistics")
    second = _assertion(
        "899999001",
        "Ministerio de Comercio",
        entity_type="public_body",
        evidence_id="evidence-ministry",
    )
    return project_entity_graph(
        [first, second, third],
        [
            RelationshipAssertion(
                source_scheme="NIT",
                source_value="900123456",
                target_scheme="NIT",
                target_value="899999001",
                relationship_type="contracted_with",
                source_asset_id="asset-contract",
                source_revision_id="revision-contract",
                evidence_id="evidence-contract",
                evidence_label="Public contract award",
                review_status="source_asserted",
            )
        ],
        identifier_key=KEY,
    )


def service(**kwargs: Any):
    return build_entity_read_service(FakeReaderFactory(projection()), identifier_key=KEY, **kwargs)


def test_injected_reader_is_used_for_controlled_get_and_sql_is_parameterized() -> None:
    factory = FakeReaderFactory(projection())
    read_service = build_entity_read_service(factory, identifier_key=KEY)
    entity_id = next(
        item.detail.entity_id
        for item in projection().records
        if item.detail.preferred_name == "ACME Colombia S.A.S."
    )

    detail = read_service.get(entity_id, CONTEXT)

    assert detail.preferred_name == "ACME Colombia S.A.S."
    assert factory.opened == [("lake-entity-test", "query")]
    sql, parameters, timeout = factory.calls[0]
    assert "gold.entity_current" in sql
    assert "identifier_search_tokens" not in sql
    assert "normalized_names" not in sql
    assert "entity_id = ?" in sql
    assert parameters == (entity_id,)
    assert str(entity_id) not in sql
    assert timeout == 15


def test_identifier_search_uses_hmac_parameter_and_never_exposes_plain_identifier() -> None:
    factory = FakeReaderFactory(projection())
    read_service = build_entity_read_service(factory, identifier_key=KEY)

    result = read_service.search(
        EntitySearchRequest(query="900123456", identifier_scheme="NIT"),
        CursorPageRequest(limit=10),
        CONTEXT,
    )

    token = identifier_search_token("NIT", "900123456", KEY)
    assert len(result.items) == 1
    assert "900123456" not in result.model_dump_json()
    sql, parameters, _timeout = factory.calls[0]
    assert "gold.entity_current" in sql
    assert "900123456" not in sql
    assert parameters == (f"NIT:{token}",)
    assert "900123456" not in repr(parameters)


def test_name_search_paginates_without_merging_similar_names() -> None:
    factory = FakeReaderFactory(projection())
    read_service = build_entity_read_service(factory, identifier_key=KEY)

    first_page = read_service.search(
        EntitySearchRequest(query="acme"), CursorPageRequest(limit=1), CONTEXT
    )
    second_page = (
        read_service.search(
            EntitySearchRequest(query="acme"),
            CursorPageRequest(limit=1, cursor=first_page.next_cursor),
            CONTEXT,
        )
        if first_page.next_cursor
        else None
    )

    assert first_page.items[0].preferred_name == "ACME Colombia S.A.S."
    assert second_page is not None
    assert second_page.items[0].preferred_name == "ACME Logistics S.A.S."
    assert first_page.items[0].entity_id != second_page.items[0].entity_id


def test_relationships_require_visible_endpoint_and_return_evidence() -> None:
    factory = FakeReaderFactory(projection())
    read_service = build_entity_read_service(factory, identifier_key=KEY)
    entity_id = next(
        item.detail.entity_id
        for item in projection().records
        if item.detail.preferred_name == "ACME Colombia S.A.S."
    )

    result = read_service.relationships(
        entity_id,
        EntityRelationshipQuery(direction="outgoing"),
        CursorPageRequest(),
        CONTEXT,
    )

    assert len(result.items) == 1
    assert result.items[0].relationship_type == "CONTRACTED_WITH"
    assert result.items[0].source_entity_name == "ACME Colombia S.A.S."
    assert result.items[0].target_entity_name == "Ministerio de Comercio"
    assert result.items[0].evidence[0].source_revision_id == "revision-contract"
    assert [purpose for _trace_id, purpose in factory.opened] == ["query", "query"]
    assert len(factory.calls) == 2
    relationship_sql, parameters, _timeout = factory.calls[1]
    assert "JOIN gold.entity_current AS endpoint" in relationship_sql
    assert "endpoint_preferred_name" in relationship_sql
    assert "endpoint_evidence" in relationship_sql
    assert parameters == (entity_id, entity_id, entity_id)


def test_relationship_evidence_authorizer_can_hide_source_asserted_edge() -> None:
    factory = FakeReaderFactory(projection())
    read_service = build_entity_read_service(
        factory,
        identifier_key=KEY,
        evidence_authorizer=lambda _context, evidence: evidence.evidence_id != "evidence-contract",
    )
    entity_id = next(
        item.detail.entity_id
        for item in projection().records
        if item.detail.preferred_name == "ACME Colombia S.A.S."
    )

    result = read_service.relationships(
        entity_id,
        EntityRelationshipQuery(),
        CursorPageRequest(),
        CONTEXT,
    )

    assert result.items == []


def test_malformed_rows_fail_without_echoing_row_contents() -> None:
    factory = FakeReaderFactory(projection())
    factory.entity_rows[0]["evidence"] = "not-json-with-no-row-echo"
    read_service = build_entity_read_service(factory, identifier_key=KEY)
    entity_id = projection().records[0].detail.entity_id

    with pytest.raises(ContractViolation) as error:
        read_service.get(entity_id, CONTEXT)

    assert error.value.to_error_detail().code == "ENTITY_ROW_MALFORMED"
    assert "not-json" not in str(error.value)


def test_result_limit_and_cursor_integrity_are_enforced() -> None:
    factory = FakeReaderFactory(projection())
    factory.entity_rows = factory.entity_rows * 501
    read_service = build_entity_read_service(factory, identifier_key=KEY)
    with pytest.raises(ResourceLimitExceeded, match="row limit"):
        read_service.search(EntitySearchRequest(query="acme"), CursorPageRequest(), CONTEXT)

    normal = service()
    first = normal.search(EntitySearchRequest(query="acme"), CursorPageRequest(limit=1), CONTEXT)
    assert first.next_cursor is not None
    with pytest.raises(ContractViolation, match="Cursor"):
        normal.search(
            EntitySearchRequest(query="acme"),
            CursorPageRequest(cursor="tampered"),
            CONTEXT,
        )
