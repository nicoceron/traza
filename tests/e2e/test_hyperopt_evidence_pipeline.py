"""End-to-end verification of P1-P4 hyper-optimized R2 evidence, caching, releases, and rollups.

Exercises the REAL Worker `/api/origin/*` HTTP contract (`R2HttpTransport`) against an
in-process HTTP bridge enforcing Bearer auth, active-node/generation fencing (409),
standby read scoping, Content-Length (411), create-only If-None-Match (412), SHA-256
blob verification, and conditional ETag updates.
"""

from __future__ import annotations

import asyncio
import fcntl
import hashlib
import json
import os
import re
import threading
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from ops.runtime.contract_reads import ContractRevalidationReads
from ops.runtime.decision_reads import DecisionReads
from ops.runtime.directory_release import hydrate_directory_release, publish_directory_release
from ops.runtime.opportunity_reads import OpportunityReads
from ops.runtime.organization_reads import OrganizationReads
from ops.runtime.r2_evidence_store import (
    LocalR2Transport,
    R2HttpTransport,
    RemoteEvidenceStore,
)
from ops.runtime.selective_rollups import (
    ROLLUP_RECIPES,
    SelectiveRollupReader,
    build_and_publish_rollup,
    hydrate_rollup,
    main as rollups_cli_main,
)
from ops.runtime.socrata_auth import load_socrata_app_token, socrata_request_headers

from cpdi_app_state import PublicReadCache
from cpdi_catalog_state.company_directory import CompanyDirectoryStore
from cpdi_contracts import (
    ContractViolation,
    HashRef,
    HttpObservation,
    IntegrityFailure,
    ObjectKey,
    ObjectRef,
    RateLimited,
    canonical_json_dumps,
)
from cpdi_contracts.opportunities import BuyerScope
from cpdi_contracts.renewal_reviews import ContractIdentity
from cpdi_contracts.territory_briefs import DepartmentBriefSelection
from cpdi_ingest import FetchedResponse
from cpdi_source_socrata import buyer_schema_for_stage, company_directory as dir_adapter
from cpdi_source_socrata.company_procurement import (
    COMPANY_PROCUREMENT_SCHEMA,
    CONTRACTS_METADATA_URL,
    CONTRACTS_SOURCE,
    CONTRACTS_URL,
    PROVIDER_REGISTRY_SOURCE,
    REGISTRY_METADATA_URL,
    REGISTRY_URL,
)

_BLOB_RE = re.compile(r"^evidence/v1/(?:buyer|contract|decision|procurement)/blob/([0-9a-f]{64})$")
_IMMUTABLE_RE = re.compile(
    r"^(?:"
    r"evidence/v1/(?:buyer|contract|decision|procurement)/(?:blob/[0-9a-f]{64}|manifest/[0-9a-f]{64}\.json)"
    r"|evidence/v1/(?:buyer|contract|decision)/id/(?:(?:bd|cr)-)?[0-9a-f]{64}\.json"
    r"|release/v1/6cat/[0-9a-f]{64}/(?:directory\.sqlite\.gz|manifest\.json)"
    r"|rollup/v1/[a-z0-9-]+/[a-z0-9._-]+/(?:[0-9a-f]{64}\.parquet|manifest\.json)"
    r")$"
)
_MUTABLE_RE = re.compile(
    r"^(?:"
    r"cache/v1/(?:buyer|decision|procurement)/head/[0-9a-f]{64}\.json"
    r"|release/v1/6cat/current\.json"
    r"|rollup/v1/[a-z0-9-]+/current\.json"
    r")$"
)


