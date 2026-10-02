"""Trusted retained-geo incident observation and exact fresh restoration proofs."""

import asyncio
import time
import uuid

from cpdi_contracts import (
    ContractViolation,
    DependencyUnavailable,
    MutationContext,
    canonical_json_hash,
)
from cpdi_contracts.geo_capabilities import geo_capability_id, geo_layer_id
from cpdi_contracts.geo_integrity import GeoArtifactEvidence
from cpdi_contracts.source_incidents import (
    GeoIntegrityFailure,
    GeoIntegrityProof,
    SchemaRestoreProof,
    incident_snapshot,
)
from cpdi_geography import layer_spec


class GeoIntegrityMonitor:
    def __init__(self, state, clock):
        self.state, self.clock = state, clock

    def __call__(self, evidence, confirm):
        evidence = GeoArtifactEvidence.model_validate(evidence.model_dump(mode="json"))
        if layer_spec(evidence.layer_id).spec_sha256 != evidence.spec_sha256:
            raise ContractViolation("Geo specification changed.", code="GEO_LAYER_INTEGRITY")
        capability = geo_capability_id(evidence.layer_id)
        observation = GeoIntegrityFailure(
            capability_id=capability,
            source_id=f"{capability}:{evidence.revision_id}",
            expected_schema_sha256=evidence.spec_sha256,
            revision_id=evidence.revision_id,
            manifest_sha256=evidence.manifest_sha256,
            evidence=evidence,
            observation_id=f"geo-integrity:{uuid.uuid4()}",
            observed_at=self.clock.now_utc(),
        )
        context = MutationContext(
            trace_id=observation.observation_id,
            principal_id="source-monitor",
            purpose_code="source_integrity_monitor",
            idempotency_key="integrity-" + canonical_json_hash(observation),
        )
        try:
            with self.state.write(context) as session:
                # Identity verification remains owned by P14. Hold the normal writer
                # before accepting the exact stable filesystem observation.
                confirm()
                return session.source_incidents.record(observation, context)
        except Exception:
            raise DependencyUnavailable(
                "Source incident persistence is unavailable.",
                code="SOURCE_INCIDENT_STORE_UNAVAILABLE",
            ) from None


async def revalidate_geo_integrity(service, capability_id, incidents, now):
    if service is None or not incidents:
        raise ContractViolation(
            "Geo integrity verification unavailable.", code="CAPABILITY_RESTORE_EVIDENCE_REQUIRED"
        )
    layer = geo_layer_id(capability_id)
    failures = [item.incident.first_observation for item in incidents]
    if any(
        not isinstance(item, GeoIntegrityFailure) or item.capability_id != capability_id
        for item in failures
    ):
        raise ContractViolation(
            "Geo incident binding differs.", code="CAPABILITY_RESTORE_EVIDENCE_REQUIRED"
        )

    def verify():
        started = now()
        deadline = time.monotonic() + 45
        sources = []
        for revision in sorted({item.revision_id for item in failures}):
            proof = service.integrity_proof(layer, revision, deadline=deadline)
            matching = [item for item in failures if item.revision_id == revision]
            if any(
                item.manifest_sha256 != proof.manifest_sha256
                or item.expected_schema_sha256 != proof.spec_sha256
                for item in matching
            ):
                raise ContractViolation(
                    "Geo manifest binding differs.", code="CAPABILITY_RESTORE_EVIDENCE_REQUIRED"
                )
            sources.append(
                GeoIntegrityProof(
                    capability_id=capability_id,
                    source_id=f"{capability_id}:{revision}",
                    expected_schema_sha256=proof.spec_sha256,
                    revision_id=revision,
                    manifest_sha256=proof.manifest_sha256,
                    observed_at=now(),
                    verified=proof,
                )
            )
        current = service.integrity_proof(layer, None, deadline=deadline)
        return SchemaRestoreProof(
            incident_ids=[item.incident.incident_id for item in incidents],
            snapshot_sha256=incident_snapshot(incidents),
            started_at=started,
            completed_at=now(),
            sources=sources,
            geo_current=current,
        )

    return await asyncio.to_thread(verify)


def confirm_geo_integrity(service, proof):
    if service is None or proof.geo_current is None:
        raise ContractViolation(
            "Geo proof unavailable.", code="CAPABILITY_RESTORE_EVIDENCE_REQUIRED"
        )
    for item in proof.sources:
        if not isinstance(item, GeoIntegrityProof):
            raise ContractViolation(
                "Geo proof binding invalid.", code="CAPABILITY_RESTORE_EVIDENCE_REQUIRED"
            )
        service.confirm_integrity_proof(item.verified)
    service.confirm_integrity_proof(proof.geo_current)
