"""Evidence-checked activation of already-composed analytical API services.

P20 owns the public boundary, but it does not build producer-owned lake,
search, geography, metric, report, or agent implementations.  This module
therefore treats activation as a release-time composition decision: a
separately produced service may replace the deliberate disabled service only
when a signed-by-hash promotion manifest is valid and the service satisfies
the existing public interface.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal

from cpdi_api.models import ApiServices
from cpdi_contracts import (
    AgentContext,
    ApprovedView,
    ContractViolation,
    DependencyUnavailable,
    Forbidden,
    ReadContext,
    canonical_json_dumps,
)
from cpdi_metrics import (
    CURATED_DOMAIN_SPECS,
    CURATED_DOMAIN_TABLE_CONTRACTS,
    P15_APPROVED_VIEWS,
    curated_domain_registry,
)

SCHEMA_VERSION = "1.0"
ACTIVATION_FILE_ENV = "CPDI_API_ACTIVATION_FILE"

DOMAIN_FIELDS: dict[str, tuple[str, ...]] = {
    "analytical_query": ("queries",),
    "metric_execution": ("metric_registry", "metrics"),
    "document_search": ("documents",),
    "geography_profiles": ("geographies", "geometry"),
    "report_drafts": ("report_drafts",),
    "agent": ("agents",),
}

REQUIRED_METHODS: dict[str, dict[str, tuple[str, ...]]] = {
    "analytical_query": {"queries": ("execute",)},
    "metric_execution": {"metric_registry": ("list", "registry_hash"), "metrics": ("run",)},
    "document_search": {"documents": ("search",)},
    "geography_profiles": {
        "geographies": ("search",),
        "geometry": ("build_profile",),
    },
    "report_drafts": {"report_drafts": ("prepare",)},
    "agent": {"agents": ("run",)},
}

EVIDENCE_KINDS = {
    "analytical_query": "approved_view_registry",
    "metric_execution": "metric_registry",
    "document_search": "search_snapshot",
    "geography_profiles": "geography_profile_provider",
    "report_drafts": "report_policy",
    "agent": "agent_policy",
}

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_MAX_EVIDENCE_BYTES = 64 * 1024 * 1024
_RAW_ACCESS_CLASSES = frozenset({"raw", "bronze", "bronze_external", "unknown_review_required"})


def _registry_hash(value: object) -> str:
    return hashlib.sha256(canonical_json_dumps(value).encode()).hexdigest()


_P15_CURATED_REGISTRY = curated_domain_registry(lambda _context: {})
P15_CURATED_REGISTRY_HASH = _P15_CURATED_REGISTRY.registry_hash().hex_digest
P15_CURATED_TABLE_CONTRACTS_HASH = _registry_hash(
    [item.model_dump(mode="json") for item in CURATED_DOMAIN_TABLE_CONTRACTS]
)
P15_APPROVED_VIEWS_HASH = _registry_hash(
    [item.model_dump(mode="json") for item in P15_APPROVED_VIEWS]
)
# Compatibility name for existing activation artifacts; its value now covers
# the complete producer-owned P15 serving registry, not only curated models.
P15_CURATED_APPROVED_VIEWS_HASH = P15_APPROVED_VIEWS_HASH
P15_CURATED_MODEL_IDS = frozenset(item.model_id for item in CURATED_DOMAIN_SPECS)


def _safe_text(value: object, *, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ContractViolation(
            "Activation manifest field is invalid.",
            code="API_ACTIVATION_MANIFEST_INVALID",
            field=field,
        )
    return value.strip()


def _safe_sha(value: object, *, field: str) -> str:
    candidate = _safe_text(value, field=field).casefold()
    if _SHA256.fullmatch(candidate) is None:
        raise ContractViolation(
            "Activation manifest hash is invalid.",
            code="API_ACTIVATION_HASH_INVALID",
            field=field,
        )
    return candidate


def _read_json(path: Path) -> dict[str, Any]:
    candidate = Path(path)
    if candidate.is_symlink():
        raise ContractViolation(
            "Activation evidence artifact is not a regular file.",
            code="API_ACTIVATION_EVIDENCE_INVALID",
        )
    resolved = candidate.resolve(strict=True)
    if not resolved.is_file():
        raise ContractViolation(
            "Activation evidence artifact is not a regular file.",
            code="API_ACTIVATION_EVIDENCE_INVALID",
        )
    if resolved.stat().st_size > _MAX_EVIDENCE_BYTES:
        raise ContractViolation(
            "Activation evidence artifact exceeds the size limit.",
            code="API_ACTIVATION_EVIDENCE_TOO_LARGE",
        )
    try:
        value = json.loads(resolved.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise ContractViolation(
            "Activation evidence artifact is unreadable.",
            code="API_ACTIVATION_EVIDENCE_INVALID",
        ) from None
    if not isinstance(value, dict):
        raise ContractViolation(
            "Activation evidence artifact must contain an object.",
            code="API_ACTIVATION_EVIDENCE_INVALID",
        )
    return value


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


@dataclass(frozen=True, slots=True)
class EvidenceArtifact:
    evidence_id: str
    kind: str
    path: Path
    sha256: str
    payload: Mapping[str, Any]

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any], *, expected_kind: str) -> EvidenceArtifact:
        evidence_id = _safe_text(value.get("evidence_id"), field="evidence_id")
        if _SAFE_ID.fullmatch(evidence_id) is None:
            raise ContractViolation(
                "Activation evidence ID is invalid.", code="API_ACTIVATION_EVIDENCE_INVALID"
            )
        kind = _safe_text(value.get("kind"), field="kind")
        if kind != expected_kind:
            raise ContractViolation(
                "Activation evidence kind does not match the domain.",
                code="API_ACTIVATION_EVIDENCE_KIND_MISMATCH",
            )
        raw_path = _safe_text(value.get("path"), field="path")
        path = Path(raw_path)
        if not path.is_absolute():
            raise ContractViolation(
                "Activation evidence paths must be absolute.",
                code="API_ACTIVATION_EVIDENCE_PATH_INVALID",
            )
        sha256 = _safe_sha(value.get("sha256"), field="sha256")
        try:
            actual = _hash_file(path)
        except OSError:
            raise ContractViolation(
                "Activation evidence artifact is unreadable.",
                code="API_ACTIVATION_EVIDENCE_INVALID",
            ) from None
        if actual != sha256:
            raise ContractViolation(
                "Activation evidence hash does not match the artifact.",
                code="API_ACTIVATION_EVIDENCE_HASH_MISMATCH",
            )
        payload = _read_json(path)
        return cls(evidence_id=evidence_id, kind=kind, path=path, sha256=sha256, payload=payload)


def _validate_evidence_payload(domain: str, artifact: EvidenceArtifact) -> None:
    payload = artifact.payload
    if payload.get("schema_version") != SCHEMA_VERSION:
        raise ContractViolation(
            "Activation evidence schema version is unsupported.",
            code="API_ACTIVATION_EVIDENCE_SCHEMA_INVALID",
        )
    if domain == "analytical_query":
        views = payload.get("views")
        if not isinstance(views, list) or not views:
            raise ContractViolation(
                "Approved view evidence must contain at least one view.",
                code="API_ACTIVATION_APPROVED_VIEWS_EMPTY",
            )
        parsed_views: list[ApprovedView] = []
        for raw_view in views:
            try:
                view = ApprovedView.model_validate(raw_view)
            except Exception:
                raise ContractViolation(
                    "Approved view evidence is invalid.",
                    code="API_ACTIVATION_APPROVED_VIEW_INVALID",
                ) from None
            if not view.view_name.startswith(("gold.", "report.")):
                raise ContractViolation(
                    "Only gold and report views may be activated.",
                    code="API_ACTIVATION_RAW_VIEW_FORBIDDEN",
                )
            if any(token in view.view_name.casefold() for token in ("bronze", "raw", "external")):
                raise ContractViolation(
                    "Raw or bronze views may not be activated.",
                    code="API_ACTIVATION_RAW_VIEW_FORBIDDEN",
                )
            parsed_views.append(view)
        _safe_sha(payload.get("approved_view_registry_hash"), field="approved_view_registry_hash")
        observed_hash = _registry_hash([item.model_dump(mode="json") for item in parsed_views])
        if (
            payload["approved_view_registry_hash"] != P15_APPROVED_VIEWS_HASH
            or observed_hash != P15_APPROVED_VIEWS_HASH
        ):
            raise ContractViolation(
                "Approved view evidence is not the P15 curated registry.",
                code="API_ACTIVATION_APPROVED_VIEWS_MISMATCH",
            )
        source_revisions = payload.get("source_revision_ids")
        if (
            not isinstance(source_revisions, list)
            or not source_revisions
            or not all(isinstance(item, str) and item.strip() for item in source_revisions)
        ):
            raise ContractViolation(
                "Approved view evidence must identify source revisions.",
                code="API_ACTIVATION_SOURCE_REVISION_REQUIRED",
            )
        return
    if domain == "metric_execution":
        if not _safe_sha(payload.get("registry_hash"), field="registry_hash"):
            raise ContractViolation(
                "Metric evidence must contain a registry hash.",
                code="API_ACTIVATION_METRIC_REGISTRY_INVALID",
            )
        approved_versions = payload.get("approved_versions")
        if not isinstance(approved_versions, list) or not approved_versions:
            raise ContractViolation(
                "Metric evidence must contain approved versions.",
                code="API_ACTIVATION_METRIC_REGISTRY_EMPTY",
            )
        if payload.get("curated_registry_hash") != P15_CURATED_REGISTRY_HASH:
            raise ContractViolation(
                "Metric evidence is not tied to the P15 curated model registry.",
                code="API_ACTIVATION_CURATED_REGISTRY_MISMATCH",
            )
        if payload.get("curated_table_contracts_hash") != P15_CURATED_TABLE_CONTRACTS_HASH:
            raise ContractViolation(
                "Metric evidence is not tied to P15 curated table contracts.",
                code="API_ACTIVATION_CURATED_CONTRACTS_MISMATCH",
            )
        source_revisions = payload.get("source_revision_ids")
        if (
            not isinstance(source_revisions, list)
            or not source_revisions
            or not all(isinstance(item, str) and item.strip() for item in source_revisions)
        ):
            raise ContractViolation(
                "Metric evidence must identify source revisions.",
                code="API_ACTIVATION_SOURCE_REVISION_REQUIRED",
            )
        return
    if domain == "document_search":
        if payload.get("index_name") != "documents":
            raise ContractViolation(
                "Search evidence must describe the documents index.",
                code="API_ACTIVATION_SEARCH_SNAPSHOT_INVALID",
            )
        _safe_text(payload.get("index_version"), field="index_version")
        _safe_sha(payload.get("manifest_hash"), field="manifest_hash")
        return
    if domain == "geography_profiles":
        _safe_text(payload.get("provider_version"), field="provider_version")
        artifact_hash = payload.get("provider_artifact_sha256")
        if artifact_hash is not None:
            _safe_sha(artifact_hash, field="provider_artifact_sha256")
        revisions = payload.get("source_revision_ids")
        if (
            not isinstance(revisions, list)
            or not revisions
            or not all(isinstance(item, str) and item.strip() for item in revisions)
        ):
            raise ContractViolation(
                "Geography evidence must identify source revisions.",
                code="API_ACTIVATION_GEOGRAPHY_EVIDENCE_INVALID",
            )
        return
    if domain == "report_drafts":
        _safe_text(payload.get("policy_version"), field="policy_version")
        hashes = payload.get("template_hashes")
        if not isinstance(hashes, dict) or not hashes:
            raise ContractViolation(
                "Report evidence must contain pinned template hashes.",
                code="API_ACTIVATION_REPORT_POLICY_INVALID",
            )
        for value in hashes.values():
            _safe_sha(value, field="template_hash")
        return
    if domain == "agent":
        if payload.get("enabled") is not True:
            raise ContractViolation(
                "Agent policy evidence must explicitly enable the policy.",
                code="API_ACTIVATION_AGENT_POLICY_INVALID",
            )


@dataclass(frozen=True, slots=True)
class DomainActivation:
    name: str
    status: Literal["disabled", "promoted"]
    evidence: tuple[EvidenceArtifact, ...] = ()

    @property
    def promoted(self) -> bool:
        return self.status == "promoted"


@dataclass(frozen=True, slots=True)
class ActivationConfig:
    schema_version: str
    release_id: str
    domains: Mapping[str, DomainActivation]

    @classmethod
    def disabled(cls, release_id: str) -> ActivationConfig:
        return cls(
            schema_version=SCHEMA_VERSION,
            release_id=release_id,
            domains={name: DomainActivation(name, "disabled") for name in DOMAIN_FIELDS},
        )

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> ActivationConfig:
        if value.get("schema_version") != SCHEMA_VERSION:
            raise ContractViolation(
                "Activation manifest schema version is unsupported.",
                code="API_ACTIVATION_MANIFEST_INVALID",
            )
        release_id = _safe_text(value.get("release_id"), field="release_id")
        raw_domains = value.get("domains", {})
        if not isinstance(raw_domains, Mapping):
            raise ContractViolation(
                "Activation manifest domains are invalid.",
                code="API_ACTIVATION_MANIFEST_INVALID",
            )
        unknown = set(raw_domains) - set(DOMAIN_FIELDS)
        if unknown:
            raise ContractViolation(
                "Activation manifest contains an unknown domain.",
                code="API_ACTIVATION_DOMAIN_UNKNOWN",
            )
        domains: dict[str, DomainActivation] = {}
        for name in DOMAIN_FIELDS:
            raw = raw_domains.get(name, {})
            if not isinstance(raw, Mapping):
                raise ContractViolation(
                    "Activation domain configuration is invalid.",
                    code="API_ACTIVATION_DOMAIN_INVALID",
                )
            status = raw.get("status", "disabled")
            if status not in {"disabled", "promoted"}:
                raise ContractViolation(
                    "Activation domain status is invalid.",
                    code="API_ACTIVATION_DOMAIN_INVALID",
                )
            if status == "disabled":
                domains[name] = DomainActivation(name, "disabled")
                continue
            raw_evidence = raw.get("evidence")
            if not isinstance(raw_evidence, list) or not raw_evidence:
                raise ContractViolation(
                    "A promoted domain requires evidence.",
                    code="API_ACTIVATION_EVIDENCE_REQUIRED",
                )
            evidence: list[EvidenceArtifact] = []
            seen: set[str] = set()
            for item in raw_evidence:
                if not isinstance(item, Mapping):
                    raise ContractViolation(
                        "Activation evidence entry is invalid.",
                        code="API_ACTIVATION_EVIDENCE_INVALID",
                    )
                artifact = EvidenceArtifact.from_mapping(item, expected_kind=EVIDENCE_KINDS[name])
                if artifact.evidence_id in seen:
                    raise ContractViolation(
                        "Activation evidence IDs must be unique.",
                        code="API_ACTIVATION_EVIDENCE_DUPLICATE",
                    )
                seen.add(artifact.evidence_id)
                _validate_evidence_payload(name, artifact)
                evidence.append(artifact)
            domains[name] = DomainActivation(name, "promoted", tuple(evidence))
        return cls(schema_version=SCHEMA_VERSION, release_id=release_id, domains=domains)

    @classmethod
    def from_path(cls, path: Path) -> ActivationConfig:
        candidate = Path(path)
        if candidate.is_symlink():
            raise ContractViolation(
                "Activation manifest is not a regular file.",
                code="API_ACTIVATION_MANIFEST_INVALID",
            )
        resolved = candidate.resolve(strict=True)
        if not resolved.is_file():
            raise ContractViolation(
                "Activation manifest is not a regular file.",
                code="API_ACTIVATION_MANIFEST_INVALID",
            )
        try:
            value = json.loads(resolved.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            raise ContractViolation(
                "Activation manifest is unreadable.",
                code="API_ACTIVATION_MANIFEST_INVALID",
            ) from None
        if not isinstance(value, Mapping):
            raise ContractViolation(
                "Activation manifest must contain an object.",
                code="API_ACTIVATION_MANIFEST_INVALID",
            )
        return cls.from_mapping(value)


def load_activation_config(release_id: str) -> ActivationConfig:
    """Load the optional manifest; absence means every analytical domain is off."""

    raw_path = os.environ.get(ACTIVATION_FILE_ENV, "").strip()
    if not raw_path:
        return ActivationConfig.disabled(release_id)
    config = ActivationConfig.from_path(Path(raw_path))
    if config.release_id != release_id:
        raise ContractViolation(
            "Activation manifest release does not match the running release.",
            code="API_ACTIVATION_RELEASE_MISMATCH",
        )
    return config


def _service_is_disabled(service: Any) -> bool:
    return bool(getattr(service, "safe_code", None)) and bool(getattr(service, "name", None))


def _service_satisfies(service: Any, methods: Sequence[str]) -> bool:
    return not _service_is_disabled(service) and all(
        callable(getattr(service, method, None)) for method in methods
    )


def _context_from_call(
    args: tuple[Any, ...], kwargs: Mapping[str, Any]
) -> ReadContext | AgentContext | None:
    values = (*args, *kwargs.values())
    return next(
        (value for value in values if isinstance(value, (ReadContext, AgentContext))),
        None,
    )


def _require_tenant_context(domain: str, args: tuple[Any, ...], kwargs: Mapping[str, Any]) -> None:
    context = _context_from_call(args, kwargs)
    if context is None or not context.principal_id or not context.tenant_id:
        raise Forbidden(
            "An authenticated tenant context is required.",
            code="TENANT_REQUIRED",
        )
    if not context.purpose_code:
        raise Forbidden(
            "A purpose code is required for this domain.",
            code="PURPOSE_CODE_REQUIRED",
        )


def _result_evidence(domain: str, result: Any) -> list[Any] | None:
    if domain == "document_search":
        hits = getattr(result, "hits", None)
        if hits is None:
            return None
        return [getattr(hit, "evidence", None) for hit in hits]
    if domain == "geography_profiles":
        revisions = getattr(result, "source_revision_ids", None)
        return None if revisions is None else list(revisions)
    evidence = getattr(result, "evidence", None)
    return None if evidence is None else list(evidence)


def _check_result_evidence(domain: str, result: Any) -> None:
    evidence = _result_evidence(domain, result)
    if evidence is None:
        return
    if not evidence:
        # Empty search results and geography reference lists are valid reads.
        if domain in {"document_search", "geography_profiles"}:
            return
        raise DependencyUnavailable(
            "The promoted domain returned no evidence.",
            code="DOMAIN_EVIDENCE_REQUIRED",
        )
    for item in evidence:
        if isinstance(item, str):
            if not item.strip():
                raise DependencyUnavailable(
                    "The promoted domain returned invalid evidence.",
                    code="DOMAIN_EVIDENCE_INVALID",
                )
            continue
        access_class = str(getattr(item, "access_class", "")).casefold()
        object_id = str(getattr(item, "object_id", "")).strip()
        if not object_id or access_class in _RAW_ACCESS_CLASSES:
            raise DependencyUnavailable(
                "The promoted domain returned evidence that is not releasable.",
                code="DOMAIN_EVIDENCE_ACCESS_FORBIDDEN",
            )


class _EvidenceCheckedService:
    """Small proxy enforcing the P20 context/evidence boundary."""

    def __init__(self, domain: str, target: Any, *, context_required: bool = True) -> None:
        self._domain = domain
        self._target = target
        self._context_required = context_required

    def __getattr__(self, name: str) -> Any:
        attribute = getattr(self._target, name)
        if not callable(attribute):
            return attribute
        if inspect.iscoroutinefunction(attribute):

            async def invoke_async(*args: Any, **kwargs: Any) -> Any:
                if self._context_required:
                    _require_tenant_context(self._domain, args, kwargs)
                result = await attribute(*args, **kwargs)
                _check_result_evidence(self._domain, result)
                return result

            return invoke_async

        def invoke(*args: Any, **kwargs: Any) -> Any:
            if self._context_required:
                _require_tenant_context(self._domain, args, kwargs)
            result = attribute(*args, **kwargs)
            _check_result_evidence(self._domain, result)
            return result

        return invoke


class _InactiveDomainService:
    """Typed fail-closed replacement for an unpromoted injected service."""

    def __init__(self, name: str, safe_code: str) -> None:
        self.name = name
        self.safe_code = safe_code

    def __getattr__(self, operation: str) -> Any:
        raise DependencyUnavailable(
            f"The {self.name} release artifact is not configured.",
            code=self.safe_code,
            details={"operation": operation},
        )


def activated_domains(
    services: ApiServices,
    config: ActivationConfig,
    *,
    agent_enabled: bool = False,
    curated_registry: Any | None = None,
) -> frozenset[str]:
    """Return only domains whose manifest and injected public services both pass."""

    active: set[str] = set()
    for domain, fields in DOMAIN_FIELDS.items():
        if not config.domains[domain].promoted:
            continue
        if domain == "agent" and not agent_enabled:
            continue
        if domain == "metric_execution":
            registry = curated_registry or _P15_CURATED_REGISTRY
            expected = config.domains[domain].evidence[0].payload.get("curated_registry_hash")
            try:
                model_ids = frozenset(item.model_id for item in registry.list())
                registry_hash = registry.registry_hash().hex_digest
            except (AttributeError, ContractViolation):
                continue
            if model_ids != P15_CURATED_MODEL_IDS or expected != registry_hash:
                continue
            metric_registry = services.metric_registry
            try:
                actual = metric_registry.registry_hash().hex_digest
            except (AttributeError, ContractViolation):
                continue
            if actual != config.domains[domain].evidence[0].payload.get("registry_hash"):
                continue
        if domain == "geography_profiles":
            expected = config.domains[domain].evidence[0].payload
            geometry = services.geometry
            if getattr(geometry, "provider_version", None) != expected.get("provider_version"):
                continue
            actual_revisions = tuple(
                sorted(str(item) for item in getattr(geometry, "source_revision_ids", ()))
            )
            expected_revisions = tuple(
                sorted(str(item) for item in expected["source_revision_ids"])
            )
            if not actual_revisions or actual_revisions != expected_revisions:
                continue
            expected_artifact_hash = expected.get("provider_artifact_sha256")
            if (
                expected_artifact_hash is not None
                and getattr(geometry, "provider_artifact_sha256", None) != expected_artifact_hash
            ):
                continue
        if all(
            _service_satisfies(getattr(services, field), REQUIRED_METHODS[domain].get(field, ()))
            for field in fields
        ):
            active.add(domain)
    return frozenset(active)


def apply_domain_activation(
    services: ApiServices,
    config: ActivationConfig,
    *,
    agent_enabled: bool = False,
    curated_registry: Any | None = None,
) -> ApiServices:
    """Wrap promoted implementations, preserving disabled defaults otherwise."""

    active = activated_domains(
        services,
        config,
        agent_enabled=agent_enabled,
        curated_registry=curated_registry,
    )
    updates: dict[str, Any] = {}
    safe_codes = {
        "analytical_query": "APPROVED_VIEWS_NOT_PROMOTED",
        "metric_execution": "METRIC_ARTIFACT_NOT_PROMOTED",
        "document_search": "SEARCH_INDEX_NOT_PROMOTED",
        "geography_profiles": "GEOGRAPHY_ARTIFACT_NOT_PROMOTED",
        "report_drafts": "REPORT_PIPELINE_NOT_PROMOTED",
        "agent": "AGENT_DISABLED",
    }
    for domain, fields in DOMAIN_FIELDS.items():
        if domain in active:
            for field in fields:
                updates[field] = _EvidenceCheckedService(
                    domain,
                    getattr(services, field),
                    context_required=field not in {"metric_registry"},
                )
        else:
            for field in fields:
                updates[field] = _InactiveDomainService(domain, safe_codes[domain])
    return replace(services, **updates)


__all__ = [
    "ACTIVATION_FILE_ENV",
    "P15_APPROVED_VIEWS_HASH",
    "P15_CURATED_APPROVED_VIEWS_HASH",
    "P15_CURATED_MODEL_IDS",
    "P15_CURATED_REGISTRY_HASH",
    "P15_CURATED_TABLE_CONTRACTS_HASH",
    "ActivationConfig",
    "DomainActivation",
    "EvidenceArtifact",
    "activated_domains",
    "apply_domain_activation",
    "load_activation_config",
]
