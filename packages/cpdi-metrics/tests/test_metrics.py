from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime
from pathlib import Path

import polars as pl
import pyarrow as pa
import pytest

from cpdi_contracts import (
    ColumnContract,
    ContractViolation,
    CuratedBuildContext,
    CursorPageRequest,
    EntityDetail,
    EntityRelationship,
    EntityRelationshipQuery,
    EntitySearchRequest,
    HashRef,
    LakeSnapshotRef,
    MetricDefinition,
    MetricFilters,
    MetricRequest,
    MetricVersion,
    PolicyRejected,
    QueryLimits,
    ReadContext,
    ResourceLimitExceeded,
    TableContract,
)
from cpdi_geography import DivipolaReferenceLoader, GeographyReferenceService
from cpdi_metrics import (
    METRIC_APPROVED_VIEWS,
    METRIC_TABLE_CONTRACTS,
    P15_APPROVED_VIEWS,
    CuratedModel,
    CuratedModelRegistry,
    EntityIndexRecord,
    EntityReadService,
    MetricExecutionOutput,
    MetricInputBinding,
    MetricPolicy,
    MetricRegistry,
    MetricService,
    identifier_search_token,
    normalize_entity_name,
    production_metric_catalog,
    production_metric_registry,
)

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "fixtures" / "metrics"
QUERY = ROOT / "sql" / "metrics" / "department_indicator_trend_v1.sql"
PRODUCTION_SQL = ROOT / "sql" / "metrics"
P17_QUERIES = ROOT / "fixtures" / "sql" / "production_approved_queries.json"
PRODUCTION_CATALOG_FIXTURE = FIXTURES / "production_metric_catalog.json"
IDENTIFIER_KEY = b"fixture-entity-identifier-key"
PRODUCTION_QUERY_ROLES = {
    "platform_admin",
    "data_steward",
    "analyst",
    "api_client",
    "internal_service",
}


def context(*, as_of: datetime | None = None) -> ReadContext:
    return ReadContext(
        trace_id="trace-metrics",
        principal_id="analyst",
        purpose_code="decision_support",
        as_of=as_of,
    )


def test_p15_approved_views_use_only_real_authorized_query_roles() -> None:
    assert METRIC_APPROVED_VIEWS
    candidate_views = {
        view.view_name: view
        for view in P15_APPROVED_VIEWS
        if view.view_name
        in {
            "gold.company_counterparty_match_candidates",
            "gold.entity_match_candidates",
            "gold.ofac_sanctions_match_candidates",
        }
    }
    assert set(candidate_views) == {
        "gold.company_counterparty_match_candidates",
        "gold.entity_match_candidates",
        "gold.ofac_sanctions_match_candidates",
    }
    assert all(
        set(view.allowed_roles) == PRODUCTION_QUERY_ROLES
        for view in P15_APPROVED_VIEWS
        if view.view_name not in candidate_views
    )
    assert all(
        set(view.allowed_roles) == PRODUCTION_QUERY_ROLES - {"api_client"}
        for view in candidate_views.values()
    )


def geography_service() -> GeographyReferenceService:
    loader = DivipolaReferenceLoader()
    root = ROOT / "fixtures" / "geography"
    old = loader.load_json(root / "divipola-2020.json")
    current = loader.load_json(root / "divipola-2025.json")
    return GeographyReferenceService(
        [old.version, current.version],
        [*old.units, *current.units],
        identifiers=[*old.identifiers, *current.identifiers],
    )


def metric_fixture() -> dict:
    return json.loads((FIXTURES / "department-demand-index.json").read_text())


