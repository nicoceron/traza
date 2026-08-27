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
    "NADA_HOST_POLICY_ID",
    "NADA_ORCHESTRATION_DESCRIPTOR",
    "NADA_SOURCE_DESCRIPTOR",
    "NADA_SOURCE_SYSTEM_ID",
    "NADA_TABLE_CONTRACTS",
    "SOURCE_DESCRIPTOR",
    "TABLE_CONTRACTS",
]
