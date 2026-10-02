"""Explicit steward-triggered metadata probe; the secretless refresh job is unchanged.

Only this fixed P09 directory adapter is executable. No URL, source, HTTP header,
schema, observation or producer identity is accepted from a customer request.
"""

import asyncio
import hashlib
import json
import tempfile
from pathlib import Path

from cpdi_contracts import (
    ContractViolation,
    DependencyUnavailable,
    FetchRequest,
    HostPolicy,
    IntegrityFailure,
    MutationContext,
    RunContext,
    canonical_json_hash,
)
from cpdi_contracts.source_incidents import (
    DirectorySchemaBinding,
    DirectorySchemaFailure,
    DirectorySchemaProof,
    SchemaRestoreProof,
    incident_snapshot,
)
from cpdi_ingest import HostPolicyRegistry, ManagedHttpClient
from cpdi_source_socrata.company_directory import METADATA_URL, SCHEMA, metadata_revision

MAX_BYTES = 2_000_000
PROBE_SECONDS = 45


def binding():
    return DirectorySchemaBinding(expected_schema_sha256=canonical_json_hash(SCHEMA))


def _json(data):
    def pairs(items):
        value = {}
        for key, item in items:
            if key in value:
                raise ValueError("Duplicate metadata property")
            value[key] = item
        return value

    def invalid(_value):
        raise ValueError("Non-JSON metadata number")

    return json.loads(data, object_pairs_hook=pairs, parse_constant=invalid)


class DirectorySchemaProbes:
    def __init__(self, state, clock):
        self.state, self.clock = state, clock

    @staticmethod
    def monitor(admission=None):
        key = "directory-schema-probe:" + (admission.sha256 if admission else "preflight")
        return MutationContext(
            trace_id=key,
            principal_id="source-monitor",
            purpose_code="source_schema_monitor",
            idempotency_key=key,
        )

    def _prepare(self, context, incidents):
        # Configuration/authority failure must occur before admission or HTTP.
        monitor = self.monitor()
        try:
            with self.state.read(monitor) as session:
                session.source_probes.check_monitor(monitor)
        except ContractViolation:
            raise DependencyUnavailable(
                "The directory schema monitor is unavailable.", code="SOURCE_MONITOR_UNAVAILABLE"
            ) from None
        expected = binding()
        if incidents:
            for item in incidents:
                failure = item.incident.first_observation
                if any(
                    getattr(failure, key) != value for key, value in expected.model_dump().items()
                ):
                    raise ContractViolation(
                        "Adapter changed; reviewed recovery is required.",
                        code="CAPABILITY_RESTORE_EVIDENCE_REQUIRED",
                    )
        with self.state.write(context) as session:
            return session.source_probes.admit(
                expected,
                context,
                incident_snapshot_sha256=incident_snapshot(incidents) if incidents else None,
            )

    async def execute(self, context, *, incidents=None):
        value, admitted = await asyncio.to_thread(self._prepare, context, incidents)
        if admitted:
            proof = failure = None
            code = None
            try:
                async with asyncio.timeout(PROBE_SECONDS):
                    proof, failure = await self._fetch(value.admission)
            except Exception as error:
                code = (
                    error.to_error_detail().code
                    if isinstance(error, ContractViolation)
                    else "SOURCE_PROBE_FETCH_FAILED"
                )

            def finish():
                monitor = self.monitor(value.admission)
                with self.state.write(monitor) as session:
                    return session.source_probes.complete(
                        value.admission, monitor, proof=proof, failure=failure, error_code=code
                    )

            await asyncio.to_thread(finish)

        # Current requester authority is checked again after all network/DB I/O.
        def readback():
            with self.state.read(context) as session:
                return session.source_probes.read(context.idempotency_key, context)

        return await asyncio.to_thread(readback)

    async def revalidate(self, context, incidents):
        value = await self.execute(context, incidents=incidents)
        if not value.result or value.result.state != "verified":
            raise ContractViolation(
                "The schema probe did not verify the current metadata.",
                code="CAPABILITY_RESTORE_EVIDENCE_REQUIRED",
            )
        return SchemaRestoreProof(
            incident_ids=[item.incident.incident_id for item in incidents],
            snapshot_sha256=incident_snapshot(incidents),
            started_at=value.admission.admitted_at,
            completed_at=value.result.completed_at,
            sources=[value.result.proof],
        )

    async def _fetch(self, admission):
        policy = HostPolicy(
            host_policy_id="directory-schema-fixed",
            allowed_schemes={"https"},
            allowed_hosts={"www.datos.gov.co"},
            allowed_redirect_hosts=set(),
            allowed_methods={"GET"},
            max_concurrency=1,
            requests_per_second=1,
            burst=1,
            connect_timeout_seconds=5,
            read_timeout_seconds=20,
            max_response_bytes=MAX_BYTES,
            retryable_status_codes=set(),
            max_attempts=1,
            user_agent="CPDI-directory-schema-probe/1",
        )
        run_id = "directory-probe-" + admission.sha256
        with tempfile.TemporaryDirectory(prefix="directory-schema-probe-") as temporary:
            http = ManagedHttpClient(
                HostPolicyRegistry([policy]), Path(temporary), clock=self.clock, max_redirects=0
            )
            try:
                fetched = await http.fetch(
                    FetchRequest(
                        source_system_id="socrata-www-datos-gov-co",
                        asset_id="directory-6cat-2gcs",
                        url=METADATA_URL,
                        query=[],
                        host_policy_id=policy.host_policy_id,
                        expected_content_types=["application/json"],
                        max_response_bytes=MAX_BYTES,
                        idempotency_key=run_id,
                    ),
                    RunContext(
                        trace_id=run_id,
                        pipeline_run_id=run_id,
                        package_id="P22",
                        idempotency_key=run_id,
                        requested_by="directory-schema-probe",
                    ),
                )
                if (
                    fetched.observation.status_code != 200
                    or str(fetched.observation.final_url) != METADATA_URL
                    or fetched.classification != "expected_data"
                    or fetched.warning_codes
                ):
                    raise DependencyUnavailable(
                        "Fixed directory metadata is unavailable.",
                        code="SOURCE_PROBE_RESPONSE_INVALID",
                    )
                data = fetched.local_spool_path.read_bytes()
                if (
                    len(data) > MAX_BYTES
                    or len(data) != fetched.size_bytes
                    or hashlib.sha256(data).hexdigest() != fetched.sha256.hex_digest
                ):
                    raise IntegrityFailure(
                        "Metadata bytes changed.", code="SOURCE_PROBE_BODY_INVALID"
                    )
                try:
                    payload = _json(data)
                except (ValueError, UnicodeError):
                    raise ContractViolation(
                        "Metadata is not JSON.", code="SOURCE_PROBE_JSON_INVALID"
                    ) from None
                moment = self.clock.now_utc()
                try:
                    metadata_revision(payload)
                except ContractViolation as error:
                    if error.to_error_detail().code != "DIRECTORY_SCHEMA_DRIFT":
                        raise
                    # P09 emits this code only after exact dataset identity binding.
                    return None, DirectorySchemaFailure(
                        **binding().model_dump(),
                        observation_id=run_id,
                        observed_schema_sha256=canonical_json_hash(payload.get("columns")),
                        response_sha256=fetched.sha256.hex_digest,
                        observed_at=moment,
                    )
                return DirectorySchemaProof(
                    **binding().model_dump(),
                    response_sha256=fetched.sha256.hex_digest,
                    observed_at=moment,
                ), None
            finally:
                await http.close()
