"""Authentication, authorization, request context, and callback signatures."""

import hashlib
import hmac
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, Header, Request
from fastapi.security import APIKeyCookie, HTTPAuthorizationCredentials, HTTPBearer
from pydantic import SecretStr

from cpdi_contracts import (
    AgentContext,
    ContractViolation,
    MutationContext,
    Principal,
    ReadContext,
    ResourceRef,
    TraceId,
    Unauthorized,
)

_SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_bearer = HTTPBearer(auto_error=False, scheme_name="BearerAuth")
_customer_cookie = APIKeyCookie(
    name="__Host-cpdi-session", auto_error=False, scheme_name="CustomerSession"
)


def safe_identifier(value: str | None, fallback: str) -> str:
    candidate = (value or "").strip()
    return candidate if _SAFE_ID.fullmatch(candidate) else fallback


@dataclass(frozen=True, slots=True)
class RequestIdentity:
    request_id: str
    trace_id: str


def request_identity(request: Request) -> RequestIdentity:
    return RequestIdentity(request_id=request.state.request_id, trace_id=request.state.trace_id)


def _anonymous_context(request: Request) -> ReadContext:
    return ReadContext(trace_id=TraceId(request.state.trace_id))


class ApiSecurity:
    def __init__(self, application_state: Any) -> None:
        self._state = application_state

    def principal_dependency(self):
        def resolve(
            request: Request,
            credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
            customer_cookie: Annotated[str | None, Depends(_customer_cookie)],
        ) -> Principal:
            if credentials is None or credentials.scheme.casefold() != "bearer":
                if customer_cookie:
                    from cpdi_api.identity_routes import resolve_customer_session

                    principal = resolve_customer_session(request, self._state)
                else:
                    raise Unauthorized("A bearer token is required.", code="BEARER_REQUIRED")
            else:
                with self._state.read(_anonymous_context(request)) as session:
                    principal = session.principals.resolve_bearer(
                        SecretStr(credentials.credentials)
                    )
            from cpdi_api.commerce import require_subscription

            require_subscription(request, self._state, self.read_context(request, principal))
            # Kept on the request only to attribute bounded support failure receipts.
            request.state.cpdi_principal = principal
            return principal

        return resolve

    def require(self, action: str, *, resource_type: str):
        resolve = self.principal_dependency()

        def authorize(
            request: Request, principal: Annotated[Principal, Depends(resolve)]
        ) -> Principal:
            resource = ResourceRef(
                resource_type=resource_type,
                resource_id=request.path_params.get(
                    next(iter(request.path_params), ""), "collection"
                )
                or "collection",
                tenant_id=principal.tenant_id,
            )
            with self._state.read(self.read_context(request, principal)) as session:
                session.authorization.require(principal, action, resource)
            return principal

        return authorize

    @staticmethod
    def read_context(
        request: Request,
        principal: Principal,
        *,
        purpose_code: str | None = None,
        as_of: Any = None,
    ) -> ReadContext:
        purpose = purpose_code or request.headers.get("x-purpose-code") or "public_data_analysis"
        return ReadContext(
            trace_id=TraceId(request.state.trace_id),
            principal_id=principal.principal_id,
            tenant_id=principal.tenant_id,
            roles=list(principal.roles),
            purpose_code=purpose,
            as_of=as_of,
        )

    @staticmethod
    def mutation_context(
        request: Request,
        principal: Principal,
        idempotency_key: str,
        *,
        purpose_code: str | None = None,
    ) -> MutationContext:
        purpose = purpose_code or request.headers.get("x-purpose-code") or "public_data_analysis"
        return MutationContext(
            trace_id=TraceId(request.state.trace_id),
            principal_id=principal.principal_id,
            tenant_id=principal.tenant_id,
            purpose_code=purpose,
            idempotency_key=idempotency_key,
        )

    @staticmethod
    def agent_context(
        request: Request,
        principal: Principal,
        agent_run_id: str,
        purpose_code: str,
        locale: str,
        *,
        max_tool_calls: int,
        max_query_rows: int,
    ) -> AgentContext:
        return AgentContext(
            agent_run_id=agent_run_id,
            principal_id=principal.principal_id,
            tenant_id=principal.tenant_id,
            roles=principal.roles,
            purpose_code=purpose_code,
            locale=locale,
            max_tool_calls=max_tool_calls,
            max_query_rows=max_query_rows,
        )


def require_idempotency(
    value: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> str:
    if (
        value is None
        # MutationContext requires at least eight characters; reject shorter keys
        # here as a client error instead of failing later with a server error.
        or not (8 <= len(value.strip()) <= 128)
        or not _SAFE_ID.fullmatch(value.strip())
    ):
        raise ContractViolation(
            "A valid Idempotency-Key header is required.", code="IDEMPOTENCY_KEY_REQUIRED"
        )
    return value.strip()


class CallbackSigner:
    """Canonical HMAC-SHA256 signing for the private listener."""

    def __init__(self, secret: bytes) -> None:
        if len(secret) < 32:
            raise ValueError("CALLBACK_SECRET_TOO_SHORT")
        self._secret = bytes(secret)

    @classmethod
    def from_file(cls, path: Path) -> "CallbackSigner":
        secret = Path(path).read_bytes().strip()
        return cls(secret)

    @staticmethod
    def message(run_id: str, method: str, path: str, body: bytes) -> bytes:
        return b"\n".join((run_id.encode(), method.upper().encode(), path.encode(), body))

    def sign(self, run_id: str, method: str, path: str, body: bytes) -> str:
        digest = hmac.new(
            self._secret, self.message(run_id, method, path, body), hashlib.sha256
        ).hexdigest()
        return f"v1={digest}"

    def verify(self, signature: str, run_id: str, method: str, path: str, body: bytes) -> None:
        expected = self.sign(run_id, method, path, body)
        if not hmac.compare_digest(signature, expected):
            raise Unauthorized(
                "The internal callback signature is invalid.", code="SIGNATURE_INVALID"
            )


def internal_read_context(request: Request, run_id: str, purpose_code: str) -> ReadContext:
    return ReadContext(
        trace_id=TraceId(request.state.trace_id),
        principal_id="dagster-callback",
        tenant_id=None,
        purpose_code=purpose_code,
    )


__all__ = [
    "ApiSecurity",
    "CallbackSigner",
    "RequestIdentity",
    "internal_read_context",
    "request_identity",
    "require_idempotency",
    "safe_identifier",
]
