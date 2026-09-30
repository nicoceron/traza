"""Keyset acquisition and reconciliation against a fake P07 client (no network)."""

from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import json
import time
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs

import pytest
from ops.runtime.geo_city import ArcGisAcquirer

from cpdi_contracts import IntegrityFailure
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

    def __init__(self, tmp: Path, ids: list[int], *, drift=None, error=None, disorder=False):
        self.tmp, self.ids, self.drift, self.error, self.disorder = tmp, ids, drift, error, disorder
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
            observation=SimpleNamespace(status_code=200),
            classification="expected_data",
            local_spool_path=path,
            size_bytes=len(raw),
            sha256=SimpleNamespace(hex_digest=hashlib.sha256(raw).hexdigest()),
        )


def run(tmp_path: Path, fake: FakeArcGis):
    spec = dataclasses.replace(SPEC, source=dataclasses.replace(SPEC.source, page_size=2))
    acquirer = ArcGisAcquirer(spec, fake, "geo-test-run-0001", time.monotonic() + 60)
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
