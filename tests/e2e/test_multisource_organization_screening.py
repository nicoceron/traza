"""Bounded OFAC/UN runtime acceptance using synthetic, organization-only inputs."""

import asyncio
import csv
import hashlib
import io
import json
import sqlite3
from collections import Counter
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime
from xml.sax.saxutils import escape

import pytest
from apps.api.tests.conftest import api_bundle as api_bundle
from ops.runtime import organization_reads as runtime
from pydantic import ValidationError
from tests.e2e.asgi_client import ASGIClient as TestClient

from cpdi_api import OrganizationScreening, create_app
from cpdi_contracts import (
    ContractViolation,
    CreateApiClientRequest,
    DependencyUnavailable,
    HashRef,
    HttpObservation,
    MutationContext,
)
from cpdi_ingest import FetchedResponse

STAMP = datetime(2026, 9, 7, tzinfo=UTC)
UN_URL = runtime.UN_CONSOLIDATED_URL


def csv_body(rows):
    stream = io.StringIO()
    csv.writer(stream).writerows(rows)
    return stream.getvalue().encode()


def un_body(name="Synthetic Corp", *, count=1, extra_aliases=0):
    entities = []
    unqualified = (
        f"<ENTITY_ALIAS><QUALITY>A.k.a.</QUALITY><ALIAS_NAME>{escape(name)}</ALIAS_NAME>"
        "</ENTITY_ALIAS>"
    ) * extra_aliases
    for number in range(count):
        entities.append(f"""<ENTITY><DATAID>{number + 1}</DATAID><VERSIONNUM>3</VERSIONNUM>
          <REFERENCE_NUMBER>QDe.{number + 1:03}</REFERENCE_NUMBER>
          <FIRST_NAME>{escape(name)}</FIRST_NAME>
          <UN_LIST_TYPE>SYNTHETIC</UN_LIST_TYPE><LISTED_ON>2026-01-01</LISTED_ON>
          <ENTITY_ALIAS><QUALITY>Good</QUALITY><ALIAS_NAME>Synthetic Strong Alias</ALIAS_NAME>
            </ENTITY_ALIAS>
          <ENTITY_ALIAS><QUALITY>Low</QUALITY><ALIAS_NAME>Weak Alias Sentinel</ALIAS_NAME>
            </ENTITY_ALIAS>
          <ENTITY_ALIAS><QUALITY>A.k.a.</QUALITY><ALIAS_NAME>Unqualified Alias Sentinel</ALIAS_NAME>
            </ENTITY_ALIAS>
          <ENTITY_ALIAS><QUALITY/><ALIAS_NAME/></ENTITY_ALIAS>
          <ENTITY_ADDRESS><CITY>UN_ADDRESS_SENTINEL</CITY></ENTITY_ADDRESS>
          <COMMENTS1>UN_REMARK_SENTINEL</COMMENTS1>
          {unqualified}
        </ENTITY>""")
    return (
        """<CONSOLIDATED_LIST dateGenerated="2026-09-07T00:00:00Z">
      <INDIVIDUALS><INDIVIDUAL><FIRST_NAME>UN_PERSON_SENTINEL</FIRST_NAME>
        <INDIVIDUAL_DOCUMENT><NUMBER>UN_PERSON_DOCUMENT_SENTINEL</NUMBER></INDIVIDUAL_DOCUMENT>
      </INDIVIDUAL></INDIVIDUALS><ENTITIES>"""
        + "".join(entities)
        + "</ENTITIES></CONSOLIDATED_LIST>"
    ).encode()


