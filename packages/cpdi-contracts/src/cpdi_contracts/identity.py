"""Customer identity commands; external identity claims never assign authorization."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

MemberRole = Literal["workspace_admin", "analyst", "reviewer", "viewer"]


class IdentityModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class InviteMember(IdentityModel):
    email: str = Field(min_length=3, max_length=254)
    role: MemberRole = "viewer"
    expires_in_hours: int = Field(default=72, ge=1, le=168)

    @field_validator("email")
    @classmethod
    def email_address(cls, value: str) -> str:
        if value.count("@") != 1 or any(c.isspace() for c in value):
            raise ValueError("EMAIL_INVALID")
        local, domain = value.rsplit("@", 1)
        if not local or "." not in domain or not all(domain.split(".")):
            raise ValueError("EMAIL_INVALID")
        return value.casefold()


class InviteRecord(IdentityModel):
    invite_id: str
    tenant_id: str
    email: str
    role: MemberRole
    created_by: str
    created_at: datetime
    expires_at: datetime
    accepted_at: datetime | None = None
    revoked_at: datetime | None = None


class InviteSecretOnce(IdentityModel):
    invite: InviteRecord
    # Never persisted in plaintext; the route explicitly serializes it once.
    token: SecretStr


class MemberRecord(IdentityModel):
    principal_id: str
    tenant_id: str
    email: str
    role: MemberRole
    active: bool
    version: int
    joined_at: datetime


class UpdateMember(IdentityModel):
    role: MemberRole
    active: bool
    expected_version: int = Field(ge=1)


class OnboardOrganization(IdentityModel):
    tenant_id: str = Field(pattern=r"^[a-z][a-z0-9-]{2,62}$")
    administrator: InviteMember
    replace_pending: bool = Field(default=False, strict=True)


class StartLogin(IdentityModel):
    signup: bool = Field(default=False, strict=True)
    invite_token: SecretStr | None = Field(default=None, min_length=40, max_length=128)
    tenant_id: str | None = Field(default=None, max_length=128)

    @field_validator("invite_token")
    @classmethod
    def invitation_token(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and any(
            character not in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-"
            for character in value.get_secret_value()
        ):
            raise ValueError("INVITATION_TOKEN_INVALID")
        return value


class VerifiedIdentity(IdentityModel):
    """Internal value populated only after Authlib validates the ID token."""

    issuer: str = Field(min_length=1, max_length=2048)
    subject: str = Field(min_length=1, max_length=255)
    email: str = Field(min_length=3, max_length=254)
    email_verified: Literal[True]


class LoginTarget(IdentityModel):
    principal_id: str
    tenant_id: str
    invite_id: str | None = None


class CustomerSession(IdentityModel):
    principal_id: str
    tenant_id: str
    expires_at: datetime
    csrf_token: SecretStr


class SessionSecretOnce(CustomerSession):
    token: SecretStr
