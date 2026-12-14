"""End-to-end verification of P1-P4 hyper-optimized R2 evidence, caching, releases, and rollups."""

from __future__ import annotations

import asyncio
import hashlib
import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from ops.runtime.contract_reads import ContractRevalidationReads
from ops.runtime.decision_reads import DecisionReads
from ops.runtime.directory_release import hydrate_directory_release, publish_directory_release
from ops.runtime.opportunity_reads import OpportunityReads
from ops.runtime.organization_reads import OrganizationReads
from ops.runtime.r2_evidence_store import LocalR2Transport, RemoteEvidenceStore
from ops.runtime.selective_rollups import (
    SelectiveRollupReader,
    build_and_publish_rollup,
    hydrate_rollup,
)
from ops.runtime.socrata_auth import load_socrata_app_token, socrata_request_headers

from cpdi_catalog_state.company_directory import SCHEMA as DIR_SCHEMA
from cpdi_contracts import (
    ContractViolation,
    HashRef,
    HttpObservation,
    RateLimited,
    canonical_json_dumps,
)
from cpdi_contracts.opportunities import BuyerScope
from cpdi_contracts.renewal_reviews import ContractIdentity
from cpdi_contracts.territory_briefs import DepartmentBriefSelection
from cpdi_ingest import FetchedResponse
from cpdi_source_socrata import buyer_schema_for_stage
from cpdi_source_socrata.company_procurement import (
    COMPANY_PROCUREMENT_SCHEMA,
    CONTRACTS_METADATA_URL,
    CONTRACTS_SOURCE,
    CONTRACTS_URL,
    PROVIDER_REGISTRY_SOURCE,
    REGISTRY_METADATA_URL,
    REGISTRY_URL,
)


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


def test_socrata_app_token_isolation_and_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    token_file = tmp_path / "socrata-token"
    token_file.write_text("AppToken123456\n", encoding="utf-8")
    token_file.chmod(0o600)
    monkeypatch.setenv("CPDI_SOCRATA_APP_TOKEN_FILE", str(token_file))

    assert load_socrata_app_token() == "AppToken123456"
    # Sent ONLY to approved HTTPS www.datos.gov.co.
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
    # Symlink token paths are rejected.
    sym = tmp_path / "symlink-token"
    sym.symlink_to(token_file)
    monkeypatch.setenv("CPDI_SOCRATA_APP_TOKEN_FILE", str(sym))
    with pytest.raises(ContractViolation):
        load_socrata_app_token()


def test_buyer_and_contract_evidence_survive_failover_via_r2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _run() -> None:
        transport = LocalR2Transport(tmp_path / "r2")
        remote = RemoteEvidenceStore(transport, hmac_key=b"test-hmac-key-0123456789abcdef")

        now_ts = [datetime(2026, 12, 14, 12, 0, tzinfo=UTC).timestamp()]
        scope = BuyerScope(stage="contracts", term="energia", year=2024, department="11", limit=5)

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
        rows_payload: list[dict[str, Any]] = []

        fetches = {"count": 0}
        mode = {"rows": rows_payload}

        class FakeHttp:
            async def fetch(self, request, context, *, spool_dir=None):
                del context
                fetches["count"] += 1
                work = spool_dir or (tmp_path / "spool")
                work.mkdir(parents=True, exist_ok=True)
                payload = meta_payload if "/api/views/" in str(request.url) else mode["rows"]
                return _fake_fetched(request, payload, work)

        host_a = OpportunityReads(
            tmp_path / "host-a" / "buyer",
            scratch_root=tmp_path / "host-a" / "scratch",
            now=lambda: now_ts[0],
            remote_store=remote,
        )
        monkeypatch.setattr(host_a, "_transport", lambda: FakeHttp())

        first = await host_a.read(scope)
        assert first["cache_state"] == "fetched"
        assert fetches["count"] == 3
        snapshot_id = first["snapshot"]["snapshot_id"]

        # Host B simulates a clean standby after failover (empty disk, empty SQLite).
        host_b = OpportunityReads(
            tmp_path / "host-b" / "buyer",
            scratch_root=tmp_path / "host-b" / "scratch",
            now=lambda: now_ts[0] + 60,
            remote_store=remote,
        )
        monkeypatch.setattr(
            host_b,
            "_transport",
            lambda: pytest.fail("Host B must hydrate from R2 without upstream fetch"),
        )
        reused = await host_b.read(scope)
        assert reused["cache_state"] == "reused"
        assert reused["snapshot"]["snapshot_id"] == snapshot_id

        # Host C resolves saved snapshot by ID directly from R2.
        host_c = OpportunityReads(
            tmp_path / "host-c" / "buyer",
            scratch_root=tmp_path / "host-c" / "scratch",
            now=lambda: now_ts[0] + 120,
            remote_store=remote,
        )
        resolved = host_c.resolve(snapshot_id)
        assert resolved["snapshot_id"] == snapshot_id

        # Contract proof survives failover via R2 ID resolution.
        mode["rows"] = [fixture["raw_row"]]
        identity = ContractIdentity.model_validate(fixture["proof"]["identity"])
        proof = await ContractRevalidationReads(host_a).read(identity)
        proof_id = proof["proof_id"]
        resolved_proof = ContractRevalidationReads(host_c).resolve(proof_id)
        assert resolved_proof["proof_id"] == proof_id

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

        # Two concurrent requests for the same company coalesce into a single fill!
        res1, res2 = await asyncio.gather(
            host_a.procurement(candidate, 2024),
            host_a.procurement(candidate, 2024),
        )
        assert calls["registry"] == 1
        assert {res1["cache_status"], res2["cache_status"]} == {"fetched", "reused"}

        # Verify raw NIT never appears in ANY R2 key or stored object!
        for stored_file in (tmp_path / "r2").rglob("*"):
            if stored_file.is_file():
                assert secret_nit not in str(stored_file)
                assert secret_nit.encode("utf-8") not in stored_file.read_bytes()

        # Host B (empty disk) hydrates procurement projection directly from R2.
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
        # Two periods fetched once (not four calls) because concurrent reads coalesced.
        assert calls["count"] == 2
        assert {r1["cache_status"], r2["cache_status"]} == {"fetched", "reused"}

        # Host B (empty disk) hydrates fresh decision within 6h TTL.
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

        # After 7h (> 6h TTL, < 48h STALE_LIMIT), a 429 returns explicit stale fallback!
        now_ts[0] += 7 * 3600
        stale = await host_b.read("public-contracts", "11", 2024)
        assert stale["cache_status"] == "stale"
        assert stale["upstream_error"] == "RATE_LIMITED"

        # Host C resolves retained_snapshot by ID directly from R2.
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


