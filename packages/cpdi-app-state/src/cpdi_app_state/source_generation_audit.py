"""Current P05 authority fence and recoverable projection of authoritative P04 receipts."""

from cpdi_app_state.source_operations import SourceOperationRepository, _atomic
from cpdi_contracts import (
    AuditEventInput,
    Conflict,
    Forbidden,
    IntegrityFailure,
    ResourceRef,
    canonical_json_dumps,
    canonical_json_hash,
)
from cpdi_contracts.source_generations import GenerationPromotionReceipt

PROJECTION = "supersoc-company-directory/1"


class SourceGenerationAuditRepository:
    def __init__(self, repository):
        self._r = repository
        self._operations = SourceOperationRepository(repository)

    def authorize(self, context):
        return self._operations._scope(context, "source:operate")

    def authority(self, context, meaning_sha256):
        """Invoke inside an app write transaction to fence concurrent revocation/review."""
        tenant = self.authorize(context)
        serving = self._operations.serving_state("company_directory")
        decision = self._operations.meaning_decisions(context, "source:operate").get(PROJECTION)
        if serving.state != "active":
            raise Conflict("Directory serving is blocked.", code="SOURCE_GENERATION_BLOCKED")
        if (
            decision is None
            or decision.decision != "approve"
            or decision.contract_sha256 != meaning_sha256
            or "company_directory" not in decision.affected_capabilities
        ):
            raise Conflict(
                "Approve the exact directory meaning contract first.",
                code="SOURCE_GENERATION_MEANING_REQUIRED",
            )
        return canonical_json_hash(
            {
                "tenant_id": str(tenant),
                "principal_id": str(context.principal_id),
                "serving": serving.model_dump(mode="json"),
                "meaning_decision_sha256": decision.sha256,
            }
        )

    @_atomic
    def project(self, receipt, context):
        """Never promotes. Replay appends no second audit event after an uncertain reply."""
        self.authorize(context)
        receipt = GenerationPromotionReceipt.model_validate(receipt.model_dump(mode="json"))
        if (receipt.tenant_id, receipt.actor_id) != (
            str(context.tenant_id),
            str(context.principal_id),
        ):
            raise Forbidden("Promotion actor differs.", code="SOURCE_PROMOTION_ACTOR_MISMATCH")
        row = self._r._db.execute(
            "SELECT * FROM source_generation_audit WHERE catalog_receipt_sha256=?",
            (receipt.sha256,),
        ).fetchone()
        payload = canonical_json_dumps(receipt)
        if row:
            if row["payload_json"] != payload or (row["tenant_id"], row["principal_id"]) != (
                receipt.tenant_id,
                receipt.actor_id,
            ):
                raise IntegrityFailure("Audit projection differs.", code="SOURCE_AUDIT_INVALID")
            return row["audit_event_id"]
        event = self._r.append_audit(
            AuditEventInput(
                event_type="source_generation_promoted",
                action="source:operate",
                resource=ResourceRef(
                    resource_type="source_capability",
                    resource_id="company_directory",
                    tenant_id=receipt.tenant_id,
                ),
                decision="allowed",
                reason_code="catalog_authoritative_promotion",
                metadata={
                    "catalog_receipt_sha256": receipt.sha256,
                    "generation_id": receipt.generation_id,
                    "version": receipt.version,
                    "action": receipt.action,
                    "authority_sha256": receipt.authority_sha256,
                },
            ),
            context,
        )
        self._r._write().execute(
            "INSERT INTO source_generation_audit VALUES(?,?,?,?,?)",
            (receipt.sha256, receipt.tenant_id, receipt.actor_id, event.audit_event_id, payload),
        )
        return event.audit_event_id
