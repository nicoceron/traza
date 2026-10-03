"""Bounded system expiry of lapsed approvals through the ordinary workflow writer."""

from datetime import date
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from cpdi_contracts import canonical_json_hash
from cpdi_contracts.workflows import (
    WorkContent,
    WorkDecision,
    WorkRevision,
    WorkTask,
    decision_lapsed,
)

Identifier = Annotated[
    str, Field(min_length=1, max_length=160, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")
]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
ErrorCode = Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9_]{2,80}$")]
Count = Annotated[int, Field(ge=0, le=100)]

EXPIRY_REASON = "DECISION_EXPIRED"
_DISPOSITIONS = {"approved": "aprobada bajo política", "conditionally_approved": "condicionada"}


class ExpiryModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class DecisionExpiryRequest(ExpiryModel):
    """Signed internal callback body for one bounded pass over due approvals."""

    limit: Annotated[int, Field(ge=1, le=100)] = 100
    cursor: Annotated[str, Field(min_length=1, max_length=2048)] | None = None


class DecisionExpiryTicket(ExpiryModel):
    """The exact retained head revision whose approval lapsed."""

    tenant_id: Identifier
    case_id: Identifier
    revision: Annotated[int, Field(ge=1)]
    work_sha256: Digest
    expires_on: date


class DecisionExpiryReceipt(ExpiryModel):
    ticket: DecisionExpiryTicket
    outcome: Literal["expired", "superseded", "blocked"]
    expired_revision: Annotated[int, Field(ge=2)] | None = None
    expired_sha256: Digest | None = None
    task_id: Identifier | None = None
    error_code: ErrorCode | None = None

    @model_validator(mode="after")
    def consistent(self) -> Self:
        expired = self.outcome == "expired"
        if (
            expired != (self.expired_revision is not None)
            or expired != (self.expired_sha256 is not None)
            or expired != (self.task_id is not None)
            or (self.outcome == "blocked") != (self.error_code is not None)
            or (expired and self.expired_revision != self.ticket.revision + 1)
        ):
            raise ValueError("DECISION_EXPIRY_RECEIPT_INVALID")
        return self


class DecisionExpiryResult(ExpiryModel):
    """Counts for one callback; remaining work is reported, never hidden."""

    expired: Count
    superseded: Count
    blocked: Count
    blocked_codes: Annotated[list[ErrorCode], Field(max_length=100)]
    next_cursor: Annotated[str, Field(min_length=1, max_length=2048)] | None
    index_pending: bool

    @model_validator(mode="after")
    def bounded(self) -> Self:
        if (
            self.expired + self.superseded + self.blocked > 100
            or self.blocked_codes != sorted(set(self.blocked_codes))
            or bool(self.blocked) != bool(self.blocked_codes)
        ):
            raise ValueError("DECISION_EXPIRY_RESULT_INVALID")
        return self


def expiry_operation_key(ticket: DecisionExpiryTicket) -> str:
    """One operation per lapsed revision; a retried run replays its retained receipt."""
    return "decision-expiry:" + canonical_json_hash(ticket.model_dump(mode="json"))


def expiry_task_id(ticket: DecisionExpiryTicket) -> str:
    return (
        "decision-expiry-"
        + canonical_json_hash([ticket.case_id, ticket.revision, ticket.work_sha256])[:32]
    )


def expired_content(work: WorkRevision, ticket: DecisionExpiryTicket, today: date) -> WorkContent:
    """Record the lapse and an owned follow-up; the earlier approval stays in history."""
    decision = work.content.decision
    if (
        (work.tenant_id, work.case_id, work.revision, work.sha256)
        != (ticket.tenant_id, ticket.case_id, ticket.revision, ticket.work_sha256)
        or not decision_lapsed(decision, today)
        or decision.expires_on != ticket.expires_on
    ):
        raise ValueError("DECISION_EXPIRY_TICKET_STALE")
    expires_on = ticket.expires_on.isoformat()
    content = work.content.model_copy(deep=True)
    content.decision = WorkDecision(
        disposition="expired",
        rationale=(
            f"Vencimiento automático: la decisión {_DISPOSITIONS[decision.disposition]} de la "
            f"revisión {work.revision} venció el {expires_on}. Se requiere una nueva decisión "
            "con evidencia vigente."
        ),
        alternatives=decision.alternatives,
        conditions=decision.conditions,
        expires_on=decision.expires_on,
    )
    content.tasks.append(
        WorkTask(
            task_id=expiry_task_id(ticket),
            title=f"Registrar una nueva decisión: la anterior venció el {expires_on}",
            owner=content.owner,
            due_date=ticket.expires_on,
        )
    )
    return content
