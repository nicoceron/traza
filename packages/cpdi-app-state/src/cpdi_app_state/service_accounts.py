"""Scoped service-account lifecycle; token creation and verification remain in P05."""

import hashlib
import json
from datetime import timedelta
from functools import wraps
from typing import get_args

from cpdi_app_state.sqlite import utc_deadline_key, utc_text
from cpdi_contracts import (
    AuditEventInput,
    Conflict,
    ContractViolation,
    CreateApiClientRequest,
    Forbidden,
    NotFound,
    ResourceRef,
    Unauthorized,
    canonical_json_dumps,
    canonical_json_hash,
)
from cpdi_contracts.service_accounts import (
    CreateServiceAccount,
    ServiceAccountReceipt,
    ServiceAccountRecord,
    ServiceAccountSecretOnce,
    ServiceScope,
)


def _digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def _atomic(function):
    @wraps(function)
    def invoke(self, *args, **kwargs):
        db = self._r._write()
        db.execute("SAVEPOINT service_account_command")
        try:
            result = function(self, *args, **kwargs)
            db.execute("RELEASE service_account_command")
            return result
        except BaseException:
            db.execute("ROLLBACK TO service_account_command")
            db.execute("RELEASE service_account_command")
            raise

    return invoke


class ServiceAccountRepository:
    def __init__(self, repository):
        self._r = repository

    def _tenant_active(self, tenant):
        return (
            self._r._db.execute(
                "SELECT 1 FROM identity_tenant WHERE tenant_id=? AND status='active'", (tenant,)
            ).fetchone()
            is not None
        )

    def _current_manager(self, principal_id, tenant):
        principal = self._r.get_principal(principal_id)
        if not principal.active or principal.tenant_id != tenant:
            raise Forbidden("Service-account manager is not active in this organization.")
        self._r._policy.require(
            principal,
            "service_account:manage",
            ResourceRef(resource_type="workspace", resource_id=tenant, tenant_id=tenant),
        )
        if principal.principal_type == "api_client":
            if self._r._db.execute(
                "SELECT 1 FROM identity_service_account WHERE api_client_id=?", (principal_id,)
            ).fetchone():
                raise Forbidden("Managed service accounts cannot administer credentials.")
            row = self._r._db.execute(
                "SELECT active,revoked_at,expires_at FROM identity_api_client WHERE "
                "api_client_id=?",
                (principal_id,),
            ).fetchone()
            if (
                row is None
                or not row["active"]
                or row["revoked_at"]
                or (
                    row["expires_at"]
                    and utc_deadline_key(row["expires_at"])
                    <= utc_deadline_key(self._r._guard.now())
                )
            ):
                raise Forbidden("Service-account manager is not active.")
        return principal

    def _scope(self, context):
        tenant = self._r._tenant_context(context)
        if not self._tenant_active(tenant):
            raise Forbidden("Organization is not active.")
        return tenant, self._current_manager(context.principal_id, tenant)

    def _issuer_valid(self, row):
        try:
            manager = self._current_manager(row["created_by"], row["tenant_id"])
            return "*" in manager.permissions or set(json.loads(row["scopes_json"])) <= set(
                manager.permissions
            )
        except (Forbidden, Unauthorized, NotFound):
            return False

    def _credential_scope_matches(self, row):
        try:
            scopes = json.loads(row["scopes_json"])
            principal = self._r.get_principal(row["api_client_id"])
            client = self._r._db.execute(
                "SELECT tenant_id,roles_json FROM identity_api_client WHERE api_client_id=?",
                (row["api_client_id"],),
            ).fetchone()
            return (
                bool(scopes)
                and len(set(scopes)) == len(scopes)
                and set(scopes) <= set(get_args(ServiceScope))
                and principal.principal_type == "api_client"
                and principal.tenant_id == row["tenant_id"]
                and principal.roles == []
                and client is not None
                and client["tenant_id"] == row["tenant_id"]
                and json.loads(client["roles_json"]) == []
                and sorted(principal.permissions) == sorted(scopes)
            )
        except (ValueError, TypeError, Forbidden, Unauthorized, NotFound):
            return False

    def assert_credential_active(self, client_id):
        """Revalidate managed accounts; legacy clients retain their existing gate."""
        self._r._guard.check()
        row = self._r._db.execute(
            "SELECT * FROM identity_service_account WHERE api_client_id=?", (client_id,)
        ).fetchone()
        if row and (
            not self._tenant_active(row["tenant_id"])
            or not self._issuer_valid(row)
            or not self._credential_scope_matches(row)
        ):
            raise Unauthorized("Service account is inactive.", code="SERVICE_ACCOUNT_INACTIVE")

    def _record(self, row):
        now = utc_deadline_key(self._r._guard.now())
        reason = (
            "revoked"
            if not row["active"] or not row["principal_active"] or row["revoked_at"]
            else "expired"
            if utc_deadline_key(row["expires_at"]) <= now
            else "tenant_inactive"
            if not self._tenant_active(row["tenant_id"])
            else "scope_drift"
            if not self._credential_scope_matches(row)
            else "issuer_authority"
            if not self._issuer_valid(row)
            else None
        )
        return ServiceAccountRecord(
            api_client_id=row["api_client_id"],
            tenant_id=row["tenant_id"],
            display_name=row["display_name"],
            scopes=json.loads(row["scopes_json"]),
            created_by=row["created_by"],
            created_at=row["created_at"],
            expires_at=row["expires_at"],
            revoked_at=row["revoked_at"],
            active=bool(row["active"] and row["principal_active"]),
            usable=reason is None,
            blocked_reason=reason,
        )

    def get(self, client_id, context):
        tenant, _ = self._scope(context)
        row = self._r._db.execute(
            "SELECT c.*,p.active AS principal_active,s.created_by,s.scopes_json "
            "FROM identity_api_client c "
            "JOIN identity_service_account s ON s.api_client_id=c.api_client_id "
            "JOIN identity_principal p ON p.principal_id=c.api_client_id "
            "WHERE s.tenant_id=? AND s.api_client_id=?",
            (tenant, client_id),
        ).fetchone()
        if row is None:
            raise NotFound("Service account not found.")
        return self._record(row)

    def list(self, context, *, limit=50, offset=0):
        tenant, _ = self._scope(context)
        if not 1 <= limit <= 100 or not 0 <= offset <= 100_000:
            raise ContractViolation("Invalid service-account page.")
        return [
            self._record(row)
            for row in self._r._db.execute(
                "SELECT c.*,p.active AS principal_active,s.created_by,s.scopes_json "
                "FROM identity_api_client c "
                "JOIN identity_service_account s ON s.api_client_id=c.api_client_id "
                "JOIN identity_principal p ON p.principal_id=c.api_client_id "
                "WHERE s.tenant_id=? ORDER BY s.api_client_id DESC LIMIT ? OFFSET ?",
                (tenant, limit, offset),
            )
        ]

    def _operation(self, key, context):
        tenant, _ = self._scope(context)
        row = self._r._db.execute(
            "SELECT * FROM identity_service_account_operation WHERE tenant_id=? AND key_hash=?",
            (tenant, _digest(key)),
        ).fetchone()
        if row and row["principal_id"] != context.principal_id:
            raise NotFound("Service-account operation not found.")
        return row

    def operation(self, key, context):
        row = self._operation(key, context)
        if row is None:
            raise NotFound("Committed service-account operation not found.")
        return ServiceAccountReceipt(
            action=row["action"], account=self.get(row["api_client_id"], context), replayed=True
        )

    def _replay(self, action, body, context):
        self._r._context_matches(context)
        row = self._operation(context.idempotency_key, context)
        if row and (row["action"] != action or row["request_hash"] != canonical_json_hash(body)):
            raise Conflict(
                "Operation key belongs to another request.", code="SERVICE_ACCOUNT_KEY_CONFLICT"
            )
        return self.operation(context.idempotency_key, context) if row else None

    def _remember(self, action, body, account, context):
        self._r._write().execute(
            "INSERT INTO identity_service_account_operation VALUES(?,?,?,?,?,?)",
            (
                context.tenant_id,
                _digest(context.idempotency_key),
                context.principal_id,
                canonical_json_hash(body),
                action,
                account.api_client_id,
            ),
        )
        self._r.append_audit(
            AuditEventInput(
                event_type=f"service_account_{action}",
                action="service_account:manage",
                resource=ResourceRef(
                    resource_type="service_account",
                    resource_id=account.api_client_id,
                    tenant_id=context.tenant_id,
                ),
                decision="allowed",
                reason_code="scoped_service_account",
                metadata={
                    "scopes": account.scopes,
                    "expires_at": account.expires_at.isoformat(),
                    "reason": body["reason"],
                },
            ),
            context,
        )
        return ServiceAccountReceipt(action=action, account=account, replayed=False)

    @_atomic
    def create(self, body: CreateServiceAccount, context):
        body = CreateServiceAccount.model_validate(body.model_dump(mode="json"))
        tenant, manager = self._scope(context)
        replay = self._replay("create", body.model_dump(mode="json"), context)
        if replay:
            return ServiceAccountSecretOnce(receipt=replay, bearer_token=None)
        if "*" not in manager.permissions and not set(body.scopes) <= set(manager.permissions):
            raise Forbidden(
                "Selected scopes exceed the manager's permissions.", code="SERVICE_SCOPE_DENIED"
            )
        count = self._r._db.execute(
            "SELECT count(*) FROM identity_service_account s JOIN identity_api_client c "
            "ON c.api_client_id=s.api_client_id WHERE s.tenant_id=? AND c.active=1 AND "
            "cpdi_utc_deadline(c.expires_at)>cpdi_utc_deadline(?)",
            (tenant, utc_text(self._r._guard.now())),
        ).fetchone()[0]
        if count >= 50:
            raise ContractViolation(
                "Revoke unused accounts before creating more.", code="SERVICE_ACCOUNT_LIMIT"
            )
        issued = self._r.create_api_client(
            CreateApiClientRequest(
                tenant_id=tenant,
                display_name=body.display_name,
                roles=[],
                expires_at=self._r._guard.now() + timedelta(days=body.expires_in_days),
            ),
            context,
        )
        self._r._write().execute(
            "UPDATE identity_principal SET permissions_json=? WHERE principal_id=? AND tenant_id=?",
            (canonical_json_dumps(body.scopes), issued.client.api_client_id, tenant),
        )
        self._r._write().execute(
            "INSERT INTO identity_service_account VALUES(?,?,?,?,?,?)",
            (
                issued.client.api_client_id,
                tenant,
                context.principal_id,
                canonical_json_dumps(body.scopes),
                body.reason,
                utc_text(issued.client.created_at),
            ),
        )
        record = self.get(issued.client.api_client_id, context)
        receipt = self._remember("create", body.model_dump(mode="json"), record, context)
        return ServiceAccountSecretOnce(receipt=receipt, bearer_token=issued.bearer_token)

    @_atomic
    def revoke(self, client_id, reason, context):
        self._scope(context)
        body = {"api_client_id": client_id, "reason": reason}
        replay = self._replay("revoke", body, context)
        if replay:
            return replay
        self.get(client_id, context)
        self._r.revoke_api_client(client_id, context)
        return self._remember("revoke", body, self.get(client_id, context), context)
