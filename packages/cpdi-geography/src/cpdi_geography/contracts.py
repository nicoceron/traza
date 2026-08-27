"""Frozen geography table contracts and read-only analytical views."""

from cpdi_contracts import ApprovedView, ColumnContract, TableContract


def _column(
    name: str,
    logical_type: str,
    *,
    nullable: bool = False,
    description: str,
) -> ColumnContract:
    return ColumnContract(
        name=name,
        logical_type=logical_type,
        nullable=nullable,
        description=description,
    )


GEOGRAPHY_TABLE_CONTRACTS = (
    TableContract(
        contract_id="cpdi.geography.unit.v1",
        contract_version="1.0",
        zone="gold",
        table_name="geography_unit",
        owner_package_id="P14",
        columns=[
            _column("geography_id", "string", description="Stable conceptual geography ID."),
            _column("country_code", "string", description="ISO country code."),
            _column("geography_level", "string", description="Administrative/statistical level."),
            _column(
                "parent_geography_id",
                "string",
                nullable=True,
                description="Stable parent geography ID.",
            ),
            _column("current_preferred_name", "string", description="Current reviewed label."),
            _column("status", "string", description="Current unit lifecycle status."),
        ],
        key_columns=["geography_id"],
        partition_columns=["country_code", "geography_level"],
        write_mode="merge",
        source_dependencies=["cpdi.divipola.reference.v1"],
        quality_rule_ids=["geography.unit.identity", "geography.unit.hierarchy"],
    ),
    TableContract(
        contract_id="cpdi.geography.identifier.v1",
        contract_version="1.0",
        zone="gold",
        table_name="geography_identifier",
        owner_package_id="P14",
        columns=[
            _column(
                "geography_identifier_id", "string", description="Stable identifier record ID."
            ),
            _column("geography_id", "string", description="Stable geography ID."),
            _column("identifier_scheme", "string", description="Explicit code scheme."),
            _column(
                "identifier_value",
                "string",
                description="Literal code; leading zeroes are retained.",
            ),
            _column("valid_from", "date", nullable=True, description="Inclusive validity start."),
            _column("valid_to", "date", nullable=True, description="Inclusive validity end."),
            _column("source_revision_id", "string", description="Source revision provenance."),
            _column("assertion_type", "string", description="Source/review assertion type."),
        ],
        key_columns=["geography_identifier_id"],
        partition_columns=["identifier_scheme"],
        write_mode="append",
        source_dependencies=["cpdi.geography.unit.v1"],
        quality_rule_ids=["geography.identifier.literal", "geography.identifier.effective_range"],
    ),
    TableContract(
        contract_id="cpdi.geography.version.v1",
        contract_version="1.0",
        zone="gold",
        table_name="geography_version",
        owner_package_id="P14",
        columns=[
            _column("geography_version_id", "string", description="Versioned reference-set ID."),
            _column("geography_id", "string", description="Stable geography ID."),
            _column("scheme", "string", description="Reference scheme."),
            _column("code", "string", description="Literal version-specific code."),
            _column("name", "string", description="Version-specific label."),
            _column("geography_level", "string", description="Administrative/statistical level."),
            _column(
                "parent_geography_id",
                "string",
                nullable=True,
                description="Version-aware parent stable ID.",
            ),
            _column(
                "effective_from", "date", nullable=True, description="Inclusive validity start."
            ),
            _column("effective_to", "date", nullable=True, description="Inclusive validity end."),
            _column("source_revision_id", "string", description="Source revision provenance."),
            _column("review_status", "string", description="Promotion/review state."),
        ],
        key_columns=["geography_version_id", "geography_id"],
        partition_columns=["scheme", "geography_version_id"],
        write_mode="append",
        source_dependencies=["cpdi.geography.unit.v1", "cpdi.geography.identifier.v1"],
        quality_rule_ids=["geography.version.effective_range", "geography.version.parent"],
    ),
    TableContract(
        contract_id="cpdi.geography.geometry_revision.v1",
        contract_version="1.0",
        zone="gold",
        table_name="geometry_revision",
        owner_package_id="P14",
        columns=[
            _column(
                "geometry_revision_id", "string", description="Immutable geometry revision ID."
            ),
            _column(
                "geography_version_id",
                "string",
                nullable=True,
                description="Associated geography reference version.",
            ),
            _column("source_revision_id", "string", description="Source revision provenance."),
            _column("source_record_id", "string", description="Literal source feature ID."),
            _column("source_crs", "string", description="Observed source CRS."),
            _column("normalized_crs", "string", description="Approved normalized CRS."),
            _column("geometry_wkb", "binary", nullable=True, description="Normalized geometry."),
            _column("is_valid", "boolean", description="Post-normalization validity."),
            _column("repair_applied", "boolean", description="Whether explicit repair ran."),
            _column("area_normalized_m2", "float", nullable=True, description="Measured area."),
            _column("row_hash", "string", description="Deterministic row fingerprint."),
        ],
        key_columns=["geometry_revision_id", "source_record_id"],
        partition_columns=["geography_version_id"],
        write_mode="append",
        source_dependencies=["cpdi.arcgis.feature.raw.v1", "cpdi.geography.version.v1"],
        quality_rule_ids=[
            "geography.geometry.crs",
            "geography.geometry.validity",
            "geography.geometry.area",
        ],
    ),
    TableContract(
        contract_id="cpdi.geography.crosswalk.v1",
        contract_version="1.0",
        zone="gold",
        table_name="geography_crosswalk",
        owner_package_id="P14",
        columns=[
            _column("geography_crosswalk_id", "string", description="Stable crosswalk edge ID."),
            _column("source_geography_id", "string", description="Source stable geography ID."),
            _column("target_version_id", "string", description="Target reference version ID."),
            _column("target_geography_id", "string", description="Target stable geography ID."),
            _column("relation", "string", description="Same/split/merge/overlap relation."),
            _column("weight", "float", nullable=True, description="Reviewed allocation weight."),
            _column("method", "string", description="Explicit crosswalk method."),
            _column(
                "review_status", "string", description="Review state; only approved edges resolve."
            ),
            _column(
                "source_revision_id",
                "string",
                nullable=True,
                description="Supporting source revision.",
            ),
        ],
        key_columns=["geography_crosswalk_id"],
        partition_columns=["target_version_id"],
        write_mode="append",
        source_dependencies=["cpdi.geography.version.v1"],
        quality_rule_ids=["geography.crosswalk.reviewed", "geography.crosswalk.weights"],
    ),
)


