"""Derive geo operator evidence from existing P14 specifications and retained data."""

from datetime import UTC, datetime

from cpdi_contracts import ContractViolation, canonical_json_hash
from cpdi_contracts.geo_capabilities import geo_capability_id, geo_layer_id
from cpdi_geography import layer_spec


def geo_meaning_contract(layer_id):
    spec = layer_spec(layer_id)
    source = spec.source_descriptor()
    return {
        "mapping_id": geo_capability_id(layer_id),
        "source_identity": source.service_url,
        "status": "reviewed_retained_geo_specification",
        "spec_sha256": spec.spec_sha256,
        "grain": f"{spec.geometry_kind}; {spec.analytics}",
        "statistical_scope": source.scope_filter,
        "serving_scope": spec.description,
        "scope": spec.city.city_id,
        "time_basis": source.content_period,
        "fields": [
            {"source": field.source, "target": field.name, "unit": field.unit}
            for field in spec.fields
        ],
        "documentation": [source.landing_page, *([source.terms_url] if source.terms_url else [])],
        "warnings": [source.content_period, *spec.method_notes],
        "source": source.model_dump(mode="json"),
        "boundary_source": spec.source.descriptor().model_dump(mode="json")
        if spec.table_projection
        else None,
    }


def geo_runtime(capability_id, service):
    # Keep the normal acquisition byte bound with its P22 owner.
    from ops.runtime.geo_city import PAGE_BYTES

    spec = layer_spec(geo_layer_id(capability_id))
    contract = geo_meaning_contract(spec.layer_id)
    source = spec.source_descriptor()
    manifest, error = None, None
    if service is not None:
        try:
            manifest = service.retained_manifest(spec.layer_id)
            if manifest.layer_id != spec.layer_id or manifest.spec_sha256 != spec.spec_sha256:
                raise ValueError("GEO_SPEC_BINDING_INVALID")
        except (ContractViolation, OSError, ValueError) as failure:
            manifest = None
            error = (
                failure.to_error_detail().code
                if isinstance(failure, ContractViolation)
                else "GEO_LAYER_INTEGRITY"
            )
    sources = [
        {
            "source_identity": source.service_url,
            "role": source.title,
            "version": manifest.revision_id if manifest else None,
        }
    ]
    if spec.table_projection:
        sources.append(
            {
                "source_identity": spec.source.service_url,
                "role": "Geometría de las UPZ; correspondencia exacta declarada",
                "version": spec.spec_sha256,
            }
        )
    schema = {
        "gate": "schema",
        "state": "passed" if manifest else "failed" if error else "not_evaluated",
        "code": "GEO_RETAINED_REVISION_VERIFIED" if manifest else error or "NOT_CONFIGURED",
        "detail": "Revisión retenida, especificación y hashes de archivos verificados."
        if manifest
        else "No hay prueba vigente de una revisión retenida servible.",
    }
    value = {
        "capability_id": capability_id,
        "configured": service is not None,
        "sources": sources,
        "budgets": [
            {"name": "max_response_bytes", "value": PAGE_BYTES, "unit": "bytes"},
            {"name": "page_rows", "value": spec.source.page_size, "unit": "rows"},
            {"name": "feature_id_limit", "value": spec.feature_id_limit, "unit": "rows"},
        ],
        "runs": [],
        "geo_refresh": {
            "accepted": {
                "layer_id": manifest.layer_id,
                "revision_id": manifest.revision_id,
                "manifest_sha256": manifest.sha256,
            }
            if manifest
            else None,
            "attempts": [
                item.model_dump(mode="json") for item in service.refresh_attempts(spec.layer_id)
            ]
            if service is not None
            else [],
        },
        "run_store_shared_with": [],
        "contracts": [
            {
                "mapping_id": capability_id,
                "contract_sha256": canonical_json_hash(contract),
                "kind": "source_semantic_contract",
                "status": contract["status"],
                "used": True,
            }
        ],
        "gates": [
            schema,
            {
                "gate": "freshness",
                "state": "not_evaluated",
                "code": "RETAINED_EDITION",
                "detail": source.content_period[:300],
            },
            {
                "gate": "budget",
                "state": "not_evaluated",
                "code": "LOCAL_RETAINED_READ",
                "detail": "Lectura local acotada; no ejecuta una actualización de fuente.",
            },
        ],
    }
    # Bind the exact verified manifest and attempt receipts in the index hash;
    # this does not suggest a transaction across files and P05.
    return {
        **value,
        "observed_at": datetime.now(UTC).isoformat(),
        "index_sha256": canonical_json_hash(
            {**value, "manifest_sha256": manifest.sha256 if manifest else None}
        ),
    }
