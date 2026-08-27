"""Gold contracts and the only P15 views exposed to safe analytical query."""

from cpdi_contracts import ApprovedView, ColumnContract, TableContract


def column(
    name: str,
    logical_type: str,
    description: str,
    *,
    nullable: bool = False,
    privacy_class: str = "PUBLIC",
) -> ColumnContract:
    return ColumnContract(
        name=name,
        logical_type=logical_type,
        nullable=nullable,
        description=description,
        privacy_class=privacy_class,
    )


ENTITY_COLUMNS = [
    column("entity_id", "string", "Stable entity ID."),
    column("entity_type", "string", "Legal entity, public body, person, or other type."),
    column("preferred_name", "string", "Reviewed preferred name."),
    column("status", "string", "Active, inactive, merged, or review state."),
    column("identifier_summaries", "json", "Masked identifiers only."),
    column("source_revision_ids", "list<string>", "Evidence source revisions."),
    column("updated_at", "timestamp", "Projection update time."),
]

RELATIONSHIP_COLUMNS = [
    column("relationship_id", "string", "Stable relationship ID."),
    column("relationship_type", "string", "Typed edge predicate."),
    column("source_entity_id", "string", "Source entity ID."),
    column("target_entity_id", "string", "Target entity ID."),
    column("valid_from", "date", "Inclusive effective start.", nullable=True),
    column("valid_to", "date", "Inclusive effective end.", nullable=True),
    column("confidence", "float", "Source/review confidence.", nullable=True),
    column("review_status", "string", "Review state."),
    column("source_revision_ids", "list<string>", "Evidence source revisions."),
]

METRIC_OBSERVATION_COLUMNS = [
    column("metric_version_id", "string", "Immutable metric version."),
    column("geography_version_id", "string", "Effective geography version.", nullable=True),
    column("entity_id", "string", "Optional subject entity.", nullable=True),
    column("observation_start", "date", "Observation period start.", nullable=True),
    column("observation_end", "date", "Observation period end.", nullable=True),
    column("value_decimal", "decimal(38,12)", "Exact numeric result.", nullable=True),
    column("value_double", "float", "Floating estimate.", nullable=True),
    column("value_text", "string", "Categorical/text result.", nullable=True),
    column("unit", "string", "Metric unit."),
    column("estimate_status", "string", "Available, suppressed, provisional, or final."),
    column("source_revision_ids", "list<string>", "Pinned source revisions."),
    column("query_artifact_id", "string", "Approved query artifact."),
    column("query_result_hash", "string", "Deterministic result hash."),
    column("quality_status", "string", "Input/output quality state."),
]

