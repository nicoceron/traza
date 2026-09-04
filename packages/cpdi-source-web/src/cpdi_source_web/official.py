"""Profile-driven official endpoint planning for the P12 source boundary.

The objects in this module are deliberately pure.  A P07-managed HTTP adapter
supplies discovery documents and executes the returned ``FetchRequest`` values;
this package never creates a client, opens a socket, or persists a response.
"""

from __future__ import annotations

import inspect
import re
import string
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from pathlib import PurePosixPath
from typing import Any, Literal
from urllib.parse import urlsplit

from cpdi_contracts import (
    AssetAssertionCandidate,
    CheckpointCandidate,
    ContractViolation,
    DiscoveredResource,
    DiscoveryBatch,
    DiscoveryRequest,
    DistributionCandidate,
    EvidenceRef,
    FetchRequest,
    HashRef,
    HostPolicyRequirement,
    PlannedFetch,
    RawArtifactManifest,
    SnapshotPlan,
    SourceAsset,
    SourceDescriptor,
    SourceInterpretation,
    SourcePureDependencies,
    SourceRevisionSummary,
    TableContract,
    canonical_json_dumps,
    canonical_json_hash,
    fetch_request_fingerprint,
)
from cpdi_source_web.classification import canonicalize_web_url

OfficialFormat = Literal["json", "csv", "xlsx", "zip", "xml", "sdmx", "html"]
OfficialEndpointKind = Literal["attachment", "rest", "sdmx_rest", "lookup"]
OfficialAccessMode = Literal[
    "automatic_public",
    "lookup_receipt_only",
    "degraded_bounded",
]
PaginationKind = Literal["none", "offset", "page", "cursor"]
OfficialTransport = Literal["query", "json_body", "path"]
_MAX_JSON_BODY_BYTES = 65_536
_SIPSA_DATE_PATTERN = re.compile(r"^[0-9]{8}$")
_SIPSA_CODE_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_SIPSA_MAX_RANGE_DAYS = 366
_SIPSA_REPORT_TYPES = frozenset({"day"})
_CENU_MODULES = frozenset(
    {
        "general_distribution",
        "sociodemographic_information",
        "characterization",
        "territorial_reference_2023",
        "sectoral_reference_2023",
    }
)
_CENU_GRANULARITIES = frozenset({"country"})
_CENU_VARIABLE_PATTERN = re.compile(r"^[A-Za-z0-9_]{1,128}$")
_NO_PAGINATION: OfficialPaginationTemplate

_FORMAT_MEDIA_TYPES: dict[OfficialFormat, tuple[str, ...]] = {
    "json": ("application/json",),
    "csv": ("text/csv",),
    "xlsx": (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/vnd.ms-excel",
    ),
    "zip": ("application/zip",),
    "xml": ("application/xml", "text/xml"),
    "sdmx": (
        "application/vnd.sdmx.genericdata+xml;version=2.1",
        "application/vnd.sdmx.structure+xml;version=2.1",
        "application/xml",
        "application/vnd.sdmx.data+csv;version=2.0.0",
        "text/csv",
    ),
    "html": ("text/html",),
}
_PARSER_HINTS: dict[OfficialFormat, str | None] = {
    "json": "json",
    "csv": "delimited-text",
    "xlsx": "spreadsheet",
    "zip": "archive",
    "xml": "xml-ddi",
    # SDMX is deliberately catalog-only until a real SDMX parser is owned by
    # P08. Treating statistical SDMX XML as DDI would be semantically false.
    "sdmx": None,
    "html": "html-text",
}
_SAFE_METADATA_KEYS = frozenset(
    {
        "id",
        "name",
        "title",
        "description",
        "url",
        "path",
        "method",
        "kind",
        "format",
        "media_type",
        "content_type",
        "parser_hint",
        "schema_fields",
        "query_template",
        "pagination",
        "access_class",
        "access_status",
        "body_fields",
        "request_body_fields",
        "query_values",
        "endpoint_kind",
        "next_source_family",
        "path_parameters",
        "requestable",
        "resource_kind",
        "status",
        "access_mode",
        "agency_id",
        "flow_id",
        "version",
        "data_url_template",
        "discovery_url",
        "source_error",
        "coverage",
        "request_constraints",
    }
)
_ROW_KEYS = frozenset({"data", "rows", "records", "results", "values", "sample", "items"})


def _validate_sipsa_daily_body(body: Mapping[str, object]) -> None:
    """Validate the exact bounded body shape proven by the public SIPSA API."""
    required_codes = ("depcod", "codmun", "codart", "archivoCsv")
    for name in required_codes:
        value = body.get(name)
        if not isinstance(value, str) or not _SIPSA_CODE_PATTERN.fullmatch(value):
            raise ContractViolation(
                "SIPSA code values must be non-empty bounded strings.",
                code="SIPSA_CODE_INVALID",
                details={"field": name},
            )
    expected_archive_name = f"{body['codmun']}{body['codart']}"
    if body["archivoCsv"] != expected_archive_name:
        raise ContractViolation(
            "SIPSA archivoCsv must be the municipality and product code concatenation.",
            code="SIPSA_ARCHIVE_NAME_INVALID",
        )
    start = body.get("fechaIni")
    end = body.get("fechaFin")
    if not isinstance(start, str) or not isinstance(end, str):
        raise ContractViolation(
            "SIPSA dates must use the YYYYMMDD string shape.",
            code="SIPSA_DATE_INVALID",
        )
    if not _SIPSA_DATE_PATTERN.fullmatch(start) or not _SIPSA_DATE_PATTERN.fullmatch(end):
        raise ContractViolation(
            "SIPSA dates must use the YYYYMMDD string shape.",
            code="SIPSA_DATE_INVALID",
        )
    try:
        start_date = date.fromisoformat(f"{start[:4]}-{start[4:6]}-{start[6:]}")
        end_date = date.fromisoformat(f"{end[:4]}-{end[4:6]}-{end[6:]}")
    except ValueError as error:
        raise ContractViolation(
            "SIPSA dates must be valid calendar dates.", code="SIPSA_DATE_INVALID"
        ) from error
    if start_date > end_date:
        raise ContractViolation(
            "SIPSA fechaIni must not be after fechaFin.", code="SIPSA_DATE_ORDER_INVALID"
        )
    if (end_date - start_date).days > _SIPSA_MAX_RANGE_DAYS:
        raise ContractViolation(
            "SIPSA date range exceeds the bounded connector window.",
            code="SIPSA_DATE_RANGE_LIMIT",
        )
    report_type = body.get("tipoReporte")
    if report_type not in _SIPSA_REPORT_TYPES:
        raise ContractViolation(
            "SIPSA tipoReporte is outside the observed public enum.",
            code="SIPSA_REPORT_TYPE_INVALID",
            details={"allowed": sorted(_SIPSA_REPORT_TYPES)},
        )


