"""Known-current document removal must survive candidate restoration."""

import hashlib
import sqlite3
import uuid
from contextlib import closing
from datetime import UTC, datetime

import pytest
from ops.kubernetes.snapshot_release.document_retention import export_inventory, verify_restore
from ops.kubernetes.snapshot_release.paired_state import document_purges

from cpdi_app_state import SQLiteApplicationState
from cpdi_contracts import MutationContext, ReadContext, canonical_json_hash
from cpdi_contracts.document_retention import RetireSubmittedDocument
from cpdi_contracts.documents import PurgeOutcome, StoredObject
from cpdi_contracts.kyb import (
    CreateKybRequest,
    PublishTemplate,
    SaveDraft,
    SubmitKybRequest,
    TemplateContent,
)
from cpdi_contracts.lifecycle import LifecycleCommand
from cpdi_contracts.workflows import CreateWorkRequest


class Clock:
    def now_utc(self):
        return datetime(2026, 10, 2, 12, tzinfo=UTC)


class Ids:
    def new_uuid(self):
        return str(uuid.uuid4())


@pytest.fixture
def removed(tmp_path):
    pepper = tmp_path / "pepper"
    pepper.write_bytes(b"p" * 32)
    pepper.chmod(0o600)
    path = tmp_path / "app.sqlite"
    state = SQLiteApplicationState(path, pepper_file=pepper, clock=Clock(), id_factory=Ids())
    state.initialize()
    state.bootstrap_tenant("tenant-a", "admin-a")

    def ctx(key):
        return MutationContext(
            trace_id="retention-test",
            principal_id="admin-a",
            tenant_id="tenant-a",
            purpose_code="test",
            idempotency_key="retention-" + key,
        )

    with state.write(ctx("create")) as session:
        work = session.workflows.create(
            CreateWorkRequest(
                kind="market",
                title="Isolated retention",
                content={
                    "owner": "admin-a",
                    "scope": {
                        "question": "Test retained lineage",
                        "geography": "Fixture",
                        "as_of": "2026-10-02",
                    },
                },
            ),
            [],
            ctx("create"),
        )
    with state.write(ctx("template")) as session:
        draft = session.kyb.create_template(
            TemplateContent(
                name="Fixture requirements",
                purpose_notice="Fixture-only documentation purpose",
                retention_notice="Fixture expires at the declared cutoff",
                attestation_text="I confirm this synthetic submission.",
                fields=[],
                documents=[{"document_key": "fixture", "label": "Fixture document"}],
                change_reason="Create isolated fixture requirements.",
            ),
            ctx("template"),
        )
    with state.write(ctx("publish")) as session:
        template = session.kyb.publish_template(
            draft.template_id,
            PublishTemplate(expected_revision=1, content_sha256=canonical_json_hash(draft.content)),
            ctx("publish"),
        )
    with state.write(ctx("issue")) as session:
        issued = session.kyb.create_request(
            CreateKybRequest(
                case_id=work.case_id,
                expected_case_revision=work.revision,
                template_id=template.template_id,
                template_revision=template.revision,
                template_sha256=template.sha256,
                recipient={"name": "Fixture contact", "organization": "Fixture supplier"},
                purpose="Review the isolated supplier fixture.",
                expires_in_days=7,
            ),
            "https://portal.example.test",
            ctx("issue"),
        )
    portal = MutationContext(
        trace_id="retention-test",
        principal_id="kyb-request:" + issued.request.request_id,
        tenant_id="tenant-a",
        purpose_code="kyb_counterparty_capability",
        idempotency_key="portal-retention",
    )
    with state.write(portal) as session:
        _, token, _ = session.kyb.exchange(
            issued.link.get_secret_value().split("#request=")[1], portal
        )
        binding = session.kyb.upload_binding(token, "fixture", "application/pdf", portal)
        sha = hashlib.sha256(b"%PDF-test").hexdigest()
        upload, _, _ = session.documents.reserve(
            binding,
            sha,
            9,
            "application/pdf",
            lambda tenant, doc, digest, size: StoredObject(
                bucket="test",
                key=f"tenant-documents/{tenant}/{doc}/{digest}.bin",
                sha256=digest,
                size_bytes=size,
            ),
            portal,
        )
        doc, _ = session.documents.commit_upload(
            upload,
            binding,
            "PRIVATE-FILENAME.pdf",
            canonical_json_hash("fixture-upload"),
            portal,
            scanner_configured=False,
        )
        current = session.kyb.portal_view(token)
    draft_context = portal.model_copy(update={"idempotency_key": "portal-draft"})
    with state.write(draft_context) as session:
        current = session.kyb.save_draft(
            token, SaveDraft(expected_version=0, content={}), draft_context
        )
    submit_context = portal.model_copy(update={"idempotency_key": "portal-submit"})
    with state.write(submit_context) as session:
        session.kyb.submit(
            token,
            SubmitKybRequest(
                expected_draft_version=current.draft_version,
                draft_sha256=current.draft_sha256,
                attestation={
                    "signer_name": "Fixture signer",
                    "signer_role": "Representative",
                    "accepted": True,
                },
            ),
            submit_context,
        )
    with state.write(ctx("restrict")) as session:
        session.lifecycle.update(
            work.case_id,
            LifecycleCommand(
                expected_version=0,
                access="restricted",
                retain_until=Clock().now_utc(),
                reason="Fixture retention is now elapsed.",
            ),
            ctx("restrict"),
        )
    prior = tmp_path / "prior.sqlite"
    with state._database.connection() as source, closing(sqlite3.connect(prior)) as target:
        source.backup(target)
    read = ReadContext(
        trace_id="test", principal_id="admin-a", tenant_id="tenant-a", purpose_code="test"
    )
    with state.read(read) as session:
        plan = session.document_retention.plan(doc.document.document_id, read)
    with state.write(ctx("remove")) as session:
        receipt = session.document_retention.retire(
            doc.document.document_id,
            RetireSubmittedDocument(
                expected_revision=plan.document_revision,
                plan_sha256=plan.sha256,
                confirm_document_id=plan.document_id,
                reason="Remove this isolated expired document.",
            ),
            ctx("remove"),
        )
    return state, path, prior, receipt, ctx


