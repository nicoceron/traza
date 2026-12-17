"""Operator acquisition of complete city geo layers into retained revisions.

    python -m ops.runtime.geo_city layers
    python -m ops.runtime.geo_city refresh --root ABSOLUTE_PATH --layer LAYER_ID
    python -m ops.runtime.geo_city status --root ABSOLUTE_PATH

A refresh pages the reviewed ArcGIS layer by ascending object ID (keyset paging:
no deep offsets, no URL-length limits), stages every row through the reviewed
specification, reconciles the staged rows against the source count taken
before and after paging, then builds GeoParquet + vector tiles and publishes
the revision atomically. Any schema change, count drift, repeated/unordered
identifier or deadline failure aborts without touching the published revision.
Never run inside a request or at API startup; a nonblocking lock prevents
overlapping refreshes of the same root.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import hashlib
import json
import re
import shutil
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cpdi_contracts import (
    ContractViolation,
    FetchRequest,
    HostPolicy,
    IntegrityFailure,
    RunContext,
    canonical_json_hash,
)
from cpdi_contracts.geo_city import GeoAcquisition
from cpdi_contracts.geo_refresh import GeoMetadataObservation
from cpdi_geography import (
    CityLayerSpec,
    CityLayerStore,
    CityRefreshJournal,
    FeatureStager,
    PopulationJoinStager,
    build_revision,
    derive_exposure,
    exposure_pairs,
    layer_spec,
    layer_specs,
)
from cpdi_ingest import HostPolicyRegistry, ManagedHttpClient
from ops.runtime.heavy_lock import configured_lock, configured_wait, heavy_job_lock

USER_AGENT = "Traza-GeoAnalytics/2 (+https://github.com/nicoceron/traza)"
PAGE_BYTES = 64 * 1024 * 1024
METADATA_BYTES = 2_000_000
HOSTS = {
    "geo_dane_geoportal": "geoportal.dane.gov.co",
    "geo_catastro_bogota": "serviciosgis.catastrobogota.gov.co",
    "geo_arcgis_online": "services2.arcgis.com",
    "geo_simur": "sig.simur.gov.co",
    "geo_sire_idiger": "app10.sire.gov.co",
    "geo_sdp_open_data": "datosabiertos.bogota.gov.co",
}


class Clock:
    def now_utc(self) -> datetime:
        return datetime.now(UTC)


# Hosts whose gateway times out on heavy pages: fail fast and let the acquirer
# reduce the page size instead of waiting through long transport retries.
FAST_FAIL_HOSTS = frozenset({"geo_sire_idiger"})
MIN_PAGE_SIZE = 5
_PAGE_SIZE_FAILURES = frozenset(
    {
        "GEO_SOURCE_HTTP_INVALID",
        "GEO_SOURCE_ERROR",
        "GEO_SOURCE_JSON",
        "RETRYABLE_OPERATION_FAILURE",
        "FETCH_RETRIES_EXHAUSTED",
    }
)
METRES_PER_DEGREE = 111_320


def host_policy(policy_id: str) -> HostPolicy:
    fast = policy_id in FAST_FAIL_HOSTS
    return HostPolicy(
        host_policy_id=policy_id,
        allowed_schemes={"https"},
        allowed_hosts={HOSTS[policy_id]},
        allowed_redirect_hosts=set(),
        allowed_methods={"GET"},
        max_concurrency=1,
        requests_per_second=2,
        burst=2,
        connect_timeout_seconds=10,
        read_timeout_seconds=60 if fast else 120,
        max_response_bytes=PAGE_BYTES,
        max_attempts=2 if fast else 4,
        retryable_status_codes={429, 500, 502, 503, 504},
        user_agent=USER_AGENT,
    )


def require(condition: bool, code: str) -> None:
    if not condition:
        raise IntegrityFailure("Geo layer acquisition failed a reconciliation check.", code=code)


def schema_fingerprint(metadata: dict[str, Any]) -> str:
    return canonical_json_hash(
        {
            "geometry_type": metadata.get("geometryType"),
            "object_id_field": metadata.get("objectIdField"),
            "fields": sorted((item.get("name"), item.get("type")) for item in metadata["fields"]),
        }
    )


def object_id_field(metadata: dict[str, Any]) -> str:
    declared = metadata.get("objectIdField")
    if declared:
        return str(declared)
    oid = [item["name"] for item in metadata["fields"] if item.get("type") == "esriFieldTypeOID"]
    require(len(oid) == 1, "GEO_SOURCE_OBJECT_ID_UNKNOWN")
    return oid[0]


class GeoMetadataIncompatible(IntegrityFailure):
    """Positive structural observation; never built from an error-code substring."""

    def __init__(self, observation: GeoMetadataObservation):
        super().__init__(
            "Source metadata differs from the required structure.", code=observation.code
        )
        self.observation = observation


def _unambiguous_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate metadata key")
        result[key] = value
    return result


def _invalid_json_constant(value):
    raise ValueError("non-JSON metadata constant")


class ArcGisAcquirer:
    def __init__(self, spec: CityLayerSpec, http: ManagedHttpClient, run_id: str, deadline: float):
        self.spec = spec
        self.http = http
        self.deadline = deadline
        self.context = RunContext(
            trace_id=run_id,
            pipeline_run_id=run_id,
            package_id="P22",
            idempotency_key=run_id,
            requested_by="geo-city-refresh",
        )
        self.receipts = hashlib.sha256()
        self.pages = 0
        self.page_size = spec.source.page_size
        self.page_reductions = 0
        self.metadata_response = None

    async def _json(
        self, path: str, query: list[tuple[str, str]], *, metadata=False
    ) -> tuple[Any, str]:
        require(time.monotonic() < self.deadline, "GEO_DEADLINE")
        fetched = await self.http.fetch(
            FetchRequest(
                source_system_id="arcgis-city-geo",
                asset_id=self.spec.layer_id,
                url=f"{self.spec.source.service_url}{path}",
                query=query,
                host_policy_id=self.spec.source.host_policy_id,
                idempotency_key=self.context.idempotency_key,
                expected_content_types=["application/json"],
                max_response_bytes=METADATA_BYTES if metadata else PAGE_BYTES,
            ),
            self.context,
        )
        try:
            require(
                fetched.observation.status_code == 200
                and fetched.classification == "expected_data",
                "GEO_SOURCE_HTTP_INVALID",
            )
            if metadata:
                # P07 receipt URLs deliberately omit query strings. This call's
                # f=json query is fixed above; compare its exact receipt-safe URL.
                expected_url = self.spec.source.service_url
                require(
                    str(fetched.observation.request_url) == expected_url
                    and str(fetched.observation.final_url) == expected_url
                    and not fetched.observation.redirect_chain
                    and not fetched.warning_codes
                    and 0 < fetched.size_bytes <= METADATA_BYTES,
                    "GEO_SOURCE_METADATA_IDENTITY",
                )
            with fetched.local_spool_path.open("rb") as stream:
                body = stream.read((METADATA_BYTES if metadata else PAGE_BYTES) + 1)
            require(
                len(body) == fetched.size_bytes
                and hashlib.sha256(body).hexdigest() == fetched.sha256.hex_digest,
                "GEO_SOURCE_BODY_INVALID",
            )
        finally:
            fetched.local_spool_path.unlink(missing_ok=True)
        try:
            payload = (
                json.loads(
                    body,
                    object_pairs_hook=_unambiguous_object,
                    parse_constant=_invalid_json_constant,
                )
                if metadata
                else json.loads(body)
            )
        except ValueError:
            raise IntegrityFailure(
                "Source returned invalid JSON.", code="GEO_SOURCE_JSON"
            ) from None
        # ArcGIS reports many failures as HTTP 200 with an error envelope.
        require(not (isinstance(payload, dict) and "error" in payload), "GEO_SOURCE_ERROR")
        if metadata:
            self.metadata_response = (len(body), fetched.observation.retrieved_at)
        return payload, fetched.sha256.hex_digest

    def _generalization(self) -> list[tuple[str, str]]:
        """Reviewed server-side generalization, in degrees because outSR is 4326."""

        offset = self.spec.source.max_allowable_offset_m
        if offset is None:
            return []
        return [("maxAllowableOffset", f"{offset / METRES_PER_DEGREE:.9f}")]

    async def metadata(self) -> tuple[str, str]:
        payload, response_digest = await self._json("", [("f", "json")], metadata=True)
        require(
            isinstance(payload, dict)
            and isinstance(payload.get("fields"), list)
            and 1 <= len(payload["fields"]) <= 512
            and type(payload.get("id")) is int
            and payload["id"] == int(self.spec.source.service_url.rsplit("/", 1)[-1]),
            "GEO_SOURCE_METADATA",
        )
        require(
            all(
                isinstance(item, dict)
                and isinstance(item.get("name"), str)
                and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,127}", item["name"])
                and isinstance(item.get("type"), str)
                and re.fullmatch(r"esriFieldType[A-Za-z]{1,60}", item["type"])
                for item in payload["fields"]
            ),
            "GEO_SOURCE_METADATA",
        )
        names = {item["name"] for item in payload["fields"]}
        require(len(names) == len(payload["fields"]), "GEO_SOURCE_METADATA")
        require(
            payload.get("geometryType")
            in {
                "esriGeometryPoint",
                "esriGeometryMultipoint",
                "esriGeometryPolyline",
                "esriGeometryPolygon",
                "esriGeometryEnvelope",
                "esriGeometryMultipatch",
            },
            "GEO_SOURCE_METADATA",
        )
        oid = object_id_field(payload)
        require(
            oid in names
            and sum(
                item["type"] == "esriFieldTypeOID" and item["name"] == oid
                for item in payload["fields"]
            )
            == 1,
            "GEO_SOURCE_OBJECT_ID_UNKNOWN",
        )
        expected = self.spec.source_structure()
        missing = sorted(set(expected.required_fields) - names)
        if missing or payload["geometryType"] != expected.geometry_type:
            size, observed_at = self.metadata_response
            raise GeoMetadataIncompatible(
                GeoMetadataObservation(
                    run_id=self.context.pipeline_run_id,
                    layer_id=self.spec.layer_id,
                    spec_sha256=self.spec.spec_sha256,
                    source_url=self.spec.source.service_url,
                    source_layer_id=payload["id"],
                    expected=expected,
                    expected_schema_sha256=canonical_json_hash(expected),
                    observed_schema_sha256=schema_fingerprint(payload),
                    observed_geometry=payload["geometryType"],
                    missing_fields=missing,
                    response_sha256=response_digest,
                    response_bytes=size,
                    observed_at=observed_at,
                    code="GEO_SOURCE_SCHEMA_CHANGED" if missing else "GEO_SOURCE_GEOMETRY_CHANGED",
                )
            )
        require(
            int(payload.get("maxRecordCount") or 0) >= self.spec.source.page_size, "GEO_PAGE_SIZE"
        )
        require(
            bool((payload.get("advancedQueryCapabilities") or {}).get("supportsOrderBy")),
            "GEO_SOURCE_ORDER_UNSUPPORTED",
        )
        return schema_fingerprint(payload), oid

    async def count(self) -> int:
        payload, _ = await self._json(
            "/query",
            [("where", self.spec.source.scope_filter), ("returnCountOnly", "true"), ("f", "json")],
        )
        value = payload.get("count") if isinstance(payload, dict) else None
        require(isinstance(value, int) and value >= 0, "GEO_SOURCE_COUNT")
        return value

    async def acquire(self, stager: FeatureStager) -> GeoAcquisition:
        started = datetime.now(UTC)
        fingerprint, oid = await self.metadata()
        before = await self.count()
        fields = ",".join([oid, *self.spec.source_fields()])
        last = -1
        while True:
            try:
                payload, digest = await self._json(
                    "/query",
                    [
                        ("where", f"({self.spec.source.scope_filter}) AND {oid} > {last}"),
                        ("orderByFields", f"{oid} ASC"),
                        ("outFields", fields),
                        ("outSR", "4326"),
                        ("geometryPrecision", "7"),
                        ("returnGeometry", "true"),
                        ("resultRecordCount", str(self.page_size)),
                        *self._generalization(),
                        ("f", "geojson"),
                    ],
                )
            except ContractViolation as error:
                # Heavy geometry pages can time out or hit a gateway error; retry the
                # same keyset window with half the rows. Schema, order and count
                # failures are never retried this way.
                if (
                    error.to_error_detail().code not in _PAGE_SIZE_FAILURES
                    or self.page_size <= MIN_PAGE_SIZE
                ):
                    raise
                self.page_size = max(MIN_PAGE_SIZE, self.page_size // 2)
                self.page_reductions += 1
                continue
            features = payload.get("features") if isinstance(payload, dict) else None
            require(isinstance(features, list), "GEO_SOURCE_PAGE_INVALID")
            if not features:
                break
            require(len(features) <= self.page_size, "GEO_SOURCE_PAGE_OVERSIZED")
            for feature in features:
                properties = feature.get("properties") or {}
                identifier = properties.get(oid, feature.get("id"))
                require(
                    isinstance(identifier, int)
                    and not isinstance(identifier, bool)
                    and identifier > last,
                    "GEO_SOURCE_ORDER_VIOLATED",
                )
                feature["id"] = last = identifier
            stager.add(features)
            self.receipts.update(digest.encode())
            self.pages += 1
        after = await self.count()
        require(fingerprint == (await self.metadata())[0], "GEO_SOURCE_SCHEMA_CHANGED")
        require(before == after == stager.rows, "GEO_SOURCE_CHANGED")
        return GeoAcquisition(
            source_metadata_sha256=fingerprint,
            count_before=before,
            count_after=after,
            pages=self.pages,
            page_receipts_sha256=self.receipts.hexdigest(),
            retrieved_from=started,
            retrieved_to=datetime.now(UTC),
        )


async def refresh(
    root: Path, layer_id: str, deadline_seconds: int, memory_mb: int, *, journal=None
) -> dict:
    if journal is None:
        with CityRefreshJournal(root).locked() as locked:
            return await refresh(root, layer_id, deadline_seconds, memory_mb, journal=locked)
    admission = journal.admit(layer_id)
    try:
        return await _refresh(root, layer_id, deadline_seconds, memory_mb, journal, admission)
    except BaseException as failure:
        code = (
            failure.to_error_detail().code
            if isinstance(failure, ContractViolation)
            else "GEO_REFRESH_INTERRUPTED"
        )
        # Settle only a positively verified current/prior binding. If that is
        # uncertain, keep the admission unresolved and preserve the original error.
        try:
            if isinstance(failure, GeoMetadataIncompatible):
                journal.observe(admission, failure.observation)
            journal.reconcile(layer_id, admission.run_id, code=code)
        except (ContractViolation, OSError, ValueError):
            pass
        raise


async def _refresh(root, layer_id, deadline_seconds, memory_mb, journal, admission) -> dict:
    spec = layer_spec(layer_id)
    require(bool(spec.source.terms_url), "GEO_REUSE_TERMS_UNCONFIRMED")
    store = CityLayerStore(root)
    run_id = admission.run_id
    deadline = time.monotonic() + deadline_seconds
    staging_root = root / ".staging"
    # The caller holds the refresh lock, so anything left here belongs to an
    # earlier refresh that was killed before its own cleanup ran.
    if staging_root.is_dir():
        for abandoned in staging_root.iterdir():
            if abandoned.is_dir():
                shutil.rmtree(abandoned)
            else:
                abandoned.unlink()
    staging_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f"{spec.layer_id}-", dir=staging_root) as scratch:
        scratch_path = Path(scratch)
        staging = scratch_path / "staging.parquet"
        http = ManagedHttpClient(
            HostPolicyRegistry(
                [
                    host_policy(spec.source.host_policy_id),
                    *([host_policy("geo_sdp_open_data")] if spec.table_projection else []),
                ]
            ),
            scratch_path / "spool",
            clock=Clock(),
            max_redirects=0,
        )
        table_join = None
        try:
            selected = None
            if spec.table_projection:
                from ops.runtime.geo_population import fetch_population

                selected, digest, size = await fetch_population(
                    http, spec.table_projection, scratch_path / "population", run_id, deadline
                )
            with FeatureStager(spec, staging) as stager:
                acquirer = ArcGisAcquirer(spec, http, run_id, deadline)
                target = (
                    PopulationJoinStager(stager, selected, spec.table_projection)
                    if selected is not None
                    else stager
                )
                acquisition = await acquirer.acquire(target)
                if selected is not None:
                    table_join = target.receipt(spec, acquisition, digest=digest, size=size)
        finally:
            await http.close()
        require(time.monotonic() < deadline, "GEO_DEADLINE")
        manifest, built = build_revision(
            spec,
            staging=staging,
            stager=stager,
            acquisition=acquisition,
            table_join=table_join,
            work=scratch_path / "revision",
            scratch=scratch_path / "duckdb",
            memory_limit_mb=memory_mb,
            now=datetime.now(UTC),
        )
        staging.unlink()
        shutil.rmtree(scratch_path / "duckdb", ignore_errors=True)
        prepared = journal.prepare(admission, manifest, built)
        store.publish(manifest, built, on_published=lambda: journal.published(prepared))
        exposure = derive_pairs(store, exposure_pairs(spec), scratch_path / "exposure", memory_mb)
    return {
        "status": "published",
        "exposure": exposure,
        "run_id": run_id,
        "layer_id": manifest.layer_id,
        "revision_id": manifest.revision_id,
        "manifest_sha256": manifest.sha256,
        "source_rows": manifest.quality.source_rows,
        "retained": manifest.quality.retained,
        "pages": manifest.acquisition.pages,
        "page_size_final": acquirer.page_size,
        "page_size_reductions": acquirer.page_reductions,
        "tiles": manifest.tiles.tile_count,
        "max_tile_bytes": manifest.tiles.max_tile_bytes,
        "features_bytes": manifest.features.bytes,
    }


def derive_pairs(
    store: CityLayerStore,
    pairs: list[tuple[CityLayerSpec, CityLayerSpec]],
    scratch: Path,
    memory_mb: int,
) -> list[dict]:
    """Derive census/hazard assignments for current revisions; one failure stays local.

    A published layer is never rolled back because a derivation failed: serving
    reports the pair as pending and ``derive`` can complete it later.
    """

    receipts = []
    for anchors, zones in pairs:
        pair = {"anchors": anchors.layer_id, "zones": zones.layer_id}
        try:
            derivation = derive_exposure(
                store,
                anchors,
                zones,
                scratch=scratch,
                now=datetime.now(UTC),
                memory_limit_mb=memory_mb,
            )
        except ContractViolation as error:
            receipts.append({**pair, "status": "failed", "code": error.to_error_detail().code})
            continue
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
        if derivation is None:
            receipts.append({**pair, "status": "waiting_for_publication"})
            continue
        receipts.append(
            {
                **pair,
                "status": "derived",
                "anchors_revision": derivation.anchors.revision_id,
                "zones_revision": derivation.zones.revision_id,
                "assigned": derivation.assigned,
                "anchor_count": derivation.anchor_count,
            }
        )
    return receipts


def all_exposure_pairs() -> list[tuple[CityLayerSpec, CityLayerSpec]]:
    pairs: dict[tuple[str, str], tuple[CityLayerSpec, CityLayerSpec]] = {}
    for spec in layer_specs():
        for anchors, zones in exposure_pairs(spec):
            pairs[(anchors.layer_id, zones.layer_id)] = (anchors, zones)
    return [pairs[key] for key in sorted(pairs)]


def status(root: Path) -> dict:
    store = CityLayerStore(root)
    layers = {}
    for spec in layer_specs():
        manifest = store.current(spec.layer_id)
        layers[spec.layer_id] = (
            None
            if manifest is None
            else {
                "revision_id": manifest.revision_id,
                "current_spec": manifest.spec_sha256 == spec.spec_sha256,
                "rows": manifest.features.row_count,
                "retrieved_to": manifest.acquisition.retrieved_to.isoformat(),
            }
        )
    exposure = []
    for anchors_spec, zones_spec in all_exposure_pairs():
        anchors, zones = store.current(anchors_spec.layer_id), store.current(zones_spec.layer_id)
        if anchors is None or zones is None:
            state = "waiting_for_publication"
        else:
            try:
                state = "derived" if store.exposure(anchors, zones) else "missing"
            except IntegrityFailure:
                state = "integrity_failed"
        exposure.append(
            {"anchors": anchors_spec.layer_id, "zones": zones_spec.layer_id, "state": state}
        )
    return {"root": str(root), "layers": layers, "exposure": exposure}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ops.runtime.geo_city")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("layers")
    run = commands.add_parser("refresh")
    run.add_argument("--root", type=Path, required=True)
    run.add_argument("--layer", required=True)
    run.add_argument("--deadline-seconds", type=int, default=3 * 3600)
    run.add_argument("--memory-mb", type=int, default=1536)
    reconcile = commands.add_parser("reconcile")
    reconcile.add_argument("--root", type=Path, required=True)
    reconcile.add_argument("--layer", required=True)
    reconcile.add_argument("--run-id", required=True)
    show = commands.add_parser("status")
    show.add_argument("--root", type=Path, required=True)
    derive = commands.add_parser("derive")
    derive.add_argument("--root", type=Path, required=True)
    derive.add_argument("--memory-mb", type=int, default=1536)
    arguments = parser.parse_args(argv)
    if arguments.command == "layers":
        print(json.dumps([spec.layer_id for spec in layer_specs()]))
        return 0
    root = arguments.root
    if not root.is_absolute():
        parser.error("--root must be absolute")
    if arguments.command == "status":
        print(json.dumps(status(root), sort_keys=True))
        return 0
    if arguments.command != "reconcile":
        deadline = getattr(arguments, "deadline_seconds", 60)
        if not 60 <= deadline <= 6 * 3600 or not 256 <= arguments.memory_mb <= 4096:
            parser.error("deadline or memory outside the reviewed bounds")
    try:
        # Builds share the node-wide heavy-job lock with the retained-table refresh.
        heavy = (
            heavy_job_lock(configured_lock(), wait_seconds=configured_wait(0))
            if arguments.command in {"refresh", "derive"}
            else contextlib.nullcontext()
        )
        with heavy, CityRefreshJournal(root).locked() as journal:
            if arguments.command == "reconcile":
                receipt = journal.reconcile(arguments.layer, arguments.run_id).model_dump(
                    mode="json"
                )
            elif arguments.command == "derive":
                receipt = {
                    "status": "derived",
                    "exposure": derive_pairs(
                        CityLayerStore(root),
                        all_exposure_pairs(),
                        root / ".staging" / "exposure",
                        arguments.memory_mb,
                    ),
                }
            else:
                receipt = asyncio.run(
                    refresh(
                        root,
                        arguments.layer,
                        arguments.deadline_seconds,
                        arguments.memory_mb,
                        journal=journal,
                    )
                )
    except ContractViolation as error:
        code = error.to_error_detail().code
        locked = code in {"GEO_REFRESH_RUNNING", "HEAVY_JOB_BUSY"}
        print(json.dumps({"status": "rejected" if locked else "failed", "code": code}))
        return 2 if locked else 1
    except Exception:
        print(json.dumps({"status": "failed", "code": "GEO_REFRESH_UNEXPECTED"}), flush=True)
        raise

    print(json.dumps(receipt, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