def _validate_cenu_structural_body(body: Mapping[str, object]) -> None:
    """Validate the current CENU FlexibleQueryRequest JSON shape."""
    module = body.get("module")
    if not isinstance(module, str) or module not in _CENU_MODULES:
        raise ContractViolation(
            "CENU module is outside the current official enum.",
            code="CENU_MODULE_INVALID",
            details={"allowed": sorted(_CENU_MODULES)},
        )
    variables = body.get("variables")
    if not isinstance(variables, list) or not 1 <= len(variables) <= 100:
        raise ContractViolation(
            "CENU variables must be a non-empty bounded list.",
            code="CENU_VARIABLES_INVALID",
        )
    if any(
        not isinstance(variable, str) or not _CENU_VARIABLE_PATTERN.fullmatch(variable)
        for variable in variables
    ):
        raise ContractViolation(
            "CENU variables must be bounded strings.",
            code="CENU_VARIABLES_INVALID",
        )
    granularity = body.get("granularity")
    if granularity is not None and granularity not in _CENU_GRANULARITIES:
        raise ContractViolation(
            "CENU granularity is outside the current official enum.",
            code="CENU_GRANULARITY_INVALID",
            details={"allowed": [*sorted(_CENU_GRANULARITIES), None]},
        )


_JSON_BODY_VALIDATORS: dict[str, Callable[[Mapping[str, object]], None]] = {
    "cenu_structural": _validate_cenu_structural_body,
    "sipsa_daily": _validate_sipsa_daily_body,
}


def _validate_json_body(validator_id: str, body: Mapping[str, object]) -> None:
    try:
        validator = _JSON_BODY_VALIDATORS[validator_id]
    except KeyError as error:
        raise ContractViolation(
            "Official JSON body validator is not registered.",
            code="OFFICIAL_JSON_VALIDATOR_UNKNOWN",
        ) from error
    validator(body)


@dataclass(frozen=True, slots=True)
class OfficialQueryTemplate:
    """A bounded, named query template rendered without source-specific code."""

    name: str
    parameters: tuple[str, ...]
    pairs: tuple[tuple[str, str], ...]
    transport: OfficialTransport = "query"
    validator_id: str | None = None

    def render(self, values: Mapping[str, object] | None = None) -> tuple[tuple[str, str], ...]:
        supplied = dict(values or {})
        missing = [name for name in self.parameters if name not in supplied]
        if missing:
            raise ContractViolation(
                "Official endpoint query parameters are incomplete.",
                code="OFFICIAL_QUERY_PARAMETER_MISSING",
                details={"template": self.name, "parameters": missing},
            )
        formatter = string.Formatter()
        rendered: list[tuple[str, str]] = []
        for key, value in self.pairs:
            fields = [field for _, field, _, _ in formatter.parse(value) if field]
            if any(field not in self.parameters for field in fields):
                raise ContractViolation(
                    "Official endpoint query template contains an undeclared parameter.",
                    code="OFFICIAL_QUERY_PARAMETER_UNDECLARED",
                )
            rendered_value = value.format_map(
                {name: str(supplied[name]) for name in self.parameters}
            )
            if len(rendered_value) > 512 or any(
                character in rendered_value for character in "\r\n"
            ):
                raise ContractViolation(
                    "Official endpoint query value exceeds the bounded request policy.",
                    code="OFFICIAL_QUERY_VALUE_LIMIT",
                )
            rendered.append((str(key), rendered_value))
        return tuple(rendered)

    def render_json(self, values: Mapping[str, object] | None = None) -> dict[str, object]:
        """Render a JSON body while preserving list/scalar parameter types."""
        supplied = dict(values or {})
        missing = [name for name in self.parameters if name not in supplied]
        if missing:
            raise ContractViolation(
                "Official endpoint JSON parameters are incomplete.",
                code="OFFICIAL_QUERY_PARAMETER_MISSING",
                details={"template": self.name, "parameters": missing},
            )
        output: dict[str, object] = {}
        for key, value in self.pairs:
            if value.startswith("{") and value.endswith("}") and value[1:-1] in supplied:
                output[key] = supplied[value[1:-1]]
            else:
                output[key] = value.format_map(
                    {name: str(supplied[name]) for name in self.parameters}
                )
        if self.validator_id is not None:
            _validate_json_body(self.validator_id, output)
        return output


@dataclass(frozen=True, slots=True)
class OfficialPaginationTemplate:
    """Deterministic pagination parameters shared by REST and SDMX profiles."""

    kind: PaginationKind = "none"
    page_size: int = 100
    max_pages: int = 100
    page_parameter: str = "page"
    offset_parameter: str = "offset"
    cursor_parameter: str = "cursor"
    page_size_parameter: str = "limit"

    def __post_init__(self) -> None:
        if not 1 <= self.page_size <= 10_000:
            raise ValueError("official endpoint page_size must be between 1 and 10000")
        if not 1 <= self.max_pages <= 10_000:
            raise ValueError("official endpoint max_pages must be between 1 and 10000")

    def query(
        self,
        *,
        page_number: int = 1,
        offset: int = 0,
        cursor: str | None = None,
    ) -> tuple[tuple[str, str], ...]:
        if not 1 <= page_number <= self.max_pages:
            raise ContractViolation(
                "Official endpoint page exceeds the configured bound.",
                code="OFFICIAL_PAGE_LIMIT",
            )
        if offset < 0 or offset > self.page_size * self.max_pages:
            raise ContractViolation(
                "Official endpoint offset exceeds the configured bound.",
                code="OFFICIAL_OFFSET_LIMIT",
            )
        if self.kind == "none":
            return ()
        if self.kind == "page":
            return (
                (self.page_parameter, str(page_number)),
                (self.page_size_parameter, str(self.page_size)),
            )
        if self.kind == "offset":
            return (
                (self.offset_parameter, str(offset)),
                (self.page_size_parameter, str(self.page_size)),
            )
        if not cursor:
            raise ContractViolation(
                "Cursor pagination requires a cursor supplied by the source.",
                code="OFFICIAL_CURSOR_REQUIRED",
            )
        if len(cursor) > 512 or any(character in cursor for character in "\r\n"):
            raise ContractViolation(
                "Official endpoint cursor exceeds the bounded request policy.",
                code="OFFICIAL_CURSOR_LIMIT",
            )
        return ((self.cursor_parameter, cursor), (self.page_size_parameter, str(self.page_size)))


_NO_PAGINATION = OfficialPaginationTemplate()


@dataclass(frozen=True, slots=True)
class OfficialEndpointProfile:
    """Configuration-only description of one official endpoint family."""

    profile_id: str
    source_system_id: str
    display_name: str
    discovery_url: str
    host: str
    host_policy_id: str
    endpoint_kind: OfficialEndpointKind
    format: OfficialFormat
    resource_kind: str
    table_contract_id: str
    access_mode: OfficialAccessMode = "automatic_public"
    query_templates: tuple[OfficialQueryTemplate, ...] = ()
    pagination: OfficialPaginationTemplate = _NO_PAGINATION
    max_response_bytes: int = 67_108_864
    default_access_class: str = "PUBLIC"

    def __post_init__(self) -> None:
        if not self.profile_id or not self.source_system_id or not self.host_policy_id:
            raise ValueError("official endpoint identity fields are required")
        if self.max_response_bytes < 1:
            raise ValueError("official endpoint response cap must be positive")
        if urlsplit(self.discovery_url).hostname != self.host:
            raise ValueError("official endpoint discovery_url host must match host")
        names = [template.name for template in self.query_templates]
        if len(names) != len(set(names)):
            raise ValueError("official endpoint query template names must be unique")

    @property
    def parser_hint(self) -> str | None:
        return _PARSER_HINTS[self.format]

    @property
    def media_types(self) -> tuple[str, ...]:
        return _FORMAT_MEDIA_TYPES[self.format]


