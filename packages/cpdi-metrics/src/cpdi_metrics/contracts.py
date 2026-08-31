"""Gold contracts and the only P15 views exposed to safe analytical query."""

from cpdi_contracts import ApprovedView, ColumnContract, TableContract


def column(
    name: str,
    logical_type: str,
    description: str,
    *,
    nullable: bool = False,
    privacy_class: str = "PUBLIC",
    accepted_values: list | None = None,
) -> ColumnContract:
    return ColumnContract(
        name=name,
        logical_type=logical_type,
        nullable=nullable,
        description=description,
        privacy_class=privacy_class,
        accepted_values=accepted_values,
    )


ENTITY_COLUMNS = [
    column("entity_id", "string", "Stable entity ID."),
    column("entity_type", "string", "Legal entity, public body, person, or other type."),
    column("preferred_name", "string", "Reviewed preferred name."),
    column("status", "string", "Active, inactive, merged, or review state."),
    column("identifier_summaries", "json", "Masked identifiers only."),
    column("evidence", "json", "Authorized evidence references."),
    column("names", "list<string>", "Reviewed preferred and alternate names."),
    column("facts", "json", "Evidence-backed, public, non-personal facts."),
    column("source_asset_ids", "list<string>", "Source assets supporting the entity."),
    column("warnings", "list<string>", "Projection caveats and review warnings."),
    column("source_revision_ids", "list<string>", "Evidence source revisions."),
    column("updated_at", "timestamp", "Projection update time."),
]

ENTITY_STORAGE_COLUMNS = [
    *ENTITY_COLUMNS[:4],
    column("review_status", "string", "Approved or source-asserted projection state."),
    *ENTITY_COLUMNS[4:9],
    column("normalized_names", "list<string>", "Internal deterministic name-search keys."),
    column(
        "identifier_search_tokens",
        "list<string>",
        "Internal keyed exact-identifier search tokens; never exposed by an approved view.",
        privacy_class="TOKENIZED",
    ),
    *ENTITY_COLUMNS[9:],
]

ENTITY_APPROVED_COLUMNS = [
    *ENTITY_COLUMNS[:4],
    column("review_status", "string", "Approved or source-asserted projection state."),
    *ENTITY_COLUMNS[4:],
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
    column("evidence", "json", "Authorized evidence references."),
    column("source_revision_ids", "list<string>", "Evidence source revisions."),
]

