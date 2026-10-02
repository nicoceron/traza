"""One authorized transaction assigns a finite set through the existing workflow owner."""

from cpdi_app_state.sqlite import utc_deadline_key, utc_text
from cpdi_app_state.workflows import WorkflowRepository, _atomic
from cpdi_contracts import (
    AuditEventInput,
    Conflict,
    ContractViolation,
    Forbidden,
    IntegrityFailure,
    NotFound,
    ResourceRef,
    Unauthorized,
    canonical_json_dumps,
    canonical_json_hash,
)
from cpdi_contracts.case_assignment import (
    AssignmentInput,
    AssignmentPreview,
    AssignmentReceipt,
    assignment_request_hash,
)
from cpdi_contracts.workflows import UpdateWorkRequest


def active_workspace_member(repository, principal_id, tenant):
    try:
        principal = repository.get_principal(principal_id)
        if principal.tenant_id != tenant or principal.principal_type == "internal_service":
            raise ValueError("member scope")
        client = repository._db.execute(
            "SELECT active,expires_at,revoked_at FROM identity_api_client "
            "WHERE api_client_id=? AND tenant_id=?",
            (principal_id, tenant),
        ).fetchone()
        if client and (
            not client["active"]
            or client["revoked_at"]
            or (
                client["expires_at"]
                and utc_deadline_key(client["expires_at"])
                <= utc_deadline_key(repository._guard.now())
            )
        ):
            raise ValueError("member expired")
        binding = principal.model_dump(mode="json", exclude={"authenticated_at"})
        return principal, canonical_json_hash(
            {"principal": binding, "credential": dict(client) if client else None}
        )
    except (ValueError, Forbidden, Unauthorized, NotFound):
        raise ContractViolation(
            "Choose a current workspace member.", code="ASSIGNMENT_MEMBER_UNAVAILABLE"
        ) from None



