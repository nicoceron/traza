"""Read-only serving of hash-verified ontology mappings and complete review queue."""

import gzip
import hashlib
import json
from collections import Counter
from pathlib import Path

from cpdi_contracts import ContractViolation


class OntologyCoverage:
    def __init__(self, data: Path):
        manifest = json.loads((data / "ontology-coverage-manifest.json").read_text())
        artifact = data / "ontology-coverage.jsonl.gz"
        mappings = data / "ontology-mappings.json"
        for path, expected in (
            (artifact, manifest["artifact_sha256"]),
            (mappings, manifest["mapping_sha256"]),
        ):
            with path.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                    raise ContractViolation(
                        "Ontology evidence changed.", code="ONTOLOGY_HASH_MISMATCH"
                    )
        with gzip.open(artifact, "rt") as stream:
            self.rows = [json.loads(line) for line in stream]
        if len(self.rows) != manifest["records"] or len(
            {row["source_identity"] for row in self.rows}
        ) != len(self.rows):
            raise ContractViolation(
                "Ontology coverage is incomplete.", code="ONTOLOGY_COVERAGE_INVALID"
            )
        if (
            dict(Counter(row["workflow_status"] for row in self.rows))
            != manifest["workflow_statuses"]
        ):
            raise ContractViolation("Ontology counts changed.", code="ONTOLOGY_COVERAGE_INVALID")
        self.manifest, self.mappings = manifest, json.loads(mappings.read_text())

    def summary(self):
        return {**self.manifest, "ontology": self.mappings}

    def datasets(self, query: str, status: str, offset: int, limit: int):
        if (
            status not in {"all", "not_profiled", "needs_review", "executable_projection"}
            or not 1 <= limit <= 100
            or not 0 <= offset <= 100_000
            or len(query) > 160
        ):
            raise ContractViolation(
                "Ontology page scope is invalid.", code="ONTOLOGY_QUERY_INVALID"
            )
        rows = [
            row
            for row in self.rows
            if (status == "all" or row["workflow_status"] == status)
            and query.casefold() in f"{row['source_identity']} {row['title_untrusted']}".casefold()
        ]
        return {
            "items": rows[offset : offset + limit],
            "total": len(rows),
            "next_offset": offset + limit if offset + limit < len(rows) else None,
            "version": self.manifest["artifact_sha256"],
            "review_required": True,
        }