def _profile(
    *,
    profile_id: str,
    source_system_id: str,
    display_name: str,
    discovery_url: str,
    host: str,
    host_policy_id: str,
    endpoint_kind: OfficialEndpointKind,
    format: OfficialFormat,
    resource_kind: str,
    table_contract_id: str,
    access_mode: OfficialAccessMode = "automatic_public",
    query_templates: tuple[OfficialQueryTemplate, ...] = (),
    pagination: OfficialPaginationTemplate = _NO_PAGINATION,
    max_response_bytes: int = 67_108_864,
    default_access_class: str = "PUBLIC",
) -> OfficialEndpointProfile:
    return OfficialEndpointProfile(
        profile_id=profile_id,
        source_system_id=source_system_id,
        display_name=display_name,
        discovery_url=discovery_url,
        host=host,
        host_policy_id=host_policy_id,
        endpoint_kind=endpoint_kind,
        format=format,
        resource_kind=resource_kind,
        table_contract_id=table_contract_id,
        access_mode=access_mode,
        query_templates=query_templates,
        pagination=pagination,
        max_response_bytes=max_response_bytes,
        default_access_class=default_access_class,
    )


OFFICIAL_ENDPOINT_PROFILES: tuple[OfficialEndpointProfile, ...] = (
    _profile(
        profile_id="dane-departmental-gdp",
        source_system_id="dane-departmental-gdp",
        display_name="DANE departmental GDP attachment",
        discovery_url=(
            "https://www.dane.gov.co/index.php/estadisticas-por-tema/"
            "cuentas-nacionales/cuentas-nacionales-departamentales"
        ),
        host="www.dane.gov.co",
        host_policy_id="dane-official-attachments-v1",
        endpoint_kind="attachment",
        format="xlsx",
        resource_kind="web_attachment",
        table_contract_id="cpdi.web.official.dane-departmental-gdp.v1",
        max_response_bytes=536_870_912,
    ),
    _profile(
        profile_id="dane-departmental-poverty",
        source_system_id="dane-departmental-poverty",
        display_name="DANE departmental poverty attachments",
        discovery_url=(
            "https://www.dane.gov.co/index.php/estadisticas-por-tema/"
            "pobreza-y-condiciones-de-vida/pobreza-monetaria"
        ),
        host="www.dane.gov.co",
        host_policy_id="dane-web-publications-v1",
        endpoint_kind="attachment",
        format="xlsx",
        resource_kind="web_attachment",
        table_contract_id="cpdi.web.official.dane-departmental-poverty.v1",
        max_response_bytes=536_870_912,
    ),
    _profile(
        profile_id="dane-ipc",
        source_system_id="dane-ipc",
        display_name="DANE consumer price index attachments",
        discovery_url=(
            "https://www.dane.gov.co/index.php/estadisticas-por-tema/precios-y-costos/"
            "indice-de-precios-al-consumidor-ipc/ipc-informacion-tecnica"
        ),
        host="www.dane.gov.co",
        host_policy_id="dane-web-publications-v1",
        endpoint_kind="attachment",
        format="xlsx",
        resource_kind="web_attachment",
        table_contract_id="cpdi.web.official.dane-ipc.v1",
        max_response_bytes=536_870_912,
    ),
    _profile(
        profile_id="dane-cenu-public-rest",
        source_system_id="dane-cenu-public-rest",
        display_name="DANE CENU public REST/OpenAPI",
        discovery_url="https://censoeconomiconacionalurbano.dane.gov.co/backend/openapi.json",
        host="censoeconomiconacionalurbano.dane.gov.co",
        host_policy_id="dane-cenu-rest-v1",
        endpoint_kind="rest",
        format="json",
        resource_kind="web_application",
        table_contract_id="cpdi.web.official.dane-cenu-public-rest.v1",
        query_templates=(
            OfficialQueryTemplate(
                name="structural-variable",
                parameters=("module", "variables", "granularity"),
                pairs=(
                    ("module", "{module}"),
                    ("variables", "{variables}"),
                    ("granularity", "{granularity}"),
                ),
                transport="json_body",
                validator_id="cenu_structural",
            ),
        ),
        pagination=OfficialPaginationTemplate(kind="none"),
    ),
    _profile(
        profile_id="dane-sipsa-rest",
        source_system_id="dane-sipsa-rest",
        display_name="DANE SIPSA REST",
        discovery_url="https://sen.dane.gov.co/variacionPrecioMayoristaSipsa_ws/rest/SipsaServices/",
        host="sen.dane.gov.co",
        host_policy_id="dane-sipsa-rest-v1",
        endpoint_kind="rest",
        format="json",
        resource_kind="web_application",
        table_contract_id="cpdi.web.official.dane-sipsa-rest.v1",
        query_templates=(
            OfficialQueryTemplate(
                name="select-all-info-product",
                pairs=(
                    ("depcod", "{depcod}"),
                    ("codmun", "{codmun}"),
                    ("codart", "{codart}"),
                    ("archivoCsv", "{archivoCsv}"),
                    ("fechaIni", "{fechaIni}"),
                    ("fechaFin", "{fechaFin}"),
                    ("tipoReporte", "{tipoReporte}"),
                ),
                parameters=(
                    "depcod",
                    "codmun",
                    "codart",
                    "archivoCsv",
                    "fechaIni",
                    "fechaFin",
                    "tipoReporte",
                ),
                transport="json_body",
                validator_id="sipsa_daily",
            ),
        ),
        pagination=OfficialPaginationTemplate(kind="none"),
    ),
    _profile(
        profile_id="banrep-sdmx",
        source_system_id="banrep-sdmx",
        display_name="Banco de la República SDMX",
        discovery_url="https://totoro.banrep.gov.co/nsi-jax-ws/rest/dataflow/all/all/latest",
        host="totoro.banrep.gov.co",
        host_policy_id="banrep-sdmx-v1",
        endpoint_kind="sdmx_rest",
        format="sdmx",
        resource_kind="web_application",
        table_contract_id="cpdi.web.official.banrep-sdmx.v1",
        query_templates=(
            OfficialQueryTemplate(
                name="period-window",
                parameters=("start_period", "end_period"),
                pairs=(
                    ("startPeriod", "{start_period}"),
                    ("endPeriod", "{end_period}"),
                ),
            ),
        ),
        pagination=OfficialPaginationTemplate(kind="none"),
    ),
    _profile(
        profile_id="supersociedades-open-data",
        source_system_id="supersociedades-open-data",
        display_name="Supersociedades open-data attachments",
        discovery_url="https://www.supersociedades.gov.co/datos-abiertos",
        host="www.supersociedades.gov.co",
        host_policy_id="supersociedades-open-data-v1",
        endpoint_kind="attachment",
        format="zip",
        resource_kind="web_attachment",
        table_contract_id="cpdi.web.official.supersociedades-open-data.v1",
        max_response_bytes=536_870_912,
    ),
    _profile(
        profile_id="dian-trade-attachments",
        source_system_id="dian-trade-attachments",
        display_name="DIAN foreign-trade attachments",
        discovery_url="https://www.dian.gov.co/dian/cifras/Paginas/EstadisticasComEx.aspx",
        host="www.dian.gov.co",
        host_policy_id="dian-trade-attachments-v1",
        endpoint_kind="attachment",
        format="zip",
        resource_kind="web_attachment",
        table_contract_id="cpdi.web.official.dian-trade-attachments.v1",
        max_response_bytes=536_870_912,
    ),
    _profile(
        profile_id="dane-siep-sdmx",
        source_system_id="dane-siep-sdmx",
        display_name="DANE SIEP SDMX dataflows and bounded time series",
        discovery_url="https://siep.dane.gov.co/nsi-jax-ws/rest/dataflow/all/all/latest",
        host="siep.dane.gov.co",
        host_policy_id="dane-siep-sdmx-v1",
        endpoint_kind="sdmx_rest",
        format="sdmx",
        resource_kind="web_application",
        table_contract_id="cpdi.web.official.dane-siep-sdmx.v1",
        query_templates=(
            OfficialQueryTemplate(
                name="period-window",
                parameters=("start_period", "end_period"),
                pairs=(
                    ("startPeriod", "{start_period}"),
                    ("endPeriod", "{end_period}"),
                ),
            ),
        ),
        pagination=OfficialPaginationTemplate(kind="none"),
        max_response_bytes=67_108_864,
    ),
    _profile(
        profile_id="dane-population-projections",
        source_system_id="dane-population-projections",
        display_name="DANE population projections official attachments",
        discovery_url=(
            "https://www.dane.gov.co/index.php/estadisticas-por-tema/"
            "demografia-y-poblacion/proyecciones-de-poblacion"
        ),
        host="www.dane.gov.co",
        host_policy_id="dane-web-publications-v1",
        endpoint_kind="attachment",
        format="xlsx",
        resource_kind="web_attachment",
        table_contract_id="cpdi.web.official.dane-population-projections.v1",
        max_response_bytes=536_870_912,
    ),
    _profile(
        profile_id="dnp-terridata",
        source_system_id="dnp-terridata",
        display_name="DNP TerriData versioned indicator archive",
        discovery_url="https://terridata.dnp.gov.co/TDTService/FITService.svc?singleWsdl",
        host="terridata.dnp.gov.co",
        host_policy_id="terridata-v1",
        endpoint_kind="attachment",
        format="zip",
        resource_kind="web_attachment",
        table_contract_id="cpdi.web.official.dnp-terridata.v1",
        max_response_bytes=1_073_741_824,
    ),
    _profile(
        profile_id="rues-public-lookup",
        source_system_id="rues-public-lookup",
        display_name="RUES public company lookup receipt",
        discovery_url="https://www.rues.org.co/",
        host="www.rues.org.co",
        host_policy_id="rues-lookup-v1",
        endpoint_kind="lookup",
        format="html",
        resource_kind="web_application",
        table_contract_id="cpdi.web.official.rues-public-lookup.v1",
        access_mode="lookup_receipt_only",
        default_access_class="CASE_RESTRICTED",
        max_response_bytes=8_388_608,
    ),
    _profile(
        profile_id="contraloria-fiscal-bulletins",
        source_system_id="contraloria-fiscal-bulletins",
        display_name="Contraloría fiscal responsibility bulletin status",
        discovery_url="https://cfiscal.contraloria.gov.co/reportes/consultaboletinestrimestrales.aspx",
        host="cfiscal.contraloria.gov.co",
        host_policy_id="contraloria-v1",
        endpoint_kind="lookup",
        format="html",
        resource_kind="web_page",
        table_contract_id="cpdi.web.official.contraloria-fiscal-bulletins.v1",
        access_mode="degraded_bounded",
        max_response_bytes=8_388_608,
    ),
    _profile(
        profile_id="procuraduria-certificate-lookup",
        source_system_id="procuraduria-certificate-lookup",
        display_name="Procuraduría disciplinary certificate lookup receipt",
        discovery_url="https://www.procuraduria.gov.co/pages/certificado-antecedentes.aspx",
        host="www.procuraduria.gov.co",
        host_policy_id="procuraduria-lookup-v1",
        endpoint_kind="lookup",
        format="html",
        resource_kind="web_application",
        table_contract_id="cpdi.web.official.procuraduria-certificate-lookup.v1",
        access_mode="lookup_receipt_only",
        default_access_class="CASE_RESTRICTED",
        max_response_bytes=8_388_608,
    ),
    _profile(
        profile_id="rama-judicial-process-lookup",
        source_system_id="rama-judicial-process-lookup",
        display_name="Rama Judicial public process lookup receipt",
        discovery_url="https://consultaprocesos.ramajudicial.gov.co/Procesos/Index",
        host="consultaprocesos.ramajudicial.gov.co",
        host_policy_id="rama-judicial-lookup-v1",
        endpoint_kind="lookup",
        format="html",
        resource_kind="web_application",
        table_contract_id="cpdi.web.official.rama-judicial-process-lookup.v1",
        access_mode="lookup_receipt_only",
        default_access_class="CASE_RESTRICTED",
        max_response_bytes=8_388_608,
    ),
    _profile(
        profile_id="ofac-sanctions-list-service",
        source_system_id="ofac-sanctions-list-service",
        display_name="OFAC SDN stable CSV publication",
        discovery_url=(
            "https://sanctionslistservice.ofac.treas.gov/api/PublicationPreview/exports/SDN.CSV"
        ),
        host="sanctionslistservice.ofac.treas.gov",
        host_policy_id="ofac-v1",
        endpoint_kind="rest",
        format="csv",
        resource_kind="web_application",
        table_contract_id="cpdi.web.official.ofac-sanctions-list-service.v1",
        max_response_bytes=67_108_864,
    ),
    _profile(
        profile_id="world-bank-colombia-indicators",
        source_system_id="world-bank-colombia-indicators",
        display_name="World Bank Colombia indicator API",
        discovery_url=(
            "https://api.worldbank.org/v2/country/COL/indicator?format=json&per_page=1000"
        ),
        host="api.worldbank.org",
        host_policy_id="world-bank-v1",
        endpoint_kind="rest",
        format="json",
        resource_kind="web_application",
        table_contract_id="cpdi.web.official.world-bank-colombia-indicators.v1",
        pagination=OfficialPaginationTemplate(kind="none"),
        max_response_bytes=16_777_216,
    ),
)

