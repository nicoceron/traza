"""DANE page/attachment snapshot planning and federated handoff gates."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

from cpdi_contracts import (
    CheckpointCandidate,
    ContractViolation,
    FetchRequest,
    PlannedFetch,
    SnapshotPlan,
    SourceAsset,
    SourcePureDependencies,
    SourceRevisionSummary,
)
from cpdi_source_web.contracts import WEB_HOST_POLICY_ID, WEB_SOURCE_SYSTEM_ID

_LEGACY_PARSER_HINTS = {
    "delimited": "delimited-text",
    "xlsx": "spreadsheet",
    "html-metadata": "html-text",
}


def _normalized(asset: SourceAsset) -> Mapping[str, Any]:
    value = asset.source_metadata.get("normalized")
    return value if isinstance(value, Mapping) else {}


class WebSnapshotPlanner:
    """Fetch only approved DANE-hosted bytes; federated resources are adapter handoffs."""

    def __init__(
        self,
        dependencies: SourcePureDependencies,
        *,
        max_response_bytes: int = 536_870_912,
    ) -> None:
        if max_response_bytes < 1:
            raise ValueError("max_response_bytes must be positive")
        self._dependencies = dependencies
        self.max_response_bytes = max_response_bytes

    @staticmethod
    def _request(
        asset: SourceAsset,
        *,
        method: str,
        accept: str,
        suffix: str,
        max_response_bytes: int,
    ) -> FetchRequest:
        url = str(asset.canonical_url)
        if urlsplit(url).hostname != "www.dane.gov.co":
            raise ContractViolation(
                "Web snapshot request escaped the DANE host.", code="WEB_FEDERATED_FETCH_BLOCKED"
            )
        return FetchRequest(
            source_system_id=asset.source_system_id,
            asset_id=asset.asset_id,
            url=url,
            method=method,  # type: ignore[arg-type]
            headers={"Accept": accept},
            host_policy_id=WEB_HOST_POLICY_ID,
            expected_content_types=[accept],
            max_response_bytes=max_response_bytes,
            idempotency_key=f"web:{asset.asset_id}:{suffix}",
        )

    @staticmethod
    def _replacement(
        normalized: Mapping[str, Any], previous: SourceRevisionSummary | None
    ) -> tuple[bool, CheckpointCandidate | None]:
        signature = normalized.get("attachment_signature")
        if not isinstance(signature, str) or not signature:
            return False, None
        previous_checkpoint = previous.checkpoint if previous is not None else None
        previous_signature = (
            previous_checkpoint.get("attachment_signature")
            if isinstance(previous_checkpoint, Mapping)
            else None
        )
        changed = previous_signature is not None and previous_signature != signature
        return changed, CheckpointCandidate(kind="attachment_signature", value=signature)

    def plan_snapshot(
        self,
        asset: SourceAsset,
        previous: SourceRevisionSummary | None,
    ) -> SnapshotPlan:
        if asset.source_system_id != WEB_SOURCE_SYSTEM_ID:
            raise ContractViolation("Snapshot asset is not DANE web.", code="WEB_SOURCE_MISMATCH")
        normalized = _normalized(asset)
        authoritative_host = str(
            normalized.get("authoritative_host")
            or urlsplit(str(asset.canonical_url)).hostname
            or ""
        )
        if authoritative_host != "www.dane.gov.co" or asset.resource_kind in {
            "federated_resource",
            "web_dashboard",
        }:
            return SnapshotPlan(
                asset_id=asset.asset_id,
                mode="metadata_only",
                parts=[],
                access_class=asset.access_class,
                warnings=[
                    "WEB_FEDERATED_HANDOFF_REQUIRED",
                    "WEB_NEXT_SOURCE_"
                    + str(normalized.get("next_source_family") or "external").upper(),
                ],
            )
        if asset.resource_kind in {"web_page", "web_application"}:
            warning = (
                ["WEB_JAVASCRIPT_ONLY_CATALOG_ENTRY"]
                if normalized.get("interactive_status") == "javascript_only"
                else []
            )
            return SnapshotPlan(
                asset_id=asset.asset_id,
                mode="metadata_only",
                parts=[
                    PlannedFetch(
                        part_id="page-html",
                        role="metadata",
                        request=self._request(
                            asset,
                            method="GET",
                            accept="text/html",
                            suffix="page-html",
                            max_response_bytes=min(self.max_response_bytes, 67_108_864),
                        ),
                        parser_hint="html-text",
                        required=True,
                    )
                ],
                access_class="PUBLIC",
                warnings=warning,
            )
        if asset.resource_kind != "web_attachment":
            raise ContractViolation(
                "Web resource kind is unsupported.", code="WEB_KIND_UNSUPPORTED"
            )
        media_type = str(normalized.get("media_type") or "application/octet-stream")
        raw_parser_hint = (
            str(normalized["parser_hint"]) if normalized.get("parser_hint") is not None else None
        )
        parser_hint = _LEGACY_PARSER_HINTS.get(raw_parser_hint, raw_parser_hint)
        role = "document" if media_type == "application/pdf" else "data"
        replacement, checkpoint = self._replacement(normalized, previous)
        warnings = ["WEB_ATTACHMENT_CHANGED"] if replacement else []
        return SnapshotPlan(
            asset_id=asset.asset_id,
            mode="full_snapshot",
            parts=[
                PlannedFetch(
                    part_id="attachment-head",
                    role="metadata",
                    request=self._request(
                        asset,
                        method="HEAD",
                        accept=media_type,
                        suffix="attachment-head",
                        max_response_bytes=1_048_576,
                    ),
                    parser_hint=None,
                    required=False,
                ),
                PlannedFetch(
                    part_id="attachment-body",
                    role=role,
                    request=self._request(
                        asset,
                        method="GET",
                        accept=media_type,
                        suffix="attachment-body",
                        max_response_bytes=self.max_response_bytes,
                    ),
                    parser_hint=parser_hint,
                    required=True,
                ),
            ],
            checkpoint_candidate=checkpoint,
            replacement_suspected=replacement,
            access_class="PUBLIC",
            warnings=warnings,
        )


def build_snapshot_planner(dependencies: SourcePureDependencies) -> WebSnapshotPlanner:
    return WebSnapshotPlanner(dependencies)


__all__ = ["WebSnapshotPlanner", "build_snapshot_planner"]
