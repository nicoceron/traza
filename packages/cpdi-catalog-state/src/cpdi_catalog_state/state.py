"""Transactional catalog repositories backed exclusively by catalog.sqlite."""

from __future__ import annotations

import base64
import hashlib
import sqlite3
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from cpdi_catalog_state.source_generations import SourceGenerationRepository
from cpdi_catalog_state.sqlite import (
    CatalogDatabase,
    dump_model,
    ensure_version,
    hash_ref,
    load_model,
    parse_json,
    require_row,
    utc_text,
)
from cpdi_contracts import (
    AssetAssertion,
    AssetAssertionCandidate,
    AssetDetail,
    AssetId,
    CatalogAssetDetailOptions,
    CatalogEvent,
    CatalogScan,
    CatalogSearchItem,
    CatalogSearchRequest,
    CatalogSearchResult,
    CheckpointCandidate,
    CheckpointRecord,
    Conflict,
    ContractViolation,
    CoverageBucket,
    CoverageQuery,
    CoverageResult,
    CursorPage,
    CursorPageRequest,
    DependencyUnavailable,
    DiscoveredResource,
    EvidenceRef,
    IntegrityCheckResult,
    LakeCommitResult,
    MaterializationBeginRequest,
    MaterializationRecord,
    MigrationSummary,
    MutationContext,
    ParseSummary,
    QualityAnomaly,
    QualityAnomalyFilters,
    QualityResult,
    RawArtifactManifest,
    ReadContext,
    ReplacementEvent,
    ReviewAssertionRequest,
    ReviewDecision,
    RevisionId,
    RunContext,
    ScanObservation,
    ScanRunId,
    SearchIndexManifest,
    SearchIndexRecord,
    SourceAsset,
    SourceDescriptor,
    SourceRevisionSummary,
    SourceSystemId,
    TableContractId,
    canonical_json_dumps,
)

type CatalogContext = ReadContext | MutationContext | RunContext
type ArtifactValidator = Callable[[RawArtifactManifest], bool]


def _cursor_encode(kind: str, values: list[str]) -> str:
    payload = canonical_json_dumps({"kind": kind, "values": values}).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def _cursor_decode(cursor: str | None, kind: str) -> list[str] | None:
    if cursor is None:
        return None
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        payload = parse_json(base64.urlsafe_b64decode(padded).decode("utf-8"))
    except Exception as exc:
        raise ContractViolation("The cursor is invalid.", code="CURSOR_INVALID") from exc
    if payload.get("kind") != kind or not isinstance(payload.get("values"), list):
        raise ContractViolation(
            "The cursor does not match this query.", code="CURSOR_SCOPE_MISMATCH"
        )
    return [str(value) for value in payload["values"]]


@dataclass
class _SessionGuard:
    connection: sqlite3.Connection
    writable: bool
    context: CatalogContext
    clock: Any
    id_factory: Any
    artifact_validator: ArtifactValidator | None
    active: bool = True

    def check(self) -> None:
        if not self.active:
            raise ContractViolation("The catalog session is closed.", code="SESSION_CLOSED")

    def require_write(self) -> None:
        self.check()
        if not self.writable:
            raise ContractViolation(
                "A read session cannot mutate catalog state.",
                code="READ_SESSION_MUTATION",
            )

    def now(self) -> datetime:
        value = self.clock.now_utc()
        utc_text(value)
        return value

    def new_id(self, prefix: str) -> str:
        return f"{prefix}_{self.id_factory.new_uuid()}"