_PROFILES = {profile.profile_id: profile for profile in OFFICIAL_ENDPOINT_PROFILES}


def official_profile(profile_id: str) -> OfficialEndpointProfile:
    """Return an immutable profile by stable ID."""
    try:
        return _PROFILES[profile_id]
    except KeyError as error:
        raise ContractViolation(
            "Unknown official endpoint profile.", code="OFFICIAL_PROFILE_UNKNOWN"
        ) from error


def _official_columns() -> list[Any]:
    from cpdi_contracts import ColumnContract

    return [
        ColumnContract(
            name="canonical_url",
            logical_type="string",
            nullable=False,
            description="Canonical official endpoint URL.",
        ),
        ColumnContract(
            name="profile_id",
            logical_type="string",
            nullable=False,
            description="Stable P12 profile identifier.",
        ),
        ColumnContract(
            name="format",
            logical_type="string",
            nullable=False,
            description="Bounded source format selected from response metadata and bytes.",
        ),
        ColumnContract(
            name="parser_hint",
            logical_type="string",
            nullable=False,
            description="P08 parser dispatch hint.",
        ),
        ColumnContract(
            name="body_sha256",
            logical_type="sha256",
            nullable=True,
            description="Immutable fetched-body hash after P07 preservation.",
        ),
        ColumnContract(
            name="endpoint_metadata_json",
            logical_type="json",
            nullable=False,
            description="Bounded endpoint metadata; never response rows or raw PII.",
        ),
    ]