_GEOGRAPHY_CURRENT_COLUMNS = [
    _column("geography_id", "string", description="Stable geography ID."),
    _column("scheme", "string", description="Explicit code scheme."),
    _column("code", "string", description="Literal code."),
    _column("name", "string", description="Version-specific name."),
    _column("level", "string", description="Geography level."),
    _column("parent_geography_id", "string", nullable=True, description="Parent geography ID."),
    _column("geography_version_id", "string", description="Effective reference version."),
    _column("valid_from", "date", nullable=True, description="Inclusive validity start."),
    _column("valid_to", "date", nullable=True, description="Inclusive validity end."),
    _column("source_revision_id", "string", description="Reference source revision."),
]

GEOGRAPHY_APPROVED_VIEWS = (
    ApprovedView(
        view_name="gold.geography_current",
        owner_package_id="P14",
        contract_version="1.0",
        allowed_roles=["analyst", "reviewer", "admin", "agent"],
        columns=_GEOGRAPHY_CURRENT_COLUMNS,
        max_default_rows=100,
        evidence_columns=["source_revision_id", "geography_version_id"],
    ),
    ApprovedView(
        view_name="gold.geography_history",
        owner_package_id="P14",
        contract_version="1.0",
        allowed_roles=["analyst", "reviewer", "admin", "agent"],
        columns=_GEOGRAPHY_CURRENT_COLUMNS,
        max_default_rows=100,
        evidence_columns=["source_revision_id", "geography_version_id"],
    ),
    ApprovedView(
        view_name="gold.geography_crosswalks",
        owner_package_id="P14",
        contract_version="1.0",
        allowed_roles=["analyst", "reviewer", "admin", "agent"],
        columns=[
            _column("source_geography_id", "string", description="Source geography ID."),
            _column("target_version_id", "string", description="Target version ID."),
            _column("target_geography_id", "string", description="Target geography ID."),
            _column("relation", "string", description="Reviewed territorial relation."),
            _column("weight", "float", nullable=True, description="Allocation weight."),
            _column("review_status", "string", description="Crosswalk review state."),
            _column("source_revision_id", "string", nullable=True, description="Source revision."),
        ],
        max_default_rows=100,
        evidence_columns=["source_revision_id"],
    ),
)


__all__ = ["GEOGRAPHY_APPROVED_VIEWS", "GEOGRAPHY_TABLE_CONTRACTS"]
