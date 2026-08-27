"""Discovery and snapshot transaction runners."""

from __future__ import annotations

from cpdi_catalog_state import SQLiteCatalogState
from cpdi_contracts import (
    Clock,
    ContractViolation,
    CoverageBucket,
    DiscoveryRequest,
    DiscoveryRunResult,
    EvidenceRef,
    RunContext,
    SnapshotRunResult,
    SourceAsset,
    SourceRevisionSummary,
    canonical_json_dumps,
)
from cpdi_ingest.http import ManagedHttpClient
from cpdi_ingest.raw import RawPreservationService


def _safe_code(error: Exception) -> str:
    code = getattr(error, "code", None)
    return str(code or type(error).__name__).upper()[:100]


class DiscoveryRunner:
    def __init__(self, catalog: SQLiteCatalogState, *, clock: Clock) -> None:
        self._catalog = catalog
        self._clock = clock

    async def run(
        self, discoverer, request: DiscoveryRequest, context: RunContext
    ) -> DiscoveryRunResult:
        if context.dry_run:
            raise ContractViolation(
                "A dry-run context cannot mutate discovery state.", code="DRY_RUN_WRITE"
            )
        if discoverer.descriptor.source_system_id != request.source_system_id:
            raise ContractViolation(
                "Discoverer source does not match request.", code="SOURCE_MISMATCH"
            )
        with self._catalog.write(context) as state:
            scan = state.scans.begin_scan(
                request.source_system_id,
                discoverer.descriptor.connector_version,
                self._clock.now_utc(),
            )
        effective_request = request.model_copy(update={"scan_run_id": scan.scan_run_id})
        batches = 0
        discovered = 0
        next_cursor = request.cursor
        terminal = False
        warnings: list[str] = []
        try:
            async for batch in discoverer.discover(effective_request):
                batches += 1
                if discovered + len(batch.items) > request.max_items:
                    raise ContractViolation(
                        "Discovery emitted more resources than the request limit.",
                        code="DISCOVERY_LIMIT_EXCEEDED",
                    )
                with self._catalog.write(context) as state:
                    for resource in batch.items:
                        state.scans.record_observation(scan.scan_run_id, resource)
                        state.assets.upsert_discovered(resource, scan.scan_run_id)
                discovered += len(batch.items)
                next_cursor = batch.next_cursor
                terminal = batch.terminal
                if terminal:
                    break
        except Exception as error:
            code = _safe_code(error)
            with self._catalog.write(context) as state:
                state.scans.record_terminal_exception(
                    scan.scan_run_id,
                    code,
                    "Discovery terminated safely.",
                    request.seed,
                )
            warnings.append(code)
            terminal = False

        counts = CoverageBucket(
            dimensions={"source_system_id": str(request.source_system_id)},
            discovered=discovered,
            classified=discovered,
            inaccessible=0,
            unresolved=0,
        )
        with self._catalog.write(context) as state:
            completed = state.scans.finish_scan(scan.scan_run_id, counts, self._clock.now_utc())
        return DiscoveryRunResult(
            scan=completed,
            batches=batches,
            discovered_count=discovered,
            next_cursor=next_cursor,
            terminal=terminal,
            evidence=[],
            warnings=warnings,
        )


class SnapshotRunner:
    def __init__(
        self,
        http: ManagedHttpClient,
        raw_preservation: RawPreservationService,
        catalog: SQLiteCatalogState,
    ) -> None:
        self._http = http
        self._raw = raw_preservation
        self._catalog = catalog

    async def run(
        self,
        planner,
        interpreter,
        asset: SourceAsset,
        previous: SourceRevisionSummary | None,
        context: RunContext,
    ) -> SnapshotRunResult:
        plan = planner.plan_snapshot(asset, previous)
        if plan.asset_id != asset.asset_id:
            raise ContractViolation(
                "Snapshot plan does not match asset.", code="SNAPSHOT_ASSET_MISMATCH"
            )
        if not plan.parts:
            raise ContractViolation("Snapshot plan has no fetch parts.", code="SNAPSHOT_EMPTY_PLAN")

        final_preserved = None
        final_revision = None
        evidence: list[EvidenceRef] = []
        warnings = list(plan.warnings)
        metadata = canonical_json_dumps(asset.source_metadata).encode("utf-8")
        for part in plan.parts:
            fetched = await self._http.fetch(part.request, context)
            if fetched.classification in {"maintenance_html", "error_body", "unsupported"}:
                if part.required:
                    raise ContractViolation(
                        "A required snapshot part was not usable.",
                        code=f"FETCH_{fetched.classification.upper()}",
                    )
                warnings.append(f"OPTIONAL_{part.part_id}_{fetched.classification}".upper())
                fetched.local_spool_path.unlink(missing_ok=True)
                continue
            preserved = self._raw.preserve(part.request, fetched, metadata, context)
            with self._catalog.write(context) as state:
                revision = state.revisions.register_raw_revision(preserved.manifest)
            final_preserved = preserved
            final_revision = revision
            evidence.append(
                EvidenceRef(
                    evidence_id=f"manifest-{revision.revision_id}",
                    evidence_type="source_manifest",
                    object_id=str(preserved.manifest_ref.key.root),
                    source_revision_id=revision.revision_id,
                    label=f"Raw source manifest for {part.part_id}",
                    access_class=asset.access_class,
                    as_of=revision.retrieved_at,
                    uri=f"object://{preserved.manifest_ref.bucket}/{preserved.manifest_ref.key.root}",
                )
            )

        if final_preserved is None or final_revision is None:
            raise ContractViolation(
                "Snapshot produced no committed revision.", code="SNAPSHOT_NO_REVISION"
            )
        interpretation = interpreter.interpret(final_preserved.manifest)
        if interpretation.revision_id != final_revision.revision_id:
            raise ContractViolation(
                "Source interpretation revision does not match commit.",
                code="INTERPRETATION_REVISION_MISMATCH",
            )

        checkpoint = None
        with self._catalog.write(context) as state:
            if plan.replacement_suspected and previous is not None:
                state.revisions.record_source_replacement(
                    asset.asset_id,
                    previous.revision_id,
                    final_revision.revision_id,
                    evidence,
                )
            if plan.checkpoint_candidate is not None:
                current = state.checkpoints.get(
                    asset.source_system_id,
                    asset.asset_id,
                    plan.checkpoint_candidate.kind,
                )
                checkpoint = state.checkpoints.compare_and_set(
                    asset.source_system_id,
                    asset.asset_id,
                    plan.checkpoint_candidate.kind,
                    current.version if current is not None else None,
                    plan.checkpoint_candidate,
                    final_revision.revision_id,
                )

        status = "metadata_only" if plan.mode == "metadata_only" else "created"
        if previous is not None and previous.body_hash == final_revision.body_hash:
            status = "unchanged"
        return SnapshotRunResult(
            asset_id=asset.asset_id,
            revision=final_revision,
            interpretation=interpretation,
            checkpoint=checkpoint,
            status=status,
            evidence=evidence,
            warnings=warnings,
        )


__all__ = ["DiscoveryRunner", "SnapshotRunner"]
