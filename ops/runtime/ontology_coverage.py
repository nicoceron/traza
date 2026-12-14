"""Read-only serving of hash-verified ontology mappings and complete review queue."""

import gzip
import hashlib
import json
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

from cpdi_contracts import ContractViolation, DependencyUnavailable
from ops.runtime.source_recovery_summary import validate_current_recovery
from ops.runtime.source_semantics import validate_source_semantics


class OntologyCoverage:
    @staticmethod
    def _index_identity(path: Path):
        value = path.stat()
        return (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns)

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
        self.source_semantics = validate_source_semantics(self.mappings)
        self.foundation = self._foundation_summary(data / "source-foundation")
        self.resource_index = self._resource_index(data / "source-foundation")

    def _resource_index(self, root: Path):
        manifest_path = root / "coverage-matrix" / "manifest.json"
        if not manifest_path.exists():
            return None
        try:
            manifest = json.loads(manifest_path.read_text())
            if (
                manifest["version"] != "coverage-matrix/1"
                or manifest["raw_rows_retained"] is not False
                or manifest["raw_values_retained"] is not False
                or manifest["raw_pii_retained"] is not False
                or manifest["semantic_auto_promoted"] is not False
                or manifest["inputs"]["root_resources"]["sha256"] != self.foundation["version"]
            ):
                raise ValueError("coverage index source revision mismatch")
            indexes = [
                (name, record)
                for name, record in manifest["artifacts"].items()
                if name.endswith(".sqlite3")
            ]
            if len(indexes) != 1:
                raise ValueError("one coverage index required")
            name, declaration = indexes[0]
            path = (manifest_path.parent / name).resolve()
            if not path.is_relative_to(manifest_path.parent.resolve()):
                raise ValueError("invalid index path")
            fingerprint = self._index_identity(path)
            with path.open("rb") as stream:
                version = hashlib.file_digest(stream, "sha256").hexdigest()
            if version != declaration["sha256"]:
                raise ValueError("index hash mismatch")
            uri = path.as_uri() + "?mode=ro&immutable=1"
            with closing(sqlite3.connect(uri, uri=True)) as db:
                count = db.execute("SELECT count(*) FROM resource_matrix").fetchone()[0]
                if count != self.foundation["known_resource_records"]:
                    raise ValueError("coverage index count mismatch")
                kinds = [
                    row[0]
                    for row in db.execute(
                        "SELECT DISTINCT resource_kind FROM resource_matrix ORDER BY resource_kind"
                    )
                ]
                statuses = [
                    row[0]
                    for row in db.execute(
                        "SELECT DISTINCT access_status FROM resource_matrix ORDER BY access_status"
                    )
                ]
            if self._index_identity(path) != fingerprint:
                raise ValueError("index changed during verification")
            return {
                "uri": uri,
                "version": version,
                "kinds": kinds,
                "access_statuses": statuses,
                "path": path,
                "fingerprint": fingerprint,
            }
        except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
            raise ContractViolation(
                "Source resource index failed verification.", code="SOURCE_RESOURCE_INDEX_INVALID"
            ) from None

    @staticmethod
    def _foundation_summary(root: Path):
        """Expose source-layer evidence without loading the field graph into API RAM."""
        path = root / "manifest.json"
        if not path.exists():
            return {"available": False, "first_layer_complete": False}
        try:
            manifest = json.loads(path.read_text())
            if manifest["version"] != "source-foundation/1":
                raise ValueError("unsupported foundation revision")
            for component, expected_hash in manifest["component_manifest_sha256"].items():
                gap_batch = (
                    component.startswith("gap-profiles/batch-")
                    and len(component.removeprefix("gap-profiles/batch-")) == 4
                    and component.removeprefix("gap-profiles/batch-").isascii()
                    and component.removeprefix("gap-profiles/batch-").isdigit()
                )
                if (
                    component not in {"socrata", "supplemental", "geospatial", "live-socrata"}
                    and not gap_batch
                ):
                    raise ValueError("unknown source foundation component")
                with (root / component / "manifest.json").open("rb") as stream:
                    if hashlib.file_digest(stream, "sha256").hexdigest() != expected_hash:
                        raise ValueError("source foundation component revision mismatch")
            artifact = root / "resources.jsonl.gz"
            for component, expected_hash in manifest.get("enrichment_manifest_sha256", {}).items():
                if component not in {
                    "siep-mapping",
                    "join-validation",
                    "geospatial-values",
                    "siep-values",
                    "terminal-recovery",
                    "semantic-contracts",
                    "coverage-matrix",
                }:
                    raise ValueError("unknown source evidence enrichment")
                component_path = (root / component / "manifest.json").resolve()
                if not component_path.is_relative_to(root.resolve()):
                    raise ValueError("invalid evidence enrichment path")
                with component_path.open("rb") as stream:
                    if hashlib.file_digest(stream, "sha256").hexdigest() != expected_hash:
                        raise ValueError("source evidence enrichment revision mismatch")
            for name, expected_hash in manifest.get("recovery_input_sha256", {}).items():
                if name not in {
                    "gap-profiles/assignment.json",
                    "gap-profiles/sparse-recovery-contract.json",
                }:
                    raise ValueError("invalid recovery dependency path")
                with (root / name).open("rb") as stream:
                    if hashlib.file_digest(stream, "sha256").hexdigest() != expected_hash:
                        raise ValueError("source foundation recovery revision mismatch")
            for name, expected_hash in manifest.get("review_input_sha256", {}).items():
                review_file = (root / name).resolve()
                review_root = (root / "semantic-reviews").resolve()
                if not review_root.is_relative_to(root.resolve()) or not review_file.is_relative_to(
                    review_root
                ):
                    raise ValueError("invalid review dependency path")
                with review_file.open("rb") as stream:
                    if hashlib.file_digest(stream, "sha256").hexdigest() != expected_hash:
                        raise ValueError("source foundation review revision mismatch")
            expected = manifest["artifacts"][artifact.name]
            with artifact.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != expected["sha256"]:
                    raise ValueError("foundation resource hash mismatch")
            seen, usable, nondata, reasons = set(), 0, 0, Counter()
            with gzip.open(artifact, "rt") as stream:
                for line in stream:
                    row = json.loads(line)
                    if row["source_identity"] in seen:
                        raise ValueError("foundation duplicate resource")
                    seen.add(row["source_identity"])
                    usable += row["whole_resource_usable"] is True
                    nondata += row.get("reviewed_nondata") is True
                    reasons.update(row["unresolved"])
            counts = manifest["counts"]
            validate_current_recovery(root, manifest)
            if (
                len(seen) != expected["records"]
                or len(seen) != counts["known_resource_records"]
                or usable != counts["whole_resource_usable"]
                or nondata != counts["reviewed_nondata_resources"]
                or len(seen) - usable - nondata != counts["unresolved_resource_records"]
                or dict(reasons) != counts["unresolved_reasons"]
                or counts["first_layer_complete"]
                is not (bool(seen) and usable + nondata == len(seen))
                or manifest["semantic_auto_promoted"] is not False
                or manifest["raw_rows_retained"] is not False
            ):
                raise ValueError("foundation counters or flags changed")
            return {
                "available": True,
                **counts,
                "version": expected["sha256"],
                "whole_inventory_freshly_sampled": manifest["whole_inventory_freshly_sampled"],
                "accounting_validation": manifest["accounting_validation"],
                "semantic_approval_from_accounting": False,
            }
        except (OSError, EOFError, ValueError, KeyError, TypeError):
            raise ContractViolation(
                "Source foundation evidence failed verification.",
                code="SOURCE_FOUNDATION_INVALID",
            ) from None

    def summary(self):
        return {
            **self.manifest,
            "ontology": self.mappings,
            "source_foundation": self.foundation,
            "resource_index_available": self.resource_index is not None,
        }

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

    def resources(self, query: str, kind: str, access_status: str, offset: int, limit: int):
        index = self.resource_index
        if index is None:
            raise DependencyUnavailable(
                "Source resource index is not configured.", code="SOURCE_RESOURCE_INDEX_UNAVAILABLE"
            )
        if (
            len(query) > 160
            or kind not in {"all", *index["kinds"]}
            or access_status not in {"all", *index["access_statuses"]}
            or not 1 <= limit <= 100
            or not 0 <= offset <= 1_000_000
        ):
            raise ContractViolation("Invalid source resource page.", code="ONTOLOGY_QUERY_INVALID")
        clauses, params = [], []
        if kind != "all":
            clauses.append("resource_kind = ?")
            params.append(kind)
        if access_status != "all":
            clauses.append("access_status = ?")
            params.append(access_status)
        if query:
            clauses.append("instr(search_text, ?) > 0")
            params.append(query.casefold())
        # Only fixed clauses are composed; all caller values stay parameters.
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        try:
            if self._index_identity(index["path"]) != index["fingerprint"]:
                raise ValueError("verified index changed")
            with closing(sqlite3.connect(index["uri"], uri=True)) as db:
                db.row_factory = sqlite3.Row
                # Every value is parameter-bound; the SQL structure is closed.
                total = db.execute(
                    "SELECT count(*) FROM resource_matrix" + where,  # noqa: S608
                    params,
                ).fetchone()[0]
                result = {
                    "items": [],
                    "total": total,
                    "next_offset": offset + limit,
                    "version": index["version"],
                    "filters": {
                        "kinds": index["kinds"],
                        "access_statuses": index["access_statuses"],
                    },
                    "semantic_approval_from_accounting": False,
                }
                items = result["items"]
                response_bytes = len(json.dumps(result, ensure_ascii=False).encode()) + 20
                for row in db.execute(
                    "SELECT * FROM resource_matrix"  # noqa: S608 - closed clauses only
                    + where
                    + " ORDER BY source_identity LIMIT ? OFFSET ?",
                    (*params, limit, offset),
                ):
                    record = dict(row)
                    for name in (
                        "source_families",
                        "source_claimed_kinds",
                        "declared_endpoints",
                        "tested_access",
                        "schema_coverage",
                        "semantic_gaps",
                        "existing_projection_ids",
                        "usecase_mappings",
                        "parent_refs",
                        "provenance",
                        "next_action",
                    ):
                        record[name] = json.loads(record.pop(name + "_json"))
                    for name in ("current_inventory_present", "current_revision_verified"):
                        record[name] = bool(record[name])
                    record.pop("search_text", None)
                    record["source_semantic_contracts"] = [
                        rule
                        for rule in getattr(self, "source_semantics", [])
                        if rule["source_identity"] == record["source_identity"]
                    ]
                    size = len(json.dumps(record, ensure_ascii=False).encode()) + 2
                    if response_bytes + size > 4_000_000:
                        if not items:
                            raise ValueError("resource exceeds response budget")
                        break
                    response_bytes += size
                    items.append(record)
            if self._index_identity(index["path"]) != index["fingerprint"]:
                raise ValueError("verified index changed during read")
        except (OSError, sqlite3.Error, ValueError):
            raise ContractViolation(
                "Source resource page failed verification.", code="SOURCE_RESOURCE_INDEX_INVALID"
            ) from None
        result["next_offset"] = offset + len(items) if offset + len(items) < total else None
        return result