class CatalogRepositories:
    """Session-bound implementation of every P04 repository protocol."""

    def __init__(self, guard: _SessionGuard) -> None:
        self._guard = guard

    @property
    def _db(self) -> sqlite3.Connection:
        self._guard.check()
        return self._guard.connection

    def _write(self) -> sqlite3.Connection:
        self._guard.require_write()
        return self._guard.connection

    # Source systems
    def get_source_system(self, source_system_id: SourceSystemId | str) -> SourceDescriptor:
        """Resolve a source descriptor by exact ID."""
        value = str(source_system_id)
        row = self._db.execute(
            "SELECT payload_json FROM registry_source_system WHERE source_system_id = ?",
            (value,),
        ).fetchone()
        return load_model(SourceDescriptor, require_row(row, "Source system")["payload_json"])

    def list(self, page: CursorPageRequest) -> CursorPage[SourceDescriptor]:
        cursor = _cursor_decode(page.cursor, "source_systems")
        parameters: list[Any] = []
        where = ""
        if cursor:
            where = "WHERE code > ?"
            parameters.append(cursor[0])
        rows = self._db.execute(
            f"SELECT code, payload_json FROM registry_source_system {where} "  # noqa: S608
            "ORDER BY code LIMIT ?",
            (*parameters, page.limit + 1),
        ).fetchall()
        next_cursor = None
        if len(rows) > page.limit:
            next_cursor = _cursor_encode("source_systems", [rows[page.limit - 1]["code"]])
            rows = rows[: page.limit]
        return CursorPage(
            items=[load_model(SourceDescriptor, row["payload_json"]) for row in rows],
            next_cursor=next_cursor,
        )

    def upsert_descriptor(self, descriptor: SourceDescriptor) -> SourceDescriptor:
        db = self._write()
        existing = db.execute(
            "SELECT source_system_id, code, version FROM registry_source_system "
            "WHERE source_system_id = ? OR code = ?",
            (str(descriptor.source_system_id), descriptor.code),
        ).fetchone()
        if existing is None:
            db.execute(
                "INSERT INTO registry_source_system "
                "(source_system_id, code, enabled, version, payload_json) VALUES (?, ?, 1, 0, ?)",
                (str(descriptor.source_system_id), descriptor.code, dump_model(descriptor)),
            )
        else:
            if existing["source_system_id"] != str(descriptor.source_system_id):
                raise Conflict("The source-system code already belongs to another ID.")
            db.execute(
                "UPDATE registry_source_system SET payload_json = ?, version = version + 1 "
                "WHERE source_system_id = ?",
                (dump_model(descriptor), str(descriptor.source_system_id)),
            )
        return descriptor

    def set_enabled(
        self,
        source_system_id: SourceSystemId,
        enabled: bool,
        expected_version: int,
    ) -> SourceDescriptor:
        db = self._write()
        row = require_row(
            db.execute(
                "SELECT version, payload_json FROM registry_source_system "
                "WHERE source_system_id = ?",
                (str(source_system_id),),
            ).fetchone(),
            "Source system",
        )
        ensure_version(row["version"], expected_version, "Source system")
        db.execute(
            "UPDATE registry_source_system SET enabled = ?, version = version + 1 "
            "WHERE source_system_id = ?",
            (int(enabled), str(source_system_id)),
        )
        return load_model(SourceDescriptor, row["payload_json"])

    # Assets
    @staticmethod
    def _external_identity(resource: DiscoveredResource) -> str:
        return resource.external_id or str(resource.canonical_url)

    @staticmethod
    def _asset_id(resource: DiscoveredResource) -> str:
        identity = (
            f"{resource.source_system_id}\0{CatalogRepositories._external_identity(resource)}"
        )
        return f"ast_{hashlib.sha256(identity.encode()).hexdigest()[:32]}"

    def get_asset(self, asset_id: AssetId | str) -> SourceAsset:
        row = require_row(
            self._db.execute(
                "SELECT payload_json FROM registry_source_asset WHERE asset_id = ?",
                (str(asset_id),),
            ).fetchone(),
            "Asset",
        )
        return load_model(SourceAsset, row["payload_json"])

    def get_by_external_identity(
        self,
        source_system_id: SourceSystemId,
        external_identity: str,
    ) -> SourceAsset | None:
        row = self._db.execute(
            "SELECT payload_json FROM registry_source_asset "
            "WHERE source_system_id = ? AND external_identity = ?",
            (str(source_system_id), external_identity),
        ).fetchone()
        return None if row is None else load_model(SourceAsset, row["payload_json"])

    def upsert_discovered(
        self,
        resource: DiscoveredResource,
        scan_run_id: ScanRunId,
    ) -> SourceAsset:
        db = self._write()
        scan = require_row(
            db.execute(
                "SELECT source_system_id FROM registry_catalog_scan WHERE scan_run_id = ?",
                (str(scan_run_id),),
            ).fetchone(),
            "Catalog scan",
        )
        if scan["source_system_id"] != str(resource.source_system_id):
            raise ContractViolation(
                "The resource source does not match the scan source.",
                code="SCAN_SOURCE_MISMATCH",
            )
        identity = self._external_identity(resource)
        existing = db.execute(
            "SELECT payload_json, version FROM registry_source_asset "
            "WHERE source_system_id = ? AND external_identity = ?",
            (str(resource.source_system_id), identity),
        ).fetchone()
        prior = load_model(SourceAsset, existing["payload_json"]) if existing else None
        asset = SourceAsset(
            asset_id=prior.asset_id if prior else self._asset_id(resource),
            source_system_id=resource.source_system_id,
            external_id=resource.external_id,
            canonical_url=resource.canonical_url,
            resource_kind=resource.resource_kind,
            title=resource.title,
            access_class=resource.access_hint or (prior.access_class if prior else "public"),
            materialization_tier=prior.materialization_tier if prior else 0,
            source_metadata=resource.source_metadata,
            current_revision_id=prior.current_revision_id if prior else None,
        )
        if existing:
            db.execute(
                "UPDATE registry_source_asset SET external_id = ?, canonical_url = ?, title = ?, "
                "resource_kind = ?, access_class = ?, status = 'active', last_scan_run_id = ?, "
                "version = version + 1, payload_json = ? "
                "WHERE source_system_id = ? AND external_identity = ?",
                (
                    resource.external_id,
                    str(resource.canonical_url),
                    resource.title,
                    resource.resource_kind,
                    asset.access_class,
                    str(scan_run_id),
                    dump_model(asset),
                    str(resource.source_system_id),
                    identity,
                ),
            )
        else:
            db.execute(
                "INSERT INTO registry_source_asset "
                "(asset_id, source_system_id, external_identity, external_id, canonical_url, "
                "title, "
                "resource_kind, access_class, status, last_scan_run_id, version, payload_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, 0, ?)",
                (
                    str(asset.asset_id),
                    str(asset.source_system_id),
                    identity,
                    asset.external_id,
                    str(asset.canonical_url),
                    asset.title,
                    asset.resource_kind,
                    asset.access_class,
                    str(scan_run_id),
                    dump_model(asset),
                ),
            )
        return asset

    def set_materialization_tier(
        self,
        asset_id: AssetId,
        tier: int,
        reason: str,
        expected_version: int,
    ) -> SourceAsset:
        if tier < 0:
            raise ContractViolation("Materialization tier cannot be negative.")
        if not reason.strip():
            raise ContractViolation("A materialization-tier reason is required.")
        db = self._write()
        row = require_row(
            db.execute(
                "SELECT version, payload_json FROM registry_source_asset WHERE asset_id = ?",
                (str(asset_id),),
            ).fetchone(),
            "Asset",
        )
        ensure_version(row["version"], expected_version, "Asset")
        asset = load_model(SourceAsset, row["payload_json"]).model_copy(
            update={"materialization_tier": tier}
        )
        db.execute(
            "UPDATE registry_source_asset SET version = version + 1, payload_json = ? "
            "WHERE asset_id = ?",
            (dump_model(asset), str(asset_id)),
        )
        self._append_event(
            "materialization_tier_changed", "asset", str(asset_id), {"reason": reason, "tier": tier}
        )
        return asset

    def mark_missing(self, asset_id: AssetId, scan_run_id: ScanRunId) -> SourceAsset:
        db = self._write()
        asset = self.get_asset(asset_id)
        require_row(
            db.execute(
                "SELECT 1 FROM registry_catalog_scan WHERE scan_run_id = ?",
                (str(scan_run_id),),
            ).fetchone(),
            "Catalog scan",
        )
        db.execute(
            "UPDATE registry_source_asset SET status = 'missing', last_scan_run_id = ?, "
            "version = version + 1 WHERE asset_id = ?",
            (str(scan_run_id), str(asset_id)),
        )
        self._append_event(
            "asset_missing", "asset", str(asset_id), {"scan_run_id": str(scan_run_id)}
        )
        return asset

    def reconcile_canonical_assets(
        self,
        legacy_source_system_id: SourceSystemId,
        canonical_source_system_id: SourceSystemId,
        reason_code: str,
        legacy_dataset_kinds: Sequence[str],
    ) -> dict[str, int]:
        """Retain legacy evidence while reconciling aliases and withdrawn datasets."""

        if legacy_source_system_id == canonical_source_system_id:
            raise ContractViolation(
                "Legacy and canonical source systems must differ.",
                code="CANONICAL_RECONCILIATION_SOURCE_COLLISION",
            )
        if not reason_code.strip() or len(reason_code) > 100:
            raise ContractViolation(
                "Canonical reconciliation requires a bounded reason code.",
                code="CANONICAL_RECONCILIATION_REASON_INVALID",
            )
        if not legacy_dataset_kinds or any(not item.strip() for item in legacy_dataset_kinds):
            raise ContractViolation(
                "Canonical reconciliation requires explicit legacy dataset kinds.",
                code="CANONICAL_RECONCILIATION_KINDS_INVALID",
            )
        db = self._write()
        self.get_source_system(legacy_source_system_id)
        self.get_source_system(canonical_source_system_id)
        rows = db.execute(
            "SELECT legacy.asset_id AS legacy_asset_id, "
            "canonical.asset_id AS canonical_asset_id "
            "FROM registry_source_asset AS legacy "
            "JOIN registry_source_asset AS canonical "
            "ON canonical.canonical_url = legacy.canonical_url "
            "WHERE legacy.source_system_id = ? AND legacy.status = 'active' "
            "AND canonical.source_system_id = ? AND canonical.status = 'active' "
            "ORDER BY legacy.asset_id, canonical.asset_id",
            (str(legacy_source_system_id), str(canonical_source_system_id)),
        ).fetchall()
        replacements: dict[str, str] = {}
        for row in rows:
            legacy_asset_id = str(row["legacy_asset_id"])
            canonical_asset_id = str(row["canonical_asset_id"])
            prior = replacements.setdefault(legacy_asset_id, canonical_asset_id)
            if prior != canonical_asset_id:
                raise ContractViolation(
                    "A legacy asset matched multiple canonical assets.",
                    code="CANONICAL_RECONCILIATION_AMBIGUOUS",
                )
        for legacy_asset_id, canonical_asset_id in replacements.items():
            db.execute(
                "UPDATE registry_source_asset SET status = 'superseded', version = version + 1 "
                "WHERE asset_id = ? AND status = 'active'",
                (legacy_asset_id,),
            )
            self._append_event(
                "asset_superseded",
                "asset",
                legacy_asset_id,
                {
                    "canonical_asset_id": canonical_asset_id,
                    "canonical_source_system_id": str(canonical_source_system_id),
                    "reason_code": reason_code,
                },
            )
        unmatched_rows = db.execute(
            "SELECT legacy.asset_id, legacy.resource_kind "
            "FROM registry_source_asset AS legacy "
            "WHERE legacy.source_system_id = ? AND legacy.status = 'active' "
            "AND NOT EXISTS ("
            "SELECT 1 FROM registry_source_asset AS canonical "
            "WHERE canonical.source_system_id = ? AND canonical.status = 'active' "
            "AND canonical.canonical_url = legacy.canonical_url"
            ") ORDER BY legacy.asset_id",
            (
                str(legacy_source_system_id),
                str(canonical_source_system_id),
            ),
        ).fetchall()
        dataset_kinds = set(legacy_dataset_kinds)
        missing_rows = [row for row in unmatched_rows if row["resource_kind"] in dataset_kinds]
        for row in missing_rows:
            legacy_asset_id = str(row["asset_id"])
            db.execute(
                "UPDATE registry_source_asset SET status = 'missing', version = version + 1 "
                "WHERE asset_id = ? AND status = 'active'",
                (legacy_asset_id,),
            )
            self._append_event(
                "asset_missing_from_canonical_catalog",
                "asset",
                legacy_asset_id,
                {
                    "canonical_source_system_id": str(canonical_source_system_id),
                    "reason_code": "ABSENT_FROM_CURRENT_CANONICAL_CATALOG",
                },
            )
        return {"superseded": len(replacements), "missing": len(missing_rows)}

    def search(self, request: CatalogSearchRequest) -> CatalogSearchResult:
        clauses = ["1 = 1"]
        parameters: list[Any] = []
        if request.query:
            clauses.append("(lower(COALESCE(title, '')) LIKE ? OR lower(canonical_url) LIKE ?)")
            needle = f"%{request.query.lower()}%"
            parameters.extend([needle, needle])
        for column, values in (
            ("resource_kind", request.resource_kinds),
            ("source_system_id", request.source_system_ids),
            ("access_class", request.access_classes),
            ("status", request.statuses),
        ):
            if values:
                clauses.append(f"{column} IN ({','.join('?' for _ in values)})")
                parameters.extend(str(value) for value in values)
        if not request.statuses:
            clauses.append("status = 'active'")
        scope_hash = hashlib.sha256(
            canonical_json_dumps(request.model_dump(mode="json", exclude={"cursor"})).encode()
        ).hexdigest()[:16]
        cursor = _cursor_decode(request.cursor, f"assets:{scope_hash}")
        if cursor:
            clauses.append("asset_id > ?")
            parameters.append(cursor[0])
        where = " AND ".join(clauses)
        total = self._db.execute(
            f"SELECT count(*) FROM registry_source_asset WHERE {where}",  # noqa: S608
            parameters,
        ).fetchone()[0]
        rows = self._db.execute(
            f"SELECT asset_id, status, payload_json FROM registry_source_asset WHERE {where} "  # noqa: S608
            "ORDER BY asset_id LIMIT ?",
            (*parameters, request.limit + 1),
        ).fetchall()
        next_cursor = None
        if len(rows) > request.limit:
            next_cursor = _cursor_encode(
                f"assets:{scope_hash}", [rows[request.limit - 1]["asset_id"]]
            )
            rows = rows[: request.limit]
        items = []
        for row in rows:
            asset = load_model(SourceAsset, row["payload_json"])
            items.append(
                CatalogSearchItem(
                    asset_id=asset.asset_id,
                    title=asset.title or str(asset.canonical_url),
                    resource_kind=asset.resource_kind,
                    source_system_id=asset.source_system_id,
                    publisher_name=None,
                    status=row["status"],
                    access_class=asset.access_class,
                    current_revision_id=asset.current_revision_id,
                    evidence=[],
                )
            )
        return CatalogSearchResult(items=items, next_cursor=next_cursor, total_estimate=total)

    def list_revisions(
        self,
        asset_id: AssetId,
        page: CursorPageRequest,
    ) -> CursorPage[SourceRevisionSummary]:
        self.get_asset(asset_id)
        cursor = _cursor_decode(page.cursor, f"revisions:{asset_id}")
        parameters: list[Any] = [str(asset_id)]
        clause = ""
        if cursor:
            clause = "AND (retrieved_at < ? OR (retrieved_at = ? AND revision_id < ?))"
            parameters.extend([cursor[0], cursor[0], cursor[1]])
        rows = self._db.execute(
            "SELECT revision_id, retrieved_at, payload_json FROM registry_source_revision "  # noqa: S608
            f"WHERE asset_id = ? {clause} "
            "ORDER BY retrieved_at DESC, revision_id DESC LIMIT ?",
            (*parameters, page.limit + 1),
        ).fetchall()
        next_cursor = None
        if len(rows) > page.limit:
            anchor = rows[page.limit - 1]
            next_cursor = _cursor_encode(
                f"revisions:{asset_id}", [anchor["retrieved_at"], anchor["revision_id"]]
            )
            rows = rows[: page.limit]
        return CursorPage(
            items=[load_model(SourceRevisionSummary, row["payload_json"]) for row in rows],
            next_cursor=next_cursor,
        )

    # Scans
    def begin_scan(
        self,
        source_system_id: SourceSystemId,
        scanner_version: str,
        started_at: datetime,
    ) -> CatalogScan:
        db = self._write()
        require_row(
            db.execute(
                "SELECT 1 FROM registry_source_system WHERE source_system_id = ? AND enabled = 1",
                (str(source_system_id),),
            ).fetchone(),
            "Enabled source system",
        )
        scan = CatalogScan(
            scan_run_id=self._guard.new_id("scan"),
            source_system_id=source_system_id,
            scanner_version=scanner_version,
            status="running",
            started_at=started_at,
        )
        db.execute(
            "INSERT INTO registry_catalog_scan "
            "(scan_run_id, source_system_id, status, started_at, payload_json) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                str(scan.scan_run_id),
                str(scan.source_system_id),
                scan.status,
                utc_text(scan.started_at),
                dump_model(scan),
            ),
        )
        return scan

    def get_scan(self, scan_run_id: ScanRunId) -> CatalogScan:
        row = require_row(
            self._db.execute(
                "SELECT payload_json FROM registry_catalog_scan WHERE scan_run_id = ?",
                (str(scan_run_id),),
            ).fetchone(),
            "Catalog scan",
        )
        return load_model(CatalogScan, row["payload_json"])

    def latest_scan(self, source_system_id: SourceSystemId) -> CatalogScan | None:
        row = self._db.execute(
            "SELECT payload_json FROM registry_catalog_scan WHERE source_system_id = ? "
            "ORDER BY started_at DESC, scan_run_id DESC LIMIT 1",
            (str(source_system_id),),
        ).fetchone()
        return None if row is None else load_model(CatalogScan, row["payload_json"])

    def record_observation(
        self,
        scan_run_id: ScanRunId,
        resource: DiscoveredResource,
    ) -> ScanObservation:
        db = self._write()
        scan = self.get_scan(scan_run_id)
        if scan.status != "running":
            raise Conflict("The catalog scan is no longer running.", code="SCAN_NOT_RUNNING")
        if scan.source_system_id != resource.source_system_id:
            raise ContractViolation(
                "The resource source does not match the scan source.", code="SCAN_SOURCE_MISMATCH"
            )
        observation = ScanObservation(
            observation_id=self._guard.new_id("obs"),
            scan_run_id=scan_run_id,
            source_system_id=resource.source_system_id,
            external_id=resource.external_id,
            canonical_url=resource.canonical_url,
            resource_kind=resource.resource_kind,
            status="classified",
            fingerprint=resource.fingerprint,
            safe_code=None,
            observed_at=self._guard.now(),
        )
        db.execute(
            "INSERT INTO registry_scan_observation VALUES (?, ?, ?, ?, ?)",
            (
                observation.observation_id,
                str(scan_run_id),
                str(resource.source_system_id),
                observation.status,
                dump_model(observation),
            ),
        )
        return observation

    def record_terminal_exception(
        self,
        scan_run_id: ScanRunId,
        code: str,
        safe_message: str,
        resource_identity: str,
    ) -> ScanObservation:
        del safe_message
        db = self._write()
        scan = self.get_scan(scan_run_id)
        if scan.status != "running":
            raise Conflict("The catalog scan is no longer running.", code="SCAN_NOT_RUNNING")
        observation = ScanObservation(
            observation_id=self._guard.new_id("obs"),
            scan_run_id=scan.scan_run_id,
            source_system_id=scan.source_system_id,
            external_id=resource_identity,
            canonical_url=None,
            resource_kind=None,
            status="terminal_exception",
            fingerprint=None,
            safe_code=code,
            observed_at=self._guard.now(),
        )
        db.execute(
            "INSERT INTO registry_scan_observation VALUES (?, ?, ?, ?, ?)",
            (
                observation.observation_id,
                str(scan_run_id),
                str(scan.source_system_id),
                observation.status,
                dump_model(observation),
            ),
        )
        return observation

    def finish_scan(
        self,
        scan_run_id: ScanRunId,
        counts: CoverageBucket,
        completed_at: datetime,
    ) -> CatalogScan:
        db = self._write()
        scan = self.get_scan(scan_run_id)
        if scan.status != "running":
            raise Conflict("The catalog scan is no longer running.", code="SCAN_NOT_RUNNING")
        if counts.discovered != counts.classified + counts.inaccessible + counts.unresolved:
            raise ContractViolation(
                "Coverage totals do not reconcile.",
                code="COVERAGE_COUNT_MISMATCH",
            )
        terminal = db.execute(
            "SELECT count(*) FROM registry_scan_observation "
            "WHERE scan_run_id = ? AND status = 'terminal_exception'",
            (str(scan_run_id),),
        ).fetchone()[0]
        completed = scan.model_copy(
            update={
                "status": "completed",
                "completed_at": completed_at,
                "discovered_count": counts.discovered,
                "classified_count": counts.classified,
                "inaccessible_count": counts.inaccessible,
                "unresolved_count": counts.unresolved,
                "terminal_exception_count": terminal,
            }
        )
        db.execute(
            "UPDATE registry_catalog_scan SET status = 'completed', completed_at = ?, "
            "payload_json = ? WHERE scan_run_id = ?",
            (utc_text(completed_at), dump_model(completed), str(scan_run_id)),
        )
        return completed

    # Revisions
    def get_revision(self, revision_id: RevisionId | str) -> SourceRevisionSummary:
        row = require_row(
            self._db.execute(
                "SELECT payload_json FROM registry_source_revision WHERE revision_id = ?",
                (str(revision_id),),
            ).fetchone(),
            "Source revision",
        )
        return load_model(SourceRevisionSummary, row["payload_json"])

    def get_current(self, asset_id: AssetId) -> SourceRevisionSummary | None:
        asset = self.get_asset(asset_id)
        return (
            None
            if asset.current_revision_id is None
            else self.get_revision(asset.current_revision_id)
        )

    def register_raw_revision(self, manifest: RawArtifactManifest) -> SourceRevisionSummary:
        db = self._write()
        if self._guard.artifact_validator is None:
            raise DependencyUnavailable(
                "Raw artifact validation is not configured.",
                code="RAW_ARTIFACT_VALIDATOR_UNAVAILABLE",
            )
        if not self._guard.artifact_validator(manifest):
            from cpdi_contracts import IntegrityFailure

            raise IntegrityFailure(
                "The raw artifact or manifest failed hash validation.",
                code="RAW_ARTIFACT_INTEGRITY_FAILED",
            )
        asset = self.get_asset(manifest.asset_id)
        if asset.source_system_id != manifest.source_system_id:
            raise ContractViolation(
                "The revision source does not match its asset.", code="REVISION_SOURCE_MISMATCH"
            )
        revision = SourceRevisionSummary(
            revision_id=manifest.revision_id,
            asset_id=manifest.asset_id,
            body_hash=manifest.body.sha256,
            retrieved_at=manifest.retrieved_at,
            source_updated_at=manifest.source_updated_at,
            status="raw",
        )
        existing = db.execute(
            "SELECT manifest_json, payload_json FROM registry_source_revision "
            "WHERE revision_id = ?",
            (str(manifest.revision_id),),
        ).fetchone()
        if existing:
            if existing["manifest_json"] != dump_model(manifest):
                raise Conflict("Revision ID already exists with different content.")
            return load_model(SourceRevisionSummary, existing["payload_json"])
        db.execute(
            "INSERT INTO registry_source_revision "
            "(revision_id, asset_id, status, retrieved_at, version, manifest_json, payload_json) "
            "VALUES (?, ?, 'raw', ?, 0, ?, ?)",
            (
                str(revision.revision_id),
                str(revision.asset_id),
                utc_text(revision.retrieved_at),
                dump_model(manifest),
                dump_model(revision),
            ),
        )
        updated_asset = asset.model_copy(update={"current_revision_id": revision.revision_id})
        db.execute(
            "UPDATE registry_source_asset SET version = version + 1, payload_json = ? "
            "WHERE asset_id = ?",
            (dump_model(updated_asset), str(asset.asset_id)),
        )
        return revision

    def mark_parse_status(
        self,
        revision_id: RevisionId,
        status: str,
        summary: ParseSummary | None,
        safe_error_code: str | None,
    ) -> SourceRevisionSummary:
        db = self._write()
        prior = self.get_revision(revision_id)
        if status in {"parsed", "completed"} and summary is None:
            raise ContractViolation(
                "A successful parse requires a summary.", code="PARSE_SUMMARY_REQUIRED"
            )
        if summary is not None and summary.source_revision_id != revision_id:
            raise ContractViolation(
                "The parse summary revision does not match.", code="PARSE_REVISION_MISMATCH"
            )
        updated = prior.model_copy(
            update={
                "status": status,
                "schema_hash": summary.schema_hash if summary else prior.schema_hash,
                "parsed_row_count": summary.rows_emitted if summary else prior.parsed_row_count,
                "source_row_count": summary.rows_seen if summary else prior.source_row_count,
            }
        )
        db.execute(
            "UPDATE registry_source_revision SET status = ?, version = version + 1, "
            "payload_json = ? "
            "WHERE revision_id = ?",
            (status, dump_model(updated), str(revision_id)),
        )
        if safe_error_code:
            self._append_event(
                "revision_parse_failed",
                "revision",
                str(revision_id),
                {"safe_error_code": safe_error_code},
            )
        return updated

    def record_source_replacement(
        self,
        asset_id: AssetId,
        prior_revision_id: RevisionId,
        new_revision_id: RevisionId,
        evidence: Sequence[EvidenceRef],
    ) -> ReplacementEvent:
        db = self._write()
        prior = self.get_revision(prior_revision_id)
        new = self.get_revision(new_revision_id)
        if (
            prior.asset_id != asset_id
            or new.asset_id != asset_id
            or prior_revision_id == new_revision_id
        ):
            raise ContractViolation(
                "Replacement revisions must be distinct revisions of one asset.",
                code="REPLACEMENT_REVISION_MISMATCH",
            )
        event = ReplacementEvent(
            replacement_event_id=self._guard.new_id("replacement"),
            asset_id=asset_id,
            prior_revision_id=prior_revision_id,
            new_revision_id=new_revision_id,
            reason_code="SOURCE_REPLACEMENT",
            evidence=list(evidence),
            detected_at=self._guard.now(),
        )
        db.execute(
            "INSERT INTO registry_replacement_event VALUES (?, ?, ?, ?)",
            (
                event.replacement_event_id,
                str(asset_id),
                utc_text(event.detected_at),
                dump_model(event),
            ),
        )
        return event

    # Checkpoints
    def get_checkpoint(
        self,
        source_system_id: SourceSystemId,
        asset_id: AssetId,
        checkpoint_kind: str,
    ) -> CheckpointRecord | None:
        row = self._db.execute(
            "SELECT payload_json FROM registry_checkpoint "
            "WHERE source_system_id = ? AND asset_id = ? AND checkpoint_kind = ?",
            (str(source_system_id), str(asset_id), checkpoint_kind),
        ).fetchone()
        return None if row is None else load_model(CheckpointRecord, row["payload_json"])

    def compare_and_set(
        self,
        source_system_id: SourceSystemId,
        asset_id: AssetId,
        checkpoint_kind: str,
        expected_version: int | None,
        candidate: CheckpointCandidate,
        committed_revision_id: RevisionId,
    ) -> CheckpointRecord:
        db = self._write()
        if candidate.kind != checkpoint_kind:
            raise ContractViolation(
                "Checkpoint kind does not match its candidate.", code="CHECKPOINT_KIND_MISMATCH"
            )
        revision = self.get_revision(committed_revision_id)
        asset = self.get_asset(asset_id)
        if revision.asset_id != asset_id or asset.source_system_id != source_system_id:
            raise ContractViolation(
                "Checkpoint lineage does not match the committed revision.",
                code="CHECKPOINT_LINEAGE_MISMATCH",
            )
        current = self.get_checkpoint(source_system_id, asset_id, checkpoint_kind)
        if current is None:
            if expected_version is not None:
                raise Conflict(
                    "The checkpoint does not exist at the expected version.",
                    code="VERSION_CONFLICT",
                )
            version = 0
        else:
            if expected_version is None:
                raise Conflict(
                    "An existing checkpoint requires expected_version.", code="VERSION_REQUIRED"
                )
            ensure_version(current.version, expected_version, "Checkpoint")
            version = current.version + 1
        record = CheckpointRecord(
            source_system_id=source_system_id,
            asset_id=asset_id,
            checkpoint_kind=checkpoint_kind,
            value=candidate.value,
            overlap_value=candidate.overlap_value,
            version=version,
            committed_revision_id=committed_revision_id,
            updated_at=self._guard.now(),
        )
        db.execute(
            "INSERT INTO registry_checkpoint "
            "(source_system_id, asset_id, checkpoint_kind, version, payload_json) "
            "VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(source_system_id, asset_id, checkpoint_kind) DO UPDATE SET "
            "version = excluded.version, payload_json = excluded.payload_json",
            (str(source_system_id), str(asset_id), checkpoint_kind, version, dump_model(record)),
        )
        return record

    # Assertions and reviews
    def append(
        self,
        candidate: AssetAssertionCandidate,
        source_revision_id: RevisionId,
    ) -> AssetAssertion:
        db = self._write()
        revision = self.get_revision(source_revision_id)
        assertion = AssetAssertion(
            assertion_id=self._guard.new_id("assertion"),
            asset_id=revision.asset_id,
            source_revision_id=source_revision_id,
            field_path=candidate.field_path,
            value=candidate.value,
            assertion_type=candidate.assertion_type,
            confidence=candidate.confidence,
            status="active",
            evidence=candidate.evidence,
            created_at=self._guard.now(),
        )
        db.execute(
            "INSERT INTO registry_asset_assertion VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                assertion.assertion_id,
                str(assertion.asset_id),
                str(source_revision_id),
                assertion.field_path,
                assertion.status,
                utc_text(assertion.created_at),
                dump_model(assertion),
            ),
        )
        return assertion

    def list_for_asset(
        self,
        asset_id: AssetId,
        as_of: datetime | None = None,
    ) -> list[AssetAssertion]:
        parameters: list[Any] = [str(asset_id)]
        clause = ""
        if as_of is not None:
            clause = "AND created_at <= ?"
            parameters.append(utc_text(as_of))
        rows = self._db.execute(
            "SELECT payload_json FROM registry_asset_assertion "  # noqa: S608
            f"WHERE asset_id = ? {clause} ORDER BY created_at, assertion_id",
            parameters,
        ).fetchall()
        return [load_model(AssetAssertion, row["payload_json"]) for row in rows]

    def record_review(
        self,
        assertion_id: str,
        decision: ReviewAssertionRequest,
        evidence: Sequence[EvidenceRef],
    ) -> ReviewDecision:
        db = self._write()
        row = require_row(
            db.execute(
                "SELECT payload_json FROM registry_asset_assertion WHERE assertion_id = ?",
                (assertion_id,),
            ).fetchone(),
            "Assertion",
        )
        prior = load_model(AssetAssertion, row["payload_json"])
        reviewer = getattr(self._guard.context, "principal_id", None) or getattr(
            self._guard.context, "requested_by", None
        )
        if not reviewer:
            raise ContractViolation(
                "A review requires an authenticated reviewer.", code="REVIEWER_REQUIRED"
            )
        review = ReviewDecision(
            review_decision_id=self._guard.new_id("review"),
            target_type="assertion",
            target_id=assertion_id,
            decision=decision.decision,
            reason=decision.reason,
            reviewer_id=reviewer,
            evidence=[*decision.evidence, *evidence],
            created_at=self._guard.now(),
        )
        status = "rejected" if decision.decision == "reject" else prior.status
        updated = prior.model_copy(update={"status": status})
        db.execute(
            "UPDATE registry_asset_assertion SET status = ?, payload_json = ? "
            "WHERE assertion_id = ?",
            (status, dump_model(updated), assertion_id),
        )
        db.execute(
            "INSERT INTO registry_review_decision VALUES (?, 'assertion', ?, ?, ?)",
            (
                review.review_decision_id,
                assertion_id,
                utc_text(review.created_at),
                dump_model(review),
            ),
        )
        return review

    # Quality
    def record_result(self, result: QualityResult) -> QualityResult:
        db = self._write()
        existing = db.execute(
            "SELECT payload_json FROM quality_result WHERE quality_result_id = ?",
            (str(result.quality_result_id),),
        ).fetchone()
        if existing:
            prior = load_model(QualityResult, existing["payload_json"])
            if prior != result:
                raise Conflict("Quality result ID already contains different content.")
            return prior
        db.execute(
            "INSERT INTO quality_result VALUES (?, ?, ?, ?)",
            (str(result.quality_result_id), result.target_id, result.status, dump_model(result)),
        )
        if result.status in {"fail", "error"}:
            now = self._guard.now()
            severity = (
                result.severity
                if result.severity in {"info", "low", "medium", "high", "critical"}
                else "medium"
            )
            anomaly = QualityAnomaly(
                anomaly_id=f"anomaly_{result.quality_result_id}",
                target_type="quality_target",
                target_id=result.target_id,
                anomaly_type=result.rule_id,
                severity=severity,
                status="open",
                summary=f"Quality rule {result.rule_id} returned {result.status}.",
                rule_id=result.rule_id,
                rule_version=result.rule_version,
                evidence=result.sample_evidence,
                first_seen_at=now,
                last_seen_at=now,
            )
            db.execute(
                "INSERT OR IGNORE INTO quality_anomaly VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    anomaly.anomaly_id,
                    anomaly.target_type,
                    anomaly.target_id,
                    anomaly.anomaly_type,
                    anomaly.severity,
                    anomaly.status,
                    utc_text(now),
                    dump_model(anomaly),
                ),
            )
        return result

    def list_for_target(
        self,
        target_id: str,
        page: CursorPageRequest,
    ) -> CursorPage[QualityResult]:
        cursor = _cursor_decode(page.cursor, f"quality:{target_id}")
        parameters: list[Any] = [target_id]
        clause = ""
        if cursor:
            clause = "AND rowid < ?"
            parameters.append(int(cursor[0]))
        rows = self._db.execute(
            "SELECT rowid, payload_json FROM quality_result "  # noqa: S608
            f"WHERE target_id = ? {clause} ORDER BY rowid DESC LIMIT ?",
            (*parameters, page.limit + 1),
        ).fetchall()
        next_cursor = None
        if len(rows) > page.limit:
            next_cursor = _cursor_encode(
                f"quality:{target_id}", [str(rows[page.limit - 1]["rowid"])]
            )
            rows = rows[: page.limit]
        return CursorPage(
            items=[load_model(QualityResult, row["payload_json"]) for row in rows],
            next_cursor=next_cursor,
        )

    def open_anomalies(
        self,
        filters: QualityAnomalyFilters,
        page: CursorPageRequest,
    ) -> CursorPage[QualityAnomaly]:
        clauses = ["status IN ('open', 'under_review')"]
        parameters: list[Any] = []
        for column, values in (
            ("status", filters.statuses),
            ("severity", filters.severities),
            ("anomaly_type", filters.anomaly_types),
            ("target_type", filters.target_types),
        ):
            if values:
                clauses.append(f"{column} IN ({','.join('?' for _ in values)})")
                parameters.extend(values)
        if filters.target_id:
            clauses.append("target_id = ?")
            parameters.append(filters.target_id)
        scope = hashlib.sha256(canonical_json_dumps(filters).encode()).hexdigest()[:16]
        cursor = _cursor_decode(page.cursor, f"anomalies:{scope}")
        if cursor:
            clauses.append("anomaly_id > ?")
            parameters.append(cursor[0])
        rows = self._db.execute(
            f"SELECT anomaly_id, payload_json FROM quality_anomaly WHERE {' AND '.join(clauses)} "  # noqa: S608
            "ORDER BY anomaly_id LIMIT ?",
            (*parameters, page.limit + 1),
        ).fetchall()
        next_cursor = None
        if len(rows) > page.limit:
            next_cursor = _cursor_encode(f"anomalies:{scope}", [rows[page.limit - 1]["anomaly_id"]])
            rows = rows[: page.limit]
        return CursorPage(
            items=[load_model(QualityAnomaly, row["payload_json"]) for row in rows],
            next_cursor=next_cursor,
        )

    # Materializations
    @staticmethod
    def _partition_hash(partition_values: Mapping[str, Any]) -> str:
        return hashlib.sha256(canonical_json_dumps(dict(partition_values)).encode()).hexdigest()

    def begin(self, request: MaterializationBeginRequest) -> MaterializationRecord:
        db = self._write()
        idempotency_hash = hash_ref(request.idempotency_key)
        existing = db.execute(
            "SELECT payload_json FROM materialization_state WHERE idempotency_hash = ?",
            (idempotency_hash.hex_digest,),
        ).fetchone()
        if existing:
            return load_model(MaterializationRecord, existing["payload_json"])
        record = MaterializationRecord(
            materialization_id=self._guard.new_id("materialization"),
            table_contract_id=request.table_contract_id,
            table_contract_version=request.table_contract_version,
            partition_values=request.partition_values,
            status="pending",
            idempotency_key_hash=idempotency_hash,
            pipeline_run_id=request.pipeline_run_id,
            source_revision_ids=request.source_revision_ids,
            version=0,
            created_at=self._guard.now(),
        )
        db.execute(
            "INSERT INTO materialization_state VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                record.materialization_id,
                str(record.table_contract_id),
                self._partition_hash(record.partition_values),
                idempotency_hash.hex_digest,
                record.status,
                record.version,
                utc_text(record.created_at),
                dump_model(record),
            ),
        )
        return record

    def _get_materialization(self, materialization_id: str) -> MaterializationRecord:
        row = require_row(
            self._db.execute(
                "SELECT payload_json FROM materialization_state WHERE materialization_id = ?",
                (materialization_id,),
            ).fetchone(),
            "Materialization",
        )
        return load_model(MaterializationRecord, row["payload_json"])

    def complete(self, materialization_id: str, result: LakeCommitResult) -> MaterializationRecord:
        db = self._write()
        prior = self._get_materialization(materialization_id)
        if prior.status == "completed":
            if prior.lake_commit == result:
                return prior
            raise Conflict("Materialization already completed with another commit.")
        if prior.status not in {"pending", "running"}:
            raise Conflict(
                "Materialization cannot transition to completed.", code="INVALID_STATE_TRANSITION"
            )
        if set(result.source_revision_ids) != set(prior.source_revision_ids):
            raise ContractViolation(
                "Lake commit lineage does not match the materialization.",
                code="COMMIT_LINEAGE_MISMATCH",
            )
        updated = prior.model_copy(
            update={
                "status": "completed",
                "lake_commit": result,
                "version": prior.version + 1,
                "completed_at": self._guard.now(),
            }
        )
        db.execute(
            "UPDATE materialization_state SET status = 'completed', version = ?, payload_json = ? "
            "WHERE materialization_id = ?",
            (updated.version, dump_model(updated), materialization_id),
        )
        return updated

    def fail(self, materialization_id: str, safe_code: str) -> MaterializationRecord:
        db = self._write()
        prior = self._get_materialization(materialization_id)
        if prior.status == "completed":
            raise Conflict(
                "A completed materialization cannot fail.", code="INVALID_STATE_TRANSITION"
            )
        updated = prior.model_copy(
            update={
                "status": "failed",
                "safe_error_code": safe_code,
                "version": prior.version + 1,
                "completed_at": self._guard.now(),
            }
        )
        db.execute(
            "UPDATE materialization_state SET status = 'failed', version = ?, payload_json = ? "
            "WHERE materialization_id = ?",
            (updated.version, dump_model(updated), materialization_id),
        )
        return updated

    def current(
        self,
        table_contract_id: TableContractId,
        partition_values: Mapping[str, Any],
    ) -> MaterializationRecord | None:
        row = self._db.execute(
            "SELECT payload_json FROM materialization_state "
            "WHERE table_contract_id = ? AND partition_hash = ? AND status = 'completed' "
            "ORDER BY created_at DESC LIMIT 1",
            (str(table_contract_id), self._partition_hash(partition_values)),
        ).fetchone()
        return None if row is None else load_model(MaterializationRecord, row["payload_json"])

    # Search-index state
    def register_build(self, manifest: SearchIndexManifest) -> SearchIndexRecord:
        db = self._write()
        record = SearchIndexRecord(
            index_name=manifest.index_name,
            index_version=manifest.index_version,
            status="built",
            manifest=manifest,
        )
        existing = db.execute(
            "SELECT payload_json FROM search_index_state "
            "WHERE index_name = ? AND index_version = ?",
            (manifest.index_name, manifest.index_version),
        ).fetchone()
        if existing:
            prior = load_model(SearchIndexRecord, existing["payload_json"])
            if prior.manifest != manifest:
                raise Conflict("Search index version already has a different manifest.")
            return prior
        db.execute(
            "INSERT INTO search_index_state VALUES (?, ?, 'built', ?, ?)",
            (
                manifest.index_name,
                manifest.index_version,
                utc_text(manifest.built_at),
                dump_model(record),
            ),
        )
        return record

    def promote(
        self,
        index_name: str,
        index_version: str,
        expected_current: str | None,
    ) -> SearchIndexRecord:
        db = self._write()
        current = self.current_index(index_name)
        actual = current.index_version if current else None
        if actual != expected_current:
            raise Conflict("The current search index changed.", code="VERSION_CONFLICT")
        row = require_row(
            db.execute(
                "SELECT payload_json FROM search_index_state "
                "WHERE index_name = ? AND index_version = ?",
                (index_name, index_version),
            ).fetchone(),
            "Search index build",
        )
        target = load_model(SearchIndexRecord, row["payload_json"])
        if target.status not in {"built", "previous", "current"}:
            raise Conflict("Search index build is not promotable.", code="INVALID_STATE_TRANSITION")
        if current and current.index_version != index_version:
            previous = current.model_copy(update={"status": "previous"})
            db.execute(
                "UPDATE search_index_state SET status = 'previous', payload_json = ? "
                "WHERE index_name = ? AND index_version = ?",
                (dump_model(previous), index_name, current.index_version),
            )
        promoted = target.model_copy(update={"status": "current", "promoted_at": self._guard.now()})
        db.execute(
            "UPDATE search_index_state SET status = 'current', payload_json = ? "
            "WHERE index_name = ? AND index_version = ?",
            (dump_model(promoted), index_name, index_version),
        )
        return promoted

    def current_index(self, index_name: str) -> SearchIndexRecord | None:
        return self._index_with_status(index_name, "current")

    def previous(self, index_name: str) -> SearchIndexRecord | None:
        return self._index_with_status(index_name, "previous")

    def _index_with_status(self, index_name: str, status: str) -> SearchIndexRecord | None:
        row = self._db.execute(
            "SELECT payload_json FROM search_index_state WHERE index_name = ? AND status = ? "
            "ORDER BY built_at DESC LIMIT 1",
            (index_name, status),
        ).fetchone()
        return None if row is None else load_model(SearchIndexRecord, row["payload_json"])

    # Events
    def _append_event(
        self,
        event_type: str,
        object_type: str,
        object_id: str,
        payload: Mapping[str, Any],
    ) -> CatalogEvent:
        db = self._write()
        actor = getattr(self._guard.context, "principal_id", None) or getattr(
            self._guard.context, "requested_by", None
        )
        trace_id = self._guard.context.trace_id
        event = CatalogEvent(
            event_id=self._guard.new_id("event"),
            event_type=event_type,
            object_type=object_type,
            object_id=object_id,
            payload=dict(payload),
            payload_hash=hash_ref(dict(payload)),
            actor_id=actor or "system",
            trace_id=trace_id,
            created_at=self._guard.now(),
        )
        db.execute(
            "INSERT INTO catalog_event VALUES (?, ?, ?, ?, ?, ?)",
            (
                event.event_id,
                event.event_type,
                event.object_type,
                event.object_id,
                utc_text(event.created_at),
                dump_model(event),
            ),
        )
        return event

    def append_event(
        self,
        event_type: str,
        object_type: str,
        object_id: str,
        payload: Mapping[str, Any],
    ) -> CatalogEvent:
        return self._append_event(event_type, object_type, object_id, payload)

    def list_for_object(
        self,
        object_type: str,
        object_id: str,
        page: CursorPageRequest,
    ) -> CursorPage[CatalogEvent]:
        cursor = _cursor_decode(page.cursor, f"events:{object_type}:{object_id}")
        parameters: list[Any] = [object_type, object_id]
        clause = ""
        if cursor:
            clause = "AND (created_at < ? OR (created_at = ? AND event_id < ?))"
            parameters.extend([cursor[0], cursor[0], cursor[1]])
        rows = self._db.execute(
            "SELECT event_id, created_at, payload_json FROM catalog_event "  # noqa: S608
            f"WHERE object_type = ? AND object_id = ? {clause} "
            "ORDER BY created_at DESC, event_id DESC LIMIT ?",
            (*parameters, page.limit + 1),
        ).fetchall()
        next_cursor = None
        if len(rows) > page.limit:
            anchor = rows[page.limit - 1]
            next_cursor = _cursor_encode(
                f"events:{object_type}:{object_id}", [anchor["created_at"], anchor["event_id"]]
            )
            rows = rows[: page.limit]
        return CursorPage(
            items=[load_model(CatalogEvent, row["payload_json"]) for row in rows],
            next_cursor=next_cursor,
        )


