import asyncio
import csv
import hashlib
import io
import json
from datetime import UTC, datetime

import pytest
from ops.runtime.organization_reads import OrganizationReads

from cpdi_api import OrganizationLookup, OrganizationScreening
from cpdi_contracts import ContractViolation, DependencyUnavailable, HashRef, HttpObservation
from cpdi_ingest import FetchedResponse


class Fetcher:
    def __init__(self):
        self.calls = []
        self.error = None
        self.alias_error = False
        self.company_rows = [
            {"nit": "900123456", "raz_n_social": "Synthetic Corp", "a_o_de_corte": "2024"}
        ]

    async def __call__(self, request, context, work):
        self.calls.append(str(request.url))
        target = work / "download.part"
        target.write_bytes(b"interrupted synthetic bytes")
        if self.error:
            raise self.error
        if "ALT.CSV" in str(request.url) and self.alias_error:
            raise DependencyUnavailable("Synthetic", code="HTTP_503")
        stream = io.StringIO()
        if "SDN.CSV" in str(request.url):
            csv.writer(stream).writerows(
                [
                    ["1", "Synthetic Corp", "-0-", "SYNTHETIC", *(["-0-"] * 8)],
                    ["2", "PRIVATE_PERSON_SENTINEL", "individual", "SYNTHETIC", *(["-0-"] * 8)],
                ]
            )
            body = stream.getvalue().encode()
        elif "ALT.CSV" in str(request.url):
            csv.writer(stream).writerows([["1", "1", "aka", "Synthetic Alias", "DISCARD_REMARK"]])
            body = stream.getvalue().encode()
        elif "consolidated.xml" in str(request.url):
            body = b"""<CONSOLIDATED_LIST dateGenerated="2026-09-07T00:00:00Z">
              <ENTITIES><ENTITY><DATAID>11</DATAID><VERSIONNUM>1</VERSIONNUM>
                <REFERENCE_NUMBER>QDe.011</REFERENCE_NUMBER><NAME>Synthetic UN Corp</NAME>
                <UN_LIST_TYPE>SYNTHETIC</UN_LIST_TYPE><LISTED_ON>2026-01-01</LISTED_ON>
              </ENTITY></ENTITIES></CONSOLIDATED_LIST>"""
        else:
            body = json.dumps(self.company_rows).encode()
        target.write_bytes(body)
        return FetchedResponse(
            request=request,
            observation=HttpObservation(
                request_url=request.url,
                final_url=request.url,
                content_signature=None,
                status_code=200,
                retrieved_at=datetime.now(UTC),
                duration_ms=1,
                selected_headers={},
                redirect_chain=[],
            ),
            local_spool_path=target,
            sha256=HashRef(hex_digest=hashlib.sha256(body).hexdigest()),
            size_bytes=len(body),
            detected_content_type="application/json"
            if str(request.url).endswith("json")
            else "application/xml"
            if str(request.url).endswith("xml")
            else "text/csv",
            classification="expected_data",
            warning_codes=[],
        )


def test_lookup_screening_cache_restart_and_projection_only_retention(tmp_path):
    fetch = Fetcher()
    service = OrganizationReads(tmp_path, fetcher=fetch)
    result = OrganizationLookup.model_validate(asyncio.run(service.lookup("nit", "900123456")))
    assert result.source_rows == 1 and len(fetch.calls) == 1
    screening = OrganizationScreening.model_validate(
        asyncio.run(service.screening("Synthetic Alias"))
    )
    assert screening.status == "candidates_require_review" and screening.aliases_complete
    assert len(fetch.calls) == 4
    restarted = OrganizationReads(tmp_path, fetcher=fetch)
    assert asyncio.run(restarted.lookup("nit", "900123456"))["cache_status"] == "reused"
    asyncio.run(restarted.screening("Unrelated company"))
    assert len(fetch.calls) == 4
    assert not list(service.scratch.iterdir())
    for path in (tmp_path / "objects").rglob("*"):
        if path.is_file():
            assert b"PRIVATE_PERSON_SENTINEL" not in path.read_bytes()
            assert b"DISCARD_REMARK" not in path.read_bytes()


def test_unavailable_is_not_negative_and_alias_failure_preserves_primary(tmp_path):
    fetch = Fetcher()
    fetch.alias_error = True
    service = OrganizationReads(tmp_path, fetcher=fetch)
    result = asyncio.run(service.screening("Synthetic Corp"))
    assert result["status"] == "candidates_require_review" and not result["aliases_complete"]
    assert result["errors"] == ["HTTP_503"]
    blocked = OrganizationReads(tmp_path / "blocked", fetcher=fetch)
    fetch.error = DependencyUnavailable("Synthetic", code="HTTP_403")
    result = asyncio.run(blocked.screening("Synthetic Corp"))
    assert result["status"] == "unavailable" and not result["clearance"]
    assert not list(blocked.scratch.iterdir())


@pytest.mark.parametrize("error", [asyncio.CancelledError(), TimeoutError()])
def test_lookup_cleanup_on_cancellation_and_failure(tmp_path, error):
    fetch = Fetcher()
    fetch.error = error
    service = OrganizationReads(tmp_path, fetcher=fetch)
    with pytest.raises((asyncio.CancelledError, ContractViolation)):
        asyncio.run(service.lookup("name", "Synthetic"))
    assert not list(service.scratch.iterdir())


def test_invalid_query_makes_no_network_calls(tmp_path):
    fetch = Fetcher()
    service = OrganizationReads(tmp_path, fetcher=fetch)
    with pytest.raises(ContractViolation):
        asyncio.run(service.lookup("nit", "900123456-1"))
    assert not fetch.calls


def test_nit_lookup_accepts_the_source_decimal_serialisation(tmp_path):
    # Since its 2026-09-16 update 6cat-2gcs returns numbers as "899999068.00"
    # and "2025.00" (checked 2026-10-03); the scope check compares integer forms.
    fetch = Fetcher()
    fetch.company_rows = [
        {"nit": "899999068.00", "raz_n_social": "ECOPETROL S.A.", "a_o_de_corte": "2025.00"}
    ]
    service = OrganizationReads(tmp_path, fetcher=fetch)
    result = OrganizationLookup.model_validate(asyncio.run(service.lookup("nit", "899999068")))
    (observation,) = result.observations
    assert (observation.nit, observation.source_year) == ("899999068", 2025)


def test_nit_lookup_rejects_a_source_identifier_with_a_fraction(tmp_path):
    fetch = Fetcher()
    fetch.company_rows = [
        {"nit": "899999068.50", "raz_n_social": "ECOPETROL S.A.", "a_o_de_corte": "2025.00"}
    ]
    service = OrganizationReads(tmp_path, fetcher=fetch)
    with pytest.raises(ContractViolation) as caught:
        asyncio.run(service.lookup("nit", "899999068"))
    assert caught.value.to_error_detail().code == "LOOKUP_SOURCE_INVALID"
    assert not list(service.scratch.iterdir())
