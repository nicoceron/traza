"""Fail-closed company-profile normalization for verified Socrata assets.

The profile registry is declarative and keyed by the complete source identity.
It intentionally does not create legal-status, relationship, or tie claims.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

import pyarrow as pa

from cpdi_contracts import (
    BatchLineage,
    ColumnContract,
    ContractViolation,
    EvidenceRef,
    ParsedBatch,
    SourceAsset,
    TableContract,
    canonical_json_hash,
)
from cpdi_source_socrata.contracts import SOCRATA_SOURCE_SYSTEM_ID
from cpdi_source_socrata.discovery import split_external_identity
from cpdi_source_socrata.normalization import (
    SOCRATA_SILVER_TABLE_CONTRACTS,
    SocrataNormalizationContext,
    SocrataNormalizationError,
)
from cpdi_source_socrata.number_literals import integer_literal

COMPANY_PROFILE_DATASET_ID = "6cat-2gcs"
COMPANY_PROFILE_TABLE_NAME = "silver.supersociedades_company_profiles"
COMPANY_PROFILE_EXTERNAL_ID = f"www.datos.gov.co:{COMPANY_PROFILE_DATASET_ID}"


@dataclass(frozen=True, slots=True)
class SocrataProfileFieldPolicy:
    """One source alias policy and its typed output projection."""

    aliases: tuple[str, ...]
    observed_types: tuple[str, ...]
    output_name: str
    logical_type: str
    required_value: bool = False
    source_literal_name: str | None = None


@dataclass(frozen=True, slots=True)
class SocrataCompanyProfilePolicy:
    """Declarative policy for one exact Socrata company-profile asset."""

    dataset_id: str
    table_name: str
    fields: Mapping[str, SocrataProfileFieldPolicy]
    required_fields: tuple[str, ...]
    coverage_state: str
    coverage_note: str


@dataclass(frozen=True, slots=True)
class NormalizedCompanyProfileBatch:
    """Normalized company profiles with explicit review-gated resolution states."""

    table_contract: TableContract
    batch: pa.RecordBatch
    lineage: BatchLineage
    evidence: tuple[EvidenceRef, ...]
    dataset_id: str
    quality_state: str
    geography_resolution_state: str
    entity_resolution_state: str
    coverage_state: str
    warnings: tuple[str, ...]


def _column(
    name: str,
    logical_type: str,
    description: str,
    *,
    nullable: bool = True,
    source_field: str | None = None,
) -> ColumnContract:
    return ColumnContract(
        name=name,
        logical_type=logical_type,
        nullable=nullable,
        description=description,
        source_field=source_field,
        privacy_class="PUBLIC",
    )


SOCRATA_COMPANY_PROFILE_TABLE_CONTRACT = TableContract(
    contract_id="cpdi.silver.supersociedades_company_profiles.v1",
    contract_version="1.0",
    zone="silver",
    table_name="supersociedades_company_profiles",
    owner_package_id="P09",
    columns=[
        _column("source_dataset_id", "string", "Exact Socrata dataset identity.", nullable=False),
        _column("source_row_id", "string", "Stable Socrata row identity.", nullable=False),
        _column(
            "company_id",
            "string",
            "Source-published NIT; a zero decimal fraction is dropped.",
            nullable=False,
            source_field="nit",
        ),
        _column(
            "company_id_source_literal",
            "string",
            "Unreformatted NIT source literal.",
            nullable=False,
        ),
        _column(
            "company_name",
            "string",
            "Source-published company name.",
            nullable=False,
            source_field="raz_n_social",
        ),
        _column("region", "string", "Source-published region label.", source_field="regi_n"),
        _column(
            "department",
            "string",
            "Source-published domicile department label.",
            source_field="departamento_domicilio",
        ),
        _column(
            "city",
            "string",
            "Source-published domicile city label.",
            source_field="ciudad_domicilio",
        ),
        _column("ciiu", "string", "Source-published CIIU literal.", source_field="ciiu"),
        _column("ciiu_source_literal", "string", "Unreformatted CIIU source literal."),
        _column(
            "macrosector",
            "string",
            "Source-published macrosector label.",
            source_field="macrosector",
        ),
        _column(
            "financial_year",
            "integer",
            "Parsed reporting year from the source year field.",
            nullable=False,
            source_field="a_o_de_corte",
        ),
        _column(
            "financial_year_source_literal",
            "string",
            "Unreformatted source year literal.",
            nullable=False,
        ),
        _column(
            "operating_revenue",
            "float",
            "Source operating revenue, parsed without locale inference.",
            source_field="ingresos_operacionales",
        ),
        _column(
            "operating_revenue_source_literal", "string", "Unreformatted operating revenue literal."
        ),
        _column(
            "profit_loss",
            "float",
            "Source profit/loss, parsed without locale inference.",
            source_field="ganancia_p_rdida",
        ),
        _column("profit_loss_source_literal", "string", "Unreformatted profit/loss literal."),
        _column(
            "total_assets",
            "float",
            "Source total assets, parsed without locale inference.",
            source_field="total_activos",
        ),
        _column("total_assets_source_literal", "string", "Unreformatted total-assets literal."),
        _column(
            "total_liabilities",
            "float",
            "Source total liabilities, parsed without locale inference.",
            source_field="total_pasivos",
        ),
        _column(
            "total_liabilities_source_literal", "string", "Unreformatted total-liabilities literal."
        ),
        _column(
            "total_equity",
            "float",
            "Source total equity, parsed without locale inference.",
            source_field="total_patrimonio",
        ),
        _column("total_equity_source_literal", "string", "Unreformatted total-equity literal."),
        _column("source_asset_id", "string", "P01 source asset identifier.", nullable=False),
        _column("source_revision_id", "string", "Pinned P01 source revision.", nullable=False),
        _column(
            "evidence_id", "string", "Deterministic source evidence identifier.", nullable=False
        ),
        _column(
            "geography_resolution_state",
            "string",
            "P14 geography resolution state.",
            nullable=False,
        ),
        _column(
            "entity_resolution_state",
            "string",
            "Entity-resolution state; exact source ID is not external resolution.",
            nullable=False,
        ),
        _column("quality_state", "string", "P13 quality gate state.", nullable=False),
        _column("coverage_state", "string", "Bounded source coverage state.", nullable=False),
    ],
    key_columns=["source_dataset_id", "source_row_id"],
    partition_columns=["source_dataset_id", "financial_year"],
    write_mode="replace_partition",
    source_dependencies=["cpdi.socrata.row-envelope.v1"],
    quality_rule_ids=[
        "P09.source_schema_observed",
        "P09.public_company_profile_only",
        "P13.provenance_completeness",
        "P14.geography_resolution",
        "P15.entity_resolution",
    ],
)

# Keep the profile facade on the canonical contract used by the generic silver
# normalizer.  The assignment is intentionally by table identity, not source ID.
SOCRATA_COMPANY_PROFILE_TABLE_CONTRACT = next(
    contract
    for contract in SOCRATA_SILVER_TABLE_CONTRACTS
    if contract.table_name == "supersociedades_company_profiles"
)


def _field(
    *aliases: str,
    types: tuple[str, ...],
    output_name: str,
    logical_type: str,
    required_value: bool = False,
    source_literal_name: str | None = None,
) -> SocrataProfileFieldPolicy:
    return SocrataProfileFieldPolicy(
        aliases=aliases,
        observed_types=types,
        output_name=output_name,
        logical_type=logical_type,
        required_value=required_value,
        source_literal_name=source_literal_name,
    )


_TEXT = ("text", "string", "large_string")
_NUMBER_OR_TEXT = ("number", "integer", "int64", "float", "double", "string", "large_string")

SOCRATA_COMPANY_PROFILE_POLICIES: dict[str, SocrataCompanyProfilePolicy] = {
    COMPANY_PROFILE_DATASET_ID: SocrataCompanyProfilePolicy(
        dataset_id=COMPANY_PROFILE_DATASET_ID,
        table_name=COMPANY_PROFILE_TABLE_NAME,
        fields={
            "row_id": _field(
                ":id",
                types=_TEXT,
                output_name="source_row_id",
                logical_type="string",
                required_value=True,
            ),
            "company_id": _field(
                "nit",
                types=_NUMBER_OR_TEXT,
                output_name="company_id",
                logical_type="string",
                required_value=True,
                source_literal_name="company_id_source_literal",
            ),
            "company_name": _field(
                "raz_n_social",
                types=_TEXT,
                output_name="company_name",
                logical_type="string",
                required_value=True,
            ),
            "region": _field("regi_n", types=_TEXT, output_name="region", logical_type="string"),
            "department": _field(
                "departamento_domicilio",
                types=_TEXT,
                output_name="department",
                logical_type="string",
            ),
            "city": _field(
                "ciudad_domicilio", types=_TEXT, output_name="city", logical_type="string"
            ),
            "ciiu": _field(
                "ciiu",
                types=_NUMBER_OR_TEXT,
                output_name="ciiu",
                logical_type="string",
                source_literal_name="ciiu_source_literal",
            ),
            "macrosector": _field(
                "macrosector", types=_TEXT, output_name="macrosector", logical_type="string"
            ),
            "financial_year": _field(
                "a_o_de_corte",
                types=_NUMBER_OR_TEXT,
                output_name="financial_year",
                logical_type="integer",
                required_value=True,
                source_literal_name="financial_year_source_literal",
            ),
            "operating_revenue": _field(
                "ingresos_operacionales",
                types=_NUMBER_OR_TEXT,
                output_name="operating_revenue",
                logical_type="float",
                source_literal_name="operating_revenue_source_literal",
            ),
            "profit_loss": _field(
                "ganancia_p_rdida",
                types=_NUMBER_OR_TEXT,
                output_name="profit_loss",
                logical_type="float",
                source_literal_name="profit_loss_source_literal",
            ),
            "total_assets": _field(
                "total_activos",
                types=_NUMBER_OR_TEXT,
                output_name="total_assets",
                logical_type="float",
                source_literal_name="total_assets_source_literal",
            ),
            "total_liabilities": _field(
                "total_pasivos",
                types=_NUMBER_OR_TEXT,
                output_name="total_liabilities",
                logical_type="float",
                source_literal_name="total_liabilities_source_literal",
            ),
            "total_equity": _field(
                "total_patrimonio",
                types=_NUMBER_OR_TEXT,
                output_name="total_equity",
                logical_type="float",
                source_literal_name="total_equity_source_literal",
            ),
        },
        required_fields=(
            "row_id",
            "company_id",
            "company_name",
            "region",
            "department",
            "city",
            "ciiu",
            "macrosector",
            "financial_year",
            "operating_revenue",
            "profit_loss",
            "total_assets",
            "total_liabilities",
            "total_equity",
        ),
        coverage_state="bounded_observed_year_partitions",
        coverage_note=(
            "40,000 observed rows are partitioned by source year 2021-2024; "
            "no full historical coverage is claimed."
        ),
    )
}

SOCRATA_PROFILE_REGISTRY: dict[str, SocrataCompanyProfilePolicy] = {
    f"{SOCRATA_SOURCE_SYSTEM_ID}:www.datos.gov.co:{dataset_id}": policy
    for dataset_id, policy in SOCRATA_COMPANY_PROFILE_POLICIES.items()
}


def _error(message: str, code: str, *, field: str | None = None) -> SocrataNormalizationError:
    return SocrataNormalizationError(message, code=code, field=field)


def _dataset_id(asset: SourceAsset) -> str:
    if asset.source_system_id != SOCRATA_SOURCE_SYSTEM_ID or not asset.external_id:
        raise _error("Asset is not a canonical Socrata asset.", "DATASET_ID_INVALID")
    try:
        domain, dataset_id = split_external_identity(asset.external_id)
    except (ContractViolation, ValueError) as exc:
        raise _error("Asset external identity is invalid.", "DATASET_ID_INVALID") from exc
    if domain != "www.datos.gov.co":
        raise _error("Asset domain is not the canonical Socrata tenant.", "DATASET_ID_INVALID")
    metadata_id = asset.source_metadata.get("id")
    if metadata_id is not None and metadata_id != dataset_id:
        raise _error("Asset metadata ID disagrees with external identity.", "DATASET_ID_MISMATCH")
    return dataset_id


def _present_field(schema: pa.Schema, policy: SocrataProfileFieldPolicy, semantic: str) -> str:
    present = [alias for alias in policy.aliases if alias in schema.names]
    if len(present) != 1:
        code = "SCHEMA_MISSING_FIELD" if not present else "SCHEMA_AMBIGUOUS_ALIAS"
        raise _error(
            "Required company-profile source field is missing or ambiguous.", code, field=semantic
        )
    source = schema.field(present[0])
    accepted = set(policy.observed_types)
    actual = str(source.type)
    if actual in accepted:
        return present[0]
    if pa.types.is_string(source.type) and accepted.intersection(
        {"string", "large_string", "text"}
    ):
        return present[0]
    if pa.types.is_integer(source.type) and accepted.intersection({"integer", "int64", "number"}):
        return present[0]
    if pa.types.is_floating(source.type) and accepted.intersection({"float", "double", "number"}):
        return present[0]
    raise _error(
        "Observed company-profile field type is unsupported.",
        "SCHEMA_TYPE_MISMATCH",
        field=semantic,
    )


def _scalar(value: Any, *, field: str) -> Any:
    if value is None:
        return None
    if isinstance(value, (dict, list, tuple, set)):
        raise _error("Nested source values are ambiguous.", "SCHEMA_VALUE_AMBIGUOUS", field=field)
    return value


def _text(value: Any, *, field: str, required: bool = False) -> str | None:
    value = _scalar(value, field=field)
    if value is None:
        if required:
            raise _error("Required source value is missing.", "MISSING_REQUIRED_VALUE", field=field)
        return None
    if isinstance(value, bool):
        raise _error("Boolean source value is not valid text.", "SCHEMA_TYPE_MISMATCH", field=field)
    text = str(value)
    if not text:
        if required:
            raise _error("Required source value is empty.", "MISSING_REQUIRED_VALUE", field=field)
        return None
    return text


def _number(value: Any, *, field: str) -> float | None:
    """Parse a plain decimal or the exact dollar-prefixed source shape."""

    literal = _text(value, field=field)
    if literal is None or not literal.strip():
        return None
    candidate = literal.strip()
    if candidate.startswith("$"):
        candidate = candidate[1:]
    if not re.fullmatch(r"[+-]?[0-9]+(?:\.[0-9]+)?", candidate):
        raise _error(
            "Source numeric value is invalid; locale was not inferred.",
            "SCHEMA_TYPE_MISMATCH",
            field=field,
        )
    try:
        parsed = float(Decimal(candidate))
    except (InvalidOperation, ValueError) as exc:
        raise _error(
            "Source numeric value is invalid; locale was not inferred.",
            "SCHEMA_TYPE_MISMATCH",
            field=field,
        ) from exc
    if not math.isfinite(parsed):
        raise _error("Source numeric value is not finite.", "SCHEMA_TYPE_MISMATCH", field=field)
    return parsed


def _year(value: Any, *, field: str) -> tuple[int, str]:
    """Read a ``number`` year; ``"2025"`` and ``"2025.00"`` are the same year."""

    literal = _text(value, field=field, required=True)
    if literal is None:
        raise _error("Source reporting year is missing.", "MISSING_REQUIRED_VALUE", field=field)
    candidate = integer_literal(literal.strip())
    if candidate is None or not re.fullmatch(r"[0-9]{4}", candidate):
        raise _error("Source reporting year is invalid.", "SCHEMA_TYPE_MISMATCH", field=field)
    parsed = int(candidate)
    if not 1900 <= parsed <= 2100:
        raise _error(
            "Source reporting year is outside the accepted range.",
            "SCHEMA_TYPE_MISMATCH",
            field=field,
        )
    return parsed, literal


def _number_identifier(value: Any, *, field: str) -> tuple[str, str]:
    """Read a ``number`` identifier as its exact integer digits plus its source literal.

    ``"899999068"`` and ``"899999068.00"`` both give ``"899999068"``; a non-zero
    fraction such as ``"899999068.50"`` is not an identifier and fails closed.
    """

    literal = _text(value, field=field, required=True)
    digits = integer_literal(literal)
    if literal is None or digits is None:
        raise _error(
            "Source company identifier is not an exact integer.",
            "SCHEMA_TYPE_MISMATCH",
            field=field,
        )
    return digits, literal


def _protected_profile_field(name: str) -> bool:
    normalized = re.sub(r"[^a-z0-9]+", "_", name.casefold()).strip("_")
    if normalized in {
        "supervisor",
        "representante_legal",
        "nombre_representante_legal",
        "documento_personal",
        "numero_de_cedula",
        "correo",
        "correo_electronico",
        "telefono",
        "direccion",
        "numero_de_cuenta",
    }:
        return True
    tokens = set(normalized.split("_"))
    return bool(
        tokens.intersection({"correo", "email", "telefono", "phone", "cedula", "documento"})
    )


class SocrataCompanyProfileNormalizer:
    """Normalize registered public company profiles without source-ID branches."""

    def __init__(self, policies: Mapping[str, SocrataCompanyProfilePolicy] | None = None) -> None:
        self._policies = dict(policies or SOCRATA_COMPANY_PROFILE_POLICIES)

    @property
    def policies(self) -> Mapping[str, SocrataCompanyProfilePolicy]:
        return self._policies

    def normalize(
        self,
        parsed_batch: ParsedBatch,
        context: SocrataNormalizationContext,
    ) -> NormalizedCompanyProfileBatch:
        dataset_id = _dataset_id(context.source_asset)
        policy = self._policies.get(dataset_id)
        if policy is None:
            raise _error(
                "Dataset is not in the bounded company-profile registry.", "DATASET_UNSUPPORTED"
            )
        if context.source_revision.asset_id != context.source_asset.asset_id:
            raise _error(
                "Source revision does not belong to the source asset.", "PROVENANCE_MISMATCH"
            )
        if (
            parsed_batch.lineage.source_asset_id != context.source_asset.asset_id
            or parsed_batch.lineage.source_revision_id != context.source_revision.revision_id
        ):
            raise _error(
                "Parsed batch lineage does not match source context.", "PROVENANCE_MISMATCH"
            )
        if not context.evidence:
            raise _error(
                "Company-profile normalization requires source evidence.", "EVIDENCE_REQUIRED"
            )
        if not any(
            item.source_revision_id == context.source_revision.revision_id
            and item.evidence_type in {"source_revision", "source_manifest"}
            for item in context.evidence
        ):
            raise _error("Evidence must bind to the source revision.", "EVIDENCE_MISMATCH")
        if not isinstance(parsed_batch.batch, pa.RecordBatch):
            raise _error("Parsed batch must contain an Arrow RecordBatch.", "ARROW_REQUIRED")

        protected = sorted(
            name for name in parsed_batch.batch.schema.names if _protected_profile_field(name)
        )
        if protected:
            raise _error(
                "Input batch contains personal/contact or role fields.", "PERSONAL_ROW_RISK"
            )
        source_fields = {
            semantic: _present_field(parsed_batch.batch.schema, field, semantic)
            for semantic, field in policy.fields.items()
        }
        contract = SOCRATA_COMPANY_PROFILE_TABLE_CONTRACT
        evidence_id = f"socrata-company-profile-{
            canonical_json_hash(
                {
                    'dataset_id': dataset_id,
                    'asset_id': str(context.source_asset.asset_id),
                    'revision_id': str(context.source_revision.revision_id),
                    'source_row_start': parsed_batch.lineage.source_row_start,
                    'source_row_end': parsed_batch.lineage.source_row_end,
                    'table': contract.contract_id,
                }
            )[:32]
        }"
        synthetic_evidence = EvidenceRef(
            evidence_id=evidence_id,
            evidence_type="source_revision",
            object_id=str(context.source_asset.asset_id),
            source_revision_id=context.source_revision.revision_id,
            label="Deterministic Socrata company-profile normalization evidence",
            access_class=context.source_asset.access_class,
            as_of=context.source_revision.retrieved_at,
            uri=str(context.source_asset.canonical_url),
        )

        output: list[dict[str, Any]] = []
        for row in parsed_batch.batch.to_pylist():
            source_row_id = _text(row.get(source_fields["row_id"]), field="row_id", required=True)
            company_id, company_id_literal = _number_identifier(
                row.get(source_fields["company_id"]), field="company_id"
            )
            company_name = _text(
                row.get(source_fields["company_name"]), field="company_name", required=True
            )
            year, year_literal = _year(
                row.get(source_fields["financial_year"]), field="financial_year"
            )
            item: dict[str, Any] = {
                "source_dataset_id": dataset_id,
                "source_row_id": source_row_id,
                "company_id": company_id,
                "company_id_source_literal": company_id_literal,
                "company_name": company_name,
                "region": _text(row.get(source_fields["region"]), field="region"),
                "department": _text(row.get(source_fields["department"]), field="department"),
                "city": _text(row.get(source_fields["city"]), field="city"),
                "ciiu": _text(row.get(source_fields["ciiu"]), field="ciiu"),
                "ciiu_source_literal": _text(row.get(source_fields["ciiu"]), field="ciiu"),
                "macrosector": _text(row.get(source_fields["macrosector"]), field="macrosector"),
                "financial_year": year,
                "financial_year_source_literal": year_literal,
            }
            for semantic in (
                "operating_revenue",
                "profit_loss",
                "total_assets",
                "total_liabilities",
                "total_equity",
            ):
                literal = _text(row.get(source_fields[semantic]), field=semantic)
                item[semantic] = _number(literal, field=semantic)
                item[f"{semantic}_source_literal"] = literal
            item.update(
                source_asset_id=str(context.source_asset.asset_id),
                source_revision_id=str(context.source_revision.revision_id),
                evidence_id=evidence_id,
                geography_resolution_state="unresolved_pending_p14",
                entity_resolution_state="source_exact_identifier_unresolved_external",
                quality_state="review_required",
                coverage_state=policy.coverage_state,
            )
            output.append(item)

        arrays = []
        fields = []
        for column in contract.columns:
            values = [item[column.name] for item in output]
            arrow_type = (
                pa.int64()
                if column.logical_type == "integer"
                else pa.float64()
                if column.logical_type == "float"
                else pa.string()
            )
            arrays.append(pa.array(values, type=arrow_type))
            fields.append(pa.field(column.name, arrow_type, nullable=column.nullable))
        normalized = pa.RecordBatch.from_arrays(arrays, schema=pa.schema(fields))
        lineage = parsed_batch.lineage.model_copy(
            update={
                "parser_id": "cpdi-source-socrata.company-profile-normalizer",
                "parser_version": "1.0.0",
            }
        )
        return NormalizedCompanyProfileBatch(
            table_contract=contract,
            batch=normalized,
            lineage=lineage,
            evidence=(*context.evidence, synthetic_evidence),
            dataset_id=dataset_id,
            quality_state="review_required",
            geography_resolution_state="unresolved_pending_p14",
            entity_resolution_state="source_exact_identifier_unresolved_external",
            coverage_state=policy.coverage_state,
            warnings=(
                policy.coverage_note,
                "No legal status, relationship, or tie inference is emitted.",
            ),
        )

    def normalize_arrow(
        self,
        batch: pa.RecordBatch,
        context: SocrataNormalizationContext,
        *,
        lineage: BatchLineage,
        parsed_contract: TableContract | None = None,
    ) -> NormalizedCompanyProfileBatch:
        if not isinstance(batch, pa.RecordBatch):
            raise _error(
                "Company-profile normalization requires an Arrow RecordBatch.", "ARROW_REQUIRED"
            )
        return self.normalize(
            ParsedBatch(
                contract=parsed_contract or contract_for_company_profile_input(),
                batch=batch,
                lineage=lineage,
            ),
            context,
        )


def contract_for_company_profile_input() -> TableContract:
    """Return the P09 row-envelope contract without mutating the registry."""

    from cpdi_source_socrata.contracts import SOCRATA_TABLE_CONTRACTS

    return SOCRATA_TABLE_CONTRACTS[1]


SOCRATA_COMPANY_PROFILE_NORMALIZER = SocrataCompanyProfileNormalizer()


def normalize_socrata_company_profile(
    parsed_batch: ParsedBatch,
    context: SocrataNormalizationContext,
) -> NormalizedCompanyProfileBatch:
    """Normalize one verified public company-profile batch."""

    return SOCRATA_COMPANY_PROFILE_NORMALIZER.normalize(parsed_batch, context)


__all__ = [
    "COMPANY_PROFILE_DATASET_ID",
    "COMPANY_PROFILE_EXTERNAL_ID",
    "COMPANY_PROFILE_TABLE_NAME",
    "SOCRATA_COMPANY_PROFILE_NORMALIZER",
    "SOCRATA_COMPANY_PROFILE_POLICIES",
    "SOCRATA_COMPANY_PROFILE_TABLE_CONTRACT",
    "SOCRATA_PROFILE_REGISTRY",
    "NormalizedCompanyProfileBatch",
    "SocrataCompanyProfileNormalizer",
    "SocrataCompanyProfilePolicy",
    "SocrataProfileFieldPolicy",
    "contract_for_company_profile_input",
    "normalize_socrata_company_profile",
]
