"""Real API/P05 decisions gate synthetic retained geo artifacts on every request."""

from types import SimpleNamespace

import pytest
from test_geo_routes import published_service
from test_operations_routes import application, client_for

from cpdi_api.capability_gate import CapabilityGate
from cpdi_api.geo_capability_gate import GatedCityGeo
from cpdi_contracts import DependencyUnavailable, MutationContext
from cpdi_contracts.geo_briefs import CityBriefSelection
from cpdi_contracts.geo_city import GeoDistribution, GeoDistributionItem
from cpdi_contracts.source_operations import CapabilityDecisionCommand

PRIMARY = "geo:bogota-census-2018"
HAZARD = "geo:bogota-hazard-flood"
COMMAND = {
    "action": "quarantine",
    "reason": "Isolated geographic source review.",
    "customer_message": "La capa geográfica está en revisión.",
}


def close(api_bundle, capability):
    context = MutationContext(
        trace_id="isolated-geo-control",
        principal_id="admin-a",
        tenant_id="tenant-a",
        purpose_code="test",
        idempotency_key="close-" + capability,
    )
    with api_bundle.state.write(context) as session:
        return session.source_operations.decide(
            capability, CapabilityDecisionCommand(**COMMAND), context, gates=[], index_sha256=None
        )


def test_quarantine_uses_existing_operator_permission_and_gates_cached_revision(
    api_bundle, tmp_path
):
    manifest, geo = published_service(tmp_path)
    client = application(api_bundle, city_geo=geo)
    steward = client_for(api_bundle, "data_steward", "geo-control-steward")
    path = f"/v1/source-operations/capabilities/{PRIMARY}/decisions"
    assert (
        client.post(
            path, json=COMMAND, headers={**api_bundle.auth, "Idempotency-Key": "denied-geo"}
        ).status_code
        == 403
    )
    tile = f"/v1/geo/layers/bogota-census-2018/tiles/{manifest.revision_id}/14/4820/7981"
    assert client.get(tile, headers=api_bundle.auth).status_code == 200
    response = client.post(
        path, json=COMMAND, headers={**steward, "Idempotency-Key": "geo-quarantine"}
    )
    assert response.status_code == 200, response.text
    assert (
        client.post(
            path, json=COMMAND, headers={**steward, "Idempotency-Key": "geo-quarantine"}
        ).json()
        == response.json()
    )
    assert (
        client.post(
            path, json=COMMAND, headers={**steward, "Idempotency-Key": "geo-stale"}
        ).status_code
        == 409
    )
    for path in (tile, "/v1/geo/layers/bogota-census-2018/selection"):
        blocked = client.get(path, headers=api_bundle.auth)
        assert blocked.status_code == 503
        assert blocked.json()["error"]["code"] == "CAPABILITY_QUARANTINED"
    catalog = client.get("/v1/geo/catalog", headers=api_bundle.auth)
    assert catalog.status_code == 200
    assert catalog.headers["cache-control"] == "no-store"
    assert catalog.json()["layers"] == []
    assert catalog.json()["unavailable"][0]["customer_message"] == COMMAND["customer_message"]
    # The immutable artifact remains intact; only the managed serving path closes.
    assert geo.retained_manifest(manifest.layer_id, manifest.revision_id) == manifest


def test_primary_quarantine_during_query_discards_success(api_bundle, tmp_path):
    _manifest, geo = published_service(tmp_path)
    original = geo.selection

    def concurrent(*args, **kwargs):
        value = original(*args, **kwargs)
        close(api_bundle, PRIMARY)
        return value

    geo.selection = concurrent
    result = application(api_bundle, city_geo=geo).get(
        "/v1/geo/layers/bogota-census-2018/selection", headers=api_bundle.auth
    )
    assert result.status_code == 503
    assert result.json()["error"]["code"] == "CAPABILITY_QUARANTINED"


def test_hazard_closure_at_return_preserves_census_without_zero_risk(api_bundle, tmp_path):
    _manifest, geo = published_service(tmp_path)
    original = geo.selection
    hazard = HAZARD.removeprefix("geo:")

    def concurrent(*args, **kwargs):
        value = original(*args, **kwargs)
        close(api_bundle, HAZARD)
        return value.model_copy(
            update={
                "related_revisions": {hazard: "20260930T120000Z-0123456789ab"},
                "distributions": [
                    *value.distributions,
                    GeoDistribution(
                        name="exposure_" + hazard,
                        label="Exposición aislada de prueba",
                        kind="category",
                        unit="personas",
                        items=[GeoDistributionItem(key="high", label="Alta", value=30)],
                    ),
                ],
            }
        )

    geo.selection = concurrent
    client = application(api_bundle, city_geo=geo)
    result = client.get("/v1/geo/layers/bogota-census-2018/selection", headers=api_bundle.auth)
    assert result.status_code == 200, result.text
    assert result.json()["count"] == 3
    assert result.json()["related_revisions"] == {}
    exposure = result.json()["distributions"][-1]
    assert exposure["items"] == [] and exposure["missing"] is None
    assert "no disponible" in exposure["note"]
    catalog = client.get("/v1/geo/catalog", headers=api_bundle.auth).json()
    assert [item["layer_id"] for item in catalog["layers"]] == ["bogota-census-2018"]
    assert [item["layer_id"] for item in catalog["unavailable"]] == [hazard]


def test_explicit_capture_never_omits_a_blocked_related_layer(api_bundle):
    selector = CityBriefSelection(
        label="Isolated exact capture",
        layer_id="bogota-census-2018",
        revision_id="20260930T120000Z-0123456789ab",
        circle=None,
        related_revisions={"bogota-hazard-flood": "20260930T120000Z-abcdef012345"},
    )
    calls = []

    def concurrent(selected):
        assert selected == selector
        calls.append(selected)
        close(api_bundle, HAZARD)
        return object()

    guarded = GatedCityGeo(
        SimpleNamespace(retained_snapshot=concurrent), CapabilityGate(api_bundle.state)
    )
    with pytest.raises(DependencyUnavailable):
        guarded.retained_snapshot(selector)
    assert len(calls) == 1  # The late decision rejects even a completed capture.
    with pytest.raises(DependencyUnavailable):
        guarded.retained_snapshot(selector)
    assert len(calls) == 1  # An already blocked dependency is never read or dropped.