class CaseAssignmentRepository:
    def __init__(self, repository):
        self._r = repository
        self._work = WorkflowRepository(repository)

    def _member(self, principal_id, tenant):
        return active_workspace_member(self._r, principal_id, tenant)

    def _scope(self, context):
        tenant = self._work._scope(context, "case:write")
        self._member(context.principal_id, tenant)
        return tenant

    def preview(self, body: AssignmentInput, context):
        tenant = self._scope(context)
        target, membership = self._member(body.target_owner, tenant)
        items = []
        for selected in body.items:
            resource = ResourceRef(
                resource_type="case", resource_id=selected.case_id, tenant_id=tenant
            )
            self._r._require("case:write", "case", selected.case_id, tenant)
            self._r._policy.require(target, "case:read", resource)
            self._r._policy.require(target, "case:write", resource)
            try:
                work = self._work.get(selected.case_id, context)
            except NotFound as exc:
                if exc.to_error_detail().code != "WORK_NOT_FOUND":
                    raise
                raise ContractViolation(
                    "Only cases with a workflow support bulk owner assignment.",
                    code="ASSIGNMENT_WORKFLOW_REQUIRED",
                ) from None
            if (work.revision, work.sha256) != (selected.revision, selected.sha256):
                raise Conflict(
                    "A selected case changed; review a fresh selection.",
                    code="ASSIGNMENT_CASE_CHANGED",
                )
            content = work.content.model_copy(deep=True)
            content.owner = body.target_owner
            self._work._validate(work.kind, content, work.evidence, context, work)
            items.append(
                {
                    **selected.model_dump(),
                    "title": work.title,
                    "owner": work.content.owner,
                    "decision": work.content.decision.disposition,
                }
            )
        raw = dict(
            schema_version="case-assignment-preview/1",
            tenant_id=tenant,
            principal_id=context.principal_id,
            target_owner=body.target_owner,
            target_membership_sha256=membership,
            items=items,
            effect="owner_only_preserve_tasks_and_decision",
        )
        return AssignmentPreview.model_validate({**raw, "sha256": canonical_json_hash(raw)})

    def operation(self, key, digest, context, *, missing_ok=False):
        tenant = self._scope(context)
        row = self._r._db.execute(
            "SELECT * FROM case_owner_assignment WHERE tenant_id=? AND operation_key_sha256=?",
            (tenant, canonical_json_hash(key)),
        ).fetchone()
        if row is None:
            if missing_ok:
                return None
            raise NotFound("Assignment is not committed.", code="ASSIGNMENT_OPERATION_NOT_FOUND")
        if row["principal_id"] != context.principal_id or row["request_sha256"] != digest:
            raise Conflict(
                "Assignment belongs to another command.", code="ASSIGNMENT_OPERATION_MISMATCH"
            )
        try:
            receipt = AssignmentReceipt.model_validate_json(row["payload_json"])
            if (
                receipt.tenant_id,
                receipt.principal_id,
                receipt.target_owner,
                receipt.operation_key_sha256,
                receipt.request_sha256,
                receipt.preview_sha256,
                receipt.sha256,
                utc_text(receipt.recorded_at),
            ) != (
                tenant,
                row["principal_id"],
                row["target_owner"],
                row["operation_key_sha256"],
                digest,
                row["preview_sha256"],
                row["payload_sha256"],
                row["recorded_at"],
            ):
                raise ValueError("row binding")
        except (ValueError, TypeError):
            raise IntegrityFailure(
                "Assignment receipt integrity failed.", code="ASSIGNMENT_RECEIPT_INVALID"
            ) from None
        for item in receipt.items:
            work = self._work.get(item.case_id, context, item.revision)
            prior = self._work.get(item.case_id, context, item.previous_revision)
            if (
                work.sha256 != item.sha256
                or work.content.owner != receipt.target_owner
                or work.previous_sha256 != item.previous_sha256
                or prior.sha256 != item.previous_sha256
                or prior.content.owner != item.previous_owner
            ):
                raise IntegrityFailure(
                    "Assignment result binding failed.", code="ASSIGNMENT_RECEIPT_INVALID"
                )
        return receipt

    @_atomic
    def assign(self, body, context):
        tenant = self._scope(context)
        digest = assignment_request_hash(body)
        replay = self.operation(context.idempotency_key, digest, context, missing_ok=True)
        if replay is not None:
            return replay
        preview = self.preview(body, context)
        if preview.sha256 != body.preview_sha256:
            raise Conflict(
                "The displayed assignment preview changed.", code="ASSIGNMENT_PREVIEW_CHANGED"
            )
        results = []
        for item in preview.items:
            prior = self._work.get(item.case_id, context)
            content = prior.content.model_copy(deep=True)
            content.owner = body.target_owner
            result = self._work.update(
                item.case_id,
                UpdateWorkRequest(expected_revision=item.revision, content=content),
                context,
                receipt_key="owner-assignment:"
                + canonical_json_hash([context.idempotency_key, item.case_id]),
            )
            results.append(
                dict(
                    case_id=item.case_id,
                    revision=result.revision,
                    sha256=result.sha256,
                    previous_revision=item.revision,
                    previous_sha256=item.sha256,
                    previous_owner=item.owner,
                )
            )
        raw = dict(
            schema_version="case-assignment-receipt/1",
            tenant_id=tenant,
            principal_id=context.principal_id,
            target_owner=body.target_owner,
            target_membership_sha256=preview.target_membership_sha256,
            operation_key_sha256=canonical_json_hash(context.idempotency_key),
            request_sha256=digest,
            preview_sha256=preview.sha256,
            items=results,
            recorded_at=utc_text(self._r._guard.now()),
        )
        receipt = AssignmentReceipt.model_validate({**raw, "sha256": canonical_json_hash(raw)})
        self._r._write().execute(
            "INSERT INTO case_owner_assignment VALUES(?,?,?,?,?,?,?,?,?)",
            (
                tenant,
                receipt.operation_key_sha256,
                context.principal_id,
                body.target_owner,
                digest,
                preview.sha256,
                receipt.sha256,
                canonical_json_dumps(receipt),
                utc_text(receipt.recorded_at),
            ),
        )
        self._r.append_audit(
            AuditEventInput(
                event_type="case.owner_bulk_assigned",
                action="case:write",
                resource=ResourceRef(
                    resource_type="case_collection", resource_id=tenant, tenant_id=tenant
                ),
                decision="allowed",
                reason_code="explicit_exact_revision_assignment",
                metadata={
                    "receipt_sha256": receipt.sha256,
                    "request_sha256": digest,
                    "target_owner": body.target_owner,
                    "case_ids": [item.case_id for item in receipt.items],
                },
            ),
            context,
        )
        return receipt
