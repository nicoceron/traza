"""Trusted composition of SECOP schema observations and bounded restore probes.

No customer inputs or caller-selected capability reach this interface. P09 owns
schema meaning, P07 HTTP, P05 incident state and admission, P22 composition.
"""

import asyncio
import hashlib
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path

from cpdi_contracts import (
    ContractViolation,
    DependencyUnavailable,
    FetchRequest,
    IntegrityFailure,
    MutationContext,
    RunContext,
    canonical_json_hash,
)
from cpdi_contracts.opportunities import SOURCES
from cpdi_contracts.source_incidents import (
    BuyerSchemaFailure,
    BuyerSchemaProof,
    SchemaRestoreProof,
    incident_snapshot,
)
from cpdi_ingest import HostPolicyRegistry, ManagedHttpClient
from cpdi_source_socrata import (
    BUYER_DISCOVERY_HOST,
    BUYER_DISCOVERY_VERSION,
    buyer_schema_for_stage,
    validate_buyer_schema_metadata,
)

PROBE_PREFIX = "buyer-schema-probe-"
MONITOR_PRINCIPAL = "source-monitor"


class BuyerSchemaMonitor:
    def __init__(self, state):
        self.state = state

    def record(self, observation):
        context = MutationContext(
            trace_id=observation.observation_id,
            principal_id=MONITOR_PRINCIPAL,
            purpose_code="source_schema_monitor",
            idempotency_key="schema-" + canonical_json_hash(observation),
        )
        try:
            with self.state.write(context) as session:
                return session.source_incidents.record(observation, context)
        except Exception:
            # Never replace the detected failure with successful/stale output.
            raise DependencyUnavailable(
                "Source incident persistence is unavailable.",
                code="SOURCE_INCIDENT_STORE_UNAVAILABLE",
            ) from None


def validate_metadata_with_incident(
    stage, payload, *, monitor, response_sha256, run_id, phase, observed_at
):
    """Called only after P07 status/type/body validation; never classifies text."""
    try:
        return validate_buyer_schema_metadata(stage, payload)
    except ContractViolation as error:
        if error.to_error_detail().code == "BUYER_SCHEMA_CHANGED" and monitor is not None:
            # This exact P09 error occurs only after dataset identity/revision checks.
            monitor.record(
                BuyerSchemaFailure(
                    source_id=SOURCES[stage],
                    producer_version=BUYER_DISCOVERY_VERSION,
                    expected_schema_sha256=canonical_json_hash(buyer_schema_for_stage(stage)),
                    observed_schema_sha256=canonical_json_hash(payload.get("columns")),
                    response_sha256=response_sha256,
                    observation_id=f"{run_id}:{phase}",
                    observed_at=observed_at,
                )
            )
        raise