class CatalogSession:
    """Expose protocol-named repository handles without leaking a connection."""

    def __init__(self, guard: _SessionGuard) -> None:
        repository = CatalogRepositories(guard)
        self._repository = repository
        self.source_systems = _SourceSystems(repository)
        self.assets = _Assets(repository)
        self.scans = _Scans(repository)
        self.revisions = _Revisions(repository)
        self.checkpoints = _Checkpoints(repository)
        self.assertions = _Assertions(repository)
        self.quality = _Quality(repository)
        self.materializations = _Materializations(repository)
        self.search_indexes = _SearchIndexes(repository)
        self.events = _Events(repository)
        self.source_generations = SourceGenerationRepository(repository)


class _SourceSystems:
    def __init__(self, repo: CatalogRepositories) -> None:
        self._r = repo

    def get(self, source_system_id: SourceSystemId) -> SourceDescriptor:
        return self._r.get_source_system(source_system_id)

    def list(self, page: CursorPageRequest) -> CursorPage[SourceDescriptor]:
        return self._r.list(page)

    def upsert_descriptor(self, descriptor: SourceDescriptor) -> SourceDescriptor:
        return self._r.upsert_descriptor(descriptor)

    def set_enabled(
        self, source_system_id: SourceSystemId, enabled: bool, expected_version: int
    ) -> SourceDescriptor:
        return self._r.set_enabled(source_system_id, enabled, expected_version)


