"""Bounded Company 360 source-to-graph orchestration adapter.

The adapter owns the sequencing contract for a small organization-only lane but
does not own an HTTP client, object store, or database.  Production callers
inject P07/P03/P13-compatible adapters; tests inject recorded public Socrata
responses.  Raw evidence is committed before normalization, and all scratch
paths are registered with an explicit cleanup receipt.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Literal, Protocol
from urllib.parse import urlparse

import pyarrow as pa

from cpdi_contracts import (
    BatchLineage,
    ContractViolation,
    EvidenceRef,
    HashRef,
    ParsedBatch,
    SourceAsset,
    SourceRevisionSummary,
    canonical_json_hash,
)
from cpdi_metrics import (
    COMPANY_PROFILE_DATASET_ID,
    SECOP_CONTRACT_DATASET_ID,
    SECOP_PROVIDER_REGISTRY_DATASET_ID,
    CompanyCounterpartyGraph,
    build_company_counterparty_graph,
    normalize_company_nit,
)
from cpdi_source_socrata import (
    SOCRATA_SOURCE_SYSTEM_ID,
    SOCRATA_TABLE_CONTRACTS,
    SocrataNormalizationContext,
    normalize_socrata_silver,
)

COMPANY_COUNTERPARTY_LANE_ID = "company-counterparty"
COMPANY_COUNTERPARTY_LANE_VERSION = "1.0.0"
COMPANY_COUNTERPARTY_HOST = "www.datos.gov.co"
COMPANY_COUNTERPARTY_HOST_POLICY_ID = "socrata-www-datos-gov-co-v1"

_NIT_PATTERN = re.compile(r"^[0-9]+(?:[.-][0-9]+)*$")
_PROVIDER_CODE_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$")
_ISO_DATE_TEXT = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
_ISO_DATETIME_TEXT = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}[T ]"
    r"[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?"
    r"(?:Z|[+-][0-9]{2}:[0-9]{2})?$"
)
_FORBIDDEN_FIELD_TOKENS = frozenset(
    {
        "account",
        "address",
        "bank",
        "birth",
        "cedula",
        "contact",
        "correo",
        "document",
        "email",
        "fax",
        "phone",
        "personal",
        "representante",
        "supervisor",
        "telefono",
    }
)
_SOCRATA_SYSTEM_COLUMNS = frozenset({":id", ":version", ":created_at", ":updated_at"})
_CANONICAL_ASSET_BINDINGS: Mapping[str, Mapping[str, object]] = {
    "company_profile": {
        "dataset_id": COMPANY_PROFILE_DATASET_ID,
        "asset_id": "ast_f2a2edd78728dab80274b65d4bea7ccf",
        "table_name": "silver.supersociedades_company_profiles",
        "source_url": (
            f"https://{COMPANY_COUNTERPARTY_HOST}/resource/{COMPANY_PROFILE_DATASET_ID}.json"
        ),
        "filter_field": "nit",
        "date_field": "a_o_de_corte",
        "date_encoding": "year",
        "columns": (
            ":id",
            "nit",
            "raz_n_social",
            "regi_n",
            "departamento_domicilio",
            "ciudad_domicilio",
            "ciiu",
            "macrosector",
            "ingresos_operacionales",
            "ganancia_p_rdida",
            "total_activos",
            "total_pasivos",
            "total_patrimonio",
            "a_o_de_corte",
        ),
    },
    "provider_registry": {
        "dataset_id": SECOP_PROVIDER_REGISTRY_DATASET_ID,
        "asset_id": "ast_39ec3b73d3689d6cde9c9bbbaa4a7d5a",
        "table_name": "silver.secop_procurement_demand",
        "source_url": (
            f"https://{COMPANY_COUNTERPARTY_HOST}/resource/{SECOP_PROVIDER_REGISTRY_DATASET_ID}.json"
        ),
        "filter_field": "nit",
        "date_field": None,
        "date_encoding": None,
        "columns": (
            ":id",
            "codigo",
            "nombre",
            "nit",
            "es_entidad",
            "es_grupo",
            "esta_activa",
            "fecha_creacion",
            "codigo_categoria_principal",
            "descripcion_categoria_principal",
            "pais",
            "departamento",
            "municipio",
            "tipo_empresa",
            "espyme",
        ),
    },
    "procurement_contracts": {
        "dataset_id": SECOP_CONTRACT_DATASET_ID,
        "asset_id": "ast_f41a7c4aa3f7d32069591e3b937e219c",
        "table_name": "silver.secop_procurement_demand",
        "source_url": (
            f"https://{COMPANY_COUNTERPARTY_HOST}/resource/{SECOP_CONTRACT_DATASET_ID}.json"
        ),
        "filter_field": "codigo_proveedor",
        "date_field": "fecha_de_firma",
        "date_encoding": "iso_date",
        "columns": (
            ":id",
            "nit_entidad",
            "nombre_entidad",
            "departamento",
            "ciudad",
            "fecha_de_firma",
            "valor_del_contrato",
            "codigo_proveedor",
            "proveedor_adjudicado",
            "estado_contrato",
        ),
    },
}


class CompanyCounterpartyOrchestrationError(ContractViolation):
    """Safe, fail-closed error for the bounded orchestration lane."""


@dataclass(frozen=True, slots=True)
class CompanyCounterpartyRequest:
    """Public organization request accepted by the internal lane."""

    request_id: str
    company_nit: str
    period_start: date
    period_end: date
    max_rows: int = 5_000
    max_bytes: int = 25_000_000
    max_pages: int = 10

    def __post_init__(self) -> None:
        if (
            not isinstance(self.request_id, str)
            or not self.request_id.strip()
            or len(self.request_id) > 200
        ):
            _fail("COMPANY_COUNTERPARTY_REQUEST_INVALID", "Request ID is invalid.")
        if not isinstance(self.company_nit, str) or not _NIT_PATTERN.fullmatch(
            self.company_nit.strip()
        ):
            _fail("COMPANY_COUNTERPARTY_IDENTIFIER_INVALID", "Company NIT is invalid.")
        normalize_company_nit(self.company_nit)
        if not isinstance(self.period_start, date) or not isinstance(self.period_end, date):
            _fail("COMPANY_COUNTERPARTY_PERIOD_INVALID", "Company-counterparty period is invalid.")
        if self.period_end < self.period_start:
            _fail("COMPANY_COUNTERPARTY_PERIOD_INVALID", "Company-counterparty period is reversed.")
        if not 1 <= self.max_rows <= 100_000:
            _fail(
                "COMPANY_COUNTERPARTY_ROW_BOUND_INVALID",
                "Company-counterparty row bound is invalid.",
            )
        if not 1_024 <= self.max_bytes <= 256 * 1024 * 1024:
            _fail(
                "COMPANY_COUNTERPARTY_BYTE_BOUND_INVALID",
                "Company-counterparty byte bound is invalid.",
            )
        if not 1 <= self.max_pages <= 100:
            _fail(
                "COMPANY_COUNTERPARTY_PAGE_BOUND_INVALID",
                "Company-counterparty page bound is invalid.",
            )


@dataclass(frozen=True, slots=True)
class CompanyCounterpartySourcePolicy:
    """Allowlisted source asset and source-field projection policy."""

    dataset_id: str
    asset_id: str
    role: Literal["company_profile", "provider_registry", "procurement_contracts"]
    table_name: str
    source_url: str
    filter_field: str
    date_field: str | None
    date_encoding: Literal["year", "iso_date"] | None
    columns: tuple[str, ...]
    coverage_state: str


@dataclass(frozen=True, slots=True)
class CompanyCounterpartyActivation:
    """Validated release policy for the bounded source lane."""

    schema_version: str
    source_system_id: str
    host: str
    host_policy_id: str
    max_rows: int
    max_bytes: int
    max_pages: int
    max_provider_codes: int
    assets: tuple[CompanyCounterpartySourcePolicy, ...]
    raw_or_bronze_public_api: bool
    allow_name_only_auto_merge: bool
    pattern_signal_status: Literal["review_required"]
    live_network_default: bool

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> CompanyCounterpartyActivation:
        if value.get("schema_version") != "1.0":
            _fail(
                "COMPANY_COUNTERPARTY_ACTIVATION_VERSION",
                "Activation policy version is unsupported.",
            )
        if value.get("source_system_id") != SOCRATA_SOURCE_SYSTEM_ID:
            _fail(
                "COMPANY_COUNTERPARTY_SOURCE_SYSTEM", "Activation policy source system is invalid."
            )
        if value.get("host_policy_id") != COMPANY_COUNTERPARTY_HOST_POLICY_ID:
            _fail(
                "COMPANY_COUNTERPARTY_HOST_POLICY",
                "Activation policy host policy is not the canonical company-counterparty policy.",
            )
        host_allowlist = value.get("host_allowlist")
        if host_allowlist != [COMPANY_COUNTERPARTY_HOST]:
            _fail(
                "COMPANY_COUNTERPARTY_HOST_ALLOWLIST",
                "Activation policy must allow only the canonical Socrata host.",
            )
        bounds = value.get("bounds")
        if not isinstance(bounds, Mapping):
            _fail("COMPANY_COUNTERPARTY_ACTIVATION_BOUNDS", "Activation policy bounds are missing.")
        assets_value = value.get("assets")
        if not isinstance(assets_value, list) or not assets_value:
            _fail("COMPANY_COUNTERPARTY_ACTIVATION_ASSETS", "Activation policy assets are missing.")
        assets: list[CompanyCounterpartySourcePolicy] = []
        roles: set[str] = set()
        datasets: set[str] = set()
        for item in assets_value:
            if not isinstance(item, Mapping):
                _fail(
                    "COMPANY_COUNTERPARTY_ACTIVATION_ASSET", "Activation policy asset is invalid."
                )
            role = item.get("role")
            if (
                not isinstance(role, str)
                or role
                not in {
                    "company_profile",
                    "provider_registry",
                    "procurement_contracts",
                }
                or role in roles
            ):
                _fail(
                    "COMPANY_COUNTERPARTY_ACTIVATION_ROLE",
                    "Activation policy asset role is invalid.",
                )
            columns = item.get("columns")
            if (
                not isinstance(columns, list)
                or not columns
                or any(not isinstance(column, str) for column in columns)
            ):
                _fail(
                    "COMPANY_COUNTERPARTY_ACTIVATION_COLUMNS",
                    "Activation policy columns are invalid.",
                )
            _assert_public_columns(columns)
            _assert_canonical_asset_binding(item, role, columns)
            source_url = item.get("source_url")
            if not isinstance(source_url, str) or not _is_canonical_resource_url(
                source_url, str(item.get("dataset_id"))
            ):
                _fail(
                    "COMPANY_COUNTERPARTY_ACTIVATION_URL",
                    "Activation policy source URL is invalid.",
                )
            date_field = item.get("date_field")
            date_encoding = item.get("date_encoding")
            if date_field is None:
                if date_encoding is not None:
                    _fail(
                        "COMPANY_COUNTERPARTY_ACTIVATION_DATE",
                        "Date encoding requires a date field.",
                    )
            elif not isinstance(date_encoding, str) or date_encoding not in {"year", "iso_date"}:
                _fail(
                    "COMPANY_COUNTERPARTY_ACTIVATION_DATE",
                    "Activation policy date encoding is invalid.",
                )
            filter_field = _required_text(item, "filter_field")
            if filter_field not in columns:
                _fail(
                    "COMPANY_COUNTERPARTY_ACTIVATION_FILTER",
                    "Activation policy filter field is not allowlisted.",
                    field=filter_field,
                )
            if date_field is not None and date_field not in columns:
                _fail(
                    "COMPANY_COUNTERPARTY_ACTIVATION_DATE",
                    "Activation policy date field is not allowlisted.",
                    field=str(date_field),
                )
            assets.append(
                CompanyCounterpartySourcePolicy(
                    dataset_id=_required_text(item, "dataset_id"),
                    asset_id=_required_text(item, "asset_id"),
                    role=role,
                    table_name=_required_text(item, "table_name"),
                    source_url=source_url,
                    filter_field=filter_field,
                    date_field=date_field,
                    date_encoding=date_encoding,
                    columns=tuple(columns),
                    coverage_state=_required_text(item, "coverage_state"),
                )
            )
            roles.add(role)
            datasets.add(str(item.get("dataset_id")))
        if {
            COMPANY_PROFILE_DATASET_ID,
            SECOP_PROVIDER_REGISTRY_DATASET_ID,
            SECOP_CONTRACT_DATASET_ID,
        } - datasets:
            _fail(
                "COMPANY_COUNTERPARTY_ACTIVATION_ASSETS",
                "Required company-counterparty assets are not allowlisted.",
            )
        policy = value.get("policy")
        if not isinstance(policy, Mapping):
            _fail(
                "COMPANY_COUNTERPARTY_ACTIVATION_POLICY", "Activation policy controls are missing."
            )
        if policy.get("raw_or_bronze_public_api") is not False:
            _fail(
                "COMPANY_COUNTERPARTY_RAW_EXPOSURE",
                "Raw and Bronze data cannot be public API output.",
            )
        if policy.get("allow_name_only_auto_merge") is not False:
            _fail("COMPANY_COUNTERPARTY_NAME_MERGE", "Name-only entity merging is not allowed.")
        if policy.get("pattern_signal_status") != "review_required":
            _fail(
                "COMPANY_COUNTERPARTY_SIGNAL_STATUS", "Pattern signals must remain review-required."
            )
        return cls(
            schema_version="1.0",
            source_system_id=SOCRATA_SOURCE_SYSTEM_ID,
            host=COMPANY_COUNTERPARTY_HOST,
            host_policy_id=COMPANY_COUNTERPARTY_HOST_POLICY_ID,
            max_rows=_bounded_int(bounds, "max_rows", 1, 100_000),
            max_bytes=_bounded_int(bounds, "max_bytes", 1_024, 256 * 1024 * 1024),
            max_pages=_bounded_int(bounds, "max_pages", 1, 100),
            max_provider_codes=_bounded_int(bounds, "max_provider_codes", 1, 100),
            assets=tuple(sorted(assets, key=lambda item: item.role)),
            raw_or_bronze_public_api=False,
            allow_name_only_auto_merge=False,
            pattern_signal_status="review_required",
            live_network_default=bool(value.get("live_network_default", False)),
        )


def load_activation_policy(path: Path) -> CompanyCounterpartyActivation:
    """Load and validate one explicit release activation file."""

    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CompanyCounterpartyOrchestrationError(
            "Company-counterparty activation policy could not be read.",
            code="COMPANY_COUNTERPARTY_ACTIVATION_READ_FAILED",
        ) from exc
    if not isinstance(value, Mapping):
        _fail("COMPANY_COUNTERPARTY_ACTIVATION_FORMAT", "Activation policy must be a JSON object.")
    return CompanyCounterpartyActivation.from_mapping(value)


@dataclass(frozen=True, slots=True)
class SourceFilter:
    """Typed source predicate; callers cannot provide raw SoQL."""

    field: str
    operator: Literal["eq", "gte", "lte", "normalized_nit_eq"]
    value: str

    def to_dict(self) -> dict[str, str]:
        return {"field": self.field, "operator": self.operator, "value": self.value}


@dataclass(frozen=True, slots=True)
class SourceFetchRequest:
    """P07-facing bounded request plan for one allowlisted Socrata asset."""

    source_system_id: str
    host_policy_id: str
    dataset_id: str
    asset_id: str
    url: str
    columns: tuple[str, ...]
    filters: tuple[SourceFilter, ...]
    max_rows: int
    max_bytes: int
    max_pages: int
    idempotency_key: str

    def to_dict(self) -> dict[str, object]:
        return {
            "source_system_id": self.source_system_id,
            "host_policy_id": self.host_policy_id,
            "dataset_id": self.dataset_id,
            "asset_id": self.asset_id,
            "url": self.url,
            "columns": list(self.columns),
            "filters": [item.to_dict() for item in self.filters],
            "max_rows": self.max_rows,
            "max_bytes": self.max_bytes,
            "max_pages": self.max_pages,
            "idempotency_key": self.idempotency_key,
        }

    def to_receipt_dict(self) -> dict[str, object]:
        """Return a receipt-safe request shape without identifier literals."""

        return {
            "source_system_id": self.source_system_id,
            "host_policy_id": self.host_policy_id,
            "dataset_id": self.dataset_id,
            "asset_id": self.asset_id,
            "url": self.url,
            "columns": list(self.columns),
            "filters": [{"field": item.field, "operator": item.operator} for item in self.filters],
            "max_rows": self.max_rows,
            "max_bytes": self.max_bytes,
            "max_pages": self.max_pages,
            "idempotency_key_hash": canonical_json_hash(self.idempotency_key),
        }


@dataclass(frozen=True, slots=True)
class CompanyCounterpartyPlan:
    request: CompanyCounterpartyRequest
    activation: CompanyCounterpartyActivation
    requests: tuple[SourceFetchRequest, ...]
    plan_hash: str

    def to_dict(self) -> dict[str, object]:
        return {
            "lane_id": COMPANY_COUNTERPARTY_LANE_ID,
            "lane_version": COMPANY_COUNTERPARTY_LANE_VERSION,
            "request_id": self.request.request_id,
            "period_start": self.request.period_start.isoformat(),
            "period_end": self.request.period_end.isoformat(),
            "requests": [item.to_receipt_dict() for item in self.requests],
            "plan_hash": self.plan_hash,
        }


@dataclass(frozen=True, slots=True)
class BoundedSocrataResponse:
    """Response delivered by an injected P07 or recorded fixture adapter."""

    source_system_id: str
    dataset_id: str
    asset_id: str
    revision_id: str
    url: str
    status_code: int
    content_type: str
    body: bytes
    rows: tuple[Mapping[str, Any], ...]
    retrieved_at: datetime
    source_updated_at: datetime | None = None
    schema_hash: str | None = None
    page_count: int = 1
    scratch_paths: tuple[Path, ...] = ()


class BoundedSocrataSourceReader(Protocol):
    """P07 adapter boundary; this module never instantiates an HTTP client."""

    def fetch(self, request: SourceFetchRequest) -> BoundedSocrataResponse: ...


class RawEvidenceWriter(Protocol):
    """P03/P07 raw-preservation boundary."""

    def preserve(
        self,
        *,
        response: BoundedSocrataResponse,
        manifest: Mapping[str, object],
    ) -> str | RawEvidenceCommit: ...


@dataclass(frozen=True, slots=True)
class RawEvidenceCommit:
    """Managed P03/P07 raw commit and its catalog-registered revision."""

    raw_commit_id: str
    revision_id: str
    manifest_hash: str


@dataclass(frozen=True, slots=True)
class QualityDecision:
    """P13 result required before rows can enter the graph."""

    decision_id: str
    status: Literal["pass", "warning", "fail"]
    rule_version: str
    reason_codes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class SourceNormalizationIssue:
    """Safe aggregate for an optional source value excluded from transient Silver."""

    issue_id: str
    dataset_id: str
    revision_id: str
    field: str
    code: Literal["optional_source_value_quarantined"]
    affected_rows: int
    review_required: Literal[True] = True

    def to_dict(self) -> dict[str, object]:
        return {
            "issue_id": self.issue_id,
            "dataset_id": self.dataset_id,
            "revision_id": self.revision_id,
            "field": self.field,
            "code": self.code,
            "affected_rows": self.affected_rows,
            "review_required": self.review_required,
        }


class QualityGate(Protocol):
    """Injected P13 quality decision boundary."""

    def evaluate(
        self,
        *,
        dataset_id: str,
        rows: Sequence[Mapping[str, Any]],
        source_receipt: SourceEvidenceReceipt,
    ) -> QualityDecision: ...


@dataclass(frozen=True, slots=True)
class SourceEvidenceReceipt:
    """Deterministic evidence receipt without source row contents."""

    source_system_id: str
    dataset_id: str
    asset_id: str
    revision_id: str
    url: str
    retrieved_at: datetime
    body_sha256: str
    row_hash: str
    manifest_hash: str
    raw_commit_id: str
    row_count: int
    byte_count: int
    page_count: int
    coverage_state: str
    full_coverage_claimed: Literal[False]
    evidence_id: str
    revision_evidence_id: str
    source_updated_at: datetime | None = None

    def evidence_refs(self) -> tuple[EvidenceRef, ...]:
        freshness_at = self.source_updated_at or self.retrieved_at
        return (
            EvidenceRef(
                evidence_id=self.evidence_id,
                evidence_type="source_manifest",
                object_id=self.manifest_hash,
                source_revision_id=self.revision_id,
                label="Company-counterparty bounded Socrata source manifest",
                access_class="PUBLIC",
                as_of=freshness_at,
                uri=self.url,
            ),
            EvidenceRef(
                evidence_id=self.revision_evidence_id,
                evidence_type="source_revision",
                object_id=self.asset_id,
                source_revision_id=self.revision_id,
                label="Company-counterparty immutable source revision",
                access_class="PUBLIC",
                as_of=freshness_at,
                uri=self.url,
            ),
        )

    def to_dict(self) -> dict[str, object]:
        source_updated_at = _safe_datetime(self.source_updated_at)
        return {
            "source_system_id": self.source_system_id,
            "dataset_id": self.dataset_id,
            "asset_id": self.asset_id,
            "revision_id": self.revision_id,
            "url": self.url,
            "retrieved_at": self.retrieved_at.astimezone(UTC).isoformat(),
            "source_updated_at": source_updated_at,
            "freshness": {
                "status": "known" if source_updated_at is not None else "unknown",
                "source_updated_at": source_updated_at,
                "retrieved_at": self.retrieved_at.astimezone(UTC).isoformat(),
            },
            "body_sha256": self.body_sha256,
            "row_hash": self.row_hash,
            "manifest_hash": self.manifest_hash,
            "raw_commit_id": self.raw_commit_id,
            "row_count": self.row_count,
            "byte_count": self.byte_count,
            "page_count": self.page_count,
            "coverage_state": self.coverage_state,
            "full_coverage_claimed": self.full_coverage_claimed,
            "evidence_id": self.evidence_id,
            "revision_evidence_id": self.revision_evidence_id,
        }


@dataclass(frozen=True, slots=True)
class ScratchCleanupReceipt:
    """Receipt proving registered run scratch was removed or flagged."""

    tracked_paths: tuple[str, ...]
    removed_paths: tuple[str, ...]
    remaining_paths: tuple[str, ...]
    status: Literal["clean", "failed"]
    receipt_hash: str

    def to_dict(self) -> dict[str, object]:
        return {
            "tracked_paths": list(self.tracked_paths),
            "removed_paths": list(self.removed_paths),
            "remaining_paths": list(self.remaining_paths),
            "status": self.status,
            "receipt_hash": self.receipt_hash,
        }


class ScratchWorkspace:
    """Explicit run-scoped scratch registry with guarded cleanup."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        if not self.root.is_dir():
            _fail("COMPANY_COUNTERPARTY_SCRATCH_ROOT", "Scratch root is not a directory.")
        self._paths: set[Path] = set()
        self._receipt: ScratchCleanupReceipt | None = None

    def register(self, path: Path) -> None:
        resolved = path.resolve()
        if resolved == self.root:
            _fail("COMPANY_COUNTERPARTY_SCRATCH_PATH", "Scratch root itself cannot be registered.")
        try:
            resolved.relative_to(self.root)
        except ValueError as exc:
            raise CompanyCounterpartyOrchestrationError(
                "Scratch path is outside the run-scoped root.",
                code="COMPANY_COUNTERPARTY_SCRATCH_PATH",
            ) from exc
        self._paths.add(resolved)

    def register_many(self, paths: Sequence[Path]) -> None:
        for path in paths:
            self.register(path)

    def cleanup(self) -> ScratchCleanupReceipt:
        if self._receipt is not None:
            return self._receipt
        tracked = tuple(sorted(self._relative(path) for path in self._paths))
        removed: list[str] = []
        remaining: list[str] = []
        failures: list[str] = []
        for path in sorted(
            self._paths, key=lambda item: (len(item.parts), str(item)), reverse=True
        ):
            relative = self._relative(path)
            try:
                if path.is_symlink() or path.is_file():
                    path.unlink(missing_ok=True)
                elif path.is_dir():
                    shutil.rmtree(path)
                if path.exists() or path.is_symlink():
                    remaining.append(relative)
                else:
                    removed.append(relative)
            except OSError:
                failures.append(relative)
                remaining.append(relative)
        remaining = sorted(set(remaining))
        status: Literal["clean", "failed"] = "failed" if failures or remaining else "clean"
        self._receipt = ScratchCleanupReceipt(
            tracked_paths=tracked,
            removed_paths=tuple(sorted(set(removed))),
            remaining_paths=tuple(remaining),
            status=status,
            receipt_hash=canonical_json_hash(
                {
                    "tracked_paths": list(tracked),
                    "removed_paths": sorted(set(removed)),
                    "remaining_paths": remaining,
                    "status": status,
                }
            ),
        )
        return self._receipt

    def _relative(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix()


@dataclass(frozen=True, slots=True)
class CompanyCounterpartyRunReceipt:
    run_id: str
    plan_hash: str
    source_receipt_ids: tuple[str, ...]
    source_revision_ids: tuple[str, ...]
    evidence_ids: tuple[str, ...]
    graph_receipt_id: str
    graph_receipt_hash: str
    cleanup_receipt_hash: str
    quality_decision_ids: tuple[str, ...]
    normalization_issue_ids: tuple[str, ...]
    status: Literal["complete"]
    receipt_hash: str

    def to_dict(self) -> dict[str, object]:
        return {
            "run_id": self.run_id,
            "plan_hash": self.plan_hash,
            "source_receipt_ids": list(self.source_receipt_ids),
            "source_revision_ids": list(self.source_revision_ids),
            "evidence_ids": list(self.evidence_ids),
            "graph_receipt_id": self.graph_receipt_id,
            "graph_receipt_hash": self.graph_receipt_hash,
            "cleanup_receipt_hash": self.cleanup_receipt_hash,
            "quality_decision_ids": list(self.quality_decision_ids),
            "normalization_issue_ids": list(self.normalization_issue_ids),
            "status": self.status,
            "receipt_hash": self.receipt_hash,
        }


@dataclass(frozen=True, slots=True)
class CompanyCounterpartyRun:
    plan: CompanyCounterpartyPlan
    source_receipts: tuple[SourceEvidenceReceipt, ...]
    quality_decisions: tuple[QualityDecision, ...]
    normalization_issues: tuple[SourceNormalizationIssue, ...]
    graph: CompanyCounterpartyGraph
    cleanup: ScratchCleanupReceipt
    receipt: CompanyCounterpartyRunReceipt
    normalized_rows_by_dataset: Mapping[str, tuple[dict[str, Any], ...]]

    def to_safe_dict(self, *, identifier_key: bytes) -> dict[str, object]:
        return {
            "run_id": self.receipt.run_id,
            "status": self.receipt.status,
            "source_receipts": [item.to_dict() for item in self.source_receipts],
            "quality_decision_ids": [item.decision_id for item in self.quality_decisions],
            "normalization_issues": [item.to_dict() for item in self.normalization_issues],
            "graph_receipt": self.graph.receipt.to_dict(),
            "bridge_rows": list(self.graph.safe_bridge_rows(identifier_key=identifier_key)),
            "pattern_signals": list(self.graph.safe_signal_rows()),
            "cleanup": self.cleanup.to_dict(),
            "receipt": self.receipt.to_dict(),
        }


def build_company_counterparty_plan(
    request: CompanyCounterpartyRequest,
    activation: CompanyCounterpartyActivation,
) -> CompanyCounterpartyPlan:
    """Create a deterministic, typed fetch plan from the release allowlist."""

    target_nit = normalize_company_nit(request.company_nit)
    request_shape = {
        "request_id": request.request_id,
        "company_nit": target_nit,
        "period_start": request.period_start.isoformat(),
        "period_end": request.period_end.isoformat(),
        "max_rows": request.max_rows,
        "max_bytes": request.max_bytes,
        "max_pages": request.max_pages,
        "assets": [
            {
                "dataset_id": item.dataset_id,
                "asset_id": item.asset_id,
                "role": item.role,
                "columns": list(item.columns),
                "filter_field": item.filter_field,
                "date_field": item.date_field,
                "coverage_state": item.coverage_state,
            }
            for item in activation.assets
        ],
    }
    plan_hash = canonical_json_hash(request_shape)
    fetches: list[SourceFetchRequest] = []
    for policy in activation.assets:
        if policy.role == "procurement_contracts":
            continue
        operator: Literal["eq", "normalized_nit_eq"] = (
            "normalized_nit_eq" if policy.role == "provider_registry" else "eq"
        )
        filters = [SourceFilter(policy.filter_field, operator, target_nit)]
        if policy.date_field is not None and policy.date_encoding == "year":
            filters.extend(
                (
                    SourceFilter(policy.date_field, "gte", str(request.period_start.year)),
                    SourceFilter(policy.date_field, "lte", str(request.period_end.year)),
                )
            )
        elif policy.date_field is not None and policy.date_encoding == "iso_date":
            filters.extend(
                (
                    SourceFilter(policy.date_field, "gte", request.period_start.isoformat()),
                    SourceFilter(policy.date_field, "lte", request.period_end.isoformat()),
                )
            )
        fetches.append(
            SourceFetchRequest(
                source_system_id=activation.source_system_id,
                host_policy_id=activation.host_policy_id,
                dataset_id=policy.dataset_id,
                asset_id=policy.asset_id,
                url=policy.source_url,
                columns=policy.columns,
                filters=tuple(filters),
                max_rows=min(request.max_rows, activation.max_rows),
                max_bytes=min(request.max_bytes, activation.max_bytes),
                max_pages=min(request.max_pages, activation.max_pages),
                idempotency_key=f"cc-{plan_hash[:24]}-{policy.dataset_id}",
            )
        )
    return CompanyCounterpartyPlan(
        request=request,
        activation=activation,
        requests=tuple(fetches),
        plan_hash=plan_hash,
    )


def _extend_plan(
    plan: CompanyCounterpartyPlan,
    additional_requests: Sequence[SourceFetchRequest],
) -> CompanyCounterpartyPlan:
    """Add data-dependent requests while keeping the final plan receipt stable."""

    if not additional_requests:
        return plan
    requests = (*plan.requests, *additional_requests)
    return replace(
        plan,
        requests=requests,
        plan_hash=canonical_json_hash(
            {
                "base_plan_hash": plan.plan_hash,
                "requests": [item.to_receipt_dict() for item in requests],
            }
        ),
    )


def run_company_counterparty(
    request: CompanyCounterpartyRequest,
    *,
    activation: CompanyCounterpartyActivation,
    source_reader: BoundedSocrataSourceReader,
    raw_writer: RawEvidenceWriter,
    quality_gate: QualityGate,
    identifier_key: bytes,
    scratch_root: Path,
) -> CompanyCounterpartyRun:
    """Execute the bounded source -> P09 Silver -> P15 graph lane.

    The source reader and raw writer are intentionally injected.  A production
    binding must use the managed HTTP/raw-preservation services; this function
    never makes an unrestricted network call or writes a data store itself.
    """

    plan = build_company_counterparty_plan(request, activation)
    workspace = ScratchWorkspace(scratch_root)
    source_receipts: list[SourceEvidenceReceipt] = []
    quality_decisions: list[QualityDecision] = []
    normalization_issues: list[SourceNormalizationIssue] = []
    normalized_rows: dict[str, list[dict[str, Any]]] = {}
    graph: CompanyCounterpartyGraph | None = None
    failure: BaseException | None = None
    try:
        policies = {item.dataset_id: item for item in activation.assets}

        def fetch_normalized(fetch_request: SourceFetchRequest) -> tuple[dict[str, Any], ...]:
            response = source_reader.fetch(fetch_request)
            workspace.register_many(response.scratch_paths)
            policy = policies[fetch_request.dataset_id]
            materialization, receipt = _materialize_source(
                fetch_request,
                policy,
                response,
                raw_writer,
            )
            source_receipts.append(receipt)
            rows, issues = _normalize_source(
                materialization_rows=materialization,
                receipt=receipt,
                policy=policy,
                request=plan.request,
            )
            normalization_issues.extend(issues)
            decision = quality_gate.evaluate(
                dataset_id=policy.dataset_id,
                rows=rows,
                source_receipt=receipt,
            )
            if decision.status not in {"pass", "warning"}:
                _fail(
                    "COMPANY_COUNTERPARTY_QUALITY_NOT_RELEASABLE",
                    "Company-counterparty source quality did not pass the release gate.",
                )
            quality_decisions.append(decision)
            return tuple(
                {
                    **row,
                    "quality_state": decision.status,
                    "quality_status": decision.status,
                }
                for row in rows
            )

        for fetch_request in plan.requests:
            rows = fetch_normalized(fetch_request)
            normalized_rows.setdefault(fetch_request.dataset_id, []).extend(rows)
        if COMPANY_PROFILE_DATASET_ID not in normalized_rows:
            _fail(
                "COMPANY_COUNTERPARTY_PROFILE_MISSING",
                "Company profile materialization is missing.",
            )
        if SECOP_PROVIDER_REGISTRY_DATASET_ID not in normalized_rows:
            _fail(
                "COMPANY_COUNTERPARTY_BRIDGE_MISSING",
                "SECOP provider bridge materialization is missing.",
            )
        target_nit = normalize_company_nit(plan.request.company_nit)
        provider_codes = sorted(
            {
                _provider_code(row["counterparty_id"])
                for row in normalized_rows[SECOP_PROVIDER_REGISTRY_DATASET_ID]
                if row.get("counterparty_id") is not None
                and row.get("organization_id") is not None
                and normalize_company_nit(row["organization_id"]) == target_nit
            }
        )
        if len(provider_codes) > activation.max_provider_codes:
            _fail(
                "COMPANY_COUNTERPARTY_PROVIDER_CODE_BOUND_EXCEEDED",
                "The exact NIT resolved to more provider codes than the activated bound.",
            )
        contract_policy = next(
            (item for item in activation.assets if item.role == "procurement_contracts"), None
        )
        if contract_policy is None or contract_policy.dataset_id != SECOP_CONTRACT_DATASET_ID:
            _fail(
                "COMPANY_COUNTERPARTY_CONTRACT_POLICY_MISSING",
                "The SECOP contract source policy is unavailable.",
            )
        provider_policy = policies.get(SECOP_PROVIDER_REGISTRY_DATASET_ID)
        if provider_policy is None or "codigo" not in provider_policy.columns:
            _fail(
                "COMPANY_COUNTERPARTY_REVERSE_POLICY_MISSING",
                "The provider-code reverse verification field is unavailable.",
            )
        remaining_rows = min(plan.request.max_rows, activation.max_rows)
        remaining_bytes = min(plan.request.max_bytes, activation.max_bytes)
        per_request_pages = min(plan.request.max_pages, activation.max_pages)
        reverse_requests: list[SourceFetchRequest] = []
        for index, provider_code in enumerate(provider_codes):
            if remaining_rows <= 0 or remaining_bytes < 1_024:
                _fail(
                    "COMPANY_COUNTERPARTY_REVERSE_VERIFICATION_BOUND_EXCEEDED",
                    "The provider-code reverse verification exceeded the activated bound.",
                )
            fetch_request = SourceFetchRequest(
                source_system_id=activation.source_system_id,
                host_policy_id=activation.host_policy_id,
                dataset_id=provider_policy.dataset_id,
                asset_id=provider_policy.asset_id,
                url=provider_policy.source_url,
                columns=provider_policy.columns,
                filters=(SourceFilter("codigo", "eq", provider_code),),
                max_rows=remaining_rows,
                max_bytes=remaining_bytes,
                max_pages=per_request_pages,
                idempotency_key=(
                    f"cc-{plan.plan_hash[:20]}-provider-reverse-"
                    f"{index:02d}-{canonical_json_hash(provider_code)[:16]}"
                ),
            )
            reverse_requests.append(fetch_request)
            reverse_rows = fetch_normalized(fetch_request)
            if not reverse_rows:
                _fail(
                    "COMPANY_COUNTERPARTY_REVERSE_VERIFICATION_EMPTY",
                    "The exact provider-code reverse verification returned no rows.",
                )
            normalized_rows[SECOP_PROVIDER_REGISTRY_DATASET_ID].extend(reverse_rows)
            receipt = source_receipts[-1]
            remaining_rows -= receipt.row_count
            remaining_bytes -= receipt.byte_count
        plan = _extend_plan(plan, reverse_requests)

        contract_rows: list[dict[str, Any]] = []
        contract_requests: list[SourceFetchRequest] = []
        for index, provider_code in enumerate(provider_codes):
            if remaining_rows <= 0 or remaining_bytes < 1_024:
                _fail(
                    "COMPANY_COUNTERPARTY_CONTRACT_VERIFICATION_BOUND_EXCEEDED",
                    "The bounded contract verification exceeded the activated bound.",
                )
            filters = [SourceFilter(contract_policy.filter_field, "eq", provider_code)]
            if contract_policy.date_field is not None:
                filters.extend(
                    (
                        SourceFilter(
                            contract_policy.date_field,
                            "gte",
                            plan.request.period_start.isoformat(),
                        ),
                        SourceFilter(
                            contract_policy.date_field,
                            "lte",
                            plan.request.period_end.isoformat(),
                        ),
                    )
                )
            fetch_request = SourceFetchRequest(
                source_system_id=activation.source_system_id,
                host_policy_id=activation.host_policy_id,
                dataset_id=contract_policy.dataset_id,
                asset_id=contract_policy.asset_id,
                url=contract_policy.source_url,
                columns=contract_policy.columns,
                filters=tuple(filters),
                max_rows=remaining_rows,
                max_bytes=remaining_bytes,
                max_pages=per_request_pages,
                idempotency_key=(
                    f"cc-{plan.plan_hash[:20]}-{contract_policy.dataset_id}-{index:02d}"
                ),
            )
            contract_requests.append(fetch_request)
            contract_rows.extend(fetch_normalized(fetch_request))
            receipt = source_receipts[-1]
            remaining_rows -= receipt.row_count
            remaining_bytes -= receipt.byte_count
        plan = _extend_plan(plan, contract_requests)
        normalized_rows[SECOP_CONTRACT_DATASET_ID] = tuple(contract_rows)
        graph = build_company_counterparty_graph(
            normalized_rows[COMPANY_PROFILE_DATASET_ID],
            normalized_rows[SECOP_PROVIDER_REGISTRY_DATASET_ID],
            normalized_rows[SECOP_CONTRACT_DATASET_ID],
            company_nit=plan.request.company_nit,
            observed_by_revision={item.revision_id: item.retrieved_at for item in source_receipts},
            identifier_key=identifier_key,
            source_receipts=[item.to_dict() for item in source_receipts],
            allowed_dataset_ids=(SECOP_PROVIDER_REGISTRY_DATASET_ID,),
            procurement_period=(plan.request.period_start, plan.request.period_end),
        )
    except BaseException as exc:
        failure = exc

    cleanup = workspace.cleanup()
    if cleanup.status != "clean":
        cleanup_error = CompanyCounterpartyOrchestrationError(
            "Company-counterparty scratch cleanup did not complete.",
            code="COMPANY_COUNTERPARTY_SCRATCH_CLEANUP_FAILED",
        )
        if failure is not None:
            raise cleanup_error from failure
        raise cleanup_error
    if failure is not None:
        raise failure
    if graph is None:
        _fail("COMPANY_COUNTERPARTY_GRAPH_MISSING", "Company-counterparty graph was not produced.")

    source_revision_ids = tuple(sorted(item.revision_id for item in source_receipts))
    evidence_ids = tuple(
        sorted(
            evidence_id
            for item in source_receipts
            for evidence_id in (item.evidence_id, item.revision_evidence_id)
        )
    )
    run_id = f"company-counterparty-run-{
        canonical_json_hash(
            {
                'plan_hash': plan.plan_hash,
                'source_revision_ids': source_revision_ids,
                'graph_receipt_hash': graph.receipt.receipt_hash,
            }
        )[:32]
    }"
    receipt_hash = canonical_json_hash(
        {
            "run_id": run_id,
            "plan_hash": plan.plan_hash,
            "source_receipt_ids": [item.evidence_id for item in source_receipts],
            "source_revision_ids": source_revision_ids,
            "evidence_ids": evidence_ids,
            "graph_receipt_hash": graph.receipt.receipt_hash,
            "cleanup_receipt_hash": cleanup.receipt_hash,
            "quality_decision_ids": [item.decision_id for item in quality_decisions],
            "normalization_issue_ids": [item.issue_id for item in normalization_issues],
            "status": "complete",
        }
    )
    receipt = CompanyCounterpartyRunReceipt(
        run_id=run_id,
        plan_hash=plan.plan_hash,
        source_receipt_ids=tuple(item.evidence_id for item in source_receipts),
        source_revision_ids=source_revision_ids,
        evidence_ids=evidence_ids,
        graph_receipt_id=graph.receipt.receipt_id,
        graph_receipt_hash=graph.receipt.receipt_hash,
        cleanup_receipt_hash=cleanup.receipt_hash,
        quality_decision_ids=tuple(item.decision_id for item in quality_decisions),
        normalization_issue_ids=tuple(item.issue_id for item in normalization_issues),
        status="complete",
        receipt_hash=receipt_hash,
    )
    return CompanyCounterpartyRun(
        plan=plan,
        source_receipts=tuple(source_receipts),
        quality_decisions=tuple(quality_decisions),
        normalization_issues=tuple(normalization_issues),
        graph=graph,
        cleanup=cleanup,
        receipt=receipt,
        normalized_rows_by_dataset={
            dataset_id: tuple(dict(row) for row in rows)
            for dataset_id, rows in sorted(normalized_rows.items())
        },
    )


