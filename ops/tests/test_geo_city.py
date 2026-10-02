"""Keyset acquisition and reconciliation against a fake P07 client (no network)."""

from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import json
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs

import pytest
from ops.runtime.geo_city import ArcGisAcquirer

from cpdi_contracts import IntegrityFailure, RetryableOperationFailure
from cpdi_geography import FeatureStager, layer_spec

SPEC = layer_spec("bogota-buildings")
FIELDS = [
    {"name": "OBJECTID", "type": "esriFieldTypeOID"},
    *({"name": item.source, "type": "esriFieldTypeString"} for item in SPEC.fields),
]


def feature(oid: int) -> dict:
    properties = {item.source: 1 for item in SPEC.fields}
    properties.update(OBJECTID=oid, CONCODIGO=f"C{oid}", LOTECODIGO="L", CONALTURA=6.5)
    ring = [[-74.08, 4.61], [-74.0795, 4.61], [-74.0795, 4.6105], [-74.08, 4.61]]
    return {
        "type": "Feature",
        "id": oid,
        "properties": properties,
        "geometry": {"type": "Polygon", "coordinates": [ring]},
    }


class FakeArcGis:
    """Serves a sparse object-ID layer; optional faults emulate source drift."""

    def __init__(
        self, tmp: Path, ids: list[int], *, drift=None, error=None, disorder=False, max_rows=None
    ):
        self.tmp, self.ids, self.drift, self.error, self.disorder = tmp, ids, drift, error, disorder
        self.max_rows = max_rows
        self.counts = 0
        self.queries: list[dict] = []

    async def fetch(self, request, context):
        query = {
            key: values[0]
            for key, values in parse_qs("&".join(f"{k}={v}" for k, v in request.query)).items()
        }
        self.queries.append(query)
        if str(request.url).endswith("/0"):
            body = {
                "id": 0,
                "fields": FIELDS,
                "maxRecordCount": 2000,
                "geometryType": "esriGeometryPolygon",
                "objectIdField": "OBJECTID",
                "advancedQueryCapabilities": {"supportsOrderBy": True},
            }
        elif query.get("returnCountOnly") == "true":
            self.counts += 1
            body = {"count": len(self.ids) + (1 if self.drift and self.counts > 1 else 0)}
        else:
            if self.max_rows and int(query["resultRecordCount"]) > self.max_rows:
                # Emulates a gateway that fails on heavy pages.
                raise RetryableOperationFailure(
                    "gateway timeout", code="RETRYABLE_OPERATION_FAILURE"
                )
            last = int(query["where"].rsplit(">", 1)[1])
            page = [oid for oid in self.ids if oid > last][: int(query["resultRecordCount"])]
            if self.disorder:
                page = page[::-1]
            body = self.error or {
                "type": "FeatureCollection",
                "features": [feature(oid) for oid in page],
            }
        raw = json.dumps(body).encode()
        path = self.tmp / f"spool-{len(self.queries)}"
        path.write_bytes(raw)
        return SimpleNamespace(
            observation=SimpleNamespace(
                status_code=200,
                request_url=str(request.url),
                final_url=str(request.url),
                redirect_chain=[],
                retrieved_at=datetime.now(UTC),
            ),
            classification="expected_data",
            warning_codes=[],
            local_spool_path=path,
            size_bytes=len(raw),
            sha256=SimpleNamespace(hex_digest=hashlib.sha256(raw).hexdigest()),
        )


def run(tmp_path: Path, fake: FakeArcGis):
    spec = dataclasses.replace(SPEC, source=dataclasses.replace(SPEC.source, page_size=2))
    acquirer = ArcGisAcquirer(
        spec, fake, "geo-bogota-buildings-123456789abc", time.monotonic() + 60
    )
    with FeatureStager(spec, tmp_path / "staging.parquet") as stager:
        result = asyncio.run(acquirer.acquire(stager))
    return result, stager