class SourceFetcher:
    def __init__(self):
        self.calls = []
        self.bodies = {
            runtime.SDN_URL: csv_body(
                [
                    ["1", "Synthetic Corp", "-0-", "SYNTHETIC", *(["-0-"] * 8)],
                    ["2", "OFAC_PERSON_SENTINEL", "individual", "SYNTHETIC", *(["-0-"] * 8)],
                ]
            ),
            runtime.ALT_URL: csv_body(
                [
                    ["1", "10", "aka", "Synthetic OFAC Alias", "OFAC_REMARK_SENTINEL"],
                    ["2", "20", "aka", "OFAC_PERSON_ALIAS_SENTINEL", "-0-"],
                ]
            ),
            UN_URL: un_body(),
        }
        self.errors = {}
        self.blocks = {}
        self.started = asyncio.Event()
        self.classifications = {}
        self.wrong_hash = set()
        self.wrong_size = set()

    async def __call__(self, request, context, work):
        url = str(request.url)
        assert url in self.bodies, "No company, Socrata, SIEP or unexpected live source allowed"
        self.calls.append((request, context))
        target = work / "download.part"
        target.write_bytes(b"PRIVATE_INTERRUPTED_SCRATCH_SENTINEL")
        if url in self.blocks:
            self.started.set()
            await self.blocks[url].wait()
        if url in self.errors:
            raise self.errors[url]
        body = self.bodies[url]
        target.write_bytes(body)
        return FetchedResponse(
            request=request,
            observation=HttpObservation(
                request_url=request.url,
                final_url=request.url,
                content_signature=None,
                status_code=200,
                retrieved_at=STAMP,
                duration_ms=1,
                selected_headers={},
                redirect_chain=[],
            ),
            local_spool_path=target,
            sha256=HashRef(
                hex_digest="0" * 64 if url in self.wrong_hash else hashlib.sha256(body).hexdigest()
            ),
            size_bytes=len(body) + int(url in self.wrong_size),
            detected_content_type="application/xml" if url == UN_URL else "text/csv",
            classification=self.classifications.get(url, "expected_data"),
            warning_codes=[],
        )


def screen(service, name="Synthetic Corp"):
    return OrganizationScreening.model_validate(asyncio.run(service.screening(name)))


def retained_files(root):
    return sorted(path for path in root.rglob("*") if path.is_file())


def cache_rows(root):
    with closing(sqlite3.connect(root / "cache.sqlite")) as db:
        return (
            db.execute("SELECT * FROM cache ORDER BY key").fetchall(),
            db.execute("SELECT * FROM attempts ORDER BY id").fetchall(),
        )


def test_cold_warm_and_restarted_cache_shared_across_names_without_snapshot_copies(tmp_path):
    fetch = SourceFetcher()
    clock = [STAMP.timestamp()]
    service = runtime.OrganizationReads(tmp_path, fetcher=fetch, now=lambda: clock[0])
    cold = screen(service)
    assert cold.status == "candidates_require_review"
    assert [item.source_id for item in cold.checks] == ["OFAC_SDN", "UN_SECURITY_COUNCIL"]
    assert [item.status for item in cold.checks] == ["matched", "unavailable"]
    assert [item.cache_status for item in cold.checks] == ["fetched", "unavailable"]
    assert cold.checks[0].candidates[0].source_key is None
    assert cold.checks[1].errors == ["UN_MANUAL_REVIEW_REQUIRED"]
    assert cold.checks[1].evidence == []
    before = {path: path.read_bytes() for path in retained_files(tmp_path)}
    rows_before = cache_rows(tmp_path)
    clock[0] += 10
    warm = screen(service, "PRIVATE_TENANT_SUBJECT_SENTINEL")
    restarted = runtime.OrganizationReads(tmp_path, fetcher=fetch, now=lambda: clock[0])
    alias = screen(restarted, "Synthetic OFAC Alias")
    for index in range(8):
        screen(restarted, f"Private subject {index}")
    assert [item.status for item in warm.checks] == ["no_name_candidate", "unavailable"]
    assert [item.cache_status for item in alias.checks] == ["reused", "unavailable"]
    assert alias.checks[0].candidates[0].method == "normalized_strong_alias"
    assert cold.checks[0].list_version == warm.checks[0].list_version
    assert cold.checks[0].checked_at < warm.checks[0].checked_at
    assert cold.checks[0].evidence == warm.checks[0].evidence
    assert Counter(str(request.url) for request, _ in fetch.calls) == {
        runtime.SDN_URL: 1,
        runtime.ALT_URL: 1,
    }
    assert len(list((tmp_path / "objects").rglob("*.json"))) == 2
    assert set(before) == set(retained_files(tmp_path))
    assert all(path.read_bytes() == body for path, body in before.items() if path.suffix == ".json")
    assert rows_before == cache_rows(tmp_path)
    assert not list(service.scratch.iterdir())
    sentinels = [
        b"PRIVATE_TENANT_SUBJECT_SENTINEL",
        b"OFAC_PERSON_SENTINEL",
        b"OFAC_PERSON_ALIAS_SENTINEL",
        b"OFAC_REMARK_SENTINEL",
        b"PRIVATE_INTERRUPTED_SCRATCH_SENTINEL",
    ]
    assert all(sentinel not in body for body in before.values() for sentinel in sentinels)
    for request, context in fetch.calls:
        assert not request.query and not request.headers
        assert context.package_id == "P22" and context.requested_by == "organization-evidence"
        assert request.max_response_bytes == 16 * 1024 * 1024