def _materialize_source(
    request: SourceFetchRequest,
    policy: CompanyCounterpartySourcePolicy,
    response: BoundedSocrataResponse,
    raw_writer: RawEvidenceWriter,
) -> tuple[tuple[Mapping[str, Any], ...], SourceEvidenceReceipt]:
    _validate_response(request, policy, response)
    body_sha256 = hashlib.sha256(response.body).hexdigest()
    row_hash = canonical_json_hash(_jsonable(response.rows))
    manifest = {
        "schema_version": "1.0",
        "lane_id": COMPANY_COUNTERPARTY_LANE_ID,
        "lane_version": COMPANY_COUNTERPARTY_LANE_VERSION,
        "source_system_id": response.source_system_id,
        "dataset_id": response.dataset_id,
        "asset_id": response.asset_id,
        "revision_id": response.revision_id,
        "request_url": response.url,
        "status_code": response.status_code,
        "content_type": response.content_type,
        "body_sha256": body_sha256,
        "row_hash": row_hash,
        "row_count": len(response.rows),
        "byte_count": len(response.body),
        "page_count": response.page_count,
        "source_updated_at": _safe_datetime(response.source_updated_at),
        "coverage_state": policy.coverage_state,
        "full_coverage_claimed": False,
        "bounded_request": request.to_receipt_dict(),
    }
    raw_commit = raw_writer.preserve(response=response, manifest=manifest)
    if isinstance(raw_commit, RawEvidenceCommit):
        raw_commit_id = raw_commit.raw_commit_id
        revision_id = raw_commit.revision_id
        committed_manifest_hash = raw_commit.manifest_hash
    else:
        raw_commit_id = raw_commit
        revision_id = response.revision_id
        committed_manifest_hash = None
    if (
        not isinstance(raw_commit_id, str)
        or not raw_commit_id.strip()
        or not isinstance(revision_id, str)
        or not revision_id.strip()
    ):
        _fail(
            "COMPANY_COUNTERPARTY_RAW_COMMIT_INVALID",
            "Raw evidence writer returned no commit receipt.",
        )
    manifest = {**manifest, "revision_id": revision_id}
    manifest_hash = committed_manifest_hash or canonical_json_hash(manifest)
    try:
        HashRef(hex_digest=manifest_hash)
    except ValueError:
        _fail(
            "COMPANY_COUNTERPARTY_RAW_COMMIT_INVALID",
            "Raw evidence writer returned an invalid manifest hash.",
        )
    evidence_id = f"company-counterparty-manifest-{manifest_hash[:32]}"
    revision_evidence_id = f"company-counterparty-revision-{canonical_json_hash(revision_id)[:32]}"
    receipt = SourceEvidenceReceipt(
        source_system_id=response.source_system_id,
        dataset_id=response.dataset_id,
        asset_id=response.asset_id,
        revision_id=revision_id,
        url=response.url,
        retrieved_at=response.retrieved_at,
        body_sha256=body_sha256,
        row_hash=row_hash,
        manifest_hash=manifest_hash,
        raw_commit_id=raw_commit_id,
        row_count=len(response.rows),
        byte_count=len(response.body),
        page_count=response.page_count,
        coverage_state=policy.coverage_state,
        full_coverage_claimed=False,
        evidence_id=evidence_id,
        revision_evidence_id=revision_evidence_id,
        source_updated_at=response.source_updated_at,
    )
    # The response has crossed the raw-preservation boundary above.  Only now
    # may request-level predicates be evaluated for normalization/use.
    _validate_request_rows(request, policy, response.rows)
    return tuple(response.rows), receipt