def test_keyset_paging_reconciles_sparse_identifiers(tmp_path: Path) -> None:
    fake = FakeArcGis(tmp_path, [3, 90, 91, 5000, 47_118_034])
    result, stager = run(tmp_path, fake)
    assert stager.rows == 5 and result.pages == 3
    assert result.count_before == result.count_after == 5
    wheres = [q["where"] for q in fake.queries if "orderByFields" in q]
    assert wheres == [
        "(1=1) AND OBJECTID > -1",
        "(1=1) AND OBJECTID > 90",
        "(1=1) AND OBJECTID > 5000",
        "(1=1) AND OBJECTID > 47118034",
    ]
    # Spool files are removed as soon as each page is staged.
    assert not list(tmp_path.glob("spool-*"))


@pytest.mark.parametrize(
    ("fake_options", "code"),
    [
        ({"drift": True}, "GEO_SOURCE_CHANGED"),
        ({"error": {"error": {"code": 500, "message": "Unable to complete"}}}, "GEO_SOURCE_ERROR"),
        ({"disorder": True}, "GEO_SOURCE_ORDER_VIOLATED"),
    ],
)
def test_source_faults_abort_without_partial_revision(tmp_path: Path, fake_options, code) -> None:
    with pytest.raises(IntegrityFailure) as failure:
        run(tmp_path, FakeArcGis(tmp_path, [1, 2, 3], **fake_options))
    assert failure.value.to_error_detail().code == code
    assert not (tmp_path / "staging.parquet").exists()


def test_schema_drift_is_rejected_before_paging(tmp_path: Path) -> None:
    fake = FakeArcGis(tmp_path, [1])
    original = list(FIELDS)
    FIELDS[:] = [item for item in FIELDS if item["name"] != "CONALTURA"]
    try:
        with pytest.raises(IntegrityFailure) as failure:
            run(tmp_path, fake)
    finally:
        FIELDS[:] = original
    assert failure.value.to_error_detail().code == "GEO_SOURCE_SCHEMA_CHANGED"
    assert not any("orderByFields" in query for query in fake.queries)


def test_refresh_discards_staging_abandoned_by_a_killed_run(tmp_path: Path, monkeypatch) -> None:
    from ops.runtime import geo_city

    abandoned = tmp_path / ".staging" / "bogota-buildings-killed"
    abandoned.mkdir(parents=True)
    (abandoned / "staging.parquet").write_bytes(b"partial")

    class Stop(Exception):
        pass

    def stop(*args, **kwargs):
        raise Stop

    monkeypatch.setattr(geo_city, "ManagedHttpClient", stop)
    with pytest.raises(Stop):
        asyncio.run(geo_city.refresh(tmp_path, "bogota-buildings", 60, 512))
    assert not abandoned.exists()


def test_heavy_pages_are_retried_with_smaller_pages_for_the_same_window(tmp_path: Path) -> None:
    spec = dataclasses.replace(SPEC, source=dataclasses.replace(SPEC.source, page_size=200))
    fake = FakeArcGis(tmp_path, list(range(1, 131)), max_rows=50)
    acquirer = ArcGisAcquirer(spec, fake, "geo-test-run-0002", time.monotonic() + 60)
    with FeatureStager(spec, tmp_path / "staging.parquet") as stager:
        result = asyncio.run(acquirer.acquire(stager))
    assert (stager.rows, acquirer.page_size, acquirer.page_reductions) == (130, 50, 2)
    assert result.pages == 3 and result.count_after == 130


def test_page_reduction_stops_at_the_floor(tmp_path: Path) -> None:
    spec = dataclasses.replace(SPEC, source=dataclasses.replace(SPEC.source, page_size=100))
    acquirer = ArcGisAcquirer(
        spec, FakeArcGis(tmp_path, [1, 2], max_rows=3), "geo-test-run-0003", time.monotonic() + 60
    )
    with (
        pytest.raises(RetryableOperationFailure),
        FeatureStager(spec, tmp_path / "s.parquet") as stager,
    ):
        asyncio.run(acquirer.acquire(stager))
    assert acquirer.page_size == 5