class _Assets:
    def __init__(self, repo: CatalogRepositories) -> None:
        self._r = repo

    def get(self, asset_id: AssetId) -> SourceAsset:
        return self._r.get_asset(asset_id)

    def get_by_external_identity(
        self, source_system_id: SourceSystemId, external_identity: str
    ) -> SourceAsset | None:
        return self._r.get_by_external_identity(source_system_id, external_identity)

    def search(self, request: CatalogSearchRequest) -> CatalogSearchResult:
        return self._r.search(request)

    def list_revisions(
        self, asset_id: AssetId, page: CursorPageRequest
    ) -> CursorPage[SourceRevisionSummary]:
        return self._r.list_revisions(asset_id, page)

    def upsert_discovered(
        self, resource: DiscoveredResource, scan_run_id: ScanRunId
    ) -> SourceAsset:
        return self._r.upsert_discovered(resource, scan_run_id)

    def set_materialization_tier(
        self, asset_id: AssetId, tier: int, reason: str, expected_version: int
    ) -> SourceAsset:
        return self._r.set_materialization_tier(asset_id, tier, reason, expected_version)

    def mark_missing(self, asset_id: AssetId, scan_run_id: ScanRunId) -> SourceAsset:
        return self._r.mark_missing(asset_id, scan_run_id)

    def reconcile_canonical_assets(
        self,
        legacy_source_system_id: SourceSystemId,
        canonical_source_system_id: SourceSystemId,
        reason_code: str,
        legacy_dataset_kinds: Sequence[str],
    ) -> dict[str, int]:
        return self._r.reconcile_canonical_assets(
            legacy_source_system_id,
            canonical_source_system_id,
            reason_code,
            legacy_dataset_kinds,
        )


