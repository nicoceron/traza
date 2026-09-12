"""P05-only durable opportunity commands; the API resolves trusted snapshots first."""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from cpdi_app_state.sqlite import (
    hash_ref,
    load_model,
    parse_json,
    require_row,
    utc_text,
)
from cpdi_contracts import (
    AddCaseNoteRequest,
    AddCaseSubjectRequest,
    AuditEvent,
    AuditEventInput,
    CaseNote,
    CaseSubject,
    Conflict,
    ContractViolation,
    CreateCaseRequest,
    EvidenceRef,
    Forbidden,
    IntegrityFailure,
    MutationContext,
    ReadContext,
    ResourceRef,
    canonical_json_dumps,
    canonical_json_hash,
)
from cpdi_contracts.opportunities import (
    BuyerSnapshot,
    OpportunityCaseEvidence,
    SaveOpportunityRequest,
)

if TYPE_CHECKING:
    from cpdi_app_state.state import ApplicationRepositories

MAX_OPPORTUNITY_EVIDENCE_BYTES = 1024 * 1024
OPPORTUNITY_PURPOSE = "public_procurement_research"


def _bounded_json(value: Any) -> str:
    payload = canonical_json_dumps(value)
    if len(payload.encode("utf-8")) > MAX_OPPORTUNITY_EVIDENCE_BYTES:
        raise ContractViolation(
            "Opportunity evidence exceeds the 1 MiB storage limit.",
            code="OPPORTUNITY_EVIDENCE_TOO_LARGE",
        )
    return payload


def _operation_key_hash(key: str) -> str:
    if not isinstance(key, str) or not 1 <= len(key) <= 200:
        raise ContractViolation(
            "Invalid opportunity operation key.", code="OPPORTUNITY_KEY_INVALID"
        )
    return canonical_json_hash({"operation": "save_opportunity/1", "key": key})


def _request(body: SaveOpportunityRequest) -> SaveOpportunityRequest:
    # DTO instances are mutable. Revalidate nested data, not just the instance.
    try:
        return SaveOpportunityRequest.model_validate(body.model_dump(mode="json"))
    except (ValidationError, ValueError, TypeError, AttributeError):
        raise ContractViolation(
            "Invalid opportunity intent.", code="OPPORTUNITY_REQUEST_INVALID"
        ) from None


def _operation_hash(request_sha256: str, context: MutationContext) -> str:
    # Trace IDs and optimistic versions are transport/retry state, not save content.
    return canonical_json_hash(
        {
            "request_sha256": request_sha256,
            "principal_id": context.principal_id,
            "purpose_code": context.purpose_code,
        }
    )