OFFICIAL_TABLE_CONTRACTS: tuple[TableContract, ...] = tuple(
    TableContract(
        contract_id=profile.table_contract_id,
        contract_version="1.0",
        zone="bronze",
        table_name=f"official_{profile.profile_id.replace('-', '_')}",
        owner_package_id="P12",
        columns=_official_columns(),
        key_columns=["canonical_url"],
        partition_columns=["profile_id"],
        write_mode="merge",
        source_dependencies=[profile.source_system_id],
        quality_rule_ids=[
            "official.endpoint.identity",
            "official.endpoint.format",
            "official.endpoint.no_raw_pii",
        ],
    )
    for profile in OFFICIAL_ENDPOINT_PROFILES
)

OFFICIAL_SOURCE_DESCRIPTORS: tuple[SourceDescriptor, ...] = tuple(
    SourceDescriptor(
        source_system_id=profile.source_system_id,
        code=profile.profile_id.replace("-", "_"),
        display_name=profile.display_name,
        source_kind="web_official_endpoint",
        base_urls=[profile.discovery_url],
        authoritative_scope=f"Official {profile.display_name} endpoint family",
        default_access_class=profile.default_access_class,
        connector_version="1.0.0",
        supported_resource_kinds=[profile.resource_kind, "web_attachment", "web_application"],
    )
    for profile in OFFICIAL_ENDPOINT_PROFILES
)

OFFICIAL_HOST_POLICY_REQUIREMENTS: tuple[HostPolicyRequirement, ...] = (
    *(
        HostPolicyRequirement(
            source_system_id=profile.source_system_id,
            host_pattern=profile.host,
            requires_authentication=False,
            required_secret_names=[],
            max_response_bytes_hint=profile.max_response_bytes,
        )
        for profile in OFFICIAL_ENDPOINT_PROFILES
    ),
    HostPolicyRequirement(
        source_system_id="ofac-sanctions-list-service",
        host_pattern="wc2h-sls-prod-public-published.s3.us-gov-west-1.amazonaws.com",
        requires_authentication=False,
        required_secret_names=[],
        max_response_bytes_hint=67_108_864,
    ),
)
OFFICIAL_HOST_POLICY_IDS: dict[str, str] = {
    profile.source_system_id: profile.host_policy_id for profile in OFFICIAL_ENDPOINT_PROFILES
}


def _safe_metadata(value: Mapping[str, Any], *, profile: OfficialEndpointProfile) -> dict[str, Any]:
    """Copy only bounded descriptor fields; response data is intentionally ignored."""
    output: dict[str, Any] = {
        "profile_id": profile.profile_id,
        "host_policy_id": profile.host_policy_id,
        "parser_hint": profile.parser_hint,
        "format": profile.format,
        "endpoint_kind": profile.endpoint_kind,
        "access_mode": profile.access_mode,
    }
    for key in sorted(_SAFE_METADATA_KEYS):
        if key not in value or key.casefold() in _ROW_KEYS:
            continue
        item = value[key]
        if key == "query_values" and isinstance(item, Mapping):
            safe_values: dict[str, object] = {}
            for name, value in sorted(item.items(), key=lambda pair: str(pair[0])):
                if isinstance(value, (str, int, float, bool)) or value is None:
                    safe_values[str(name)[:64]] = (
                        str(value)[:256] if isinstance(value, str) else value
                    )
                elif isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
                    safe_values[str(name)[:64]] = [
                        str(entry)[:128] for entry in value[:100] if isinstance(entry, str)
                    ]
            output[key] = safe_values
            continue
        if key in {"schema_fields", "body_fields", "request_body_fields", "path_parameters"}:
            if isinstance(item, Sequence) and not isinstance(item, (str, bytes)):
                output[key] = [str(field)[:128] for field in item[:100] if isinstance(field, str)]
            continue
        if isinstance(item, (str, int, float, bool)) or item is None:
            output[key] = str(item)[:512] if isinstance(item, str) else item
    if "query_template" in value and isinstance(value["query_template"], str):
        output["query_template"] = value["query_template"][:128]
    return output


def _endpoint_records(document: Mapping[str, Any], *, base_url: str) -> list[Mapping[str, Any]]:
    endpoints = document.get("endpoints")
    if isinstance(endpoints, list):
        return [item for item in endpoints if isinstance(item, Mapping)]
    paths = document.get("paths")
    if not isinstance(paths, Mapping):
        return []
    server_base: str | None = None
    servers = document.get("servers")
    if isinstance(servers, list) and servers:
        first = servers[0]
        raw_server = first.get("url") if isinstance(first, Mapping) else None
        if isinstance(raw_server, str) and raw_server.strip():
            server_base = canonicalize_web_url(raw_server, base_url=base_url)
    records: list[Mapping[str, Any]] = []
    for raw_path, operations in sorted(paths.items(), key=lambda item: str(item[0])):
        if not isinstance(operations, Mapping):
            continue
        for method, operation in sorted(operations.items(), key=lambda item: str(item[0])):
            if str(method).casefold() not in {"get", "post"} or not isinstance(operation, Mapping):
                continue
            path = str(raw_path)
            endpoint_url = (
                path
                if path.startswith("http")
                else canonicalize_web_url(
                    f"{server_base.rstrip('/')}/{path.lstrip('/')}",
                    base_url=base_url,
                )
                if server_base is not None
                else canonicalize_web_url(path, base_url=base_url)
            )
            body_fields: list[str] = []
            request_body = operation.get("requestBody")
            if isinstance(request_body, Mapping):
                content = request_body.get("content")
                if isinstance(content, Mapping):
                    json_content = content.get("application/json")
                    if isinstance(json_content, Mapping):
                        schema = json_content.get("schema")
                        properties = (
                            schema.get("properties") if isinstance(schema, Mapping) else None
                        )
                        if isinstance(properties, Mapping):
                            body_fields = sorted(str(field)[:128] for field in properties)
            records.append(
                {
                    "id": f"{str(method).upper()} {path}",
                    "url": endpoint_url,
                    "method": str(method).upper(),
                    "title": operation.get("summary") or operation.get("operationId"),
                    "description": operation.get("description"),
                    "kind": "rest",
                    "body_fields": body_fields,
                }
            )
    return records