RELATIONSHIP_STORAGE_COLUMNS = [
    *RELATIONSHIP_COLUMNS[:-1],
    column("source_asset_ids", "list<string>", "Source assets supporting the edge."),
    RELATIONSHIP_COLUMNS[-1],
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

ENTITY_MATCH_CANDIDATE_COLUMNS = [
    column("candidate_pair_id", "string", "Stable model-and-pair candidate identifier."),
    column(
        "left_observation_ref",
        "string",
        "Opaque source-observation reference; no literal identifier or name.",
        privacy_class="PSEUDONYMOUS_RESTRICTED",
    ),
    column(
        "right_observation_ref",
        "string",
        "Opaque source-observation reference; no literal identifier or name.",
        privacy_class="PSEUDONYMOUS_RESTRICTED",
    ),
    column("source_system_ids", "list<string>", "Source systems contributing the pair."),
    column("source_asset_ids", "list<string>", "Source assets contributing the pair."),
    column("source_revision_ids", "list<string>", "Pinned source revisions for the pair."),
    column("evidence_ids", "list<string>", "Evidence references supporting the observations."),
    column("blocking_rule_id", "string", "Versioned rule that generated the pair."),
    column("match_probability", "float", "Bootstrap-model probability used only for ranking."),
    column("match_weight", "float", "Splink pairwise match weight used only for ranking."),
    column(
        "feature_bayes_factors",
        "json",
        "Per-feature Bayes factors without raw comparison values.",
    ),
    column(
        "identifier_signal",
        "string",
        "Comparable trusted-identifier agreement state.",
        accepted_values=["exact_agreement", "conflict", "not_comparable"],
    ),
    column(
        "candidate_status",
        "string",
        "Proposed pair or a pair blocked by conflicting exact identifiers.",
        accepted_values=["proposed", "blocked_identifier_conflict"],
    ),
    column(
        "decision_constraint",
        "string",
        "Hard decision boundary retained with the candidate.",
        accepted_values=["probabilistic_review_only", "exact_identifier_conflict"],
    ),
    column(
        "review_status",
        "string",
        "Every probabilistic candidate requires review.",
        accepted_values=["review_required"],
    ),
    column(
        "promotion_status",
        "string",
        "Candidate has not changed canonical identity state.",
        accepted_values=["not_promoted"],
    ),
    column(
        "auto_usable",
        "boolean",
        "Always false; no candidate can support an automatic conclusion.",
        accepted_values=[False],
    ),
    column("model_id", "string", "Versioned entity-resolution model identifier."),
    column("model_version", "string", "Versioned model contract."),
    column("model_hash", "string", "Canonical hash of the packaged Splink settings."),
    column("splink_version", "string", "Pinned Splink runtime version."),
    column(
        "calibration_status",
        "string",
        "Bootstrap model is not yet calibrated on labeled Colombian organization pairs.",
        accepted_values=["bootstrap_unvalidated"],
    ),
]

ENTITY_MATCH_CANDIDATE_TABLE_CONTRACT = TableContract(
    contract_id="cpdi.entity.match_candidate.v1",
    contract_version="1.0",
    zone="gold",
    table_name="gold.entity_match_candidates",
    owner_package_id="P15",
    columns=ENTITY_MATCH_CANDIDATE_COLUMNS,
    key_columns=["candidate_pair_id"],
    partition_columns=["blocking_rule_id"],
    write_mode="replace_snapshot",
    source_dependencies=[
        "cpdi.silver.supersociedades_company_profiles.v1",
        "cpdi.silver.secop_procurement_demand.v1",
    ],
    quality_rule_ids=[
        "P15.entity_match.provenance_complete",
        "P15.entity_match.review_required",
        "P15.entity_match.no_auto_use",
        "P15.entity_match.identifier_conflict_blocked",
    ],
)


# Company 360 is an on-demand, entity-scoped lane.  It must not write a bounded
# request into the shared ``replace_snapshot`` curated tables because doing so
# would erase observations produced by other requests.  These contracts retain
# only Gold-safe values and merge by deterministic opaque identifiers.
COMPANY_COUNTERPARTY_OBSERVATION_COLUMNS = [
    column("materialization_id", "string", "Stable bounded Company 360 materialization ID."),
    column("observation_id", "string", "Stable opaque source-observation identifier."),
    column("domain", "string", "Stable Company 360 analytical domain."),
    column("metric_code", "string", "Source-defined company metric code."),
    column("geography_code", "string", "Governed national context code."),
    column("geography_version_id", "string", "Pinned national context version."),
    column("period_start", "date", "Inclusive observation period start."),
    column("period_end", "date", "Inclusive observation period end."),
    column("period_semantics", "string", "Instant, period, cumulative, or stock."),
    column("entity_id", "string", "Resolved legal-entity identifier."),
    column("entity_type", "string", "Resolved entity type."),
    column("value", "float", "Normalized numeric source observation.", nullable=True),
    column("unit", "string", "Explicit source unit or source_unit_unspecified."),
    column("estimate_status", "string", "Source observation availability state."),
    column("quality_status", "string", "P13 quality status."),
    column("source_asset_id", "string", "P01 source asset identifier."),
    column("source_revision_id", "string", "Pinned P01 source revision."),
    column("evidence_id", "string", "P01 evidence reference identifier."),
    column("evidence_type", "string", "Evidence reference type."),
]

COMPANY_COUNTERPARTY_FINANCIAL_TABLE_CONTRACT = TableContract(
    contract_id="cpdi.company_counterparty.financial_observation.v1",
    contract_version="1.0",
    zone="gold",
    table_name="gold.company_counterparty_financial_observations",
    owner_package_id="P15",
    columns=COMPANY_COUNTERPARTY_OBSERVATION_COLUMNS,
    key_columns=["observation_id"],
    partition_columns=["entity_id"],
    write_mode="merge",
    source_dependencies=["cpdi.silver.supersociedades_company_profiles.v1"],
    quality_rule_ids=[
        "P13.provenance_completeness",
        "P13.quality_status",
        "P15.company_counterparty.exact_identifier",
    ],
)

COMPANY_COUNTERPARTY_PROCUREMENT_TABLE_CONTRACT = TableContract(
    contract_id="cpdi.company_counterparty.procurement_observation.v1",
    contract_version="1.0",
    zone="gold",
    table_name="gold.company_counterparty_procurement_observations",
    owner_package_id="P15",
    columns=COMPANY_COUNTERPARTY_OBSERVATION_COLUMNS,
    key_columns=["observation_id"],
    partition_columns=["entity_id"],
    write_mode="merge",
    source_dependencies=["cpdi.silver.secop_procurement_demand.v1"],
    quality_rule_ids=[
        "P13.provenance_completeness",
        "P13.quality_status",
        "P15.company_counterparty.exact_provider_bridge",
    ],
)

COMPANY_COUNTERPARTY_SIGNAL_COLUMNS = [
    column("materialization_id", "string", "Stable bounded Company 360 materialization ID."),
    column("signal_id", "string", "Stable deterministic signal identifier."),
    column("entity_id", "string", "Legal entity receiving the signal."),
    column("signal_type", "string", "Non-adverse review signal type."),
    column("reason_code", "string", "Machine-readable review reason."),
    column("summary", "string", "Non-conclusive signal explanation."),
    column(
        "review_status",
        "string",
        "Signals always require human review.",
        accepted_values=["review_required"],
    ),
    column("rule_id", "string", "Versioned deterministic rule identifier."),
    column("rule_version", "string", "Deterministic rule version."),
    column("input_hash", "string", "Canonical hash of non-sensitive rule inputs."),
    column("evidence_ids", "list<string>", "Evidence references supporting the signal."),
    column("source_revision_ids", "list<string>", "Pinned supporting source revisions."),
]

COMPANY_COUNTERPARTY_SIGNAL_TABLE_CONTRACT = TableContract(
    contract_id="cpdi.company_counterparty.review_signal.v1",
    contract_version="1.0",
    zone="gold",
    table_name="gold.company_counterparty_review_signals",
    owner_package_id="P15",
    columns=COMPANY_COUNTERPARTY_SIGNAL_COLUMNS,
    key_columns=["signal_id"],
    partition_columns=["entity_id"],
    write_mode="merge",
    source_dependencies=[
        "cpdi.entity.current.v1",
        "cpdi.entity.relationship.v1",
    ],
    quality_rule_ids=[
        "P15.company_counterparty.review_required",
        "P15.company_counterparty.evidence_complete",
    ],
)

COMPANY_COUNTERPARTY_LINEAGE_COLUMNS = [
    column("materialization_id", "string", "Stable bounded Company 360 materialization ID."),
    column("lineage_id", "string", "Stable composite-lineage record identifier."),
    column("target_table", "string", "Gold table receiving the output row."),
    column("target_row_id", "string", "Opaque key of the materialized output row."),
    column("source_asset_ids", "list<string>", "Exact source assets contributing to the row."),
    column(
        "source_revision_ids",
        "list<string>",
        "Exact immutable source revisions contributing to the row.",
    ),
    column("evidence_ids", "list<string>", "Exact evidence references contributing to the row."),
]

COMPANY_COUNTERPARTY_LINEAGE_TABLE_CONTRACT = TableContract(
    contract_id="cpdi.company_counterparty.composite_lineage.v1",
    contract_version="1.0",
    zone="gold",
    table_name="gold.company_counterparty_composite_lineage",
    owner_package_id="P15",
    columns=COMPANY_COUNTERPARTY_LINEAGE_COLUMNS,
    key_columns=["lineage_id"],
    partition_columns=["target_table"],
    write_mode="merge",
    source_dependencies=[
        "cpdi.entity.current.v1",
        "cpdi.entity.relationship.v1",
        "cpdi.company_counterparty.financial_observation.v1",
        "cpdi.company_counterparty.procurement_observation.v1",
        "cpdi.company_counterparty.review_signal.v1",
    ],
    quality_rule_ids=["P15.company_counterparty.composite_lineage_complete"],
)

COMPANY_COUNTERPARTY_CANDIDATE_TABLE_CONTRACT = ENTITY_MATCH_CANDIDATE_TABLE_CONTRACT.model_copy(
    update={
        "contract_id": "cpdi.company_counterparty.match_candidate.v1",
        "table_name": "gold.company_counterparty_match_candidates",
        "columns": [
            column(
                "materialization_id",
                "string",
                "Stable bounded Company 360 materialization ID.",
            ),
            *ENTITY_MATCH_CANDIDATE_COLUMNS,
        ],
        "key_columns": ["materialization_id", "candidate_pair_id"],
        "write_mode": "merge",
        "partition_columns": ["materialization_id"],
    }
)

COMPANY_COUNTERPARTY_PROFILE_COLUMNS = [
    column("materialization_id", "string", "Stable bounded Company 360 materialization ID."),
    *ENTITY_STORAGE_COLUMNS,
]

COMPANY_COUNTERPARTY_PROFILE_TABLE_CONTRACT = TableContract(
    contract_id="cpdi.company_counterparty.entity_profile.v1",
    contract_version="1.0",
    zone="gold",
    table_name="gold.company_counterparty_entity_profiles",
    owner_package_id="P15",
    columns=COMPANY_COUNTERPARTY_PROFILE_COLUMNS,
    key_columns=["materialization_id", "entity_id"],
    partition_columns=["materialization_id"],
    write_mode="merge",
    source_dependencies=["cpdi.entity.current.v1"],
    quality_rule_ids=["P15.company_counterparty.composite_lineage_complete"],
)

COMPANY_COUNTERPARTY_RELATIONSHIP_COLUMNS = [
    column("materialization_id", "string", "Stable bounded Company 360 materialization ID."),
    *RELATIONSHIP_STORAGE_COLUMNS,
]

COMPANY_COUNTERPARTY_RELATIONSHIP_TABLE_CONTRACT = TableContract(
    contract_id="cpdi.company_counterparty.entity_relationship.v1",
    contract_version="1.0",
    zone="gold",
    table_name="gold.company_counterparty_entity_relationships",
    owner_package_id="P15",
    columns=COMPANY_COUNTERPARTY_RELATIONSHIP_COLUMNS,
    key_columns=["materialization_id", "relationship_id"],
    partition_columns=["materialization_id"],
    write_mode="merge",
    source_dependencies=["cpdi.entity.relationship.v1"],
    quality_rule_ids=["P15.company_counterparty.composite_lineage_complete"],
)

OFAC_SANCTIONS_MATCH_CANDIDATE_COLUMNS = [
    column(
        "candidate_ref",
        "string",
        (
            "Opaque P15 reference derived from source identity; raw candidate identifiers "
            "are never exposed."
        ),
        privacy_class="PSEUDONYMOUS_RESTRICTED",
    ),
    column(
        "candidate_type",
        "string",
        "Source-designated candidate type; not an entity resolution.",
    ),
    column("programs", "list<string>", "Source sanctions program literals."),
    column(
        "match_status",
        "string",
        "Always candidate_only; this surface never concludes a match or sanction.",
        accepted_values=["candidate_only"],
    ),
    column(
        "match_reason_codes",
        "list<string>",
        "Non-adverse reasons explaining that the row is only a source-list candidate.",
    ),
    column(
        "review_status",
        "string",
        "Analyst review state; candidates require human review.",
        accepted_values=["review_required"],
    ),
    column(
        "promotion_status",
        "string",
        "Gold promotion state; no reviewed snapshot has been promoted.",
        accepted_values=["source_pending"],
    ),
    column(
        "quality_status",
        "string",
        "P12/P13 structural quality state of the normalized source row.",
        accepted_values=["pass", "warning", "pending_review"],
    ),
    column(
        "entity_resolution_status",
        "string",
        "Entity resolution is intentionally unresolved.",
        accepted_values=["unresolved"],
    ),
    column(
        "entity_resolution_method",
        "string",
        "Explicit no-merge policy for a source-list candidate.",
        accepted_values=["candidate_only_no_merge"],
    ),
    column("source_system_id", "string", "Effective public source system."),
    column("source_asset_id", "string", "P01 source asset reference."),
    column("source_revision_id", "string", "Pinned immutable source revision reference."),
    column("evidence_id", "string", "P01 evidence reference for the normalized source row."),
    column(
        "evidence_type",
        "string",
        "Evidence reference type for the normalized source row.",
        accepted_values=["source_revision", "source_manifest", "query_execution"],
    ),
    column("source_row_number", "integer", "1-based normalized source row ordinal."),
    column("normalization_version", "string", "P12 normalizer version that produced the input."),
]

OFAC_SANCTIONS_MATCH_CANDIDATE_TABLE_CONTRACT = TableContract(
    contract_id="cpdi.gold.ofac_sanctions_match_candidate.v1",
    contract_version="1.0",
    zone="gold",
    table_name="gold.ofac_sanctions_match_candidates",
    owner_package_id="P15",
    columns=OFAC_SANCTIONS_MATCH_CANDIDATE_COLUMNS,
    key_columns=["candidate_ref", "source_revision_id"],
    partition_columns=["candidate_type"],
    write_mode="replace_snapshot",
    source_dependencies=["cpdi.silver.ofac_match_candidates.v1"],
    quality_rule_ids=[
        "P15.ofac.provenance_complete",
        "P15.ofac.candidate_only",
        "P15.ofac.review_required",
    ],
)

METRIC_TABLE_CONTRACTS = (
    TableContract(
        contract_id="cpdi.entity.current.v1",
        contract_version="1.0",
        zone="gold",
        table_name="gold.entity_current",
        owner_package_id="P15",
        columns=ENTITY_STORAGE_COLUMNS,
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
        table_name="gold.entity_relationship",
        owner_package_id="P15",
        columns=RELATIONSHIP_STORAGE_COLUMNS,
        key_columns=["relationship_id"],
        partition_columns=["relationship_type"],
        write_mode="merge",
        source_dependencies=["cpdi.entity.current.v1"],
        quality_rule_ids=["entity.relationship.evidence", "entity.relationship.review"],
    ),
    TableContract(
        contract_id="cpdi.metric.definition.v1",
        contract_version="1.0",
        zone="gold",
        table_name="gold.metric_definition",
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
        table_name="gold.metric_version",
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
        table_name="gold.metric_observation",
        owner_package_id="P15",
        columns=METRIC_OBSERVATION_COLUMNS,
        key_columns=["metric_version_id", "query_result_hash"],
        partition_columns=["metric_version_id"],
        write_mode="append",
        source_dependencies=["cpdi.metric.version.v1", "cpdi.geography.version.v1"],
        quality_rule_ids=["metric.observation.provenance", "metric.observation.one_value"],
    ),
    ENTITY_MATCH_CANDIDATE_TABLE_CONTRACT,
    COMPANY_COUNTERPARTY_CANDIDATE_TABLE_CONTRACT,
    COMPANY_COUNTERPARTY_FINANCIAL_TABLE_CONTRACT,
    COMPANY_COUNTERPARTY_LINEAGE_TABLE_CONTRACT,
    COMPANY_COUNTERPARTY_PROFILE_TABLE_CONTRACT,
    COMPANY_COUNTERPARTY_PROCUREMENT_TABLE_CONTRACT,
    COMPANY_COUNTERPARTY_RELATIONSHIP_TABLE_CONTRACT,
    COMPANY_COUNTERPARTY_SIGNAL_TABLE_CONTRACT,
    OFAC_SANCTIONS_MATCH_CANDIDATE_TABLE_CONTRACT,
)


CURATED_DOMAIN_COLUMNS = [
    column("domain", "string", "Stable analytical domain identifier."),
    column("metric_code", "string", "Source-defined indicator code."),
    column("geography_code", "string", "Resolved geography code."),
    column("geography_version_id", "string", "Pinned P14 geography version."),
    column("period_start", "date", "Inclusive observation period start."),
    column("period_end", "date", "Inclusive observation period end."),
    column("period_semantics", "string", "Instant, period, cumulative, or stock."),
    column("entity_id", "string", "Optional P15 entity identifier.", nullable=True),
    column("entity_type", "string", "Entity type when an entity dimension exists.", nullable=True),
    column("value", "float", "Normalized numeric observation.", nullable=True),
    column("unit", "string", "Explicit observation unit."),
    column("estimate_status", "string", "Final, provisional, available, or suppressed."),
    column("quality_status", "string", "P13 quality status."),
    column("source_asset_id", "string", "P01 source asset identifier."),
    column("source_revision_id", "string", "Pinned P01 source revision."),
    column("evidence_id", "string", "P01 evidence reference identifier."),
    column("evidence_type", "string", "Evidence reference type."),
]


def curated_domain_contract(model_id: str, source_table: str) -> TableContract:
    """Build the shared gold contract for one domain-specific model."""

    return TableContract(
        contract_id=f"cpdi.curated.{model_id}.v1",
        contract_version="1.0",
        zone="gold",
        table_name=f"gold.curated_{model_id}_observations",
        owner_package_id="P15",
        columns=CURATED_DOMAIN_COLUMNS,
        key_columns=[
            "domain",
            "metric_code",
            "geography_code",
            "period_start",
            "entity_id",
            "source_revision_id",
        ],
        partition_columns=["domain", "metric_code"],
        write_mode="replace_snapshot",
        source_dependencies=[source_table],
        quality_rule_ids=[
            "P13.provenance_completeness",
            "P13.quality_status",
            "P14.geography_resolution",
            "P15.ambiguous_join",
            "P15.personal_row",
        ],
    )


def approved_view(
    name: str,
    columns: list[ColumnContract],
    *,
    evidence_columns: list[str] | None = None,
    allowed_roles: list[str] | None = None,
) -> ApprovedView:
    return ApprovedView(
        view_name=name,
        owner_package_id="P15",
        contract_version="1.0",
        allowed_roles=(
            list(allowed_roles)
            if allowed_roles is not None
            else [
                "platform_admin",
                "data_steward",
                "analyst",
                "api_client",
                "internal_service",
            ]
        ),
        columns=columns,
        max_default_rows=1000,
        evidence_columns=(
            evidence_columns
            if evidence_columns is not None
            else [
                item.name
                for item in columns
                if item.name in {"source_revision_ids", "query_result_hash"}
            ]
        ),
    )


CURATED_DOMAIN_APPROVED_VIEWS = tuple(
    approved_view(
        f"gold.curated_{model_id}_observations",
        CURATED_DOMAIN_COLUMNS,
        evidence_columns=["source_revision_id", "evidence_id"],
    )
    for model_id in (
        "departmental_gdp_activity",
        "labor_geih_aggregates",
        "sipsa_price_availability_trends",
        "cenu_business_density",
        "population_projections",
        "secop_procurement_demand",
        "supersociedades_company_financial_ratios",
        "banrep_macro_series",
        "dian_trade",
    )
)


METRIC_APPROVED_VIEWS = (
    # These names are exact P06 materialized targets.  Presentation aliases
    # are not approved until the runtime actually installs and verifies them.
    approved_view("gold.entity_current", ENTITY_APPROVED_COLUMNS),
    approved_view("gold.entity_relationship", RELATIONSHIP_COLUMNS),
    approved_view("gold.metric_observation", METRIC_OBSERVATION_COLUMNS),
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

OFAC_SANCTIONS_MATCH_CANDIDATE_APPROVED_VIEW = approved_view(
    "gold.ofac_sanctions_match_candidates",
    OFAC_SANCTIONS_MATCH_CANDIDATE_COLUMNS,
    evidence_columns=["source_revision_id", "evidence_id"],
    allowed_roles=["platform_admin", "data_steward", "analyst", "internal_service"],
)

ENTITY_MATCH_CANDIDATE_APPROVED_VIEW = approved_view(
    "gold.entity_match_candidates",
    ENTITY_MATCH_CANDIDATE_COLUMNS,
    evidence_columns=["source_revision_ids", "evidence_ids"],
    allowed_roles=["platform_admin", "data_steward", "analyst", "internal_service"],
)

COMPANY_COUNTERPARTY_APPROVED_VIEWS = (
    approved_view(
        "gold.company_counterparty_financial_observations",
        COMPANY_COUNTERPARTY_OBSERVATION_COLUMNS,
        evidence_columns=["source_revision_id", "evidence_id"],
    ),
    approved_view(
        "gold.company_counterparty_procurement_observations",
        COMPANY_COUNTERPARTY_OBSERVATION_COLUMNS,
        evidence_columns=["source_revision_id", "evidence_id"],
    ),
    approved_view(
        "gold.company_counterparty_review_signals",
        COMPANY_COUNTERPARTY_SIGNAL_COLUMNS,
        evidence_columns=["source_revision_ids", "evidence_ids"],
    ),
    approved_view(
        "gold.company_counterparty_entity_profiles",
        COMPANY_COUNTERPARTY_PROFILE_COLUMNS,
        evidence_columns=["evidence", "source_revision_ids"],
    ),
    approved_view(
        "gold.company_counterparty_entity_relationships",
        COMPANY_COUNTERPARTY_RELATIONSHIP_COLUMNS,
        evidence_columns=["evidence", "source_revision_ids"],
    ),
    approved_view(
        "gold.company_counterparty_match_candidates",
        ENTITY_MATCH_CANDIDATE_COLUMNS,
        evidence_columns=["source_revision_ids", "evidence_ids"],
        allowed_roles=["platform_admin", "data_steward", "analyst", "internal_service"],
    ),
)

P15_APPROVED_VIEWS = (
    *CURATED_DOMAIN_APPROVED_VIEWS,
    *METRIC_APPROVED_VIEWS,
    *COMPANY_COUNTERPARTY_APPROVED_VIEWS,
    ENTITY_MATCH_CANDIDATE_APPROVED_VIEW,
    OFAC_SANCTIONS_MATCH_CANDIDATE_APPROVED_VIEW,
)


__all__ = [
    "COMPANY_COUNTERPARTY_APPROVED_VIEWS",
    "COMPANY_COUNTERPARTY_CANDIDATE_TABLE_CONTRACT",
    "COMPANY_COUNTERPARTY_FINANCIAL_TABLE_CONTRACT",
    "COMPANY_COUNTERPARTY_LINEAGE_COLUMNS",
    "COMPANY_COUNTERPARTY_LINEAGE_TABLE_CONTRACT",
    "COMPANY_COUNTERPARTY_OBSERVATION_COLUMNS",
    "COMPANY_COUNTERPARTY_PROCUREMENT_TABLE_CONTRACT",
    "COMPANY_COUNTERPARTY_PROFILE_COLUMNS",
    "COMPANY_COUNTERPARTY_PROFILE_TABLE_CONTRACT",
    "COMPANY_COUNTERPARTY_RELATIONSHIP_COLUMNS",
    "COMPANY_COUNTERPARTY_RELATIONSHIP_TABLE_CONTRACT",
    "COMPANY_COUNTERPARTY_SIGNAL_COLUMNS",
    "COMPANY_COUNTERPARTY_SIGNAL_TABLE_CONTRACT",
    "CURATED_DOMAIN_APPROVED_VIEWS",
    "CURATED_DOMAIN_COLUMNS",
    "ENTITY_MATCH_CANDIDATE_APPROVED_VIEW",
    "ENTITY_MATCH_CANDIDATE_COLUMNS",
    "ENTITY_MATCH_CANDIDATE_TABLE_CONTRACT",
    "METRIC_APPROVED_VIEWS",
    "METRIC_TABLE_CONTRACTS",
    "OFAC_SANCTIONS_MATCH_CANDIDATE_APPROVED_VIEW",
    "OFAC_SANCTIONS_MATCH_CANDIDATE_COLUMNS",
    "OFAC_SANCTIONS_MATCH_CANDIDATE_TABLE_CONTRACT",
    "P15_APPROVED_VIEWS",
    "curated_domain_contract",
]