def _normalize_source(
    *,
    materialization_rows: Sequence[Mapping[str, Any]],
    receipt: SourceEvidenceReceipt,
    policy: CompanyCounterpartySourcePolicy,
    request: CompanyCounterpartyRequest,
) -> tuple[tuple[dict[str, Any], ...], tuple[SourceNormalizationIssue, ...]]:
    asset = SourceAsset(
        asset_id=receipt.asset_id,
        source_system_id=receipt.source_system_id,
        external_id=f"{COMPANY_COUNTERPARTY_HOST}:{receipt.dataset_id}",
        canonical_url=receipt.url,
        resource_kind="native_dataset",
        title=f"Recorded {policy.role} source",
        access_class="PUBLIC",
        materialization_tier=1,
        source_metadata={"id": receipt.dataset_id},
    )
    revision = SourceRevisionSummary(
        revision_id=receipt.revision_id,
        asset_id=receipt.asset_id,
        body_hash=HashRef(hex_digest=receipt.body_sha256),
        retrieved_at=receipt.retrieved_at,
        source_updated_at=receipt.source_updated_at,
        status="created",
        source_row_count=receipt.row_count,
        parsed_row_count=receipt.row_count,
    )
    sanitized_rows, issues = _sanitize_optional_source_values(
        materialization_rows, receipt=receipt, policy=policy
    )
    table = pa.Table.from_pylist(
        [_jsonable(row) for row in sanitized_rows],
        schema=_source_schema(policy.columns) if not sanitized_rows else None,
    )
    batches = table.to_batches()
    if len(batches) > 1:
        _fail(
            "COMPANY_COUNTERPARTY_BATCH_SPLIT",
            "Bounded source batch unexpectedly split during normalization.",
        )
    batch = (
        batches[0]
        if batches
        else pa.RecordBatch.from_arrays(
            [pa.array([], type=pa.string()) for _ in policy.columns],
            schema=_source_schema(policy.columns),
        )
    )
    parsed = ParsedBatch(
        contract=SOCRATA_TABLE_CONTRACTS[1],
        batch=batch,
        lineage=BatchLineage(
            source_asset_id=receipt.asset_id,
            source_revision_id=receipt.revision_id,
            source_file_key=f"company-counterparty/{receipt.dataset_id}/{receipt.revision_id}.json",
            source_row_start=0 if sanitized_rows else None,
            source_row_end=len(sanitized_rows) - 1 if sanitized_rows else None,
            parser_id="cpdi-company-counterparty.recorded-socrata-json",
            parser_version=COMPANY_COUNTERPARTY_LANE_VERSION,
            pipeline_run_id=request.request_id,
        ),
    )
    context = SocrataNormalizationContext(
        source_asset=asset,
        source_revision=revision,
        evidence=receipt.evidence_refs(),
        source_updated_at=receipt.source_updated_at,
    )
    normalized = normalize_socrata_silver(parsed, context)
    return tuple(dict(row) for row in normalized.batch.to_pylist()), issues


