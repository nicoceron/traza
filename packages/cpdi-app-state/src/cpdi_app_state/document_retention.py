"""Single submitted-document retention using the existing document deletion owner."""

import hashlib

from cpdi_app_state.documents import DocumentRepository, atomic, request_digest
from cpdi_app_state.kyb import KybRepository
from cpdi_app_state.lifecycle import LifecycleRepository
from cpdi_contracts import (
    Conflict,
    IntegrityFailure,
    NotFound,
    canonical_json_dumps,
    canonical_json_hash,
)
from cpdi_contracts.document_retention import (
    MAX_RETENTION_REVISIONS,
    MAX_RETENTION_TEXT_BYTES,
    MAX_RETENTION_TEXT_ROWS,
    DocumentRetentionPlan,
    RetireSubmittedDocument,
)
from cpdi_contracts.documents import DocumentPage, DocumentRetentionBinding, DocumentView


def invalid():
    return IntegrityFailure(
        "Document retention binding failed.", code="DOCUMENT_RETENTION_INTEGRITY"
    )


class DocumentRetentionRepository(DocumentRepository):
    """Lifecycle metadata access does not grant access to restricted private text."""

    def metadata(self, document_id, context, revision=None):
        tenant = self._scope(context, "case:lifecycle")
        value = self.revision(tenant, document_id, revision)
        LifecycleRepository(self._r).get(value.case_id, context)
        return DocumentView(document=value, display_name=None, content_available=False)

    def documents(self, case_id, context, *, after="", limit=20):
        tenant = self._scope(context, "case:lifecycle")
        LifecycleRepository(self._r).get(case_id, context)
        limit = max(1, min(limit, 50))
        rows = self._r._db.execute(
            "SELECT document_id,revision FROM document_state WHERE tenant_id=? AND case_id=? "
            "AND request_id IS NOT NULL AND document_id>? ORDER BY document_id LIMIT ?",
            (tenant, case_id, after, limit + 1),
        ).fetchall()
        return DocumentPage(
            items=[self.metadata(row[0], context, row[1]) for row in rows[:limit]],
            next_cursor=rows[limit - 1][0] if len(rows) > limit else None,
        )

    def operation(self, key, digest, context):
        self._scope(context, "case:lifecycle")
        receipt = self._receipts.lookup(key, digest, context)
        if receipt.action != "document.retention" or receipt.resource_type != "document":
            raise NotFound("Retention operation not found.", code="DOCUMENT_OPERATION_NOT_FOUND")
        self.metadata(receipt.resource_id, context, receipt.revision)
        return receipt

    def plan(self, document_id, context):
        tenant = self._scope(context, "case:lifecycle")
        value = self.revision(tenant, document_id)
        lifecycle = LifecycleRepository(self._r).get(value.case_id, context)
        db, args = self._r._db, (tenant, document_id)
        rows, size = db.execute(
            "SELECT count(*),coalesce(sum(length(cast(text AS BLOB))),0) "
            "FROM document_content WHERE tenant_id=? AND document_id=?",
            args,
        ).fetchone()
        extraction_count = db.execute(
            "SELECT count(*) FROM document_extraction_revision WHERE tenant_id=? AND document_id=?",
            args,
        ).fetchone()[0]
        revision_count = db.execute(
            "SELECT count(*) FROM document_revision WHERE tenant_id=? AND document_id=?", args
        ).fetchone()[0]
        holds = db.execute(
            "SELECT count(*) FROM lifecycle_hold WHERE tenant_id=? AND case_id=? "
            "AND released_at IS NULL",
            (tenant, value.case_id),
        ).fetchone()[0]
        blockers = []
        if lifecycle.access != "restricted":
            blockers.append("CASE_ACCESS_NOT_RESTRICTED")
        if lifecycle.retain_until is None:
            blockers.append("RETENTION_DEADLINE_NOT_SET")
        elif lifecycle.retain_until > self._r._guard.now():
            blockers.append("RETENTION_NOT_DUE")
        if holds:
            blockers.append("ACTIVE_HOLD")
        if value.deletion:
            blockers.append("DOCUMENT_ALREADY_REMOVED")
        bounded = (
            rows <= MAX_RETENTION_TEXT_ROWS
            and size <= MAX_RETENTION_TEXT_BYTES
            and extraction_count <= MAX_RETENTION_REVISIONS
            and revision_count <= MAX_RETENTION_REVISIONS
        )
        if not bounded:
            blockers.append("DOCUMENT_RETENTION_INVENTORY_LIMIT")
        receipt = None
        if value.request_id:
            kyb = KybRepository(self._r)
            request = kyb.request_revision(tenant, value.request_id)
            receipt = kyb._receipt(tenant, value.request_id)
            if receipt is not None:
                matches = [item for item in receipt.documents if item.document_id == document_id]
                if (
                    request.status != "submitted"
                    or request.receipt_id != receipt.receipt_id
                    or request.submission_sha256 != receipt.sha256
                    or request.case_id != value.case_id
                    or receipt.case_id != value.case_id
                    or len(matches) != 1
                    or matches[0].object_sha256 != value.object.sha256
                    or matches[0].size_bytes != value.object.size_bytes
                    or matches[0].media_type != value.media_type
                    or matches[0].requirement_key != value.requirement_key
                ):
                    raise invalid()
        if receipt is None:
            blockers.append("SUBMITTED_DOCUMENT_REQUIRED")
        content_hash = hashlib.sha256()
        linkage = hashlib.sha256()
        if bounded:
            for row in db.execute(
                "SELECT kind,item_key,text,text_sha256 FROM document_content "
                "WHERE tenant_id=? AND document_id=? ORDER BY kind,item_key",
                args,
            ):
                if canonical_json_hash(row["text"]) != row["text_sha256"]:
                    raise invalid()
                content_hash.update(canonical_json_dumps(list(row)).encode())
                content_hash.update(b"\n")
            for row in db.execute(
                "SELECT revision,case_id,sha256 FROM document_revision "
                "WHERE tenant_id=? AND document_id=? ORDER BY revision",
                args,
            ):
                revision = self.revision(tenant, document_id, row["revision"])
                if revision.case_id != value.case_id or revision.object != value.object:
                    raise invalid()
                linkage.update(canonical_json_dumps(["document", list(row)]).encode())
                linkage.update(b"\n")
            for row in db.execute(
                "SELECT extraction_id,revision,case_id,sha256 FROM document_extraction_revision "
                "WHERE tenant_id=? AND document_id=? ORDER BY extraction_id,revision",
                args,
            ):
                extraction = self.extraction(tenant, row["extraction_id"], row["revision"])
                if extraction.case_id != value.case_id:
                    raise invalid()
                linkage.update(canonical_json_dumps(["extraction", list(row)]).encode())
                linkage.update(b"\n")
            # Every legitimate reference is same-case. Fail closed on an unexpected
            # historical submission linkage; do not hide it by current case visibility.
            linked = db.execute(
                "SELECT DISTINCT s.receipt_id,s.case_id,s.sha256 FROM kyb_submission s, "
                "json_each(s.payload_json,'$.documents') d WHERE s.tenant_id=? "
                "AND json_extract(d.value,'$.document_id')=? LIMIT 2",
                args,
            ).fetchall()
            expected = [(receipt.receipt_id, value.case_id, receipt.sha256)] if receipt else []
            if [tuple(row) for row in linked] != expected:
                raise invalid()
            linkage.update(canonical_json_dumps(["submission", expected]).encode())
        raw = dict(
            tenant_id=tenant,
            case_id=value.case_id,
            document_id=document_id,
            document_revision=value.revision,
            document_sha256=value.sha256,
            object_sha256=value.object.sha256,
            object_size_bytes=value.object.size_bytes,
            lifecycle_version=lifecycle.version,
            retain_until=lifecycle.retain_until,
            submission_id=receipt.receipt_id if receipt else None,
            submission_sha256=receipt.sha256 if receipt else None,
            content_rows=rows,
            content_bytes=size,
            extraction_revisions=extraction_count,
            document_revisions=revision_count,
            active_holds=holds,
            content_inventory_sha256=content_hash.hexdigest() if bounded else None,
            linkage_sha256=linkage.hexdigest() if bounded else None,
            eligible=not blockers,
            blockers=blockers,
        )
        plan = DocumentRetentionPlan.model_construct(**raw, sha256="0" * 64)
        plan.sha256 = canonical_json_hash(plan.model_dump(mode="json", exclude={"sha256"}))
        return DocumentRetentionPlan.model_validate(plan.model_dump())

    @atomic
    def retire(self, document_id, body: RetireSubmittedDocument, context):
        tenant = self._scope(context, "case:lifecycle")
        digest = request_digest("document.retention:" + document_id, body)
        found = self._receipts.find(tenant, context.idempotency_key, context.principal_id, digest)
        if found:
            return self.metadata(document_id, context, found.revision)
        if body.confirm_document_id != document_id:
            raise Conflict("Confirm this document.", code="DOCUMENT_RETENTION_CONFIRMATION")
        plan = self.plan(document_id, context)
        if plan.document_revision != body.expected_revision or plan.sha256 != body.plan_sha256:
            raise Conflict("Retention preview changed.", code="DOCUMENT_RETENTION_PLAN_CHANGED")
        if not plan.eligible:
            raise Conflict("Retention has unresolved blockers.", code="DOCUMENT_RETENTION_BLOCKED")
        db = self._r._write()
        db.execute("PRAGMA secure_delete=ON")
        if db.execute("PRAGMA secure_delete").fetchone()[0] != 1:
            raise invalid()
        binding = DocumentRetentionBinding(
            plan_sha256=plan.sha256,
            document_revision=plan.document_revision,
            document_sha256=plan.document_sha256,
            lifecycle_version=plan.lifecycle_version,
            retain_until=plan.retain_until,
            submission_id=plan.submission_id,
            submission_sha256=plan.submission_sha256,
            content_inventory_sha256=plan.content_inventory_sha256,
            linkage_sha256=plan.linkage_sha256,
            content_bytes_removed=plan.content_bytes,
            extraction_revisions_retained=plan.extraction_revisions,
        )
        prior = self.revision(tenant, document_id)
        value = self._withdraw(tenant, prior, context.principal_id, body.reason, retention=binding)
        if value.deletion.content_rows_removed != plan.content_rows:
            raise invalid()
        self._receipts.remember(
            tenant,
            context.idempotency_key,
            context.principal_id,
            digest,
            "document.retention",
            "document",
            document_id,
            value.revision,
        )
        self._audit(
            tenant,
            value.case_id,
            "document.retention_requested",
            context,
            {
                "document_id": document_id,
                "plan_sha256": plan.sha256,
                "submission_sha256": plan.submission_sha256,
                "content_rows_removed": plan.content_rows,
                "content_bytes_removed": plan.content_bytes,
                "object_deleted": False,
            },
            action="case:lifecycle",
        )
        return self.metadata(document_id, context, value.revision)
