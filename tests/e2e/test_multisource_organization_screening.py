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
    assert [item.status for item in cold.checks] == ["matched", "matched"]
    assert [item.cache_status for item in cold.checks] == ["fetched", "fetched"]
    assert cold.checks[0].candidates[0].listing_id == cold.checks[1].candidates[0].listing_id
    assert cold.checks[0].candidates[0].source_key is None
    assert cold.checks[1].candidates[0].source_key == "QDe.001"
    before = {path: path.read_bytes() for path in retained_files(tmp_path)}
    rows_before = cache_rows(tmp_path)
    clock[0] += 10
    warm = screen(service, "PRIVATE_TENANT_SUBJECT_SENTINEL")
    restarted = runtime.OrganizationReads(tmp_path, fetcher=fetch, now=lambda: clock[0])
    alias = screen(restarted, "Synthetic Strong Alias")
    for index in range(8):
        screen(restarted, f"Private subject {index}")
    assert [item.status for item in warm.checks] == ["no_name_candidate", "no_name_candidate"]
    assert [item.cache_status for item in alias.checks] == ["reused", "reused"]
    assert alias.checks[1].candidates[0].method == "normalized_strong_alias"
    assert [item.list_version for item in cold.checks] == [
        item.list_version for item in warm.checks
    ]
    assert cold.checks[1].checked_at < warm.checks[1].checked_at
    assert cold.checks[1].evidence == warm.checks[1].evidence
    assert Counter(str(request.url) for request, _ in fetch.calls) == {
        runtime.SDN_URL: 1,
        runtime.ALT_URL: 1,
        UN_URL: 1,
    }
    assert len(list((tmp_path / "objects").rglob("*.json"))) == 3
    assert set(before) == set(retained_files(tmp_path))
    assert all(path.read_bytes() == body for path, body in before.items() if path.suffix == ".json")
    assert rows_before == cache_rows(tmp_path)
    assert not list(service.scratch.iterdir())
    sentinels = [
        b"PRIVATE_TENANT_SUBJECT_SENTINEL",
        b"UN_PERSON_SENTINEL",
        b"UN_PERSON_DOCUMENT_SENTINEL",
        b"UN_ADDRESS_SENTINEL",
        b"UN_REMARK_SENTINEL",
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


@pytest.mark.parametrize(
    "name,expected",
    [
        ("Synthetic Corp", "normalized_primary_name"),
        ("Sýnthetic, Corp", "normalized_primary_name"),
        ("Synthetic Strong Alias", "normalized_strong_alias"),
        ("Weak Alias Sentinel", None),
        ("Unqualified Alias Sentinel", None),
        ("Synthetic", None),
        ("UN_PERSON_SENTINEL", None),
    ],
)
def test_un_primary_strong_only_and_scoped_negative(tmp_path, name, expected):
    result = screen(runtime.OrganizationReads(tmp_path, fetcher=SourceFetcher()), name).checks[1]
    assert result.status == ("matched" if expected else "no_name_candidate")
    assert [candidate.method for candidate in result.candidates] == ([expected] if expected else [])
    assert result.primary_organizations_checked == result.strong_aliases_checked == 1
    assert result.aliases_complete and not result.clearance and not result.auto_merge
    assert result.source_updated_at == "2026-09-07T00:00:00Z"


@pytest.mark.parametrize("source_token", ["2014-02-30", "2014-02", "na"])
def test_un_source_date_token_is_preserved_without_calendar_or_identity_claim(
    tmp_path, source_token
):
    fetch = SourceFetcher()
    fetch.bodies[UN_URL] = un_body().replace(b"2026-01-01", source_token.encode())
    result = screen(runtime.OrganizationReads(tmp_path, fetcher=fetch))
    assert result.checks[0].status == result.checks[1].status == "matched"
    assert result.checks[1].candidates[0].listed_on == (
        None if source_token == "na" else source_token
    )
    assert not result.checks[1].auto_merge and not result.checks[1].clearance


@pytest.mark.parametrize("name", ["Synthetic Corp", "Synthetic Strong Alias", "Absent company"])
def test_un_partial_publication_preserves_valid_candidates_and_never_claims_complete_negative(
    tmp_path, name
):
    fetch = SourceFetcher()
    fetch.bodies[UN_URL] = un_body().replace(
        b"</ENTITIES>", b"<ENTITY><DATAID>999</DATAID></ENTITY></ENTITIES>"
    )
    result = screen(runtime.OrganizationReads(tmp_path, fetcher=fetch), name)
    un = result.checks[1]
    assert un.status == "partial" and un.cache_status == "partial"
    assert un.errors == ["UN_ENTITY_SCHEMA_PARTIAL"] and un.evidence
    assert not un.aliases_complete and un.primary_organizations_checked == 1
    assert un.strong_aliases_checked == 1
    assert bool(un.candidates) == (name != "Absent company")
    assert result.checks[0].status != "unavailable"


@pytest.mark.parametrize("failing_url", [runtime.SDN_URL, UN_URL])
@pytest.mark.parametrize(
    "error",
    [
        DependencyUnavailable("PRIVATE_EXCEPTION_SENTINEL", code="HTTP_503"),
        OSError("PRIVATE_EXCEPTION_SENTINEL"),
    ],
)
def test_one_provider_failure_preserves_other_result_and_redacts_details(
    tmp_path, failing_url, error
):
    fetch = SourceFetcher()
    fetch.errors[failing_url] = error
    service = runtime.OrganizationReads(tmp_path, fetcher=fetch)
    result = screen(service)
    failed_index = 0 if failing_url == runtime.SDN_URL else 1
    assert result.checks[failed_index].status == "unavailable"
    assert result.checks[1 - failed_index].status == "matched"
    assert result.checks[1 - failed_index].evidence
    assert not result.clearance and not result.auto_merge
    assert not result.checks[failed_index].evidence
    assert result.status == ("unavailable" if failed_index == 0 else "candidates_require_review")
    assert "PRIVATE_EXCEPTION_SENTINEL" not in result.model_dump_json()
    assert not list(service.scratch.iterdir())


@pytest.mark.parametrize("name", ["Synthetic Corp", "Synthetic OFAC Alias"])
def test_alias_failure_is_partial_with_primary_evidence_and_independent_un(tmp_path, name):
    fetch = SourceFetcher()
    fetch.errors[runtime.ALT_URL] = DependencyUnavailable("Synthetic", code="HTTP_503")
    result = screen(runtime.OrganizationReads(tmp_path, fetcher=fetch), name)
    ofac = result.checks[0]
    assert ofac.status == ofac.cache_status == "partial"
    assert not ofac.aliases_complete and ofac.errors == ["HTTP_503"]
    assert len(ofac.evidence) == 1 and ofac.primary_organizations_checked == 1
    assert bool(ofac.candidates) == (name == "Synthetic Corp")
    assert result.checks[1].status == (
        "matched" if name == "Synthetic Corp" else "no_name_candidate"
    )


@pytest.mark.parametrize(
    "mode,code",
    [
        ("html", "UN_FORMAT_INVALID"),
        ("classification", "ORGANIZATION_CONTENT_INVALID"),
        ("hash", "ORGANIZATION_BODY_INVALID"),
        ("size", "ORGANIZATION_BODY_INVALID"),
        ("oversize", "ORGANIZATION_BODY_INVALID"),
    ],
)
def test_un_rejects_html_corrupt_and_over_budget_bodies_without_hiding_ofac(tmp_path, mode, code):
    fetch = SourceFetcher()
    if mode == "html":
        fetch.bodies[UN_URL] = b"<html><body>Maintenance</body></html>"
    elif mode == "classification":
        fetch.classifications[UN_URL] = "maintenance_html"
    elif mode == "hash":
        fetch.wrong_hash.add(UN_URL)
    elif mode == "size":
        fetch.wrong_size.add(UN_URL)
    else:
        fetch.bodies[UN_URL] = b"x" * (runtime.MAX_BYTES + 1)
    service = runtime.OrganizationReads(tmp_path, fetcher=fetch)
    result = screen(service)
    assert result.checks[0].status == "matched"
    assert result.checks[1].status == "unavailable" and result.checks[1].errors == [code]
    assert len(list((tmp_path / "objects").rglob("*.json"))) == 2
    assert not list(service.scratch.iterdir())


def test_un_projection_bound_preserves_other_source(tmp_path, monkeypatch):
    monkeypatch.setattr(
        runtime, "normalize_un_entities", lambda body: {"padding": "x" * (2 * runtime.MAX_BYTES)}
    )
    result = screen(runtime.OrganizationReads(tmp_path, fetcher=SourceFetcher()))
    assert result.checks[0].status == "matched"
    assert result.checks[1].errors == ["ORGANIZATION_PROJECTION_BOUND"]


def test_candidate_caps_are_per_source_and_strong_filter_precedes_cap(tmp_path):
    fetch = SourceFetcher()
    fetch.bodies[runtime.SDN_URL] = csv_body(
        [
            [str(number + 1), "Synthetic Corp", "-0-", "SYNTHETIC", *(["-0-"] * 8)]
            for number in range(51)
        ]
    )
    fetch.bodies[UN_URL] = un_body(count=51, extra_aliases=55)
    result = screen(runtime.OrganizationReads(tmp_path, fetcher=fetch))
    for check in result.checks:
        assert check.status == "matched" and len(check.candidates) == 50 and check.truncated
        assert len({candidate.listing_id for candidate in check.candidates}) == 50
        assert check.primary_organizations_checked == 51
        assert not check.auto_merge and not check.clearance


def test_expired_un_failure_does_not_reuse_stale_list_and_cooldown_survives_restart(tmp_path):
    fetch = SourceFetcher()
    clock = [STAMP.timestamp()]
    service = runtime.OrganizationReads(tmp_path, fetcher=fetch, now=lambda: clock[0])
    original = screen(service)
    clock[0] += 3601
    fetch.errors[UN_URL] = DependencyUnavailable("Synthetic", code="HTTP_503")
    expired = screen(service)
    assert expired.checks[0].status == "matched" and expired.checks[1].status == "unavailable"
    assert expired.checks[1].list_version is None and not expired.checks[1].evidence
    assert len(fetch.calls) == 6
    restarted = runtime.OrganizationReads(tmp_path, fetcher=fetch, now=lambda: clock[0])
    cooled = screen(restarted)
    assert cooled.checks[1].errors == ["DECISION_QUERY_BUDGET"] and len(fetch.calls) == 6
    clock[0] += 61
    fetch.errors.clear()
    recovered = screen(restarted)
    assert recovered.checks[1].status == "matched" and len(fetch.calls) == 7
    assert original.checks[1].list_version == recovered.checks[1].list_version


def test_source_cache_corruption_is_independent(tmp_path):
    fetch = SourceFetcher()
    service = runtime.OrganizationReads(tmp_path, fetcher=fetch)
    screen(service)
    for path in (tmp_path / "objects").rglob("*.json"):
        if json.loads(path.read_text())["evidence"]["source_url"] == UN_URL:
            path.write_bytes(b"corrupt")
    restarted = runtime.OrganizationReads(tmp_path, fetcher=fetch)
    result = screen(restarted)
    assert result.checks[0].status == "matched"
    assert result.checks[1].errors == ["OBJECT_INTEGRITY_FAILURE"]
    assert len(fetch.calls) == 3


def test_un_cache_key_and_projection_hash_include_screening_policy(tmp_path):
    async def scenario():
        fetch = SourceFetcher()
        service = runtime.OrganizationReads(tmp_path, fetcher=fetch)
        unscoped = await service._snapshot(
            UN_URL,
            [],
            runtime.normalize_un_entities,
            version=runtime.UN_ORGANIZATION_VERSION,
            ttl=3600,
        )
        scoped, snapshots = await service._screen_un(
            "Synthetic Corp", asyncio.get_running_loop().time() + 3
        )
        assert scoped["version"] == runtime.UN_SCREENING_VERSION
        assert snapshots[0]["projection"]["screening_policy"] == "primary-strong/1"
        assert snapshots[0]["evidence"]["normalization_version"] == runtime.UN_SCREENING_VERSION
        assert (
            unscoped["evidence"]["source_body_sha256"]
            == snapshots[0]["evidence"]["source_body_sha256"]
        )
        assert (
            unscoped["evidence"]["projection_sha256"]
            != snapshots[0]["evidence"]["projection_sha256"]
        )
        assert len(fetch.calls) == 2 and len(cache_rows(tmp_path)[0]) == 2
        again, retained = await service._screen_un(
            "A different subject", asyncio.get_running_loop().time() + 3
        )
        assert again["status"] == "no_match" and retained[0]["cache_status"] == "reused"
        assert len(fetch.calls) == 2

    asyncio.run(scenario())


def test_cache_reference_cannot_be_rebound_to_another_source(tmp_path):
    fetch = SourceFetcher()
    service = runtime.OrganizationReads(tmp_path, fetcher=fetch)
    screen(service)
    rows, _ = cache_rows(tmp_path)
    with closing(sqlite3.connect(tmp_path / "cache.sqlite")) as db, db:
        db.execute("UPDATE cache SET ref=? WHERE key=?", (rows[1][2], rows[0][0]))
    result = screen(service)
    assert any("ORGANIZATION_EVIDENCE_INVALID" in check.errors for check in result.checks)
    assert any(check.candidates for check in result.checks)
    assert len(fetch.calls) == 3


@pytest.mark.parametrize("parser", ["screen_name", "screen_un_name"])
def test_source_interpretation_exception_cannot_hide_other_check(tmp_path, monkeypatch, parser):
    def fail(*args, **kwargs):
        raise RuntimeError("PRIVATE_INTERPRETATION_SENTINEL")

    monkeypatch.setattr(runtime, parser, fail)
    result = screen(runtime.OrganizationReads(tmp_path, fetcher=SourceFetcher()))
    failed = 0 if parser == "screen_name" else 1
    assert result.checks[failed].errors == ["ORGANIZATION_SOURCE_UNAVAILABLE"]
    assert result.checks[1 - failed].status == "matched"
    assert "PRIVATE_INTERPRETATION_SENTINEL" not in result.model_dump_json()


@pytest.mark.parametrize("blocked_url", [runtime.SDN_URL, runtime.ALT_URL, UN_URL])
def test_cancellation_removes_scratch_releases_lock_and_preserves_completed_sources(
    tmp_path, blocked_url
):
    async def scenario():
        fetch = SourceFetcher()
        fetch.blocks[blocked_url] = asyncio.Event()
        service = runtime.OrganizationReads(tmp_path, fetcher=fetch)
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
        restarted = runtime.OrganizationReads(tmp_path, fetcher=fetch)
        result = OrganizationScreening.model_validate(await restarted.screening("Synthetic Corp"))
        assert all("ORGANIZATION_FILL_BUSY" not in check.errors for check in result.checks)
        assert result.checks[1 if blocked_url != UN_URL else 0].status == "matched"
        assert not list(service.scratch.iterdir())

    asyncio.run(scenario())


@pytest.mark.parametrize("blocked_url", [runtime.SDN_URL, runtime.ALT_URL, UN_URL])
def test_source_timeout_is_bounded_and_other_source_completes(tmp_path, monkeypatch, blocked_url):
    monkeypatch.setattr(runtime, "SCREENING_SOURCE_SECONDS", 0.025)
    fetch = SourceFetcher()
    fetch.blocks[blocked_url] = asyncio.Event()
    service = runtime.OrganizationReads(tmp_path, fetcher=fetch)
    result = screen(service)
    failed = result.checks[1 if blocked_url == UN_URL else 0]
    assert failed.errors == ["ORGANIZATION_SOURCE_TIMEOUT"]
    assert result.checks[0 if blocked_url == UN_URL else 1].status == "matched"
    assert not list(service.scratch.iterdir())


def test_total_deadline_keeps_already_completed_checks(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "SCREENING_BUDGET_SECONDS", 0.1)
    fetch = SourceFetcher()
    fetch.blocks[UN_URL] = asyncio.Event()
    service = runtime.OrganizationReads(tmp_path, fetcher=fetch)
    result = screen(service)
    assert result.checks[0].status == "matched"
    assert result.checks[1].errors == ["ORGANIZATION_SCREENING_TIMEOUT"]
    assert not list(service.scratch.iterdir())


def test_parallel_cold_request_returns_explicit_busy_without_multiplying_snapshots(tmp_path):
    async def scenario():
        fetch = SourceFetcher()
        fetch.blocks[runtime.SDN_URL] = asyncio.Event()
        service = runtime.OrganizationReads(tmp_path, fetcher=fetch)
        first = asyncio.create_task(service.screening("Synthetic Corp"))
        await asyncio.wait_for(fetch.started.wait(), 2)
        second = OrganizationScreening.model_validate(await service.screening("Other Corp"))
        assert [check.errors for check in second.checks] == [["ORGANIZATION_FILL_BUSY"]] * 2
        assert len(fetch.calls) == 1
        fetch.blocks[runtime.SDN_URL].set()
        completed = OrganizationScreening.model_validate(await first)
        assert [check.status for check in completed.checks] == ["matched", "matched"]
        assert len(fetch.calls) == 3 and not list(service.scratch.iterdir())

    asyncio.run(scenario())


def test_exclusive_fill_removes_only_orphan_runs_and_preserves_retained_projections(tmp_path):
    fetch = SourceFetcher()
    epoch = [1_000_000.0]
    root = tmp_path / "sources"
    service = runtime.OrganizationReads(root, fetcher=fetch, now=lambda: epoch[0])
    assert all(check.status == "matched" for check in screen(service).checks)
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
    assert orphan.is_dir() and len(fetch.calls) == 3
    epoch[0] += runtime.SCREENING_TTL_SECONDS + 1
    restarted = runtime.OrganizationReads(root, fetcher=fetch, now=lambda: epoch[0])
    assert all(check.status == "matched" for check in screen(restarted).checks)
    assert not orphan.exists() and len(fetch.calls) == 6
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
        assert [check.errors for check in result.checks] == [["ORGANIZATION_FILL_BUSY"]] * 2
        assert spools[0].read_bytes() == before and len(fetch.calls) == 1
        fetch.blocks[runtime.SDN_URL].set()
        completed = OrganizationScreening.model_validate(await asyncio.wait_for(pending, 3))
        assert [check.status for check in completed.checks] == ["matched", "matched"]
        assert not list(owner.scratch.iterdir())

    asyncio.run(scenario())


def test_storage_budget_blocks_network_for_every_check(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "STORAGE_BUDGET", 1)
    fetch = SourceFetcher()
    result = screen(runtime.OrganizationReads(tmp_path, fetcher=fetch))
    assert [check.errors for check in result.checks] == [["DECISION_EVIDENCE_BUDGET"]] * 2
    assert not fetch.calls


def test_persisted_daily_fill_cap_blocks_network_after_restart(tmp_path):
    fetch = SourceFetcher()
    service = runtime.OrganizationReads(tmp_path, fetcher=fetch)
    for index in range(100):
        service.cache.reserve(
            f"synthetic-quota-{index}",
            f"synthetic-run-{index}",
            service.now(),
            0,
            runtime.STORAGE_BUDGET,
        )
    result = screen(runtime.OrganizationReads(tmp_path, fetcher=fetch))
    assert [check.errors for check in result.checks] == [["DECISION_QUERY_BUDGET"]] * 2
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
    assert all(check.status == "no_name_candidate" for check in result.checks)
    assert len(fetch.calls) == 3 and not result.candidates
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
        changed["checks"][1][field] = value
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


def test_p07_un_policy_pins_only_official_redirect_and_xml_types(tmp_path, monkeypatch):
    fetch = SourceFetcher()
    seen_policies = []

    class Managed:
        def __init__(self, policies, work, *, clock):
            self.policies, self.work = policies, work

        async def fetch(self, request, context):
            if str(request.url) == UN_URL:
                policy = self.policies.by_id(request.host_policy_id)
                seen_policies.append(policy)
                assert policy.allowed_hosts == {"scsanctions.un.org"}
                assert policy.allowed_redirect_hosts == {"unsolprodfiles.blob.core.windows.net"}
                assert request.expected_content_types == ["application/xml", "text/xml"]
                assert policy.max_attempts == 1 and policy.max_concurrency == 1
                assert policy.allowed_methods == {"GET"}
                self.policies.require_redirect(
                    UN_URL,
                    "https://unsolprodfiles.blob.core.windows.net/consolidated/consolidated.xml",
                )
                with pytest.raises(ContractViolation):
                    self.policies.require_redirect(
                        UN_URL, "https://other.blob.core.windows.net/consolidated.xml"
                    )
            return await fetch(request, context, self.work)

        async def close(self):
            pass

    monkeypatch.setattr(runtime, "ManagedHttpClient", Managed)
    result = screen(runtime.OrganizationReads(tmp_path))
    assert result.checks[1].status == "matched" and len(seen_policies) == 1
