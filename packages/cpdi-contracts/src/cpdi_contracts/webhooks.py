"""Thin durable customer webhook contracts; secrets never belong in public records."""

from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, SecretStr


class HookModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


WebhookEventType = Literal["case.revision.changed", "watch.change.detected"]


class CreateWebhook(HookModel):
    case_id: str = Field(min_length=1, max_length=160)
    endpoint_key: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    title: str = Field(min_length=1, max_length=160)
    acknowledged: Literal[True]
    event_type: WebhookEventType = "case.revision.changed"


class WebhookSubscription(HookModel):
    subscription_id: str
    tenant_id: str
    case_id: str
    endpoint_key: str
    title: str
    created_by: str
    created_at: AwareDatetime
    revoked_at: AwareDatetime | None = None
    event_type: WebhookEventType = "case.revision.changed"


class WebhookSecretOnce(HookModel):
    subscription: WebhookSubscription
    signing_secret: SecretStr


class HookReason(HookModel):
    reason: str = Field(min_length=10, max_length=1000)


class WebhookChange(HookModel):
    case_id: str
    watch_id: str
    change_id: str
    version: int = Field(ge=1)
    change_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    history_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    reason: Literal["detected", "recurred"]
    before_revision: int = Field(ge=1)
    after_revision: int = Field(ge=1)


class WebhookDelivery(HookModel):
    delivery_id: str
    subscription_id: str
    tenant_id: str
    case_id: str
    event_id: str
    revision: int
    payload_sha256: str
    event_type: WebhookEventType = "case.revision.changed"
    change: WebhookChange | None = None
    state: Literal["pending", "sending", "delivered", "dead", "cancelled"]
    attempts: int
    redrives: int
    next_attempt_at: AwareDatetime
    last_error: str | None = None
    last_http_status: int | None = None
    delivered_at: AwareDatetime | None = None


class HookAttempt(HookModel):
    attempt: int
    started_at: AwareDatetime
    completed_at: AwareDatetime | None = None
    outcome: Literal["sending", "accepted", "rejected", "unknown", "cancelled"]
    http_status: int | None = None
    error_code: str | None = None
    response_sha256: str | None = None


class HookTicket(HookModel):
    delivery_id: str = Field(pattern=r"^delivery_[A-Za-z0-9-]{8,64}$")
    attempt: int = Field(ge=1, le=15)


class HookPoll(HookModel):
    cursor: str = Field(default="", max_length=160)
    limit: int = Field(default=10, ge=1, le=10)


class HookTicketPage(HookModel):
    next_cursor: str = ""
    items: list[HookTicket] = Field(max_length=10)


class HookReceipt(HookModel):
    delivery_id: str
    state: Literal["pending", "sending", "delivered", "dead", "cancelled"]


class HookClaim(HookModel):
    delivery_id: str
    subscription_id: str
    tenant_id: str
    case_id: str
    attempt: int
    lease_token: str
    event_id: str
    endpoint_key: str
    endpoint_url: str
    sealed_secret: SecretStr
    payload: str


class HookOutcome(HookModel):
    accepted: bool
    retryable: bool
    http_status: int | None = Field(default=None, ge=100, le=599)
    error_code: str | None = None
    response_sha256: str | None = None


class WebhookEndpoint(HookModel):
    key: str
    host: str


class WebhookConfiguration(HookModel):
    configured: bool
    endpoints: list[WebhookEndpoint] = Field(max_length=100)
