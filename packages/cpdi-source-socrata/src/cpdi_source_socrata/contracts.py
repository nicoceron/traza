"""Frozen descriptors and generic bronze contracts for Socrata."""

from __future__ import annotations

from cpdi_contracts import (
    ColumnContract,
    HostPolicyRequirement,
    SourceDescriptor,
    SourceOrchestrationDescriptor,
    TableContract,
)

SOCRATA_SOURCE_SYSTEM_ID = "socrata-www-datos-gov-co"
SOCRATA_HOST_POLICY_ID = "socrata-www-datos-gov-co-v1"

SOCRATA_SOURCE_DESCRIPTOR = SourceDescriptor(
    source_system_id=SOCRATA_SOURCE_SYSTEM_ID,
    code="socrata_colombia",
    display_name="Datos Abiertos Colombia (Socrata)",
    source_kind="socrata",
    base_urls=[
        "https://www.datos.gov.co",
        "https://api.us.socrata.com",
    ],
    authoritative_scope=(
        "National Colombian open-data catalog records and their source-published assets"
    ),
    default_access_class="PUBLIC",
    connector_version="1.0.0",
    supported_resource_kinds=[
        "native_dataset",
        "derived_view",
        "file",
        "story",
        "map",
        "external_link",
        "unknown_asset",
    ],
)

SOCRATA_TABLE_CONTRACTS = (
    TableContract(
        contract_id="cpdi.socrata.asset-inventory.v1",
        contract_version="1.0",
        zone="bronze",
        table_name="socrata_asset_inventory",
        owner_package_id="P09",
        columns=[
            ColumnContract(
                name="socrata_domain",
                logical_type="string",
                nullable=False,
                description="Canonical Socrata tenant domain.",
                source_field="metadata.domain",
            ),
            ColumnContract(
                name="socrata_id",
                logical_type="string",
                nullable=True,
                description="Literal Socrata 4x4 asset identifier.",
                source_field="resource.id",
            ),
            ColumnContract(
                name="resource_kind",
                logical_type="string",
                nullable=False,
                description="Connector classification of the Socrata asset type.",
            ),
            ColumnContract(
                name="source_metadata_json",
                logical_type="json",
                nullable=False,
                description="Literal catalog record retained for bronze evidence.",
            ),
            ColumnContract(
                name="source_fingerprint",
                logical_type="sha256",
                nullable=False,
                description="Canonical hash of the literal catalog record.",
            ),
        ],
        key_columns=["socrata_domain", "socrata_id"],
        partition_columns=["socrata_domain"],
        write_mode="merge",
        source_dependencies=[SOCRATA_SOURCE_SYSTEM_ID],
        quality_rule_ids=["socrata.identity.4x4", "socrata.catalog.literal_metadata"],
    ),
    TableContract(
        contract_id="cpdi.socrata.row-envelope.v1",
        contract_version="1.0",
        zone="bronze",
        table_name="socrata_source_rows",
        owner_package_id="P09",
        columns=[
            ColumnContract(
                name="socrata_domain",
                logical_type="string",
                nullable=False,
                description="Canonical Socrata tenant domain.",
            ),
            ColumnContract(
                name="socrata_id",
                logical_type="string",
                nullable=False,
                description="Literal Socrata 4x4 dataset identifier.",
            ),
            ColumnContract(
                name=":id",
                logical_type="string",
                nullable=False,
                description="Socrata immutable system row identity used for deterministic paging.",
                source_field=":id",
            ),
            ColumnContract(
                name=":version",
                logical_type="string",
                nullable=True,
                description="Socrata source row version.",
                source_field=":version",
            ),
            ColumnContract(
                name=":created_at",
                logical_type="timestamp",
                nullable=True,
                description="Socrata source row creation timestamp.",
                source_field=":created_at",
            ),
            ColumnContract(
                name=":updated_at",
                logical_type="timestamp",
                nullable=True,
                description="Socrata source row update timestamp.",
                source_field=":updated_at",
            ),
            ColumnContract(
                name="_extra_json",
                logical_type="json",
                nullable=True,
                description="Collision-safe envelope for fields not present in an observed schema.",
            ),
            ColumnContract(
                name="_source_row_sha256",
                logical_type="sha256",
                nullable=False,
                description="Hash of the canonical source row before downstream normalization.",
            ),
        ],
        key_columns=["socrata_domain", "socrata_id", ":id"],
        partition_columns=["socrata_domain", "socrata_id"],
        write_mode="replace_snapshot",
        source_dependencies=[SOCRATA_SOURCE_SYSTEM_ID],
        quality_rule_ids=[
            "socrata.page.stable_order",
            "socrata.page.unique_identity",
            "socrata.count.reconciles",
        ],
    ),
)

HOST_POLICY_REQUIREMENTS = (
    HostPolicyRequirement(
        source_system_id=SOCRATA_SOURCE_SYSTEM_ID,
        host_pattern="www.datos.gov.co",
        requires_authentication=True,
        required_secret_names=["socrata_app_token"],
        max_response_bytes_hint=268_435_456,
    ),
    HostPolicyRequirement(
        source_system_id=SOCRATA_SOURCE_SYSTEM_ID,
        host_pattern="api.us.socrata.com",
        requires_authentication=False,
        required_secret_names=[],
        max_response_bytes_hint=67_108_864,
    ),
)

SOCRATA_ORCHESTRATION_DESCRIPTOR = SourceOrchestrationDescriptor(
    source_system_id=SOCRATA_SOURCE_SYSTEM_ID,
    package_id="P09",
    discoverer_factory="cpdi_source_socrata:build_discoverer",
    planner_factory="cpdi_source_socrata:build_snapshot_planner",
    interpreter_factory="cpdi_source_socrata:build_interpreter",
    table_contract_ids=[contract.contract_id for contract in SOCRATA_TABLE_CONTRACTS],
    default_scan_schedule="0 5 * * *",
    default_refresh_schedule="0 */6 * * *",
    partitions="asset",
    host_concurrency_key="socrata:www.datos.gov.co",
)

# Shared connector aliases required by the P09-P12 source package contract.
SOURCE_DESCRIPTOR = SOCRATA_SOURCE_DESCRIPTOR
TABLE_CONTRACTS = SOCRATA_TABLE_CONTRACTS

__all__ = [
    "HOST_POLICY_REQUIREMENTS",
    "SOCRATA_HOST_POLICY_ID",
    "SOCRATA_ORCHESTRATION_DESCRIPTOR",
    "SOCRATA_SOURCE_DESCRIPTOR",
    "SOCRATA_SOURCE_SYSTEM_ID",
    "SOCRATA_TABLE_CONTRACTS",
    "SOURCE_DESCRIPTOR",
    "TABLE_CONTRACTS",
]
