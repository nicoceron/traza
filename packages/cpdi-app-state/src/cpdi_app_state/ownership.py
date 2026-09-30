"""Dated declared-ownership revisions bound to a case and to exact source evidence.

A declaration's provenance and source never change through review. Accepting or
corroborating a declaration records a human judgment with linked evidence; it does
not create a registry fact, and CPDI has no RUB or private-registry access.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import ValidationError

from cpdi_app_state.documents import (
    DocumentRepository,
    OperationReceipts,
    atomic,
    request_digest,
    verify_chain,
)
from cpdi_app_state.sqlite import utc_text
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
from cpdi_contracts.documents import CorroborationLink
from cpdi_contracts.ownership import (
    CreateOwnership,
    OwnershipContent,
    OwnershipPage,
    OwnershipRevision,
    ReviewOwnership,
    ReviseOwnership,
    ownership_summary,
)

if TYPE_CHECKING:
    from cpdi_app_state.state import ApplicationRepositories


class OwnershipRepository:
    def __init__(self, repository: ApplicationRepositories) -> None:
        self._r = repository
        self._receipts = OperationReceipts(repository)
        self._documents = DocumentRepository(repository)

    def _scope(self, context, action="case:read") -> str:
        tenant = self._r._tenant_context(context)
        self._r._require(action, "ownership_declaration", tenant, tenant)
        if isinstance(context, MutationContext) and context != self._r._guard.context:
            raise Forbidden("Mutation context changed.", code="CONTEXT_MISMATCH")
        return tenant

    def revision(self, tenant, declaration_id, revision=None) -> OwnershipRevision:
        row = self._r._db.execute(
            "SELECT * FROM ownership_declaration_revision WHERE tenant_id=? AND "
            "declaration_id=? AND (? IS NULL OR revision=?) ORDER BY revision DESC LIMIT 1",
            (tenant, declaration_id, revision, revision),
        ).fetchone()
        if row is None:
            raise NotFound("Declaration not found.", code="OWNERSHIP_NOT_FOUND")
        try:
            value = OwnershipRevision.model_validate_json(row["payload_json"])
            if (
                value.tenant_id,
                value.declaration_id,
                value.revision,
                value.case_id,
                value.content.provenance,
                value.review,
                value.updated_by,
                value.sha256,
            ) != tuple(
                row[key]
                for key in (
                    "tenant_id",
                    "declaration_id",
                    "revision",
                    "case_id",
                    "provenance",
                    "review",
                    "actor_id",
                    "sha256",
                )
            ):
                raise ValueError("OWNERSHIP_ROW_BINDING")
            verify_chain(
                self._r._db,
                "ownership_declaration_revision",
                "declaration_id",
                tenant,
                declaration_id,
                value,
            )
        except (ValueError, ValidationError):
            raise IntegrityFailure(
                "Declaration integrity failed.", code="OWNERSHIP_INTEGRITY_INVALID"
            ) from None
        return value

    def get(self, declaration_id, context, revision=None) -> OwnershipRevision:
        tenant = self._scope(context)
        value = self.revision(tenant, declaration_id, revision)
        self._r._visible_case_row(tenant, value.case_id)
        return value

    def list(self, case_id, context, *, after="", limit=20) -> OwnershipPage:
        tenant = self._scope(context)
        self._r._visible_case_row(tenant, case_id)
        if not 1 <= limit <= 50:
            raise ContractViolation("Declaration page invalid.", code="OWNERSHIP_PAGE_INVALID")
        rows = self._r._db.execute(
            "SELECT declaration_id,max(revision) FROM ownership_declaration_revision WHERE "
            "tenant_id=? AND case_id=? AND declaration_id>? GROUP BY declaration_id "
            "ORDER BY declaration_id LIMIT ?",
            (tenant, case_id, after, limit + 1),
        ).fetchall()
        return OwnershipPage(
            items=[self.revision(tenant, r[0], r[1]) for r in rows[:limit]],
            next_cursor=rows[limit - 1][0] if len(rows) > limit else None,
        )

    def history(self, declaration_id, context, *, before=None, limit=20) -> OwnershipPage:
        tenant = self._scope(context)
        self.get(declaration_id, context)
        if not 1 <= limit <= 50 or (before is not None and before < 1):
            raise ContractViolation("Declaration page invalid.", code="OWNERSHIP_PAGE_INVALID")
        rows = self._r._db.execute(
            "SELECT revision FROM ownership_declaration_revision WHERE tenant_id=? AND "
            "declaration_id=? AND (? IS NULL OR revision<?) ORDER BY revision DESC LIMIT ?",
            (tenant, declaration_id, before, before, limit + 1),
        ).fetchall()
        return OwnershipPage(
            items=[self.revision(tenant, declaration_id, r[0]) for r in rows[:limit]],
            next_cursor=str(rows[limit - 1][0]) if len(rows) > limit else None,
        )

    def _source(self, tenant, case_id, content: OwnershipContent, context) -> None:
        source = content.source
        if source.kind == "citation_only":
            return
        kind = {"submission": "submission", "document": "document"}.get(
            source.kind, "case_evidence"
        )
        link = CorroborationLink(
            kind=kind, reference_id=source.reference_id, reference_sha256=source.reference_sha256
        )
        self._documents.check_links(tenant, case_id, [link], context)

    def _insert(self, raw) -> OwnershipRevision:
        value = OwnershipRevision.model_validate({**raw, "sha256": canonical_json_hash(raw)})
        payload = canonical_json_dumps(value)
        if len(payload.encode()) > 262144:
            raise ContractViolation(
                "Declaration exceeds its size bound.", code="OWNERSHIP_TOO_LARGE"
            )
        self._r._write().execute(
            "INSERT INTO ownership_declaration_revision VALUES(?,?,?,?,?,?,?,?,?)",
            (
                value.tenant_id,
                value.declaration_id,
                value.revision,
                value.case_id,
                value.content.provenance,
                value.review,
                value.updated_by,
                value.sha256,
                payload,
            ),
        )
        return value

    def _finish(self, tenant, value, digest, action, context, audit_action="case:write"):
        self._receipts.remember(
            tenant,
            context.idempotency_key,
            context.principal_id,
            digest,
            action,
            "ownership",
            value.declaration_id,
            value.revision,
        )
        self._r.append_audit(
            AuditEventInput(
                event_type=action,
                action=audit_action,
                resource=ResourceRef(
                    resource_type="case", resource_id=value.case_id, tenant_id=tenant
                ),
                decision="allowed",
                reason_code="declared_ownership",
                metadata={
                    "declaration_id": value.declaration_id,
                    "revision": value.revision,
                    "sha256": value.sha256,
                    "provenance": value.content.provenance,
                    "review": value.review,
                    "corroboration": value.corroboration,
                },
            ),
            context,
        )
        return value

    def _replay(self, tenant, action, body, context):
        digest = request_digest(action, body)
        found = self._receipts.find(tenant, context.idempotency_key, context.principal_id, digest)
        return (self.revision(tenant, found.resource_id, found.revision) if found else None), digest

    @atomic
    def create(self, body: CreateOwnership, context) -> OwnershipRevision:
        tenant = self._scope(context, "case:write")
        replay, digest = self._replay(tenant, "ownership.create", body, context)
        if replay:
            return replay
        self._r._visible_case_row(tenant, body.case_id)
        self._source(tenant, body.case_id, body.content, context)
        raw = dict(
            schema_version="ownership-declaration/1",
            tenant_id=tenant,
            declaration_id=self._r._guard.new_id("ownership"),
            revision=1,
            case_id=body.case_id,
            content=body.content.model_dump(mode="json"),
            summary=ownership_summary(body.content.table).model_dump(mode="json"),
            review="unreviewed",
            corroboration="not_corroborated",
            links=[],
            rationale="",
            recorded_by=context.principal_id,
            updated_by=context.principal_id,
            updated_at=utc_text(self._r._guard.now()),
            previous_sha256=None,
        )
        return self._finish(tenant, self._insert(raw), digest, "ownership.recorded", context)

    @atomic
    def revise(self, declaration_id, body: ReviseOwnership, context) -> OwnershipRevision:
        tenant = self._scope(context, "case:write")
        replay, digest = self._replay(tenant, "ownership.revise:" + declaration_id, body, context)
        if replay:
            return replay
        prior = self.get(declaration_id, context)
        if prior.revision != body.expected_revision:
            raise Conflict("Declaration changed; reopen it.", code="OWNERSHIP_VERSION_CONFLICT")
        if prior.content == body.content:
            raise ContractViolation("Nothing changed.", code="OWNERSHIP_UNCHANGED")
        self._source(tenant, prior.case_id, body.content, context)
        raw = prior.model_dump(mode="json", exclude={"sha256"})
        # A content change invalidates the previous judgment instead of carrying it over.
        raw.update(
            revision=prior.revision + 1,
            content=body.content.model_dump(mode="json"),
            summary=ownership_summary(body.content.table).model_dump(mode="json"),
            review="unreviewed",
            corroboration="not_corroborated",
            links=[],
            rationale="",
            recorded_by=context.principal_id,
            updated_by=context.principal_id,
            updated_at=utc_text(self._r._guard.now()),
            previous_sha256=prior.sha256,
        )
        return self._finish(tenant, self._insert(raw), digest, "ownership.revised", context)

    @atomic
    def review(self, declaration_id, body: ReviewOwnership, context) -> OwnershipRevision:
        tenant = self._scope(context, "case:review")
        replay, digest = self._replay(tenant, "ownership.review:" + declaration_id, body, context)
        if replay:
            return replay
        prior = self.get(declaration_id, context)
        if prior.revision != body.expected_revision:
            raise Conflict("Declaration changed; reopen it.", code="OWNERSHIP_VERSION_CONFLICT")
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
                "A separate reviewer must accept or corroborate a declaration.",
                code="INDEPENDENT_REVIEW_REQUIRED",
            )
        self._documents.check_links(tenant, prior.case_id, body.links, context)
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
        return self._finish(
            tenant, self._insert(raw), digest, "ownership.reviewed", context, "case:review"
        )


__all__ = ["OwnershipRepository"]
