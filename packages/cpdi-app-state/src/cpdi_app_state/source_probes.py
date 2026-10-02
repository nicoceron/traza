"""Finite fixed-directory metadata probes: immutable admission, terminal receipt."""

from datetime import timedelta

from cpdi_app_state.source_incidents import SourceIncidentRepository
from cpdi_app_state.source_operations import SourceOperationRepository, _atomic
from cpdi_app_state.sqlite import utc_text
from cpdi_contracts import (
    Conflict,
    IntegrityFailure,
    NotFound,
    RateLimited,
    canonical_json_dumps,
    canonical_json_hash,
)
from cpdi_contracts.source_incidents import (
    DirectoryProbeAdmission,
    DirectoryProbeResult,
    DirectorySchemaBinding,
    DirectorySchemaFailure,
    DirectorySchemaProbe,
    DirectorySchemaProof,
)


class SourceProbeRepository:
    def __init__(self, repository):
        self._r = repository

    def _scope(self, context):
        return SourceOperationRepository(self._r)._scope(context, "source:operate")

    def check_monitor(self, context):
        SourceIncidentRepository(self._r)._monitor(context, "company_directory")

    @staticmethod
    def _admission(row):
        try:
            value = DirectoryProbeAdmission.model_validate_json(row["payload_json"])
            if (
                value.tenant_id,
                value.operation_key_sha256,
                value.principal_id,
                value.request_sha256,
                utc_text(value.admitted_at),
                utc_text(value.lease_expires_at),
                value.sha256,
            ) != tuple(
                row[key]
                for key in (
                    "tenant_id",
                    "key_hash",
                    "principal_id",
                    "request_sha256",
                    "admitted_at",
                    "lease_expires_at",
                    "sha256",
                )
            ):
                raise ValueError("admission binding")
            return value
        except ValueError:
            raise IntegrityFailure(
                "Probe admission is invalid.", code="SOURCE_PROBE_INVALID"
            ) from None

    def _value(self, row):
        admission = self._admission(row)
        result_row = self._r._db.execute(
            "SELECT * FROM source_schema_probe_result WHERE admission_sha256=?",
            (admission.sha256,),
        ).fetchone()
        result = None
        try:
            if result_row is not None:
                result = DirectoryProbeResult.model_validate_json(result_row["payload_json"])
                if result.sha256 != result_row["sha256"]:
                    raise ValueError("result binding")
                if result.incident:
                    incident = self._r._db.execute(
                        "SELECT * FROM source_schema_incident WHERE incident_id=?",
                        (result.incident.incident_id,),
                    ).fetchone()
                    if (
                        incident is None
                        or SourceIncidentRepository._incident(incident) != result.incident
                    ):
                        raise ValueError("incident binding")
            return DirectorySchemaProbe(
                admission=admission,
                result=result,
                lease_expired=result is None and self._r._guard.now() >= admission.lease_expires_at,
            )
        except ValueError:
            raise IntegrityFailure(
                "Probe result is invalid.", code="SOURCE_PROBE_INVALID"
            ) from None

    def read(self, key, context):
        tenant = self._scope(context)
        row = self._r._db.execute(
            "SELECT * FROM source_schema_probe_admission WHERE tenant_id=? AND key_hash=?",
            (tenant, canonical_json_hash(key)),
        ).fetchone()
        if row is None:
            raise NotFound("Probe not found.", code="SOURCE_PROBE_NOT_FOUND")
        value = self._value(row)
        if value.admission.principal_id != context.principal_id:
            raise Conflict("Probe belongs to another actor.", code="SOURCE_PROBE_ACTOR_MISMATCH")
        return value

    @_atomic
    def admit(self, binding, context, *, incident_snapshot_sha256=None):
        tenant = self._scope(context)
        binding = DirectorySchemaBinding.model_validate(binding.model_dump(mode="json"))
        digest = canonical_json_hash(
            {
                "binding": binding.model_dump(mode="json"),
                "incident_snapshot_sha256": incident_snapshot_sha256,
            }
        )
        try:
            prior = self.read(context.idempotency_key, context)
        except NotFound:
            prior = None
        if prior:
            if prior.admission.request_sha256 != digest:
                raise Conflict("Probe intent changed.", code="SOURCE_PROBE_REQUEST_MISMATCH")
            return prior, False
        now = self._r._guard.now()
        rows = self._r._db.execute(
            "SELECT * FROM source_schema_probe_admission ORDER BY admitted_at DESC LIMIT 1001"
        ).fetchall()
        if len(rows) >= 1000:
            raise RateLimited("Probe retention bound reached.", code="SOURCE_PROBE_BOUND")
        admissions = [self._value(row) for row in rows]
        if any(value.result is None and not value.lease_expired for value in admissions):
            raise Conflict("Another metadata probe is running.", code="SOURCE_PROBE_ACTIVE")
        if any(value.admission.admitted_at > now - timedelta(seconds=60) for value in admissions):
            raise RateLimited("Metadata probe cooldown is active.", code="SOURCE_PROBE_COOLDOWN")
        if (
            sum(value.admission.admitted_at > now - timedelta(hours=1) for value in admissions)
            >= 20
        ):
            raise RateLimited("Metadata probe hourly limit reached.", code="SOURCE_PROBE_BUDGET")
        raw = {
            **binding.model_dump(mode="json"),
            "schema_version": "directory-schema-probe-admission/1",
            "operation_key_sha256": canonical_json_hash(context.idempotency_key),
            "request_sha256": digest,
            "tenant_id": tenant,
            "principal_id": context.principal_id,
            "incident_snapshot_sha256": incident_snapshot_sha256,
            "admitted_at": utc_text(now),
            "lease_expires_at": utc_text(now + timedelta(seconds=60)),
        }
        value = DirectoryProbeAdmission.model_validate({**raw, "sha256": canonical_json_hash(raw)})
        self._r._write().execute(
            "INSERT INTO source_schema_probe_admission VALUES(?,?,?,?,?,?,?,?)",
            (
                tenant,
                value.operation_key_sha256,
                context.principal_id,
                digest,
                utc_text(value.admitted_at),
                utc_text(value.lease_expires_at),
                value.sha256,
                canonical_json_dumps(value),
            ),
        )
        return DirectorySchemaProbe(admission=value, result=None, lease_expired=False), True

    def _finish(self, admission, *, proof=None, incident=None, error_code=None):
        raw = {
            "schema_version": "directory-schema-probe-result/1",
            "admission_sha256": admission.sha256,
            "state": "verified"
            if proof
            else "drift"
            if incident
            else "interrupted"
            if error_code == "SOURCE_PROBE_INTERRUPTED"
            else "failed",
            "proof": proof.model_dump(mode="json") if proof else None,
            "incident": incident.model_dump(mode="json") if incident else None,
            "error_code": error_code,
            "completed_at": utc_text(self._r._guard.now()),
        }
        result = DirectoryProbeResult.model_validate({**raw, "sha256": canonical_json_hash(raw)})
        self._r._write().execute(
            "INSERT INTO source_schema_probe_result VALUES(?,?,?)",
            (
                admission.sha256,
                result.sha256,
                canonical_json_dumps(result),
            ),
        )
        return DirectorySchemaProbe(admission=admission, result=result, lease_expired=False)

    @_atomic
    def complete(self, admission, context, *, proof=None, failure=None, error_code=None):
        monitor = SourceIncidentRepository(self._r)
        monitor._monitor(context, "company_directory")
        row = self._r._db.execute(
            "SELECT * FROM source_schema_probe_admission WHERE sha256=?", (admission.sha256,)
        ).fetchone()
        if row is None:
            raise NotFound("Probe admission is missing.", code="SOURCE_PROBE_NOT_FOUND")
        current = self._value(row)
        if current.admission != admission:
            raise IntegrityFailure("Probe binding changed.", code="SOURCE_PROBE_INVALID")
        proof = DirectorySchemaProof.model_validate(proof) if proof is not None else None
        failure = DirectorySchemaFailure.model_validate(failure) if failure is not None else None
        observed = proof or failure
        if (
            sum(value is not None for value in (proof, failure, error_code)) != 1
            or (observed and observed.expected_schema_sha256 != admission.expected_schema_sha256)
            or (observed and observed.observed_at < admission.admitted_at)
            or (failure and failure.observation_id != "directory-probe-" + admission.sha256)
        ):
            raise IntegrityFailure(
                "Probe observation binding changed.", code="SOURCE_PROBE_INVALID"
            )
        # A verified system observation still closes serving if its requester was
        # revoked or its reply arrived late. It does not extend an expired lease.
        incident = monitor.record(failure, context) if failure is not None else None
        if current.result:
            return current
        if current.lease_expired:
            return self._finish(admission, error_code="SOURCE_PROBE_INTERRUPTED")
        return self._finish(admission, proof=proof, incident=incident, error_code=error_code)

    @_atomic
    def reconcile(self, key, context):
        value = self.read(key, context)
        if value.lease_expired:
            return self._finish(value.admission, error_code="SOURCE_PROBE_INTERRUPTED")
        return value
