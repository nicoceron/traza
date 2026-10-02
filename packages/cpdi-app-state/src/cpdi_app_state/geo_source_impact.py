"""Exact layer dependencies of integrity-verified retained city brief evidence."""

from cpdi_contracts.geo_briefs import CityBriefPreview
from cpdi_contracts.geo_capabilities import GEO_LAYER_IDS, geo_capability_id


def geo_evidence_capabilities(evidence, tenant_id):
    if evidence.kind != "market" or evidence.payload.get("schema_version") != "city-brief/1":
        return frozenset()
    try:
        brief = CityBriefPreview.model_validate(evidence.payload)
    except ValueError:
        # Unknown/invalid private evidence is explicitly unassessed; never clean.
        return frozenset()
    if brief.tenant_id != tenant_id:
        return frozenset()
    layers = {
        layer
        for snapshot in brief.snapshots
        for layer in (snapshot.selector.layer_id, *snapshot.selector.related_revisions)
    }
    if not layers.issubset(GEO_LAYER_IDS):
        return frozenset()
    return frozenset(geo_capability_id(layer) for layer in layers)
