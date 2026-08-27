"""Frozen DANE ArcGIS/OGC source descriptors and bronze contracts."""

from cpdi_contracts import (
    ColumnContract,
    HostPolicyRequirement,
    SourceDescriptor,
    SourceOrchestrationDescriptor,
    TableContract,
)

ARCGIS_SOURCE_SYSTEM_ID = "dane-geoportal-arcgis"
ARCGIS_HOST_POLICY_ID = "dane-geoportal-arcgis-v1"

ARCGIS_SOURCE_DESCRIPTOR = SourceDescriptor(
    source_system_id=ARCGIS_SOURCE_SYSTEM_ID,
    code="dane_geoportal_arcgis",
    display_name="DANE Geoportal ArcGIS and advertised OGC services",
    source_kind="arcgis",
    base_urls=["https://geoportal.dane.gov.co/mparcgis/rest/services"],
    authoritative_scope="DANE geospatial service directories, layers, tables, and features",
    default_access_class="PUBLIC",
    connector_version="1.0.0",
    supported_resource_kinds=[
        "arcgis_folder",
        "arcgis_service",
        "arcgis_feature_layer",
        "arcgis_table",
    ],
)

ARCGIS_TABLE_CONTRACTS = (
    TableContract(
        contract_id="cpdi.arcgis.service.v1",
        contract_version="1.0",
        zone="bronze",
        table_name="arcgis_services",
        owner_package_id="P11",
        columns=[
            ColumnContract(
                name="catalog_domain",
                logical_type="string",
                nullable=False,
                description="Canonical ArcGIS catalog domain.",
            ),
            ColumnContract(
                name="service_path",
                logical_type="string",
                nullable=False,
                description="Literal folder-qualified ArcGIS service path.",
            ),
            ColumnContract(
                name="server_type",
                logical_type="string",
                nullable=False,
                description="ArcGIS server type such as FeatureServer or MapServer.",
            ),
            ColumnContract(
                name="source_metadata_json",
                logical_type="json",
                nullable=False,
                description="Literal service metadata and explicitly derived relations.",
            ),
        ],
        key_columns=["catalog_domain", "service_path", "server_type"],
        partition_columns=["catalog_domain"],
        write_mode="merge",
        source_dependencies=[ARCGIS_SOURCE_SYSTEM_ID],
        quality_rule_ids=["arcgis.service.identity", "arcgis.service.advertised_interfaces"],
    ),
    TableContract(
        contract_id="cpdi.arcgis.layer.v1",
        contract_version="1.0",
        zone="bronze",
        table_name="arcgis_layers",
        owner_package_id="P11",
        columns=[
            ColumnContract(
                name="service_path",
                logical_type="string",
                nullable=False,
                description="Folder-qualified ArcGIS service path.",
            ),
            ColumnContract(
                name="server_type",
                logical_type="string",
                nullable=False,
                description="ArcGIS server type.",
            ),
            ColumnContract(
                name="layer_id",
                logical_type="integer",
                nullable=False,
                description="Layer or table numeric identifier.",
            ),
            ColumnContract(
                name="resource_kind",
                logical_type="string",
                nullable=False,
                description="Feature layer or table.",
            ),
            ColumnContract(
                name="object_id_field",
                logical_type="string",
                nullable=True,
                description="Observed object-ID field used for complete extraction.",
            ),
            ColumnContract(
                name="source_crs",
                logical_type="string",
                nullable=True,
                description=(
                    "Canonical source CRS while literal spatial references remain retained."
                ),
            ),
            ColumnContract(
                name="layer_metadata_json",
                logical_type="json",
                nullable=False,
                description="Literal fields, capabilities, extents, limits, and CRS metadata.",
            ),
        ],
        key_columns=["service_path", "server_type", "layer_id"],
        partition_columns=["service_path"],
        write_mode="merge",
        source_dependencies=["cpdi.arcgis.service.v1"],
        quality_rule_ids=["arcgis.layer.oid", "arcgis.layer.crs", "arcgis.layer.capabilities"],
    ),
    TableContract(
        contract_id="cpdi.arcgis.feature.raw.v1",
        contract_version="1.0",
        zone="bronze",
        table_name="arcgis_features_raw",
        owner_package_id="P11",
        columns=[
            ColumnContract(
                name="service_path",
                logical_type="string",
                nullable=False,
                description="Folder-qualified ArcGIS service path.",
            ),
            ColumnContract(
                name="layer_id",
                logical_type="integer",
                nullable=False,
                description="Source layer identifier.",
            ),
            ColumnContract(
                name="object_id",
                logical_type="string",
                nullable=False,
                description="Literal object-ID value serialized without numeric coercion.",
            ),
            ColumnContract(
                name="attributes_json",
                logical_type="json",
                nullable=False,
                description="Literal source feature attributes or properties.",
            ),
            ColumnContract(
                name="geometry_json",
                logical_type="json",
                nullable=True,
                description="Literal source geometry before transformation.",
            ),
            ColumnContract(
                name="source_crs",
                logical_type="string",
                nullable=True,
                description="Source CRS retained with each snapshot.",
            ),
            ColumnContract(
                name="raw_feature_json",
                logical_type="json",
                nullable=False,
                description="Canonical lossless feature envelope before normalization.",
            ),
        ],
        key_columns=["service_path", "layer_id", "object_id"],
        partition_columns=["service_path", "layer_id"],
        write_mode="replace_snapshot",
        source_dependencies=["cpdi.arcgis.layer.v1"],
        quality_rule_ids=[
            "arcgis.feature.completeness",
            "arcgis.feature.raw_preserved",
            "arcgis.feature.geometry_quarantine",
        ],
    ),
)

HOST_POLICY_REQUIREMENTS = (
    HostPolicyRequirement(
        source_system_id=ARCGIS_SOURCE_SYSTEM_ID,
        host_pattern="geoportal.dane.gov.co",
        requires_authentication=False,
        required_secret_names=[],
        max_response_bytes_hint=536_870_912,
    ),
)

ARCGIS_ORCHESTRATION_DESCRIPTOR = SourceOrchestrationDescriptor(
    source_system_id=ARCGIS_SOURCE_SYSTEM_ID,
    package_id="P11",
    discoverer_factory="cpdi_source_arcgis:build_discoverer",
    planner_factory="cpdi_source_arcgis:build_snapshot_planner",
    interpreter_factory="cpdi_source_arcgis:build_interpreter",
    table_contract_ids=[contract.contract_id for contract in ARCGIS_TABLE_CONTRACTS],
    default_scan_schedule="0 6 * * 0",
    default_refresh_schedule="0 3 * * 0",
    partitions="asset",
    host_concurrency_key="arcgis:geoportal.dane.gov.co",
)

SOURCE_DESCRIPTOR = ARCGIS_SOURCE_DESCRIPTOR
TABLE_CONTRACTS = ARCGIS_TABLE_CONTRACTS

__all__ = [
    "ARCGIS_HOST_POLICY_ID",
    "ARCGIS_ORCHESTRATION_DESCRIPTOR",
    "ARCGIS_SOURCE_DESCRIPTOR",
    "ARCGIS_SOURCE_SYSTEM_ID",
    "ARCGIS_TABLE_CONTRACTS",
    "HOST_POLICY_REQUIREMENTS",
    "SOURCE_DESCRIPTOR",
    "TABLE_CONTRACTS",
]
