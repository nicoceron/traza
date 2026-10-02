"""Interactive and repeated work accounting, workspace budgets and credential quotas."""

from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from cpdi_contracts import canonical_json_hash

# Colombia has kept a fixed UTC-05:00 offset without daylight saving since 1993,
# so calendar-month periods are deterministic without a platform tz database.
USAGE_PERIOD_ZONE = timezone(timedelta(hours=-5), "America/Bogota")
USAGE_POLICY = (
    "Una unidad es una verificación completa y aceptada de un caso. Los reintentos de "
    "una misma unidad lógica no se cuentan dos veces; la reutilización compartida y el "
    "trabajo parcial, fallido, interrumpido, cancelado o rechazado cuentan cero unidades. "
    "Cada intento iniciado consume el límite de intentos. Las fuentes pagas están "
    "deshabilitadas. source_calls cuenta verificaciones seleccionadas con cache_status=fetched "
    "(0 a 2), no intentos HTTP ni costos monetarios."
)

Identifier = Annotated[
    str, Field(min_length=1, max_length=160, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")
]
TraceIdentifier = Annotated[
    str, Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")
]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Period = Annotated[str, Field(pattern=r"^20[0-9]{2}-(?:0[1-9]|1[0-2])$")]
Explanation = Annotated[str, Field(min_length=10, max_length=1000)]
SafeCode = Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9_]{1,119}$")]
SourceIdentity = Annotated[str, Field(min_length=1, max_length=500)]
Count = Annotated[int, Field(ge=0, le=1_000_000_000)]

UsageWorkflow = Literal["batch_refresh", "watch_refresh", "interactive_screening"]
UsageOutcome = Literal[
    "completed", "partial", "failed", "cancelled", "interrupted", "reused", "refused"
]
UsageInitiator = Literal["member", "service_account", "scheduler"]
UsageMetric = Literal["billable_units", "run_attempts"]
BudgetScope = Literal["workspace", "service_account"]
# A source check is counted once when cache_status=fetched, regardless of its
# actual transport requests/retries; this counter does not measure HTTP attempts.
MAX_SOURCE_CALLS_PER_ATTEMPT = 2


def usage_period(moment: datetime) -> str:
    """Return the Bogotá calendar month that contains an aware instant."""

    if moment.tzinfo is None:
        raise ValueError("USAGE_TIME_REQUIRES_TIMEZONE")
    return moment.astimezone(USAGE_PERIOD_ZONE).strftime("%Y-%m")


def usage_period_bounds(period: str) -> tuple[datetime, datetime]:
    """Half-open [start, end) instants of one Bogotá calendar month."""

    year, month = (int(part) for part in period.split("-"))
    start = datetime(year, month, 1, tzinfo=USAGE_PERIOD_ZONE)
    end = datetime(year + (month == 12), month % 12 + 1, 1, tzinfo=USAGE_PERIOD_ZONE)
    return start, end


def budget_identifier(scope: str, metric: str, credential_id: str | None) -> str:
    return f"budget:{scope}:{credential_id or 'workspace'}:{metric}"


class UsageModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class UsageRefusal(UsageModel):
    """Why a run was not admitted; recorded before any source call is made."""

    code: Literal["USAGE_BUDGET_EXHAUSTED"] = "USAGE_BUDGET_EXHAUSTED"
    budget_id: Identifier
    scope: BudgetScope
    credential_id: Identifier | None
    metric: UsageMetric
    period: Period
    limit: Count
    consumed: Count
    reserved: Count
    required: Annotated[int, Field(ge=1, le=100)]


class UsageAttempt(UsageModel):
    """One immutable run attempt; at most one attempt per logical unit is billable."""

    schema_version: Literal["usage-attempt/1"] = "usage-attempt/1"
    attempt_id: Identifier
    tenant_id: Identifier
    logical_key: Annotated[str, Field(min_length=1, max_length=300)]
    attempt_number: Annotated[int, Field(ge=1, le=10_000)]
    workflow: UsageWorkflow
    resource_id: Identifier
    case_id: Identifier
    case_revision: Annotated[int, Field(ge=1)] | None
    outcome: UsageOutcome
    units: Annotated[int, Field(ge=0, le=1)]
    already_billed: bool
    source_calls: (
        Annotated[
            int,
            Field(
                ge=0,
                le=MAX_SOURCE_CALLS_PER_ATTEMPT,
                description="Fetched selected source checks; not HTTP attempts or monetary cost.",
            ),
        ]
        | None
    )
    sources: Annotated[list[SourceIdentity], Field(max_length=20)]
    principal_id: Identifier
    initiator: UsageInitiator
    credential_id: Identifier | None
    trace_id: TraceIdentifier
    error_code: SafeCode | None
    refusal: UsageRefusal | None
    period: Period
    occurred_at: AwareDatetime
    sha256: Digest

    @model_validator(mode="after")
    def accounting(self) -> Self:
        if self.units and (self.outcome != "completed" or self.already_billed):
            raise ValueError("USAGE_UNIT_REQUIRES_FIRST_COMPLETION")
        if self.outcome == "completed" and not self.already_billed and not self.units:
            raise ValueError("USAGE_COMPLETION_MUST_BILL_ONCE")
        if self.already_billed and self.outcome != "completed":
            raise ValueError("USAGE_ALREADY_BILLED_BINDING")
        if (self.outcome == "refused") != (self.refusal is not None):
            raise ValueError("USAGE_REFUSAL_BINDING")
        if self.outcome in {"completed", "partial", "reused", "refused"} and (
            self.source_calls is None
        ):
            raise ValueError("USAGE_KNOWN_CALLS_REQUIRED")
        if self.outcome in {"failed", "cancelled", "interrupted"} and self.source_calls is not None:
            # A failed or abandoned attempt cannot prove how many calls it made.
            raise ValueError("USAGE_UNKNOWN_CALLS_REQUIRED")
        if self.outcome == "refused" and self.source_calls:
            raise ValueError("USAGE_REFUSAL_BEFORE_SOURCE")
        # A scheduled run owned by a service account stays attributed to that credential.
        if (self.initiator == "service_account" and self.credential_id is None) or (
            self.initiator == "member" and self.credential_id is not None
        ):
            raise ValueError("USAGE_CREDENTIAL_BINDING")
        if usage_period(self.occurred_at) != self.period:
            raise ValueError("USAGE_PERIOD_BINDING")
        if canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256:
            raise ValueError("USAGE_ATTEMPT_HASH_MISMATCH")
        return self


