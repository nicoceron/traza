"""KYB templates, capability-link requests, portal drafts and attested submissions.

Tenant users manage templates and requests. An external counterparty holds only a
capability for one request: it can read that request's notices and requirements,
save its own server-side draft, upload through the quarantined document pipeline,
attest and submit once. Expired, revoked, submitted or inaccessible requests fail
closed with one uniform error.
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import timedelta
from typing import TYPE_CHECKING

from pydantic import SecretStr, ValidationError

from cpdi_app_state.documents import (
    DocumentRepository,
    OperationReceipts,
    atomic,
    request_digest,
    verify_chain,
)
from cpdi_app_state.sqlite import utc_deadline_key, utc_text
from cpdi_contracts import (
    AuditEventInput,
    Conflict,
    ContractViolation,
    Forbidden,
    IntegrityFailure,
    MutationContext,
    NotFound,
    ResourceLimitExceeded,
    ResourceRef,
    Unauthorized,
    canonical_json_dumps,
    canonical_json_hash,
)
from cpdi_contracts.kyb import (
    CreateKybRequest,
    DraftContent,
    KybRequestIssued,
    KybRequestPage,
    KybRequestRevision,
    KybRequestView,
    PortalDocument,
    PortalView,
    PublishTemplate,
    RequestContext,
    RevokeKybRequest,
    SaveDraft,
    SubmissionReceipt,
    SubmitKybRequest,
    TemplateContent,
    TemplatePage,
    TemplatePreview,
    TemplateRevision,
    UpdateTemplateDraft,
    draft_digest,
    field_problems,
    resolve_requirements,
)
from cpdi_contracts.ownership import ownership_summary
from cpdi_contracts.workflows import WorkTask

if TYPE_CHECKING:
    from cpdi_app_state.state import ApplicationRepositories

SESSION_MINUTES = 60
MAX_SESSIONS = 5
MAX_OPENS = 50
MAX_UPLOADS = 25
_UNAVAILABLE = "This request link is unavailable, expired or was revoked."


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def capability_actor(request_id: str) -> str:
    return "kyb-request:" + request_id


class KybRepository:
    def __init__(self, repository: ApplicationRepositories) -> None:
        self._r = repository
        self._receipts = OperationReceipts(repository)
        self._documents = DocumentRepository(repository)

    def _scope(self, context, action) -> str:
        tenant = self._r._tenant_context(context)
        self._r._require(action, "kyb", tenant, tenant)
        if isinstance(context, MutationContext) and context != self._r._guard.context:
            raise Forbidden("Mutation context changed.", code="CONTEXT_MISMATCH")
        return tenant

    def _audit(self, tenant, resource_type, identity, event, context, metadata, action):
        self._r.append_audit(
            AuditEventInput(
                event_type=event,
                action=action,
                resource=ResourceRef(
                    resource_type=resource_type, resource_id=identity, tenant_id=tenant
                ),
                decision="allowed",
                reason_code="kyb_request",
                metadata=metadata,
            ),
            context,
        )

    # Templates -------------------------------------------------------------
    def template(self, tenant, template_id, revision=None, *, published_only=True):
        row = self._r._db.execute(
            "SELECT * FROM kyb_template_revision WHERE tenant_id=? AND template_id=? "
            "AND (? IS NULL OR revision=?) AND (?=0 OR status='published') "
            "ORDER BY revision DESC LIMIT 1",
            (tenant, template_id, revision, revision, int(published_only)),
        ).fetchone()
        if row is None:
            raise NotFound("Template not found.", code="KYB_TEMPLATE_NOT_FOUND")
        try:
            value = TemplateRevision.model_validate_json(row["payload_json"])
            if (
                value.tenant_id,
                value.template_id,
                value.revision,
                value.status,
                value.updated_by,
                value.sha256,
            ) != tuple(
                row[key]
                for key in ("tenant_id", "template_id", "revision", "status", "actor_id", "sha256")
            ):
                raise ValueError("TEMPLATE_ROW_BINDING")
            verify_chain(
                self._r._db, "kyb_template_revision", "template_id", tenant, template_id, value
            )
        except (ValueError, ValidationError):
            raise IntegrityFailure(
                "Template integrity failed.", code="KYB_TEMPLATE_INTEGRITY_INVALID"
            ) from None
        return value

    def get_template(self, template_id, context, revision=None, *, published_only=True):
        tenant = self._scope(context, "case:read" if published_only else "kyb:template")
        return self.template(tenant, template_id, revision, published_only=published_only)

    def list_templates(self, context, *, published_only=True, after="", limit=20):
        tenant = self._scope(context, "case:read" if published_only else "kyb:template")
        if not 1 <= limit <= 50:
            raise ContractViolation("Template page invalid.", code="KYB_PAGE_INVALID")
        rows = self._r._db.execute(
            "SELECT template_id,max(revision) AS revision FROM kyb_template_revision "
            "WHERE tenant_id=? AND template_id>? AND (?=0 OR status='published') "
            "GROUP BY template_id ORDER BY template_id LIMIT ?",
            (tenant, after, int(published_only), limit + 1),
        ).fetchall()
        return TemplatePage(
            items=[
                self.template(tenant, r[0], r[1], published_only=published_only)
                for r in rows[:limit]
            ],
            next_cursor=rows[limit - 1][0] if len(rows) > limit else None,
        )

    def template_history(self, template_id, context, *, before=None, limit=20):
        tenant = self._scope(context, "kyb:template")
        self.template(tenant, template_id, published_only=False)
        if not 1 <= limit <= 50 or (before is not None and before < 1):
            raise ContractViolation("Template page invalid.", code="KYB_PAGE_INVALID")
        rows = self._r._db.execute(
            "SELECT revision FROM kyb_template_revision WHERE tenant_id=? AND template_id=? "
            "AND (? IS NULL OR revision<?) ORDER BY revision DESC LIMIT ?",
            (tenant, template_id, before, before, limit + 1),
        ).fetchall()
        return TemplatePage(
            items=[
                self.template(tenant, template_id, r[0], published_only=False) for r in rows[:limit]
            ],
            next_cursor=str(rows[limit - 1][0]) if len(rows) > limit else None,
        )

    def _append_template(self, content, status, digest, action, context, prior=None):
        tenant = self._scope(context, "kyb:template")
        raw = dict(
            schema_version="kyb-template/1",
            tenant_id=tenant,
            template_id=prior.template_id if prior else self._r._guard.new_id("kybtemplate"),
            revision=prior.revision + 1 if prior else 1,
            status=status,
            content=content.model_dump(mode="json"),
            updated_by=context.principal_id,
            updated_at=utc_text(self._r._guard.now()),
            previous_sha256=prior.sha256 if prior else None,
        )
        value = TemplateRevision.model_validate({**raw, "sha256": canonical_json_hash(raw)})
        payload = canonical_json_dumps(value)
        if len(payload.encode()) > 131072:
            raise ContractViolation(
                "Template exceeds its size bound.", code="KYB_TEMPLATE_TOO_LARGE"
            )
        self._r._write().execute(
            "INSERT INTO kyb_template_revision VALUES(?,?,?,?,?,?,?)",
            (
                tenant,
                value.template_id,
                value.revision,
                status,
                context.principal_id,
                value.sha256,
                payload,
            ),
        )
        self._receipts.remember(
            tenant,
            context.idempotency_key,
            context.principal_id,
            digest,
            action,
            "kyb_template",
            value.template_id,
            value.revision,
        )
        self._audit(
            tenant,
            "kyb_template",
            value.template_id,
            "kyb_template." + status,
            context,
            {"revision": value.revision, "sha256": value.sha256},
            "kyb:template",
        )
        return value

    def _template_replay(self, action, body, context):
        tenant = self._scope(context, "kyb:template")
        digest = request_digest(action, body)
        found = self._receipts.find(tenant, context.idempotency_key, context.principal_id, digest)
        if found is None:
            return None, digest
        return self.template(
            tenant, found.resource_id, found.revision, published_only=False
        ), digest

    @atomic
    def create_template(self, content: TemplateContent, context) -> TemplateRevision:
        replay, digest = self._template_replay("template.create", content, context)
        return replay or self._append_template(content, "draft", digest, "template.create", context)

    @atomic
    def draft_template(self, template_id, body: UpdateTemplateDraft, context) -> TemplateRevision:
        replay, digest = self._template_replay("template.draft:" + template_id, body, context)
        if replay:
            return replay
        prior = self.template(context.tenant_id, template_id, published_only=False)
        if prior.revision != body.expected_revision:
            raise Conflict("Template changed; reopen it.", code="KYB_TEMPLATE_VERSION_CONFLICT")
        return self._append_template(
            body.content, "draft", digest, "template.draft", context, prior
        )

    @atomic
    def publish_template(self, template_id, body: PublishTemplate, context) -> TemplateRevision:
        replay, digest = self._template_replay("template.publish:" + template_id, body, context)
        if replay:
            return replay
        prior = self.template(context.tenant_id, template_id, published_only=False)
        if prior.revision != body.expected_revision:
            raise Conflict("Template changed; reopen it.", code="KYB_TEMPLATE_VERSION_CONFLICT")
        if prior.status != "draft":
            raise Conflict(
                "Save a new draft before publishing.", code="KYB_TEMPLATE_DRAFT_REQUIRED"
            )
        if canonical_json_hash(prior.content) != body.content_sha256:
            raise Conflict("Preview differs from the draft.", code="KYB_TEMPLATE_PREVIEW_MISMATCH")
        if prior.content.valid_until and prior.content.valid_until < self._r._guard.now().date():
            raise ContractViolation(
                "The version validity date has passed.", code="KYB_TEMPLATE_EXPIRED"
            )
        return self._append_template(
            prior.content, "published", digest, "template.publish", context, prior
        )

    def preview(self, body: TemplatePreview, context):
        self._scope(context, "case:read")
        return resolve_requirements(body.content, body.context)

    # Requests ------------------------------------------------------------------
    def request_revision(self, tenant, request_id, revision=None) -> KybRequestRevision:
        row = self._r._db.execute(
            "SELECT * FROM kyb_request_revision WHERE tenant_id=? AND request_id=? "
            "AND (? IS NULL OR revision=?) ORDER BY revision DESC LIMIT 1",
            (tenant, request_id, revision, revision),
        ).fetchone()
        if row is None:
            raise NotFound("Request not found.", code="KYB_REQUEST_NOT_FOUND")
        try:
            value = KybRequestRevision.model_validate_json(row["payload_json"])
            if (
                value.tenant_id,
                value.request_id,
                value.revision,
                value.case_id,
                value.status,
                value.updated_by,
                value.sha256,
            ) != tuple(
                row[key]
                for key in (
                    "tenant_id",
                    "request_id",
                    "revision",
                    "case_id",
                    "status",
                    "actor_id",
                    "sha256",
                )
            ):
                raise ValueError("REQUEST_ROW_BINDING")
            verify_chain(
                self._r._db, "kyb_request_revision", "request_id", tenant, request_id, value
            )
        except (ValueError, ValidationError):
            raise IntegrityFailure(
                "Request integrity failed.", code="KYB_REQUEST_INTEGRITY_INVALID"
            ) from None
        return value

    def _state(self, tenant, request_id):
        row = self._r._db.execute(
            "SELECT * FROM kyb_request_state WHERE tenant_id=? AND request_id=?",
            (tenant, request_id),
        ).fetchone()
        if row is None:
            raise NotFound("Request not found.", code="KYB_REQUEST_NOT_FOUND")
        return row

    def _expired(self, value: KybRequestRevision) -> bool:
        return utc_deadline_key(value.expires_at) <= utc_deadline_key(self._r._guard.now())

    def request_view(self, value: KybRequestRevision) -> KybRequestView:
        effective = value.status
        if value.status in {"issued", "opened"} and self._expired(value):
            effective = "expired"
        return KybRequestView(request=value, effective_status=effective)

    def get_request(self, request_id, context, revision=None) -> KybRequestView:
        tenant = self._scope(context, "case:read")
        value = self.request_revision(tenant, request_id, revision)
        self._r._visible_case_row(tenant, value.case_id)
        return self.request_view(value)

    def list_requests(self, case_id, context, *, after="", limit=20) -> KybRequestPage:
        tenant = self._scope(context, "case:read")
        self._r._visible_case_row(tenant, case_id)
        if not 1 <= limit <= 50:
            raise ContractViolation("Request page invalid.", code="KYB_PAGE_INVALID")
        rows = self._r._db.execute(
            "SELECT request_id,revision FROM kyb_request_state WHERE tenant_id=? AND case_id=? "
            "AND request_id>? ORDER BY request_id LIMIT ?",
            (tenant, case_id, after, limit + 1),
        ).fetchall()
        return KybRequestPage(
            items=[
                self.request_view(self.request_revision(tenant, r[0], r[1])) for r in rows[:limit]
            ],
            next_cursor=rows[limit - 1][0] if len(rows) > limit else None,
        )

    def _receipt(self, tenant, request_id) -> SubmissionReceipt | None:
        row = self._r._db.execute(
            "SELECT * FROM kyb_submission WHERE tenant_id=? AND request_id=?",
            (tenant, request_id),
        ).fetchone()
        if row is None:
            return None
        try:
            value = SubmissionReceipt.model_validate_json(row["payload_json"])
            if (value.receipt_id, value.request_id, value.case_id, value.sha256) != (
                row["receipt_id"],
                row["request_id"],
                row["case_id"],
                row["sha256"],
            ):
                raise ValueError("SUBMISSION_ROW_BINDING")
        except (ValueError, ValidationError):
            raise IntegrityFailure(
                "Submission integrity failed.", code="KYB_SUBMISSION_INTEGRITY_INVALID"
            ) from None
        return value

    def submission(self, request_id, context) -> SubmissionReceipt:
        tenant = self._scope(context, "case:read")
        value = self.request_revision(tenant, request_id)
        self._r._visible_case_row(tenant, value.case_id)
        receipt = self._receipt(tenant, request_id)
        if receipt is None:
            raise NotFound("No submission was received.", code="KYB_SUBMISSION_NOT_FOUND")
        return receipt

    def _append_request(self, prior: KybRequestRevision, actor, **changes) -> KybRequestRevision:
        raw = prior.model_dump(mode="json", exclude={"sha256"})
        raw.update(
            {
                key: (value.model_dump(mode="json") if hasattr(value, "model_dump") else value)
                for key, value in changes.items()
            }
        )
        raw.update(
            revision=prior.revision + 1,
            updated_by=actor,
            updated_at=utc_text(self._r._guard.now()),
            previous_sha256=prior.sha256,
        )
        return self._insert_request(raw)

    def _insert_request(self, raw) -> KybRequestRevision:
        value = KybRequestRevision.model_validate({**raw, "sha256": canonical_json_hash(raw)})
        self._r._write().execute(
            "INSERT INTO kyb_request_revision VALUES(?,?,?,?,?,?,?,?)",
            (
                value.tenant_id,
                value.request_id,
                value.revision,
                value.case_id,
                value.status,
                value.updated_by,
                value.sha256,
                canonical_json_dumps(value),
            ),
        )
        if value.revision > 1:
            self._r._db.execute(
                "UPDATE kyb_request_state SET revision=?,status=?,receipt_id=? "
                "WHERE tenant_id=? AND request_id=?",
                (value.revision, value.status, value.receipt_id, value.tenant_id, value.request_id),
            )
        return value

    @atomic
    def create_request(self, body: CreateKybRequest, portal_origin: str, context):
        tenant = self._scope(context, "kyb:request")
        self._scope(context, "case:write")
        digest = request_digest("kyb.request.create", body)
        if self._receipts.find(tenant, context.idempotency_key, context.principal_id, digest):
            raise Conflict(
                "The link was shown once. Revoke this request and issue a new one if it was lost.",
                code="KYB_LINK_ALREADY_ISSUED",
            )
        template = self.template(tenant, body.template_id, body.template_revision)
        if template.sha256 != body.template_sha256:
            raise Conflict("Template selection changed.", code="KYB_TEMPLATE_SELECTION_MISMATCH")
        now = self._r._guard.now()
        if template.content.valid_until and template.content.valid_until < now.date():
            raise ContractViolation(
                "This template version is no longer valid.", code="KYB_TEMPLATE_EXPIRED"
            )
        from cpdi_app_state.workflows import WorkflowRepository

        workflows = WorkflowRepository(self._r)
        work = workflows.get(body.case_id, context)
        if work.revision != body.expected_case_revision:
            raise Conflict("Case changed; reopen it.", code="VERSION_CONFLICT")
        scope = work.content.scope
        declared = RequestContext(
            relationship=scope.relationship,
            jurisdiction=scope.jurisdiction,
            activity=scope.activity,
        )
        requirements = resolve_requirements(template.content, declared)
        if not (requirements.fields or requirements.documents or requirements.request_ownership):
            raise ContractViolation(
                "No requirement applies to this case context.", code="KYB_REQUEST_EMPTY"
            )
        request_id = self._r._guard.new_id("kybrequest")
        task_id = "kyb-" + request_id
        expires_at = now + timedelta(days=body.expires_in_days)
        content = work.content.model_copy(deep=True)
        if len(content.tasks) >= 100:
            raise ResourceLimitExceeded("The case task limit was reached.", code="WORK_TASK_LIMIT")
        content.tasks.append(
            WorkTask(
                task_id=task_id,
                title=(
                    f"Documentos solicitados: {template.content.name} · "
                    f"{body.recipient.organization}"
                )[:1000],
                owner=context.principal_id,
                due_date=expires_at.date(),
            )
        )
        revised = workflows._append(
            work.case_id,
            work.kind,
            work.title,
            content,
            work.evidence,
            digest,
            context,
            prior=work,
        )
        token = secrets.token_urlsafe(32)
        raw = dict(
            schema_version="kyb-request/1",
            tenant_id=tenant,
            request_id=request_id,
            revision=1,
            case_id=work.case_id,
            case_revision=revised.revision,
            task_id=task_id,
            template_id=template.template_id,
            template_revision=template.revision,
            template_sha256=template.sha256,
            template_name=template.content.name,
            purpose_notice=template.content.purpose_notice,
            retention_notice=template.content.retention_notice,
            attestation_text=template.content.attestation_text,
            context=declared.model_dump(mode="json"),
            requirements=requirements.model_dump(mode="json"),
            recipient=body.recipient.model_dump(mode="json"),
            purpose=body.purpose,
            delivery="manual_capability_link",
            email_delivery="not_configured",
            status="issued",
            expires_at=utc_text(expires_at),
            issued_by=context.principal_id,
            issued_at=utc_text(now),
            first_opened_at=None,
            last_opened_at=None,
            open_count=0,
            submitted_at=None,
            receipt_id=None,
            submission_sha256=None,
            revoked_by=None,
            revoked_at=None,
            revocation_reason="",
            updated_by=context.principal_id,
            updated_at=utc_text(now),
            previous_sha256=None,
        )
        value = self._insert_request(raw)
        self._r._db.execute(
            "INSERT INTO kyb_request_state(tenant_id,request_id,case_id,task_id,revision,status,"
            "token_hash,expires_at) VALUES(?,?,?,?,?,?,?,?)",
            (
                tenant,
                request_id,
                value.case_id,
                task_id,
                1,
                "issued",
                token_hash(token),
                utc_text(expires_at),
            ),
        )
        self._receipts.remember(
            tenant,
            context.idempotency_key,
            context.principal_id,
            digest,
            "kyb.request.create",
            "kyb_request",
            request_id,
            1,
        )
        self._audit(
            tenant,
            "case",
            value.case_id,
            "kyb.request_issued",
            context,
            {
                "request_id": request_id,
                "template_id": template.template_id,
                "template_revision": template.revision,
                "template_sha256": template.sha256,
                "task_id": task_id,
                "expires_at": value.expires_at.isoformat(),
                "delivery": "manual_capability_link",
                "email_delivery": "not_configured",
            },
            "kyb:request",
        )
        return KybRequestIssued(
            request=value,
            link=SecretStr(f"{portal_origin}/submit#request={token}"),
            case_revision=revised.revision,
        )

    def _close(self, tenant, request_id, actor, reason, context) -> int:
        """Remove disposable portal state and unsubmitted uploads for a closed request."""
        self._r._write().execute(
            "DELETE FROM kyb_submission_draft WHERE tenant_id=? AND request_id=?",
            (tenant, request_id),
        )
        self._r._db.execute(
            "DELETE FROM kyb_portal_session WHERE tenant_id=? AND request_id=?",
            (tenant, request_id),
        )
        submitted = self._receipt(tenant, request_id)
        kept = {item.document_id for item in submitted.documents} if submitted else set()
        withdrawn = 0
        for row in self._r._db.execute(
            "SELECT document_id FROM document_state WHERE tenant_id=? AND request_id=? "
            "AND quarantine NOT IN ('deletion_pending','deleted') ORDER BY document_id",
            (tenant, request_id),
        ).fetchall():
            if row[0] in kept:
                continue
            prior = self._documents.revision(tenant, row[0])
            self._documents._withdraw(tenant, prior, actor, reason)
            withdrawn += 1
        self._r._db.execute(
            "UPDATE kyb_request_state SET reconciled_at=? WHERE tenant_id=? AND request_id=?",
            (utc_text(self._r._guard.now()), tenant, request_id),
        )
        return withdrawn

    @atomic
    def revoke(self, request_id, body: RevokeKybRequest, context) -> KybRequestView:
        tenant = self._scope(context, "kyb:request")
        digest = request_digest("kyb.request.revoke:" + request_id, body)
        found = self._receipts.find(tenant, context.idempotency_key, context.principal_id, digest)
        if found is not None:
            return self.request_view(self.request_revision(tenant, request_id, found.revision))
        prior = self.request_revision(tenant, request_id)
        self._r._visible_case_row(tenant, prior.case_id)
        if prior.revision != body.expected_revision:
            raise Conflict("Request changed; reopen it.", code="KYB_REQUEST_VERSION_CONFLICT")
        if prior.status in {"submitted", "revoked"}:
            raise Conflict("The request is already closed.", code="KYB_REQUEST_CLOSED")
        now = self._r._guard.now()
        value = self._append_request(
            prior,
            context.principal_id,
            status="revoked",
            revoked_by=context.principal_id,
            revoked_at=utc_text(now),
            revocation_reason=body.reason,
        )
        withdrawn = self._close(
            tenant,
            request_id,
            context.principal_id,
            "Solicitud revocada antes del envío; el archivo no enviado se retira.",
            context,
        )
        self._receipts.remember(
            tenant,
            context.idempotency_key,
            context.principal_id,
            digest,
            "kyb.request.revoke",
            "kyb_request",
            request_id,
            value.revision,
        )
        self._audit(
            tenant,
            "case",
            value.case_id,
            "kyb.request_revoked",
            context,
            {"request_id": request_id, "reason": body.reason, "withdrawn_uploads": withdrawn},
            "kyb:request",
        )
        return self.request_view(value)

    def reconcile_expired(self, context, *, limit=10) -> int:
        """Internal: close expired unsubmitted requests exactly once."""
        self._documents._internal(context)
        rows = self._r._db.execute(
            "SELECT tenant_id,request_id,case_id FROM kyb_request_state WHERE reconciled_at IS "
            "NULL AND status IN ('issued','opened') AND cpdi_utc_deadline(expires_at)<="
            "cpdi_utc_deadline(?) ORDER BY expires_at,request_id LIMIT ?",
            (utc_text(self._r._guard.now()), min(10, max(1, limit))),
        ).fetchall()
        for row in rows:
            withdrawn = self._close(
                row[0],
                row[1],
                context.principal_id,
                "Solicitud vencida sin envío; el archivo no enviado se retira.",
                context,
            )
            self._audit(
                row[0],
                "case",
                row[2],
                "kyb.request_expired",
                context,
                {"request_id": row[1], "withdrawn_uploads": withdrawn},
                "internal:document_processing",
            )
        return len(rows)

    # Capability portal -----------------------------------------------------------
    def _denied(self):
        return Unauthorized(_UNAVAILABLE, code="KYB_LINK_UNAVAILABLE")

    def _usable(self, row, *, writable: bool) -> KybRequestRevision:
        tenant, request_id = row["tenant_id"], row["request_id"]
        try:
            from cpdi_app_state.lifecycle import LifecycleRepository

            LifecycleRepository(self._r).assert_case_access(tenant, row["case_id"])
            self._r._visible_case_row(tenant, row["case_id"])
            value = self.request_revision(tenant, request_id)
            if value.revision != row["revision"] or value.status != row["status"]:
                raise ValueError("KYB_STATE_DRIFT")
            issuer = self._r.get_principal(value.issued_by)
            self._r._policy.require(
                issuer,
                "kyb:request",
                ResourceRef(resource_type="kyb", resource_id=request_id, tenant_id=tenant),
            )
        except (Forbidden, Unauthorized, NotFound, ValueError, IntegrityFailure):
            raise self._denied() from None
        if value.status == "revoked" or (value.status != "submitted" and self._expired(value)):
            raise self._denied()
        if writable and value.status == "submitted":
            raise Conflict("This request was already submitted.", code="KYB_ALREADY_SUBMITTED")
        return value

    def resolve_link(self, token: str):
        """Read-only capability check before a portal write session is opened."""
        if not isinstance(token, str) or not 40 <= len(token) <= 128:
            raise self._denied()
        row = self._r._db.execute(
            "SELECT * FROM kyb_request_state WHERE token_hash=?", (token_hash(token),)
        ).fetchone()
        if row is None:
            raise self._denied()
        value = self._usable(row, writable=False)
        if value.status == "submitted":
            # A submitted link fails closed; the receipt stays in the prior session only.
            raise self._denied()
        return row["tenant_id"], row["request_id"]

    def _portal(self, context, tenant, request_id):
        self._r._context_matches(context)
        if context.tenant_id != tenant or context.principal_id != capability_actor(request_id):
            raise Forbidden("Capability context differs.", code="KYB_CONTEXT_MISMATCH")

    @atomic
    def exchange(self, token: str, context):
        tenant, request_id = self.resolve_link(token)
        self._portal(context, tenant, request_id)
        prior = self.request_revision(tenant, request_id)
        now = self._r._guard.now()
        self._r._write().execute(
            "DELETE FROM kyb_portal_session WHERE tenant_id=? AND request_id=? AND "
            "(closed_at IS NOT NULL OR cpdi_utc_deadline(expires_at)<=cpdi_utc_deadline(?))",
            (tenant, request_id, utc_text(now)),
        )
        live = self._r._db.execute(
            "SELECT count(*) FROM kyb_portal_session WHERE tenant_id=? AND request_id=?",
            (tenant, request_id),
        ).fetchone()[0]
        if live >= MAX_SESSIONS or prior.open_count >= MAX_OPENS:
            raise ResourceLimitExceeded(
                "Too many open sessions for this request; retry later.", code="KYB_SESSION_LIMIT"
            )
        value = self._append_request(
            prior,
            capability_actor(request_id),
            status="opened",
            first_opened_at=utc_text(prior.first_opened_at or now),
            last_opened_at=utc_text(now),
            open_count=prior.open_count + 1,
        )
        session = secrets.token_urlsafe(32)
        until = min(value.expires_at, now + timedelta(minutes=SESSION_MINUTES))
        self._r._db.execute(
            "INSERT INTO kyb_portal_session VALUES(?,?,?,?,NULL)",
            (token_hash(session), tenant, request_id, utc_text(until)),
        )
        self._audit(
            tenant,
            "case",
            value.case_id,
            "kyb.request_opened",
            context,
            {
                "request_id": request_id,
                "open_count": value.open_count,
                "recipient_identity": "capability_holder_not_identified",
            },
            "kyb:portal",
        )
        return self._view(tenant, value, until), session, until

    def session(self, session_token: str, *, writable: bool):
        if not isinstance(session_token, str) or not 40 <= len(session_token) <= 128:
            raise self._denied()
        row = self._r._db.execute(
            "SELECT s.expires_at AS session_expires_at, r.* FROM kyb_portal_session s JOIN "
            "kyb_request_state r ON r.tenant_id=s.tenant_id AND r.request_id=s.request_id "
            "WHERE s.token_hash=? AND s.closed_at IS NULL AND "
            "cpdi_utc_deadline(s.expires_at)>cpdi_utc_deadline(?)",
            (token_hash(session_token), utc_text(self._r._guard.now())),
        ).fetchone()
        if row is None:
            raise self._denied()
        value = self._usable(row, writable=writable)
        return row["tenant_id"], value, row["session_expires_at"]

    def _draft(self, tenant, request_id):
        row = self._r._db.execute(
            "SELECT * FROM kyb_submission_draft WHERE tenant_id=? AND request_id=?",
            (tenant, request_id),
        ).fetchone()
        if row is None:
            return 0, DraftContent()
        content = DraftContent.model_validate_json(row["payload_json"])
        if draft_digest(content) != row["sha256"]:
            raise IntegrityFailure("Draft integrity failed.", code="KYB_DRAFT_INTEGRITY")
        return row["version"], content

    def _portal_documents(self, tenant, request_id) -> list[PortalDocument]:
        items = []
        for row in self._r._db.execute(
            "SELECT document_id FROM document_state WHERE tenant_id=? AND request_id=? "
            "ORDER BY document_id LIMIT 100",
            (tenant, request_id),
        ).fetchall():
            value = self._documents.revision(tenant, row[0])
            removed = value.quarantine in {"deletion_pending", "deleted"}
            items.append(
                PortalDocument(
                    document_id=value.document_id,
                    requirement_key=value.requirement_key,
                    media_type=value.media_type,
                    size_bytes=value.object.size_bytes,
                    object_sha256=value.object.sha256,
                    display_name=self._documents.view(tenant, value).display_name,
                    state="removed" if removed else value.quarantine,
                    uploaded_at=value.uploaded_at,
                )
            )
        return items

    def _view(self, tenant, value: KybRequestRevision, session_until) -> PortalView:
        version, draft = self._draft(tenant, value.request_id)
        return PortalView(
            request_id=value.request_id,
            recipient_name=value.recipient.name,
            recipient_organization=value.recipient.organization,
            template_name=value.template_name,
            purpose=value.purpose,
            purpose_notice=value.purpose_notice,
            retention_notice=value.retention_notice,
            attestation_text=value.attestation_text,
            requirements=value.requirements,
            status="submitted" if value.status == "submitted" else "open",
            expires_at=value.expires_at,
            session_expires_at=session_until,
            draft_version=version,
            draft_sha256=draft_digest(draft),
            draft=draft,
            documents=self._portal_documents(tenant, value.request_id),
            receipt=self._receipt(tenant, value.request_id),
            scanner_configured=False,
        )

    def portal_view(self, session_token: str) -> PortalView:
        tenant, value, until = self.session(session_token, writable=False)
        return self._view(tenant, value, until)

    def _portal_replay(self, tenant, action, body, context):
        digest = request_digest(action, body)
        return self._receipts.find(
            tenant, context.idempotency_key, context.principal_id, digest
        ), digest

    @atomic
    def save_draft(self, session_token: str, body: SaveDraft, context) -> PortalView:
        tenant, value, until = self.session(session_token, writable=False)
        self._portal(context, tenant, value.request_id)
        found, digest = self._portal_replay(tenant, "portal.draft", body, context)
        if found is not None:
            return self._view(tenant, value, until)
        tenant, value, until = self.session(session_token, writable=True)
        version, _ = self._draft(tenant, value.request_id)
        if body.expected_version != version:
            raise Conflict(
                "The draft changed in another window.", code="KYB_DRAFT_VERSION_CONFLICT"
            )
        requested = {field.field_id: field for field in value.requirements.fields}
        for key, text in body.content.values.items():
            if key not in requested:
                raise ContractViolation(
                    "A field was not requested.", code="KYB_FIELD_NOT_REQUESTED"
                )
            if len(text) > requested[key].max_length:
                raise ContractViolation("A value is too long.", code="KYB_FIELD_TOO_LONG")
        table = body.content.ownership
        if (table.parties or table.holdings or body.content.ownership_as_of) and not (
            value.requirements.request_ownership
        ):
            raise ContractViolation(
                "Ownership was not requested.", code="KYB_OWNERSHIP_NOT_REQUESTED"
            )
        try:
            ownership_summary(table)
        except ValueError as error:
            raise ContractViolation("Ownership table is inconsistent.", code=str(error)) from None
        content = DraftContent.model_validate_json(body.content.model_dump_json())
        payload = canonical_json_dumps(content)
        self._r._write().execute(
            "INSERT INTO kyb_submission_draft VALUES(?,?,?,?,?,?) ON CONFLICT(tenant_id,"
            "request_id) DO UPDATE SET version=excluded.version,sha256=excluded.sha256,"
            "payload_json=excluded.payload_json,updated_at=excluded.updated_at",
            (
                tenant,
                value.request_id,
                version + 1,
                draft_digest(content),
                payload,
                utc_text(self._r._guard.now()),
            ),
        )
        self._receipts.remember(
            tenant,
            context.idempotency_key,
            context.principal_id,
            digest,
            "portal.draft",
            "kyb_request",
            value.request_id,
            version + 1,
        )
        return self._view(tenant, value, until)

    def upload_binding(self, session_token, requirement_key, media_type, context) -> dict:
        """Authorize one counterparty upload for an exact requested document slot."""
        tenant, value, _ = self.session(session_token, writable=True)
        self._portal(context, tenant, value.request_id)
        requirement = next(
            (d for d in value.requirements.documents if d.document_key == requirement_key), None
        )
        if requirement is None:
            raise ContractViolation(
                "That document was not requested.", code="KYB_DOCUMENT_NOT_REQUESTED"
            )
        if media_type not in requirement.accepted_media_types:
            raise ContractViolation(
                "This file type is not accepted for that document.",
                code="KYB_MEDIA_TYPE_NOT_ACCEPTED",
            )
        present = sum(
            item.requirement_key == requirement_key and item.state not in {"removed", "infected"}
            for item in self._portal_documents(tenant, value.request_id)
        )
        if present >= requirement.max_files:
            raise Conflict("Remove a file before adding another.", code="KYB_DOCUMENT_SLOT_FULL")
        return {
            "tenant_id": tenant,
            "case_id": value.case_id,
            "actor": capability_actor(value.request_id),
            "origin": "counterparty_submission",
            "provenance": "counterparty_declaration",
            "request_id": value.request_id,
            "requirement_key": requirement_key,
        }

    def count_upload(self, tenant, request_id) -> None:
        cursor = self._r._write().execute(
            "UPDATE kyb_request_state SET uploads=uploads+1 WHERE tenant_id=? AND request_id=? "
            "AND uploads<?",
            (tenant, request_id, MAX_UPLOADS),
        )
        if cursor.rowcount != 1:
            raise ResourceLimitExceeded(
                "The upload limit for this request was reached.", code="KYB_UPLOAD_LIMIT"
            )

    @atomic
    def remove_document(self, session_token, document_id, context) -> PortalView:
        tenant, value, until = self.session(session_token, writable=True)
        self._portal(context, tenant, value.request_id)
        found, _ = self._portal_replay(tenant, "portal.remove:" + document_id, {}, context)
        if found is not None:
            return self._view(tenant, value, until)
        try:
            document = self._documents.revision(tenant, document_id)
        except NotFound:
            raise NotFound("File not found.", code="DOCUMENT_NOT_FOUND") from None
        if document.request_id != value.request_id:
            raise NotFound("File not found.", code="DOCUMENT_NOT_FOUND")
        withdrawn = self._documents._withdraw(
            tenant,
            document,
            context.principal_id,
            "Retirado por la contraparte antes del envío.",
        )
        self._receipts.remember(
            tenant,
            context.idempotency_key,
            context.principal_id,
            request_digest("portal.remove:" + document_id, {}),
            "portal.remove",
            "document",
            document_id,
            withdrawn.revision,
        )
        self._audit(
            tenant,
            "case",
            value.case_id,
            "kyb.upload_removed",
            context,
            {"request_id": value.request_id, "document_id": document_id},
            "kyb:portal",
        )
        return self._view(tenant, value, until)

    @atomic
    def submit(self, session_token: str, body: SubmitKybRequest, context) -> SubmissionReceipt:
        tenant, value, _ = self.session(session_token, writable=False)
        self._portal(context, tenant, value.request_id)
        found, digest = self._portal_replay(tenant, "portal.submit", body, context)
        if found is not None:
            return self._receipt(tenant, value.request_id)
        tenant, value, _ = self.session(session_token, writable=True)
        version, draft = self._draft(tenant, value.request_id)
        if (version, draft_digest(draft)) != (body.expected_draft_version, body.draft_sha256):
            raise Conflict(
                "Save and review the latest draft before submitting.",
                code="KYB_DRAFT_VERSION_CONFLICT",
            )
        problems = field_problems(value.requirements, draft.values)
        documents = [
            item
            for item in self._portal_documents(tenant, value.request_id)
            if item.state != "removed"
        ]
        for requirement in value.requirements.documents:
            chosen = [d for d in documents if d.requirement_key == requirement.document_key]
            if any(d.state == "infected" for d in chosen):
                problems.append(f"{requirement.document_key}:DOCUMENT_INFECTED")
            elif requirement.required and not chosen:
                problems.append(f"{requirement.document_key}:DOCUMENT_REQUIRED")
            elif len(chosen) > requirement.max_files:
                problems.append(f"{requirement.document_key}:DOCUMENT_TOO_MANY")
        if value.requirements.request_ownership:
            if not draft.ownership.holdings:
                problems.append("ownership:OWNERSHIP_REQUIRED")
            if draft.ownership_as_of is None:
                problems.append("ownership:OWNERSHIP_AS_OF_REQUIRED")
        if problems:
            raise ContractViolation(
                "The submission is incomplete.",
                code="KYB_SUBMISSION_INCOMPLETE",
                details={"problems": problems[:60]},
            )
        now = self._r._guard.now()
        attestation = {
            "text": value.attestation_text,
            "signer_name": body.attestation.signer_name,
            "signer_role": body.attestation.signer_role,
            "accepted": True,
        }
        raw = dict(
            schema_version="kyb-submission/1",
            receipt_id=self._r._guard.new_id("kybreceipt"),
            tenant_id=tenant,
            request_id=value.request_id,
            case_id=value.case_id,
            request_sha256=value.sha256,
            template_sha256=value.template_sha256,
            provenance="counterparty_declaration",
            values={k: v for k, v in sorted(draft.values.items()) if v.strip()},
            documents=[
                {
                    "requirement_key": d.requirement_key,
                    "document_id": d.document_id,
                    "object_sha256": d.object_sha256,
                    "media_type": d.media_type,
                    "size_bytes": d.size_bytes,
                }
                for d in documents
            ],
            ownership=draft.ownership.model_dump(mode="json")
            if value.requirements.request_ownership
            else None,
            ownership_as_of=draft.ownership_as_of.isoformat() if draft.ownership_as_of else None,
            signer_name=body.attestation.signer_name,
            signer_role=body.attestation.signer_role,
            attestation_sha256=canonical_json_hash(attestation),
            draft_sha256=body.draft_sha256,
            submitted_at=utc_text(now),
        )
        receipt = SubmissionReceipt.model_validate({**raw, "sha256": canonical_json_hash(raw)})
        self._r._write().execute(
            "INSERT INTO kyb_submission VALUES(?,?,?,?,?,?,?)",
            (
                receipt.receipt_id,
                tenant,
                value.request_id,
                value.case_id,
                receipt.sha256,
                canonical_json_dumps(receipt),
                utc_text(now),
            ),
        )
        revised = self._append_request(
            value,
            context.principal_id,
            status="submitted",
            submitted_at=utc_text(now),
            receipt_id=receipt.receipt_id,
            submission_sha256=receipt.sha256,
        )
        self._r._db.execute(
            "DELETE FROM kyb_submission_draft WHERE tenant_id=? AND request_id=?",
            (tenant, value.request_id),
        )
        self._receipts.remember(
            tenant,
            context.idempotency_key,
            context.principal_id,
            digest,
            "portal.submit",
            "kyb_request",
            value.request_id,
            revised.revision,
        )
        self._audit(
            tenant,
            "case",
            value.case_id,
            "kyb.submitted",
            context,
            {
                "request_id": value.request_id,
                "receipt_id": receipt.receipt_id,
                "sha256": receipt.sha256,
                "documents": len(receipt.documents),
            },
            "kyb:portal",
        )
        return receipt

    @atomic
    def close_session(self, session_token: str, context) -> None:
        row = self._r._db.execute(
            "SELECT tenant_id,request_id FROM kyb_portal_session WHERE token_hash=?",
            (token_hash(session_token),),
        ).fetchone()
        if row is None:
            return
        self._portal(context, row[0], row[1])
        self._r._write().execute(
            "UPDATE kyb_portal_session SET closed_at=? WHERE token_hash=?",
            (utc_text(self._r._guard.now()), token_hash(session_token)),
        )

    def session_scope(self, session_token: str):
        """Tenant and request for context construction; no content is returned."""
        tenant, value, _ = self.session(session_token, writable=False)
        return tenant, value.request_id

    # Case task gate ---------------------------------------------------------------
    def assert_task_transitions(self, tenant, case_id, prior_content, content) -> None:
        rows = self._r._db.execute(
            "SELECT request_id,task_id,status,expires_at,receipt_id FROM kyb_request_state "
            "WHERE tenant_id=? AND case_id=?",
            (tenant, case_id),
        ).fetchall()
        if not rows:
            return
        before = {task.task_id: task for task in (prior_content.tasks if prior_content else [])}
        after = {task.task_id: task for task in content.tasks}
        now = utc_deadline_key(self._r._guard.now())
        for row in rows:
            open_request = row["status"] in {"issued", "opened"} and (
                utc_deadline_key(row["expires_at"]) > now
            )
            task, prior = after.get(row["task_id"]), before.get(row["task_id"])
            if task is None:
                if prior is not None and open_request:
                    raise Conflict(
                        "A task linked to an open document request cannot be removed.",
                        code="KYB_TASK_REQUEST_OPEN",
                    )
                continue
            if prior is not None and prior.status == task.status:
                continue
            if task.status == "done" and (
                row["status"] != "submitted"
                or not row["receipt_id"]
                or row["receipt_id"] not in task.receipt
            ):
                raise ContractViolation(
                    "Close this task only with the counterparty submission receipt.",
                    code="KYB_TASK_SUBMISSION_RECEIPT_REQUIRED",
                )
            if task.status == "cancelled" and open_request:
                raise Conflict(
                    "Revoke the open document request before cancelling its task.",
                    code="KYB_TASK_REQUEST_OPEN",
                )


__all__ = ["KybRepository", "capability_actor", "token_hash"]
