"""Interpret immutable Socrata raw manifests into evidence-linked candidates."""

from __future__ import annotations

from urllib.parse import urlsplit

from cpdi_contracts import (
    AssetAssertionCandidate,
    DistributionCandidate,
    EvidenceRef,
    RawArtifactManifest,
    SourceInterpretation,
    SourcePureDependencies,
    canonical_json_hash,
)
from cpdi_source_socrata.contracts import SOCRATA_SOURCE_SYSTEM_ID


def _format_from_url(url: str, content_type: str | None) -> tuple[str | None, str | None]:
    lowered = (content_type or "").split(";", 1)[0].strip().lower()
    path = urlsplit(url).path.lower()
    if lowered in {"application/json", "application/geo+json"} or path.endswith(".json"):
        return lowered or "application/json", "geojson" if "geo" in lowered else "json"
    if lowered in {"text/csv", "application/csv"} or path.endswith(".csv"):
        return lowered or "text/csv", "csv"
    if lowered in {"application/octet-stream", "application/zip"}:
        return lowered, "binary"
    return lowered or None, None


class SocrataInterpreter:
    """Create source assertions without reopening raw bodies or metadata objects."""

    def __init__(self, dependencies: SourcePureDependencies) -> None:
        self._dependencies = dependencies

    def interpret(self, manifest: RawArtifactManifest) -> SourceInterpretation:
        if manifest.source_system_id != SOCRATA_SOURCE_SYSTEM_ID:
            raise ValueError("manifest does not belong to the Socrata source")
        evidence = EvidenceRef(
            evidence_id=f"socrata-revision-{manifest.revision_id}",
            evidence_type="source_revision",
            object_id=str(manifest.asset_id),
            source_revision_id=manifest.revision_id,
            label="Immutable Socrata raw revision",
            access_class=manifest.access_class,
            as_of=manifest.retrieved_at,
            uri=f"object://{manifest.body.bucket}/{manifest.body.key.root}",
        )
        assertion_values = (
            ("/source/socrata/external_id", manifest.external_id),
            ("/source/socrata/http_status", manifest.http.status_code),
            ("/source/socrata/body_sha256", manifest.body.sha256.hex_digest),
            ("/source/socrata/retrieved_at", manifest.retrieved_at.isoformat()),
            (
                "/source/socrata/source_updated_at",
                manifest.source_updated_at.isoformat() if manifest.source_updated_at else None,
            ),
        )
        assertions = [
            AssetAssertionCandidate(
                field_path=field,
                value=value,
                assertion_type="SOURCE",
                confidence=1.0,
                evidence=[evidence],
            )
            for field, value in assertion_values
        ]
        request_url = str(manifest.http.request_url)
        media_type, format_name = _format_from_url(request_url, manifest.body.content_type)
        role = (
            "metadata"
            if "/api/views/" in urlsplit(request_url).path
            and not any(marker in urlsplit(request_url).path for marker in ("/query", "/export"))
            else "data"
        )
        distribution_seed = {"revision": str(manifest.revision_id), "url": request_url}
        distribution = DistributionCandidate(
            distribution_id=f"dist-{canonical_json_hash(distribution_seed)[:32]}",
            url=manifest.http.final_url,
            role=role,
            media_type=media_type,
            format=format_name,
            access_class=manifest.access_class,
            object_ref=manifest.body,
        )
        parser_contract_ids = []
        if role == "data" and format_name in {"json", "geojson", "csv"}:
            parser_contract_ids = ["cpdi.socrata.row-envelope.v1"]
        warnings = []
        if role == "metadata":
            warnings.append("SOCRATA_METADATA_PART")
        if manifest.http.status_code != 200:
            warnings.append("SOCRATA_NON_200_PRESERVED")
        return SourceInterpretation(
            asset_id=manifest.asset_id,
            revision_id=manifest.revision_id,
            assertions=assertions,
            distributions=[distribution],
            relations=[],
            documents=[],
            parser_contract_ids=parser_contract_ids,
            warning_codes=warnings,
        )


def build_interpreter(dependencies: SourcePureDependencies) -> SocrataInterpreter:
    """Build the pure Socrata source interpreter."""
    return SocrataInterpreter(dependencies)


__all__ = ["SocrataInterpreter", "build_interpreter"]