def metric_parts(
    *,
    policy_update: dict | None = None,
    version_update: dict | None = None,
):
    payload = metric_fixture()
    definition = MetricDefinition.model_validate(payload["definition"])
    version_data = {**payload["version"], **(version_update or {})}
    version = MetricVersion.model_validate(version_data)
    policy_data = {**payload["policy"], **(policy_update or {})}
    policy = MetricPolicy(
        approval_status=policy_data["approval_status"],
        normalized_query=QUERY.read_text(),
        result_columns=tuple(
            ColumnContract.model_validate(item) for item in policy_data["result_columns"]
        ),
        limits=QueryLimits.model_validate(policy_data["limits"]),
        comparability_group=policy_data["comparability_group"],
        period_semantics=policy_data["period_semantics"],
        unit=policy_data["unit"],
        support_count_column=policy_data["support_count_column"],
        suppression_threshold=policy_data["suppression_threshold"],
        suppressed_value_columns=tuple(policy_data["suppressed_value_columns"]),
        quality_policy=policy_data["quality_policy"],
    )
    return definition, version, policy


def registry(*, policy_update: dict | None = None, version_update: dict | None = None):
    definition, version, policy = metric_parts(
        policy_update=policy_update, version_update=version_update
    )
    return MetricRegistry([definition], [version], {str(version.metric_version_id): policy})


def snapshot(table_name: str = "gold.approved_department_indicator_source") -> LakeSnapshotRef:
    return LakeSnapshotRef(
        table_name=table_name,
        snapshot_id="snapshot-demand-2025",
        schema_hash=HashRef(hex_digest="4" * 64),
        row_count=2,
        committed_at=datetime(2026, 8, 27, tzinfo=UTC),
    )


class FixtureInputs:
    def __init__(
        self,
        *,
        table_name: str = "gold.approved_department_indicator_source",
        quality_statuses: tuple[str, ...] = ("pass",),
        geography_version_id: str | None = "divipola-2025",
        source_contract_ids: tuple[str, ...] = (),
    ) -> None:
        self.table_name = table_name
        self.quality_statuses = quality_statuses
        self.geography_version_id = geography_version_id
        self.source_contract_ids = source_contract_ids
        self.calls = 0

    def __call__(self, version, parameters, as_of) -> MetricInputBinding:
        del version, parameters, as_of
        self.calls += 1
        return MetricInputBinding(
            source_snapshots=(snapshot(self.table_name),),
            source_revision_ids=("revision-demand-2025",),
            geography_version_id=self.geography_version_id,
            source_contract_ids=self.source_contract_ids,
            quality_statuses=self.quality_statuses,
        )


class FixtureExecutor:
    def __init__(self, rows: list[dict] | None = None) -> None:
        self.rows = metric_fixture()["rows"] if rows is None else rows
        self.calls: list[tuple[MetricPolicy, dict, MetricInputBinding]] = []

    def __call__(self, policy, parameters, inputs) -> MetricExecutionOutput:
        self.calls.append((policy, dict(parameters), inputs))
        table = pa.Table.from_pylist(self.rows)
        if not self.rows:
            table = pa.Table.from_pylist(metric_fixture()["rows"]).slice(0, 0)
        return MetricExecutionOutput(
            query_execution_id=f"query-execution-{len(self.calls)}",
            table=table,
            evidence=(),
            bytes_processed=2048,
        )


def request(**updates) -> MetricRequest:
    parameters = {
        "geography_version_id": "divipola-2025",
        "period_start": "2025-01-01",
        "period_end": "2025-12-31",
    }
    parameters.update(updates.pop("parameters", {}))
    return MetricRequest(
        metric_version_id="metric-department-demand-v1",
        parameters=parameters,
        as_of=updates.pop("as_of", datetime(2026, 1, 1, tzinfo=UTC)),
        **updates,
    )


def service(
    *,
    metric_registry: MetricRegistry | None = None,
    inputs: FixtureInputs | None = None,
    executor: FixtureExecutor | None = None,
    sink=None,
) -> tuple[MetricService, FixtureInputs, FixtureExecutor]:
    input_resolver = inputs or FixtureInputs()
    query_executor = executor or FixtureExecutor()
    return (
        MetricService(
            metric_registry or registry(),
            input_resolver,
            query_executor,
            geographies=geography_service(),
            observation_sink=sink,
        ),
        input_resolver,
        query_executor,
    )