class _WorkerOriginBridgeServer:
    """In-process HTTP server enforcing the exact Cloudflare Worker `/api/origin/*` contract."""

    def __init__(self, token: str, *, active_node: str = "thinker", generation: str = "gen-1"):
        self.token = token
        self.active_node = active_node
        self.generation = generation
        self.objects: dict[str, tuple[bytes, str, str]] = {}
        self.fail_writes = False
        self.lock = threading.Lock()
        self.requests: list[tuple[str, str, int]] = []

        bridge = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                del format, args

            def _send(self, status: int, body: bytes = b"", headers: dict[str, str] | None = None):
                self.send_response(status)
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if body:
                    self.wfile.write(body)

            def _auth(self) -> tuple[bool, bool]:
                auth = self.headers.get("Authorization", "")
                if auth != f"Bearer {bridge.token}":
                    self._send(401, b"unauthorized")
                    return False, False
                node = self.headers.get("X-Traza-Node", "")
                gen = self.headers.get("X-Traza-Generation", "")
                prepare = self.headers.get("X-Traza-Prepare") == "1"
                if gen != bridge.generation:
                    self._send(409, b"stale_generation")
                    return False, False
                if prepare:
                    return True, True
                if node != bridge.active_node:
                    self._send(409, b"wrong_active_node")
                    return False, False
                return True, False

            def _key(self) -> str | None:
                if not self.path.startswith("/api/origin/"):
                    self._send(404, b"not_found")
                    return None
                return self.path[len("/api/origin/") :]

            def do_GET(self) -> None:
                key = self._key()
                if key is None:
                    return
                if key == "role":
                    if self.headers.get("Authorization", "") != f"Bearer {bridge.token}":
                        self._send(401, b"unauthorized")
                        return
                    payload = json.dumps(
                        {"active": bridge.active_node, "generation": bridge.generation}
                    ).encode("utf-8")
                    self._send(200, payload, {"Content-Type": "application/json"})
                    return
                ok, is_standby = self._auth()
                if not ok:
                    bridge.requests.append(("GET", key, 409))
                    return
                if is_standby and not (
                    key.startswith("release/v1/6cat/") or key.startswith("rollup/v1/")
                ):
                    bridge.requests.append(("GET", key, 409))
                    self._send(409, b"standby_forbidden")
                    return
                if not (_IMMUTABLE_RE.fullmatch(key) or _MUTABLE_RE.fullmatch(key)):
                    bridge.requests.append(("GET", key, 404))
                    self._send(404, b"disallowed_key")
                    return
                with bridge.lock:
                    found = bridge.objects.get(key)
                if found is None:
                    bridge.requests.append(("GET", key, 404))
                    self._send(404, b"missing")
                    return
                data, etag, content_type = found
                bridge.requests.append(("GET", key, 200))
                self._send(200, data, {"ETag": etag, "Content-Type": content_type})

            def do_PUT(self) -> None:
                key = self._key()
                if key is None:
                    return
                ok, is_standby = self._auth()
                if not ok:
                    bridge.requests.append(("PUT", key, 409))
                    return
                if is_standby:
                    bridge.requests.append(("PUT", key, 409))
                    self._send(409, b"standby_read_only")
                    return
                if bridge.fail_writes:
                    bridge.requests.append(("PUT", key, 503))
                    self._send(503, b"bridge_down")
                    return
                length_raw = self.headers.get("Content-Length")
                if not length_raw or not length_raw.isdigit():
                    self._send(411, b"length_required")
                    return
                body = self.rfile.read(int(length_raw))
                is_immutable = bool(_IMMUTABLE_RE.fullmatch(key))
                is_mutable = bool(_MUTABLE_RE.fullmatch(key))
                if not (is_immutable or is_mutable):
                    self._send(404, b"disallowed_key")
                    return
                blob_match = _BLOB_RE.fullmatch(key)
                if blob_match and hashlib.sha256(body).hexdigest() != blob_match.group(1):
                    self._send(400, b"sha256_mismatch")
                    return
                if_none_match = self.headers.get("If-None-Match")
                if_match = self.headers.get("If-Match")
                etag = f'"{hashlib.sha256(body).hexdigest()[:32]}"'
                content_type = self.headers.get("Content-Type", "application/octet-stream")
                with bridge.lock:
                    existing = bridge.objects.get(key)
                    if is_immutable:
                        if if_none_match != "*":
                            self._send(428, b"precondition_required")
                            return
                        if existing is not None:
                            bridge.requests.append(("PUT", key, 412))
                            self._send(412, b"already_exists")
                            return
                    else:
                        if if_none_match == "*":
                            if existing is not None:
                                bridge.requests.append(("PUT", key, 412))
                                self._send(412, b"already_exists")
                                return
                        elif if_match:
                            if existing is None or existing[1] != if_match:
                                bridge.requests.append(("PUT", key, 412))
                                self._send(412, b"etag_mismatch")
                                return
                        else:
                            self._send(428, b"precondition_required")
                            return
                    bridge.objects[key] = (body, etag, content_type)
                bridge.requests.append(("PUT", key, 200))
                self._send(200, b"", {"ETag": etag})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def base_url(self) -> str:
        host, port = self.server.server_address
        return f"http://{host}:{port}/api/origin"

    def promote(self, new_active: str, new_generation: str) -> None:
        with self.lock:
            self.active_node = new_active
            self.generation = new_generation

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def _fake_fetched(
    request: Any,
    payload: Any,
    work: Path,
    *,
    status_code: int = 200,
    now_dt: datetime | None = None,
) -> FetchedResponse:
    raw = (
        payload
        if isinstance(payload, bytes)
        else json.dumps(payload, separators=(",", ":")).encode("utf-8")
    )
    digest = hashlib.sha256(raw).hexdigest()
    spool = work / f"spool-{digest[:12]}-{abs(hash(request.idempotency_key)) % 10000}.json"
    spool.write_bytes(raw)
    dt = now_dt or datetime(2026, 12, 14, 10, 0, tzinfo=UTC)
    return FetchedResponse(
        request=request,
        observation=HttpObservation(
            request_url=request.url,
            final_url=request.url,
            status_code=status_code,
            retrieved_at=dt,
            duration_ms=5,
            selected_headers={"content-type": "application/json"},
            redirect_chain=[],
            content_signature=None,
        ),
        local_spool_path=spool,
        sha256=HashRef(hex_digest=digest),
        size_bytes=len(raw),
        detected_content_type="application/json",
        classification="expected_data",
        warning_codes=[],
    )


