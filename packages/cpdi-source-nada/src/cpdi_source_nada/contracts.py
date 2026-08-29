"""Frozen DANE ANDA/NADA source descriptors and bronze contracts."""

from cpdi_contracts import (
    ColumnContract,
    HostPolicyRequirement,
    SourceDescriptor,
    SourceOrchestrationDescriptor,
    TableContract,
)

NADA_SOURCE_SYSTEM_ID = "dane-anda-nada"
NADA_HOST_POLICY_ID = "dane-anda-nada-v1"

NADA_SOURCE_DESCRIPTOR = SourceDescriptor(
    source_system_id=NADA_SOURCE_SYSTEM_ID,
    code="dane_anda_nada",
    display_name="DANE Archivo Nacional de Datos (ANDA/NADA)",
    source_kind="nada",
    base_urls=["https://microdatos.dane.gov.co"],
    authoritative_scope="DANE study catalogs, metadata, documentation, and governed microdata",
    default_access_class="METADATA_ONLY",
    connector_version="1.0.0",
    supported_resource_kinds=["nada_collection", "nada_study"],
)

NADA_TABLE_CONTRACTS = (
    TableContract(
        contract_id="cpdi.nada.study.v1",
        contract_version="1.0",
        zone="bronze",
        table_name="nada_studies",
        owner_package_id="P10",
        columns=[
            ColumnContract(
                name="catalog_domain",
                logical_type="string",
                nullable=False,
                description="Canonical NADA catalog domain.",
            ),
            ColumnContract(
                name="idno",
                logical_type="string",
                nullable=False,
                description="Literal NADA study IDNo.",
            ),
            ColumnContract(
                name="title",
                logical_type="string",
                nullable=True,
                description="Literal source title.",
            ),
            ColumnContract(
                name="collection_id",
                logical_type="string",
                nullable=True,
                description="Literal NADA repository/collection identifier.",
            ),
            ColumnContract(
                name="access_code",
                logical_type="string",
                nullable=True,
                description="Literal source access code before conservative classification.",
            ),
            ColumnContract(
                name="source_metadata_json",
                logical_type="json",
                nullable=False,
                description="Literal and explicitly derived study metadata envelope.",
            ),
        ],
        key_columns=["catalog_domain", "idno"],
        partition_columns=["catalog_domain", "collection_id"],
        write_mode="merge",
        source_dependencies=[NADA_SOURCE_SYSTEM_ID],
        quality_rule_ids=["nada.study.idno", "nada.access.conservative"],
    ),
    TableContract(
        contract_id="cpdi.nada.variable.v1",
        contract_version="1.0",
        zone="bronze",
        table_name="nada_variables",
        owner_package_id="P10",
        columns=[
            ColumnContract(
                name="idno", logical_type="string", nullable=False, description="Study IDNo."
            ),
            ColumnContract(
                name="file_id",
                logical_type="string",
                nullable=True,
                description="NADA logical data-file ID.",
            ),
            ColumnContract(
                name="variable_id",
                logical_type="string",
                nullable=False,
                description="NADA variable identity.",
            ),
            ColumnContract(
                name="name", logical_type="string", nullable=True, description="Variable name."
            ),
            ColumnContract(
                name="label", logical_type="string", nullable=True, description="Variable label."
            ),
            ColumnContract(
                name="universe",
                logical_type="string",
                nullable=True,
                description="Population/universe represented by the variable.",
            ),
            ColumnContract(
                name="concept",
                logical_type="string",
                nullable=True,
                description="Documented statistical concept.",
            ),
            ColumnContract(
                name="categories_json",
                logical_type="json",
                nullable=True,
                description="Value labels and category metadata; never observation rows.",
            ),
            ColumnContract(
                name="missing_values_json",
                logical_type="json",
                nullable=True,
                description="Source-declared missing-value definitions.",
            ),
        ],
        key_columns=["idno", "variable_id"],
        partition_columns=["idno"],
        write_mode="replace_snapshot",
        source_dependencies=["cpdi.nada.study.v1"],
        quality_rule_ids=["nada.variable.identity", "nada.variable.metadata_only"],
    ),
    TableContract(
        contract_id="cpdi.nada.package-inventory.v1",
        contract_version="1.0",
        zone="bronze",
        table_name="nada_package_inventory",
        owner_package_id="P10",
        columns=[
            ColumnContract(
                name="idno", logical_type="string", nullable=False, description="Study IDNo."
            ),
            ColumnContract(
                name="member_path",
                logical_type="string",
                nullable=False,
                description="Safe relative member path from package inventory.",
            ),
            ColumnContract(
                name="size_bytes",
                logical_type="integer",
                nullable=False,
                description="Declared uncompressed member size.",
            ),
            ColumnContract(
                name="sha256",
                logical_type="sha256",
                nullable=True,
                description="Source- or receipt-provided member hash.",
            ),
            ColumnContract(
                name="permitted",
                logical_type="boolean",
                nullable=False,
                description="Whether policy permits extraction into the selected zone.",
            ),
        ],
        key_columns=["idno", "member_path"],
        partition_columns=["idno"],
        write_mode="replace_snapshot",
        source_dependencies=["cpdi.nada.study.v1"],
        quality_rule_ids=["nada.package.safe_path", "nada.package.access_gate"],
    ),
)