class SetUsageBudget(UsageModel):
    """A null limit retires the budget; zero blocks every new run in its scope."""

    expected_revision: Annotated[int, Field(ge=1)] | None = None
    scope: BudgetScope
    credential_id: Identifier | None = None
    metric: UsageMetric
    limit: Annotated[int, Field(ge=0, le=1_000_000)] | None
    reason: Explanation

    @model_validator(mode="after")
    def credential_scope(self) -> Self:
        if (self.scope == "service_account") != (self.credential_id is not None):
            raise ValueError("USAGE_BUDGET_CREDENTIAL_SCOPE")
        return self


class UsageBudgetRevision(UsageModel):
    schema_version: Literal["usage-budget/1"] = "usage-budget/1"
    budget_id: Identifier
    tenant_id: Identifier
    revision: Annotated[int, Field(ge=1)]
    scope: BudgetScope
    credential_id: Identifier | None
    metric: UsageMetric
    period: Literal["calendar_month"] = "calendar_month"
    limit: Annotated[int, Field(ge=0, le=1_000_000)] | None
    reason: Explanation
    updated_by: Identifier
    updated_at: AwareDatetime
    previous_sha256: Digest | None
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if self.budget_id != budget_identifier(self.scope, self.metric, self.credential_id):
            raise ValueError("USAGE_BUDGET_IDENTITY")
        if (self.revision == 1) != (self.previous_sha256 is None):
            raise ValueError("USAGE_BUDGET_CHAIN")
        if canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256:
            raise ValueError("USAGE_BUDGET_HASH_MISMATCH")
        return self


class UsageBudgetStatus(UsageModel):
    budget: UsageBudgetRevision
    period: Period
    consumed: Count
    reserved: Count
    remaining: Count | None
    state: Literal["within_budget", "exhausted", "no_limit"]


class UsageBudgetPage(UsageModel):
    items: Annotated[list[UsageBudgetRevision], Field(max_length=50)]
    next_cursor: str | None


class UsageBreakdown(UsageModel):
    """Counts for one grouping key; calls of failed or abandoned attempts stay unknown.

    Call totals are recorded per attempt, so a per-source row leaves them null rather
    than attributing an attempt's calls to each of its sources.
    """

    key: Annotated[str, Field(min_length=1, max_length=500)]
    attempts: Count
    units: Count
    retries: Count
    completed: Count
    partial: Count
    failed: Count
    cancelled: Count
    interrupted: Count
    reused: Count
    refused: Count
    known_source_calls: Count | None
    unknown_source_call_attempts: Count | None


class UsagePricing(UsageModel):
    configured: Literal[False] = False
    statement: str = (
        "No hay precio configurado por un operador; el consumo se informa solo en unidades."
    )


class UsageSummary(UsageModel):
    schema_version: Literal["usage-summary/1"] = "usage-summary/1"
    tenant_id: Identifier
    period: Period
    timezone: Literal["America/Bogota"] = "America/Bogota"
    starts_at: AwareDatetime
    ends_at: AwareDatetime
    generated_at: AwareDatetime
    totals: UsageBreakdown
    by_workflow: Annotated[list[UsageBreakdown], Field(max_length=10)]
    by_source: Annotated[list[UsageBreakdown], Field(max_length=200)]
    by_initiator: Annotated[list[UsageBreakdown], Field(max_length=200)]
    by_initiator_truncated: bool
    budgets: Annotated[list[UsageBudgetStatus], Field(max_length=200)]
    expired_reservations: Count
    pricing: UsagePricing = UsagePricing()
    policy: str = USAGE_POLICY


class UsageAttemptPage(UsageModel):
    items: Annotated[list[UsageAttempt], Field(max_length=100)]
    next_cursor: str | None


class UsageAdmission(UsageModel):
    """Read-only preview for the caller; every run re-checks atomically when it starts."""

    period: Period
    units: Annotated[int, Field(ge=1, le=100)]
    admitted: bool
    refusal: UsageRefusal | None
    budgets: Annotated[list[UsageBudgetStatus], Field(max_length=10)]

    @model_validator(mode="after")
    def decision(self) -> Self:
        if self.admitted == (self.refusal is not None):
            raise ValueError("USAGE_ADMISSION_BINDING")
        return self