def _write_valid_directory_snapshot(
    db_path: Path, *, name: str = "ECOPETROL S.A.", observed_at: str = "2026-12-14T05:00:00+00:00"
) -> None:
    metadata = {
        "id": "6cat-2gcs",
        "assetType": "dataset",
        "licenseId": "CC_40_BY_SA",
        "rowsUpdatedAt": 1734100000,
        "viewLastModified": 1734100000,
        "columns": [
            {"fieldName": field, "dataTypeName": kind} for field, kind in dir_adapter.SCHEMA.items()
        ],
    }
    revision = dir_adapter.metadata_revision(metadata)
    page = dir_adapter.project_page(
        [
            {
                "source_row_id": "fixture-row-1",
                "nit": "899999068",
                "raz_n_social": name,
                "a_o_de_corte": "2026",
            }
        ],
        revision_id=revision["revision_id"],
        page_sha256="a" * 64,
    )
    manifest = {
        "version": dir_adapter.VERSION,
        "source_id": dir_adapter.SOURCE_ID,
        "revision_id": revision["revision_id"],
        "source_revision": revision,
        "status": "complete",
        "revision_rechecked": True,
        "terminal_empty_page": True,
        "expected_rows": 1,
        "fetched_rows": 1,
        "unique_source_rows": 1,
        "excluded_rows": 0,
        "exclusions": page["exclusions"],
        "source_bytes": 100,
        "observed_at": observed_at,
        "pages": [{"offset": 0, "rows": 1, "sha256": "a" * 64}],
    }
    CompanyDirectoryStore(db_path).replace_snapshot(page["observations"], manifest)


def test_socrata_app_token_isolation_and_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    token_file = tmp_path / "socrata-token"
    token_file.write_text("AppToken123456\n", encoding="utf-8")
    token_file.chmod(0o600)
    monkeypatch.setenv("CPDI_SOCRATA_APP_TOKEN_FILE", str(token_file))

    assert load_socrata_app_token() == "AppToken123456"
    assert socrata_request_headers("https://www.datos.gov.co/resource/6cat-2gcs.json") == {
        "X-App-Token": "AppToken123456"
    }
    assert socrata_request_headers("http://www.datos.gov.co/resource/6cat-2gcs.json") == {}
    assert (
        socrata_request_headers(
            "https://sanctionslistservice.ofac.treas.gov/api/PublicationPreview/exports/SDN.CSV"
        )
        == {}
    )
    sym = tmp_path / "symlink-token"
    sym.symlink_to(token_file)
    monkeypatch.setenv("CPDI_SOCRATA_APP_TOKEN_FILE", str(sym))
    with pytest.raises(ContractViolation):
        load_socrata_app_token()