# This is deliberately separate from ``NADA_TABLE_CONTRACTS``.  The latter is
# the existing metadata/package-inventory bronze surface and is consumed by
# the source orchestration descriptor.  GEIH observation packages are still
# blocked at CAPTCHA intake, so the silver contract is exported for a later
# promotion without claiming that a snapshot exists today.
NADA_GEIH_AGGREGATE_TABLE_CONTRACT = TableContract(
    contract_id="cpdi.nada.geih-labor-aggregate.v1",
    contract_version="1.0",
    zone="silver",
    table_name="labor_geih_aggregates",
    owner_package_id="P10",
    columns=[
        ColumnContract(
            name="domain",
            logical_type="string",
            nullable=False,
            description="Curated source domain identifier.",
        ),
        ColumnContract(
            name="metric_code",
            logical_type="string",
            nullable=False,
            description="Explicit aggregate indicator and preserved GEIH domain grain.",
        ),
        ColumnContract(
            name="geography_code",
            logical_type="string",
            nullable=False,
            description="Resolved department geography code.",
        ),
        ColumnContract(
            name="geography_version_id",
            logical_type="string",
            nullable=False,
            description="Version of the geography crosswalk used for resolution.",
        ),
        ColumnContract(
            name="period_start",
            logical_type="date",
            nullable=False,
            description="Inclusive start of the survey month.",
        ),
        ColumnContract(
            name="period_end",
            logical_type="date",
            nullable=False,
            description="Inclusive end of the survey month.",
        ),
        ColumnContract(
            name="period_semantics",
            logical_type="string",
            nullable=False,
            description="Documented survey-period interpretation.",
            accepted_values=["survey_month"],
        ),
        ColumnContract(
            name="entity_id",
            logical_type="string",
            nullable=True,
            description="Always null: this contract is aggregate-only.",
        ),
        ColumnContract(
            name="entity_type",
            logical_type="string",
            nullable=True,
            description="Always null/not applicable: no person rows are emitted.",
        ),
        ColumnContract(
            name="indicator_value",
            logical_type="float",
            nullable=True,
            description="Weighted percentage; null when the suppression threshold is not met.",
        ),
        ColumnContract(
            name="unit",
            logical_type="string",
            nullable=False,
            description="Measurement unit for the estimate.",
            accepted_values=["percent"],
        ),
        ColumnContract(
            name="estimate_status",
            logical_type="string",
            nullable=False,
            description="Estimate availability/suppression state.",
            accepted_values=["provisional", "suppressed"],
        ),
        ColumnContract(
            name="quality_status",
            logical_type="string",
            nullable=False,
            description="Aggregate validation status.",
            accepted_values=["pass", "warning"],
        ),
        ColumnContract(
            name="source_asset_id",
            logical_type="string",
            nullable=False,
            description="Source asset receipt identity.",
        ),
        ColumnContract(
            name="source_revision_id",
            logical_type="string",
            nullable=False,
            description="Source revision receipt identity.",
        ),
        ColumnContract(
            name="evidence_id",
            logical_type="string",
            nullable=False,
            description="Evidence receipt identity supporting the estimate.",
        ),
        ColumnContract(
            name="evidence_type",
            logical_type="string",
            nullable=False,
            description="Evidence kind for the source-backed estimate.",
        ),
        ColumnContract(
            name="geography_resolution_status",
            logical_type="string",
            nullable=False,
            description="Resolution outcome; unresolved or ambiguous rows are rejected.",
            accepted_values=["resolved"],
        ),
        ColumnContract(
            name="geography_resolution_method",
            logical_type="string",
            nullable=False,
            description="Named reviewed geography crosswalk method.",
        ),
        ColumnContract(
            name="entity_resolution_status",
            logical_type="string",
            nullable=False,
            description="Always not_applicable for aggregate-only output.",
            accepted_values=["not_applicable"],
        ),
    ],
    key_columns=[
        "domain",
        "metric_code",
        "geography_code",
        "geography_version_id",
        "period_start",
        "period_end",
    ],
    partition_columns=["period_start", "geography_version_id"],
    write_mode="replace_partition",
    source_dependencies=["cpdi.nada.package-inventory.v1"],
    quality_rule_ids=[
        "nada.geih.reviewed-mapping",
        "nada.geih.aggregate-only",
        "nada.geih.suppression",
        "nada.geih.geography-resolved",
    ],
)