@pytest.mark.parametrize("name", ["Synthetic Corp", "Synthetic Strong Alias", "Absent company"])
def test_un_manual_review_never_fetches_or_clears(tmp_path, name):
    fetch = SourceFetcher()
    service = runtime.OrganizationReads(tmp_path, fetcher=fetch)
    result = screen(service, name)
    un = result.checks[1]
    assert un.source_id == "UN_SECURITY_COUNCIL"
    assert un.status == "unavailable" and un.cache_status == "unavailable"
    assert un.errors == ["UN_MANUAL_REVIEW_REQUIRED"]
    assert not un.evidence and not un.candidates and not un.clearance and not un.auto_merge
    assert all(str(request.url) != UN_URL for request, _ in fetch.calls)
    with pytest.raises(ContractViolation) as blocked:
        asyncio.run(service._snapshot(UN_URL, [], lambda body: {}, version="un/1", ttl=3600))
    assert blocked.value.to_error_detail().code == "ORGANIZATION_SOURCE_INVALID"


@pytest.mark.parametrize(
    "error",
    [
        DependencyUnavailable("PRIVATE_EXCEPTION_SENTINEL", code="HTTP_503"),
        OSError("PRIVATE_EXCEPTION_SENTINEL"),
    ],
)
def test_ofac_failure_redacts_details_and_preserves_un_manual_handoff(tmp_path, error):
    fetch = SourceFetcher()
    fetch.errors[runtime.SDN_URL] = error
    service = runtime.OrganizationReads(tmp_path, fetcher=fetch)
    result = screen(service)
    assert result.checks[0].status == "unavailable"
    assert result.checks[1].status == "unavailable"
    assert result.checks[1].errors == ["UN_MANUAL_REVIEW_REQUIRED"]
    assert not result.clearance and not result.auto_merge
    assert not result.checks[0].evidence and not result.checks[1].evidence
    assert result.status == "unavailable"
    assert "PRIVATE_EXCEPTION_SENTINEL" not in result.model_dump_json()
    assert not list(service.scratch.iterdir())


@pytest.mark.parametrize("name", ["Synthetic Corp", "Synthetic OFAC Alias"])
def test_alias_failure_is_partial_with_primary_evidence_and_manual_un(tmp_path, name):
    fetch = SourceFetcher()
    fetch.errors[runtime.ALT_URL] = DependencyUnavailable("Synthetic", code="HTTP_503")
    result = screen(runtime.OrganizationReads(tmp_path, fetcher=fetch), name)
    ofac = result.checks[0]
    assert ofac.status == ofac.cache_status == "partial"
    assert not ofac.aliases_complete and ofac.errors == ["HTTP_503"]
    assert len(ofac.evidence) == 1 and ofac.primary_organizations_checked == 1
    assert bool(ofac.candidates) == (name == "Synthetic Corp")
    assert result.checks[1].status == "unavailable"
    assert result.checks[1].errors == ["UN_MANUAL_REVIEW_REQUIRED"]