class _Scans:
    def __init__(self, repo: CatalogRepositories) -> None:
        self._r = repo

    def get_scan(self, scan_run_id: ScanRunId) -> CatalogScan:
        return self._r.get_scan(scan_run_id)

    def latest_scan(self, source_system_id: SourceSystemId) -> CatalogScan | None:
        return self._r.latest_scan(source_system_id)

    def begin_scan(
        self, source_system_id: SourceSystemId, scanner_version: str, started_at: datetime
    ) -> CatalogScan:
        return self._r.begin_scan(source_system_id, scanner_version, started_at)

    def record_observation(
        self, scan_run_id: ScanRunId, resource: DiscoveredResource
    ) -> ScanObservation:
        return self._r.record_observation(scan_run_id, resource)

    def record_terminal_exception(
        self, scan_run_id: ScanRunId, code: str, safe_message: str, resource_identity: str
    ) -> ScanObservation:
        return self._r.record_terminal_exception(scan_run_id, code, safe_message, resource_identity)

    def finish_scan(
        self, scan_run_id: ScanRunId, counts: CoverageBucket, completed_at: datetime
    ) -> CatalogScan:
        return self._r.finish_scan(scan_run_id, counts, completed_at)


class _Revisions:
    def __init__(self, repo: CatalogRepositories) -> None:
        self._r = repo

    def get(self, revision_id: RevisionId) -> SourceRevisionSummary:
        return self._r.get_revision(revision_id)

    def get_current(self, asset_id: AssetId) -> SourceRevisionSummary | None:
        return self._r.get_current(asset_id)

    def register_raw_revision(self, manifest: RawArtifactManifest) -> SourceRevisionSummary:
        return self._r.register_raw_revision(manifest)

    def mark_parse_status(
        self,
        revision_id: RevisionId,
        status: str,
        summary: ParseSummary | None,
        safe_error_code: str | None,
    ) -> SourceRevisionSummary:
        return self._r.mark_parse_status(revision_id, status, summary, safe_error_code)

    def record_source_replacement(
        self,
        asset_id: AssetId,
        prior_revision_id: RevisionId,
        new_revision_id: RevisionId,
        evidence: Sequence[EvidenceRef],
    ) -> ReplacementEvent:
        return self._r.record_source_replacement(
            asset_id, prior_revision_id, new_revision_id, evidence
        )