METRIC_TABLE_CONTRACTS = (
    TableContract(
        contract_id="cpdi.entity.current.v1",
        contract_version="1.0",
        zone="gold",
        table_name="entity_current",
        owner_package_id="P15",
        columns=ENTITY_COLUMNS,
        key_columns=["entity_id"],
        partition_columns=["entity_type"],
        write_mode="merge",
        source_dependencies=["cpdi.quality.preferred_assertion.v1"],
        quality_rule_ids=["entity.identity", "entity.masked_identifiers", "entity.evidence"],
    ),
    TableContract(
        contract_id="cpdi.entity.relationship.v1",
        contract_version="1.0",
        zone="gold",
        table_name="entity_relationship",
        owner_package_id="P15",
        columns=RELATIONSHIP_COLUMNS,
        key_columns=["relationship_id"],
        partition_columns=["relationship_type"],
        write_mode="append",
        source_dependencies=["cpdi.entity.current.v1"],
        quality_rule_ids=["entity.relationship.evidence", "entity.relationship.review"],
    ),
    TableContract(
        contract_id="cpdi.metric.definition.v1",
        contract_version="1.0",
        zone="gold",
        table_name="metric_definition",
        owner_package_id="P15",
        columns=[
            column("metric_code", "string", "Stable metric code."),
            column("display_name", "string", "Spanish-first display name."),
            column("description", "string", "Methodological definition."),
            column("unit", "string", "Default unit."),
            column("dimensions", "list<string>", "Declared dimensions."),
            column("current_version_id", "string", "Approved current version."),
            column("methodology_document_ids", "list<string>", "Methodology evidence."),
        ],
        key_columns=["metric_code"],
        partition_columns=[],
        write_mode="merge",
        source_dependencies=[],
        quality_rule_ids=["metric.definition.versioned", "metric.definition.methodology"],
    ),
    TableContract(
        contract_id="cpdi.metric.version.v1",
        contract_version="1.0",
        zone="gold",
        table_name="metric_version",
        owner_package_id="P15",
        columns=[
            column("metric_version_id", "string", "Immutable metric version ID."),
            column("metric_code", "string", "Parent metric code."),
            column("version", "integer", "Monotonic version."),
            column("approved_query_id", "string", "Approved query artifact."),
            column("query_hash", "string", "Hash of normalized query."),
            column("parameter_schema", "json", "Closed parameter schema."),
            column("source_dependencies", "list<string>", "Required source contracts."),
            column("geography_scheme", "string", "Required geography scheme.", nullable=True),
            column("valid_from", "date", "Inclusive version start."),
            column("valid_to", "date", "Inclusive version end.", nullable=True),
            column("approval_status", "string", "Draft, approved, or retired."),
            column("comparability_group", "string", "Comparable-series group.", nullable=True),
            column("period_semantics", "string", "Instant, period, cumulative, or stock."),
        ],
        key_columns=["metric_version_id"],
        partition_columns=["metric_code"],
        write_mode="append",
        source_dependencies=["cpdi.metric.definition.v1"],
        quality_rule_ids=["metric.query.hash", "metric.version.approval"],
    ),
    TableContract(
        contract_id="cpdi.metric.observation.v1",
        contract_version="1.0",
        zone="gold",
        table_name="metric_observation",
        owner_package_id="P15",
        columns=METRIC_OBSERVATION_COLUMNS,
        key_columns=["metric_version_id", "query_result_hash"],
        partition_columns=["metric_version_id"],
        write_mode="append",
        source_dependencies=["cpdi.metric.version.v1", "cpdi.geography.version.v1"],
        quality_rule_ids=["metric.observation.provenance", "metric.observation.one_value"],
    ),
)


def approved_view(name: str, columns: list[ColumnContract]) -> ApprovedView:
    return ApprovedView(
        view_name=name,
        owner_package_id="P15",
        contract_version="1.0",
        allowed_roles=["analyst", "reviewer", "admin", "agent"],
        columns=columns,
        max_default_rows=1000,
        evidence_columns=[
            item.name
            for item in columns
            if item.name in {"source_revision_ids", "query_result_hash"}
        ],
    )


METRIC_APPROVED_VIEWS = (
    approved_view(
        "gold.catalog_profiles",
        [
            column("asset_id", "string", "Catalog asset ID."),
            column("title", "string", "Preferred reviewed title."),
            column("publisher", "string", "Preferred reviewed publisher."),
            column("quality_status", "string", "Current quality state."),
            column("source_revision_ids", "list<string>", "Source revisions."),
        ],
    ),
    approved_view(
        "gold.territorial_profiles",
        [
            column("geography_id", "string", "Stable geography ID."),
            column("geography_version_id", "string", "Effective geography version."),
            column("metric_version_id", "string", "Metric version."),
            column("period", "string", "Explicit observation period."),
            column("value", "string", "Display-safe value.", nullable=True),
            column("unit", "string", "Metric unit."),
            column("source_revision_ids", "list<string>", "Source revisions."),
            column("query_result_hash", "string", "Result hash."),
        ],
    ),
    approved_view("gold.organization_profiles", ENTITY_COLUMNS),
    approved_view("gold.entity_relationships", RELATIONSHIP_COLUMNS),
    approved_view("gold.metric_observations", METRIC_OBSERVATION_COLUMNS),
    approved_view(
        "gold.quality_profiles",
        [
            column("target_id", "string", "Quality target."),
            column("status", "string", "Current quality state."),
            column("severity", "string", "Highest open severity."),
            column("source_revision_ids", "list<string>", "Source revisions."),
        ],
    ),
)


__all__ = ["METRIC_APPROVED_VIEWS", "METRIC_TABLE_CONTRACTS"]