async def revalidate_buyer_schema(reader, incidents):
    """Revalidate only incident-bound metadata; no publication/index is replaced."""
    from ops.runtime.opportunity_reads import MAX_BYTES, STORAGE_BUDGET, Clock, _json, host_policy

    fingerprint = incident_snapshot(incidents)
    bindings = {}
    for item in incidents:
        failure = item.incident.first_observation
        stage = next(
            (stage for stage, source in SOURCES.items() if source == failure.source_id), None
        )
        if (
            stage is None
            or failure.producer_version != BUYER_DISCOVERY_VERSION
            or failure.expected_schema_sha256 != canonical_json_hash(buyer_schema_for_stage(stage))
        ):
            raise ContractViolation(
                "The adapter changed; a new reviewed recovery path is required.",
                code="CAPABILITY_RESTORE_EVIDENCE_REQUIRED",
            )
        bindings[failure.source_id] = (stage, failure)
    if not 1 <= len(bindings) <= 3:
        raise ContractViolation("Invalid probe scope.", code="CAPABILITY_RESTORE_EVIDENCE_REQUIRED")
    started = datetime.fromtimestamp(reader.now(), UTC)
    run_id = PROBE_PREFIX + uuid.uuid4().hex
    key = canonical_json_hash(["buyer-schema-probe/1", sorted(bindings)])
    async with asyncio.timeout(45), reader._fill_lock():
        # Same cache budget/cooldown as normal source reads, no probe bypass.
        reader.cache.reserve(
            key, run_id, reader.now(), len(bindings) * 2 * MAX_BYTES, STORAGE_BUDGET
        )
        acquired = 0
        try:
            with tempfile.TemporaryDirectory(prefix="run-", dir=reader.scratch) as temporary:
                work = Path(temporary)
                policy = host_policy()
                http = ManagedHttpClient(
                    HostPolicyRegistry([policy]), work, clock=Clock(), max_redirects=0
                )
                context = RunContext(
                    trace_id=run_id,
                    pipeline_run_id=run_id,
                    package_id="P22",
                    idempotency_key=run_id,
                    requested_by="source-schema-revalidation",
                )
                proofs = []
                try:
                    for source, (stage, failure) in sorted(bindings.items()):
                        fetched = await http.fetch(
                            FetchRequest(
                                source_system_id="socrata-www-datos-gov-co",
                                asset_id=f"buyer-{source}",
                                url=f"{BUYER_DISCOVERY_HOST}/api/views/{source}.json",
                                query=[],
                                host_policy_id=policy.host_policy_id,
                                expected_content_types=["application/json"],
                                max_response_bytes=MAX_BYTES,
                                idempotency_key=f"{run_id}:{source}",
                            ),
                            context,
                        )
                        if (
                            fetched.observation.status_code != 200
                            or fetched.classification != "expected_data"
                            or fetched.warning_codes
                        ):
                            raise DependencyUnavailable(
                                "Schema revalidation is unavailable.",
                                code="CAPABILITY_SCHEMA_PROBE_UNAVAILABLE",
                            )
                        data = fetched.local_spool_path.read_bytes()
                        if (
                            len(data) > MAX_BYTES
                            or len(data) != fetched.size_bytes
                            or hashlib.sha256(data).hexdigest() != fetched.sha256.hex_digest
                        ):
                            raise IntegrityFailure(
                                "Schema response integrity failed.",
                                code="CAPABILITY_SCHEMA_PROBE_INVALID",
                            )
                        acquired += len(data)
                        try:
                            payload = _json(data)
                        except (ValueError, UnicodeError):
                            raise ContractViolation(
                                "Schema response is not JSON.",
                                code="CAPABILITY_SCHEMA_PROBE_INVALID",
                            ) from None
                        moment = datetime.fromtimestamp(reader.now(), UTC)
                        validate_metadata_with_incident(
                            stage,
                            payload,
                            monitor=reader.schema_monitor,
                            response_sha256=fetched.sha256.hex_digest,
                            run_id=run_id,
                            phase=source,
                            observed_at=moment,
                        )
                        proofs.append(
                            BuyerSchemaProof(
                                source_id=source,
                                producer_version=BUYER_DISCOVERY_VERSION,
                                expected_schema_sha256=failure.expected_schema_sha256,
                                response_sha256=fetched.sha256.hex_digest,
                                observed_at=moment,
                            )
                        )
                finally:
                    await http.close()
            proof = SchemaRestoreProof(
                incident_ids=[item.incident.incident_id for item in incidents],
                snapshot_sha256=fingerprint,
                started_at=started,
                completed_at=datetime.fromtimestamp(reader.now(), UTC),
                sources=proofs,
            )
            reader.cache.complete_validation(run_id)
            reader.cache.account(run_id, acquired)
            return proof
        except BaseException as error:
            code = (
                error.to_error_detail().code
                if isinstance(error, ContractViolation)
                else "SCHEMA_PROBE_FAILED"
            )
            reader.cache.fail(run_id, code)
            raise
