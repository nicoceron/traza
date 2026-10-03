"""Immutable tenant review-policy revisions and actor-bound command receipts."""

from __future__ import annotations

from functools import wraps
from typing import TYPE_CHECKING

from pydantic import ValidationError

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
from cpdi_contracts.policy import (
    PolicyContent,
    PolicyPage,
    PolicyRevision,
    PublishPolicy,
    UpdatePolicyDraft,
)

if TYPE_CHECKING:
    from cpdi_app_state.state import ApplicationRepositories


def atomic(command):
    @wraps(command)
    def invoke(self, *args, **kwargs):
        db = self._r._write()
        db.execute("SAVEPOINT review_policy_command")
        try:
            result = command(self, *args, **kwargs)
            db.execute("RELEASE review_policy_command")
            return result
        except BaseException:
            db.execute("ROLLBACK TO review_policy_command")
            db.execute("RELEASE review_policy_command")
            raise

    return invoke


class PolicyRepository:
    def __init__(self, repository: ApplicationRepositories):
        self._r = repository

    def _scope(self, context, manage=False):
        tenant = self._r._tenant_context(context)
        self._r._require(
            "policy:manage" if manage else "case:read", "review_policy", tenant, tenant
        )
        if isinstance(context, MutationContext) and context != self._r._guard.context:
            raise Forbidden("Mutation context changed.", code="CONTEXT_MISMATCH")
        return tenant

    def get(self, policy_id, context, revision=None, *, published_only=True):
        tenant = self._scope(context, manage=not published_only)
        return self._verified(tenant, policy_id, revision, published_only)

    def retained_publication(self, tenant, policy_id, revision, sha256):
        """Verify a case's pinned snapshot for an authorized code-owned system command."""
        policy = self._verified(tenant, policy_id, revision, True)
        if policy.sha256 != sha256:
            raise Conflict("Published policy changed selection.", code="POLICY_SELECTION_MISMATCH")
        return policy

    def _verified(self, tenant, policy_id, revision, published_only):
        row = self._r._db.execute(
            "SELECT * FROM review_policy_revision WHERE tenant_id=? AND policy_id=? "
            "AND (? IS NULL OR revision=?) AND (?=0 OR status='published') "
            "ORDER BY revision DESC LIMIT 1",
            (tenant, policy_id, revision, revision, int(published_only)),
        ).fetchone()
        if row is None:
            raise NotFound("Policy revision was not found.", code="POLICY_NOT_FOUND")
        try:
            result = PolicyRevision.model_validate_json(row["payload_json"])
            if (
                result.tenant_id,
                result.policy_id,
                result.revision,
                result.status,
                result.updated_by,
                result.sha256,
            ) != (
                row["tenant_id"],
                row["policy_id"],
                row["revision"],
                row["status"],
                row["actor_id"],
                row["sha256"],
            ):
                raise ValueError("POLICY_ROW_BINDING")
            previous = self._r._db.execute(
                "SELECT sha256 FROM review_policy_revision WHERE tenant_id=? AND policy_id=? "
                "AND revision=?",
                (tenant, policy_id, result.revision - 1),
            ).fetchone()
            if result.previous_sha256 != (previous["sha256"] if previous else None) or (
                result.revision > 1 and previous is None
            ):
                raise ValueError("POLICY_CHAIN_BINDING")
        except (ValueError, ValidationError):
            raise IntegrityFailure(
                "Policy integrity validation failed.", code="POLICY_INTEGRITY_INVALID"
            ) from None
        return result

    def published(self, policy_id, revision, context, sha256=None):
        policy = self.get(policy_id, context, revision)
        if sha256 is not None and policy.sha256 != sha256:
            raise Conflict("Published policy changed selection.", code="POLICY_SELECTION_MISMATCH")
        return policy

    def list(self, context, *, published_only=True, after="", limit=20):
        tenant = self._scope(context, manage=not published_only)
        if not 1 <= limit <= 50:
            raise ContractViolation("Policy page limit invalid.", code="POLICY_PAGE_INVALID")
        rows = self._r._db.execute(
            "SELECT policy_id, max(revision) AS revision FROM review_policy_revision "
            "WHERE tenant_id=? AND policy_id>? AND (?=0 OR status='published') "
            "GROUP BY policy_id ORDER BY policy_id LIMIT ?",
            (tenant, after, int(published_only), limit + 1),
        ).fetchall()
        return PolicyPage(
            items=[
                self.get(r["policy_id"], context, r["revision"], published_only=published_only)
                for r in rows[:limit]
            ],
            next_cursor=rows[limit - 1]["policy_id"] if len(rows) > limit else None,
        )

    def history(self, policy_id, context, *, before=None, limit=20, published_only=True):
        tenant = self._scope(context, manage=not published_only)
        self.get(policy_id, context, published_only=published_only)
        if not 1 <= limit <= 50 or (before is not None and before < 1):
            raise ContractViolation("Policy history page invalid.", code="POLICY_PAGE_INVALID")
        rows = self._r._db.execute(
            "SELECT revision FROM review_policy_revision WHERE tenant_id=? AND policy_id=? "
            "AND (? IS NULL OR revision<?) AND (?=0 OR status='published') "
            "ORDER BY revision DESC LIMIT ?",
            (tenant, policy_id, before, before, int(published_only), limit + 1),
        ).fetchall()
        return PolicyPage(
            items=[
                self.get(policy_id, context, r["revision"], published_only=published_only)
                for r in rows[:limit]
            ],
            next_cursor=str(rows[limit - 1]["revision"]) if len(rows) > limit else None,
        )

    def operation(self, key, request_sha256, context):
        tenant = self._scope(context, manage=True)
        row = self._r._db.execute(
            "SELECT * FROM review_policy_operation WHERE tenant_id=? AND key_hash=?",
            (tenant, canonical_json_hash(key)),
        ).fetchone()
        if row is None:
            raise NotFound("Policy operation not yet committed.", code="POLICY_OPERATION_NOT_FOUND")
        if row["principal_id"] != context.principal_id or row["request_sha256"] != request_sha256:
            raise Conflict(
                "Policy operation differs from this request.", code="POLICY_OPERATION_MISMATCH"
            )
        return self.get(row["policy_id"], context, row["revision"], published_only=False)

    def _replay(self, action, body, context):
        self._scope(context, manage=True)
        digest = canonical_json_hash({"action": action, "body": body})
        try:
            return self.operation(context.idempotency_key, digest, context), digest
        except NotFound:
            return None, digest

    def _append(self, content, status, digest, context, prior=None):
        tenant = self._scope(context, manage=True)
        from cpdi_app_state.private_lists import PrivateListRepository

        PrivateListRepository(self._r).assert_policy_lists(tenant, content)
        raw = dict(
            schema_version="review-policy/1",
            tenant_id=tenant,
            policy_id=prior.policy_id if prior else self._r._guard.new_id("policy"),
            revision=prior.revision + 1 if prior else 1,
            status=status,
            content=content.model_dump(mode="json"),
            updated_by=context.principal_id,
            updated_at=utc_text(self._r._guard.now()),
            previous_sha256=prior.sha256 if prior else None,
        )
        policy = PolicyRevision.model_validate({**raw, "sha256": canonical_json_hash(raw)})
        payload = canonical_json_dumps(policy)
        if len(payload.encode()) > 65536:
            raise ContractViolation("Policy exceeds its size bound.", code="POLICY_TOO_LARGE")
        self._r._write().execute(
            "INSERT INTO review_policy_revision VALUES(?,?,?,?,?,?,?)",
            (
                tenant,
                policy.policy_id,
                policy.revision,
                policy.status,
                context.principal_id,
                policy.sha256,
                payload,
            ),
        )
        self._r._db.execute(
            "INSERT INTO review_policy_operation VALUES(?,?,?,?,?,?)",
            (
                tenant,
                canonical_json_hash(context.idempotency_key),
                context.principal_id,
                digest,
                policy.policy_id,
                policy.revision,
            ),
        )
        self._r.append_audit(
            AuditEventInput(
                event_type="review_policy." + status,
                action="policy:manage",
                resource=ResourceRef(
                    resource_type="review_policy", resource_id=policy.policy_id, tenant_id=tenant
                ),
                decision="allowed",
                reason_code="versioned_review_policy",
                metadata={
                    "revision": policy.revision,
                    "sha256": policy.sha256,
                    "previous_sha256": policy.previous_sha256,
                },
            ),
            context,
        )
        return policy

    @atomic
    def create(self, content: PolicyContent, context):
        prior, digest = self._replay("create", content.model_dump(mode="json"), context)
        return prior or self._append(content, "draft", digest, context)

    @atomic
    def draft(self, policy_id, body: UpdatePolicyDraft, context):
        replay, digest = self._replay(f"draft:{policy_id}", body.model_dump(mode="json"), context)
        if replay:
            return replay
        prior = self.get(policy_id, context, published_only=False)
        if prior.revision != body.expected_revision:
            raise Conflict("Policy changed; reopen before saving.", code="POLICY_VERSION_CONFLICT")
        return self._append(body.content, "draft", digest, context, prior)

    @atomic
    def publish(self, policy_id, body: PublishPolicy, context):
        replay, digest = self._replay(f"publish:{policy_id}", body.model_dump(mode="json"), context)
        if replay:
            return replay
        prior = self.get(policy_id, context, published_only=False)
        if prior.revision != body.expected_revision:
            raise Conflict(
                "Policy changed; reopen before publishing.", code="POLICY_VERSION_CONFLICT"
            )
        if prior.status != "draft":
            raise Conflict("Create a new draft before publishing.", code="POLICY_DRAFT_REQUIRED")
        if canonical_json_hash(prior.content) != body.content_sha256:
            raise Conflict("Preview does not match the draft.", code="POLICY_PREVIEW_MISMATCH")
        return self._append(prior.content, "published", digest, context, prior)