def test_hazard_layers_request_the_reviewed_server_side_generalization(tmp_path: Path) -> None:
    hazard = layer_spec("bogota-hazard-landslide")
    acquirer = ArcGisAcquirer(
        hazard, FakeArcGis(tmp_path, []), "geo-test-run-0004", time.monotonic() + 60
    )
    assert acquirer._generalization() == [("maxAllowableOffset", "0.000002246")]
    assert (
        ArcGisAcquirer(SPEC, FakeArcGis(tmp_path, []), "geo-test-run-0005", 0)._generalization()
        == []
    )


def _publish(root: Path, layer_id: str, features: list[dict]) -> None:
    from datetime import timedelta

    from cpdi_contracts.geo_city import GeoAcquisition
    from cpdi_geography import CityLayerStore, FeatureStager, build_revision, layer_spec

    spec, now = layer_spec(layer_id), datetime(2026, 9, 30, 12, tzinfo=UTC)
    work = root / ".work" / layer_id
    with FeatureStager(spec, work / "staging.parquet") as stager:
        stager.add(features)
    manifest, built = build_revision(
        spec,
        staging=work / "staging.parquet",
        stager=stager,
        acquisition=GeoAcquisition(
            source_metadata_sha256="a" * 64,
            count_before=len(features),
            count_after=len(features),
            pages=1,
            page_receipts_sha256="b" * 64,
            retrieved_from=now - timedelta(minutes=1),
            retrieved_to=now,
        ),
        work=work / "revision",
        scratch=work / "duck",
        memory_limit_mb=256,
        now=now,
    )
    CityLayerStore(root).publish(manifest, built)


def test_derive_command_completes_census_hazard_pairs_and_status_reports_them(
    tmp_path: Path, capsys
) -> None:
    from ops.runtime import geo_city

    from cpdi_geography import layer_spec

    ring = [
        [-74.081, 4.609],
        [-74.077, 4.609],
        [-74.077, 4.613],
        [-74.081, 4.613],
        [-74.081, 4.609],
    ]
    census = {item.source: 0 for item in layer_spec("bogota-census-2018").fields}
    census.update(COD_DANE_A="1100100000000000000001", TP27_PERSO=12)
    block = [[-74.0795, 4.6105], [-74.0790, 4.6105], [-74.0790, 4.6110], [-74.0795, 4.6110]]
    _publish(
        tmp_path,
        "bogota-census-2018",
        [
            {
                "id": 1,
                "properties": census,
                "geometry": {"type": "Polygon", "coordinates": [[*block, block[0]]]},
            }
        ],
    )
    assert geo_city.main(["status", "--root", str(tmp_path)]) == 0
    before = json.loads(capsys.readouterr().out)["exposure"]
    assert {item["state"] for item in before} == {"waiting_for_publication"}
    _publish(
        tmp_path,
        "bogota-hazard-flood",
        [
            {
                "id": 1,
                "properties": {"categorizacion_amenaza": 3, "clase_suelo": "Urbano"},
                "geometry": {"type": "Polygon", "coordinates": [ring]},
            }
        ],
    )
    assert geo_city.main(["derive", "--root", str(tmp_path), "--memory-mb", "256"]) == 0
    receipt = json.loads(capsys.readouterr().out)
    derived = [item for item in receipt["exposure"] if item["status"] == "derived"]
    assert [(item["anchors"], item["zones"], item["assigned"]) for item in derived] == [
        ("bogota-census-2018", "bogota-hazard-flood", 1)
    ]
    assert geo_city.main(["status", "--root", str(tmp_path)]) == 0
    states = {
        item["zones"]: item["state"] for item in json.loads(capsys.readouterr().out)["exposure"]
    }
    assert states["bogota-hazard-flood"] == "derived"
    assert states["bogota-hazard-ponding"] == "waiting_for_publication"
