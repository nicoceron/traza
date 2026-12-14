"""Framework-independent R1 role and authorization policy."""

from __future__ import annotations

from types import MappingProxyType

from cpdi_contracts import AuthorizationDecision, Forbidden, Principal, ResourceRef

_ROLE_PERMISSIONS = {
    "platform_admin": {"*"},
    "organization_provisioner": {"organization:create"},
    "data_steward": {
        "audit:read",
        "catalog:read",
        "catalog:write",
        "entity:read",
        "geography:read",
        "metric:run",
        "metric:execute",
        "quality:review",
        "query:run",
        "query:execute",
        "search:read",
        "source:operate",
        "semantics:review",
        "support:write",
    },
    "analyst": {
        "agent:read",
        "agent:run",
        "case:create",
        "case:read",
        "case:write",
        "catalog:read",
        "entity:read",
        "geography:read",
        "investigation:read",
        "investigation:run",
        "kyb:request",
        "metric:run",
        "metric:execute",
        "private_list:screen",
        "query:run",
        "query:execute",
        "report:create",
        "report:read",
        "search:read",
        "support:write",
        "usage:read",
    },
    "reviewer": {
        "audit:read",
        "case:read",
        "case:write",
        "case:review",
        "identity:review",
        "case:lifecycle",
        "catalog:read",
        "entity:read",
        "geography:read",
        "investigation:read",
        "kyb:request",
        "metric:run",
        "metric:execute",
        "private_list:read",
        "private_list:screen",
        "quality:review",
        "report:read",
        "report:review",
        "report:share",
        "search:read",
        "support:write",
        "usage:read",
    },
    "viewer": {
        "agent:read",
        "case:read",
        "catalog:read",
        "entity:read",
        "geography:read",
        "investigation:read",
        "metric:run",
        "metric:execute",
        "report:read",
        "search:read",
        "support:write",
    },
    "api_client": {
        "agent:read",
        "agent:run",
        "catalog:read",
        "entity:read",
        "geography:read",
        "metric:run",
        "query:run",
        "query:execute",
        "report:create",
        "report:read",
        "search:read",
    },
    "internal_service": {
        "audit:append",
        "internal:agent_callback",
        "internal:report_callback",
        "internal:report_sensor",
        "internal:repeat_scheduler",
        "internal:webhook_dispatch",
        "internal:review_queue_backfill",
        "internal:investigation_executor",
        "internal:draft_purge",
        "internal:decision_expiry",
        "internal:document_processing",
        "query:run",
        "query:execute",
    },
}

_ROLE_PERMISSIONS["workspace_admin"] = _ROLE_PERMISSIONS["analyst"] | {
    "membership:manage",
    "policy:manage",
    "service_account:manage",
    "api_client:create",
    "api_client:revoke",
    "identity:review",
    "webhook:manage",
    "case:lifecycle",
    "report:share",
    "private_list:manage",
    "private_list:read",
    "usage:manage",
    "kyb:template",
}

ROLE_PERMISSIONS = MappingProxyType(
    {role: frozenset(permissions) for role, permissions in _ROLE_PERMISSIONS.items()}
)


def permissions_for_roles(roles: list[str]) -> list[str]:
    unknown = sorted(set(roles) - set(ROLE_PERMISSIONS))
    if unknown:
        raise Forbidden(
            "One or more roles are not recognized.",
            code="ROLE_NOT_ALLOWED",
            details={"roles": unknown},
        )
    permissions: set[str] = set()
    for role in roles:
        permissions.update(ROLE_PERMISSIONS[role])
    return sorted(permissions)


class R1AuthorizationService:
    """Pure authorization policy; it has no FastAPI or database dependency."""

    policy_version = "r1"

    def authorize(
        self,
        principal: Principal,
        action: str,
        resource: ResourceRef,
    ) -> AuthorizationDecision:
        if not principal.active:
            reason = "PRINCIPAL_INACTIVE"
            allowed = False
        elif (
            resource.tenant_id is not None
            and principal.tenant_id is not None
            and resource.tenant_id != principal.tenant_id
        ):
            reason = "TENANT_SCOPE_MISMATCH"
            allowed = False
        elif "*" in principal.permissions or action in principal.permissions:
            reason = "ROLE_PERMISSION_GRANTED"
            allowed = True
        else:
            reason = "PERMISSION_DENIED"
            allowed = False
        return AuthorizationDecision(
            allowed=allowed,
            action=action,
            resource=resource,
            reason_code=reason,
            policy_version=self.policy_version,
        )

    def require(self, principal: Principal, action: str, resource: ResourceRef) -> None:
        decision = self.authorize(principal, action, resource)
        if not decision.allowed:
            raise Forbidden(
                "The principal is not authorized for this operation.",
                code=decision.reason_code,
            )


__all__ = ["ROLE_PERMISSIONS", "R1AuthorizationService", "permissions_for_roles"]