@pytest.mark.parametrize(
    "mode,code",
    [
        ("classification", "ORGANIZATION_CONTENT_INVALID"),
        ("hash", "ORGANIZATION_BODY_INVALID"),
        ("size", "ORGANIZATION_BODY_INVALID"),
        ("oversize", "ORGANIZATION_BODY_INVALID"),
    ],
)
def test_ofac_rejects_corrupt_and_over_budget_bodies(tmp_path, mode, code):
    fetch = SourceFetcher()
    if mode == "classification":
        fetch.classifications[runtime.SDN_URL] = "maintenance_html"
    elif mode == "hash":
        fetch.wrong_hash.add(runtime.SDN_URL)
    elif mode == "size":
        fetch.wrong_size.add(runtime.SDN_URL)
    else:
        fetch.bodies[runtime.SDN_URL] = b"x" * (runtime.MAX_BYTES + 1)
    service = runtime.OrganizationReads(tmp_path, fetcher=fetch)
    result = screen(service)
    assert result.checks[0].status == "unavailable" and result.checks[0].errors == [code]
    assert result.checks[1].errors == ["UN_MANUAL_REVIEW_REQUIRED"]
    assert not list((tmp_path / "objects").rglob("*.json"))
    assert not list(service.scratch.iterdir())


def test_candidate_caps_are_per_source_and_strong_filter_precedes_cap(tmp_path):
    fetch = SourceFetcher()
    fetch.bodies[runtime.SDN_URL] = csv_body(
        [
            [str(number + 1), "Synthetic Corp", "-0-", "SYNTHETIC", *(["-0-"] * 8)]
            for number in range(51)
        ]
    )
    result = screen(runtime.OrganizationReads(tmp_path, fetcher=fetch))
    ofac = result.checks[0]
    assert ofac.status == "matched" and len(ofac.candidates) == 50 and ofac.truncated
    assert len({candidate.listing_id for candidate in ofac.candidates}) == 50
    assert ofac.primary_organizations_checked == 51
    assert not ofac.auto_merge and not ofac.clearance


def test_expired_ofac_failure_does_not_reuse_stale_list_and_cooldown_survives_restart(tmp_path):
    fetch = SourceFetcher()
    clock = [STAMP.timestamp()]
    service = runtime.OrganizationReads(tmp_path, fetcher=fetch, now=lambda: clock[0])
    original = screen(service)
    clock[0] += 3601
    fetch.errors[runtime.SDN_URL] = DependencyUnavailable("Synthetic", code="HTTP_503")
    expired = screen(service)
    assert expired.checks[0].status == "unavailable"
    assert expired.checks[0].list_version is None and not expired.checks[0].evidence
    assert len(fetch.calls) == 3
    restarted = runtime.OrganizationReads(tmp_path, fetcher=fetch, now=lambda: clock[0])
    cooled = screen(restarted)
    assert cooled.checks[0].errors == ["DECISION_QUERY_BUDGET"] and len(fetch.calls) == 3
    clock[0] += 61
    fetch.errors.clear()
    recovered = screen(restarted)
    assert recovered.checks[0].status == "matched" and len(fetch.calls) == 5
    assert original.checks[0].list_version == recovered.checks[0].list_version


def test_source_cache_corruption_is_independent(tmp_path):
    fetch = SourceFetcher()
    service = runtime.OrganizationReads(tmp_path, fetcher=fetch)
    screen(service)
    for path in (tmp_path / "objects").rglob("*.json"):
        if json.loads(path.read_text())["evidence"]["source_url"] == runtime.ALT_URL:
            path.write_bytes(b"corrupt")
    restarted = runtime.OrganizationReads(tmp_path, fetcher=fetch)
    result = screen(restarted)
    assert result.checks[0].status == "partial"
    assert result.checks[0].errors == ["OBJECT_INTEGRITY_FAILURE"]
    assert result.checks[0].primary_organizations_checked == 1
    assert len(fetch.calls) == 2


def test_cache_reference_cannot_be_rebound_to_another_source(tmp_path):
    fetch = SourceFetcher()
    service = runtime.OrganizationReads(tmp_path, fetcher=fetch)
    screen(service)
    rows, _ = cache_rows(tmp_path)
    with closing(sqlite3.connect(tmp_path / "cache.sqlite")) as db, db:
        db.execute("UPDATE cache SET ref=? WHERE key=?", (rows[1][2], rows[0][0]))
    result = screen(service)
    assert "ORGANIZATION_EVIDENCE_INVALID" in result.checks[0].errors
    assert len(fetch.calls) == 2