class OpportunityCases:
    """Internal extension using the existing transaction, policy and R1 primitives."""

    def __init__(self, repository: ApplicationRepositories) -> None:
        self._r = repository

    def _mutation_scope(self, context: MutationContext) -> str:
        self._r._guard.check()
        tenant_id = self._r._tenant_context(context)
        if not isinstance(context, MutationContext) or context != self._r._guard.context:
            raise Forbidden("Opportunity context changed.", code="CONTEXT_MISMATCH")
        if context.purpose_code != OPPORTUNITY_PURPOSE:
            raise Forbidden(
                "Opportunity saves require public procurement research purpose.",
                code="OPPORTUNITY_PURPOSE_REQUIRED",
            )
        for action in ("case:create", "case:read", "case:write"):
            self._r._require(action, "case_collection", tenant_id, tenant_id)
        return tenant_id

    def _operation_row(self, tenant_id: str, key: str) -> sqlite3.Row | None:
        return self._r._db.execute(
            "SELECT * FROM cases_opportunity_evidence "
            "WHERE tenant_id = ? AND operation_key_hash = ?",
            (tenant_id, _operation_key_hash(key)),
        ).fetchone()

    def find_opportunity_replay(
        self, request: SaveOpportunityRequest, context: MutationContext
    ) -> OpportunityCaseEvidence | None:
        """Read-only preflight; None is not a reservation or proof of non-commit."""
        tenant_id = self._mutation_scope(context)
        body = _request(request)
        row = self._operation_row(tenant_id, context.idempotency_key)
        if row is None:
            return None
        for action in ("case:read", "case:write"):
            self._r._require(action, "case", row["case_id"], tenant_id)
        # Visibility comes before mismatch errors so excluded cases cannot leak.
        case = self._r._visible_case_row(tenant_id, row["case_id"])
        evidence = self._load(row, case)
        if row["operation_sha256"] != _operation_hash(canonical_json_hash(body), context):
            raise Conflict(
                "Opportunity operation key was reused for different intent or context.",
                code="OPPORTUNITY_OPERATION_CONFLICT",
            )
        return evidence

    def get_opportunity_operation(
        self, operation_key: str, request_sha256: str, context: ReadContext
    ) -> OpportunityCaseEvidence:
        """Reconcile a committed save without a snapshot resolver or private request body.

        NotFound describes this read transaction only; an in-flight POST may commit later.
        Possession of a key/digest never substitutes for case:read and tenant authorization.
        """
        tenant_id = self._r._tenant_context(context)
        self._r._require("case:read", "case_collection", tenant_id, tenant_id)
        if not isinstance(request_sha256, str) or not re.fullmatch(r"[a-f0-9]{64}", request_sha256):
            raise ContractViolation(
                "Invalid opportunity request digest.", code="OPPORTUNITY_REQUEST_DIGEST_INVALID"
            )
        row = require_row(self._operation_row(tenant_id, operation_key), "Opportunity operation")
        self._r._require("case:read", "case", row["case_id"], tenant_id)
        case = self._r._visible_case_row(tenant_id, row["case_id"])
        evidence = self._load(row, case)
        if row["request_sha256"] != request_sha256:
            raise Conflict(
                "Opportunity operation key was reused for a different request.",
                code="OPPORTUNITY_OPERATION_CONFLICT",
            )
        return evidence

    def get_opportunity(self, case_id: str, context: ReadContext) -> OpportunityCaseEvidence:
        tenant_id = self._r._tenant_context(context)
        self._r._require("case:read", "case", case_id, tenant_id)
        case = self._r._visible_case_row(tenant_id, case_id)
        row = require_row(
            self._r._db.execute(
                "SELECT * FROM cases_opportunity_evidence WHERE tenant_id = ? AND case_id = ?",
                (tenant_id, case_id),
            ).fetchone(),
            "Opportunity evidence",
        )
        return self._load(row, case)

    def save_opportunity(
        self, body: SaveOpportunityRequest, snapshot: BuyerSnapshot, context: MutationContext
    ) -> OpportunityCaseEvidence:
        """Atomically retain API-resolved evidence and intent, never fetch or use publiccache.

        A DTO hash checks integrity, not publisher authenticity. The caller must resolve the
        snapshot from the trusted source service, never from arbitrary browser JSON.
        """
        db = self._r._write()
        tenant_id = self._mutation_scope(context)
        body = _request(body)
        prior = self.find_opportunity_replay(body, context)
        if prior is not None:
            if snapshot.model_dump(mode="json") != prior.snapshot.model_dump(mode="json"):
                raise Conflict(
                    "Opportunity operation snapshot changed.", code="OPPORTUNITY_OPERATION_CONFLICT"
                )
            return prior
        try:
            snapshot = BuyerSnapshot.model_validate(snapshot.model_dump(mode="json"))
        except (ValidationError, ValueError, TypeError, AttributeError):
            raise ContractViolation(
                "Invalid resolved buyer snapshot.", code="OPPORTUNITY_SNAPSHOT_INVALID"
            ) from None
        if body.snapshot_id != snapshot.snapshot_id or not set(body.observation_ids).issubset(
            {row.observation_id for row in snapshot.rows}
        ):
            raise ContractViolation(
                "The selected observations do not belong to this snapshot.",
                code="OPPORTUNITY_SELECTION_INVALID",
            )
        content = {
            "snapshot": snapshot.model_dump(mode="json"),
            "intent": body.model_dump(mode="json"),
        }
        _bounded_json(content)
        evidence_sha256 = canonical_json_hash(content)
        request_sha256 = canonical_json_hash(body.model_dump(mode="json"))
        operation_sha256 = _operation_hash(request_sha256, context)
        # Typed key hashing prevents any ordinary R1 string key from aliasing this command.
        db.execute("SAVEPOINT opportunity_case_command")
        try:
            case = self._r.create_case(
                CreateCaseRequest(
                    title=body.title,
                    description="Public procurement source observations; no entity promotion.",
                    purpose_code=OPPORTUNITY_PURPOSE,
                    classification="sensitive",
                ),
                context,
                _idempotency_namespace="opportunity/1",
            )
            observations = {row.observation_id: row for row in snapshot.rows}
            selected = [observations[oid] for oid in body.observation_ids]
            note = self._r.add_note(
                case.case_id,
                AddCaseNoteRequest(
                    body=(
                        f"Public procurement research — {body.offering_kind}\n"
                        f"Private specification: {body.specification}\n"
                        f"Private note: {body.note}\nEvidence SHA-256: {evidence_sha256}"
                    ),
                    evidence=[
                        EvidenceRef(
                            evidence_id=row.observation_id,
                            # A Socrata revision is source-local, not an R1 catalog RevisionId.
                            evidence_type="source_manifest",
                            object_id=snapshot.snapshot_id,
                            source_revision_id=None,
                            label=(
                                f"{snapshot.dataset_id} / {row.source_row_id} / "
                                f"literal source revision {snapshot.source_revision}"
                            ),
                            access_class="PUBLIC",
                            as_of=datetime.fromisoformat(
                                snapshot.observed_at.replace("Z", "+00:00")
                            ),
                            uri=row.source_url or snapshot.source_url,
                        )
                        for row in selected
                    ],
                ),
                context,
                _idempotency_namespace="opportunity/1",
            )
            subjects = [
                self._r.add_subject(
                    case.case_id,
                    AddCaseSubjectRequest(
                        subject_type="free_text",
                        subject_id=row.observation_id,
                        label=row.buyer_name,
                        reason=(
                            f"Source observation {snapshot.dataset_id}/{row.source_row_id}; "
                            "not a canonical entity or a verified supplier."
                        ),
                    ),
                    context,
                )
                for row in selected
            ]
            saved = OpportunityCaseEvidence(
                case_id=case.case_id,
                tenant_id=tenant_id,
                case_version=self._r._visible_case_row(tenant_id, case.case_id)["version"],
                snapshot=snapshot,
                intent=body,
                saved_at=utc_text(self._r._guard.now()),
                evidence_sha256=evidence_sha256,
            )
            payload = _bounded_json(saved)
            bindings = {
                "note_sha256": canonical_json_hash(note),
                "subjects": [
                    {"id": subject.case_subject_id, "sha256": canonical_json_hash(subject)}
                    for subject in subjects
                ],
            }
            metadata = {
                "operation_key_hash": _operation_key_hash(context.idempotency_key),
                "request_sha256": request_sha256,
                "operation_sha256": operation_sha256,
                "evidence_sha256": evidence_sha256,
                "envelope_sha256": canonical_json_hash(saved),
                "bindings_sha256": canonical_json_hash(bindings),
            }
            audit = self._r.append_audit(
                AuditEventInput(
                    event_type="case.opportunity.saved",
                    action="case:write",
                    resource=ResourceRef(
                        resource_type="case", resource_id=case.case_id, tenant_id=tenant_id
                    ),
                    decision="allowed",
                    reason_code=OPPORTUNITY_PURPOSE,
                    metadata=metadata,
                ),
                context,
            )
            db.execute(
                "INSERT INTO cases_opportunity_evidence "
                "(case_id, tenant_id, operation_key_hash, request_sha256, operation_sha256, "
                "evidence_sha256, envelope_sha256, case_version, principal_id, purpose_code, "
                "saved_at, note_id, audit_event_id, bindings_json, payload_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    saved.case_id,
                    tenant_id,
                    _operation_key_hash(context.idempotency_key),
                    request_sha256,
                    operation_sha256,
                    evidence_sha256,
                    metadata["envelope_sha256"],
                    saved.case_version,
                    context.principal_id,
                    OPPORTUNITY_PURPOSE,
                    saved.saved_at,
                    note.note_id,
                    audit.audit_event_id,
                    canonical_json_dumps(bindings),
                    payload,
                ),
            )
            db.execute("RELEASE opportunity_case_command")
            return saved
        except BaseException:
            # A caller may catch the error inside ApplicationState.write: no partial case survives.
            db.execute("ROLLBACK TO opportunity_case_command")
            db.execute("RELEASE opportunity_case_command")
            raise

    def _load(self, row: sqlite3.Row, case: sqlite3.Row) -> OpportunityCaseEvidence:
        """Verify immutable receipt and direct artifact bindings, never the latest 50 notes."""
        try:
            payload = row["payload_json"]
            if len(payload.encode("utf-8")) > MAX_OPPORTUNITY_EVIDENCE_BYTES:
                raise ValueError("oversized evidence")
            evidence = OpportunityCaseEvidence.model_validate_json(payload)
            if (
                evidence.case_id != row["case_id"]
                or evidence.tenant_id != row["tenant_id"]
                or evidence.case_version != row["case_version"]
                or evidence.case_version > case["version"]
                or evidence.saved_at != row["saved_at"]
                or evidence.evidence_sha256 != row["evidence_sha256"]
                or canonical_json_hash(evidence) != row["envelope_sha256"]
                or canonical_json_hash(evidence.intent) != row["request_sha256"]
                or row["purpose_code"] != OPPORTUNITY_PURPOSE
            ):
                raise ValueError("receipt mismatch")
            bindings = parse_json(row["bindings_json"])
            note_row = self._r._db.execute(
                "SELECT * FROM cases_case_note WHERE note_id = ? AND case_id = ? AND tenant_id = ?",
                (row["note_id"], row["case_id"], row["tenant_id"]),
            ).fetchone()
            if note_row is None:
                raise ValueError("missing note")
            note = load_model(CaseNote, note_row["payload_json"])
            if (
                canonical_json_hash(note) != bindings["note_sha256"]
                or note.note_id != row["note_id"]
                or note.case_id != row["case_id"]
                or note.tenant_id != row["tenant_id"]
                or note.author_id != row["principal_id"]
                or note_row["author_id"] != note.author_id
            ):
                raise ValueError("note mismatch")
            subject_ids = []
            for binding in bindings["subjects"]:
                subject_row = self._r._db.execute(
                    "SELECT * FROM cases_case_subject "
                    "WHERE case_subject_id = ? AND case_id = ? AND tenant_id = ?",
                    (binding["id"], row["case_id"], row["tenant_id"]),
                ).fetchone()
                if subject_row is None:
                    raise ValueError("missing subject")
                subject = load_model(CaseSubject, subject_row["payload_json"])
                if (
                    canonical_json_hash(subject) != binding["sha256"]
                    or subject.case_subject_id != binding["id"]
                    or subject.case_id != row["case_id"]
                    or subject.added_by != row["principal_id"]
                    or subject.subject_type != "free_text"
                    or subject_row["subject_type"] != "free_text"
                    or subject_row["subject_id"] != subject.subject_id
                    or subject_row["label"] != subject.label
                ):
                    raise ValueError("subject mismatch")
                subject_ids.append(subject.subject_id)
            if subject_ids != evidence.intent.observation_ids:
                raise ValueError("selection mismatch")
            audit_row = self._r._db.execute(
                "SELECT * FROM audit_audit_event WHERE audit_event_id = ? AND tenant_id = ?",
                (row["audit_event_id"], row["tenant_id"]),
            ).fetchone()
            if audit_row is None:
                raise ValueError("missing audit")
            audit = load_model(AuditEvent, audit_row["payload_json"])
            metadata = {
                "operation_key_hash": row["operation_key_hash"],
                "request_sha256": row["request_sha256"],
                "operation_sha256": row["operation_sha256"],
                "evidence_sha256": row["evidence_sha256"],
                "envelope_sha256": row["envelope_sha256"],
                "bindings_sha256": canonical_json_hash(bindings),
            }
            if (
                audit.audit_event_id != row["audit_event_id"]
                or audit.tenant_id != row["tenant_id"]
                or audit.principal_id != row["principal_id"]
                or audit.event.event_type != "case.opportunity.saved"
                or audit.event.action != "case:write"
                or audit.event.decision != "allowed"
                or audit.event.reason_code != OPPORTUNITY_PURPOSE
                or audit.event.resource
                != ResourceRef(
                    resource_type="case", resource_id=row["case_id"], tenant_id=row["tenant_id"]
                )
                or audit.event.metadata != metadata
                or audit.event_hash != hash_ref(self._r._audit_hash_payload(audit))
                or audit.event_hash.hex_digest != audit_row["event_hash"]
                or audit_row["resource_type"] != "case"
                or audit_row["resource_id"] != row["case_id"]
                or audit_row["principal_id"] != row["principal_id"]
            ):
                raise ValueError("audit mismatch")
            return evidence
        except (ValueError, TypeError, KeyError, AttributeError):
            raise IntegrityFailure(
                "Stored opportunity evidence failed integrity verification.",
                code="OPPORTUNITY_EVIDENCE_INVALID",
            ) from None