OfficialDocumentLoader = Callable[[str], Mapping[str, Any] | Awaitable[Mapping[str, Any]]]


class OfficialEndpointDiscoverer:
    """Discover endpoint descriptors from a recorded JSON/OpenAPI document."""

    def __init__(
        self,
        profile: OfficialEndpointProfile,
        dependencies: SourcePureDependencies,
        document_loader: OfficialDocumentLoader | None = None,
        *,
        max_endpoints: int = 500,
    ) -> None:
        if not 1 <= max_endpoints <= 10_000:
            raise ValueError("max_endpoints must be between 1 and 10000")
        self.profile = profile
        self.descriptor = next(
            descriptor
            for descriptor in OFFICIAL_SOURCE_DESCRIPTORS
            if descriptor.source_system_id == profile.source_system_id
        )
        self._dependencies = dependencies
        self._document_loader = document_loader
        self.max_endpoints = max_endpoints

    async def _load(self, url: str) -> Mapping[str, Any]:
        if self._document_loader is None:
            raise ContractViolation(
                "A managed official endpoint provider must be injected by composition.",
                code="OFFICIAL_DOCUMENT_PROVIDER_REQUIRED",
            )
        result = self._document_loader(url)
        if inspect.isawaitable(result):
            result = await result
        if not isinstance(result, Mapping):
            raise ContractViolation(
                "Official endpoint discovery returned an invalid document.",
                code="OFFICIAL_DOCUMENT_SHAPE",
            )
        return result

    def _canonical(self, value: object, *, base_url: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ContractViolation(
                "Official endpoint record is missing a URL.", code="OFFICIAL_ENDPOINT_URL_REQUIRED"
            )
        url = canonicalize_web_url(value, base_url=base_url)
        parsed = urlsplit(url)
        if parsed.hostname != self.profile.host:
            raise ContractViolation(
                "Official endpoint escaped its declared host policy.",
                code="OFFICIAL_HOST_POLICY_ESCAPE",
            )
        return url

    async def discover(self, request: DiscoveryRequest):
        if request.source_system_id != self.profile.source_system_id:
            raise ContractViolation(
                "Discovery source does not match the official profile.",
                code="OFFICIAL_SOURCE_MISMATCH",
            )
        seed = self._canonical(request.seed, base_url=self.profile.discovery_url)
        if seed != canonicalize_web_url(self.profile.discovery_url):
            raise ContractViolation(
                "Official discovery seed does not match the profile.",
                code="OFFICIAL_DISCOVERY_SEED_MISMATCH",
            )
        document = await self._load(seed)
        records = _endpoint_records(document, base_url=seed)
        if len(records) > self.max_endpoints:
            raise ContractViolation(
                "Official endpoint discovery exceeds the configured bound.",
                code="OFFICIAL_ENDPOINT_LIMIT",
            )
        items: list[DiscoveredResource] = []
        seen: set[str] = set()
        rejected = 0
        for record in records:
            try:
                endpoint_url = self._canonical(record.get("url"), base_url=seed)
            except ContractViolation:
                # A federated fallback is catalog evidence only.  It is not
                # a P12 fetch target and remains a handoff to its next adapter.
                if record.get("access_status") != "federated_fallback":
                    rejected += 1
                    continue
                endpoint_url = canonicalize_web_url(str(record.get("url") or ""), base_url=seed)
            if endpoint_url in seen:
                continue
            seen.add(endpoint_url)
            metadata = _safe_metadata(record, profile=self.profile)
            metadata["discovery_url"] = seed
            metadata["source_descriptor_hash"] = canonical_json_hash(
                {"profile_id": self.profile.profile_id, "url": endpoint_url, "metadata": metadata}
            )
            external_id = f"{self.profile.profile_id}:{canonical_json_hash(endpoint_url)[:32]}"
            items.append(
                DiscoveredResource(
                    source_system_id=self.profile.source_system_id,
                    external_id=external_id,
                    canonical_url=endpoint_url,
                    resource_kind=(
                        str(record.get("resource_kind"))
                        if record.get("resource_kind")
                        else (
                            "web_attachment"
                            if self.profile.endpoint_kind == "attachment"
                            else self.profile.resource_kind
                        )
                    ),
                    title=str(record.get("title"))[:512] if record.get("title") else None,
                    parent_external_id=f"{self.profile.profile_id}:discovery",
                    relation_type="official_endpoint",
                    source_metadata={"normalized": metadata},
                    access_hint=self.profile.default_access_class,
                    fingerprint=HashRef(hex_digest=canonical_json_hash(metadata)),
                )
            )
        items.sort(key=lambda item: str(item.canonical_url))
        start = 0
        if request.cursor is not None:
            if request.cursor.token != canonical_json_hash(
                {"profile": self.profile.profile_id, "count": len(items)}
            ):
                raise ContractViolation(
                    "Official discovery cursor integrity failed.", code="OFFICIAL_BAD_CURSOR"
                )
            start = int(request.cursor.state.get("offset", 0))
        end = min(start + request.max_items, len(items))
        page = items[start:end]
        next_cursor = None
        if end < len(items):
            from cpdi_contracts import DiscoveryCursor

            state = {"offset": end}
            next_cursor = DiscoveryCursor(
                token=canonical_json_hash(
                    {"profile": self.profile.profile_id, "count": len(items)}
                ),
                state=state,
            )
        yield DiscoveryBatch(
            items=page,
            next_cursor=next_cursor,
            terminal=next_cursor is None,
            observations={
                "profile_id": self.profile.profile_id,
                "endpoint_count": len(items),
                "emitted": len(page),
                "rejected": rejected,
                "raw_rows_retained": False,
                "raw_pii_retained": False,
                "observed_at": self._dependencies.clock.now_utc().isoformat(),
            },
        )


def _asset_metadata(asset: SourceAsset) -> Mapping[str, Any]:
    normalized = asset.source_metadata.get("normalized")
    return normalized if isinstance(normalized, Mapping) else {}


def _format_for_metadata(metadata: Mapping[str, Any], default: OfficialFormat) -> OfficialFormat:
    value = metadata.get("format")
    return value if value in _PARSER_HINTS else default  # type: ignore[return-value]


class OfficialEndpointSnapshotPlanner:
    """Build bounded P01 fetch plans from an official endpoint profile."""

    def __init__(
        self,
        profile: OfficialEndpointProfile,
        dependencies: SourcePureDependencies,
        *,
        max_pages_per_plan: int = 1,
    ) -> None:
        if not 1 <= max_pages_per_plan <= profile.pagination.max_pages:
            raise ValueError("max_pages_per_plan exceeds the profile pagination bound")
        self.profile = profile
        self._dependencies = dependencies
        self.max_pages_per_plan = max_pages_per_plan

    def _request(
        self,
        asset: SourceAsset,
        *,
        url: str,
        method: Literal["GET", "HEAD", "POST"],
        query: Sequence[tuple[str, str]] = (),
        accept: str,
        suffix: str,
        max_response_bytes: int | None = None,
        media_types: Sequence[str] | None = None,
        json_body: Mapping[str, Any] | None = None,
    ) -> FetchRequest:
        canonical = canonicalize_web_url(url)
        if urlsplit(canonical).hostname != self.profile.host:
            raise ContractViolation(
                "Official fetch escaped its declared host policy.",
                code="OFFICIAL_HOST_POLICY_ESCAPE",
            )
        body_hash = None
        body_size = None
        if method == "POST":
            if json_body is None:
                raise ContractViolation(
                    "Official POST requires a JSON object body.",
                    code="OFFICIAL_POST_JSON_BODY_REQUIRED",
                )
            try:
                body_bytes = canonical_json_dumps(json_body).encode("utf-8")
                body_digest = canonical_json_hash(json_body)
            except (TypeError, ValueError, OverflowError):
                raise ContractViolation(
                    "Official POST JSON body is not safely serializable.",
                    code="OFFICIAL_POST_JSON_BODY_INVALID",
                ) from None
            body_hash = HashRef(hex_digest=body_digest)
            body_size = len(body_bytes)
            if body_size > _MAX_JSON_BODY_BYTES:
                raise ContractViolation(
                    "Official POST JSON body exceeds the configured byte bound.",
                    code="OFFICIAL_POST_JSON_BODY_TOO_LARGE",
                )
        request = FetchRequest(
            source_system_id=self.profile.source_system_id,
            asset_id=asset.asset_id,
            url=canonical,
            method=method,
            query=list(query),
            headers={
                "Accept": accept,
                **({"Content-Type": "application/json"} if method == "POST" else {}),
            },
            host_policy_id=self.profile.host_policy_id,
            expected_content_types=list(media_types or self.profile.media_types),
            max_response_bytes=max_response_bytes or self.profile.max_response_bytes,
            idempotency_key=f"official:{self.profile.profile_id}:{asset.asset_id}:{suffix}:pending",
            json_body=dict(json_body) if json_body is not None else None,
            json_body_sha256=body_hash,
            json_body_size_bytes=body_size,
        )
        fingerprint = fetch_request_fingerprint(request).hex_digest
        return request.model_copy(
            update={
                "idempotency_key": (
                    f"official:{self.profile.profile_id}:{asset.asset_id}:{suffix}:{fingerprint}"
                )
            }
        )

    def _base_query(self, values: Mapping[str, object] | None) -> tuple[tuple[str, str], ...]:
        if not self.profile.query_templates or not values:
            return ()
        template = self.profile.query_templates[0]
        if template.transport != "query":
            return ()
        supplied = dict(values or {})
        return template.render(supplied)

    def _asset_format(self, asset: SourceAsset) -> OfficialFormat:
        return _format_for_metadata(_asset_metadata(asset), self.profile.format)

    def _asset_method(self, asset: SourceAsset) -> str:
        method = str(_asset_metadata(asset).get("method") or "GET").upper()
        if method not in {"GET", "HEAD", "POST"}:
            raise ContractViolation(
                "Official endpoint method is outside the bounded HTTP contract.",
                code="OFFICIAL_HTTP_METHOD_UNSUPPORTED",
            )
        return method

    def _asset_pagination(self, asset: SourceAsset) -> OfficialPaginationTemplate:
        value = _asset_metadata(asset).get("pagination")
        if value in {"none", "offset", "page", "cursor"}:
            return replace(self.profile.pagination, kind=value)
        return self.profile.pagination

    def plan_pages(
        self,
        asset: SourceAsset,
        *,
        values: Mapping[str, object] | None = None,
        page_count: int | None = None,
    ) -> tuple[PlannedFetch, ...]:
        count = page_count or self.max_pages_per_plan
        if not 1 <= count <= self.max_pages_per_plan:
            raise ContractViolation(
                "Official page count exceeds the plan bound.", code="OFFICIAL_PAGE_LIMIT"
            )
        base_query = self._base_query(values)
        format_name = self._asset_format(asset)
        media_types = _FORMAT_MEDIA_TYPES[format_name]
        method = self._asset_method(asset)
        json_body: Mapping[str, Any] | None = None
        if method == "POST":
            template = next(
                (
                    template
                    for template in self.profile.query_templates
                    if template.transport == "json_body"
                ),
                None,
            )
            if template is None or not isinstance(values, Mapping):
                raise ContractViolation(
                    "Official POST requires values for its declared JSON template.",
                    code="OFFICIAL_POST_JSON_BODY_VALUES_REQUIRED",
                )
            json_body = template.render_json(values)
        result: list[PlannedFetch] = []
        pagination = self._asset_pagination(asset)
        for page_number in range(1, count + 1):
            pagination_query = pagination.query(
                page_number=page_number,
                offset=(page_number - 1) * pagination.page_size,
            )
            result.append(
                PlannedFetch(
                    part_id=f"endpoint-page-{page_number:04d}",
                    role="data",
                    request=self._request(
                        asset,
                        url=str(asset.canonical_url),
                        method=method,
                        query=(*base_query, *pagination_query),
                        accept=media_types[0],
                        suffix=f"page-{page_number:04d}",
                        media_types=media_types,
                        json_body=json_body,
                    ),
                    parser_hint=_PARSER_HINTS[format_name],
                    required=True,
                )
            )
        return tuple(result)

    def plan_snapshot(
        self,
        asset: SourceAsset,
        previous: SourceRevisionSummary | None,
    ) -> SnapshotPlan:
        if asset.source_system_id != self.profile.source_system_id:
            raise ContractViolation(
                "Snapshot asset does not match the official profile.",
                code="OFFICIAL_SOURCE_MISMATCH",
            )
        metadata = _asset_metadata(asset)
        format_name = self._asset_format(asset)
        media_types = _FORMAT_MEDIA_TYPES[format_name]
        if format_name == "sdmx":
            return SnapshotPlan(
                asset_id=asset.asset_id,
                mode="metadata_only",
                parts=[],
                access_class=asset.access_class,
                warnings=["OFFICIAL_SDMX_PARSER_UNAVAILABLE"],
            )
        if self.profile.access_mode != "automatic_public":
            mode_warning = {
                "lookup_receipt_only": "OFFICIAL_LOOKUP_RECEIPT_ONLY",
                "degraded_bounded": "OFFICIAL_SOURCE_DEGRADED_BOUNDED",
            }[self.profile.access_mode]
            return SnapshotPlan(
                asset_id=asset.asset_id,
                mode="metadata_only",
                parts=[],
                access_class=asset.access_class,
                warnings=[
                    mode_warning,
                    str(metadata.get("access_status") or "OFFICIAL_NOT_REQUESTABLE"),
                ],
            )
        if metadata.get("requestable") is False:
            return SnapshotPlan(
                asset_id=asset.asset_id,
                mode="metadata_only",
                parts=[],
                access_class=asset.access_class,
                warnings=[
                    "OFFICIAL_CATALOG_ONLY",
                    str(metadata.get("access_status") or "OFFICIAL_NOT_REQUESTABLE"),
                ],
            )
        if urlsplit(str(asset.canonical_url)).hostname != self.profile.host:
            raise ContractViolation(
                "Snapshot asset escaped its host policy.", code="OFFICIAL_HOST_POLICY_ESCAPE"
            )
        if self._asset_method(asset) == "POST" and not isinstance(
            metadata.get("query_values"), Mapping
        ):
            return SnapshotPlan(
                asset_id=asset.asset_id,
                mode="on_demand",
                parts=[],
                access_class=asset.access_class,
                warnings=["OFFICIAL_POST_JSON_BODY_VALUES_REQUIRED"],
            )
        signature = metadata.get("attachment_signature")
        replacement = bool(
            previous
            and isinstance(signature, str)
            and isinstance(previous.checkpoint, Mapping)
            and previous.checkpoint.get("attachment_signature") not in {None, signature}
        )
        checkpoint = (
            CheckpointCandidate(kind="attachment_signature", value=signature)
            if isinstance(signature, str) and signature
            else None
        )
        if self.profile.endpoint_kind == "attachment":
            parts = (
                PlannedFetch(
                    part_id="attachment-head",
                    role="metadata",
                    request=self._request(
                        asset,
                        url=str(asset.canonical_url),
                        method="HEAD",
                        accept=media_types[0],
                        suffix="attachment-head",
                        max_response_bytes=1_048_576,
                        media_types=media_types,
                    ),
                    required=False,
                ),
                PlannedFetch(
                    part_id="attachment-body",
                    role="data",
                    request=self._request(
                        asset,
                        url=str(asset.canonical_url),
                        method="GET",
                        accept=media_types[0],
                        suffix="attachment-body",
                        media_types=media_types,
                    ),
                    parser_hint=_PARSER_HINTS[format_name],
                    required=True,
                ),
            )
            return SnapshotPlan(
                asset_id=asset.asset_id,
                mode="full_snapshot",
                parts=list(parts),
                checkpoint_candidate=checkpoint,
                replacement_suspected=replacement,
                access_class=self.profile.default_access_class,
                warnings=["OFFICIAL_ATTACHMENT_CHANGED"] if replacement else [],
            )
        parts = list(self.plan_pages(asset, values=metadata.get("query_values")))
        return SnapshotPlan(
            asset_id=asset.asset_id,
            mode="on_demand",
            parts=parts,
            access_class=self.profile.default_access_class,
            warnings=["OFFICIAL_REST_PAGE_BOUNDED", "OFFICIAL_RAW_ROWS_NOT_RETAINED_BY_CONNECTOR"],
        )


class OfficialEndpointInterpreter:
    """Interpret preserved official responses without reading their body."""

    def __init__(
        self, profile: OfficialEndpointProfile, dependencies: SourcePureDependencies
    ) -> None:
        self.profile = profile
        self._dependencies = dependencies

    def interpret(self, manifest: RawArtifactManifest) -> SourceInterpretation:
        if manifest.source_system_id != self.profile.source_system_id:
            raise ContractViolation(
                "Manifest does not match the official profile.", code="OFFICIAL_SOURCE_MISMATCH"
            )
        evidence = EvidenceRef(
            evidence_id=f"official-revision-{manifest.revision_id}",
            evidence_type="source_revision",
            object_id=str(manifest.asset_id),
            source_revision_id=manifest.revision_id,
            label=f"Immutable {self.profile.display_name} raw revision",
            access_class=manifest.access_class,
            as_of=manifest.retrieved_at,
            uri=f"object://{manifest.body.bucket}/{manifest.body.key.root}",
        )
        url = str(manifest.http.final_url)
        suffix = PurePosixPath(urlsplit(url).path).suffix.casefold()
        format_name = self.profile.format
        if suffix in {".csv", ".xlsx", ".xls", ".zip", ".xml", ".json"}:
            format_name = {
                ".csv": "csv",
                ".xlsx": "xlsx",
                ".xls": "xlsx",
                ".zip": "zip",
                ".xml": "xml",
                ".json": "json",
            }[suffix]  # type: ignore[assignment]
        distribution_id = canonical_json_hash(
            {"profile": self.profile.profile_id, "revision": str(manifest.revision_id)}
        )[:32]
        distribution = DistributionCandidate(
            distribution_id=f"dist-{distribution_id}",
            url=manifest.http.final_url,
            role="data",
            media_type=manifest.body.content_type or self.profile.media_types[0],
            format=format_name,
            access_class=manifest.access_class,
            object_ref=manifest.body,
        )
        assertions = [
            AssetAssertionCandidate(
                field_path=f"/source/{self.profile.profile_id}/external_id",
                value=manifest.external_id,
                assertion_type="SOURCE",
                confidence=1.0,
                evidence=[evidence],
            ),
            AssetAssertionCandidate(
                field_path=f"/source/{self.profile.profile_id}/body_sha256",
                value=manifest.body.sha256.hex_digest,
                assertion_type="SOURCE",
                confidence=1.0,
                evidence=[evidence],
            ),
        ]
        warnings = ["OFFICIAL_BYTES_PRESERVED"]
        if manifest.http.status_code >= 400:
            warnings.append("OFFICIAL_NON_200_PRESERVED")
        return SourceInterpretation(
            asset_id=manifest.asset_id,
            revision_id=manifest.revision_id,
            assertions=assertions,
            distributions=[distribution],
            relations=[],
            documents=[],
            parser_contract_ids=[self.profile.table_contract_id],
            warning_codes=warnings,
        )


def build_official_discoverer(
    profile_id: str,
    dependencies: SourcePureDependencies,
    document_loader: OfficialDocumentLoader | None = None,
) -> OfficialEndpointDiscoverer:
    return OfficialEndpointDiscoverer(official_profile(profile_id), dependencies, document_loader)


def build_official_snapshot_planner(
    profile_id: str, dependencies: SourcePureDependencies
) -> OfficialEndpointSnapshotPlanner:
    return OfficialEndpointSnapshotPlanner(official_profile(profile_id), dependencies)


def build_official_interpreter(
    profile_id: str, dependencies: SourcePureDependencies
) -> OfficialEndpointInterpreter:
    return OfficialEndpointInterpreter(official_profile(profile_id), dependencies)


def build_official_connector(
    profile_id: str,
    dependencies: SourcePureDependencies,
    document_loader: OfficialDocumentLoader | None = None,
) -> tuple[
    OfficialEndpointDiscoverer, OfficialEndpointSnapshotPlanner, OfficialEndpointInterpreter
]:
    """Build the three P01 source interfaces from one data-only profile."""
    return (
        build_official_discoverer(profile_id, dependencies, document_loader),
        build_official_snapshot_planner(profile_id, dependencies),
        build_official_interpreter(profile_id, dependencies),
    )


__all__ = [
    "OFFICIAL_ENDPOINT_PROFILES",
    "OFFICIAL_HOST_POLICY_IDS",
    "OFFICIAL_HOST_POLICY_REQUIREMENTS",
    "OFFICIAL_SOURCE_DESCRIPTORS",
    "OFFICIAL_TABLE_CONTRACTS",
    "OfficialEndpointDiscoverer",
    "OfficialEndpointInterpreter",
    "OfficialEndpointProfile",
    "OfficialEndpointSnapshotPlanner",
    "OfficialPaginationTemplate",
    "OfficialQueryTemplate",
    "build_official_connector",
    "build_official_discoverer",
    "build_official_interpreter",
    "build_official_snapshot_planner",
    "official_profile",
]