class _Checkpoints:
    def __init__(self, repo: CatalogRepositories) -> None:
        self._r = repo

    def get(
        self, source_system_id: SourceSystemId, asset_id: AssetId, checkpoint_kind: str
    ) -> CheckpointRecord | None:
        return self._r.get_checkpoint(source_system_id, asset_id, checkpoint_kind)

    def compare_and_set(
        self,
        source_system_id: SourceSystemId,
        asset_id: AssetId,
        checkpoint_kind: str,
        expected_version: int | None,
        candidate: CheckpointCandidate,
        committed_revision_id: RevisionId,
    ) -> CheckpointRecord:
        return self._r.compare_and_set(
            source_system_id,
            asset_id,
            checkpoint_kind,
            expected_version,
            candidate,
            committed_revision_id,
        )


class _Assertions:
    def __init__(self, repo: CatalogRepositories) -> None:
        self._r = repo

    def list_for_asset(
        self, asset_id: AssetId, as_of: datetime | None = None
    ) -> list[AssetAssertion]:
        return self._r.list_for_asset(asset_id, as_of)

    def append(
        self, candidate: AssetAssertionCandidate, source_revision_id: RevisionId
    ) -> AssetAssertion:
        return self._r.append(candidate, source_revision_id)

    def record_review(
        self, assertion_id: str, decision: ReviewAssertionRequest, evidence: Sequence[EvidenceRef]
    ) -> ReviewDecision:
        return self._r.record_review(assertion_id, decision, evidence)


