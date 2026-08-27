"""Evidence-linked interpretation of immutable DANE web artifacts."""

from __future__ import annotations

from pathlib import PurePosixPath
from urllib.parse import urlsplit

from cpdi_contracts import (
    AssetAssertionCandidate,
    DistributionCandidate,
    DocumentCandidate,
    EvidenceRef,
    RawArtifactManifest,
    SourceInterpretation,
    SourcePureDependencies,
    canonical_json_hash,
)
from cpdi_source_web.contracts import WEB_SOURCE_SYSTEM_ID


class WebInterpreter:
    def __init__(self, dependencies: SourcePureDependencies) -> None:
        self._dependencies = dependencies

    def interpret(self, manifest: RawArtifactManifest) -> SourceInterpretation:
        if manifest.source_system_id != WEB_SOURCE_SYSTEM_ID:
            raise ValueError("manifest does not belong to DANE web")
        url = str(manifest.http.final_url)
        path = urlsplit(url).path
        suffix = PurePosixPath(path).suffix.casefold()
        media_type = manifest.body.content_type
        evidence = EvidenceRef(
            evidence_id=f"web-revision-{manifest.revision_id}",
            evidence_type="source_revision",
            object_id=str(manifest.asset_id),
            source_revision_id=manifest.revision_id,
            label="Immutable DANE web raw revision",
            access_class=manifest.access_class,
            as_of=manifest.retrieved_at,
            uri=f"object://{manifest.body.bucket}/{manifest.body.key.root}",
        )
        parser_map = {
            ".csv": "cpdi.web.attachment.v1",
            ".tsv": "cpdi.web.attachment.v1",
            ".xls": "cpdi.web.attachment.v1",
            ".xlsx": "cpdi.web.attachment.v1",
            ".zip": "cpdi.web.attachment.v1",
            ".json": "cpdi.web.attachment.v1",
            ".xml": "cpdi.web.attachment.v1",
            ".parquet": "cpdi.web.attachment.v1",
        }
        is_pdf = suffix == ".pdf" or media_type == "application/pdf"
        is_html = media_type == "text/html" or suffix in {"", ".html", ".htm"}
        role = "document" if is_pdf else ("metadata" if is_html else "data")
        format_name = suffix.lstrip(".") or ("html" if is_html else None)
        distribution_seed = {"revision": str(manifest.revision_id), "url": url}
        distribution = DistributionCandidate(
            distribution_id=f"dist-{canonical_json_hash(distribution_seed)[:32]}",
            url=manifest.http.final_url,
            role=role,
            media_type=media_type,
            format=format_name,
            access_class=manifest.access_class,
            object_ref=manifest.body,
        )
        document = None
        if is_pdf:
            document = DocumentCandidate(
                document_id=f"doc-{canonical_json_hash(distribution_seed)[:32]}",
                title=PurePosixPath(path).name or "DANE document",
                role="publication",
                media_type="application/pdf",
                language="es",
                object_ref=manifest.body,
            )
        contract_id = (
            "cpdi.web.page.v1" if is_html else parser_map.get(suffix, "cpdi.web.attachment.v1")
        )
        warnings = []
        if manifest.http.status_code >= 400:
            warnings.append("WEB_BROKEN_LINK_PRESERVED")
        if role == "data":
            warnings.append("WEB_ATTACHMENT_BYTES_PRESERVED")
        return SourceInterpretation(
            asset_id=manifest.asset_id,
            revision_id=manifest.revision_id,
            assertions=[
                AssetAssertionCandidate(
                    field_path="/source/web/external_id",
                    value=manifest.external_id,
                    assertion_type="SOURCE",
                    confidence=1.0,
                    evidence=[evidence],
                ),
                AssetAssertionCandidate(
                    field_path="/source/web/body_sha256",
                    value=manifest.body.sha256.hex_digest,
                    assertion_type="SOURCE",
                    confidence=1.0,
                    evidence=[evidence],
                ),
            ],
            distributions=[distribution],
            relations=[],
            documents=[document] if document else [],
            parser_contract_ids=[contract_id],
            warning_codes=warnings,
        )


def build_interpreter(dependencies: SourcePureDependencies) -> WebInterpreter:
    return WebInterpreter(dependencies)


__all__ = ["WebInterpreter", "build_interpreter"]
