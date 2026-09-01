"""Frozen DANE web/federated source descriptors and bronze contracts."""

from cpdi_contracts import (
    ColumnContract,
    HostPolicyRequirement,
    SourceDescriptor,
    SourceOrchestrationDescriptor,
    TableContract,
)

WEB_SOURCE_SYSTEM_ID = "dane-web-publications"
WEB_HOST_POLICY_ID = "dane-web-publications-v1"

ICDE_GEONETWORK_SOURCE_SYSTEM_ID = "icde-geonetwork"
ICDE_GEOSERVICE_SOURCE_SYSTEM_ID = "icde-geoservices"

ICDE_SOURCE_DESCRIPTORS = (
    SourceDescriptor(
        source_system_id=ICDE_GEONETWORK_SOURCE_SYSTEM_ID,
        code="icde_geonetwork",
        display_name="ICDE GeoNetwork metadata catalogue",
        source_kind="geonetwork",
        base_urls=["https://metadatos.icde.gov.co/geonetwork/"],
        authoritative_scope=(
            "ICDE metadata records only; provider feature rows remain federated and on demand"
        ),
        default_access_class="PUBLIC_METADATA",
        connector_version="1.0.0",
        supported_resource_kinds=["metadata_record", "dataset", "map", "service"],
    ),
    SourceDescriptor(
        source_system_id=ICDE_GEOSERVICE_SOURCE_SYSTEM_ID,
        code="icde_geoservices",
        display_name="ICDE public geoservice catalogue",
        source_kind="geoservice_catalog",
        base_urls=["https://www.icde.gov.co/geoservicio"],
        authoritative_scope=(
            "ICDE-published WMS, WFS and WMTS service locators; capabilities and feature "
            "payloads remain provider-owned"
        ),
        default_access_class="PUBLIC_SERVICE",
        connector_version="1.0.0",
        supported_resource_kinds=["geoservice_wms", "geoservice_wfs", "geoservice_wmts"],
    ),
)

ICDE_HOST_POLICY_REQUIREMENTS = (
    HostPolicyRequirement(
        source_system_id=ICDE_GEONETWORK_SOURCE_SYSTEM_ID,
        host_pattern="metadatos.icde.gov.co",
        requires_authentication=False,
        required_secret_names=[],
        max_response_bytes_hint=16_777_216,
    ),
    HostPolicyRequirement(
        source_system_id=ICDE_GEOSERVICE_SOURCE_SYSTEM_ID,
        host_pattern="www.icde.gov.co",
        requires_authentication=False,
        required_secret_names=[],
        max_response_bytes_hint=8_388_608,
    ),
)

WEB_SOURCE_DESCRIPTOR = SourceDescriptor(
    source_system_id=WEB_SOURCE_SYSTEM_ID,
    code="dane_web_publications",
    display_name="DANE thematic publications and federated resources",
    source_kind="web",
    base_urls=[
        "https://www.dane.gov.co/index.php/estadisticas-por-tema",
        "https://www.dane.gov.co/index.php/estadisticas-por-tema-2",
    ],
    authoritative_scope="DANE publication pages, attachments, histories, and federated links",
    default_access_class="PUBLIC",
    connector_version="1.0.0",
    supported_resource_kinds=[
        "web_page",
        "web_attachment",
        "web_application",
        "web_dashboard",
        "federated_resource",
    ],
)