def entity_parts():
    payload = json.loads((FIXTURES / "entities.json").read_text())
    records = []
    raw_ids = {"entity-acme-1": "900123456", "entity-acme-2": "900123457"}
    for item in payload["entities"]:
        detail = EntityDetail.model_validate(item)
        names = tuple(
            sorted({normalize_entity_name(name) for name in [detail.preferred_name, *detail.names]})
        )
        tokens = {}
        if detail.entity_id in raw_ids:
            tokens["NIT"] = (
                identifier_search_token("NIT", raw_ids[detail.entity_id], IDENTIFIER_KEY),
            )
        records.append(
            EntityIndexRecord(detail=detail, normalized_names=names, identifier_tokens=tokens)
        )
    relationships = [EntityRelationship.model_validate(item) for item in payload["relationships"]]
    return records, relationships


def entity_service(**kwargs) -> EntityReadService:
    records, relationships = entity_parts()
    return EntityReadService(
        records,
        relationships,
        identifier_key=IDENTIFIER_KEY,
        **kwargs,
    )


def test_contracts_and_approved_views_are_p15_owned_and_evidence_bearing() -> None:
    assert len(METRIC_TABLE_CONTRACTS) == 14
    assert {item.owner_package_id for item in METRIC_TABLE_CONTRACTS} == {"P15"}
    assert {item.view_name for item in METRIC_APPROVED_VIEWS} == {
        "gold.entity_current",
        "gold.entity_relationship",
        "gold.metric_observation",
        "gold.quality_profiles",
    }
    assert all(item.view_name.startswith("gold.") for item in METRIC_APPROVED_VIEWS)
    assert all(item.evidence_columns for item in METRIC_APPROVED_VIEWS)


def test_registry_is_deterministic_and_resolves_current_version() -> None:
    first, second = registry(), registry()
    assert first.registry_hash() == second.registry_hash()
    definition = first.get_definition("department_demand_index")
    assert first.get_version(definition.current_version_id).version == 1


def test_registry_rejects_query_hash_mismatch() -> None:
    with pytest.raises(ContractViolation, match="hash"):
        registry(version_update={"query_hash": {"hex_digest": "0" * 64}})


def test_registry_rejects_unapproved_current_version() -> None:
    with pytest.raises(ContractViolation, match="must be approved"):
        registry(policy_update={"approval_status": "draft"})


def test_registry_requires_closed_parameter_schema() -> None:
    payload = metric_fixture()["version"]["parameter_schema"]
    with pytest.raises(ContractViolation, match="closed object"):
        registry(version_update={"parameter_schema": {**payload, "additionalProperties": True}})


def test_registry_list_filters_dimensions_and_paginates() -> None:
    result = registry().list(
        MetricFilters(query="demanda", dimensions=["geography"]),
        CursorPageRequest(limit=1),
    )
    assert [item.metric_code for item in result.items] == ["department_demand_index"]


def test_metric_plan_pins_query_parameters_inputs_geography_and_limits() -> None:
    metric_service, inputs, _ = service()
    plan = metric_service.plan(request(), context())
    assert plan.approved_query_id == "department_indicator_trend_v1"
    assert plan.query_hash.hex_digest == metric_fixture()["version"]["query_hash"]["hex_digest"]
    assert plan.source_revision_ids == ["revision-demand-2025"]
    assert plan.geography_version_id == "divipola-2025"
    assert plan.limits.max_rows == 1000
    assert inputs.calls == 1


def test_metric_run_resolves_inputs_once_and_binds_parameters_separately() -> None:
    metric_service, inputs, executor = service()
    result = metric_service.run(request(), context())
    assert inputs.calls == 1
    assert executor.calls[0][1]["period_start"] == "2025-01-01"
    assert result.rows[0]["value_double"] == 108.25


