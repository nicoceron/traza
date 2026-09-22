"""Tenant-only append-only identity assertions over already retained observations."""

from __future__ import annotations

from functools import wraps
from typing import TYPE_CHECKING

from pydantic import ValidationError

from cpdi_app_state.sqlite import utc_text
from cpdi_app_state.workflows import WorkflowRepository
from cpdi_contracts import (
    AuditEventInput,
    Conflict,
    ContractViolation,
    Forbidden,
    IntegrityFailure,
    MutationContext,
    NotFound,
    ResourceRef,
    canonical_json_dumps,
    canonical_json_hash,
)
from cpdi_contracts.identity_mapping import (
    CreateIdentityMapping,
    IdentityMappingHistory,
    IdentityMappingPage,
    IdentityMappingRevision,
    IdentityMappingView,
    ObservationPointer,
    ReplaceIdentityObservations,
    RetainedIdentityObservation,
    ReviewIdentityMapping,
)

if TYPE_CHECKING:
    from cpdi_app_state.state import ApplicationRepositories


def atomic(command):
    @wraps(command)
    def invoke(self, *args, **kwargs):
        db = self._r._write()
        db.execute("SAVEPOINT identity_mapping_command")
        try:
            result = command(self, *args, **kwargs)
            db.execute("RELEASE identity_mapping_command")
            return result
        except BaseException:
            db.execute("ROLLBACK TO identity_mapping_command")
            db.execute("RELEASE identity_mapping_command")
            raise

    return invoke


