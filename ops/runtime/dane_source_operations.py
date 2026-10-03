"""Operator evidence for the retained DANE profile projection; it acquires nothing.

The release artifact has no refresh journal, so there are no runs to report. A passed
schema gate is a positive local verification of the exact file, definitions, reviewed
meaning contracts and geography; it is not freshness or upstream workbook proof.
"""

from datetime import UTC, datetime

from cpdi_contracts import ContractViolation, canonical_json_hash
from cpdi_contracts.geo_briefs import MAX_BRIEF_BYTES
from cpdi_contracts.profile_briefs import (
    MAX_PROFILE_ROWS,
    MAX_SNAPSHOT_BYTES,
    PROFILE_CAPABILITY,
)

VERIFIED = "DANE_RETAINED_PROFILE_VERIFIED"


def dane_runtime(profiles, contracts):
    """``profiles`` is the composed geometry owner; ``contracts`` the reviewed extensions."""

    proof, failure = None, "NOT_CONFIGURED"
    if profiles is not None:
        try:
            if contracts is None:
                raise ContractViolation(
                    "Reviewed meaning contracts are unavailable.",
                    code="PROFILE_BRIEF_SOURCE_UNAVAILABLE",
                )
            proof = profiles.profile_proof(contracts)
        except ContractViolation as error:
            failure = error.to_error_detail().code
    sources = {
        source["source_key"]: source for entry in contracts or [] for source in entry["sources"]
    }
    schema = {
        "gate": "schema",
        "state": "passed" if proof else "failed" if profiles is not None else "not_evaluated",
        "code": VERIFIED if proof else failure,
        "detail": "Proyección retenida, definiciones, contratos y geografía verificados."
        if proof
        else "No hay verificación positiva vigente de la proyección retenida.",
    }
    value = {
        "capability_id": PROFILE_CAPABILITY,
        "configured": profiles is not None,
        "sources": [
            {
                "source_identity": f"dane:{key}",
                "role": source["title"],
                "version": source["source_revision_id"],
            }
            for key, source in sorted(sources.items())
        ],
        "budgets": [
            {"name": "max_selected_rows", "value": MAX_PROFILE_ROWS, "unit": "rows"},
            {"name": "max_snapshot_bytes", "value": MAX_SNAPSHOT_BYTES, "unit": "bytes"},
            {"name": "max_pack_bytes", "value": MAX_BRIEF_BYTES, "unit": "bytes"},
        ],
        "runs": [],
        "run_store_shared_with": [],
        "contracts": [
            {
                "mapping_id": entry["mapping_id"],
                "contract_sha256": canonical_json_hash(entry),
                "kind": "source_extension",
                "status": str(entry["state"])[:120],
                "used": True,
            }
            for entry in contracts or []
        ],
        "gates": [
            schema,
            {
                "gate": "freshness",
                "state": "attention",
                "code": "DANE_HISTORICAL_PROJECTION",
                "detail": "Procedencia registrada el 2026-09-04; sin archivos originales ni "
                "verificación actual del DANE.",
            },
            {
                "gate": "budget",
                "state": "not_evaluated",
                "code": "LOCAL_RETAINED_READ",
                "detail": "Lectura local acotada; no adquiere fuentes ni inicia una actualización.",
            },
        ],
    }
    # The index binds the verified proof, so restoration can require the same one.
    return {
        **value,
        "observed_at": datetime.now(UTC).isoformat(),
        "index_sha256": canonical_json_hash({**value, "proof": proof}),
    }
