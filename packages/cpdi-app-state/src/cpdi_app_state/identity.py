"""Tenant membership and revocable application sessions, independent of OIDC transport."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta
from functools import wraps
from typing import TYPE_CHECKING

from pydantic import SecretStr

from cpdi_app_state.policy import permissions_for_roles
from cpdi_app_state.sqlite import utc_text
from cpdi_contracts import (
    AuditEventInput,
    Conflict,
    Forbidden,
    NotFound,
    ResourceRef,
    Unauthorized,
    canonical_json_dumps,
)
from cpdi_contracts.identity import (
    CustomerSession,
    InviteMember,
    InviteRecord,
    InviteSecretOnce,
    LoginTarget,
    MemberRecord,
    OnboardOrganization,
    SessionSecretOnce,
    UpdateMember,
    VerifiedIdentity,
)

if TYPE_CHECKING:
    from cpdi_app_state.state import ApplicationRepositories


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def _atomic(command):
    @wraps(command)
    def invoke(self, *args, **kwargs):
        db = self._r._write()
        db.execute("SAVEPOINT identity_command")
        try:
            result = command(self, *args, **kwargs)
            db.execute("RELEASE identity_command")
            return result
        except BaseException:
            db.execute("ROLLBACK TO identity_command")
            db.execute("RELEASE identity_command")
            raise

    return invoke


class IdentityRepository:
    def __init__(self, repository: ApplicationRepositories) -> None:
        self._r = repository

    def _scope(self, context) -> str:
        tenant = self._r._tenant_context(context)
        self._r._require("membership:manage", "workspace", tenant, tenant)
        return tenant

    def _audit(self, object_id, event, context, **metadata):
        self._r.append_audit(
            AuditEventInput(
                event_type=event,
                action="membership:manage",
                resource=ResourceRef(
                    resource_type="identity", resource_id=object_id, tenant_id=context.tenant_id
                ),
                decision="allowed",
                reason_code="customer_identity",
                metadata=metadata,
            ),
            context,
        )

    @staticmethod
    def _invite_record(row):
        return InviteRecord.model_validate({name: row[name] for name in InviteRecord.model_fields})

    def _create_invite(self, tenant, request: InviteMember, context):
        now = self._r._guard.now()
        if self._r._db.execute(
            "SELECT 1 FROM identity_invite WHERE tenant_id=? AND email=? "
            "AND accepted_at IS NULL AND revoked_at IS NULL AND expires_at>?",
            (tenant, request.email, utc_text(now)),
        ).fetchone():
            raise Conflict(
                "An active invitation already exists; revoke it before reissuing.",
                code="INVITATION_ALREADY_PENDING",
            )
        token = secrets.token_urlsafe(32)
        invite_id = self._r._guard.new_id("invite")
        principal_id = self._r._guard.new_id("member")
        self._r._write().execute(
            "INSERT INTO identity_invite VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL)",
            (
                invite_id,
                tenant,
                principal_id,
                request.email,
                request.role,
                _hash(token),
                context.principal_id,
                utc_text(now),
                utc_text(now + timedelta(hours=request.expires_in_hours)),
            ),
        )
        self._audit(
            invite_id, "identity_invite_created", context, invited_tenant=tenant, role=request.role
        )
        row = self._r._db.execute(
            "SELECT * FROM identity_invite WHERE invite_id=?", (invite_id,)
        ).fetchone()
        return InviteSecretOnce(invite=self._invite_record(row), token=SecretStr(token))

    @_atomic
    def invite(self, request: InviteMember, context) -> InviteSecretOnce:
        return self._create_invite(self._scope(context), request, context)

    @_atomic
    def onboard(self, request: OnboardOrganization, context) -> InviteSecretOnce:
        self._r._context_matches(context)
        self._r._require("organization:create", "workspace", request.tenant_id, context.tenant_id)
        if request.administrator.role != "workspace_admin":
            raise Conflict("The first member must be a workspace administrator.")
        if request.replace_pending:
            # Recovery only before the first login, by the original operator for
            # the same recipient. Never let this path change an existing team.
            pending = self._r._db.execute(
                "SELECT i.invite_id FROM identity_invite i "
                "JOIN identity_tenant t ON t.tenant_id=i.tenant_id "
                "WHERE i.tenant_id=? AND t.status='active' AND i.created_by=? AND i.email=? "
                "AND i.role='workspace_admin' AND i.accepted_at IS NULL AND i.revoked_at IS NULL "
                "AND NOT EXISTS (SELECT 1 FROM identity_membership m "
                "WHERE m.tenant_id=i.tenant_id)",
                (request.tenant_id, context.principal_id, request.administrator.email),
            ).fetchall()
            if len(pending) != 1:
                raise Conflict("No matching first invitation.", code="ONBOARDING_NOT_PENDING")
            invite_id = pending[0]["invite_id"]
            self._r._write().execute(
                "UPDATE identity_invite SET revoked_at=? WHERE invite_id=?",
                (utc_text(self._r._guard.now()), invite_id),
            )
            self._audit(
                invite_id, "identity_invite_revoked", context, invited_tenant=request.tenant_id
            )
            return self._create_invite(request.tenant_id, request.administrator, context)
        if self._r._db.execute(
            "SELECT 1 FROM identity_tenant WHERE tenant_id=?", (request.tenant_id,)
        ).fetchone():
            raise Conflict("The organization already exists.")
        self._r._write().execute(
            "INSERT INTO identity_tenant VALUES (?, 'active', ?)",
            (request.tenant_id, utc_text(self._r._guard.now())),
        )
        return self._create_invite(request.tenant_id, request.administrator, context)

    def invites(self, context, limit=50, offset=0) -> list[InviteRecord]:
        tenant = self._scope(context)
        rows = self._r._db.execute(
            "SELECT * FROM identity_invite WHERE tenant_id=? ORDER BY created_at DESC, invite_id "
            "LIMIT ? OFFSET ?",
            (tenant, min(max(limit, 1), 100), max(offset, 0)),
        )
        return [self._invite_record(row) for row in rows]

    @_atomic
    def revoke_invite(self, invite_id, context) -> InviteRecord:
        tenant = self._scope(context)
        row = self._r._db.execute(
            "SELECT * FROM identity_invite WHERE tenant_id=? AND invite_id=?", (tenant, invite_id)
        ).fetchone()
        if row is None:
            raise NotFound("Invitation not found.")
        if row["accepted_at"]:
            raise Conflict("Revoke the accepted membership instead.")
        if not row["revoked_at"]:
            self._r._write().execute(
                "UPDATE identity_invite SET revoked_at=? WHERE invite_id=?",
                (utc_text(self._r._guard.now()), invite_id),
            )
            self._audit(invite_id, "identity_invite_revoked", context)
        return self._invite_record(
            self._r._db.execute(
                "SELECT * FROM identity_invite WHERE invite_id=?", (invite_id,)
            ).fetchone()
        )

    def signup_target(self, claims: VerifiedIdentity) -> LoginTarget:
        # One independently owned workspace per provider subject. Never infer
        # authority in an existing workspace from a matching email or domain.
        row = self._r._db.execute(
            "SELECT m.tenant_id,m.principal_id FROM identity_membership m "
            "JOIN billing_workspace b ON b.owner_id=m.principal_id "
            "WHERE m.issuer=? AND m.subject=?",
            (claims.issuer, claims.subject),
        ).fetchone()
        if row:
            return self.login_target(claims, tenant_id=row["tenant_id"])
        return LoginTarget(
            tenant_id="traza-" + secrets.token_hex(10), principal_id=self._r._guard.new_id("member")
        )

    def create_workspace(self, claims: VerifiedIdentity, context) -> None:
        tenant = self._r._tenant_context(context)
        db = self._r._write()
        if not tenant.startswith("traza-") or context.purpose_code != "customer_signup":
            raise Forbidden("Invalid enrollment.")
        if db.execute(
            "SELECT 1 FROM billing_workspace b JOIN identity_membership m "
            "ON m.principal_id=b.owner_id WHERE m.issuer=? AND m.subject=?",
            (claims.issuer, claims.subject),
        ).fetchone():
            raise Conflict("This account already has a workspace.")
        now = utc_text(self._r._guard.now())
        db.execute("INSERT INTO identity_tenant VALUES (?, 'active', ?)", (tenant, now))
        self._add_member(claims, context.principal_id, tenant, "workspace_admin", now)
        db.execute(
            "INSERT INTO billing_workspace (tenant_id,owner_id,external_id,created_at)"
            " VALUES (?,?,?,?)",
            (tenant, context.principal_id, "traza_" + secrets.token_hex(16), now),
        )
        self._audit(tenant, "workspace_registered", context)

    def billing(self, context) -> dict | None:
        tenant = self._r._tenant_context(context)
        record = self._r._db.execute(
            "SELECT b.*,m.email FROM billing_workspace b JOIN identity_membership m "
            "ON m.principal_id=b.owner_id AND m.tenant_id=b.tenant_id WHERE b.tenant_id=?",
            (tenant,),
        ).fetchone()
        return dict(record) if record else None

    def checkout(self, context, checkout_id: str | None) -> None:
        tenant = self._scope(context)
        db = self._r._write()
        now = self._r._guard.now()
        if checkout_id:
            updated = db.execute(
                "UPDATE billing_workspace SET checkout_id=? WHERE tenant_id=? AND owner_id=?",
                (checkout_id, tenant, context.principal_id),
            )
        else:
            updated = db.execute(
                "UPDATE billing_workspace SET attempt_at=? WHERE tenant_id=? AND owner_id=? "
                "AND (attempt_at IS NULL OR attempt_at<?)",
                (utc_text(now), tenant, context.principal_id, utc_text(now - timedelta(minutes=2))),
            )
        if not updated.rowcount:
            raise Conflict("A checkout is pending.", code="CHECKOUT_PENDING")

    def _add_member(self, claims, principal_id, tenant_id, role, stamp):
        db = self._r._write()
        db.execute(
            "INSERT INTO identity_principal VALUES (?, 'user', ?, ?, ?, 1, ?)",
            (
                principal_id,
                tenant_id,
                canonical_json_dumps([role]),
                canonical_json_dumps(permissions_for_roles([role])),
                stamp,
            ),
        )
        db.execute(
            "INSERT INTO identity_membership VALUES (?, ?, ?, ?, ?, ?, 1, ?)",
            (
                principal_id,
                tenant_id,
                claims.issuer,
                claims.subject,
                claims.email.casefold(),
                role,
                stamp,
            ),
        )

    def login_target(
        self,
        claims: VerifiedIdentity,
        *,
        invite_token: str | None = None,
        tenant_id: str | None = None,
    ) -> LoginTarget:
        """Read-only preparation; complete_login repeats all checks inside the write lock."""
        if invite_token:
            row = self._r._db.execute(
                "SELECT i.* FROM identity_invite i JOIN identity_tenant t "
                "ON t.tenant_id=i.tenant_id WHERE token_hash=? AND t.status='active'",
                (_hash(invite_token),),
            ).fetchone()
            if (
                row is None
                or row["revoked_at"]
                or row["accepted_at"]
                or row["expires_at"] <= utc_text(self._r._guard.now())
                or not hmac.compare_digest(row["email"].encode(), claims.email.casefold().encode())
                or (tenant_id is not None and row["tenant_id"] != tenant_id)
            ):
                raise Unauthorized(
                    "Invitation is invalid, expired or does not match this account.",
                    code="INVITATION_INVALID",
                )
            existing = self._r._db.execute(
                "SELECT 1 FROM identity_membership WHERE tenant_id=? AND issuer=? AND subject=?",
                (row["tenant_id"], claims.issuer, claims.subject),
            ).fetchone()
            if existing:
                raise Conflict("This account already belongs to this workspace.")
            return LoginTarget(
                principal_id=row["principal_id"],
                tenant_id=row["tenant_id"],
                invite_id=row["invite_id"],
            )
        rows = self._r._db.execute(
            "SELECT m.* FROM identity_membership m JOIN identity_principal p "
            "ON p.principal_id=m.principal_id JOIN identity_tenant t ON t.tenant_id=m.tenant_id "
            "WHERE m.issuer=? AND m.subject=? AND p.active=1 AND t.status='active' "
            "AND (? IS NULL OR m.tenant_id=?) LIMIT 2",
            (claims.issuer, claims.subject, tenant_id, tenant_id),
        ).fetchall()
        if not rows:
            raise Unauthorized(
                "This account has no active workspace membership.", code="MEMBERSHIP_REQUIRED"
            )
        if len(rows) != 1:
            raise Conflict("Choose the workspace to access.", code="WORKSPACE_SELECTION_REQUIRED")
        return LoginTarget(principal_id=rows[0]["principal_id"], tenant_id=rows[0]["tenant_id"])

    @_atomic
    def complete_login(
        self,
        claims: VerifiedIdentity,
        context,
        *,
        invite_token=None,
        tenant_id=None,
        lifetime_seconds=28_800,
    ) -> SessionSecretOnce:
        if not 300 <= lifetime_seconds <= 28_800:
            raise ValueError("SESSION_LIFETIME_INVALID")
        target = self.login_target(claims, invite_token=invite_token, tenant_id=tenant_id)
        self._r._context_matches(context)
        if (context.principal_id, context.tenant_id) != (target.principal_id, target.tenant_id):
            raise Forbidden("Login binding changed.", code="LOGIN_BINDING_CHANGED")
        now = self._r._guard.now()
        if target.invite_id:
            invite = self._r._db.execute(
                "SELECT * FROM identity_invite WHERE invite_id=?", (target.invite_id,)
            ).fetchone()
            role = invite["role"]
            self._add_member(claims, target.principal_id, target.tenant_id, role, utc_text(now))
            self._r._write().execute(
                "UPDATE identity_invite SET accepted_at=? WHERE invite_id=?",
                (utc_text(now), target.invite_id),
            )
            self._audit(target.invite_id, "identity_invite_accepted", context, role=role)
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        expires = now + timedelta(seconds=lifetime_seconds)
        # Keep at most five active sessions per member. Every new login gets a
        # fresh opaque identifier; no supplied browser session can be promoted.
        self._r._write().execute(
            "UPDATE identity_customer_session SET revoked_at=? WHERE principal_id=? "
            "AND revoked_at IS NULL AND token_hash NOT IN (SELECT token_hash FROM "
            "identity_customer_session WHERE principal_id=? AND revoked_at IS NULL "
            "ORDER BY created_at DESC LIMIT 4)",
            (utc_text(now), target.principal_id, target.principal_id),
        )
        self._r._write().execute(
            "INSERT INTO identity_customer_session VALUES (?, ?, ?, ?, ?, ?, NULL)",
            (
                _hash(token),
                target.principal_id,
                target.tenant_id,
                csrf,
                utc_text(now),
                utc_text(expires),
            ),
        )
        self._audit(
            target.principal_id, "identity_session_created", context, expires_at=utc_text(expires)
        )
        return SessionSecretOnce(
            principal_id=target.principal_id,
            tenant_id=target.tenant_id,
            expires_at=expires,
            token=SecretStr(token),
            csrf_token=SecretStr(csrf),
        )

    def resolve_session(self, token: str) -> CustomerSession:
        if not 40 <= len(token) <= 128:
            raise Unauthorized("Session is invalid.", code="SESSION_INVALID")
        row = self._r._db.execute(
            "SELECT s.* FROM identity_customer_session s JOIN identity_principal p "
            "ON p.principal_id=s.principal_id AND p.tenant_id=s.tenant_id "
            "JOIN identity_tenant t ON t.tenant_id=s.tenant_id "
            "WHERE token_hash=? AND s.revoked_at IS NULL AND p.active=1 AND t.status='active' "
            "AND s.expires_at>?",
            (_hash(token), utc_text(self._r._guard.now())),
        ).fetchone()
        if row is None:
            raise Unauthorized("Session is expired or revoked.", code="SESSION_INVALID")
        context = self._r._guard.context
        if context.tenant_id is not None and context.tenant_id != row["tenant_id"]:
            raise Forbidden("Session belongs to another workspace.")
        return CustomerSession(
            principal_id=row["principal_id"],
            tenant_id=row["tenant_id"],
            expires_at=row["expires_at"],
            csrf_token=SecretStr(row["csrf_token"]),
        )

    @_atomic
    def logout(self, token: str, context):
        session = self.resolve_session(token)
        self._r._context_matches(context)
        if context.principal_id != session.principal_id or context.tenant_id != session.tenant_id:
            raise Forbidden("Session belongs to another principal.")
        self._r._write().execute(
            "UPDATE identity_customer_session SET revoked_at=? WHERE token_hash=?",
            (utc_text(self._r._guard.now()), _hash(token)),
        )
        self._audit(session.principal_id, "identity_session_revoked", context)

    def members(self, context, limit=50, offset=0) -> list[MemberRecord]:
        tenant = self._scope(context)
        rows = self._r._db.execute(
            "SELECT m.*, p.active FROM identity_membership m JOIN identity_principal p "
            "ON p.principal_id=m.principal_id WHERE m.tenant_id=? "
            "ORDER BY m.joined_at,m.principal_id LIMIT ? OFFSET ?",
            (tenant, min(max(limit, 1), 100), max(offset, 0)),
        )
        return [
            MemberRecord.model_validate({name: row[name] for name in MemberRecord.model_fields})
            for row in rows
        ]

    @_atomic
    def update_member(self, principal_id: str, request: UpdateMember, context) -> MemberRecord:
        tenant = self._scope(context)
        row = self._r._db.execute(
            "SELECT m.*,p.active FROM identity_membership m JOIN identity_principal p "
            "ON p.principal_id=m.principal_id WHERE m.tenant_id=? AND m.principal_id=?",
            (tenant, principal_id),
        ).fetchone()
        if row is None:
            raise NotFound("Member not found.")
        if row["version"] != request.expected_version:
            raise Conflict("Membership changed; reload before editing.", code="MEMBERSHIP_CONFLICT")
        if (
            row["role"] == "workspace_admin"
            and row["active"]
            and (request.role != "workspace_admin" or not request.active)
        ):
            if self._r._db.execute(
                "SELECT 1 FROM billing_workspace WHERE owner_id=?", (principal_id,)
            ).fetchone():
                raise Conflict(
                    "The subscription owner must remain an administrator.",
                    code="BILLING_OWNER_REQUIRED",
                )
            count = self._r._db.execute(
                "SELECT count(*) FROM identity_membership m JOIN identity_principal p "
                "ON p.principal_id=m.principal_id WHERE m.tenant_id=? "
                "AND m.role='workspace_admin' AND p.active=1",
                (tenant,),
            ).fetchone()[0]
            if count <= 1:
                raise Conflict(
                    "Keep at least one active workspace administrator.", code="LAST_WORKSPACE_ADMIN"
                )
        self._r._write().execute(
            "UPDATE identity_principal SET roles_json=?, permissions_json=?, active=? "
            "WHERE principal_id=? AND tenant_id=?",
            (
                canonical_json_dumps([request.role]),
                canonical_json_dumps(permissions_for_roles([request.role])),
                int(request.active),
                principal_id,
                tenant,
            ),
        )
        self._r._write().execute(
            "UPDATE identity_membership SET role=?,version=version+1 WHERE principal_id=?",
            (request.role, principal_id),
        )
        self._r._write().execute(
            "UPDATE identity_customer_session SET revoked_at=? "
            "WHERE principal_id=? AND revoked_at IS NULL",
            (utc_text(self._r._guard.now()), principal_id),
        )
        self._audit(
            principal_id,
            "identity_membership_changed",
            context,
            role=request.role,
            active=request.active,
            version=request.expected_version + 1,
        )
        return MemberRecord(
            principal_id=principal_id,
            tenant_id=tenant,
            email=row["email"],
            role=request.role,
            active=request.active,
            version=row["version"] + 1,
            joined_at=datetime.fromisoformat(row["joined_at"]),
        )
