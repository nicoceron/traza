"""Interactive screening admission and reconciliation; source checks, never prices."""

from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, Field, model_validator

from cpdi_contracts import canonical_json_hash
from cpdi_contracts.usage import Digest, Identifier, UsageAttempt, UsageModel


class ScreeningOperation(UsageModel):
    schema_version: Literal["screening-operation/1"] = "screening-operation/1"
    operation_key_sha256: Digest
    request_sha256: Digest
    case_id: Identifier
    expected_revision: Annotated[int, Field(ge=1)]
    state: Literal[
        "running", "completed", "partial", "reused", "refused", "failed", "cancelled", "interrupted"
    ]
    lease_expires_at: AwareDatetime | None
    lease_expired: bool
    work_revision: Annotated[int, Field(ge=1)] | None
    work_sha256: Digest | None
    usage: UsageAttempt | None

    @model_validator(mode="after")
    def receipt(self) -> Self:
        running = self.state == "running"
        if running != (self.usage is None) or running != (self.lease_expires_at is not None):
            raise ValueError("SCREENING_OPERATION_STATE_BINDING")
        if not running and (self.lease_expired or self.usage.outcome != self.state):
            raise ValueError("SCREENING_OPERATION_OUTCOME_BINDING")
        retained = self.state in {"completed", "partial", "reused"}
        if retained != (self.work_revision is not None) or retained != (
            self.work_sha256 is not None
        ):
            raise ValueError("SCREENING_OPERATION_WORK_BINDING")
        return self


class ReconcileScreening(UsageModel):
    request_sha256: Digest
    action: Literal["reconcile", "cancel"] = "reconcile"


def screening_request_hash(case_id, body):
    return canonical_json_hash(
        {"action": f"screening:{case_id}", "body": body.model_dump(mode="json")}
    )
