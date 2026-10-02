"""Operational evidence for the existing DANE aggregate, without source acquisition."""

from datetime import UTC, datetime

from cpdi_contracts import ContractViolation, canonical_json_hash
from cpdi_contracts.profile_briefs import MAX_PROFILE_BYTES, MAX_PROFILE_ROWS, PROFILE_CAPABILITY, PROJECTIONS


def dane_runtime(provider, meanings):
    proof = None
    if provider is not None:
        try:
            proof = provider.profile_proof(meanings)
        except (ContractViolation, OSError, ValueError, KeyError, TypeError):
            pass
    observed = {item.get("metric_version_id"): item for item in meanings}
    source_metadata = {}
    for meaning in meanings:
        for source in meaning.get("sources", []):
            source_metadata[source["source_key"]] = source
    value = dict(
        capability_id=PROFILE_CAPABILITY, configured=provider is not None,
        sources=[dict(source_identity="dane:" + key, role=source["title"], version=source["source_revision_id"]) for key, source in sorted(source_metadata.items())],
        budgets=[dict(name="max_artifact_bytes", value=20 * 1024 * 1024, unit="bytes"), dict(name="max_rows", value=MAX_PROFILE_ROWS, unit="rows"), dict(name="max_bytes", value=MAX_PROFILE_BYTES, unit="bytes")],
        runs=[], run_store_shared_with=[],
        contracts=[dict(mapping_id=f"dane-aggregate:{key}", contract_sha256=canonical_json_hash(observed[key]), kind="source_extension", status="executable_pinned_aggregate_projection_not_whole_source_approval", used=True) for key in PROJECTIONS if key in observed],
        gates=[
            dict(gate="schema", state="passed" if proof else "failed", code="DANE_RETAINED_PROFILE_VERIFIED" if proof else "DANE_RETAINED_PROFILE_UNAVAILABLE", detail="Proyección retenida, contratos y geografía verificados." if proof else "No se verificó la proyección retenida con sus contratos y geografía."),
            dict(gate="freshness", state="attention", code="DANE_HISTORICAL_PROJECTION", detail="Procedencia registrada el 2026-09-04; sin originales ni verificación actual del DANE."),
            dict(gate="budget", state="passed", code="RETAINED_CAPTURE_BOUNDED", detail="Lectura local acotada; no adquiere fuentes ni inicia una actualización."),
        ],
    )
    # The internal file descriptor proof is never emitted; the runtime binds the
    # retained artifact/meaning identities and repeats verification on restoration.
    return {**value, "observed_at": datetime.now(UTC).isoformat(), "index_sha256": canonical_json_hash(value)}
