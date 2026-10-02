"""Durable system observations and human-bound source quarantine resolutions."""

import json
from datetime import timedelta

from pydantic import TypeAdapter

from cpdi_app_state.source_operations import SourceOperationRepository, _atomic
from cpdi_app_state.sqlite import utc_text
from cpdi_contracts import (
    AuditEventInput,
    Conflict,
    ContractViolation,
    Forbidden,
    IntegrityFailure,
    ResourceRef,
    canonical_json_dumps,
    canonical_json_hash,
)
from cpdi_contracts.geo_capabilities import GEO_CAPABILITY_IDS
from cpdi_contracts.source_incidents import (
    ActiveSchemaIncident,
    GeoIntegrityFailure,
    GeoIntegrityProof,
    SchemaFailure,
    SchemaRestoreProof,
    SourceSchemaIncident,
    incident_snapshot,
)

MONITOR_PRINCIPAL = "source-monitor"
INCIDENT_MESSAGES = {
    "buyer_discovery": "La consulta de compras públicas está en revisión por un cambio de esquema.",
    "company_directory": "El directorio empresarial está en revisión por un cambio de esquema.",
    **{
        key: "La capa está en revisión por un fallo de integridad verificado."
        for key in GEO_CAPABILITY_IDS
    },
}
_FAILURE = TypeAdapter(SchemaFailure)


