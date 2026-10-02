"""Current platform decisions around retained geographic reads, never artifacts."""

from cpdi_contracts.geo_capabilities import geo_capability_id
from cpdi_contracts.geo_city import GeoUnavailableLayer
from cpdi_geography import layer_spec, layer_specs


class GatedCityGeo:
    def __init__(self, delegate, gate):
        self._delegate, self._gate = delegate, gate

    def _require(self, layer_id):
        self._gate.require(geo_capability_id(layer_id))

    def _unavailable(self, layer_id):
        state = self._gate.state(geo_capability_id(layer_id))
        if state.state == "active":
            return None
        return state.customer_message or "Capa temporalmente fuera de servicio."

    def catalog(self):
        value = self._delegate.catalog()
        blocked = {}
        for spec in layer_specs():
            state = self._gate.state(geo_capability_id(spec.layer_id))
            if state.state != "active":
                blocked[spec.layer_id] = GeoUnavailableLayer(
                    layer_id=spec.layer_id,
                    city_id=spec.city.city_id,
                    title=spec.title,
                    code={
                        "quarantined": "CAPABILITY_QUARANTINED",
                        "withdrawn": "CAPABILITY_WITHDRAWN",
                        "blocked_by_meaning_review": "CAPABILITY_MEANING_BLOCKED",
                    }[state.state],
                    customer_message=state.customer_message,
                )
        cities = {item.city_id: item for item in value.cities}
        for layer_id in blocked:
            spec = layer_spec(layer_id)
            cities[spec.city.city_id] = spec.city
        return value.model_copy(
            update={
                "layers": [item for item in value.layers if item.layer_id not in blocked],
                "unavailable": [item for item in value.unavailable if item.layer_id not in blocked]
                + list(blocked.values()),
                "cities": list(cities.values()),
            }
        )

    def _read(self, method, layer_id, *args, **kwargs):
        self._require(layer_id)
        value = getattr(self._delegate, method)(layer_id, *args, **kwargs)
        self._require(layer_id)
        return value

    def tile(self, layer_id, *args, **kwargs):
        return self._read("tile", layer_id, *args, **kwargs)

    def hexbins(self, layer_id, *args, **kwargs):
        return self._read("hexbins", layer_id, *args, **kwargs)

    def retained_manifest(self, layer_id, revision_id=None):
        return self._read("retained_manifest", layer_id, revision_id)

    def retained_snapshot(self, selector):
        layers = {selector.layer_id, *selector.related_revisions}
        for layer in sorted(layers):
            self._require(layer)
        value = self._delegate.retained_snapshot(selector)
        for layer in sorted(layers):
            self._require(layer)
        return value

    def selection(self, layer_id, *args, **kwargs):
        self._require(layer_id)
        explicit = kwargs.get("related_revisions")
        if explicit is not None:
            for layer in explicit:
                self._require(layer)
            value = self._delegate.selection(layer_id, *args, **kwargs)
            for layer in explicit:
                self._require(layer)
        else:
            spec = layer_spec(layer_id)
            blocked = {}
            if spec.analytics == "census_blocks":
                for hazard in layer_specs():
                    if hazard.theme == "hazard" and hazard.city.city_id == spec.city.city_id:
                        note = self._unavailable(hazard.layer_id)
                        if note:
                            blocked[hazard.layer_id] = note
            value = self._delegate.selection(
                layer_id,
                *args,
                **kwargs,
                unavailable_related_layers=blocked,
            )
            # A concurrent decision can close a dependency while a query runs.
            for layer in value.related_revisions:
                note = self._unavailable(layer)
                if note:
                    blocked[layer] = note
            value = value.model_copy(
                update={
                    "related_revisions": {
                        key: revision
                        for key, revision in value.related_revisions.items()
                        if key not in blocked
                    },
                    "distributions": [
                        item.model_copy(
                            update={
                                "items": [],
                                "missing": None,
                                "note": "Exposición no disponible: "
                                + blocked[item.name.removeprefix("exposure_")],
                            }
                        )
                        if item.name.startswith("exposure_")
                        and item.name.removeprefix("exposure_") in blocked
                        else item
                        for item in value.distributions
                    ],
                }
            )
        self._require(layer_id)
        return value
