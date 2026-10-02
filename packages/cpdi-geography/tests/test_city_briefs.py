"""Real retained GeoParquet/SQLite generations; fixture geometry is isolated."""

from datetime import timedelta

import pytest
from test_city_layers import NOW, block, derive, flood, publish

from cpdi_contracts import NotFound, canonical_json_dumps, canonical_json_hash
from cpdi_contracts.geo_briefs import (
    CityBriefPreview,
    CityBriefRequest,
    CityBriefSelection,
    CityBriefSnapshot,
)
from cpdi_geography import CityGeoService


def selector(manifest, label="Lugar A", lon="-74.08", lat="4.61", **updates):
    return CityBriefSelection(
        label=label,
        layer_id=manifest.layer_id,
        revision_id=manifest.revision_id,
        circle={"lon": lon, "lat": lat, "radius_m": "100"},
        **updates,
    )


def test_exact_city_pair_preview_retains_manifest_selection_and_compatible_differences(tmp_path):
    old = publish(tmp_path, [block(1, -74.08, 4.61, 120), block(2, -74.05, 4.65, 300)])
    service = CityGeoService(tmp_path, scratch=tmp_path / "serve", memory_limit_mb=256)
    request = CityBriefRequest(
        title="Dos lugares de prueba aislada",
        question="¿Qué población censal publicada tiene cada selección?",
        selections=[selector(old), selector(old, "Lugar B", "-74.05", "4.65")],
    )
    snapshots = [service.retained_snapshot(item) for item in request.selections]
    preview = CityBriefPreview.build(request, snapshots, "test-tenant", "test-actor")
    assert all(item.records()[0] == old for item in snapshots)
    population = next(row for row in preview.comparison if row.name == "persons")
    assert population.left == "120.0" and population.right == "300.0"
    assert population.difference == "180.0" and population.unit == "personas"
    assert preview.sha256 == canonical_json_hash(
        preview.model_dump(mode="json", exclude={"sha256"})
    )
    assert CityBriefPreview.model_validate_json(canonical_json_dumps(preview)) == preview
    # Publication advances the head; explicit retained capture still uses the
    # reviewed old revision and never substitutes the new population.
    publish(tmp_path, [block(1, -74.08, 4.61, 900)], now=NOW + timedelta(seconds=1))
    assert [service.retained_snapshot(item) for item in request.selections] == snapshots
    publish(tmp_path, [block(1, -74.08, 4.61, 901)], now=NOW + timedelta(seconds=2))
    with pytest.raises(NotFound) as missing:
        service.retained_snapshot(request.selections[0])
    assert missing.value.to_error_detail().code == "GEO_REVISION_UNAVAILABLE"
    # The already captured envelope is independently readable after pruning.
    assert CityBriefPreview.model_validate_json(canonical_json_dumps(preview)) == preview


def test_census_capture_pins_related_hazard_generation_instead_of_todays_head(tmp_path):
    census = publish(tmp_path, [block(1, -74.08, 4.61, 120)])
    hazard = flood(tmp_path)
    derive(tmp_path)
    service = CityGeoService(tmp_path, scratch=tmp_path / "serve", memory_limit_mb=256)
    choice = selector(census, related_revisions={hazard.layer_id: hazard.revision_id})
    saved = service.retained_snapshot(choice)
    assert saved.records()[2] == [hazard]
    flood(tmp_path, NOW + timedelta(seconds=6))
    # New hazard has no derived pair yet, but cannot replace the selected pair.
    assert service.retained_snapshot(choice) == saved
    flood(tmp_path, NOW + timedelta(seconds=7))
    with pytest.raises(NotFound):
        service.retained_snapshot(choice)


def test_city_preview_rejects_incompatible_areas_or_corrupt_bounded_json(tmp_path):
    manifest = publish(tmp_path, [block(1, -74.08, 4.61, 120)])
    service = CityGeoService(tmp_path, scratch=tmp_path / "serve", memory_limit_mb=256)
    first = selector(manifest)
    second = selector(manifest, "Lugar B", "-74.05", "4.65")
    second = CityBriefSelection.model_validate(
        {
            **second.model_dump(mode="json"),
            "circle": {**second.circle.model_dump(mode="json"), "radius_m": "200"},
        }
    )
    snapshots = [service.retained_snapshot(item) for item in (first, second)]
    with pytest.raises(ValueError, match="GEO_BRIEF_COMPARISON_INCOMPATIBLE"):
        CityBriefPreview.build(
            CityBriefRequest(title="Prueba", question="Prueba aislada", selections=[first, second]),
            snapshots,
            "test-tenant",
            "test-actor",
        )
    saved = snapshots[0].model_dump(mode="json")
    with pytest.raises(ValueError, match="GEO_BRIEF_BINDING_INVALID"):
        CityBriefSnapshot.model_validate({**saved, "selection_sha256": "c" * 64})
    with pytest.raises(ValueError):
        CityBriefSnapshot.model_validate(
            {
                **saved,
                "manifest_json": saved["manifest_json"].replace(
                    '"count_before":1', '"count_before":9'
                ),
            }
        )
    with pytest.raises(ValueError):
        CityBriefSnapshot.model_validate({**saved, "selection_json": "x" * 262_145})


def test_unavailable_hazard_is_not_opened_and_census_remains_available(tmp_path, monkeypatch):
    census = publish(tmp_path, [block(1, -74.08, 4.61, 120)])
    hazard = flood(tmp_path)
    derive(tmp_path)
    service = CityGeoService(tmp_path, scratch=tmp_path / "serve", memory_limit_mb=256)
    original = service._published

    def forbid_hazard_read(spec):
        assert spec.layer_id != hazard.layer_id, "A blocked hazard must not open retained files"
        return original(spec)

    monkeypatch.setattr(service, "_published", forbid_hazard_read)
    selection = service.selection(
        census.layer_id,
        None,
        {},
        unavailable_related_layers={
            hazard.layer_id: "No disponible: capa retirada por revisión de fuente."
        },
    )
    assert next(item for item in selection.totals if item.name == "persons").value == 120
    omitted = next(
        item for item in selection.distributions if item.name == f"exposure_{hazard.layer_id}"
    )
    assert omitted.items == [] and "retirada" in omitted.note
    assert hazard.layer_id not in selection.related_revisions
    assert service.retained_manifest(census.layer_id, census.revision_id) == census
