"""Customer service accounts reuse the P05 bearer engine with explicit scopes."""

from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, SecretStr, model_validator

ServiceScope = Literal[
    "catalog:read",
    "entity:read",
    "geography:read",
    "search:read",
    "case:read",
    "case:create",
    "case:write",
    "report:read",
    "report:create",
]


class ServiceAccountModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class CreateServiceAccount(ServiceAccountModel):
    display_name: str = Field(min_length=3, max_length=160)
    scopes: list[ServiceScope] = Field(min_length=1, max_length=9)
    expires_in_days: int = Field(default=30, ge=1, le=90)
    reason: str = Field(min_length=10, max_length=1000)

    @model_validator(mode="after")
    def prerequisites(self):
        if len(set(self.scopes)) != len(self.scopes):
            raise ValueError("SERVICE_SCOPE_DUPLICATE")
        scopes = set(self.scopes)
        if (
            scopes & {"case:create", "case:write", "report:read", "report:create"}
            and "case:read" not in scopes
        ):
            raise ValueError("SERVICE_CASE_READ_REQUIRED")
        if "report:create" in scopes and "report:read" not in scopes:
            raise ValueError("SERVICE_REPORT_READ_REQUIRED")
        self.scopes = sorted(self.scopes)
        return self


class RevokeServiceAccount(ServiceAccountModel):
    reason: str = Field(min_length=10, max_length=1000)


class ServiceAccountRecord(ServiceAccountModel):
    api_client_id: str
    tenant_id: str
    display_name: str
    scopes: list[ServiceScope]
    created_by: str
    created_at: AwareDatetime
    expires_at: AwareDatetime
    revoked_at: AwareDatetime | None
    active: bool
    usable: bool
    blocked_reason: (
        Literal["revoked", "expired", "issuer_authority", "tenant_inactive", "scope_drift"] | None
    )


class ServiceAccountReceipt(ServiceAccountModel):
    action: Literal["create", "revoke"]
    account: ServiceAccountRecord
    replayed: bool


class ServiceAccountSecretOnce(ServiceAccountModel):
    receipt: ServiceAccountReceipt
    bearer_token: SecretStr | None