def test_source_interpretation_exception_redacts_details(tmp_path, monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("PRIVATE_INTERPRETATION_SENTINEL")

    monkeypatch.setattr(runtime, "screen_name", fail)
    result = screen(runtime.OrganizationReads(tmp_path, fetcher=SourceFetcher()))
    assert result.checks[0].errors == ["ORGANIZATION_SOURCE_UNAVAILABLE"]
    assert result.checks[1].errors == ["UN_MANUAL_REVIEW_REQUIRED"]
    assert "PRIVATE_INTERPRETATION_SENTINEL" not in result.model_dump_json()


@pytest.mark.parametrize("blocked_url", [runtime.SDN_URL, runtime.ALT_URL])
def test_cancellation_removes_scratch_releases_lock_and_preserves_completed_sources(
    tmp_path, blocked_url
):
    async def scenario():
        clock = [STAMP.timestamp()]
        fetch = SourceFetcher()
        fetch.blocks[blocked_url] = asyncio.Event()
        service = runtime.OrganizationReads(tmp_path, fetcher=fetch, now=lambda: clock[0])
        pending = asyncio.create_task(service.screening("PRIVATE_CANCELLED_SUBJECT"))
        await asyncio.wait_for(fetch.started.wait(), 2)
        pending.cancel()
        with pytest.raises(asyncio.CancelledError):
            await pending
        assert not list(service.scratch.iterdir())
        with closing(sqlite3.connect(tmp_path / "cache.sqlite")) as db:
            attempts = db.execute("SELECT status FROM attempts").fetchall()
        assert ("running",) not in attempts and ("CancelledError",) in attempts
        fetch.blocks.clear()
        clock[0] += 61
        restarted = runtime.OrganizationReads(tmp_path, fetcher=fetch, now=lambda: clock[0])
        result = OrganizationScreening.model_validate(await restarted.screening("Synthetic Corp"))
        assert all("ORGANIZATION_FILL_BUSY" not in check.errors for check in result.checks)
        assert result.checks[0].status == "matched"
        assert not list(service.scratch.iterdir())

    asyncio.run(scenario())


@pytest.mark.parametrize("blocked_url", [runtime.SDN_URL, runtime.ALT_URL])
def test_source_timeout_is_bounded_and_completes_cleanly(tmp_path, monkeypatch, blocked_url):
    monkeypatch.setattr(runtime, "SCREENING_SOURCE_SECONDS", 0.025)
    monkeypatch.setattr(runtime, "SDN_TRANSFER_SECONDS", 0.025)
    fetch = SourceFetcher()
    fetch.blocks[blocked_url] = asyncio.Event()
    service = runtime.OrganizationReads(tmp_path, fetcher=fetch)
    result = screen(service)
    assert result.checks[0].errors == ["ORGANIZATION_SOURCE_TIMEOUT"]
    assert result.checks[1].errors == ["UN_MANUAL_REVIEW_REQUIRED"]
    assert not list(service.scratch.iterdir())


def test_total_deadline_keeps_already_completed_checks(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "SCREENING_BUDGET_SECONDS", 0.1)
    fetch = SourceFetcher()
    fetch.blocks[runtime.ALT_URL] = asyncio.Event()
    service = runtime.OrganizationReads(tmp_path, fetcher=fetch)
    result = screen(service)
    assert result.checks[0].status == "partial"
    assert result.checks[0].errors == ["ORGANIZATION_SCREENING_TIMEOUT"]
    assert result.checks[0].primary_organizations_checked == 1
    assert not list(service.scratch.iterdir())


def test_parallel_cold_request_returns_explicit_busy_without_multiplying_snapshots(tmp_path):
    async def scenario():
        fetch = SourceFetcher()
        fetch.blocks[runtime.SDN_URL] = asyncio.Event()
        service = runtime.OrganizationReads(tmp_path, fetcher=fetch)
        first = asyncio.create_task(service.screening("Synthetic Corp"))
        await asyncio.wait_for(fetch.started.wait(), 2)
        second = OrganizationScreening.model_validate(await service.screening("Other Corp"))
        assert second.checks[0].errors == ["ORGANIZATION_FILL_BUSY"]
        assert second.checks[1].errors == ["UN_MANUAL_REVIEW_REQUIRED"]
        assert len(fetch.calls) == 1
        fetch.blocks[runtime.SDN_URL].set()
        completed = OrganizationScreening.model_validate(await first)
        assert [check.status for check in completed.checks] == ["matched", "unavailable"]
        assert len(fetch.calls) == 2 and not list(service.scratch.iterdir())

    asyncio.run(scenario())


def test_exclusive_fill_removes_only_orphan_runs_and_preserves_retained_projections(tmp_path):
    fetch = SourceFetcher()
    epoch = [1_000_000.0]
    root = tmp_path / "sources"
    service = runtime.OrganizationReads(root, fetcher=fetch, now=lambda: epoch[0])
    assert screen(service).checks[0].status == "matched"
    retained = {path: path.read_bytes() for path in retained_files(root / "objects")}
    orphan = service.scratch / "run-killed"
    orphan.mkdir()
    (orphan / "download.part").write_bytes(b"INTERRUPTED_RAW_BYTES")
    unrelated = service.scratch / "operator-note"
    unrelated.write_bytes(b"PRESERVE")
    external = tmp_path / "outside"
    external.mkdir()
    target = external / "retained-marker"
    target.write_bytes(b"DO_NOT_FOLLOW")
    linked = service.scratch / "run-link"
    linked.symlink_to(external, target_is_directory=True)
    # A valid retained read neither acquires the fill lock nor sweeps scratch.
    screen(service)
    assert orphan.is_dir() and len(fetch.calls) == 2
    epoch[0] += runtime.SCREENING_TTL_SECONDS + 1
    restarted = runtime.OrganizationReads(root, fetcher=fetch, now=lambda: epoch[0])
    assert screen(restarted).checks[0].status == "matched"
    assert not orphan.exists() and len(fetch.calls) == 4
    assert linked.is_symlink() and target.read_bytes() == b"DO_NOT_FOLLOW"
    assert unrelated.read_bytes() == b"PRESERVE"
    assert {path: path.read_bytes() for path in retained} == retained


def test_other_reader_never_sweeps_an_active_fill_scratch(tmp_path):
    async def scenario():
        fetch = SourceFetcher()
        fetch.blocks[runtime.SDN_URL] = asyncio.Event()
        owner = runtime.OrganizationReads(tmp_path, fetcher=fetch)
        pending = asyncio.create_task(owner.screening("Synthetic Corp"))
        await asyncio.wait_for(fetch.started.wait(), 2)
        spools = list(owner.scratch.glob("run-*/download.part"))
        assert len(spools) == 1
        before = spools[0].read_bytes()
        other = runtime.OrganizationReads(tmp_path, fetcher=fetch)
        result = OrganizationScreening.model_validate(await other.screening("Other Corp"))
        assert result.checks[0].errors == ["ORGANIZATION_FILL_BUSY"]
        assert result.checks[1].errors == ["UN_MANUAL_REVIEW_REQUIRED"]
        assert spools[0].read_bytes() == before and len(fetch.calls) == 1
        fetch.blocks[runtime.SDN_URL].set()
        completed = OrganizationScreening.model_validate(await asyncio.wait_for(pending, 3))
        assert [check.status for check in completed.checks] == ["matched", "unavailable"]
        assert not list(owner.scratch.iterdir())

    asyncio.run(scenario())


def test_storage_budget_blocks_network_for_every_check(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "STORAGE_BUDGET", 1)
    fetch = SourceFetcher()
    result = screen(runtime.OrganizationReads(tmp_path, fetcher=fetch))
    assert result.checks[0].errors == ["DECISION_EVIDENCE_BUDGET"]
    assert result.checks[1].errors == ["UN_MANUAL_REVIEW_REQUIRED"]
    assert not fetch.calls


@pytest.mark.parametrize("name", ["12345", "A-!", "a" * 161, "", None])
def test_invalid_name_is_rejected_before_any_network_or_reservation(tmp_path, name):
    fetch = SourceFetcher()
    service = runtime.OrganizationReads(tmp_path, fetcher=fetch)
    with pytest.raises(ContractViolation, match="organization name"):
        asyncio.run(service.screening(name))
    assert not fetch.calls


def test_rbac_authorizes_each_request_and_private_context_never_enters_shared_cache(
    api_bundle, tmp_path
):
    bundle = api_bundle
    fetch = SourceFetcher()
    shared = tmp_path / "shared-source-cache"
    service = runtime.OrganizationReads(shared, fetcher=fetch)
    client = TestClient(
        create_app(bundle.settings, replace(bundle.services, organization_reads=service))
    )

    def issue(tenant, actor, role, suffix):
        context = MutationContext(
            trace_id=f"trace-{suffix}",
            principal_id=actor,
            tenant_id=tenant,
            purpose_code="test",
            idempotency_key=f"test-issue-{suffix}",
        )
        with bundle.state.write(context) as session:
            issued = session.principals.create_api_client(
                CreateApiClientRequest(
                    tenant_id=tenant, display_name=suffix, roles=[role] if role else []
                ),
                context,
            )
        return {"Authorization": f"Bearer {issued.bearer_token.get_secret_value()}"}

    tenant_b = issue("tenant-b", "admin-b", "viewer", "tenant-b-viewer")
    denied = issue("tenant-a", "admin-a", None, "denied-service")
    route = "/v1/organizations/screening"
    assert client.get(route, params={"name": "Synthetic Corp"}).status_code == 401
    assert client.get(route, params={"name": "Synthetic Corp"}, headers=denied).status_code == 403
    assert not fetch.calls
    first = client.get(route, params={"name": "Synthetic Corp"}, headers=bundle.auth)
    assert first.status_code == 200
    before = {path: path.read_bytes() for path in retained_files(shared)}
    second = client.get(
        route,
        params={"name": "PRIVATE_B_COMPANY_SENTINEL"},
        headers={
            **tenant_b,
            "X-Purpose-Code": "PRIVATE_PURPOSE_SENTINEL",
            "X-Trace-Id": "private-b-trace",
        },
    )
    assert second.status_code == 200
    result = OrganizationScreening.model_validate(second.json())
    assert result.checks[0].status == "no_name_candidate"
    assert result.checks[1].status == "unavailable"
    assert len(fetch.calls) == 2 and not result.candidates
    assert client.get(route, params={"name": "Synthetic Corp"}, headers=denied).status_code == 403
    assert (
        client.get(
            route, params={"name": "Synthetic Corp", "tenant_id": "tenant-a"}, headers=tenant_b
        ).status_code
        == 400
    )
    assert before == {path: path.read_bytes() for path in retained_files(shared)}
    for body in before.values():
        for private in (
            "tenant-a",
            "tenant-b",
            "PRIVATE_B_COMPANY_SENTINEL",
            "PRIVATE_PURPOSE_SENTINEL",
            bundle.token,
        ):
            assert private.encode() not in body
    assert all(not request.headers and not request.query for request, _ in fetch.calls)


def test_typed_checks_reject_false_clearance_cross_source_evidence_and_missing_checks(tmp_path):
    body = screen(runtime.OrganizationReads(tmp_path, fetcher=SourceFetcher())).model_dump(
        mode="json"
    )
    legacy = {key: value for key, value in body.items() if key != "checks"}
    assert OrganizationScreening.model_validate(legacy).checks == []
    variants = []
    for field, value in (
        ("clearance", True),
        ("auto_merge", True),
        ("status", "no_name_candidate"),
        ("list_version", "sha256:" + "0" * 64),
    ):
        changed = json.loads(json.dumps(body))
        changed["checks"][0][field] = value
        variants.append(changed)
    swapped = json.loads(json.dumps(body))
    swapped["checks"][1]["evidence"] = swapped["checks"][0]["evidence"]
    variants.append(swapped)
    missing = json.loads(json.dumps(body))
    missing["checks"] = missing["checks"][:1]
    variants.append(missing)
    for changed in variants:
        with pytest.raises(ValidationError):
            OrganizationScreening.model_validate(changed)
