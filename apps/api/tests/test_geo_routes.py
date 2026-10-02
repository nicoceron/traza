"""Geo routes over a synthetic, test-only published census revision."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from cpdi_api import create_app
from cpdi_contracts.geo_city import GeoAcquisition
from cpdi_geography import (
    CityGeoService,
    CityLayerStore,
    FeatureStager,
    build_revision,
    layer_spec,
)

NOW = datetime(2026, 9, 30, 12, tzinfo=UTC)


def published_service(root):
    spec = layer_spec("bogota-census-2018")
    features = []
    for fid, (lon, lat, persons) in enumerate(
        [(-74.0800, 4.6100, 120), (-74.0790, 4.6110, 80), (-74.0500, 4.6500, 300)], start=1
    ):
        properties = {item.source: 0 for item in spec.fields}
        properties.update(COD_DANE_A=f"block-{fid}", TP27_PERSO=persons)
        ring = [
            [lon, lat],
            [lon + 8e-4, lat],
            [lon + 8e-4, lat + 8e-4],
            [lon, lat + 8e-4],
            [lon, lat],
        ]
        features.append(
            {
                "id": fid,
                "properties": properties,
                "geometry": {"type": "Polygon", "coordinates": [ring]},
            }
        )
    staging = root / "work" / "staging.parquet"
    with FeatureStager(spec, staging) as stager:
        stager.add(features)
    manifest, built = build_revision(
        spec,
        staging=staging,
        stager=stager,
        acquisition=GeoAcquisition(
            source_metadata_sha256="a" * 64,
            count_before=3,
            count_after=3,
            pages=1,
            page_receipts_sha256="b" * 64,
            retrieved_from=NOW - timedelta(minutes=1),
            retrieved_to=NOW,
        ),
        work=root / "work" / "revision",
        scratch=root / "duck",
        memory_limit_mb=256,
        now=NOW,
    )
    CityLayerStore(root / "geo").publish(manifest, built)
    return manifest, CityGeoService(root / "geo", scratch=root / "serve", memory_limit_mb=256)


def client_for(api_bundle, city_geo):
    services = replace(api_bundle.services, city_geo=city_geo)
    return TestClient(create_app(api_bundle.settings, services))


def test_geo_routes_are_authorized_and_unconfigured_is_explicit(api_bundle):
    with client_for(api_bundle, None) as client:
        assert client.get("/v1/geo/catalog").status_code == 401
        response = client.get("/v1/geo/catalog", headers=api_bundle.auth)
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "GEO_LAYERS_DISABLED"


def test_catalog_selection_and_tiles(api_bundle, tmp_path):
    manifest, service = published_service(tmp_path)
    with client_for(api_bundle, service) as client:
        catalog = client.get("/v1/geo/catalog", headers=api_bundle.auth)
        assert catalog.status_code == 200, catalog.text
        layer = catalog.json()["layers"][0]
        assert layer["revision_id"] == manifest.revision_id and layer["row_count"] == 3
        assert layer["source"]["content_period"].startswith("Censo")

        near = client.get(
            "/v1/geo/layers/bogota-census-2018/selection?lon=-74.0795&lat=4.6105&radius_m=250",
            headers=api_bundle.auth,
        )
        assert near.status_code == 200, near.text
        body = near.json()
        assert body["count"] == 2 and body["feature_ids"] == [1, 2]
        assert {item["name"]: item["value"] for item in body["totals"]}["persons"] == 200
        pinned = client.get(
            f"/v1/geo/layers/bogota-census-2018/selection?revision={manifest.revision_id}",
            headers=api_bundle.auth,
        )
        assert pinned.status_code == 200, pinned.text
        assert pinned.json()["revision_id"] == manifest.revision_id
        assert pinned.json()["count"] == 3
        invalid_revision = client.get(
            "/v1/geo/layers/bogota-census-2018/selection?revision=latest",
            headers=api_bundle.auth,
        )
        assert invalid_revision.status_code == 422

        base = f"/v1/geo/layers/bogota-census-2018/tiles/{manifest.revision_id}"
        tile = client.get(f"{base}/14/4820/7981", headers=api_bundle.auth)
        assert tile.status_code == 200
        assert tile.headers["content-type"] == "application/vnd.mapbox-vector-tile"
        assert tile.headers["cache-control"] == "public, max-age=31536000, immutable"
        empty = client.get(f"{base}/14/0/0", headers=api_bundle.auth)
        assert empty.status_code == 204


def test_invalid_geo_requests_fail_closed(api_bundle, tmp_path):
    _, service = published_service(tmp_path)
    with client_for(api_bundle, service) as client:
        for path, code in [
            ("/v1/geo/catalog?extra=1", "GEO_QUERY_INVALID"),
            ("/v1/geo/layers/bogota-census-2018/selection?lon=-74&lat=4.6", "GEO_CIRCLE_INVALID"),
            (
                "/v1/geo/layers/bogota-census-2018/selection?lon=-74&lat=4.6&radius_m=9000",
                "GEO_RADIUS_TOO_LARGE",
            ),
            ("/v1/geo/layers/bogota-census-2018/selection?floors=1,2", "GEO_QUERY_INVALID"),
            ("/v1/geo/layers/atlantis-census/selection", "GEO_LAYER_UNKNOWN"),
            ("/v1/geo/layers/bogota-buildings/selection", "GEO_LAYER_UNPUBLISHED"),
            (
                "/v1/geo/layers/bogota-census-2018/selection"
                "?revision=20200101T000000Z-000000000000",
                "GEO_REVISION_UNAVAILABLE",
            ),
            (
                "/v1/geo/layers/bogota-census-2018/hexbins?resolution=9"
                "&west=-74.2&south=4.5&east=-74.0&north=4.7",
                "GEO_HEXBIN_UNSUPPORTED",
            ),
        ]:
            response = client.get(path, headers=api_bundle.auth)
            assert 400 <= response.status_code < 500, (path, response.text)
            assert response.json()["error"]["code"] == code, path
        retired = client.get(
            "/v1/geo/layers/bogota-census-2018/tiles/20200101T000000Z-000000000000/14/1/1",
            headers=api_bundle.auth,
        )
        assert retired.status_code >= 400


def test_vector_tiles_use_their_own_admission_bucket():
    import asyncio

    from cpdi_api.middleware import RequestBoundaryMiddleware, SlidingWindowLimiter

    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    middleware = RequestBoundaryMiddleware(
        app,
        max_request_bytes=1024,
        max_concurrent_requests=4,
        allowed_origins=frozenset(),
        rate_limiter=SlidingWindowLimiter(limit=2),
        tile_rate_limiter=SlidingWindowLimiter(limit=5),
        monotonic=lambda: 0.0,
    )

    async def status(path):
        sent = []

        async def send(message):
            sent.append(message)

        async def receive():
            return {"type": "http.request", "body": b""}

        scope = {
            "type": "http",
            "method": "GET",
            "path": path,
            "headers": [],
            "client": ("10.0.0.1", 1),
        }
        await middleware(scope, receive, send)
        return sent[0]["status"]

    tile = "/v1/geo/layers/bogota-census-2018/tiles/20260930T120000Z-0123456789ab/14/4820/7981"

    async def scenario():
        first = await asyncio.gather(
            *(status(tile) for _ in range(5)), *(status("/v1/geo/catalog") for _ in range(2))
        )
        return first, await status(tile), await status("/v1/geo/catalog")

    burst, next_tile, next_request = asyncio.run(scenario())
    assert burst == [200] * 7
    assert (next_tile, next_request) == (429, 429)


def test_population_projection_api_binds_source_join_and_complete_zone_scope(api_bundle, tmp_path):
    import runpy
    from pathlib import Path

    helpers = runpy.run_path(
        str(
            Path(__file__).resolve().parents[3]
            / "packages/cpdi-geography/tests/test_city_population.py"
        )
    )
    manifest, built = helpers["build_population"](tmp_path / "build")
    CityLayerStore(tmp_path / "geo").publish(manifest, built)
    service = CityGeoService(tmp_path / "geo", scratch=tmp_path / "serve", memory_limit_mb=256)
    with client_for(api_bundle, service) as client:
        catalog = client.get("/v1/geo/catalog", headers=api_bundle.auth)
        assert catalog.status_code == 200
        layer = catalog.json()["layers"][0]
        assert layer["analytics"] == "population_zones" and layer["row_count"] == 112
        assert layer["table_join"]["table_url"] == layer["source"]["service_url"]
        assert layer["table_join"]["boundary_acquisition"]["count_after"] == 112
        response = client.get(
            f"/v1/geo/layers/{manifest.layer_id}/selection?revision={manifest.revision_id}",
            headers=api_bundle.auth,
        )
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["circle"] is None and result["count"] == 112
        assert result["totals"][1]["value"] == 112 * 54
        assert "Cabecera Municipal" in result["method"] and result["related_revisions"] == {}