class _Quality:
    def __init__(self, repo: CatalogRepositories) -> None:
        self._r = repo

    def list_for_target(self, target_id: str, page: CursorPageRequest) -> CursorPage[QualityResult]:
        return self._r.list_for_target(target_id, page)

    def open_anomalies(
        self, filters: QualityAnomalyFilters, page: CursorPageRequest
    ) -> CursorPage[QualityAnomaly]:
        return self._r.open_anomalies(filters, page)

    def record_result(self, result: QualityResult) -> QualityResult:
        return self._r.record_result(result)


class _Materializations:
    def __init__(self, repo: CatalogRepositories) -> None:
        self._r = repo

    def current(
        self, table_contract_id: TableContractId, partition_values: Mapping[str, Any]
    ) -> MaterializationRecord | None:
        return self._r.current(table_contract_id, partition_values)

    def begin(self, request: MaterializationBeginRequest) -> MaterializationRecord:
        return self._r.begin(request)

    def complete(self, materialization_id: str, result: LakeCommitResult) -> MaterializationRecord:
        return self._r.complete(materialization_id, result)

    def fail(self, materialization_id: str, safe_code: str) -> MaterializationRecord:
        return self._r.fail(materialization_id, safe_code)


class _SearchIndexes:
    def __init__(self, repo: CatalogRepositories) -> None:
        self._r = repo

    def current(self, index_name: str) -> SearchIndexRecord | None:
        return self._r.current_index(index_name)

    def previous(self, index_name: str) -> SearchIndexRecord | None:
        return self._r.previous(index_name)

    def register_build(self, manifest: SearchIndexManifest) -> SearchIndexRecord:
        return self._r.register_build(manifest)

    def promote(
        self, index_name: str, index_version: str, expected_current: str | None
    ) -> SearchIndexRecord:
        return self._r.promote(index_name, index_version, expected_current)