def test_directory_release_publish_and_standby_hydration(tmp_path: Path) -> None:
    transport = LocalR2Transport(tmp_path / "r2")
    src_dir = tmp_path / "thinker-dir"
    src_dir.mkdir(mode=0o700)
    db_path = src_dir / "directory.sqlite"
    with closing(sqlite3.connect(db_path)) as conn:
        for stmt in DIR_SCHEMA:
            conn.execute(stmt)
        conn.execute(
            "INSERT INTO directory_snapshot (singleton, manifest) VALUES (1, ?)",
            (
                canonical_json_dumps(
                    {
                        "revision_id": "c" * 64,
                        "observed_at": "2026-12-14T05:00:00+00:00",
                    }
                ),
            ),
        )
        conn.execute(
            "INSERT INTO directory_candidate VALUES (?, ?, ?, ?, ?)",
            ("company-candidate-" + "1" * 64, "ECOPETROL S.A.", "ecopetrol s a", "899999068", "1"),
        )
        conn.commit()

    published = publish_directory_release(src_dir, transport, refresh=False)
    assert published["candidate_count"] == 1

    standby_dir = tmp_path / "pegasus-dir"
    hydrated = hydrate_directory_release(standby_dir, transport)
    assert hydrated["status"] == "hydrated"
    assert hydrated["candidate_count"] == 1
    assert (standby_dir / "directory.sqlite").is_file()

    # Second hydration is a fast no-op.
    second = hydrate_directory_release(standby_dir, transport)
    assert second["status"] == "up_to_date"


def test_selective_parquet_rollup_publish_unchanged_and_query(tmp_path: Path) -> None:
    async def _run() -> None:
        transport = LocalR2Transport(tmp_path / "r2")

        async def fake_rollup_fetcher(request, context, work):
            del context
            if "/api/views/" in str(request.url):
                return _fake_fetched(
                    request, {"id": "9sue-ezhx", "rowsUpdatedAt": 1734111111}, work
                )
            return _fake_fetched(
                request,
                [
                    {
                        "year_raw": "2025",
                        "department_name": "ANTIOQUIA",
                        "record_count": "420",
                        "buyer_count": "55",
                        "total_value_cop": "98000000000",
                    },
                    {
                        "year_raw": "2025",
                        "department_name": "BOGOTA D.C.",
                        "record_count": "1250",
                        "buyer_count": "140",
                        "total_value_cop": "410000000000",
                    },
                ],
                work,
            )

        pub = await build_and_publish_rollup(
            "secop2-plans-by-dept-year",
            transport,
            local_root=tmp_path / "thinker-rollups",
            fetcher=fake_rollup_fetcher,
        )
        assert pub["status"] == "published"
        assert pub["row_count"] == 2
        assert pub["source_revision"] == "r1734111111"

        # Unchanged upstream revision skips rebuild cleanly.
        again = await build_and_publish_rollup(
            "secop2-plans-by-dept-year",
            transport,
            fetcher=fake_rollup_fetcher,
        )
        assert again["status"] == "unchanged"

        # Standby hydrates and queries the verified zstd Parquet partition.
        standby_root = tmp_path / "pegasus-rollups"
        hyd = hydrate_rollup("secop2-plans-by-dept-year", standby_root, transport)
        assert hyd["status"] == "hydrated"
        reader = SelectiveRollupReader(standby_root)
        result = reader.read("secop2-plans-by-dept-year", year=2025, department_name="ANTIOQUIA")
        assert len(result["rows"]) == 1
        assert result["rows"][0]["record_count"] == 420
        assert result["source_revision"] == "r1734111111"

    asyncio.run(_run())