def test_real_http_bridge_failover_warm_promotion_and_outbox_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercises real R2HttpTransport over HTTP including warm promotion, 409 fencing & outbox."""
    bridge = _WorkerOriginBridgeServer(
        "bridge-secret-token", active_node="thinker", generation="gen-1"
    )
    try:

        async def _run() -> None:
            token_file = tmp_path / "bridge-token"
            token_file.write_text("bridge-secret-token", encoding="utf-8")
            token_file.chmod(0o600)

            gen_file_a = tmp_path / "thinker-active-gen"
            gen_file_a.write_text("gen-1", encoding="utf-8")
            gen_file_a.chmod(0o600)

            monkeypatch.setenv("TRAZA_NODE", "thinker")
            monkeypatch.setenv("TRAZA_ACTIVE_GENERATION_FILE", str(gen_file_a))
            monkeypatch.delenv("TRAZA_PREPARE", raising=False)

            transport_a = R2HttpTransport(bridge.base_url, token_file=token_file)
            remote_a = RemoteEvidenceStore(
                transport_a,
                hmac_key=b"test-hmac-key-0123456789abcdef",
                outbox_path=tmp_path / "host-a" / "outbox.sqlite",
            )

            # Stale generation PUT is rejected by the Worker bridge with 409.
            stale_transport = R2HttpTransport(
                bridge.base_url, token_file=token_file, node="thinker", generation="gen-0"
            )
            assert (
                stale_transport.put_immutable(
                    "evidence/v1/buyer/blob/" + hashlib.sha256(b"hi").hexdigest(), b"hi"
                )
                is False
            )

            now_ts = [datetime(2026, 12, 14, 12, 0, tzinfo=UTC).timestamp()]
            scope = BuyerScope(
                stage="contracts", term="energia", year=2024, department="11", limit=5
            )
            fixture = json.loads(
                (
                    Path(__file__).parents[2]
                    / "fixtures/opportunities/contract-renewal-review.json"
                ).read_text(encoding="utf-8")
            )
            meta_payload = {
                "id": "jbjy-vk9h",
                "licenseId": "CC_40_BY_SA",
                "rowsUpdatedAt": 1734000000,
                "columns": [
                    {"fieldName": name, "dataTypeName": kind}
                    for name, kind in buyer_schema_for_stage("contracts").items()
                ],
            }
            mode: dict[str, Any] = {"rows": []}

            class FakeHttp:
                async def fetch(self, request, context, *, spool_dir=None):
                    del context
                    work = spool_dir or (tmp_path / "spool")
                    work.mkdir(parents=True, exist_ok=True)
                    payload = meta_payload if "/api/views/" in str(request.url) else mode["rows"]
                    return _fake_fetched(request, payload, work)

            host_a = OpportunityReads(
                tmp_path / "host-a" / "buyer",
                scratch_root=tmp_path / "host-a" / "scratch",
                now=lambda: now_ts[0],
                remote_store=remote_a,
            )
            monkeypatch.setattr(host_a, "_transport", lambda: FakeHttp())

            # Simulate transient R2 outage: Host A retains locally and enqueues outbox.
            bridge.fail_writes = True
            first = await host_a.read(scope)
            assert first["cache_state"] == "fetched"
            assert remote_a.pending_publication_count() == 1
            snapshot_id = first["snapshot"]["snapshot_id"]

            # R2 recovers; draining outbox publishes durably and clears pending ledger.
            bridge.fail_writes = False
            flushed = remote_a.drain_outbox("buyer", host_a.store)
            assert flushed == 1
            assert remote_a.pending_publication_count() == 0

            # Contract proof published via real HTTP bridge.
            mode["rows"] = [fixture["raw_row"]]
            identity = ContractIdentity.model_validate(fixture["proof"]["identity"])
            proof = await ContractRevalidationReads(host_a).read(identity)
            proof_id = proof["proof_id"]

            # Simulate warm promotion from thinker (gen-1) -> pegasus (gen-2)!
            bridge.promote("pegasus", "gen-2")
            gen_file_b = tmp_path / "pegasus-active-gen"
            gen_file_b.write_text("gen-2", encoding="utf-8")
            gen_file_b.chmod(0o600)
            monkeypatch.setenv("TRAZA_NODE", "pegasus")
            monkeypatch.setenv("TRAZA_ACTIVE_GENERATION_FILE", str(gen_file_b))
            monkeypatch.delenv("TRAZA_PREPARE", raising=False)

            transport_b = R2HttpTransport(bridge.base_url, token_file=token_file)
            remote_b = RemoteEvidenceStore(transport_b, hmac_key=b"test-hmac-key-0123456789abcdef")

            # Host B (empty disk after failover) hydrates buyer search & contract proof over HTTP.
            host_b = OpportunityReads(
                tmp_path / "host-b" / "buyer",
                scratch_root=tmp_path / "host-b" / "scratch",
                now=lambda: now_ts[0] + 60,
                remote_store=remote_b,
            )
            monkeypatch.setattr(
                host_b,
                "_transport",
                lambda: pytest.fail("Promoted Host B must hydrate from R2 over HTTP"),
            )
            reused = await host_b.read(scope)
            assert reused["cache_state"] == "reused"
            assert reused["snapshot"]["snapshot_id"] == snapshot_id
            assert ContractRevalidationReads(host_b).resolve(proof_id)["proof_id"] == proof_id

        asyncio.run(_run())
    finally:
        bridge.close()


def test_interrupted_hydration_never_orphans_root_and_repairs_partial_bundles(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _run() -> None:
        transport = LocalR2Transport(tmp_path / "r2")
        remote = RemoteEvidenceStore(transport, hmac_key=b"test-hmac-key-0123456789abcdef")
        now_ts = [datetime(2026, 12, 14, 12, 0, tzinfo=UTC).timestamp()]
        scope = BuyerScope(stage="contracts", term="agua", year=2024, department="11", limit=5)

        meta_payload = {
            "id": "jbjy-vk9h",
            "licenseId": "CC_40_BY_SA",
            "rowsUpdatedAt": 1734000000,
            "columns": [
                {"fieldName": name, "dataTypeName": kind}
                for name, kind in buyer_schema_for_stage("contracts").items()
            ],
        }

        class FakeHttp:
            async def fetch(self, request, context, *, spool_dir=None):
                del context
                work = spool_dir or (tmp_path / "spool")
                work.mkdir(parents=True, exist_ok=True)
                payload = meta_payload if "/api/views/" in str(request.url) else []
                return _fake_fetched(request, payload, work)

        host_a = OpportunityReads(
            tmp_path / "host-a" / "buyer",
            scratch_root=tmp_path / "host-a" / "scratch",
            now=lambda: now_ts[0],
            remote_store=remote,
        )
        monkeypatch.setattr(host_a, "_transport", lambda: FakeHttp())
        first = await host_a.read(scope)
        snapshot_id = first["snapshot"]["snapshot_id"]

        # Corrupt one companion blob in R2 so hydration fails mid-bundle.
        blob_files = sorted((tmp_path / "r2" / "evidence" / "v1" / "buyer" / "blob").iterdir())
        assert len(blob_files) == 3
        saved_blob = (blob_files[0], blob_files[0].read_bytes())
        blob_files[0].unlink()

        host_b = OpportunityReads(
            tmp_path / "host-b" / "buyer",
            scratch_root=tmp_path / "host-b" / "scratch",
            now=lambda: now_ts[0] + 30,
            remote_store=remote,
        )
        assert (
            remote.hydrate_by_id("buyer", snapshot_id, host_b.store, scratch_dir=host_b.scratch)
            is None
        )
        # Zero files installed on Host B (root MUST NOT be left dangling!).
        installed_b = list((tmp_path / "host-b" / "buyer" / "objects").rglob("*.json"))
        assert installed_b == []

        # Restore blob in R2; now corrupt Host A locally by deleting provenance companion while
        # leaving the root snapshot on disk -> resolve() must self-repair from R2!
        saved_blob[0].write_bytes(saved_blob[1])
        prov_files = list(
            (tmp_path / "host-a" / "buyer" / "objects").rglob(f"provenance/{snapshot_id}/*.json")
        )
        assert len(prov_files) == 1
        prov_files[0].unlink()
        repaired = host_a.resolve(snapshot_id)
        assert repaired["snapshot_id"] == snapshot_id

    asyncio.run(_run())


def test_monotonic_cache_freshness_and_cross_host_buyer_revision_invalidation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _run() -> None:
        transport = LocalR2Transport(tmp_path / "r2")
        remote = RemoteEvidenceStore(transport, hmac_key=b"test-hmac-key-0123456789abcdef")

        # 1. Local SQLite PublicReadCache never moves backwards in freshness.
        cache = PublicReadCache(tmp_path / "mono.sqlite")
        ref_new = ObjectRef(
            bucket="b",
            key=ObjectKey("k/new.json"),
            sha256=HashRef(hex_digest="a" * 64),
            size_bytes=10,
            content_type="application/json",
        )
        ref_old = ObjectRef(
            bucket="b",
            key=ObjectKey("k/old.json"),
            sha256=HashRef(hex_digest="b" * 64),
            size_bytes=10,
            content_type="application/json",
        )
        cache.hydrate("key-1", 2000.0, ref_new)
        cache.hydrate("key-1", 1000.0, ref_old)
        found = cache.lookup("key-1")
        assert found is not None and found[0] == 2000.0
        assert "new.json" in found[1]

        # 2. Buyer revision invalidation prevents Host B from resurrecting obsolete R2 first page.
        now_ts = [datetime(2026, 12, 14, 12, 0, tzinfo=UTC).timestamp()]
        fixture = json.loads(
            (
                Path(__file__).parents[2] / "fixtures/opportunities/contract-renewal-review.json"
            ).read_text(encoding="utf-8")
        )
        row_a = {k: v for k, v in fixture["raw_row"].items() if k != "source_updated_at"}
        row_b = dict(
            row_a,
            source_row_id="row-second-sentinel",
            id_contrato="CO1.PCCNTR.9999999",
            fecha_de_firma="2025-01-15T00:00:00",
        )
        scope_p1 = BuyerScope(stage="contracts", term="aseo", year=2025, department="05", limit=1)
        rev_state = {"rev": 1734000000}

        def make_meta(rev: int) -> dict[str, Any]:
            return {
                "id": "jbjy-vk9h",
                "licenseId": "CC_40_BY_SA",
                "rowsUpdatedAt": rev,
                "columns": [
                    {"fieldName": name, "dataTypeName": kind}
                    for name, kind in buyer_schema_for_stage("contracts").items()
                ],
            }

        host_a_fetches = {"count": 0}

        class HostAHttp:
            async def fetch(self, request, context, *, spool_dir=None):
                del context
                host_a_fetches["count"] += 1
                work = spool_dir or (tmp_path / "spool-a")
                work.mkdir(parents=True, exist_ok=True)
                if "/api/views/" in str(request.url):
                    return _fake_fetched(request, make_meta(rev_state["rev"]), work)
                return _fake_fetched(request, [row_a, row_b], work)

        host_a = OpportunityReads(
            tmp_path / "host-a" / "buyer",
            scratch_root=tmp_path / "host-a" / "scratch",
            now=lambda: now_ts[0],
            remote_store=remote,
        )
        monkeypatch.setattr(host_a, "_transport", lambda: HostAHttp())

        page1 = await host_a.read(scope_p1)
        assert page1["snapshot"]["truncated"] is True
        old_rev = page1["snapshot"]["source_revision"]

        # Upstream revision advances; page 2 triggers BUYER_SOURCE_CHANGED and invalidates R2 head.
        rev_state["rev"] = 1734099999
        now_ts[0] += 10
        scope_p2 = scope_p1.model_copy(update={"page": 2, "revision": old_rev})
        with pytest.raises(ContractViolation) as err:
            await host_a.read(scope_p2)
        assert err.value.to_error_detail().code == "BUYER_SOURCE_CHANGED"

        # Host B (empty disk) MUST NOT resurrect obsolete old_rev from R2; must fetch new rev!
        host_b_fetches = {"count": 0}

        class HostBHttp:
            async def fetch(self, request, context, *, spool_dir=None):
                del context
                host_b_fetches["count"] += 1
                work = spool_dir or (tmp_path / "spool-b")
                work.mkdir(parents=True, exist_ok=True)
                if "/api/views/" in str(request.url):
                    return _fake_fetched(request, make_meta(1734099999), work)
                return _fake_fetched(request, [row_a], work)

        host_b = OpportunityReads(
            tmp_path / "host-b" / "buyer",
            scratch_root=tmp_path / "host-b" / "scratch",
            now=lambda: now_ts[0] + 20,
            remote_store=remote,
        )
        monkeypatch.setattr(host_b, "_transport", lambda: HostBHttp())
        fresh = await host_b.read(scope_p1)
        assert fresh["cache_state"] == "fetched"
        assert host_b_fetches["count"] == 3
        assert fresh["snapshot"]["source_revision"] != old_rev

    asyncio.run(_run())


def test_legacy_contract_provenance_v1_requires_explicit_revalidation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """v2 contract proofs verify normally; legacy v1 without licenseId fails with explicit code."""

    async def _run() -> None:
        now_ts = datetime(2026, 12, 14, 12, 0, tzinfo=UTC).timestamp()
        fixture = json.loads(
            (
                Path(__file__).parents[2] / "fixtures/opportunities/contract-renewal-review.json"
            ).read_text(encoding="utf-8")
        )
        meta_payload = {
            "id": "jbjy-vk9h",
            "licenseId": "CC_40_BY_SA",
            "rowsUpdatedAt": 1734000000,
            "columns": [
                {"fieldName": name, "dataTypeName": kind}
                for name, kind in buyer_schema_for_stage("contracts").items()
            ],
        }

        class FakeHttp:
            async def fetch(self, request, context, *, spool_dir=None):
                del context
                work = spool_dir or (tmp_path / "spool")
                work.mkdir(parents=True, exist_ok=True)
                payload = (
                    meta_payload if "/api/views/" in str(request.url) else [fixture["raw_row"]]
                )
                return _fake_fetched(request, payload, work)

        owner = OpportunityReads(
            tmp_path / "buyer", scratch_root=tmp_path / "scratch", now=lambda: now_ts
        )
        monkeypatch.setattr(owner, "_transport", lambda: FakeHttp())
        contracts = ContractRevalidationReads(owner)
        identity = ContractIdentity.model_validate(fixture["proof"]["identity"])
        proof = await contracts.read(identity)
        proof_id = proof["proof_id"]

        # Rewrite stored provenance to legacy v1 without licenseId (recomputing content filename).
        prov_matches = list(
            (tmp_path / "buyer" / "objects").rglob(f"contract-provenance/{proof_id}/*.json")
        )
        assert len(prov_matches) == 1
        orig_file = prov_matches[0]
        prov_dir = orig_file.parent
        bundle = json.loads(orig_file.read_text("utf-8"))
        assert bundle["version"] == "contract-provenance/2"
        bundle["version"] = "contract-provenance/1"
        bundle["metadata_before"].pop("licenseId", None)
        bundle["metadata_after"].pop("licenseId", None)
        legacy_bytes = canonical_json_dumps(bundle).encode("utf-8")
        orig_file.unlink()
        legacy_path = prov_dir / f"{hashlib.sha256(legacy_bytes).hexdigest()}.json"
        legacy_path.write_bytes(legacy_bytes)

        with pytest.raises(IntegrityFailure) as err:
            contracts.resolve(proof_id)
        assert err.value.to_error_detail().code == "BUYER_CONTRACT_PROOF_LEGACY_UNLICENSED"

    asyncio.run(_run())


def test_procurement_coalescing_r2_failover_and_nit_privacy(tmp_path: Path) -> None:
    async def _run() -> None:
        transport = LocalR2Transport(tmp_path / "r2")
        remote = RemoteEvidenceStore(transport, hmac_key=b"test-hmac-key-0123456789abcdef")
        now_ts = [datetime(2026, 12, 14, 12, 0, tzinfo=UTC).timestamp()]

        secret_nit = "899999068"
        candidate = {
            "candidate_id": "company-candidate-" + "a" * 64,
            "identifier_scheme": "NIT_CO_BASE",
            "identifier_masked": "******068",
            "nit_base": secret_nit,
            "source_ids": ["www.datos.gov.co:6cat-2gcs"],
            "revision_id": "b" * 64,
            "observed_at": "2026-12-14T05:00:00+00:00",
            "literal_name_conflict": False,
        }

        reg_meta = {
            "id": "qmzu-gj57",
            "licenseId": "CC_40_BY_SA",
            "rowsUpdatedAt": 1734000000,
            "columns": [
                {"fieldName": name, "dataTypeName": kind}
                for name, kind in COMPANY_PROCUREMENT_SCHEMA[PROVIDER_REGISTRY_SOURCE].items()
            ],
        }
        contracts_meta = {
            "id": "jbjy-vk9h",
            "licenseId": "CC_40_BY_SA",
            "rowsUpdatedAt": 1734000000,
            "columns": [
                {"fieldName": name, "dataTypeName": kind}
                for name, kind in COMPANY_PROCUREMENT_SCHEMA[CONTRACTS_SOURCE].items()
            ],
        }

        calls = {"registry": 0}

        async def fake_fetcher(request, context, work):
            del context
            url = str(request.url)
            await asyncio.sleep(0.02)
            if url == REGISTRY_METADATA_URL:
                return _fake_fetched(request, reg_meta, work)
            if url == CONTRACTS_METADATA_URL:
                return _fake_fetched(request, contracts_meta, work)
            if url == REGISTRY_URL:
                calls["registry"] += 1
                return _fake_fetched(request, [], work)
            if url == CONTRACTS_URL:
                return _fake_fetched(request, [], work)
            raise AssertionError(f"Unexpected URL: {url}")

        host_a = OrganizationReads(
            tmp_path / "host-a" / "orgs",
            fetcher=fake_fetcher,
            now=lambda: now_ts[0],
            remote_store=remote,
        )

        res1, res2 = await asyncio.gather(
            host_a.procurement(candidate, 2024),
            host_a.procurement(candidate, 2024),
        )
        assert calls["registry"] == 1
        assert {res1["cache_status"], res2["cache_status"]} == {"fetched", "reused"}

        for stored_file in (tmp_path / "r2").rglob("*"):
            if stored_file.is_file():
                assert secret_nit not in str(stored_file)
                assert secret_nit.encode("utf-8") not in stored_file.read_bytes()

        async def fail_fetcher(request, context, work):
            raise AssertionError("Host B must not call upstream Socrata on R2 cache hit")

        host_b = OrganizationReads(
            tmp_path / "host-b" / "orgs",
            fetcher=fail_fetcher,
            now=lambda: now_ts[0] + 300,
            remote_store=remote,
        )
        reused = await host_b.procurement(candidate, 2024)
        assert reused["cache_status"] == "reused"
        assert reused["directory_identity"]["identifier_masked"] == "******068"

    asyncio.run(_run())


def test_decision_coalescing_r2_failover_and_429_stale_fallback(tmp_path: Path) -> None:
    async def _run() -> None:
        transport = LocalR2Transport(tmp_path / "r2")
        remote = RemoteEvidenceStore(transport, hmac_key=b"test-hmac-key-0123456789abcdef")
        now_ts = [datetime(2026, 12, 14, 12, 0, tzinfo=UTC).timestamp()]

        calls = {"count": 0}

        async def ok_fetcher(request, context, work):
            del context
            calls["count"] += 1
            await asyncio.sleep(0.02)
            rows = [
                {
                    "category": "Suministro",
                    "records": "12",
                    "contracts": "12",
                    "value_cop": "150000000",
                    "value_count": "12",
                }
            ]
            return _fake_fetched(request, rows, work)

        host_a = DecisionReads(
            tmp_path / "host-a" / "decisions",
            fetcher=ok_fetcher,
            now=lambda: now_ts[0],
            remote_store=remote,
        )
        r1, r2 = await asyncio.gather(
            host_a.read("public-contracts", "11", 2024),
            host_a.read("public-contracts", "11", 2024),
        )
        assert calls["count"] == 2
        assert {r1["cache_status"], r2["cache_status"]} == {"fetched", "reused"}

        async def rate_limited_fetcher(request, context, work):
            del request, context, work
            raise RateLimited("Upstream 429", code="RATE_LIMITED")

        host_b = DecisionReads(
            tmp_path / "host-b" / "decisions",
            fetcher=rate_limited_fetcher,
            now=lambda: now_ts[0] + 120,
            remote_store=remote,
        )
        warm = await host_b.read("public-contracts", "11", 2024)
        assert warm["cache_status"] == "reused"

        now_ts[0] += 7 * 3600
        stale = await host_b.read("public-contracts", "11", 2024)
        assert stale["cache_status"] == "stale"
        assert stale["upstream_error"] == "RATE_LIMITED"

        host_c = DecisionReads(
            tmp_path / "host-c" / "decisions",
            now=lambda: now_ts[0],
            remote_store=remote,
        )
        selector = DepartmentBriefSelection(
            recipe_id="public-contracts",
            label="Contratación pública",
            department="11",
            year=2024,
            run_id=r1["run_id"],
            retained_result_sha256=r1["retained_result_sha256"],
        )
        snap = host_c.retained_snapshot(selector)
        assert snap.selector.retained_result_sha256 == r1["retained_result_sha256"]

    asyncio.run(_run())


def test_directory_release_full_validation_lock_coordination_and_no_downgrade(
    tmp_path: Path,
) -> None:
    dir_auth_header = "dir-test-bridge-secret"
    bridge = _WorkerOriginBridgeServer(dir_auth_header, active_node="thinker", generation="gen-1")
    try:
        active_transport = R2HttpTransport(
            bridge.base_url,
            token=dir_auth_header,
            node="thinker",
            generation="gen-1",
            preparing=False,
        )
        standby_transport = R2HttpTransport(
            bridge.base_url,
            token=dir_auth_header,
            node="pegasus",
            generation="gen-1",
            preparing=True,
        )

        src_dir = tmp_path / "thinker-dir"
        src_dir.mkdir(mode=0o700)
        _write_valid_directory_snapshot(
            src_dir / "directory.sqlite",
            name="ECOPETROL S.A.",
            observed_at="2026-12-10T05:00:00+00:00",
        )

        published = publish_directory_release(src_dir, active_transport, refresh=False)
        assert published["candidate_count"] == 1

        # Standby hydrates over real HTTP (X-Traza-Prepare: 1) and passes full inspect().
        standby_dir = tmp_path / "pegasus-dir"
        hydrated = hydrate_directory_release(standby_dir, standby_transport)
        assert hydrated["status"] == "hydrated"
        assert hydrated["candidate_count"] == 1
        assert (standby_dir / "directory.sqlite").is_file()

        second = hydrate_directory_release(standby_dir, standby_transport)
        assert second["status"] == "up_to_date"

        # Holding refresh.lock blocks concurrent installation with DIRECTORY_REFRESH_BUSY.
        newer_dir = tmp_path / "newer-standby"
        newer_dir.mkdir(mode=0o700)
        fd = os.open(newer_dir / "refresh.lock", os.O_CREAT | os.O_RDWR, 0o600)
        with os.fdopen(fd, "a") as held:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with pytest.raises(RateLimited) as busy:
                hydrate_directory_release(newer_dir, standby_transport)
            assert busy.value.to_error_detail().code == "DIRECTORY_REFRESH_BUSY"
            fcntl.flock(held, fcntl.LOCK_UN)

        # A newer local directory snapshot must NOT be downgraded by an older R2 release.
        _write_valid_directory_snapshot(
            newer_dir / "directory.sqlite",
            name="ECOPETROL S.A. NUEVA",
            observed_at="2026-12-14T05:00:00+00:00",
        )
        refused = hydrate_directory_release(newer_dir, standby_transport)
        assert refused["status"] == "local_newer"
    finally:
        bridge.close()


def test_selective_parquet_rollups_schema_isolation_and_decision_reader(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verifies both live-verified recipes, license gate, per-recipe failure isolation & reader."""

    async def _run() -> None:
        # Assert plans recipe uses real 9sue-ezhx columns (never invalid legacy names).
        plans = ROLLUP_RECIPES["secop2-plans-by-modality-year"]
        assert "annio" in plans.select_clause
        assert "valor_total_esperado" in plans.select_clause
        assert "departamento_entidad" not in plans.select_clause
        assert "valor_total_paa" not in plans.select_clause

        transport = LocalR2Transport(tmp_path / "r2")

        async def fake_rollup_fetcher(request, context, work):
            del context
            url = str(request.url)
            if "/api/views/9sue-ezhx.json" in url:
                return _fake_fetched(
                    request,
                    {"id": "9sue-ezhx", "licenseId": "CC_40_BY_SA", "rowsUpdatedAt": 1734111111},
                    work,
                )
            if "/api/views/jbjy-vk9h.json" in url:
                return _fake_fetched(
                    request,
                    {"id": "jbjy-vk9h", "licenseId": "CC_40_BY_SA", "rowsUpdatedAt": 1734222222},
                    work,
                )
            if "/api/views/p6dx-8zbt.json" in url:
                return _fake_fetched(
                    request,
                    {"id": "p6dx-8zbt", "licenseId": "CC_40_BY_SA", "rowsUpdatedAt": 1734333333},
                    work,
                )
            where = dict(request.query).get("$where", "")
            if ">= '2025-" not in where and "= 2025" not in where:
                return _fake_fetched(request, [], work)
            if "/resource/9sue-ezhx.json" in url:
                return _fake_fetched(
                    request,
                    [
                        {
                            "year_raw": "2025",
                            "dimension_label": "LICITACION PUBLICA",
                            "record_count": "420",
                            "total_value_cop": "98000000000",
                        }
                    ],
                    work,
                )
            return _fake_fetched(
                request,
                [
                    {
                        "year_raw": "2025",
                        "dimension_label": "ANTIOQUIA",
                        "sub_dimension": "CONTRATACION DIRECTA",
                        "record_count": "1250",
                        "total_value_cop": "410000000000",
                    }
                ],
                work,
            )

        all_rids = (
            "secop2-plans-by-modality-year",
            "secop2-contracts-by-dept-year",
            "secop2-processes-by-dept-year",
        )
        for rid in all_rids:
            pub = await build_and_publish_rollup(
                rid,
                transport,
                local_root=tmp_path / "thinker-rollups",
                fetcher=fake_rollup_fetcher,
            )
            assert pub["status"] == "published"
            again = await build_and_publish_rollup(rid, transport, fetcher=fake_rollup_fetcher)
            assert again["status"] == "unchanged"

        # Standby hydrates and queries via DecisionReads' wired SelectiveRollupReader.
        standby_root = tmp_path / "pegasus-rollups"
        for rid in all_rids:
            assert hydrate_rollup(rid, standby_root, transport)["status"] == "hydrated"

        reader = SelectiveRollupReader(standby_root)
        decisions = DecisionReads(tmp_path / "decisions", rollup_reader=reader)
        status = decisions.rollup_status()
        for rid in all_rids:
            assert status[rid]["status"] == "available"

        contracts_res = decisions.read_rollup(
            "secop2-contracts-by-dept-year", year=2025, department_name="ANTIOQUIA"
        )
        assert contracts_res["rows"][0]["record_count"] == 1250
        assert contracts_res["dimension_kind"] == "department"

        plans_res = decisions.read_rollup(
            "secop2-plans-by-modality-year", year=2025, dimension_label="LICITACION PUBLICA"
        )
        assert plans_res["rows"][0]["record_count"] == 420
        assert plans_res["dimension_kind"] == "modality"

    asyncio.run(_run())

    # CLI isolates per-recipe failures so healthy recipes still publish cleanly!
    import ops.runtime.selective_rollups as rollups_mod

    transport = LocalR2Transport(tmp_path / "r2-cli")
    published_ids: list[str] = []

    async def partial_fail_publish(rid, _transport, *, local_root=None, fetcher=None):
        del _transport, local_root, fetcher
        if rid == "secop2-plans-by-modality-year":
            raise ContractViolation("Simulated plans failure", code="SIMULATED_PLANS_ERR")
        published_ids.append(rid)
        return {"status": "published", "recipe_id": rid}

    monkeypatch.setattr(rollups_mod, "_transport_from_env", lambda: transport)
    monkeypatch.setattr(rollups_mod, "build_and_publish_rollup", partial_fail_publish)
    exit_code = rollups_cli_main(["publish", "--recipe", "all", "--root", str(tmp_path / "cli")])
    assert exit_code == 1
    assert set(published_ids) == {
        "secop2-contracts-by-dept-year",
        "secop2-processes-by-dept-year",
    }