class IdentityMappingRepository:
    def __init__(self, repository: ApplicationRepositories):
        self._r = repository

    def _scope(self, context, permission="case:read"):
        tenant = self._r._tenant_context(context)
        self._r._require(permission, "identity_mapping", tenant, tenant)
        if isinstance(context, MutationContext) and context != self._r._guard.context:
            raise Forbidden("Mutation context changed.", code="CONTEXT_MISMATCH")
        return tenant

    def _current(self, observation, context):
        work = WorkflowRepository(self._r).get(observation.pointer.case_id, context)
        return any(
            item == observation.evidence
            for item in work.evidence
            if item.evidence_id == observation.pointer.evidence_id
        )

    def _resolve(self, pointer: ObservationPointer, context, *, subject=False):
        work = WorkflowRepository(self._r).get(pointer.case_id, context, pointer.work_revision)
        if work.sha256 != pointer.work_sha256:
            raise Conflict(
                "Selected work revision hash differs.", code="IDENTITY_WORK_HASH_MISMATCH"
            )
        evidence = next(
            (item for item in work.evidence if item.evidence_id == pointer.evidence_id), None
        )
        if evidence is None or evidence.sha256 != pointer.evidence_sha256:
            raise Conflict(
                "Selected evidence differs from retained work.", code="IDENTITY_EVIDENCE_MISMATCH"
            )
        if subject and (
            work.kind != "relationship"
            or sum(item.kind == "directory" for item in work.evidence) != 1
        ):
            raise ContractViolation(
                "Select the single source subject of a relationship case.",
                code="IDENTITY_SUBJECT_INVALID",
            )
        try:
            observation = RetainedIdentityObservation(pointer=pointer, evidence=evidence)
        except ValidationError:
            raise ContractViolation(
                "A retained directory observation with source provenance is required.",
                code="IDENTITY_SOURCE_PROVENANCE_REQUIRED",
            ) from None
        if not self._current(observation, context):
            raise Conflict(
                "Source observation changed; select its current retained version.",
                code="IDENTITY_OBSERVATION_STALE",
            )
        return observation

    def get(self, mapping_id, context, revision=None):
        tenant = self._scope(context)
        row = self._r._db.execute(
            "SELECT * FROM identity_mapping_revision WHERE tenant_id=? AND mapping_id=? "
            "AND (? IS NULL OR revision=?) ORDER BY revision DESC LIMIT 1",
            (tenant, mapping_id, revision, revision),
        ).fetchone()
        if row is None:
            raise NotFound("Identity mapping was not found.", code="IDENTITY_MAPPING_NOT_FOUND")
        self._r._visible_case_row(tenant, row["subject_case_id"])
        self._r._visible_case_row(tenant, row["source_case_id"])
        try:
            record = IdentityMappingRevision.model_validate_json(row["payload_json"])
            if (
                record.tenant_id,
                record.mapping_id,
                record.revision,
                record.subject.pointer.case_id,
                record.subject.evidence.source_identity,
                record.source.pointer.case_id,
                record.source.evidence.source_identity,
                record.status,
                record.updated_by,
                record.sha256,
            ) != tuple(
                row[key]
                for key in (
                    "tenant_id",
                    "mapping_id",
                    "revision",
                    "subject_case_id",
                    "subject_identity",
                    "source_case_id",
                    "source_identity",
                    "status",
                    "actor_id",
                    "sha256",
                )
            ):
                raise ValueError("IDENTITY_ROW_BINDING_INVALID")
            predecessor = self._r._db.execute(
                "SELECT sha256 FROM identity_mapping_revision WHERE tenant_id=? "
                "AND mapping_id=? AND revision=?",
                (tenant, mapping_id, record.revision - 1),
            ).fetchone()
            if record.previous_sha256 != (predecessor["sha256"] if predecessor else None):
                raise ValueError("IDENTITY_MAPPING_CHAIN_INVALID")
        except (ValueError, ValidationError):
            raise IntegrityFailure(
                "Identity mapping failed integrity verification.",
                code="IDENTITY_MAPPING_INTEGRITY_INVALID",
            ) from None
        return record

    def view(self, mapping_id, context, revision=None):
        record = self.get(mapping_id, context, revision)
        subject_current = self._current(record.subject, context)
        source_current = self._current(record.source, context)
        return IdentityMappingView(
            record=record,
            subject_current=subject_current,
            source_current=source_current,
            effective_state=record.status if subject_current and source_current else "stale",
        )

    def _page(self, rows, context, limit):
        items = []
        for row in rows[:limit]:
            try:
                items.append(self.view(row["mapping_id"], context, row["revision"]))
            except NotFound:
                # A lifecycle-restricted source case must not leak through a mapping list.
                continue
        return IdentityMappingPage(
            items=items, next_cursor=rows[limit - 1]["mapping_id"] if len(rows) > limit else None
        )

    def list(self, subject_case_id, context, *, after="", limit=20):
        tenant = self._scope(context)
        self._r._visible_case_row(tenant, subject_case_id)
        if not 1 <= limit <= 20:
            raise ContractViolation(
                "Invalid identity mapping page size.", code="IDENTITY_PAGE_INVALID"
            )
        rows = self._r._db.execute(
            "SELECT mapping_id,max(revision) AS revision FROM identity_mapping_revision "
            "WHERE tenant_id=? AND subject_case_id=? AND mapping_id>? "
            "GROUP BY mapping_id ORDER BY mapping_id LIMIT ?",
            (tenant, subject_case_id, after, limit + 1),
        ).fetchall()
        return self._page(rows, context, limit)

    def conflicts(self, mapping_id, context, *, after="", limit=20):
        record = self.get(mapping_id, context)
        if not 1 <= limit <= 20:
            raise ContractViolation("Invalid conflict page size.", code="IDENTITY_PAGE_INVALID")
        rows = self._r._db.execute(
            "SELECT m.mapping_id,m.revision FROM identity_mapping_revision m "
            "WHERE m.tenant_id=? AND m.source_identity=? AND m.subject_identity<>? "
            "AND m.mapping_id>? AND m.status IN ('accepted','disputed') "
            "AND m.revision=(SELECT max(n.revision) FROM identity_mapping_revision n "
            "WHERE n.tenant_id=m.tenant_id AND n.mapping_id=m.mapping_id) "
            "ORDER BY m.mapping_id LIMIT ?",
            (
                record.tenant_id,
                record.source.evidence.source_identity,
                record.subject.evidence.source_identity,
                after,
                limit + 1,
            ),
        ).fetchall()
        return self._page(rows, context, limit)

    def history(self, mapping_id, context, *, before=None, limit=20):
        record = self.get(mapping_id, context)
        if not 1 <= limit <= 20 or (before is not None and before < 1):
            raise ContractViolation("Invalid identity history page.", code="IDENTITY_PAGE_INVALID")
        rows = self._r._db.execute(
            "SELECT revision FROM identity_mapping_revision WHERE tenant_id=? AND mapping_id=? "
            "AND (? IS NULL OR revision<?) ORDER BY revision DESC LIMIT ?",
            (record.tenant_id, mapping_id, before, before, limit + 1),
        ).fetchall()
        return IdentityMappingHistory(
            items=[self.get(mapping_id, context, row["revision"]) for row in rows[:limit]],
            next_cursor=str(rows[limit - 1]["revision"]) if len(rows) > limit else None,
        )

    def operation(self, key, request_sha256, context):
        tenant = self._scope(context)
        row = self._r._db.execute(
            "SELECT * FROM identity_mapping_operation WHERE tenant_id=? AND key_hash=?",
            (tenant, canonical_json_hash(key)),
        ).fetchone()
        if row is None:
            raise NotFound(
                "Identity operation is not yet committed.", code="IDENTITY_OPERATION_NOT_FOUND"
            )
        if row["principal_id"] != context.principal_id or row["request_sha256"] != request_sha256:
            raise Conflict(
                "Identity operation differs from this actor or request.",
                code="IDENTITY_OPERATION_MISMATCH",
            )
        return self.get(row["mapping_id"], context, row["revision"])

    def _replay(self, action, body, context, permission):
        self._scope(context, permission)
        digest = canonical_json_hash({"action": action, "body": body.model_dump(mode="json")})
        try:
            return self.operation(context.idempotency_key, digest, context), digest
        except NotFound as error:
            if error.to_error_detail().code != "IDENTITY_OPERATION_NOT_FOUND":
                raise
            return None, digest

    def _append(self, subject, source, purpose, status, rationale, digest, context, prior=None):
        tenant = self._scope(context)
        mapping_id = (
            prior.mapping_id
            if prior
            else "im-"
            + canonical_json_hash(
                [
                    tenant,
                    subject.pointer.case_id,
                    subject.evidence.source_identity,
                    source.evidence.source_identity,
                ]
            )
        )
        if (
            prior is None
            and self._r._db.execute(
                "SELECT 1 FROM identity_mapping_revision WHERE tenant_id=? "
                "AND mapping_id=? LIMIT 1",
                (tenant, mapping_id),
            ).fetchone()
        ):
            raise Conflict(
                "This mapping already exists; reopen and revise it.", code="IDENTITY_MAPPING_EXISTS"
            )
        raw = dict(
            schema_version="identity-mapping/1",
            mapping_id=mapping_id,
            tenant_id=tenant,
            revision=prior.revision + 1 if prior else 1,
            subject=subject.model_dump(mode="json"),
            source=source.model_dump(mode="json"),
            purpose=purpose,
            status=status,
            rationale=rationale,
            classification="tenant_reviewed_assertion",
            canonical_merge=False,
            official_verification=False,
            updated_by=context.principal_id,
            updated_at=utc_text(self._r._guard.now()),
            previous_sha256=prior.sha256 if prior else None,
        )
        record = IdentityMappingRevision.model_validate({**raw, "sha256": canonical_json_hash(raw)})
        payload = canonical_json_dumps(record)
        if len(payload.encode()) > 262144:
            raise ContractViolation(
                "Identity evidence exceeds the retained size bound.",
                code="IDENTITY_MAPPING_TOO_LARGE",
            )
        self._r._db.execute(
            "INSERT INTO identity_mapping_revision VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                tenant,
                mapping_id,
                record.revision,
                subject.pointer.case_id,
                subject.evidence.source_identity,
                source.pointer.case_id,
                source.evidence.source_identity,
                status,
                context.principal_id,
                record.sha256,
                payload,
            ),
        )
        self._r._db.execute(
            "INSERT INTO identity_mapping_operation VALUES(?,?,?,?,?,?)",
            (
                tenant,
                canonical_json_hash(context.idempotency_key),
                context.principal_id,
                digest,
                mapping_id,
                record.revision,
            ),
        )
        self._r.append_audit(
            AuditEventInput(
                event_type="identity_mapping." + status,
                action="case:write" if status == "unresolved" else "identity:review",
                resource=ResourceRef(
                    resource_type="identity_mapping", resource_id=mapping_id, tenant_id=tenant
                ),
                decision="allowed",
                reason_code="versioned_identity_assertion",
                metadata={
                    "revision": record.revision,
                    "sha256": record.sha256,
                    "previous_sha256": record.previous_sha256,
                },
            ),
            context,
        )
        return record

    @atomic
    def create(self, body: CreateIdentityMapping, context):
        replay, digest = self._replay("create", body, context, "case:write")
        if replay is not None:
            return replay
        subject, source = (
            self._resolve(body.subject, context, subject=True),
            self._resolve(body.source, context),
        )
        if subject.evidence == source.evidence:
            raise ContractViolation(
                "Select two distinct source observations.",
                code="IDENTITY_DISTINCT_OBSERVATIONS_REQUIRED",
            )
        return self._append(
            subject, source, body.purpose, "unresolved", body.rationale, digest, context
        )

    def _expected(self, mapping_id, body, context):
        prior = self.get(mapping_id, context)
        if (prior.revision, prior.sha256) != (body.expected_revision, body.expected_sha256):
            raise Conflict(
                "Identity mapping changed; reopen its latest revision.",
                code="IDENTITY_VERSION_CONFLICT",
            )
        return prior

    @atomic
    def replace(self, mapping_id, body: ReplaceIdentityObservations, context):
        replay, digest = self._replay(f"replace:{mapping_id}", body, context, "case:write")
        if replay is not None:
            return replay
        prior = self._expected(mapping_id, body, context)
        subject, source = (
            self._resolve(body.subject, context, subject=True),
            self._resolve(body.source, context),
        )
        if (
            subject.pointer.case_id,
            subject.evidence.source_identity,
            source.evidence.source_identity,
        ) != (
            prior.subject.pointer.case_id,
            prior.subject.evidence.source_identity,
            prior.source.evidence.source_identity,
        ):
            raise ContractViolation(
                "Different subjects require a separate retained mapping.",
                code="IDENTITY_MAPPING_SCOPE_INVALID",
            )
        if subject.evidence == source.evidence:
            raise ContractViolation(
                "Select two distinct source observations.",
                code="IDENTITY_DISTINCT_OBSERVATIONS_REQUIRED",
            )
        return self._append(
            subject, source, body.purpose, "unresolved", body.rationale, digest, context, prior
        )

    @atomic
    def review(self, mapping_id, body: ReviewIdentityMapping, context):
        replay, digest = self._replay(f"review:{mapping_id}", body, context, "identity:review")
        if replay is not None:
            return replay
        prior = self._expected(mapping_id, body, context)
        if body.decision == "accepted" and (
            not prior.subject.evidence.complete
            or not prior.source.evidence.complete
            or not self._current(prior.subject, context)
            or not self._current(prior.source, context)
        ):
            raise Conflict(
                "Acceptance requires current complete retained observations.",
                code="IDENTITY_OBSERVATION_STALE",
            )
        return self._append(
            prior.subject,
            prior.source,
            prior.purpose,
            body.decision,
            body.rationale,
            digest,
            context,
            prior,
        )
