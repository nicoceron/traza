"""Quarantined tenant documents, leased processing steps and extraction records.

P05 never sees document bytes. It records hash-bound revisions, reserves object keys
before P20 stores bytes, leases scan/extraction/purge steps to the signed P21 path and
keeps private text in a deletable table whose hashes are bound by immutable records.
"""

from __future__ import annotations

import json
from datetime import timedelta
from functools import wraps
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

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
    canonical_json_dumps,
    canonical_json_hash,
)
from cpdi_contracts.documents import (
    MAX_PAGES,
    CorrectExtraction,
    DeleteDocument,
    DeletionReceipt,
    DocumentClaim,
    DocumentHistory,
    DocumentOperation,
    DocumentPage,
    DocumentRevision,
    DocumentView,
    DocumentWorkReceipt,
    DocumentWorkTicket,
    DocumentWorkTicketPage,
    ExtractionOutcome,
    ExtractionPage,
    ExtractionRevision,
    ExtractionSummary,
    ExtractionView,
    PageLocator,
    PageText,
    PurgeOutcome,
    RecordExtraction,
    RescanDocument,
    ReviewExtraction,
    ScanOutcome,
    ScanResult,
    StoredObject,
    pages_digest,
)

if TYPE_CHECKING:
    from cpdi_app_state.state import ApplicationRepositories

SCAN_ATTEMPTS = 3
EXTRACT_ATTEMPTS = 2
PURGE_ATTEMPTS = 10
LEASE = timedelta(minutes=5)
ABANDON_AFTER = timedelta(minutes=15)
CASE_DOCUMENT_LIMIT = 200
_BACKOFF = (timedelta(minutes=1), timedelta(minutes=5), timedelta(minutes=15))


def atomic(command):
    @wraps(command)
    def invoke(self, *args, **kwargs):
        db = self._r._write()
        db.execute("SAVEPOINT document_command")
        try:
            result = command(self, *args, **kwargs)
            db.execute("RELEASE document_command")
            return result
        except BaseException:
            db.execute("ROLLBACK TO document_command")
            db.execute("RELEASE document_command")
            raise

    return invoke


def request_digest(action: str, body: Any) -> str:
    if hasattr(body, "model_dump"):
        body = body.model_dump(mode="json")
    return canonical_json_hash({"action": action, "body": body})


class OperationReceipts:
    """Shared actor/digest-bound receipts for document, KYB and ownership writes."""

    def __init__(self, repository: ApplicationRepositories) -> None:
        self._r = repository

    def find(self, tenant: str, key: str, actor: str, digest: str) -> DocumentOperation | None:
        row = self._r._db.execute(
            "SELECT * FROM document_operation WHERE tenant_id=? AND key_hash=?",
            (tenant, canonical_json_hash(key)),
        ).fetchone()
        if row is None:
            return None
        if row["actor_id"] != actor or row["request_sha256"] != digest:
            raise Conflict(
                "Operation key belongs to a different request.", code="DOCUMENT_OPERATION_MISMATCH"
            )
        return DocumentOperation(
            action=row["action"],
            resource_type=row["resource_type"],
            resource_id=row["resource_id"],
            revision=row["revision"],
        )

    def remember(self, tenant, key, actor, digest, action, resource_type, resource_id, revision):
        self._r._write().execute(
            "INSERT INTO document_operation VALUES(?,?,?,?,?,?,?,?)",
            (
                tenant,
                canonical_json_hash(key),
                actor,
                digest,
                action,
                resource_type,
                resource_id,
                revision,
            ),
        )

    def lookup(self, key: str, digest: str, context) -> DocumentOperation:
        tenant = self._r._tenant_context(context)
        found = self.find(tenant, key, context.principal_id, digest)
        if found is None:
            raise NotFound("Operation not yet committed.", code="DOCUMENT_OPERATION_NOT_FOUND")
        return found


def verify_chain(db, table: str, id_column: str, tenant: str, identity: str, value) -> None:
    """Bind a validated revision to its predecessor's retained hash."""
    # Table and column identifiers are fixed by callers in this package.
    prior = db.execute(
        f"SELECT sha256 FROM {table} WHERE tenant_id=? AND {id_column}=? AND revision=?",  # noqa: S608
        (tenant, identity, value.revision - 1),
    ).fetchone()
    if value.previous_sha256 != (prior["sha256"] if prior else None) or (
        value.revision > 1 and prior is None
    ):
        raise ValueError("REVISION_CHAIN_BINDING")