NADA_SILVER_TABLE_CONTRACTS = (NADA_GEIH_AGGREGATE_TABLE_CONTRACT,)

HOST_POLICY_REQUIREMENTS = (
    HostPolicyRequirement(
        source_system_id=NADA_SOURCE_SYSTEM_ID,
        host_pattern="microdatos.dane.gov.co",
        requires_authentication=False,
        required_secret_names=[],
        max_response_bytes_hint=268_435_456,
    ),
)

NADA_ORCHESTRATION_DESCRIPTOR = SourceOrchestrationDescriptor(
    source_system_id=NADA_SOURCE_SYSTEM_ID,
    package_id="P10",
    discoverer_factory="cpdi_source_nada:build_discoverer",
    planner_factory="cpdi_source_nada:build_snapshot_planner",
    interpreter_factory="cpdi_source_nada:build_interpreter",
    table_contract_ids=[contract.contract_id for contract in NADA_TABLE_CONTRACTS],
    default_scan_schedule="30 5 * * *",
    default_refresh_schedule="30 2 * * 0",
    partitions="asset",
    host_concurrency_key="nada:microdatos.dane.gov.co",
)

SOURCE_DESCRIPTOR = NADA_SOURCE_DESCRIPTOR
TABLE_CONTRACTS = NADA_TABLE_CONTRACTS

__all__ = [
    "HOST_POLICY_REQUIREMENTS",
    "NADA_GEIH_AGGREGATE_TABLE_CONTRACT",
    "NADA_HOST_POLICY_ID",
    "NADA_ORCHESTRATION_DESCRIPTOR",
    "NADA_SILVER_TABLE_CONTRACTS",
    "NADA_SOURCE_DESCRIPTOR",
    "NADA_SOURCE_SYSTEM_ID",
    "NADA_TABLE_CONTRACTS",
    "SOURCE_DESCRIPTOR",
    "TABLE_CONTRACTS",
]