def test_unknown_missing_malformed_and_injected_parameters_are_rejected() -> None:
    metric_service, _, _ = service()
    with pytest.raises(ContractViolation, match="undeclared"):
        metric_service.plan(request(parameters={"evil": "DROP TABLE x"}), context())
    missing = request().model_copy(update={"parameters": {"geography_version_id": "divipola-2025"}})
    with pytest.raises(ContractViolation, match="missing required"):
        metric_service.plan(missing, context())
    with pytest.raises(ContractViolation, match="invalid shape"):
        metric_service.plan(request(parameters={"geography_version_id": "x' OR 1=1 --"}), context())


def test_metric_period_and_effective_version_are_enforced() -> None:
    metric_service, _, _ = service()
    with pytest.raises(ContractViolation, match="after"):
        metric_service.plan(
            request(parameters={"period_start": "2025-12-31", "period_end": "2025-01-01"}),
            context(),
        )
    with pytest.raises(PolicyRejected, match="effective period"):
        metric_service.plan(request(as_of=datetime(2024, 1, 1, tzinfo=UTC)), context())


def test_metric_rejects_missing_source_dependency_unpinned_geography_and_bad_quality() -> None:
    missing_dep, _, _ = service(inputs=FixtureInputs(table_name="gold.other"))
    with pytest.raises(ContractViolation, match="omits"):
        missing_dep.plan(request(), context())
    no_geo, _, _ = service(inputs=FixtureInputs(geography_version_id=None))
    with pytest.raises(ContractViolation, match="geography version"):
        no_geo.plan(request(), context())
    failed, _, _ = service(inputs=FixtureInputs(quality_statuses=("fail",)))
    with pytest.raises(PolicyRejected, match="quality"):
        failed.plan(request(), context())


def test_metric_binds_contract_dependency_to_its_physical_gold_snapshot() -> None:
    metric_registry = registry(version_update={"source_dependencies": ["cpdi.curated.fixture.v1"]})
    metric_service, _, _ = service(
        metric_registry=metric_registry,
        inputs=FixtureInputs(
            table_name="gold.curated_fixture_observations",
            source_contract_ids=("cpdi.curated.fixture.v1",),
        ),
    )
    assert metric_service.plan(request(), context()).source_revision_ids == ["revision-demand-2025"]

    invalid, _, _ = service(
        metric_registry=metric_registry,
        inputs=FixtureInputs(
            table_name="gold.curated_fixture_observations",
            source_contract_ids=("cpdi.curated.fixture.v1", "cpdi.curated.extra.v1"),
        ),
    )
    with pytest.raises(ContractViolation, match="bindings are invalid"):
        invalid.plan(request(), context())


def test_metric_result_is_deterministic_and_evidence_complete() -> None:
    metric_service, _, _ = service()
    first = metric_service.run(request(), context())
    second = metric_service.run(request(), context())
    assert first.query_execution_id != second.query_execution_id
    assert first.result_hash == second.result_hash
    assert {item.evidence_type for item in first.evidence} == {
        "query_execution",
        "source_revision",
    }


def test_suppression_nulls_value_without_fabricating_zero() -> None:
    result = service()[0].run(request(), context())
    assert result.rows[1]["value_double"] is None
    assert result.rows[1]["estimate_status"] == "suppressed"
    assert "SUPPRESSED_ROWS:1" in result.warnings


def test_empty_coverage_is_explicitly_not_available() -> None:
    metric_service, _, _ = service(executor=FixtureExecutor(rows=[]))
    result = metric_service.run(request(), context())
    assert result.rows == []
    assert "NOT_AVAILABLE_FOR_REQUESTED_COVERAGE" in result.warnings


def test_observation_sink_receives_provenance_and_result_hash() -> None:
    observations = []
    metric_service, _, _ = service(sink=lambda rows: observations.extend(rows))
    result = metric_service.run(request(), context())
    assert len(observations) == 2
    assert observations[0].source_revision_ids == ("revision-demand-2025",)
    assert observations[0].query_result_hash == result.result_hash.hex_digest
    assert observations[1].value is None