class _Events:
    def __init__(self, repo: CatalogRepositories) -> None:
        self._r = repo

    def list_for_object(
        self, object_type: str, object_id: str, page: CursorPageRequest
    ) -> CursorPage[CatalogEvent]:
        return self._r.list_for_object(object_type, object_id, page)

    def append(
        self, event_type: str, object_type: str, object_id: str, payload: Mapping[str, Any]
    ) -> CatalogEvent:
        return self._r.append_event(event_type, object_type, object_id, payload)


class SQLiteCatalogState:
    """P04 state owner; every transaction and connection ends at this boundary."""

    def __init__(
        self,
        db_path: Path,
        *,
        clock: Any,
        id_factory: Any,
        artifact_validator: ArtifactValidator | None = None,
        migrations_dir: Path | None = None,
        production: bool = False,
        busy_timeout_ms: int = 5_000,
    ) -> None:
        self._clock = clock
        self._id_factory = id_factory
        self._artifact_validator = artifact_validator
        self._database = CatalogDatabase(
            db_path,
            migrations_dir=migrations_dir,
            production=production,
            busy_timeout_ms=busy_timeout_ms,
        )

    def initialize(self) -> MigrationSummary:
        return self._database.initialize(self._clock.now_utc())

    @contextmanager
    def read(self, context: ReadContext) -> Iterator[CatalogSession]:
        connection = self._database.connect()
        guard = _SessionGuard(
            connection=connection,
            writable=False,
            context=context,
            clock=self._clock,
            id_factory=self._id_factory,
            artifact_validator=self._artifact_validator,
        )
        try:
            connection.execute("PRAGMA query_only = ON")
            connection.execute("BEGIN")
            yield CatalogSession(guard)
        finally:
            guard.active = False
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            connection.close()

    @contextmanager
    def write(self, context: MutationContext | RunContext) -> Iterator[CatalogSession]:
        if not context.idempotency_key:
            raise ContractViolation(
                "Catalog writes require an idempotency key.", code="IDEMPOTENCY_KEY_REQUIRED"
            )
        connection = self._database.connect()
        guard = _SessionGuard(
            connection=connection,
            writable=True,
            context=context,
            clock=self._clock,
            id_factory=self._id_factory,
            artifact_validator=self._artifact_validator,
        )
        try:
            connection.execute("BEGIN IMMEDIATE")
            yield CatalogSession(guard)
            connection.execute("COMMIT")
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            guard.active = False
            connection.close()

    def integrity_check(self) -> IntegrityCheckResult:
        return self._database.integrity_check(self._clock.now_utc())

    def quick_integrity_check(self) -> IntegrityCheckResult:
        return self._database.integrity_check(self._clock.now_utc(), quick=True)


class SQLiteCatalogQueryService:
    """Read-only catalog facade composed solely from P04 repositories."""

    def __init__(self, state: SQLiteCatalogState, *, clock: Any) -> None:
        self._state = state
        self._clock = clock

    def search_assets(
        self, request: CatalogSearchRequest, context: ReadContext
    ) -> CatalogSearchResult:
        with self._state.read(context) as session:
            return session.assets.search(request)

    def get_asset(
        self,
        asset_id: AssetId,
        options: CatalogAssetDetailOptions,
        context: ReadContext,
    ) -> AssetDetail:
        with self._state.read(context) as session:
            asset = session.assets.get(asset_id)
            revision = session.revisions.get_current(asset_id)
            assertions = [
                AssetAssertionCandidate(
                    field_path=item.field_path,
                    value=item.value,
                    assertion_type=(
                        "PROPOSED" if item.assertion_type == "REVIEWED" else item.assertion_type
                    ),
                    confidence=item.confidence,
                    evidence=item.evidence,
                )
                for item in session.assertions.list_for_asset(asset_id, options.as_of)
                if item.status == "active"
            ]
            quality = (
                session.quality.list_for_target(str(asset_id), CursorPageRequest(limit=100)).items
                if options.include_quality
                else []
            )
            return AssetDetail(
                asset=asset,
                current_revision=revision,
                distributions=[],
                assertions=assertions,
                schema=[],
                quality_results=quality,
                evidence=[],
                warnings=[],
            )

    def list_revisions(
        self,
        asset_id: AssetId,
        page: CursorPageRequest,
        context: ReadContext,
    ) -> CursorPage[SourceRevisionSummary]:
        with self._state.read(context) as session:
            return session.assets.list_revisions(asset_id, page)

    def coverage(self, request: CoverageQuery, context: ReadContext) -> CoverageResult:
        # Scan summaries have no publisher/access dimensions. Applying these
        # filters to today's assets would rewrite the meaning of historical scans.
        if any(
            (
                request.publisher_ids,
                request.resource_kinds,
                request.statuses,
                request.access_classes,
            )
        ):
            raise ContractViolation(
                "Scan coverage supports source-system and scan filters only.",
                code="COVERAGE_FILTER_UNSUPPORTED",
            )
        clauses = ["1 = 1"]
        parameters: list[Any] = []
        if request.source_system_ids:
            clauses.append(
                f"source_system_id IN ({','.join('?' for _ in request.source_system_ids)})"
            )
            parameters.extend(str(value) for value in request.source_system_ids)
        if request.scan_run_id:
            clauses.append("scan_run_id = ?")
            parameters.append(str(request.scan_run_id))
        with self._state.read(context) as session:
            rows = session._repository._db.execute(
                f"SELECT payload_json FROM registry_catalog_scan WHERE {' AND '.join(clauses)} "  # noqa: S608
                "ORDER BY started_at DESC, scan_run_id DESC",
                parameters,
            ).fetchall()
        scans = [load_model(CatalogScan, row["payload_json"]) for row in rows]
        if request.scan_run_id is None:
            # Repeated scans of the same surface are observations over time,
            # not additional resources. Keep the newest attempt (including an
            # incomplete attempt), so failure is not hidden behind an older success.
            latest: dict[str, CatalogScan] = {}
            for scan in scans:
                latest.setdefault(str(scan.source_system_id), scan)
            scans = list(latest.values())
        # Counters are committed only by finish_scan. The initial zeros on a
        # running scan are not a measurement of its already-observed resources.
        finalized = [scan for scan in scans if scan.completed_at is not None]
        totals = CoverageBucket(
            dimensions={
                "scope": "latest_attempts_with_finalized_counters",
                "finalized_scans": str(len(finalized)),
                "unfinalized_scans": str(len(scans) - len(finalized)),
            },
            discovered=sum(scan.discovered_count for scan in finalized),
            classified=sum(scan.classified_count for scan in finalized),
            inaccessible=sum(scan.inaccessible_count for scan in finalized),
            unresolved=sum(scan.unresolved_count for scan in finalized),
        )
        buckets = [
            CoverageBucket(
                dimensions={
                    "source_system_id": str(scan.source_system_id),
                    "scan_run_id": str(scan.scan_run_id),
                    "scanner_version": scan.scanner_version,
                    "status": scan.status,
                    "started_at": utc_text(scan.started_at),
                    "completed_at": utc_text(scan.completed_at) if scan.completed_at else "",
                    "counters_finalized": "true" if scan.completed_at else "false",
                    "terminal_exceptions": (
                        str(scan.terminal_exception_count) if scan.completed_at else ""
                    ),
                },
                discovered=scan.discovered_count,
                classified=scan.classified_count,
                inaccessible=scan.inaccessible_count,
                unresolved=scan.unresolved_count,
            )
            for scan in scans
        ]
        return CoverageResult(
            scan_run_ids=[scan.scan_run_id for scan in scans],
            as_of=self._clock.now_utc(),
            totals=totals,
            buckets=buckets,
            warnings=[
                "COVERAGE_SCAN_COUNTS_NOT_UNIQUE_RESOURCES",
                *(["COVERAGE_COUNTS_UNFINALIZED"] if len(finalized) != len(scans) else []),
                *(
                    ["COVERAGE_INCOMPLETE_SCAN"]
                    if any(scan.status != "completed" for scan in scans)
                    else []
                ),
            ],
        )


__all__ = ["ArtifactValidator", "SQLiteCatalogQueryService", "SQLiteCatalogState"]