WEB_TABLE_CONTRACTS = (
    TableContract(
        contract_id="cpdi.web.page.v1",
        contract_version="1.0",
        zone="bronze",
        table_name="web_pages",
        owner_package_id="P12",
        columns=[
            ColumnContract(
                name="canonical_url",
                logical_type="string",
                nullable=False,
                description="Canonical DANE publication URL.",
            ),
            ColumnContract(
                name="title",
                logical_type="string",
                nullable=True,
                description="Literal page title.",
            ),
            ColumnContract(
                name="final_url",
                logical_type="string",
                nullable=False,
                description="Final URL after managed, validated redirects.",
            ),
            ColumnContract(
                name="status_code",
                logical_type="integer",
                nullable=False,
                description="Observed HTTP status.",
            ),
            ColumnContract(
                name="page_evidence_json",
                logical_type="json",
                nullable=False,
                description="Literal page evidence without executing scripts.",
            ),
        ],
        key_columns=["canonical_url"],
        partition_columns=["canonical_url"],
        write_mode="merge",
        source_dependencies=[WEB_SOURCE_SYSTEM_ID],
        quality_rule_ids=["web.page.scope", "web.page.canonical", "web.page.status"],
    ),
    TableContract(
        contract_id="cpdi.web.resource.v1",
        contract_version="1.0",
        zone="bronze",
        table_name="web_resources",
        owner_package_id="P12",
        columns=[
            ColumnContract(
                name="parent_url",
                logical_type="string",
                nullable=False,
                description="DANE portal page that asserted the relationship.",
            ),
            ColumnContract(
                name="resource_url",
                logical_type="string",
                nullable=False,
                description="Canonical attachment/application/federated URL.",
            ),
            ColumnContract(
                name="resource_kind",
                logical_type="string",
                nullable=False,
                description="Page, attachment, application, dashboard, or external resource.",
            ),
            ColumnContract(
                name="authoritative_host",
                logical_type="string",
                nullable=False,
                description="Host authoritative for the linked bytes or application.",
            ),
            ColumnContract(
                name="relation_type",
                logical_type="string",
                nullable=False,
                description=(
                    "Portal, attachment, historical-annex, alternate, or federation relation."
                ),
            ),
            ColumnContract(
                name="classification_json",
                logical_type="json",
                nullable=False,
                description="Deterministic classification and handoff evidence.",
            ),
        ],
        key_columns=["parent_url", "resource_url", "relation_type"],
        partition_columns=["parent_url"],
        write_mode="merge",
        source_dependencies=["cpdi.web.page.v1"],
        quality_rule_ids=["web.resource.identity", "web.resource.authority", "web.resource.dedupe"],
    ),
    TableContract(
        contract_id="cpdi.web.attachment.v1",
        contract_version="1.0",
        zone="bronze",
        table_name="web_attachments",
        owner_package_id="P12",
        columns=[
            ColumnContract(
                name="resource_url",
                logical_type="string",
                nullable=False,
                description="Canonical attachment URL.",
            ),
            ColumnContract(
                name="media_type",
                logical_type="string",
                nullable=True,
                description="Declared or observed media type.",
            ),
            ColumnContract(
                name="parser_hint",
                logical_type="string",
                nullable=True,
                description="Deterministic downstream parser hint.",
            ),
            ColumnContract(
                name="body_sha256",
                logical_type="sha256",
                nullable=True,
                description="Immutable fetched-body hash once materialized.",
            ),
            ColumnContract(
                name="attachment_metadata_json",
                logical_type="json",
                nullable=False,
                description="Link text, source page, response metadata, and change evidence.",
            ),
        ],
        key_columns=["resource_url"],
        partition_columns=["resource_url"],
        write_mode="merge",
        source_dependencies=["cpdi.web.resource.v1"],
        quality_rule_ids=["web.attachment.hash", "web.attachment.changed", "web.attachment.broken"],
    ),
)

HOST_POLICY_REQUIREMENTS = (
    HostPolicyRequirement(
        source_system_id=WEB_SOURCE_SYSTEM_ID,
        host_pattern="www.dane.gov.co",
        requires_authentication=False,
        required_secret_names=[],
        max_response_bytes_hint=536_870_912,
    ),
)

WEB_ORCHESTRATION_DESCRIPTOR = SourceOrchestrationDescriptor(
    source_system_id=WEB_SOURCE_SYSTEM_ID,
    package_id="P12",
    discoverer_factory="cpdi_source_web:build_discoverer",
    planner_factory="cpdi_source_web:build_snapshot_planner",
    interpreter_factory="cpdi_source_web:build_interpreter",
    table_contract_ids=[contract.contract_id for contract in WEB_TABLE_CONTRACTS],
    default_scan_schedule="30 6 * * 0",
    default_refresh_schedule="30 3 * * *",
    partitions="asset",
    host_concurrency_key="web:www.dane.gov.co",
)

SOURCE_DESCRIPTOR = WEB_SOURCE_DESCRIPTOR
TABLE_CONTRACTS = WEB_TABLE_CONTRACTS

__all__ = [
    "HOST_POLICY_REQUIREMENTS",
    "ICDE_GEONETWORK_SOURCE_SYSTEM_ID",
    "ICDE_GEOSERVICE_SOURCE_SYSTEM_ID",
    "ICDE_HOST_POLICY_REQUIREMENTS",
    "ICDE_SOURCE_DESCRIPTORS",
    "SOURCE_DESCRIPTOR",
    "TABLE_CONTRACTS",
    "WEB_HOST_POLICY_ID",
    "WEB_ORCHESTRATION_DESCRIPTOR",
    "WEB_SOURCE_DESCRIPTOR",
    "WEB_SOURCE_SYSTEM_ID",
    "WEB_TABLE_CONTRACTS",
]
