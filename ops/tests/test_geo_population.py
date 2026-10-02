"""Bounded table fetch failure paths; the normal P08 reader owns spreadsheet parsing."""

import asyncio
import hashlib
import time
from types import SimpleNamespace

import pytest
from ops.runtime.geo_city import refresh
from ops.runtime.geo_population import fetch_population, parse_population

from cpdi_contracts import IntegrityFailure
from cpdi_geography import CityRefreshJournal, layer_spec

PROJECTION = layer_spec("bogota-population-upz-2026").table_projection


class FakeTable:
    def __init__(self, spool, *, status=200, kind="expected_data", warnings=()):
        self.spool, self.status, self.kind, self.warnings = spool, status, kind, warnings
        self.calls = 0

    async def fetch(self, request, context):
        self.calls += 1
        assert str(request.url) == PROJECTION.file_url and not request.query
        assert request.max_response_bytes == 8 * 1024 * 1024
        self.spool.parent.mkdir(parents=True, exist_ok=True)
        self.spool.write_bytes(b"isolated changed body")
        return SimpleNamespace(
            observation=SimpleNamespace(status_code=self.status),
            classification=self.kind,
            warning_codes=list(self.warnings),
            local_spool_path=self.spool,
            size_bytes=self.spool.stat().st_size,
            sha256=SimpleNamespace(hex_digest=hashlib.sha256(self.spool.read_bytes()).hexdigest()),
        )

    async def close(self):
        pass


@pytest.mark.parametrize(
    "status,kind,warnings,code",
    [
        (503, "expected_data", (), "GEO_POPULATION_HTTP_INVALID"),
        (200, "html", (), "GEO_POPULATION_HTTP_INVALID"),
        (200, "expected_data", ("CONTENT_TYPE_MISMATCH",), "GEO_POPULATION_HTTP_INVALID"),
        (200, "expected_data", (), "GEO_POPULATION_FILE_CHANGED"),
    ],
)
def test_changed_unavailable_or_disguised_file_never_reaches_parser(
    tmp_path, monkeypatch, status, kind, warnings, code
):
    import ops.runtime.geo_population as module

    calls = []
    monkeypatch.setattr(module, "parse_population", lambda *args: calls.append(args))
    source = FakeTable(tmp_path / "spool.ods", status=status, kind=kind, warnings=warnings)
    with pytest.raises(IntegrityFailure) as error:
        asyncio.run(
            fetch_population(
                source,
                PROJECTION,
                tmp_path / "parser",
                "isolated-population",
                time.monotonic() + 30,
            )
        )
    assert error.value.to_error_detail().code == code
    assert not source.spool.exists() and calls == []


def test_expired_deadline_does_not_issue_network_request(tmp_path):
    source = FakeTable(tmp_path / "spool.ods")
    with pytest.raises(IntegrityFailure) as error:
        asyncio.run(
            fetch_population(
                source, PROJECTION, tmp_path, "isolated-deadline", time.monotonic() - 1
            )
        )
    assert error.value.to_error_detail().code == "GEO_DEADLINE" and source.calls == 0


def test_local_table_corruption_is_refused_before_parser(tmp_path):
    source = tmp_path / "table.ods"
    source.write_bytes(b"x" * PROJECTION.file_bytes)
    with pytest.raises(IntegrityFailure) as error:
        parse_population(source, PROJECTION, tmp_path / "parser", "isolated-corruption")
    assert error.value.to_error_detail().code == "GEO_POPULATION_FILE_CHANGED"
    assert not (tmp_path / "parser").exists()


def test_corrupt_previous_pointer_refuses_before_acquisition(tmp_path, monkeypatch):
    from ops.runtime import geo_city

    root = tmp_path / "geo"
    pointer = root / "bogota-population-upz-2026" / "current.json"
    pointer.parent.mkdir(parents=True)
    pointer.write_bytes(b"isolated previous pointer: no read or change on fetch failure")
    previous = pointer.read_bytes()
    monkeypatch.setattr(
        geo_city,
        "ManagedHttpClient",
        lambda *args, **kwargs: pytest.fail("Corrupt retained pointer must refuse acquisition"),
    )
    with pytest.raises(IntegrityFailure) as failure:
        asyncio.run(refresh(root, "bogota-population-upz-2026", 60, 256))
    assert failure.value.to_error_detail().code == "GEO_POINTER_INVALID"
    assert pointer.read_bytes() == previous
    assert not (root / ".staging").exists()


def test_first_refresh_fetch_failure_cleans_scratch_and_records_exact_failure(
    tmp_path, monkeypatch
):
    from ops.runtime import geo_city

    root = tmp_path / "geo"
    source = FakeTable(root / ".staging" / "failed.ods")
    monkeypatch.setattr(geo_city, "ManagedHttpClient", lambda *args, **kwargs: source)
    with pytest.raises(IntegrityFailure) as failure:
        asyncio.run(refresh(root, "bogota-population-upz-2026", 60, 256))
    assert failure.value.to_error_detail().code == "GEO_POPULATION_FILE_CHANGED"
    assert source.calls == 1 and not source.spool.exists()
    assert list((root / ".staging").iterdir()) == []
    assert not (root / "bogota-population-upz-2026" / "current.json").exists()
    (outcome,) = CityRefreshJournal(root).attempts("bogota-population-upz-2026")
    assert outcome.phase == "interrupted" and outcome.code == "GEO_POPULATION_FILE_CHANGED"
    assert outcome.prior is None and outcome.candidate is None


def test_fetch_cannot_exceed_its_remaining_deadline(tmp_path):
    class SlowSource:
        async def fetch(self, *args):
            await asyncio.sleep(10)

    started = time.monotonic()
    with pytest.raises(IntegrityFailure) as error:
        asyncio.run(
            fetch_population(SlowSource(), PROJECTION, tmp_path, "isolated-timeout", started + 0.01)
        )
    assert error.value.to_error_detail().code == "GEO_DEADLINE"
    assert time.monotonic() - started < 1
