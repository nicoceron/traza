"""Evidence-linked interpretation of immutable NADA raw artifacts."""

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
from cpdi_source_nada.contracts import NADA_SOURCE_SYSTEM_ID


class NadaInterpreter:
    def __init__(self, dependencies: SourcePureDependencies) -> None:
        self._dependencies = dependencies

    def interpret(self, manifest: RawArtifactManifest) -> SourceInterpretation:
        if manifest.source_system_id != NADA_SOURCE_SYSTEM_ID:
            raise ValueError("manifest does not belong to NADA")
        url = str(manifest.http.final_url)
        path = urlsplit(url).path.lower()
        evidence = EvidenceRef(
            evidence_id=f"nada-revision-{manifest.revision_id}",
            evidence_type="source_revision",
            object_id=str(manifest.asset_id),
            source_revision_id=manifest.revision_id,
            label="Immutable NADA raw revision",
            access_class=manifest.access_class,
            as_of=manifest.retrieved_at,
            uri=f"object://{manifest.body.bucket}/{manifest.body.key.root}",
        )
        role = "metadata"
        parser_ids = ["cpdi.nada.study.v1"]
        document = None
        media_type = manifest.body.content_type
        format_name = "json" if media_type and "json" in media_type else None
        if "/ddi/" in path or (media_type and "xml" in media_type):
            role = "dictionary"
            format_name = "ddi-xml"
            parser_ids = ["cpdi.nada.variable.v1"]
        elif "/variables" in path or "/data_files" in path:
            role = "dictionary"
            parser_ids = ["cpdi.nada.variable.v1"]
        elif "/download/" in path or "/get-microdata" in path:
            role = "data"
            parser_ids = []
        elif media_type == "application/pdf" or path.endswith(".pdf"):
            role = "document"
            format_name = "pdf"
            parser_ids = []
            document_seed = {"revision": str(manifest.revision_id)}
            document = DocumentCandidate(
                document_id=f"doc-{canonical_json_hash(document_seed)[:32]}",
                title=PurePosixPath(urlsplit(url).path).name or "NADA document",
                role="documentation",
                media_type="application/pdf",
                language=None,
                object_ref=manifest.body,
            )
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
        assertions = [
            AssetAssertionCandidate(
                field_path="/source/nada/external_id",
                value=manifest.external_id,
                assertion_type="SOURCE",
                confidence=1.0,
                evidence=[evidence],
            ),
            AssetAssertionCandidate(
                field_path="/source/nada/body_sha256",
                value=manifest.body.sha256.hex_digest,
                assertion_type="SOURCE",
                confidence=1.0,
                evidence=[evidence],
            ),
        ]
        warnings = []
        if manifest.http.status_code != 200:
            warnings.append("NADA_BROKEN_LINK_PRESERVED")
        return SourceInterpretation(
            asset_id=manifest.asset_id,
            revision_id=manifest.revision_id,
            assertions=assertions,
            distributions=[distribution],
            relations=[],
            documents=[document] if document else [],
            parser_contract_ids=parser_ids,
            warning_codes=warnings,
        )


def build_interpreter(dependencies: SourcePureDependencies) -> NadaInterpreter:
    return NadaInterpreter(dependencies)


__all__ = ["NadaInterpreter", "build_interpreter"]