def test_metric_result_row_limit_and_unit_contract_are_enforced() -> None:
    limited_registry = registry(
        policy_update={
            "limits": {
                "max_rows": 1,
                "max_result_bytes": 5000000,
                "timeout_seconds": 15,
                "max_threads": 1,
                "memory_limit_mb": 256,
            }
        }
    )
    limited, _, _ = service(metric_registry=limited_registry)
    with pytest.raises(ResourceLimitExceeded, match="row limit"):
        limited.run(request(), context())
    rows = metric_fixture()["rows"][:1]
    rows[0]["unit"] = "percent"
    wrong_unit, _, _ = service(executor=FixtureExecutor(rows=rows))
    with pytest.raises(ContractViolation, match="unit"):
        wrong_unit.run(request(), context())


def test_similar_entity_names_with_distinct_ids_are_not_merged() -> None:
    results = entity_service().search(
        EntitySearchRequest(query="ACME Colombia"), CursorPageRequest(), context()
    )
    assert {item.entity_id for item in results.items} == {"entity-acme-1", "entity-acme-2"}


def test_exact_identifier_search_uses_keyed_token_and_returns_mask_only() -> None:
    results = entity_service().search(
        EntitySearchRequest(query="900123456", identifier_scheme="NIT"),
        CursorPageRequest(),
        context(),
    )
    assert [item.entity_id for item in results.items] == ["entity-acme-1"]
    assert results.items[0].identifiers[0].value_masked == "***3456"
    assert "900123456" not in results.items[0].model_dump_json()


def test_accent_alias_and_abbreviation_search_are_deterministic() -> None:
    ministry = entity_service().search(
        EntitySearchRequest(query="MinCIT"), CursorPageRequest(), context()
    )
    assert ministry.items[0].entity_id == "entity-ministry"
    assert normalize_entity_name("Comercío—Industria") == "comercio industria"


def test_entity_detail_and_relationships_are_evidence_backed() -> None:
    read = entity_service()
    detail = read.get("entity-acme-1", context())
    assert detail.facts[0].evidence[0].source_revision_id == "revision-rues-1"
    edges = read.relationships(
        "entity-acme-1",
        EntityRelationshipQuery(direction="outgoing", as_of=date(2025, 6, 1)),
        CursorPageRequest(),
        context(),
    )
    assert [item.relationship_id for item in edges.items] == ["relationship-acme-ministry"]
    assert edges.items[0].evidence[0].source_revision_id == "revision-secop-contract-1"


def test_proposed_or_out_of_period_relationships_are_hidden() -> None:
    read = entity_service()
    proposed = read.relationships(
        "entity-acme-2",
        EntityRelationshipQuery(),
        CursorPageRequest(),
        context(),
    )
    assert proposed.items == []
    expired = read.relationships(
        "entity-acme-1",
        EntityRelationshipQuery(as_of=date(2026, 1, 1)),
        CursorPageRequest(),
        context(),
    )
    assert expired.items == []


def test_inaccessible_entity_evidence_does_not_leak_object_existence() -> None:
    records, relationships = entity_parts()
    denied = EntityReadService(
        records,
        relationships,
        identifier_key=IDENTIFIER_KEY,
        evidence_authorizer=lambda _context, _evidence: False,
    )
    assert (
        denied.search(EntitySearchRequest(query="ACME"), CursorPageRequest(), context()).items == []
    )
    with pytest.raises(Exception, match="not found"):
        denied.get("entity-acme-1", context())


def test_natural_person_entities_require_explicit_policy_enablement() -> None:
    records, _ = entity_parts()
    person_detail = records[0].detail.model_copy(
        update={"entity_id": "person-1", "entity_type": "person"}
    )
    person = EntityIndexRecord(
        detail=person_detail,
        normalized_names=records[0].normalized_names,
        identifier_tokens={},
    )
    with pytest.raises(ContractViolation, match="policy-enabled"):
        EntityReadService([person], [], identifier_key=IDENTIFIER_KEY)