def _sanitize_optional_source_values(
    rows: Sequence[Mapping[str, Any]],
    *,
    receipt: SourceEvidenceReceipt,
    policy: CompanyCounterpartySourcePolicy,
) -> tuple[tuple[dict[str, Any], ...], tuple[SourceNormalizationIssue, ...]]:
    """Quarantine only invalid nullable profile values; identity stays fail-closed."""

    materialized = [dict(row) for row in rows]
    if policy.role != "company_profile":
        return tuple(materialized), ()
    affected: dict[str, int] = {}
    for row in materialized:
        ciiu = row.get("ciiu")
        if ciiu is not None and re.fullmatch(r"[0-9]{1,6}", str(ciiu)) is None:
            row["ciiu"] = None
            affected["ciiu"] = affected.get("ciiu", 0) + 1
        for field in (
            "ingresos_operacionales",
            "ganancia_p_rdida",
            "total_activos",
            "total_pasivos",
            "total_patrimonio",
        ):
            value = row.get(field)
            if value is None or (isinstance(value, str) and not value.strip()):
                continue
            candidate = str(value).strip()
            if candidate.startswith("$"):
                candidate = candidate[1:]
            if (
                isinstance(value, bool)
                or re.fullmatch(r"[+-]?[0-9]+(?:\.[0-9]+)?", candidate) is None
            ):
                row[field] = None
                affected[field] = affected.get(field, 0) + 1
    issues = tuple(
        SourceNormalizationIssue(
            issue_id=(
                "normalization-issue-"
                + canonical_json_hash(
                    {
                        "dataset_id": receipt.dataset_id,
                        "revision_id": receipt.revision_id,
                        "field": field,
                        "code": "optional_source_value_quarantined",
                        "affected_rows": count,
                    }
                )[:32]
            ),
            dataset_id=receipt.dataset_id,
            revision_id=receipt.revision_id,
            field=field,
            code="optional_source_value_quarantined",
            affected_rows=count,
        )
        for field, count in sorted(affected.items())
    )
    return tuple(materialized), issues