def test_export_is_private_pinned_and_old_backup_cannot_restore_content(removed, tmp_path):
    _, path, prior, receipt, _ = removed
    output = tmp_path / "inventory.json"
    result = export_inventory(path, output)
    assert result["receipts"] == 1 and output.stat().st_mode & 0o777 == 0o600
    assert "PRIVATE-FILENAME" not in output.read_text() and "Remove this" not in output.read_text()
    assert verify_restore(path, output, result["sha256"])["status"] == "pass"
    before = hashlib.sha256(prior.read_bytes()).hexdigest()
    with pytest.raises(RuntimeError, match="WOULD_FORGET_DOCUMENT_PURGE"):
        verify_restore(prior, output, result["sha256"])
    assert hashlib.sha256(prior.read_bytes()).hexdigest() == before
    with pytest.raises(RuntimeError, match="INVENTORY_HASH"):
        verify_restore(path, output, "0" * 64)
    with pytest.raises(FileExistsError):
        export_inventory(path, output)
    assert next(iter(document_purges(path).values()))["admission_sha256"] == receipt.document.sha256


def test_completed_removal_cannot_restore_pending_and_pending_allows_later_completion(
    removed, tmp_path
):
    state, path, _, receipt, context = removed
    pending = tmp_path / "pending.sqlite"
    with state._database.connection() as source, closing(sqlite3.connect(pending)) as target:
        source.backup(target)
    before = tmp_path / "pending.json"
    original = export_inventory(path, before)
    ctx = context("finish")
    with state.write(ctx) as session:
        claim = session.documents.claim_purge(receipt.document.document_id, ctx)
    with state.write(ctx) as session:
        session.documents.complete_purge(claim, PurgeOutcome(deleted=True), ctx)
    assert verify_restore(path, before, original["sha256"])["status"] == "pass"
    after = tmp_path / "completed.json"
    current = export_inventory(path, after)
    with pytest.raises(RuntimeError, match="WOULD_FORGET_DOCUMENT_PURGE"):
        verify_restore(pending, after, current["sha256"])


@pytest.mark.parametrize("corruption", ["content", "hash", "receipt", "submission", "head"])
def test_candidate_cannot_hide_returned_content_or_broken_binding(removed, corruption):
    state, path, _, receipt, _ = removed
    with state._database.connection() as db:
        if corruption == "content":
            db.execute(
                "INSERT INTO document_content VALUES(?,?,?,?,?,?)",
                (
                    "tenant-a",
                    receipt.document.document_id,
                    "name",
                    "display",
                    "RETURNED PRIVATE TEXT",
                    canonical_json_hash("RETURNED PRIVATE TEXT"),
                ),
            )
        elif corruption == "hash":
            db.execute("DROP TRIGGER document_revision_no_update")
            db.execute(
                "UPDATE document_revision SET sha256=? WHERE revision=?",
                ("f" * 64, receipt.document.revision),
            )
        elif corruption == "receipt":
            db.execute("DROP TRIGGER document_operation_no_delete")
            db.execute("DELETE FROM document_operation WHERE action='document.retention'")
        elif corruption == "submission":
            db.execute("DROP TRIGGER kyb_submission_no_update")
            db.execute("UPDATE kyb_submission SET sha256=?", ("f" * 64,))
        else:
            db.execute("UPDATE document_state SET quarantine='clean'")
    with pytest.raises(RuntimeError, match="DOCUMENT_PURG"):
        document_purges(path)