def simple_contract() -> TableContract:
    return TableContract(
        contract_id="cpdi.curated.fixture.v1",
        contract_version="1.0",
        zone="gold",
        table_name="curated_fixture",
        owner_package_id="P15",
        columns=[
            ColumnContract(name="id", logical_type="integer", nullable=False, description="ID"),
            ColumnContract(
                name="value", logical_type="integer", nullable=False, description="Value"
            ),
        ],
        key_columns=["id"],
        partition_columns=[],
        write_mode="replace_snapshot",
        source_dependencies=["silver.fixture"],
        quality_rule_ids=["curated.fixture"],
    )


def build_context(contract: TableContract) -> CuratedBuildContext:
    return CuratedBuildContext(
        model_id="fixture-model",
        model_version="1.0.0",
        source_snapshots=[snapshot("silver.fixture")],
        source_revision_ids=["revision-fixture"],
        target_contract=contract,
        pipeline_run_id="pipeline-curated",
    )


def curated_model(*, wrong_schema: bool = False) -> CuratedModel:
    contract = simple_contract()

    def loader(_context):
        return {"source": pl.DataFrame({"id": range(2001), "raw": range(2001)}).lazy()}

    def transform(frames, _context):
        result = frames["source"].select(pl.col("id"), pl.col("raw").alias("value"))
        return result.rename({"value": "wrong"}) if wrong_schema else result

    return CuratedModel(
        model_id="fixture-model",
        version="1.0.0",
        output_contract=contract,
        source_loader=loader,
        transform=transform,
        batch_rows=1000,
    )


def test_curated_model_streams_versioned_parsed_batches_with_lineage() -> None:
    model = curated_model()
    batches = list(model.build(build_context(model.output_contract)))
    assert [item.batch.num_rows for item in batches] == [1000, 1000, 1]
    assert all(item.contract == model.output_contract for item in batches)
    assert batches[0].lineage.source_revision_id == "revision-fixture"
    assert batches[-1].lineage.source_row_end == 2001


def test_curated_model_rejects_context_and_schema_drift() -> None:
    model = curated_model()
    bad_context = build_context(model.output_contract).model_copy(update={"model_version": "2.0.0"})
    with pytest.raises(ContractViolation, match="another model"):
        list(model.build(bad_context))
    wrong = curated_model(wrong_schema=True)
    with pytest.raises(ContractViolation, match="columns"):
        list(wrong.build(build_context(wrong.output_contract)))


def test_curated_registry_is_immutable_deterministic_and_version_addressable() -> None:
    model = curated_model()
    registry_one = CuratedModelRegistry([model])
    registry_two = CuratedModelRegistry([model])
    assert registry_one.get("fixture-model", "1.0.0") is model
    assert registry_one.registry_hash() == registry_two.registry_hash()
    assert registry_one.list() == (model,)


def test_production_metric_catalog_covers_all_p17_domains() -> None:
    catalog = production_metric_catalog()
    fixture = json.loads(P17_QUERIES.read_text())
    catalog_fixture = json.loads(PRODUCTION_CATALOG_FIXTURE.read_text())
    expected = {item["metric_code"]: item for item in catalog_fixture["metrics"]}
    p17_ids = {item["approved_query_id"] for item in fixture["queries"]}
    expected_metric_query_ids = {item["approved_query_id"] for item in expected.values()}
    assert len(catalog.definitions) == len(catalog.versions) == len(catalog.policies) == 9
    assert {item.approved_query_id for item in catalog.versions} == expected_metric_query_ids
    assert expected_metric_query_ids <= p17_ids
    assert len({item.metric_code for item in catalog.definitions}) == 9
    assert len({item.metric_version_id for item in catalog.versions}) == 9
    assert {item.policy_id for item in catalog.policies.values()} == {
        f"policy-{item.metric_code.replace('_', '-')}-v1" for item in catalog.definitions
    }
    assert all(item.availability_status == "source_pending" for item in catalog.policies.values())
    assert all(item.availability_reason for item in catalog.policies.values())
    for definition in catalog.definitions:
        version = catalog.registry().get_version(definition.current_version_id)
        policy = catalog.policies[str(version.metric_version_id)]
        expected_row = expected[definition.metric_code]
        assert definition.current_version_id == expected_row["metric_version_id"]
        assert version.approved_query_id == expected_row["approved_query_id"]
        assert policy.policy_id == expected_row["policy_id"]
        assert definition.unit == expected_row["unit"]
        assert version.geography_scheme == expected_row["geography_scheme"]