def _validate_response(
    request: SourceFetchRequest,
    policy: CompanyCounterpartySourcePolicy,
    response: BoundedSocrataResponse,
) -> None:
    if response.source_system_id != request.source_system_id:
        _fail(
            "COMPANY_COUNTERPARTY_SOURCE_SYSTEM", "Source response system does not match the plan."
        )
    if response.dataset_id != request.dataset_id or response.asset_id != request.asset_id:
        _fail(
            "COMPANY_COUNTERPARTY_SOURCE_IDENTITY",
            "Source response identity does not match the plan.",
        )
    if response.status_code != 200:
        _fail("COMPANY_COUNTERPARTY_SOURCE_STATUS", "Bounded source response was not successful.")
    if response.content_type.split(";", 1)[0].strip().casefold() != "application/json":
        _fail("COMPANY_COUNTERPARTY_SOURCE_CONTENT_TYPE", "Bounded source response is not JSON.")
    if not _is_canonical_resource_url(response.url, response.dataset_id):
        _fail(
            "COMPANY_COUNTERPARTY_SOURCE_URL",
            "Source response URL is outside the canonical host and path.",
        )
    if len(response.body) > request.max_bytes:
        _fail("COMPANY_COUNTERPARTY_SOURCE_BYTES", "Bounded source response exceeds the byte cap.")
    if len(response.rows) > request.max_rows:
        _fail("COMPANY_COUNTERPARTY_SOURCE_ROWS", "Bounded source response exceeds the row cap.")
    if not 1 <= response.page_count <= request.max_pages:
        _fail("COMPANY_COUNTERPARTY_SOURCE_PAGES", "Bounded source response exceeds the page cap.")
    if (
        not isinstance(response.revision_id, str)
        or not response.revision_id.strip()
        or not isinstance(response.retrieved_at, datetime)
        or response.retrieved_at.tzinfo is None
        or (
            response.source_updated_at is not None
            and (
                not isinstance(response.source_updated_at, datetime)
                or response.source_updated_at.tzinfo is None
            )
        )
    ):
        _fail(
            "COMPANY_COUNTERPARTY_SOURCE_REVISION", "Source response lacks a pinned revision time."
        )
    try:
        body_rows = json.loads(response.body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CompanyCounterpartyOrchestrationError(
            "Bounded Socrata response body is not valid JSON.",
            code="COMPANY_COUNTERPARTY_SOURCE_BODY",
        ) from exc
    if not isinstance(body_rows, list) or len(body_rows) != len(response.rows):
        _fail(
            "COMPANY_COUNTERPARTY_SOURCE_BODY_ROWS", "Source body and parsed row counts disagree."
        )
    if _jsonable(body_rows) != _jsonable(response.rows):
        _fail(
            "COMPANY_COUNTERPARTY_SOURCE_BODY_CONTENT",
            "Source body and parsed rows disagree.",
        )
    allowed_columns = set(policy.columns) | _SOCRATA_SYSTEM_COLUMNS
    for row in response.rows:
        if not isinstance(row, Mapping):
            _fail("COMPANY_COUNTERPARTY_SOURCE_ROW", "Source row is not an object.")
        _assert_public_columns(row.keys())
        if set(row) - allowed_columns:
            _fail(
                "COMPANY_COUNTERPARTY_SOURCE_COLUMNS",
                "Source row contains a non-allowlisted column.",
            )


def _validate_request_rows(
    request: SourceFetchRequest,
    policy: CompanyCounterpartySourcePolicy,
    rows: Sequence[Mapping[str, Any]],
) -> None:
    """Verify the managed response obeyed every typed request predicate.

    Socrata responses are treated as untrusted even when the HTTP status is
    successful.  This pass intentionally runs after raw preservation and
    before normalization, so a provider bug or proxy/cache mix-up cannot turn
    an out-of-scope row into a graph fact while the original body remains
    available for review.
    """

    for source_filter in request.filters:
        if source_filter.field not in policy.columns:
            _fail(
                "COMPANY_COUNTERPARTY_REQUEST_FILTER_INVALID",
                "Source request filter is outside the activated field allowlist.",
                field=source_filter.field,
            )
    for row in rows:
        for source_filter in request.filters:
            if not _row_satisfies_filter(row, source_filter, policy):
                _fail(
                    "COMPANY_COUNTERPARTY_SOURCE_FILTER_MISMATCH",
                    "A source row did not satisfy the exact bounded request filters.",
                    field=source_filter.field,
                )


def _row_satisfies_filter(
    row: Mapping[str, Any],
    source_filter: SourceFilter,
    policy: CompanyCounterpartySourcePolicy,
) -> bool:
    value = row.get(source_filter.field)
    if value is None:
        return False
    if source_filter.operator == "eq":
        return isinstance(value, str) and value == source_filter.value
    if source_filter.operator == "normalized_nit_eq":
        return _source_nit(value, field=source_filter.field) == normalize_company_nit(
            source_filter.value
        )
    if source_filter.operator not in {"gte", "lte"}:
        _fail(
            "COMPANY_COUNTERPARTY_REQUEST_FILTER_INVALID",
            "Source request filter operator is not supported.",
            field=source_filter.field,
        )
    if policy.date_field != source_filter.field or policy.date_encoding is None:
        _fail(
            "COMPANY_COUNTERPARTY_REQUEST_FILTER_INVALID",
            "Source range filter is not bound to an activated date field.",
            field=source_filter.field,
        )
    if policy.date_encoding == "year":
        actual = _source_year(value, field=source_filter.field)
        expected = _source_year(source_filter.value, field=source_filter.field)
    else:
        actual = _source_date(value, field=source_filter.field)
        expected = _source_date(source_filter.value, field=source_filter.field)
    return actual >= expected if source_filter.operator == "gte" else actual <= expected


def _source_nit(value: Any, *, field: str) -> str:
    """Apply the cpdi-metrics NIT policy without lossy numeric coercion."""

    if isinstance(value, bool) or isinstance(value, float) or not isinstance(value, str | int):
        _fail(
            "COMPANY_COUNTERPARTY_SOURCE_NIT_INVALID",
            "Source NIT is not a safe text or integer literal.",
            field=field,
        )
    try:
        return normalize_company_nit(value)
    except ContractViolation as exc:
        raise CompanyCounterpartyOrchestrationError(
            "Source NIT is invalid.",
            code="COMPANY_COUNTERPARTY_SOURCE_NIT_INVALID",
            field=field,
        ) from exc


def _source_year(value: Any, *, field: str) -> int:
    if isinstance(value, bool) or isinstance(value, float):
        _fail(
            "COMPANY_COUNTERPARTY_SOURCE_DATE_INVALID",
            "Source year is invalid.",
            field=field,
        )
    if isinstance(value, int):
        parsed = value
    elif isinstance(value, str) and re.fullmatch(r"[0-9]{4}", value):
        parsed = int(value)
    else:
        _fail(
            "COMPANY_COUNTERPARTY_SOURCE_DATE_INVALID",
            "Source year is invalid.",
            field=field,
        )
    if not 1900 <= parsed <= 2100:
        _fail(
            "COMPANY_COUNTERPARTY_SOURCE_DATE_INVALID",
            "Source year is outside the accepted range.",
            field=field,
        )
    return parsed


def _source_date(value: Any, *, field: str) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        _fail(
            "COMPANY_COUNTERPARTY_SOURCE_DATE_INVALID",
            "Source date is invalid.",
            field=field,
        )
    try:
        if _ISO_DATE_TEXT.fullmatch(value):
            return date.fromisoformat(value)
        if _ISO_DATETIME_TEXT.fullmatch(value):
            return datetime.fromisoformat(value.replace("Z", "+00:00")).date()
    except ValueError:
        pass
    _fail(
        "COMPANY_COUNTERPARTY_SOURCE_DATE_INVALID",
        "Source date is invalid.",
        field=field,
    )
    raise AssertionError("unreachable")


def _provider_code(value: Any) -> str:
    if not isinstance(value, str) or not _PROVIDER_CODE_PATTERN.fullmatch(value):
        _fail(
            "COMPANY_COUNTERPARTY_PROVIDER_CODE_INVALID",
            "SECOP provider code is invalid.",
            field="counterparty_id",
        )
    return value


def _assert_canonical_asset_binding(
    item: Mapping[str, Any], role: str, columns: Sequence[str]
) -> None:
    expected = _CANONICAL_ASSET_BINDINGS[role]
    observed = {
        "dataset_id": item.get("dataset_id"),
        "asset_id": item.get("asset_id"),
        "table_name": item.get("table_name"),
        "source_url": item.get("source_url"),
        "filter_field": item.get("filter_field"),
        "date_field": item.get("date_field"),
        "date_encoding": item.get("date_encoding"),
        "columns": tuple(columns),
    }
    if observed != expected:
        _fail(
            "COMPANY_COUNTERPARTY_ACTIVATION_BINDING",
            "Activation policy asset binding does not match the canonical contract.",
        )


def _optional_text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _assert_public_columns(columns: Sequence[object] | set[object] | Any) -> None:
    for column in columns:
        normalized = re.sub(r"[^a-z0-9]+", "_", str(column).casefold()).strip("_")
        if set(normalized.split("_")) & _FORBIDDEN_FIELD_TOKENS:
            _fail(
                "COMPANY_COUNTERPARTY_PERSONAL_FIELD",
                "Company-counterparty lane accepts organization-only source columns.",
                field=str(column),
            )


def _source_schema(columns: Sequence[str]) -> pa.Schema:
    return pa.schema([pa.field(column, pa.string(), nullable=True) for column in columns])


def _is_canonical_resource_url(value: str, dataset_id: str) -> bool:
    parsed = urlparse(value)
    return (
        parsed.scheme == "https"
        and parsed.hostname == COMPANY_COUNTERPARTY_HOST
        and parsed.path == f"/resource/{dataset_id}.json"
        and not parsed.params
        and not parsed.query
        and not parsed.fragment
    )


def _required_text(value: Mapping[str, Any], field: str) -> str:
    item = value.get(field)
    if not isinstance(item, str) or not item.strip():
        _fail(
            "COMPANY_COUNTERPARTY_ACTIVATION_FIELD",
            "Activation policy field is missing.",
            field=field,
        )
    return item.strip()


def _bounded_int(value: Mapping[str, Any], field: str, minimum: int, maximum: int) -> int:
    item = value.get(field)
    if isinstance(item, bool) or not isinstance(item, int) or not minimum <= item <= maximum:
        _fail(
            "COMPANY_COUNTERPARTY_ACTIVATION_BOUND",
            "Activation policy bound is invalid.",
            field=field,
        )
    return item


def _jsonable(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat() if value.tzinfo else value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return value


def _safe_datetime(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(UTC).isoformat() if value.tzinfo else value.isoformat()


def _fail(code: str, message: str, *, field: str | None = None) -> None:
    raise CompanyCounterpartyOrchestrationError(message, code=code, field=field)


__all__ = [
    "COMPANY_COUNTERPARTY_HOST",
    "COMPANY_COUNTERPARTY_HOST_POLICY_ID",
    "COMPANY_COUNTERPARTY_LANE_ID",
    "COMPANY_COUNTERPARTY_LANE_VERSION",
    "BoundedSocrataResponse",
    "BoundedSocrataSourceReader",
    "CompanyCounterpartyActivation",
    "CompanyCounterpartyOrchestrationError",
    "CompanyCounterpartyPlan",
    "CompanyCounterpartyRequest",
    "CompanyCounterpartyRun",
    "CompanyCounterpartyRunReceipt",
    "CompanyCounterpartySourcePolicy",
    "QualityDecision",
    "QualityGate",
    "RawEvidenceCommit",
    "RawEvidenceWriter",
    "ScratchCleanupReceipt",
    "ScratchWorkspace",
    "SourceEvidenceReceipt",
    "SourceFetchRequest",
    "SourceFilter",
    "SourceNormalizationIssue",
    "build_company_counterparty_plan",
    "load_activation_policy",
    "run_company_counterparty",
]
