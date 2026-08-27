"""Metadata-first NADA snapshot planning with access gates."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any
from urllib.parse import quote, urlsplit

from cpdi_contracts import (
    ContractViolation,
    FetchRequest,
    PlannedFetch,
    SnapshotPlan,
    SourceAsset,
    SourcePureDependencies,
    SourceRevisionSummary,
)
from cpdi_source_nada.access import NadaAccessClassifier, NadaAccessDecision
from cpdi_source_nada.contracts import NADA_HOST_POLICY_ID, NADA_SOURCE_SYSTEM_ID
from cpdi_source_nada.discovery import split_nada_study_identity

type NadaAuthorizationResolver = Callable[[SourceAsset, NadaAccessDecision], bool]


def _literal_metadata(asset: SourceAsset) -> Mapping[str, Any]:
    literal = asset.source_metadata.get("literal")
    return literal if isinstance(literal, Mapping) else asset.source_metadata


def _details(asset: SourceAsset) -> Mapping[str, Any]:
    literal = _literal_metadata(asset)
    dataset = literal.get("dataset")
    return dataset if isinstance(dataset, Mapping) else literal


def _safe_source_url(domain: str, value: object) -> str | None:
    if not isinstance(value, str) or not value.startswith("https://"):
        return None
    parsed = urlsplit(value)
    return value if parsed.hostname and parsed.hostname.lower() == domain else None


class NadaSnapshotPlanner:
    """Plan metadata/package inventory first and data bytes only after access decision."""

    def __init__(
        self,
        dependencies: SourcePureDependencies,
        access_classifier: NadaAccessClassifier | None = None,
        authorization_resolver: NadaAuthorizationResolver | None = None,
        *,
        max_response_bytes: int = 268_435_456,
    ) -> None:
        self._dependencies = dependencies
        self.access_classifier = access_classifier or NadaAccessClassifier()
        self.authorization_resolver = authorization_resolver
        self.max_response_bytes = max_response_bytes

    @staticmethod
    def _request(
        asset: SourceAsset,
        *,
        url: str,
        accept: str,
        suffix: str,
        max_response_bytes: int,
    ) -> FetchRequest:
        return FetchRequest(
            source_system_id=asset.source_system_id,
            asset_id=asset.asset_id,
            url=url,
            headers={"Accept": accept},
            host_policy_id=NADA_HOST_POLICY_ID,
            expected_content_types=[accept],
            max_response_bytes=max_response_bytes,
            idempotency_key=f"nada:{asset.asset_id}:{suffix}",
        )

    def _metadata_parts(self, asset: SourceAsset, domain: str, idno: str) -> list[PlannedFetch]:
        encoded = quote(idno, safe="")
        base = f"https://{domain}/index.php/api/catalog"
        specs = (
            ("study-json", "metadata", f"{base}/{encoded}", "application/json", "json", True),
            (
                "export-json",
                "metadata",
                f"{base}/json/{encoded}",
                "application/json",
                "json",
                False,
            ),
            (
                "ddi-codebook",
                "dictionary",
                f"{base}/ddi/{encoded}",
                "application/xml",
                "xml-ddi",
                False,
            ),
            (
                "data-file-inventory",
                "metadata",
                f"{base}/{encoded}/data_files",
                "application/json",
                "json",
                True,
            ),
            (
                "variables",
                "dictionary",
                f"{base}/{encoded}/variables",
                "application/json",
                "json",
                False,
            ),
        )
        parts = []
        for part_id, role, url, accept, parser_hint, required in specs:
            parts.append(
                PlannedFetch(
                    part_id=part_id,
                    role=role,
                    request=self._request(
                        asset,
                        url=url,
                        accept=accept,
                        suffix=part_id,
                        max_response_bytes=min(self.max_response_bytes, 67_108_864),
                    ),
                    parser_hint=parser_hint,
                    required=required,
                )
            )
        return parts

    def _document_parts(
        self, asset: SourceAsset, domain: str, details: Mapping[str, Any]
    ) -> tuple[list[PlannedFetch], list[str]]:
        links = (
            ("questionnaire", "document", details.get("link_questionnaire")),
            ("methodology", "methodology", details.get("link_technical")),
            ("report", "document", details.get("link_report")),
            ("indicator", "dictionary", details.get("link_indicator")),
            ("dublin-core", "metadata", details.get("dublin_core_url")),
            ("package-inventory", "metadata", details.get("package_inventory_url")),
        )
        parts: list[PlannedFetch] = []
        warnings: list[str] = []
        for part_id, role, raw_url in links:
            url = _safe_source_url(domain, raw_url)
            if raw_url and url is None:
                warnings.append(f"NADA_EXTERNAL_{part_id.upper().replace('-', '_')}_DEFERRED")
                continue
            if url is None:
                continue
            media_type = (
                "application/json"
                if part_id in {"dublin-core", "package-inventory"}
                else "application/pdf"
            )
            parts.append(
                PlannedFetch(
                    part_id=part_id,
                    role=role,
                    request=self._request(
                        asset,
                        url=url,
                        accept=media_type,
                        suffix=part_id,
                        max_response_bytes=self.max_response_bytes,
                    ),
                    parser_hint="json" if media_type == "application/json" else "pdf-metadata",
                    required=False,
                )
            )
        return parts, warnings

    def _distribution_parts(
        self,
        asset: SourceAsset,
        domain: str,
        details: Mapping[str, Any],
        decision: NadaAccessDecision,
    ) -> tuple[list[PlannedFetch], list[str], bool]:
        authorized = decision.allow_data_bytes
        if not authorized and decision.authorization_required and self.authorization_resolver:
            authorized = bool(self.authorization_resolver(asset, decision))
        distributions = details.get("data_distributions") or details.get("distributions") or []
        if not isinstance(distributions, list):
            distributions = []
        warnings = list(decision.rationale_codes)
        if not authorized:
            if distributions:
                warnings.append("NADA_DATA_BYTES_BLOCKED_BY_ACCESS_POLICY")
            return [], warnings, False
        parts: list[PlannedFetch] = []
        for index, distribution in enumerate(distributions):
            if not isinstance(distribution, Mapping):
                continue
            url = _safe_source_url(domain, distribution.get("url"))
            if url is None:
                warnings.append("NADA_DISTRIBUTION_HOST_DEFERRED")
                continue
            media_type = str(distribution.get("media_type") or "application/octet-stream")
            parts.append(
                PlannedFetch(
                    part_id=f"data-distribution-{index:04d}",
                    role="data",
                    request=self._request(
                        asset,
                        url=url,
                        accept=media_type,
                        suffix=f"data-{index:04d}",
                        max_response_bytes=self.max_response_bytes,
                    ),
                    parser_hint=(
                        str(distribution.get("parser_hint"))
                        if distribution.get("parser_hint")
                        else None
                    ),
                    required=bool(distribution.get("required", True)),
                )
            )
        if not parts:
            warnings.append("NADA_DATA_DISTRIBUTION_NOT_ADVERTISED")
        if authorized and decision.authorization_required:
            warnings.append("NADA_EXTERNAL_AUTHORIZATION_APPROVED")
        return parts, warnings, authorized

    def plan_snapshot(
        self,
        asset: SourceAsset,
        previous: SourceRevisionSummary | None,
    ) -> SnapshotPlan:
        del previous
        if asset.source_system_id != NADA_SOURCE_SYSTEM_ID:
            raise ContractViolation("Snapshot asset is not NADA.", code="NADA_SOURCE_MISMATCH")
        if asset.resource_kind == "nada_collection":
            normalized = asset.source_metadata.get("normalized")
            normalized = normalized if isinstance(normalized, Mapping) else {}
            repository_id = str(normalized.get("repository_id") or "").strip()
            domain = urlsplit(str(asset.canonical_url)).hostname or ""
            if not repository_id or not domain:
                raise ContractViolation(
                    "NADA collection identity is incomplete.", code="NADA_COLLECTION_ID"
                )
            return SnapshotPlan(
                asset_id=asset.asset_id,
                mode="metadata_only",
                parts=[
                    PlannedFetch(
                        part_id="collection",
                        role="metadata",
                        request=self._request(
                            asset,
                            url=(
                                f"https://{domain}/index.php/api/catalog/collections/"
                                f"{quote(repository_id, safe='')}"
                            ),
                            accept="application/json",
                            suffix="collection",
                            max_response_bytes=16_777_216,
                        ),
                        parser_hint="json",
                        required=True,
                    )
                ],
                access_class="METADATA_ONLY",
            )
        domain, idno = split_nada_study_identity(asset.external_id)
        details = _details(asset)
        decision = self.access_classifier.classify(asset.source_metadata)
        parts = self._metadata_parts(asset, domain, idno)
        document_parts, document_warnings = self._document_parts(asset, domain, details)
        data_parts, access_warnings, authorized = self._distribution_parts(
            asset, domain, details, decision
        )
        parts.extend(document_parts)
        parts.extend(data_parts)
        warnings = [*document_warnings, *access_warnings]
        if decision.contradictory:
            warnings.append("NADA_ACCESS_CONTRADICTION_REVIEW_REQUIRED")
        mode = "full_snapshot" if data_parts else "metadata_only"
        if authorized and decision.authorization_required:
            mode = "on_demand"
        return SnapshotPlan(
            asset_id=asset.asset_id,
            mode=mode,
            parts=parts,
            checkpoint_candidate=None,
            replacement_suspected=False,
            access_class=decision.access_class,
            warnings=list(dict.fromkeys(warnings)),
        )


def build_snapshot_planner(dependencies: SourcePureDependencies) -> NadaSnapshotPlanner:
    return NadaSnapshotPlanner(dependencies)


__all__ = ["NadaAuthorizationResolver", "NadaSnapshotPlanner", "build_snapshot_planner"]