class DocumentRepository:
    def __init__(self, repository: ApplicationRepositories) -> None:
        self._r = repository
        self._receipts = OperationReceipts(repository)

    # Scope and authority -----------------------------------------------------
    def _scope(self, context, action="case:read") -> str:
        tenant = self._r._tenant_context(context)
        self._r._require(action, "tenant_document", tenant, tenant)
        if isinstance(context, MutationContext) and context != self._r._guard.context:
            raise Forbidden("Mutation context changed.", code="CONTEXT_MISMATCH")
        return tenant

    def _internal(self, context) -> None:
        self._r._context_matches(context)
        if (
            context.tenant_id is not None
            or self._r._context_principal().principal_type != "internal_service"
        ):
            raise Forbidden("Internal document processor required.")
        self._r._require("internal:document_processing", "document_processing", "queue", None)

    def _audit(self, tenant, case_id, event, context, metadata, action="case:write"):
        self._r.append_audit(
            AuditEventInput(
                event_type=event,
                action=action,
                resource=ResourceRef(resource_type="case", resource_id=case_id, tenant_id=tenant),
                decision="allowed",
                reason_code="tenant_document",
                metadata=metadata,
            ),
            context,
        )

    def operation(self, key: str, digest: str, context) -> DocumentOperation:
        self._scope(context)
        return self._receipts.lookup(key, digest, context)

    # Retained revisions ------------------------------------------------------
    def revision(self, tenant: str, document_id: str, revision: int | None = None):
        row = self._r._db.execute(
            "SELECT * FROM document_revision WHERE tenant_id=? AND document_id=? "
            "AND (? IS NULL OR revision=?) ORDER BY revision DESC LIMIT 1",
            (tenant, document_id, revision, revision),
        ).fetchone()
        if row is None:
            raise NotFound("Document not found.", code="DOCUMENT_NOT_FOUND")
        try:
            value = DocumentRevision.model_validate_json(row["payload_json"])
            if (
                value.tenant_id,
                value.document_id,
                value.revision,
                value.case_id,
                value.request_id,
                value.quarantine,
                value.extraction.status,
                value.updated_by,
                value.sha256,
            ) != (
                row["tenant_id"],
                row["document_id"],
                row["revision"],
                row["case_id"],
                row["request_id"],
                row["quarantine"],
                row["extraction"],
                row["actor_id"],
                row["sha256"],
            ):
                raise ValueError("DOCUMENT_ROW_BINDING")
            verify_chain(
                self._r._db, "document_revision", "document_id", tenant, document_id, value
            )
        except (ValueError, ValidationError):
            raise IntegrityFailure(
                "Document integrity failed.", code="DOCUMENT_INTEGRITY_INVALID"
            ) from None
        return value

    def _content(self, tenant, document_id, kind, key) -> str | None:
        row = self._r._db.execute(
            "SELECT text,text_sha256 FROM document_content WHERE tenant_id=? AND document_id=? "
            "AND kind=? AND item_key=?",
            (tenant, document_id, kind, key),
        ).fetchone()
        if row is None:
            return None
        if canonical_json_hash(row["text"]) != row["text_sha256"]:
            raise IntegrityFailure("Private text failed verification.", code="CONTENT_INTEGRITY")
        return row["text"]

    def _put_content(self, tenant, document_id, kind, key, text) -> str:
        digest = canonical_json_hash(text)
        self._r._write().execute(
            "INSERT INTO document_content VALUES(?,?,?,?,?,?)",
            (tenant, document_id, kind, key, text, digest),
        )
        return digest

    def view(self, tenant: str, value: DocumentRevision) -> DocumentView:
        deleted = value.quarantine in {"deletion_pending", "deleted"}
        name = None if deleted else self._content(tenant, value.document_id, "name", "name")
        return DocumentView(document=value, display_name=name, content_available=not deleted)

    def _append(self, prior: DocumentRevision, actor: str, **changes) -> DocumentRevision:
        raw = prior.model_dump(mode="json", exclude={"sha256"})
        raw.update(
            {
                key: (v.model_dump(mode="json") if hasattr(v, "model_dump") else v)
                for key, v in changes.items()
            }
        )
        raw.update(
            revision=prior.revision + 1,
            updated_by=actor,
            updated_at=utc_text(self._r._guard.now()),
            previous_sha256=prior.sha256,
        )
        return self._insert(raw)

    def _insert(self, raw: dict) -> DocumentRevision:
        value = DocumentRevision.model_validate({**raw, "sha256": canonical_json_hash(raw)})
        payload = canonical_json_dumps(value)
        if len(payload.encode()) > 32768:
            raise ContractViolation("Document record too large.", code="DOCUMENT_TOO_LARGE")
        self._r._write().execute(
            "INSERT INTO document_revision VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                value.tenant_id,
                value.document_id,
                value.revision,
                value.case_id,
                value.request_id,
                value.quarantine,
                value.extraction.status,
                value.updated_by,
                value.sha256,
                payload,
            ),
        )
        if value.revision == 1:
            self._r._db.execute(
                "INSERT INTO document_state(tenant_id,document_id,case_id,request_id,revision,"
                "quarantine) VALUES(?,?,?,?,?,?)",
                (
                    value.tenant_id,
                    value.document_id,
                    value.case_id,
                    value.request_id,
                    value.revision,
                    value.quarantine,
                ),
            )
        else:
            self._r._db.execute(
                "UPDATE document_state SET revision=?,quarantine=? WHERE tenant_id=? "
                "AND document_id=?",
                (value.revision, value.quarantine, value.tenant_id, value.document_id),
            )
        return value

    def _schedule(self, tenant, document_id, step, *, delay=None, reset=True):
        at = None if delay is None else utc_text(self._r._guard.now() + delay)
        self._r._write().execute(
            "UPDATE document_state SET work_step=?,next_attempt_at=?,lease_token=NULL,"
            "lease_until=NULL,attempts=CASE WHEN ? THEN 0 ELSE attempts END "
            "WHERE tenant_id=? AND document_id=?",
            (step, at, int(reset), tenant, document_id),
        )

    # Tenant reads --------------------------------------------------------------
    def _visible(self, context, document_id, revision=None, action="case:read"):
        tenant = self._scope(context, action)
        value = self.revision(tenant, document_id, revision)
        self._r._visible_case_row(tenant, value.case_id)
        return tenant, value

    def get(self, document_id, context, revision=None) -> DocumentView:
        tenant, value = self._visible(context, document_id, revision)
        if revision is not None:
            # Historical revisions keep their hashes; private text follows the latest state.
            latest = self.revision(tenant, document_id)
            if latest.quarantine in {"deletion_pending", "deleted"}:
                return DocumentView(document=value, display_name=None, content_available=False)
        return self.view(tenant, value)

    def list(self, case_id, context, *, after="", limit=20) -> DocumentPage:
        tenant = self._scope(context)
        self._r._visible_case_row(tenant, case_id)
        if not 1 <= limit <= 50:
            raise ContractViolation("Document page limit invalid.", code="DOCUMENT_PAGE_INVALID")
        rows = self._r._db.execute(
            "SELECT document_id,revision FROM document_state WHERE tenant_id=? AND case_id=? "
            "AND document_id>? ORDER BY document_id LIMIT ?",
            (tenant, case_id, after, limit + 1),
        ).fetchall()
        items = []
        for row in rows[:limit]:
            value = self.revision(tenant, row["document_id"])
            if value.revision != row["revision"]:
                raise IntegrityFailure("Document projection drifted.", code="DOCUMENT_STATE_DRIFT")
            items.append(self.view(tenant, value))
        return DocumentPage(
            items=items, next_cursor=rows[limit - 1]["document_id"] if len(rows) > limit else None
        )

    def history(self, document_id, context, *, before=None, limit=20) -> DocumentHistory:
        tenant, _ = self._visible(context, document_id)
        if not 1 <= limit <= 50 or (before is not None and before < 1):
            raise ContractViolation("Document page limit invalid.", code="DOCUMENT_PAGE_INVALID")
        rows = self._r._db.execute(
            "SELECT revision FROM document_revision WHERE tenant_id=? AND document_id=? "
            "AND (? IS NULL OR revision<?) ORDER BY revision DESC LIMIT ?",
            (tenant, document_id, before, before, limit + 1),
        ).fetchall()
        return DocumentHistory(
            items=[self.revision(tenant, document_id, row["revision"]) for row in rows[:limit]],
            next_cursor=str(rows[limit - 1]["revision"]) if len(rows) > limit else None,
        )

    def released(self, document_id, context) -> DocumentRevision:
        """Latest clean revision for authorized viewing; quarantined bytes never leave."""
        _, value = self._visible(context, document_id)
        if not value.releasable:
            raise Conflict(
                "Only a scanner-clean document can be opened.", code="DOCUMENT_NOT_RELEASED"
            )
        return value

    def page(self, document_id, page_number, context) -> PageText:
        tenant, value = self._visible(context, document_id)
        if not value.releasable or value.extraction.status not in {"completed", "no_text_layer"}:
            raise Conflict("No extracted text layer is available.", code="PAGE_TEXT_UNAVAILABLE")
        if not 1 <= page_number <= value.extraction.page_count:
            raise NotFound("Page not found.", code="PAGE_NOT_FOUND")
        text = self._content(tenant, document_id, "page", f"{page_number:04d}")
        row = self._r._db.execute(
            "SELECT text_sha256 FROM document_content WHERE tenant_id=? AND document_id=? AND "
            "kind='page' AND item_key=?",
            (tenant, document_id, f"{page_number:04d}"),
        ).fetchone()
        if row is None:
            raise IntegrityFailure("Page text is missing.", code="PAGE_TEXT_MISSING")
        return PageText(
            document_id=document_id,
            object_sha256=value.object.sha256,
            page_number=page_number,
            page_count=value.extraction.page_count,
            text=text,
            text_sha256=row["text_sha256"],
            truncated=page_number in value.extraction.truncated_pages,
            available=text is not None,
        )

    # Intake --------------------------------------------------------------------
    def upload_replay(self, digest: str, context, *, actor: str | None = None):
        tenant = self._r._tenant_context(context)
        found = self._receipts.find(
            tenant, context.idempotency_key, actor or context.principal_id, digest
        )
        if found is None:
            return None
        return self.view(tenant, self.revision(tenant, found.resource_id, found.revision))

    @atomic
    def reserve(self, binding: dict, sha256: str, size: int, media_type: str, locate, context):
        """Record the object key before P20 stores bytes, so restarts can reconcile it."""
        tenant = binding["tenant_id"]
        self._bound(binding, context)
        self._r._visible_case_row(tenant, binding["case_id"])
        count = self._r._db.execute(
            "SELECT count(*) FROM document_state WHERE tenant_id=? AND case_id=?",
            (tenant, binding["case_id"]),
        ).fetchone()[0]
        if count >= CASE_DOCUMENT_LIMIT:
            raise ResourceLimitExceeded(
                "The case document limit was reached.", code="CASE_DOCUMENT_LIMIT"
            )
        document_id = self._r._guard.new_id("document")
        stored = locate(tenant, document_id, sha256, size)
        if not isinstance(stored, StoredObject) or (stored.sha256, stored.size_bytes) != (
            sha256,
            size,
        ):
            raise IntegrityFailure("Object reservation is invalid.", code="DOCUMENT_RESERVATION")
        upload_id = self._r._guard.new_id("upload")
        self._r._write().execute(
            "INSERT INTO document_upload(upload_id,tenant_id,document_id,object_json,media_type,"
            "created_at) VALUES(?,?,?,?,?,?)",
            (
                upload_id,
                tenant,
                document_id,
                canonical_json_dumps(stored),
                media_type,
                utc_text(self._r._guard.now()),
            ),
        )
        return upload_id, document_id, stored

    def _reservation(self, upload_id):
        row = self._r._db.execute(
            "SELECT * FROM document_upload WHERE upload_id=?", (upload_id,)
        ).fetchone()
        if row is None:
            raise NotFound("Upload reservation not found.", code="UPLOAD_RESERVATION_NOT_FOUND")
        return row

    @atomic
    def discard_reservation(self, upload_id) -> None:
        self._r._write().execute("DELETE FROM document_upload WHERE upload_id=?", (upload_id,))

    @atomic
    def commit_upload(
        self, upload_id, binding, display_name, digest, context, *, scanner_configured
    ):
        """Create revision 1 (and an explicit scanner-unavailable revision if needed).

        Returns ``(view, duplicate)``. A duplicate means the same idempotent request
        committed first; the caller must purge this reservation's extra object.
        """
        tenant, actor = binding["tenant_id"], binding["actor"]
        self._bound(binding, context)
        row = self._reservation(upload_id)
        if row["tenant_id"] != tenant:
            raise Forbidden("Upload reservation scope differs.", code="UPLOAD_SCOPE")
        found = self._receipts.find(tenant, context.idempotency_key, actor, digest)
        if found is not None:
            # Keep the reservation: the caller purges this extra object, then discards it.
            return self.view(tenant, self.revision(tenant, found.resource_id, found.revision)), True
        self._r._visible_case_row(tenant, binding["case_id"])
        work = self._r._db.execute(
            "SELECT max(revision) FROM work_revision WHERE tenant_id=? AND case_id=?",
            (tenant, binding["case_id"]),
        ).fetchone()[0]
        if work is None:
            raise NotFound("Case workflow not found.", code="WORK_NOT_FOUND")
        stored = StoredObject.model_validate_json(row["object_json"])
        now = utc_text(self._r._guard.now())
        raw = dict(
            schema_version="tenant-document/1",
            tenant_id=tenant,
            document_id=row["document_id"],
            revision=1,
            case_id=binding["case_id"],
            case_revision=work,
            origin=binding["origin"],
            provenance=binding["provenance"],
            request_id=binding.get("request_id"),
            requirement_key=binding.get("requirement_key"),
            display_name_sha256=canonical_json_hash(display_name),
            media_type=row["media_type"],
            object=stored.model_dump(mode="json"),
            uploaded_by=actor,
            uploaded_at=now,
            quarantine="received",
            scan=None,
            extraction=ExtractionSummary().model_dump(mode="json"),
            deletion=None,
            updated_by=actor,
            updated_at=now,
            previous_sha256=None,
        )
        value = self._insert(raw)
        self._put_content(tenant, value.document_id, "name", "name", display_name)
        if scanner_configured:
            self._schedule(tenant, value.document_id, "scan")
        else:
            value = self._append(
                value,
                actor,
                quarantine="scan_unavailable",
                scan=ScanResult(
                    outcome="unavailable",
                    reason_code="SCANNER_NOT_CONFIGURED",
                    attempt=0,
                    scanned_at=self._r._guard.now(),
                ),
            )
        self._r._db.execute("DELETE FROM document_upload WHERE upload_id=?", (upload_id,))
        self._receipts.remember(
            tenant,
            context.idempotency_key,
            actor,
            digest,
            "document.upload",
            "document",
            value.document_id,
            value.revision,
        )
        self._audit(
            tenant,
            value.case_id,
            "document.received",
            context,
            {
                "document_id": value.document_id,
                "object_sha256": stored.sha256,
                "size_bytes": stored.size_bytes,
                "media_type": value.media_type,
                "origin": value.origin,
                "provenance": value.provenance,
                "request_id": value.request_id,
                "quarantine": value.quarantine,
            },
        )
        return self.view(tenant, value), False

    def _bound(self, binding, context) -> None:
        self._r._context_matches(context)
        if (binding["tenant_id"], binding["actor"]) != (context.tenant_id, context.principal_id):
            raise Forbidden("Upload authority differs from the session.", code="UPLOAD_SCOPE")

    def tenant_binding(self, case_id, provenance, context) -> dict:
        tenant = self._scope(context, "case:write")
        self._r._visible_case_row(tenant, case_id)
        return {
            "tenant_id": tenant,
            "case_id": case_id,
            "actor": context.principal_id,
            "origin": "customer_upload",
            "provenance": provenance,
        }

    @atomic
    def rescan(self, document_id, body: RescanDocument, context) -> DocumentView:
        tenant = self._scope(context, "case:write")
        digest = request_digest("document.rescan:" + document_id, body)
        found = self._receipts.find(tenant, context.idempotency_key, context.principal_id, digest)
        if found is not None:
            return self.view(tenant, self.revision(tenant, document_id, found.revision))
        _, prior = self._visible(context, document_id, action="case:write")
        if prior.revision != body.expected_revision:
            raise Conflict("Document changed; reopen it.", code="DOCUMENT_VERSION_CONFLICT")
        if prior.quarantine != "scan_unavailable":
            raise Conflict(
                "Only an unscanned document can be queued again.", code="DOCUMENT_RESCAN_INVALID"
            )
        value = self._append(prior, context.principal_id, quarantine="received", scan=None)
        self._schedule(tenant, document_id, "scan")
        self._receipts.remember(
            tenant,
            context.idempotency_key,
            context.principal_id,
            digest,
            "document.rescan",
            "document",
            document_id,
            value.revision,
        )
        self._audit(
            tenant,
            value.case_id,
            "document.rescan_requested",
            context,
            {"document_id": document_id, "revision": value.revision},
        )
        return self.view(tenant, value)

    @atomic
    def record_access(self, document_id, context) -> DocumentRevision:
        """Audit an authorized view of scanner-clean bytes; nothing else changes."""
        tenant, value = self._visible(context, document_id)
        if not value.releasable:
            raise Conflict(
                "Only a scanner-clean document can be opened.", code="DOCUMENT_NOT_RELEASED"
            )
        self._audit(
            tenant,
            value.case_id,
            "document.content_accessed",
            context,
            {"document_id": document_id, "object_sha256": value.object.sha256},
            action="case:read",
        )
        return value

    # Deletion -----------------------------------------------------------------
    def _active_hold(self, tenant, case_id) -> bool:
        return (
            self._r._db.execute(
                "SELECT 1 FROM lifecycle_hold WHERE tenant_id=? AND case_id=? "
                "AND released_at IS NULL LIMIT 1",
                (tenant, case_id),
            ).fetchone()
            is not None
        )

    def _withdraw(
        self, tenant, prior: DocumentRevision, actor, reason, requested_by=None, *, retention=None
    ):
        """Remove private text now and append a pending receipt; bytes purge next."""
        if prior.quarantine in {"deletion_pending", "deleted"}:
            return prior
        removed = (
            self._r._write()
            .execute(
                "DELETE FROM document_content WHERE tenant_id=? AND document_id=?",
                (tenant, prior.document_id),
            )
            .rowcount
        )
        now = self._r._guard.now()
        value = self._append(
            prior,
            actor,
            quarantine="deletion_pending",
            extraction=ExtractionSummary(status="withdrawn", reason_code="DOCUMENT_DELETED"),
            deletion=DeletionReceipt(
                requested_by=requested_by or actor,
                requested_at=now,
                reason=reason,
                object_sha256=prior.object.sha256,
                object_size_bytes=prior.object.size_bytes,
                content_rows_removed=removed,
                retention=retention,
            ),
        )
        self._schedule(tenant, prior.document_id, "purge")
        return value

    @atomic
    def request_deletion(self, document_id, body: DeleteDocument, context) -> DocumentView:
        tenant = self._scope(context, "case:lifecycle")
        digest = request_digest("document.delete:" + document_id, body)
        found = self._receipts.find(tenant, context.idempotency_key, context.principal_id, digest)
        if found is not None:
            return self.view(tenant, self.revision(tenant, document_id))
        if body.confirm_document_id != document_id:
            raise ContractViolation(
                "Confirm the exact document identifier.", code="DOCUMENT_DELETE_CONFIRMATION"
            )
        _, prior = self._visible(context, document_id, action="case:lifecycle")
        if prior.revision != body.expected_revision:
            raise Conflict("Document changed; reopen it.", code="DOCUMENT_VERSION_CONFLICT")
        if prior.quarantine in {"deletion_pending", "deleted"}:
            raise Conflict("Document content was already removed.", code="DOCUMENT_DELETED")
        if self._active_hold(tenant, prior.case_id):
            raise Conflict(
                "An active hold preserves this case's documents.", code="DOCUMENT_HOLD_ACTIVE"
            )
        if prior.request_id and self._submitted(tenant, prior):
            # Submitted evidence is removed only with the case lifecycle, never silently.
            raise Conflict(
                "A submitted counterparty document can only be removed through case retention.",
                code="DOCUMENT_SUBMITTED",
            )
        value = self._withdraw(tenant, prior, context.principal_id, body.reason)
        self._receipts.remember(
            tenant,
            context.idempotency_key,
            context.principal_id,
            digest,
            "document.delete",
            "document",
            document_id,
            value.revision,
        )
        self._audit(
            tenant,
            value.case_id,
            "document.deletion_requested",
            context,
            {
                "document_id": document_id,
                "object_sha256": value.object.sha256,
                "reason": body.reason,
                "content_rows_removed": value.deletion.content_rows_removed,
            },
            action="case:lifecycle",
        )
        return self.view(tenant, value)

    def _submitted(self, tenant, value: DocumentRevision) -> bool:
        rows = self._r._db.execute(
            "SELECT payload_json FROM kyb_submission WHERE tenant_id=? AND request_id=?",
            (tenant, value.request_id),
        ).fetchall()
        return any(
            item.get("document_id") == value.document_id
            for row in rows
            for item in json.loads(row[0]).get("documents", [])
        )

    @atomic
    def withdraw_for_request(self, tenant, document_id, actor, reason, context) -> DocumentRevision:
        """Counterparty removal or unsubmitted-request cleanup; never a submitted file."""
        prior = self.revision(tenant, document_id)
        if prior.request_id is None or self._submitted(tenant, prior):
            raise Conflict(
                "Only unsubmitted request uploads can be withdrawn.", code="DOCUMENT_SUBMITTED"
            )
        value = self._withdraw(tenant, prior, actor, reason)
        if value is not prior:
            self._audit(
                tenant,
                value.case_id,
                "document.withdrawn",
                context,
                {"document_id": document_id, "request_id": value.request_id, "reason": reason},
            )
        return value

    # Leased processing ----------------------------------------------------------
    def due(self, context, *, limit=10, cursor="") -> DocumentWorkTicketPage:
        self._internal(context)
        now = self._r._guard.now()
        limit = min(10, max(1, limit))
        items: list[DocumentWorkTicket] = []
        stale = utc_text(now - ABANDON_AFTER)
        for row in self._r._db.execute(
            "SELECT * FROM document_upload WHERE created_at<=? ORDER BY created_at,upload_id "
            "LIMIT ?",
            (stale, limit),
        ).fetchall():
            if row["lease_until"] and utc_deadline_key(row["lease_until"]) > utc_deadline_key(now):
                continue
            items.append(
                DocumentWorkTicket(
                    subject_id=row["upload_id"], step="abandon", attempt=row["attempts"] + 1
                )
            )
        rows = self._r._db.execute(
            "SELECT * FROM document_state WHERE work_step IS NOT NULL AND document_id>? "
            "ORDER BY document_id LIMIT ?",
            (cursor, limit),
        ).fetchall()
        for row in rows:
            if len(items) >= limit:
                break
            if row["next_attempt_at"] and utc_deadline_key(
                row["next_attempt_at"]
            ) > utc_deadline_key(now):
                continue
            if row["lease_until"] and utc_deadline_key(row["lease_until"]) > utc_deadline_key(now):
                continue
            if self._exhausted(row, context):
                continue
            items.append(
                DocumentWorkTicket(
                    subject_id=row["document_id"],
                    step=row["work_step"],
                    attempt=row["attempts"] + 1,
                )
            )
        return DocumentWorkTicketPage(
            items=items[:limit],
            next_cursor=rows[-1]["document_id"] if len(rows) == limit else "",
        )

    def _exhausted(self, row, context) -> bool:
        bound = {"scan": SCAN_ATTEMPTS, "extract": EXTRACT_ATTEMPTS, "purge": PURGE_ATTEMPTS}
        if row["attempts"] < bound[row["work_step"]]:
            return False
        tenant, document_id = row["tenant_id"], row["document_id"]
        prior = self.revision(tenant, document_id)
        actor = context.principal_id
        if row["work_step"] == "scan":
            self._append(
                prior,
                actor,
                quarantine="scan_unavailable",
                scan=ScanResult(
                    outcome="unavailable",
                    reason_code="SCANNER_RETRY_EXHAUSTED",
                    attempt=row["attempts"],
                    scanned_at=self._r._guard.now(),
                ),
            )
            self._schedule(tenant, document_id, None)
        elif row["work_step"] == "extract":
            self._append(
                prior,
                actor,
                extraction=ExtractionSummary(
                    status="failed", reason_code="EXTRACTION_RETRY_EXHAUSTED"
                ),
            )
            self._schedule(tenant, document_id, None)
        else:
            # Purge keeps retrying with backoff; the pending receipt stays visible.
            self._schedule(tenant, document_id, "purge", delay=_BACKOFF[-1], reset=True)
        self._audit(
            tenant,
            prior.case_id,
            "document.work_exhausted",
            context,
            {"document_id": document_id, "step": row["work_step"], "attempts": row["attempts"]},
        )
        return True

    def _lease(self, document_key, attempt, now):
        token = self._r._guard.new_id("lease")
        if isinstance(document_key, str):
            self._r._write().execute(
                "UPDATE document_upload SET attempts=?,lease_token=?,lease_until=? "
                "WHERE upload_id=?",
                (attempt, token, utc_text(now + LEASE), document_key),
            )
        else:
            self._r._write().execute(
                "UPDATE document_state SET attempts=?,lease_token=?,lease_until=? "
                "WHERE tenant_id=? AND document_id=?",
                (attempt, token, utc_text(now + LEASE), *document_key),
            )
        return token

    def _free(self, row, now) -> bool:
        return not row["lease_until"] or utc_deadline_key(row["lease_until"]) <= utc_deadline_key(
            now
        )

    @atomic
    def claim(self, ticket: DocumentWorkTicket, context):
        self._internal(context)
        return self._claim(ticket, context)

    def _claim(self, ticket, context):
        now = self._r._guard.now()
        if ticket.step == "abandon":
            row = self._r._db.execute(
                "SELECT * FROM document_upload WHERE upload_id=?", (ticket.subject_id,)
            ).fetchone()
            if row is None or not self._free(row, now) or ticket.attempt != row["attempts"] + 1:
                return DocumentWorkReceipt(
                    subject_id=ticket.subject_id, step=ticket.step, state="not_due"
                )
            stored = StoredObject.model_validate_json(row["object_json"])
            token = self._lease(ticket.subject_id, ticket.attempt, now)
            return DocumentClaim(
                subject_id=ticket.subject_id,
                tenant_id=row["tenant_id"],
                step="abandon",
                attempt=ticket.attempt,
                lease_token=token,
                lease_until=now + LEASE,
                media_type=row["media_type"],
                object=stored,
            )
        row = self._r._db.execute(
            "SELECT * FROM document_state WHERE document_id=?", (ticket.subject_id,)
        ).fetchone()
        if (
            row is None
            or row["work_step"] != ticket.step
            or not self._free(row, now)
            or ticket.attempt != row["attempts"] + 1
            or (
                row["next_attempt_at"]
                and utc_deadline_key(row["next_attempt_at"]) > utc_deadline_key(now)
            )
        ):
            return DocumentWorkReceipt(
                subject_id=ticket.subject_id, step=ticket.step, state="not_due"
            )
        tenant = row["tenant_id"]
        prior = self.revision(tenant, ticket.subject_id)
        actor = context.principal_id
        if ticket.step == "scan":
            if prior.quarantine not in {"received", "scan_unavailable", "scanning"}:
                self._schedule(tenant, prior.document_id, None)
                return DocumentWorkReceipt(
                    subject_id=ticket.subject_id, step=ticket.step, state=prior.quarantine
                )
            if prior.quarantine != "scanning":
                prior = self._append(prior, actor, quarantine="scanning", scan=None)
        elif ticket.step == "extract":
            if not prior.releasable or prior.extraction.status not in {"queued", "running"}:
                self._schedule(tenant, prior.document_id, None)
                return DocumentWorkReceipt(
                    subject_id=ticket.subject_id, step=ticket.step, state=prior.extraction.status
                )
            if prior.extraction.status != "running":
                prior = self._append(prior, actor, extraction=ExtractionSummary(status="running"))
        elif prior.quarantine != "deletion_pending":
            self._schedule(tenant, prior.document_id, None)
            return DocumentWorkReceipt(
                subject_id=ticket.subject_id, step=ticket.step, state=prior.quarantine
            )
        token = self._lease((tenant, prior.document_id), ticket.attempt, now)
        return DocumentClaim(
            subject_id=prior.document_id,
            tenant_id=tenant,
            step=ticket.step,
            attempt=ticket.attempt,
            lease_token=token,
            lease_until=now + LEASE,
            media_type=prior.media_type,
            object=prior.object,
        )

    def _held(self, claim: DocumentClaim):
        if claim.step == "abandon":
            row = self._r._db.execute(
                "SELECT * FROM document_upload WHERE upload_id=?", (claim.subject_id,)
            ).fetchone()
        else:
            row = self._r._db.execute(
                "SELECT * FROM document_state WHERE tenant_id=? AND document_id=?",
                (claim.tenant_id, claim.subject_id),
            ).fetchone()
        if row is None or row["lease_token"] != claim.lease_token:
            raise Conflict("Processing lease is no longer current.", code="DOCUMENT_LEASE_EXPIRED")
        return row

    @atomic
    def complete(self, claim: DocumentClaim, outcome, context) -> DocumentWorkReceipt:
        self._internal(context)
        return self._complete(claim, outcome, context)

    def _complete(self, claim, outcome, context) -> DocumentWorkReceipt:
        row = self._held(claim)
        actor = context.principal_id
        if claim.step == "abandon":
            if not isinstance(outcome, PurgeOutcome):
                raise ContractViolation("Outcome type differs.", code="DOCUMENT_OUTCOME_INVALID")
            if outcome.reason_code:
                self._r._write().execute(
                    "UPDATE document_upload SET lease_token=NULL,lease_until=NULL "
                    "WHERE upload_id=?",
                    (claim.subject_id,),
                )
                return DocumentWorkReceipt(
                    subject_id=claim.subject_id, step="abandon", state="retry"
                )
            self._r._write().execute(
                "DELETE FROM document_upload WHERE upload_id=?", (claim.subject_id,)
            )
            return DocumentWorkReceipt(
                subject_id=claim.subject_id, step="abandon", state="reconciled"
            )
        tenant, document_id = claim.tenant_id, claim.subject_id
        prior = self.revision(tenant, document_id)
        now = self._r._guard.now()
        if claim.step == "purge":
            if not isinstance(outcome, PurgeOutcome):
                raise ContractViolation("Outcome type differs.", code="DOCUMENT_OUTCOME_INVALID")
            if outcome.reason_code:
                self._schedule(
                    tenant,
                    document_id,
                    "purge",
                    delay=_BACKOFF[min(row["attempts"], 3) - 1],
                    reset=False,
                )
                return DocumentWorkReceipt(subject_id=document_id, step="purge", state="retry")
            receipt = prior.deletion.model_copy(
                update={"object_deleted": True, "object_deleted_at": now}
            )
            value = self._append(prior, actor, quarantine="deleted", deletion=receipt)
            self._schedule(tenant, document_id, None)
            self._audit(
                tenant,
                value.case_id,
                "document.deleted",
                context,
                {
                    "document_id": document_id,
                    "object_sha256": value.object.sha256,
                    "object_was_present": outcome.deleted,
                    "requested_by": receipt.requested_by,
                },
                action="case:lifecycle",
            )
            return DocumentWorkReceipt(subject_id=document_id, step="purge", state="deleted")
        if prior.quarantine in {"deletion_pending", "deleted"}:
            # Deletion superseded this step; nothing derived from the bytes is kept.
            return DocumentWorkReceipt(subject_id=document_id, step=claim.step, state="superseded")
        if claim.step == "scan":
            if not isinstance(outcome, ScanOutcome):
                raise ContractViolation("Outcome type differs.", code="DOCUMENT_OUTCOME_INVALID")
            result = ScanResult(
                outcome=outcome.outcome,
                engine=outcome.engine,
                signature=outcome.signature,
                reason_code=outcome.reason_code,
                attempt=claim.attempt,
                scanned_at=now,
            )
            if outcome.outcome == "clean":
                pdf = claim.media_type == "application/pdf"
                extraction = (
                    ExtractionSummary(status="queued")
                    if pdf
                    else ExtractionSummary(
                        status="not_applicable", reason_code="IMAGE_NO_TEXT_LAYER"
                    )
                )
                value = self._append(
                    prior, actor, quarantine="clean", scan=result, extraction=extraction
                )
                self._schedule(tenant, document_id, "extract" if pdf else None)
            elif outcome.outcome == "infected":
                value = self._append(prior, actor, quarantine="infected", scan=result)
                self._schedule(tenant, document_id, None)
            else:
                value = self._append(prior, actor, quarantine="scan_unavailable", scan=result)
                if outcome.retryable and claim.attempt < SCAN_ATTEMPTS:
                    self._schedule(
                        tenant, document_id, "scan", delay=_BACKOFF[claim.attempt - 1], reset=False
                    )
                else:
                    self._schedule(tenant, document_id, None)
            self._audit(
                tenant,
                value.case_id,
                "document.scanned",
                context,
                {
                    "document_id": document_id,
                    "outcome": outcome.outcome,
                    "engine": outcome.engine,
                    "signature": outcome.signature,
                    "reason_code": outcome.reason_code,
                    "attempt": claim.attempt,
                },
            )
            return DocumentWorkReceipt(subject_id=document_id, step="scan", state=value.quarantine)
        if not isinstance(outcome, ExtractionOutcome):
            raise ContractViolation("Outcome type differs.", code="DOCUMENT_OUTCOME_INVALID")
        if outcome.status == "failed":
            summary = ExtractionSummary(status="failed", reason_code=outcome.reason_code)
        else:
            self._r._write().execute(
                "DELETE FROM document_content WHERE tenant_id=? AND document_id=? AND kind='page'",
                (tenant, document_id),
            )
            for page in outcome.pages:
                self._put_content(tenant, document_id, "page", f"{page.page_number:04d}", page.text)
            summary = ExtractionSummary(
                status=outcome.status,
                page_count=outcome.page_count,
                pages_with_text=sum(bool(page.text) for page in outcome.pages),
                truncated_pages=[page.page_number for page in outcome.pages if page.truncated],
                pages_sha256=pages_digest(
                    [(page.page_number, page.text, page.truncated) for page in outcome.pages]
                ),
                completed_at=now,
            )
        value = self._append(prior, actor, extraction=summary)
        self._schedule(tenant, document_id, None)
        self._audit(
            tenant,
            value.case_id,
            "document.text_extracted",
            context,
            {
                "document_id": document_id,
                "status": summary.status,
                "page_count": summary.page_count,
                "reason_code": summary.reason_code,
            },
        )
        return DocumentWorkReceipt(subject_id=document_id, step="extract", state=summary.status)

    def _purge_scope(self, document_id, context) -> str:
        """Tenant deleters, or the counterparty capability that withdrew its own upload."""
        self._r._context_matches(context)
        if (context.principal_id or "").startswith("kyb-request:"):
            value = self.revision(context.tenant_id, document_id)
            if context.principal_id != "kyb-request:" + (value.request_id or ""):
                raise Forbidden("Purge scope differs.", code="DOCUMENT_SCOPE")
            return context.tenant_id
        return self._scope(context, "case:lifecycle")

    @atomic
    def claim_purge(self, document_id, context):
        """Authorized deletion completes the purge inline when storage responds."""
        tenant = self._purge_scope(document_id, context)
        row = self._r._db.execute(
            "SELECT * FROM document_state WHERE tenant_id=? AND document_id=?",
            (tenant, document_id),
        ).fetchone()
        if row is None or row["work_step"] != "purge":
            return None
        claim = self._claim(
            DocumentWorkTicket(subject_id=document_id, step="purge", attempt=row["attempts"] + 1),
            context,
        )
        return claim if isinstance(claim, DocumentClaim) and claim.tenant_id == tenant else None

    @atomic
    def complete_purge(self, claim: DocumentClaim, outcome: PurgeOutcome, context):
        tenant = self._purge_scope(claim.subject_id, context)
        if claim.tenant_id != tenant or claim.step != "purge":
            raise Forbidden("Purge scope differs.", code="DOCUMENT_SCOPE")
        return self._complete(claim, outcome, context)

    # Extraction records ---------------------------------------------------------
    def extraction(self, tenant, extraction_id, revision=None) -> ExtractionRevision:
        row = self._r._db.execute(
            "SELECT * FROM document_extraction_revision WHERE tenant_id=? AND extraction_id=? "
            "AND (? IS NULL OR revision=?) ORDER BY revision DESC LIMIT 1",
            (tenant, extraction_id, revision, revision),
        ).fetchone()
        if row is None:
            raise NotFound("Extraction not found.", code="EXTRACTION_NOT_FOUND")
        try:
            value = ExtractionRevision.model_validate_json(row["payload_json"])
            if (
                value.tenant_id,
                value.extraction_id,
                value.revision,
                value.case_id,
                value.document_id,
                value.review,
                value.corroboration,
                value.updated_by,
                value.sha256,
            ) != tuple(
                row[key]
                for key in (
                    "tenant_id",
                    "extraction_id",
                    "revision",
                    "case_id",
                    "document_id",
                    "review",
                    "corroboration",
                    "actor_id",
                    "sha256",
                )
            ):
                raise ValueError("EXTRACTION_ROW_BINDING")
            verify_chain(
                self._r._db,
                "document_extraction_revision",
                "extraction_id",
                tenant,
                extraction_id,
                value,
            )
        except (ValueError, ValidationError):
            raise IntegrityFailure(
                "Extraction integrity failed.", code="EXTRACTION_INTEGRITY_INVALID"
            ) from None
        return value

    def extraction_view(self, tenant, value: ExtractionRevision) -> ExtractionView:
        # Legacy rows used the extraction ID. Corrections retain each private value
        # by its immutable content hash; deletion still removes all document text.
        def content(kind, sha256):
            text = self._content(tenant, value.document_id, kind, f"{value.extraction_id}@{sha256}")
            if text is None:
                text = self._content(tenant, value.document_id, kind, value.extraction_id)
            if text is not None and canonical_json_hash(text) != sha256:
                raise IntegrityFailure("Extraction text differs.", code="CONTENT_INTEGRITY")
            return text

        quote = content("quote", value.locator.quote_sha256)
        item = content("value", value.value_sha256)
        if (quote is None) != (item is None):
            raise IntegrityFailure("Extraction text is incomplete.", code="CONTENT_INTEGRITY")
        return ExtractionView(extraction=value, quote=quote, value=item)

    def get_extraction(self, extraction_id, context, revision=None) -> ExtractionView:
        tenant = self._scope(context)
        value = self.extraction(tenant, extraction_id, revision)
        self._r._visible_case_row(tenant, value.case_id)
        return self.extraction_view(tenant, value)

    def extraction_history(self, extraction_id, context, *, before=None, limit=20):
        tenant = self._scope(context)
        current = self.extraction(tenant, extraction_id)
        self._r._visible_case_row(tenant, current.case_id)
        if not 1 <= limit <= 50 or (before is not None and before < 1):
            raise ContractViolation("History page invalid.", code="EXTRACTION_QUERY_INVALID")
        rows = self._r._db.execute(
            "SELECT revision FROM document_extraction_revision WHERE tenant_id=? "
            "AND extraction_id=? AND (? IS NULL OR revision<?) ORDER BY revision DESC LIMIT ?",
            (tenant, extraction_id, before, before, limit + 1),
        ).fetchall()
        return ExtractionPage(
            items=[
                self.extraction_view(tenant, self.extraction(tenant, extraction_id, row[0]))
                for row in rows[:limit]
            ],
            next_cursor=str(rows[limit - 1][0]) if len(rows) > limit else None,
        )

    def extractions(self, context, *, case_id=None, document_id=None, after="", limit=20):
        tenant = self._scope(context)
        if (case_id is None) == (document_id is None) or not 1 <= limit <= 50:
            raise ContractViolation("Choose a case or a document.", code="EXTRACTION_QUERY_INVALID")
        if document_id is not None:
            case_id = self.revision(tenant, document_id).case_id
        self._r._visible_case_row(tenant, case_id)
        rows = self._r._db.execute(
            "SELECT extraction_id,max(revision) AS revision FROM document_extraction_revision "
            "WHERE tenant_id=? AND case_id=? AND (? IS NULL OR document_id=?) AND extraction_id>? "
            "GROUP BY extraction_id ORDER BY extraction_id LIMIT ?",
            (tenant, case_id, document_id, document_id, after, limit + 1),
        ).fetchall()
        return ExtractionPage(
            items=[
                self.extraction_view(tenant, self.extraction(tenant, row[0], row[1]))
                for row in rows[:limit]
            ],
            next_cursor=rows[limit - 1][0] if len(rows) > limit else None,
        )

    def _insert_extraction(self, raw: dict) -> ExtractionRevision:
        value = ExtractionRevision.model_validate({**raw, "sha256": canonical_json_hash(raw)})
        self._r._write().execute(
            "INSERT INTO document_extraction_revision VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                value.tenant_id,
                value.extraction_id,
                value.revision,
                value.case_id,
                value.document_id,
                value.review,
                value.corroboration,
                value.updated_by,
                value.sha256,
                canonical_json_dumps(value),
            ),
        )
        return value

    def _requested_field(self, tenant, document: DocumentRevision, field_id):
        if field_id is None:
            return
        if document.request_id is None:
            raise ContractViolation(
                "Only requested counterparty documents map to request fields.",
                code="EXTRACTION_FIELD_INVALID",
            )
        from cpdi_app_state.kyb import KybRepository

        request = KybRepository(self._r).request_revision(tenant, document.request_id)
        if field_id not in {field.field_id for field in request.requirements.fields}:
            raise ContractViolation(
                "The field was not part of this request.", code="EXTRACTION_FIELD_INVALID"
            )

    def _extraction_source(self, body, context, tenant):
        _, document = self._visible(context, body.document_id, action="case:write")
        if (document.revision, document.sha256) != (body.document_revision, body.document_sha256):
            raise Conflict("Document changed; reopen it.", code="DOCUMENT_VERSION_CONFLICT")
        if not document.releasable:
            raise Conflict(
                "Values can only be recorded from a scanner-clean document.",
                code="DOCUMENT_NOT_RELEASED",
            )
        pages = document.extraction.page_count
        if document.media_type != "application/pdf":
            pages = 1
        if pages is not None and body.page_number > pages:
            raise ContractViolation("The page does not exist.", code="PAGE_NOT_FOUND")
        if pages is None and body.page_number > MAX_PAGES:
            raise ContractViolation("The page does not exist.", code="PAGE_NOT_FOUND")
        page_sha = None
        if body.method == "text_layer_span":
            if document.extraction.status != "completed":
                raise Conflict(
                    "No verified text layer exists for exact spans.", code="PAGE_TEXT_UNAVAILABLE"
                )
            text = self._content(tenant, document.document_id, "page", f"{body.page_number:04d}")
            if text is None or text[body.start : body.end] != body.quote:
                raise Conflict(
                    "The quoted text does not match the page at that position.",
                    code="LOCATOR_TEXT_MISMATCH",
                )
            page_sha = canonical_json_hash(text)
        self._requested_field(tenant, document, body.request_field_id)
        locator = PageLocator(
            document_id=document.document_id,
            object_sha256=document.object.sha256,
            page_number=body.page_number,
            method=body.method,
            start=body.start,
            end=body.end,
            page_text_sha256=page_sha,
            quote_sha256=canonical_json_hash(body.quote),
        )
        return document, locator

    @atomic
    def record_extraction(self, body: RecordExtraction, context) -> ExtractionView:
        tenant = self._scope(context, "case:write")
        digest = request_digest("extraction.record", body)
        found = self._receipts.find(tenant, context.idempotency_key, context.principal_id, digest)
        if found is not None:
            return self.get_extraction(found.resource_id, context, found.revision)
        document, locator = self._extraction_source(body, context, tenant)
        extraction_id = self._r._guard.new_id("extraction")
        raw = dict(
            schema_version="document-extraction/1",
            tenant_id=tenant,
            extraction_id=extraction_id,
            revision=1,
            case_id=document.case_id,
            document_id=document.document_id,
            provenance=document.provenance,
            processing="extracted_value"
            if body.method == "text_layer_span"
            else "analyst_transcription",
            locator=locator.model_dump(mode="json"),
            label=body.label,
            value_sha256=canonical_json_hash(body.value),
            value_kind=body.value_kind,
            request_field_id=body.request_field_id,
            review="unreviewed",
            corroboration="not_corroborated",
            links=[],
            rationale="",
            recorded_by=context.principal_id,
            updated_by=context.principal_id,
            updated_at=utc_text(self._r._guard.now()),
            previous_sha256=None,
        )
        value = self._insert_extraction(raw)
        self._put_content(tenant, document.document_id, "quote", extraction_id, body.quote)
        self._put_content(tenant, document.document_id, "value", extraction_id, body.value)
        self._receipts.remember(
            tenant,
            context.idempotency_key,
            context.principal_id,
            digest,
            "extraction.record",
            "extraction",
            extraction_id,
            1,
        )
        self._audit(
            tenant,
            value.case_id,
            "document.value_recorded",
            context,
            {
                "extraction_id": extraction_id,
                "document_id": document.document_id,
                "page_number": body.page_number,
                "processing": value.processing,
                "sha256": value.sha256,
            },
        )
        return self.extraction_view(tenant, value)

    @atomic
    def correct_extraction(self, extraction_id, body: CorrectExtraction, context) -> ExtractionView:
        tenant = self._scope(context, "case:write")
        digest = request_digest("extraction.correct:" + extraction_id, body)
        found = self._receipts.find(tenant, context.idempotency_key, context.principal_id, digest)
        if found is not None:
            return self.get_extraction(extraction_id, context, found.revision)
        prior = self.extraction(tenant, extraction_id)
        self._r._visible_case_row(tenant, prior.case_id)
        if (prior.revision, prior.sha256) != (body.expected_revision, body.expected_sha256):
            raise Conflict("Extraction changed; reopen it.", code="EXTRACTION_VERSION_CONFLICT")
        replacement = body.replacement
        if replacement.document_id != prior.document_id:
            raise ContractViolation(
                "A correction must retain its source document.", code="EXTRACTION_SOURCE_INVALID"
            )
        document, locator = self._extraction_source(replacement, context, tenant)
        if (document.case_id, document.provenance) != (prior.case_id, prior.provenance):
            raise IntegrityFailure(
                "Extraction source binding differs.", code="EXTRACTION_INTEGRITY_INVALID"
            )
        updates = dict(
            locator=locator.model_dump(mode="json"),
            label=replacement.label,
            value_sha256=canonical_json_hash(replacement.value),
            value_kind=replacement.value_kind,
            request_field_id=replacement.request_field_id,
        )
        raw = prior.model_dump(mode="json", exclude={"sha256"})
        if all(raw[name] == value for name, value in updates.items()):
            raise ContractViolation(
                "The extracted value is unchanged.", code="EXTRACTION_UNCHANGED"
            )
        raw.update(
            **updates,
            revision=prior.revision + 1,
            processing="extracted_value"
            if replacement.method == "text_layer_span"
            else "analyst_transcription",
            review="unreviewed",
            corroboration="not_corroborated",
            links=[],
            rationale=body.reason,
            recorded_by=context.principal_id,
            updated_by=context.principal_id,
            updated_at=utc_text(self._r._guard.now()),
            previous_sha256=prior.sha256,
        )
        value = self._insert_extraction(raw)
        for kind, text in (("quote", replacement.quote), ("value", replacement.value)):
            content_key = f"{extraction_id}@{canonical_json_hash(text)}"
            retained = self._content(tenant, prior.document_id, kind, content_key)
            if retained is None:
                self._put_content(tenant, prior.document_id, kind, content_key, text)
            elif retained != text:
                raise IntegrityFailure("Extraction text differs.", code="CONTENT_INTEGRITY")
        self._receipts.remember(
            tenant,
            context.idempotency_key,
            context.principal_id,
            digest,
            "extraction.correct",
            "extraction",
            extraction_id,
            value.revision,
        )
        self._audit(
            tenant,
            prior.case_id,
            "document.value_corrected",
            context,
            {
                "extraction_id": extraction_id,
                "document_id": prior.document_id,
                "revision": value.revision,
                "previous_sha256": prior.sha256,
                "sha256": value.sha256,
            },
        )
        return self.extraction_view(tenant, value)

    def link_digest(self, tenant, case_id, link, context) -> str | None:
        """Resolve a corroboration link inside the same case to its retained hash."""
        if link.kind == "case_evidence":
            from cpdi_app_state.workflows import WorkflowRepository

            work = WorkflowRepository(self._r).get(case_id, context)
            found = next((e for e in work.evidence if e.evidence_id == link.reference_id), None)
            return found.sha256 if found else None
        if link.kind == "document":
            try:
                document = self.revision(tenant, link.reference_id)
            except NotFound:
                return None
            if document.case_id != case_id or not document.releasable:
                return None
            return document.object.sha256
        if link.kind == "extraction":
            try:
                other = self.extraction(tenant, link.reference_id)
            except NotFound:
                return None
            return other.sha256 if other.case_id == case_id else None
        row = self._r._db.execute(
            "SELECT sha256,case_id FROM kyb_submission WHERE tenant_id=? AND receipt_id=?",
            (tenant, link.reference_id),
        ).fetchone()
        return row["sha256"] if row is not None and row["case_id"] == case_id else None

    def check_links(self, tenant, case_id, links, context) -> None:
        for link in links:
            if self.link_digest(tenant, case_id, link, context) != link.reference_sha256:
                raise Conflict(
                    "Corroboration evidence differs or is outside this case.",
                    code="CORROBORATION_LINK_INVALID",
                )

    @atomic
    def review_extraction(self, extraction_id, body: ReviewExtraction, context) -> ExtractionView:
        tenant = self._scope(context, "case:review")
        digest = request_digest("extraction.review:" + extraction_id, body)
        found = self._receipts.find(tenant, context.idempotency_key, context.principal_id, digest)
        if found is not None:
            return self.get_extraction(extraction_id, context, found.revision)
        prior = self.extraction(tenant, extraction_id)
        self._r._visible_case_row(tenant, prior.case_id)
        if prior.revision != body.expected_revision:
            raise Conflict("Extraction changed; reopen it.", code="EXTRACTION_VERSION_CONFLICT")
        document = self.revision(tenant, prior.document_id)
        if not document.releasable:
            raise Conflict("The source document is not available.", code="DOCUMENT_NOT_RELEASED")
        if (body.review, body.corroboration, body.links) == (
            prior.review,
            prior.corroboration,
            prior.links,
        ):
            raise ContractViolation(
                "Choose a different review state.", code="REVIEW_STATE_UNCHANGED"
            )
        if context.principal_id == prior.recorded_by and (
            body.review == "accepted" or body.corroboration == "corroborated"
        ):
            raise Forbidden(
                "A separate reviewer must accept or corroborate a recorded value.",
                code="INDEPENDENT_REVIEW_REQUIRED",
            )
        self.check_links(tenant, prior.case_id, body.links, context)
        raw = prior.model_dump(mode="json", exclude={"sha256"})
        raw.update(
            revision=prior.revision + 1,
            review=body.review,
            corroboration=body.corroboration,
            links=[link.model_dump(mode="json") for link in body.links],
            rationale=body.rationale,
            updated_by=context.principal_id,
            updated_at=utc_text(self._r._guard.now()),
            previous_sha256=prior.sha256,
        )
        value = self._insert_extraction(raw)
        self._receipts.remember(
            tenant,
            context.idempotency_key,
            context.principal_id,
            digest,
            "extraction.review",
            "extraction",
            extraction_id,
            value.revision,
        )
        self._audit(
            tenant,
            value.case_id,
            "document.value_reviewed",
            context,
            {
                "extraction_id": extraction_id,
                "revision": value.revision,
                "review": value.review,
                "corroboration": value.corroboration,
                "provenance": value.provenance,
            },
            action="case:review",
        )
        return self.extraction_view(tenant, value)


__all__ = ["DocumentRepository", "OperationReceipts", "atomic", "request_digest", "verify_chain"]