class SourceIncidentRepository:
    def __init__(self, repository):
        self._r = repository

    def _monitor(self, context, capability_id):
        self._r._context_matches(context)
        principal = self._r.get_principal(context.principal_id)
        if (
            context.principal_id != MONITOR_PRINCIPAL
            or context.tenant_id is not None
            or principal.principal_type != "internal_service"
            or not principal.active
        ):
            raise Forbidden(
                "Only the local source monitor records incidents.", code="SOURCE_MONITOR_REQUIRED"
            )
        self._r._require("audit:append", "source_capability", capability_id, None)

    @staticmethod
    def _incident(row):
        try:
            value = SourceSchemaIncident.model_validate_json(row["payload_json"])
            if (
                value.incident_id != row["incident_id"]
                or value.sha256 != row["sha256"]
                or value.first_observation.fingerprint != row["fingerprint"]
                or value.first_observation.capability_id != row["capability_id"]
            ):
                raise ValueError("row binding")
            return value
        except ValueError:
            raise IntegrityFailure(
                "Source incident integrity failed.", code="SOURCE_INCIDENT_INVALID"
            ) from None

    @staticmethod
    def _observation(row):
        try:
            value = _FAILURE.validate_json(row["payload_json"])
            if (
                value.observation_id != row["observation_id"]
                or canonical_json_hash(value) != row["sha256"]
            ):
                raise ValueError("row binding")
            return value
        except ValueError:
            raise IntegrityFailure(
                "Source observation integrity failed.", code="SOURCE_INCIDENT_INVALID"
            ) from None

    def _item(self, row):
        incident = self._incident(row)
        latest = self._r._db.execute(
            "SELECT * FROM source_schema_observation WHERE incident_id=? "
            "ORDER BY sequence DESC LIMIT 1",
            (incident.incident_id,),
        ).fetchone()
        if latest is None:
            raise IntegrityFailure("Incident observation missing.", code="SOURCE_INCIDENT_INVALID")
        try:
            return ActiveSchemaIncident(
                incident=incident, latest_observation=self._observation(latest)
            )
        except ValueError:
            raise IntegrityFailure(
                "Incident observation mismatch.", code="SOURCE_INCIDENT_INVALID"
            ) from None

    def _resolved(self, capability_id):
        # A malformed resolution must never disappear behind a SQL NOT EXISTS.
        # Bounded history verification is conservative: a larger ledger requires
        # an explicit reviewed checkpoint design, never silent unchecked exclusion.
        rows = self._r._db.execute(
            "SELECT r.* FROM source_schema_resolution r JOIN source_schema_incident i "
            "ON i.incident_id=r.incident_id WHERE i.capability_id=? LIMIT 1001",
            (capability_id,),
        ).fetchall()
        if len(rows) > 1000:
            raise IntegrityFailure(
                "Resolution history bound exceeded.", code="SOURCE_INCIDENT_BOUND"
            )
        resolved = set()
        verified = set()
        for row in rows:
            try:
                raw = json.loads(row["payload_json"])
                if (
                    set(raw) != {"incident_id", "decision_sha256", "proof"}
                    or raw["incident_id"] != row["incident_id"]
                    or row["capability_id"] != capability_id
                    or canonical_json_hash(raw) != row["sha256"]
                ):
                    raise ValueError("resolution binding")
                decision = SourceOperationRepository(self._r)._latest_decision(
                    capability_id, row["decision_revision"]
                )
                if (
                    decision is None
                    or decision.sha256 != raw["decision_sha256"]
                    or decision.action != "restore"
                    or decision.state != "active"
                ):
                    raise ValueError("resolution decision")
                proof = SchemaRestoreProof.model_validate(raw["proof"])
                if row["incident_id"] not in proof.incident_ids:
                    raise ValueError("resolution incident")
                key = (decision.sha256, canonical_json_hash(proof))
                if key not in verified:
                    items = []
                    for identity in proof.incident_ids:
                        incident_row = self._r._db.execute(
                            "SELECT * FROM source_schema_incident WHERE incident_id=?", (identity,)
                        ).fetchone()
                        if incident_row is None or incident_row["capability_id"] != capability_id:
                            raise ValueError("resolution source")
                        items.append(self._item(incident_row))
                    self._validate_proof(items, proof, decision.decided_at)
                    verified.add(key)
                resolved.add(row["incident_id"])
            except (ValueError, TypeError, KeyError, ContractViolation):
                raise IntegrityFailure(
                    "Source resolution integrity failed.", code="SOURCE_RESOLUTION_INVALID"
                ) from None
        return resolved

    def active(self, capability_id):
        self._r._guard.check()
        if capability_id not in INCIDENT_MESSAGES:
            return []
        resolved = self._resolved(capability_id)
        rows = self._r._db.execute(
            "SELECT * FROM source_schema_incident WHERE capability_id=? "
            "ORDER BY incident_id LIMIT 1021",
            (capability_id,),
        ).fetchall()
        if len(rows) > 1020:
            raise IntegrityFailure("Incident history bound exceeded.", code="SOURCE_INCIDENT_BOUND")
        result = [self._item(row) for row in rows if row["incident_id"] not in resolved]
        if len(result) > 20:
            raise IntegrityFailure("Incident bound exceeded.", code="SOURCE_INCIDENT_BOUND")
        return result

    @_atomic
    def record(self, observation, context):
        observation = _FAILURE.validate_python(observation.model_dump(mode="json"))
        self._monitor(context, observation.capability_id)
        prior = self._r._db.execute(
            "SELECT * FROM source_schema_observation WHERE observation_id=?",
            (observation.observation_id,),
        ).fetchone()
        if prior:
            if self._observation(prior) != observation:
                raise Conflict(
                    "Observation replay changed.", code="SOURCE_INCIDENT_REPLAY_MISMATCH"
                )
            return self._incident(
                self._r._db.execute(
                    "SELECT * FROM source_schema_incident WHERE incident_id=?",
                    (prior["incident_id"],),
                ).fetchone()
            )
        now = self._r._guard.now()
        if not now - timedelta(minutes=5) <= observation.observed_at <= now:
            raise ContractViolation(
                "Observation is not current.", code="SOURCE_INCIDENT_TIME_INVALID"
            )
        active = self.active(observation.capability_id)
        incident = next(
            (
                item.incident
                for item in active
                if item.incident.first_observation.fingerprint == observation.fingerprint
            ),
            None,
        )
        if incident is not None and isinstance(observation, GeoIntegrityFailure):
            # The final restore file-identity fence prevents a repeated mismatch
            # from racing a fresh proof. Repeated reads do not grow the ledger.
            return incident
        if incident is None:
            if len(active) >= 20:
                raise ContractViolation("Incident bound exceeded.", code="SOURCE_INCIDENT_BOUND")
            raw = dict(
                incident_id=self._r._guard.new_id("source-incident"),
                first_observation=observation.model_dump(mode="json"),
                recorded_at=utc_text(now),
            )
            incident = SourceSchemaIncident.model_validate(
                {**raw, "sha256": canonical_json_hash(raw)}
            )
            self._r._write().execute(
                "INSERT INTO source_schema_incident VALUES(?,?,?,?,?)",
                (
                    incident.incident_id,
                    observation.fingerprint,
                    observation.capability_id,
                    incident.sha256,
                    canonical_json_dumps(incident),
                ),
            )
            self._r.append_audit(
                AuditEventInput(
                    event_type="source_integrity.quarantined"
                    if isinstance(observation, GeoIntegrityFailure)
                    else "source_schema.quarantined",
                    action="audit:append",
                    decision="allowed",
                    resource=ResourceRef(
                        resource_type="source_capability", resource_id=observation.capability_id
                    ),
                    reason_code="verified_retained_artifact_mismatch"
                    if isinstance(observation, GeoIntegrityFailure)
                    else "verified_source_schema_change",
                    metadata={
                        "incident_id": incident.incident_id,
                        "sha256": incident.sha256,
                        "source_id": observation.source_id,
                    },
                ),
                context,
            )
        self._r._write().execute(
            "INSERT INTO source_schema_observation(observation_id,incident_id,sha256,payload_json) "
            "VALUES(?,?,?,?)",
            (
                observation.observation_id,
                incident.incident_id,
                canonical_json_hash(observation),
                canonical_json_dumps(observation),
            ),
        )
        return incident

    def validate_restore(self, capability_id, proof):
        active = self.active(capability_id)
        if not active:
            if proof is not None:
                raise Conflict("Incident set changed.", code="CAPABILITY_INCIDENT_CHANGED")
            return []
        if proof is None:
            raise ContractViolation(
                "Restore needs fresh schema evidence.", code="CAPABILITY_RESTORE_EVIDENCE_REQUIRED"
            )
        self._validate_proof(active, proof, self._r._guard.now())
        return active

    @staticmethod
    def _validate_proof(active, proof, now):
        proof = SchemaRestoreProof.model_validate(proof.model_dump(mode="json"))
        if proof.snapshot_sha256 != incident_snapshot(active) or proof.incident_ids != [
            item.incident.incident_id for item in active
        ]:
            raise Conflict(
                "Incident set changed during verification.", code="CAPABILITY_INCIDENT_CHANGED"
            )
        if not now - timedelta(minutes=5) <= proof.started_at <= proof.completed_at <= now or any(
            item.latest_observation.observed_at > proof.started_at for item in active
        ):
            raise ContractViolation(
                "Restore evidence is stale.", code="CAPABILITY_RESTORE_EVIDENCE_REQUIRED"
            )
        expected = {
            (
                item.incident.first_observation.capability_id,
                item.incident.first_observation.source_id,
                item.incident.first_observation.producer_version,
                item.incident.first_observation.expected_schema_sha256,
            )
            for item in active
        }
        actual = {
            (item.capability_id, item.source_id, item.producer_version, item.expected_schema_sha256)
            for item in proof.sources
        }
        if actual != expected:
            raise ContractViolation(
                "Restore evidence has different bindings.",
                code="CAPABILITY_RESTORE_EVIDENCE_REQUIRED",
            )
        by_source = {item.source_id: item for item in proof.sources}
        for item in active:
            failure = item.incident.first_observation
            if isinstance(failure, GeoIntegrityFailure):
                source = by_source[failure.source_id]
                if (
                    not isinstance(source, GeoIntegrityProof)
                    or source.manifest_sha256 != failure.manifest_sha256
                ):
                    raise ContractViolation(
                        "Retained manifest binding changed.",
                        code="CAPABILITY_RESTORE_EVIDENCE_REQUIRED",
                    )
                artifact = next(
                    x for x in source.verified.files if x.artifact == failure.evidence.artifact
                )
                if (
                    artifact.sha256 != failure.evidence.expected_sha256
                    or artifact.bytes != failure.evidence.bytes
                ):
                    raise ContractViolation(
                        "Retained artifact binding changed.",
                        code="CAPABILITY_RESTORE_EVIDENCE_REQUIRED",
                    )
        return active

    def resolve(self, decision, proof):
        # Called only inside the same source-operation transaction, after privilege,
        # version, semantic and exact-current-incident checks have passed.
        context = self._r._guard.context
        self._r._tenant_context(context)
        self._r._require("source:operate", "source_capability", "platform", context.tenant_id)
        retained = SourceOperationRepository(self._r)._latest_decision(
            decision.capability_id, decision.revision
        )
        if (
            retained != decision
            or decision.action != "restore"
            or decision.state != "active"
            or decision.decided_by != context.principal_id
            or decision.decided_by_tenant != context.tenant_id
        ):
            raise Forbidden(
                "Resolution needs the committed human restore.", code="SOURCE_RESTORE_REQUIRED"
            )
        for item in self.validate_restore(decision.capability_id, proof):
            raw = {
                "incident_id": item.incident.incident_id,
                "decision_sha256": decision.sha256,
                "proof": proof.model_dump(mode="json"),
            }
            self._r._write().execute(
                "INSERT INTO source_schema_resolution VALUES(?,?,?,?,?)",
                (
                    item.incident.incident_id,
                    decision.capability_id,
                    decision.revision,
                    canonical_json_hash(raw),
                    canonical_json_dumps(raw),
                ),
            )