def test_production_catalog_sql_and_parameters_match_p17_without_raw_access() -> None:
    catalog = production_metric_catalog()
    p17 = json.loads(P17_QUERIES.read_text())
    query_rows = {item["approved_query_id"]: item for item in p17["queries"]}
    expected_parameters = {item["name"]: item["type"] for item in p17["common_parameter_schema"]}
    expected_columns = p17["result_columns"]
    for version in catalog.versions:
        policy = catalog.policies[str(version.metric_version_id)]
        query = query_rows[version.approved_query_id]
        sql_path = PRODUCTION_SQL / f"{version.approved_query_id}.sql"
        sql = sql_path.read_text().strip()
        assert sql == policy.normalized_query
        assert query["view_name"] in sql
        assert sql.casefold().startswith("select ")
        assert "gold." in sql.casefold()
        assert not any(token in sql.casefold() for token in ("raw", "bronze", " join ", " case "))
        assert not any(token in sql.casefold() for token in ("*", " limit ", " offset "))
        assert [item.name for item in policy.result_columns] == expected_columns
        assert {
            name: value["type"] for name, value in version.parameter_schema["properties"].items()
        } == expected_parameters
        assert version.parameter_schema["additionalProperties"] is False
        assert version.query_hash.hex_digest == hashlib.sha256(sql.encode()).hexdigest()
        assert policy.limits.max_rows == 1000
        assert policy.limits.max_result_bytes == 1_000_000
        assert policy.limits.timeout_seconds == 15
        assert policy.limits.max_threads == 2
        assert policy.limits.memory_limit_mb == 1024
        assert policy.personal_row_policy == "reject"
        assert not any(
            name.casefold() in {"email", "phone", "address", "cedula", "birth"}
            for name in (item.name for item in policy.result_columns)
        )


def test_production_metric_registry_is_repeatable_and_pending_source_is_not_executable() -> None:
    first = production_metric_registry()
    second = production_metric_registry()
    assert first.registry_hash() == second.registry_hash()
    for definition in first.list(MetricFilters(), CursorPageRequest(limit=20)).items:
        version = first.get_version(definition.current_version_id)
        assert first.get_policy(version.metric_version_id).approval_status == "approved"
        assert first.get_policy(version.metric_version_id).availability_status == "source_pending"


def test_metric_service_rejects_production_metric_until_gold_snapshot_is_promoted() -> None:
    catalog = production_metric_catalog()

    def resolver(*_args):
        raise AssertionError("source resolver must not run for a source-pending metric")

    def executor(*_args):
        raise AssertionError("executor must not run for a source-pending metric")

    metric_service = MetricService(
        catalog.registry(), resolver, executor, geographies=geography_service()
    )
    production_request = MetricRequest(
        metric_version_id="metric-departmental-gdp-activity-v1",
        parameters={
            "geography_version_id": "divipola-2025",
            "geography_code": "11001",
            "period_start": "2025-01-01",
            "period_end": "2025-12-31",
            "unit": "COP_millions",
            "source_revision_id": "revision-gdp-2025",
        },
    )
    with pytest.raises(PolicyRejected, match="not available"):
        metric_service.plan(production_request, context())
