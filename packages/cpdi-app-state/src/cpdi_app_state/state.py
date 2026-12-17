"""Tenant-safe application repositories backed exclusively by app.sqlite."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import stat
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from pwdlib import PasswordHash
from pydantic import SecretStr

from cpdi_app_state.bearer_proofs import BearerProofCache
from cpdi_app_state.opportunities import OpportunityCases
from cpdi_app_state.policy import ROLE_PERMISSIONS, R1AuthorizationService, permissions_for_roles
from cpdi_app_state.report_retention import ReportRetentionRepository
from cpdi_app_state.sqlite import (
    ApplicationDatabase,
    cursor_decode,
    cursor_encode,
    dump_model,
    ensure_version,
    hash_ref,
    load_model,
    parse_json,
    require_row,
    utc_deadline_key,
    utc_text,
)
from cpdi_contracts import (
    AddCaseNoteRequest,
    AddCaseSubjectRequest,
    AgentRunId,
    AgentRunResult,
    AgentRunState,
    ApiClientRecord,
    ApiClientSecretOnce,
    AuditChainResult,
    AuditEvent,
    AuditEventInput,
    AuthorizationDecision,
    CaseDetail,
    CaseFilters,
    CaseNote,
    CaseSubject,
    CaseSummary,
    Conflict,
    ContractViolation,
    CreateAgentRunRequest,
    CreateApiClientRequest,
    CreateCaseRequest,
    CursorPage,
    CursorPageRequest,
    DependencyUnavailable,
    Forbidden,
    IntegrityCheckResult,
    IntegrityFailure,
    MigrationSummary,
    MutationContext,
    Principal,
    ReadContext,
    RecordedToolCall,
    ReportId,
    ReportRequest,
    ReportRequestState,
    ReportResult,
    ResourceRef,
    Unauthorized,
    UpdateCaseRequest,
    canonical_json_dumps,
)
from cpdi_contracts.opportunities import (
    BuyerSnapshot,
    OpportunityCaseEvidence,
    SaveOpportunityRequest,
)

type ApplicationContext = ReadContext | MutationContext
type TokenFactory = Callable[[], str]


def _load_report_state(value: str) -> ReportRequestState:
    """Load the public state DTO while retaining the private request envelope."""

    payload = parse_json(value)
    if not isinstance(payload, dict):
        raise ValueError("REPORT_STATE_PAYLOAD_INVALID")
    payload.pop("_request", None)
    return ReportRequestState.model_validate(payload)


@dataclass
class _SessionGuard:
    connection: sqlite3.Connection
    writable: bool
    context: ApplicationContext
    clock: Any
    id_factory: Any
    password_hash: PasswordHash
    bearer_proofs: BearerProofCache
    pepper_file: Path
    token_factory: TokenFactory
    production: bool
    active: bool = True

    def check(self) -> None:
        if not self.active:
            raise ContractViolation("The application session is closed.", code="SESSION_CLOSED")

    def require_write(self) -> None:
        self.check()
        if not self.writable:
            raise ContractViolation(
                "A read session cannot mutate application state.",
                code="READ_SESSION_MUTATION",
            )

    def now(self) -> datetime:
        value = self.clock.now_utc()
        utc_text(value)
        return value

    def new_id(self, prefix: str) -> str:
        return f"{prefix}_{self.id_factory.new_uuid()}"

    def pepper(self) -> bytes:
        try:
            mode = stat.S_IMODE(self.pepper_file.stat().st_mode)
            value = self.pepper_file.read_bytes()
        except OSError:
            raise IntegrityFailure(
                "The application token pepper is unavailable.",
                code="TOKEN_PEPPER_UNAVAILABLE",
            ) from None
        if len(value) < 32:
            raise IntegrityFailure(
                "The application token pepper is too short.",
                code="TOKEN_PEPPER_WEAK",
            )
        if self.production and mode != 0o600:
            raise IntegrityFailure(
                "The application token pepper permissions are unsafe.",
                code="TOKEN_PEPPER_PERMISSIONS_INVALID",
            )
        return value

    def verifier_input(self, token: str) -> str:
        return hmac.new(self.pepper(), token.encode("utf-8"), hashlib.sha256).hexdigest()


class ApplicationRepositories:
    """All P05 repository behavior bound to one transaction and context."""

    def __init__(self, guard: _SessionGuard) -> None:
        self._guard = guard
        self._policy = R1AuthorizationService()

    @property
    def _db(self) -> sqlite3.Connection:
        self._guard.check()
        return self._guard.connection

    def _write(self) -> sqlite3.Connection:
        self._guard.require_write()
        return self._guard.connection

    @staticmethod
    def _scope(tenant_id: str | None) -> str:
        return tenant_id or "__global__"

    def _context_matches(self, context: ApplicationContext) -> None:
        current = self._guard.context
        if (
            context.trace_id != current.trace_id
            or context.principal_id != current.principal_id
            or context.tenant_id != current.tenant_id
        ):
            raise Forbidden(
                "The supplied context does not match the active session.",
                code="CONTEXT_MISMATCH",
            )

    def _tenant_context(self, context: ApplicationContext, tenant_id: str | None = None) -> str:
        self._context_matches(context)
        if context.principal_id is None or context.tenant_id is None:
            raise Unauthorized(
                "A tenant and authenticated principal are required.",
                code="TENANT_CONTEXT_REQUIRED",
            )
        if tenant_id is not None and context.tenant_id != tenant_id:
            raise Forbidden(
                "The principal is outside the requested tenant.",
                code="TENANT_SCOPE_MISMATCH",
            )
        return context.tenant_id

    def _principal_row(self, principal_id: str) -> sqlite3.Row:
        row = self._db.execute(
            "SELECT * FROM identity_principal WHERE principal_id = ?",
            (principal_id,),
        ).fetchone()
        if row is None or not row["active"]:
            raise Unauthorized("The principal is not active.")
        return row

    def get_principal(self, principal_id: str) -> Principal:
        row = self._principal_row(principal_id)
        context_tenant = self._guard.context.tenant_id
        if (
            context_tenant is not None
            and row["tenant_id"] != context_tenant
            and row["principal_type"] != "internal_service"
        ):
            raise Forbidden(
                "The principal is outside the active tenant.",
                code="TENANT_SCOPE_MISMATCH",
            )
        return Principal(
            principal_id=row["principal_id"],
            principal_type=row["principal_type"],
            tenant_id=row["tenant_id"],
            roles=parse_json(row["roles_json"]),
            permissions=parse_json(row["permissions_json"]),
            active=bool(row["active"]),
            authenticated_at=self._guard.now(),
        )

    def _context_principal(self) -> Principal:
        principal_id = self._guard.context.principal_id
        if principal_id is None:
            raise Unauthorized("An authenticated principal is required.")
        return self.get_principal(principal_id)

    def _require(
        self, action: str, resource_type: str, resource_id: str, tenant_id: str | None
    ) -> None:
        self._policy.require(
            self._context_principal(),
            action,
            ResourceRef(
                resource_type=resource_type,
                resource_id=resource_id,
                tenant_id=tenant_id,
            ),
        )

    # Principals and API clients
    def resolve_bearer(self, bearer_token: SecretStr) -> Principal:
        self._guard.check()
        token = bearer_token.get_secret_value()
        client_id, separator, _secret = token.partition(".")
        if not separator or not client_id:
            raise Unauthorized("The bearer token is invalid.")
        row = self._db.execute(
            "SELECT c.*, p.permissions_json, p.active AS principal_active "
            "FROM identity_api_client c "
            "JOIN identity_principal p ON p.principal_id = c.api_client_id "
            "WHERE c.api_client_id = ?",
            (client_id,),
        ).fetchone()
        if row is None:
            raise Unauthorized("The bearer token is invalid.")
        now = self._guard.now()
        if (
            not row["active"]
            or not row["principal_active"]
            or row["revoked_at"] is not None
            or (
                row["expires_at"] is not None
                and utc_deadline_key(row["expires_at"]) <= utc_deadline_key(now)
            )
        ):
            raise Unauthorized("The bearer token is invalid or inactive.")
        from cpdi_app_state.service_accounts import ServiceAccountRepository

        ServiceAccountRepository(self).assert_credential_active(client_id)
        verifier_input = self._guard.verifier_input(token)
        valid = self._guard.bearer_proofs.verify(
            client_id,
            verifier_input,
            row["token_verifier"],
            lambda: self._guard.password_hash.verify(verifier_input, row["token_verifier"]),
        )
        if not valid:
            raise Unauthorized("The bearer token is invalid or inactive.")
        # Cold verification or a concurrent proof can take time. Credential and
        # managed issuer deadlines still apply when that verification finishes.
        now = self._guard.now()
        if row["expires_at"] is not None and utc_deadline_key(
            row["expires_at"]
        ) <= utc_deadline_key(now):
            raise Unauthorized("The bearer token is invalid or inactive.")
        ServiceAccountRepository(self).assert_credential_active(client_id)
        return Principal(
            principal_id=row["api_client_id"],
            principal_type="api_client",
            tenant_id=row["tenant_id"],
            roles=parse_json(row["roles_json"]),
            permissions=parse_json(row["permissions_json"]),
            active=True,
            authenticated_at=now,
        )

    def create_api_client(
        self,
        request: CreateApiClientRequest,
        context: MutationContext,
    ) -> ApiClientSecretOnce:
        db = self._write()
        tenant_id = self._tenant_context(context, request.tenant_id)
        self._require("api_client:create", "tenant", tenant_id, tenant_id)
        roles = sorted(set(request.roles))
        if "organization_provisioner" in roles and (
            roles != ["organization_provisioner"]
            or "platform_admin" not in self._context_principal().roles
            or request.expires_at is None
        ):
            raise Forbidden("Provisioning requires a dedicated operator.", code="ROLE_NOT_ALLOWED")
        if "platform_admin" in roles or "internal_service" in roles:
            raise Forbidden(
                "Privileged service roles cannot be issued through this method.",
                code="ROLE_NOT_ALLOWED",
            )
        permissions = permissions_for_roles(roles)
        client_id = self._guard.new_id("client")
        secret_segment = self._guard.token_factory()
        if len(secret_segment) < 32:
            raise IntegrityFailure(
                "The generated bearer secret is too short.", code="TOKEN_ENTROPY_LOW"
            )
        token = f"{client_id}.{secret_segment}"
        verifier = self._guard.password_hash.hash(self._guard.verifier_input(token))
        now = self._guard.now()
        record = ApiClientRecord(
            api_client_id=client_id,
            tenant_id=tenant_id,
            display_name=request.display_name,
            roles=roles,
            active=True,
            created_at=now,
            expires_at=request.expires_at,
            revoked_at=None,
        )
        db.execute(
            "INSERT INTO identity_principal VALUES (?, 'api_client', ?, ?, ?, 1, ?)",
            (
                client_id,
                tenant_id,
                canonical_json_dumps(roles),
                canonical_json_dumps(permissions),
                utc_text(now),
            ),
        )
        db.execute(
            "INSERT INTO identity_api_client VALUES (?, ?, ?, ?, ?, 1, ?, ?, NULL, ?)",
            (
                client_id,
                tenant_id,
                request.display_name,
                canonical_json_dumps(roles),
                verifier,
                utc_text(now),
                utc_text(request.expires_at) if request.expires_at else None,
                dump_model(record),
            ),
        )
        return ApiClientSecretOnce(client=record, bearer_token=SecretStr(token))

    def revoke_api_client(
        self,
        api_client_id: str,
        context: MutationContext,
    ) -> ApiClientRecord:
        db = self._write()
        tenant_id = self._tenant_context(context)
        self._require("api_client:revoke", "api_client", api_client_id, tenant_id)
        row = require_row(
            db.execute(
                "SELECT payload_json FROM identity_api_client "
                "WHERE tenant_id = ? AND api_client_id = ?",
                (tenant_id, api_client_id),
            ).fetchone(),
            "API client",
        )
        prior = load_model(ApiClientRecord, row["payload_json"])
        if not prior.active:
            return prior
        revoked = prior.model_copy(update={"active": False, "revoked_at": self._guard.now()})
        db.execute(
            "UPDATE identity_api_client SET active = 0, revoked_at = ?, payload_json = ? "
            "WHERE tenant_id = ? AND api_client_id = ?",
            (utc_text(revoked.revoked_at), dump_model(revoked), tenant_id, api_client_id),
        )
        db.execute(
            "UPDATE identity_principal SET active = 0 WHERE tenant_id = ? AND principal_id = ?",
            (tenant_id, api_client_id),
        )
        return revoked

    # Authorization
    def authorize(
        self, principal: Principal, action: str, resource: ResourceRef
    ) -> AuthorizationDecision:
        self._guard.check()
        return self._policy.authorize(principal, action, resource)

    def require(self, principal: Principal, action: str, resource: ResourceRef) -> None:
        self._guard.check()
        self._policy.require(principal, action, resource)

    # Cases
    def _visible_case_row(self, tenant_id: str, case_id: str) -> sqlite3.Row:
        from cpdi_app_state.lifecycle import LifecycleRepository

        LifecycleRepository(self).assert_case_access(tenant_id, case_id)
        return require_row(
            self._db.execute(
                "SELECT c.* FROM cases_case c WHERE c.tenant_id = ? AND c.case_id = ? "
                "AND NOT EXISTS (SELECT 1 FROM cases_active_quarantine q "
                "WHERE q.tenant_id = c.tenant_id AND q.case_id = c.case_id)",
                (tenant_id, case_id),
            ).fetchone(),
            "Case",
        )

    def _case_detail(self, row: sqlite3.Row) -> CaseDetail:
        base = load_model(CaseDetail, row["payload_json"])
        subjects = [
            load_model(CaseSubject, item["payload_json"])
            for item in self._db.execute(
                "SELECT payload_json FROM cases_case_subject "
                "WHERE tenant_id = ? AND case_id = ? ORDER BY added_at, case_subject_id",
                (row["tenant_id"], row["case_id"]),
            )
        ]
        notes = [
            load_model(CaseNote, item["payload_json"])
            for item in self._db.execute(
                "SELECT payload_json FROM cases_case_note "
                "WHERE tenant_id = ? AND case_id = ? "
                "ORDER BY created_at DESC, note_id DESC LIMIT 50",
                (row["tenant_id"], row["case_id"]),
            )
        ]
        return base.model_copy(
            update={"subject_count": len(subjects), "subjects": subjects, "recent_notes": notes}
        )

    def create_case(
        self,
        request: CreateCaseRequest,
        context: MutationContext,
        *,
        _idempotency_namespace: str | None = None,
    ) -> CaseDetail:
        db = self._write()
        tenant_id = self._tenant_context(context)
        self._require("case:create", "case_collection", tenant_id, tenant_id)
        idempotency_hash = hash_ref(
            context.idempotency_key
            if _idempotency_namespace is None
            else {"namespace": _idempotency_namespace, "key": context.idempotency_key}
        ).hex_digest
        request_hash = hash_ref(request).hex_digest
        existing = db.execute(
            "SELECT case_id, request_hash, payload_json FROM cases_case "
            "WHERE tenant_id = ? AND idempotency_key_hash = ?",
            (tenant_id, idempotency_hash),
        ).fetchone()
        if existing:
            self._visible_case_row(tenant_id, existing["case_id"])
            if existing["request_hash"] != request_hash:
                raise Conflict("Case idempotency key was reused for a different request.")
            return load_model(CaseDetail, existing["payload_json"])
        now = self._guard.now()
        case = CaseDetail(
            case_id=self._guard.new_id("case"),
            tenant_id=tenant_id,
            title=request.title,
            status="open",
            classification=request.classification,
            subject_count=0,
            updated_at=now,
            version=0,
            description=request.description,
            purpose_code=request.purpose_code,
            created_by=context.principal_id,
            created_at=now,
            subjects=[],
            recent_notes=[],
        )
        db.execute(
            "INSERT INTO cases_case "
            "(case_id, tenant_id, title, status, classification, version, updated_at, "
            "payload_json, idempotency_key_hash, request_hash) "
            "VALUES (?, ?, ?, 'open', ?, 0, ?, ?, ?, ?)",
            (
                case.case_id,
                tenant_id,
                case.title,
                case.classification,
                utc_text(now),
                dump_model(case),
                idempotency_hash,
                request_hash,
            ),
        )
        return case

    def get_case(self, case_id: str, context: ReadContext) -> CaseDetail:
        tenant_id = self._tenant_context(context)
        self._require("case:read", "case", case_id, tenant_id)
        row = self._visible_case_row(tenant_id, case_id)
        return self._case_detail(row)

    def list_cases(
        self,
        filters: CaseFilters,
        page: CursorPageRequest,
        context: ReadContext,
    ) -> CursorPage[CaseSummary]:
        tenant_id = self._tenant_context(context)
        self._require("case:read", "case_collection", tenant_id, tenant_id)
        clauses = [
            "c.tenant_id = ?",
            "NOT EXISTS (SELECT 1 FROM cases_active_quarantine q "
            "WHERE q.tenant_id = c.tenant_id AND q.case_id = c.case_id)",
            "EXISTS (SELECT 1 FROM identity_tenant t WHERE t.tenant_id=c.tenant_id "
            "AND t.status='active')",
            "NOT EXISTS (SELECT 1 FROM lifecycle_case l WHERE l.tenant_id=c.tenant_id "
            "AND l.case_id=c.case_id AND (l.access='restricted' OR "
            "cpdi_utc_deadline(l.retain_until)<=cpdi_utc_deadline(?)))",
        ]
        parameters: list[Any] = [tenant_id, utc_text(self._guard.now())]
        if filters.statuses:
            clauses.append(f"c.status IN ({','.join('?' for _ in filters.statuses)})")
            parameters.extend(filters.statuses)
        if filters.subject_type:
            clauses.append(
                "EXISTS (SELECT 1 FROM cases_case_subject s WHERE s.tenant_id = c.tenant_id "
                "AND s.case_id = c.case_id AND s.subject_type = ?)"
            )
            parameters.append(filters.subject_type)
        if filters.query:
            clauses.append("lower(c.title) LIKE ?")
            parameters.append(f"%{filters.query.lower()}%")
        scope_hash = hashlib.sha256(canonical_json_dumps(filters).encode()).hexdigest()[:16]
        cursor = cursor_decode(page.cursor, f"cases:{tenant_id}:{scope_hash}")
        if cursor:
            clauses.append("(c.updated_at < ? OR (c.updated_at = ? AND c.case_id < ?))")
            parameters.extend([cursor[0], cursor[0], cursor[1]])
        rows = self._db.execute(
            f"SELECT c.* FROM cases_case c WHERE {' AND '.join(clauses)} "  # noqa: S608
            "ORDER BY c.updated_at DESC, c.case_id DESC LIMIT ?",
            (*parameters, page.limit + 1),
        ).fetchall()
        next_cursor = None
        if len(rows) > page.limit:
            anchor = rows[page.limit - 1]
            next_cursor = cursor_encode(
                f"cases:{tenant_id}:{scope_hash}",
                [anchor["updated_at"], anchor["case_id"]],
            )
            rows = rows[: page.limit]
        items = []
        for row in rows:
            detail = load_model(CaseDetail, row["payload_json"])
            subject_count = self._db.execute(
                "SELECT count(*) FROM cases_case_subject WHERE tenant_id=? AND case_id=?",
                (tenant_id, row["case_id"]),
            ).fetchone()[0]
            items.append(
                CaseSummary(
                    case_id=detail.case_id,
                    tenant_id=detail.tenant_id,
                    title=detail.title,
                    status=detail.status,
                    classification=detail.classification,
                    subject_count=subject_count,
                    updated_at=detail.updated_at,
                    version=detail.version,
                )
            )
        return CursorPage(items=items, next_cursor=next_cursor)

    def update_case(
        self,
        case_id: str,
        patch: UpdateCaseRequest,
        context: MutationContext,
    ) -> CaseDetail:
        self._write()
        tenant_id = self._tenant_context(context)
        self._require("case:write", "case", case_id, tenant_id)
        return self._apply_case_update(tenant_id, case_id, patch, context.expected_version)

    def _apply_case_update(
        self,
        tenant_id: str,
        case_id: str,
        patch: UpdateCaseRequest,
        expected_version: int | None = None,
    ) -> CaseDetail:
        """Persist a case header change the caller has already authorized."""
        db = self._write()
        row = self._visible_case_row(tenant_id, case_id)
        if expected_version is not None:
            ensure_version(row["version"], expected_version, "Case")
        prior = self._case_detail(row)
        changes = patch.model_dump(exclude_none=True)
        changes.update({"version": prior.version + 1, "updated_at": self._guard.now()})
        updated = prior.model_copy(update=changes)
        db.execute(
            "UPDATE cases_case SET title = ?, status = ?, version = ?, updated_at = ?, "
            "payload_json = ? WHERE tenant_id = ? AND case_id = ?",
            (
                updated.title,
                updated.status,
                updated.version,
                utc_text(updated.updated_at),
                dump_model(updated),
                tenant_id,
                case_id,
            ),
        )
        return updated

    def add_note(
        self,
        case_id: str,
        request: AddCaseNoteRequest,
        context: MutationContext,
        *,
        _idempotency_namespace: str | None = None,
    ) -> CaseNote:
        db = self._write()
        tenant_id = self._tenant_context(context)
        self._require("case:write", "case", case_id, tenant_id)
        # Check before the idempotency lookup: replay must not reveal an excluded note.
        row = self._visible_case_row(tenant_id, case_id)
        idempotency_hash = hash_ref(
            context.idempotency_key
            if _idempotency_namespace is None
            else {"namespace": _idempotency_namespace, "key": context.idempotency_key}
        ).hex_digest
        request_hash = hash_ref(
            {"case_id": case_id, "request": request.model_dump(mode="json")}
        ).hex_digest
        existing = db.execute(
            "SELECT request_hash, payload_json FROM cases_case_note "
            "WHERE tenant_id = ? AND idempotency_key_hash = ?",
            (tenant_id, idempotency_hash),
        ).fetchone()
        if existing:
            if existing["request_hash"] != request_hash:
                raise Conflict("Case-note idempotency key was reused for different content.")
            return load_model(CaseNote, existing["payload_json"])
        note = CaseNote(
            note_id=self._guard.new_id("note"),
            case_id=case_id,
            tenant_id=tenant_id,
            body=request.body,
            evidence=request.evidence,
            author_id=context.principal_id,
            supersedes_note_id=None,
            created_at=self._guard.now(),
        )
        db.execute(
            "INSERT INTO cases_case_note "
            "(note_id, case_id, tenant_id, author_id, supersedes_note_id, created_at, "
            "payload_json, idempotency_key_hash, request_hash) "
            "VALUES (?, ?, ?, ?, NULL, ?, ?, ?, ?)",
            (
                note.note_id,
                case_id,
                tenant_id,
                note.author_id,
                utc_text(note.created_at),
                dump_model(note),
                idempotency_hash,
                request_hash,
            ),
        )
        prior = self._case_detail(row)
        updated = prior.model_copy(
            update={"version": prior.version + 1, "updated_at": note.created_at}
        )
        db.execute(
            "UPDATE cases_case SET version = ?, updated_at = ?, payload_json = ? "
            "WHERE tenant_id = ? AND case_id = ?",
            (
                updated.version,
                utc_text(note.created_at),
                dump_model(updated),
                tenant_id,
                case_id,
            ),
        )
        return note

    def add_subject(
        self,
        case_id: str,
        request: AddCaseSubjectRequest,
        context: MutationContext,
    ) -> CaseSubject:
        db = self._write()
        tenant_id = self._tenant_context(context)
        self._require("case:write", "case", case_id, tenant_id)
        row = self._visible_case_row(tenant_id, case_id)
        subject = CaseSubject(
            case_subject_id=self._guard.new_id("subject"),
            case_id=case_id,
            subject_type=request.subject_type,
            subject_id=request.subject_id,
            label=request.label,
            reason=request.reason,
            added_by=context.principal_id,
            added_at=self._guard.now(),
        )
        db.execute(
            "INSERT INTO cases_case_subject VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                subject.case_subject_id,
                case_id,
                tenant_id,
                subject.subject_type,
                subject.subject_id,
                subject.label,
                utc_text(subject.added_at),
                dump_model(subject),
            ),
        )
        prior = self._case_detail(row)
        updated = prior.model_copy(
            update={"version": prior.version + 1, "updated_at": subject.added_at}
        )
        db.execute(
            "UPDATE cases_case SET version = ?, updated_at = ?, payload_json = ? "
            "WHERE tenant_id = ? AND case_id = ?",
            (
                updated.version,
                utc_text(subject.added_at),
                dump_model(updated),
                tenant_id,
                case_id,
            ),
        )
        return subject

    def set_case_quarantine(
        self,
        case_id: str,
        context: MutationContext,
        *,
        expected_version: int,
        reason_code: str,
        expected_event_id: str | None,
        restore: bool = False,
    ) -> dict[str, Any]:
        """Operator-only append; original case/notes/subjects never change."""
        db = self._write()
        tenant_id = self._tenant_context(context)
        principal = self._context_principal()
        if "platform_admin" not in principal.roles or principal.tenant_id != tenant_id:
            raise Forbidden("Case quarantine requires a tenant administrator.")
        self._require("case:quarantine", "case", case_id, tenant_id)
        if context != self._guard.context or context.purpose_code != "case_quarantine":
            raise ContractViolation(
                "Explicit quarantine context required.", code="CONTEXT_MISMATCH"
            )
        if type(expected_version) is not int or expected_version < 0:
            raise ContractViolation(
                "Expected case version required.", code="EXPECTED_VERSION_REQUIRED"
            )
        if context.expected_version is not None and context.expected_version != expected_version:
            raise ContractViolation("Conflicting expected versions.", code="CONTEXT_MISMATCH")
        if not re.fullmatch(r"[A-Z][A-Z0-9_]{0,99}", reason_code):
            raise ContractViolation(
                "A safe reason code is required.", code="QUARANTINE_REASON_INVALID"
            )
        row = require_row(
            db.execute(
                "SELECT version FROM cases_case WHERE tenant_id = ? AND case_id = ?",
                (tenant_id, case_id),
            ).fetchone(),
            "Case",
        )
        ensure_version(row["version"], expected_version, "Case")
        prior = db.execute(
            "SELECT event_id, action FROM cases_quarantine_event "
            "WHERE tenant_id = ? AND case_id = ? ORDER BY sequence DESC LIMIT 1",
            (tenant_id, case_id),
        ).fetchone()
        prior_id = prior["event_id"] if prior else None
        if prior_id != expected_event_id:
            raise Conflict("Quarantine ledger changed.", code="QUARANTINE_EVENT_CONFLICT")
        quarantined = prior is not None and prior["action"] == "quarantine"
        if quarantined != restore:
            raise Conflict("Quarantine transition is invalid.", code="QUARANTINE_STATE_CONFLICT")
        action = "restore" if restore else "quarantine"
        event_id = self._guard.new_id("quarantine")
        db.execute("SAVEPOINT case_quarantine_command")
        try:
            audit = self.append_audit(
                AuditEventInput(
                    event_type="case_quarantine",
                    action=f"case:{action}",
                    resource=ResourceRef(
                        resource_type="case", resource_id=case_id, tenant_id=tenant_id
                    ),
                    decision="applied",
                    reason_code=reason_code,
                    metadata={
                        "quarantine_event_id": event_id,
                        "prior_event_id": prior_id,
                        "case_version": row["version"],
                        "before_quarantined": quarantined,
                        "after_quarantined": not restore,
                    },
                ),
                context,
            )
            record = {
                "event_id": event_id,
                "tenant_id": tenant_id,
                "case_id": case_id,
                "action": action,
                "case_version": row["version"],
                "reason_code": reason_code,
                "principal_id": principal.principal_id,
                "created_at": utc_text(audit.created_at),
                "prior_event_id": prior_id,
                "audit_event_id": audit.audit_event_id,
            }
            db.execute(
                "INSERT INTO cases_quarantine_event "
                "(event_id, tenant_id, case_id, action, case_version, reason_code, principal_id, "
                "created_at, prior_event_id, audit_event_id) VALUES "
                "(:event_id, :tenant_id, :case_id, :action, :case_version, :reason_code, "
                ":principal_id, :created_at, :prior_event_id, :audit_event_id)",
                record,
            )
            db.execute("RELEASE case_quarantine_command")
        except Exception:
            db.execute("ROLLBACK TO case_quarantine_command")
            db.execute("RELEASE case_quarantine_command")
            raise
        return record

    # Reports
    def create_report(
        self,
        request: ReportRequest,
        context: MutationContext,
    ) -> ReportRequestState:
        db = self._write()
        tenant_id = self._tenant_context(context, request.tenant_id)
        self._require("report:create", "report_collection", tenant_id, tenant_id)
        if request.requested_by != context.principal_id:
            raise Forbidden(
                "Report requested_by does not match the principal.", code="CONTEXT_MISMATCH"
            )
        idempotency_hash = hash_ref(request.idempotency_key).hex_digest
        request_payload = request.model_dump(mode="json", exclude={"idempotency_key"})
        request_hash = hash_ref(request_payload).hex_digest
        existing = db.execute(
            "SELECT request_hash, payload_json FROM reports_report_request "
            "WHERE tenant_id = ? AND idempotency_key_hash = ?",
            (tenant_id, idempotency_hash),
        ).fetchone()
        if existing:
            if existing["request_hash"] != request_hash:
                raise Conflict("Report idempotency key was reused for a different request.")
            return _load_report_state(existing["payload_json"])
        if db.execute(
            "SELECT 1 FROM reports_report_request WHERE report_id = ?", (str(request.report_id),)
        ).fetchone():
            raise Conflict("Report ID already exists.")
        now = self._guard.now()
        state = ReportRequestState(
            report_id=request.report_id,
            tenant_id=tenant_id,
            requested_by=request.requested_by,
            template_code=request.template_code,
            template_version=request.template_version,
            parameters_hash=hash_ref(request.parameters),
            status="pending",
            created_at=now,
            updated_at=now,
            version=0,
        )
        state_payload = state.model_dump(mode="json")
        # The public state DTO intentionally exposes only a hash of report
        # parameters. P21 still needs the original validated request to
        # execute P18; keep that request in the same durable row, outside the
        # public DTO, without persisting the caller's idempotency secret.
        state_payload["_request"] = request_payload
        db.execute(
            "INSERT INTO reports_report_request VALUES (?, ?, ?, ?, ?, 'pending', 0, ?, ?)",
            (
                str(state.report_id),
                tenant_id,
                state.requested_by,
                idempotency_hash,
                request_hash,
                utc_text(now),
                canonical_json_dumps(state_payload),
            ),
        )
        return state

    def get_report(self, report_id: ReportId, context: ReadContext) -> ReportRequestState:
        tenant_id = self._tenant_context(context)
        self._require("report:read", "report", str(report_id), tenant_id)
        row = require_row(
            self._db.execute(
                "SELECT payload_json FROM reports_report_request "
                "WHERE tenant_id = ? AND report_id = ?",
                (tenant_id, str(report_id)),
            ).fetchone(),
            "Report request",
        )
        binding = self._db.execute(
            "SELECT case_id FROM work_report WHERE tenant_id = ? AND report_id = ?",
            (tenant_id, str(report_id)),
        ).fetchone()
        if binding is not None:
            self._require("case:read", "case", binding["case_id"], tenant_id)
            self._visible_case_row(tenant_id, binding["case_id"])
        ReportRetentionRepository(self).assert_available(report_id)
        return _load_report_state(row["payload_json"])

    def get_report_state(self, report_id: ReportId, context: ReadContext) -> ReportRequestState:
        """Read one report state through the internal sensor permission."""

        self._context_matches(context)
        if context.tenant_id is not None:
            return self.get_report(report_id, context)
        principal = self._context_principal()
        self._policy.require(
            principal,
            "internal:report_sensor",
            ResourceRef(resource_type="report", resource_id=str(report_id)),
        )
        row = require_row(
            self._db.execute(
                "SELECT payload_json FROM reports_report_request WHERE report_id = ?",
                (str(report_id),),
            ).fetchone(),
            "Report request",
        )
        ReportRetentionRepository(self).assert_available(report_id)
        return _load_report_state(row["payload_json"])

    def get_report_request(self, report_id: ReportId, context: ReadContext) -> ReportRequest:
        """Read the durable request envelope for the internal report worker."""

        self._context_matches(context)
        principal = self._context_principal()
        if context.tenant_id is None:
            self._policy.require(
                principal,
                "internal:report_sensor",
                ResourceRef(resource_type="report", resource_id=str(report_id)),
            )
            row = require_row(
                self._db.execute(
                    "SELECT tenant_id, request_hash, payload_json "
                    "FROM reports_report_request WHERE report_id = ?",
                    (str(report_id),),
                ).fetchone(),
                "Report request",
            )
        else:
            tenant_id = self._tenant_context(context)
            self._require("report:read", "report", str(report_id), tenant_id)
            row = require_row(
                self._db.execute(
                    "SELECT tenant_id, request_hash, payload_json "
                    "FROM reports_report_request "
                    "WHERE tenant_id = ? AND report_id = ?",
                    (tenant_id, str(report_id)),
                ).fetchone(),
                "Report request",
            )
        ReportRetentionRepository(self).assert_available(report_id)
        try:
            payload = parse_json(row["payload_json"])
            request_payload = payload.get("_request")
        except (TypeError, ValueError, json.JSONDecodeError):
            raise IntegrityFailure(
                "The durable report request envelope is invalid.",
                code="REPORT_REQUEST_ENVELOPE_INVALID",
            ) from None
        if not isinstance(request_payload, dict):
            raise DependencyUnavailable(
                "The pending report request payload is unavailable.",
                code="REPORT_REQUEST_PAYLOAD_UNAVAILABLE",
            )
        if hash_ref(request_payload).hex_digest != row["request_hash"]:
            raise IntegrityFailure(
                "The durable report request hash does not match.",
                code="REPORT_REQUEST_HASH_MISMATCH",
            )
        request_payload = dict(request_payload)
        request_payload["idempotency_key"] = f"report-replay-{row['request_hash']}"
        try:
            request = ReportRequest.model_validate(request_payload)
        except (TypeError, ValueError) as error:
            raise IntegrityFailure(
                "The durable report request does not satisfy its contract.",
                code="REPORT_REQUEST_ENVELOPE_INVALID",
            ) from error
        if str(request.report_id) != str(report_id) or str(request.tenant_id) != str(
            row["tenant_id"]
        ):
            raise IntegrityFailure(
                "The durable report request identity does not match its row.",
                code="REPORT_REQUEST_IDENTITY_MISMATCH",
            )
        state = _load_report_state(row["payload_json"])
        if state.parameters_hash != hash_ref(request.parameters):
            raise IntegrityFailure(
                "The durable report parameter hash does not match.",
                code="REPORT_PARAMETERS_HASH_MISMATCH",
            )
        return request

    def list_pending(
        self,
        page: CursorPageRequest,
        context: ReadContext,
    ) -> CursorPage[ReportRequestState]:
        self._context_matches(context)
        principal = self._context_principal()
        tenant_id = context.tenant_id
        if tenant_id is None:
            self._policy.require(
                principal,
                "internal:report_sensor",
                ResourceRef(resource_type="report_queue", resource_id="pending"),
            )
        else:
            self._policy.require(
                principal,
                "report:read",
                ResourceRef(
                    resource_type="report_queue",
                    resource_id="pending",
                    tenant_id=tenant_id,
                ),
            )
        cursor = cursor_decode(page.cursor, f"pending:{tenant_id or 'all'}")
        parameters: list[Any] = []
        tenant_clause = ""
        if tenant_id is not None:
            tenant_clause = "AND tenant_id = ?"
            parameters.append(tenant_id)
        cursor_clause = ""
        if cursor:
            cursor_clause = "AND (updated_at > ? OR (updated_at = ? AND report_id > ?))"
            parameters.extend([cursor[0], cursor[0], cursor[1]])
        rows = self._db.execute(
            "SELECT report_id, updated_at, payload_json FROM reports_report_request "  # noqa: S608
            f"WHERE status = 'pending' {tenant_clause} {cursor_clause} "
            "ORDER BY updated_at, report_id LIMIT ?",
            (*parameters, page.limit + 1),
        ).fetchall()
        next_cursor = None
        if len(rows) > page.limit:
            anchor = rows[page.limit - 1]
            next_cursor = cursor_encode(
                f"pending:{tenant_id or 'all'}", [anchor["updated_at"], anchor["report_id"]]
            )
            rows = rows[: page.limit]
        return CursorPage(
            items=[_load_report_state(row["payload_json"]) for row in rows],
            next_cursor=next_cursor,
        )

    def _report_for_callback(
        self,
        report_id: ReportId,
        context: MutationContext,
    ) -> ReportRequestState:
        self._context_matches(context)
        principal = self._context_principal()
        if context.tenant_id is None:
            if (
                "internal:report_callback" not in principal.permissions
                and "*" not in principal.permissions
            ):
                raise Forbidden(
                    "The principal cannot perform report callbacks.",
                    code="PERMISSION_DENIED",
                )
            row = require_row(
                self._db.execute(
                    "SELECT tenant_id, payload_json FROM reports_report_request "
                    "WHERE report_id = ?",
                    (str(report_id),),
                ).fetchone(),
                "Report request",
            )
            tenant_id = row["tenant_id"]
        else:
            tenant_id = self._tenant_context(context)
            row = require_row(
                self._db.execute(
                    "SELECT tenant_id, payload_json FROM reports_report_request "
                    "WHERE tenant_id = ? AND report_id = ?",
                    (tenant_id, str(report_id)),
                ).fetchone(),
                "Report request",
            )
        self._require("internal:report_callback", "report", str(report_id), tenant_id)
        ReportRetentionRepository(self).assert_available(report_id)
        return _load_report_state(row["payload_json"])

    def mark_report_running(
        self,
        report_id: ReportId,
        dagster_run_id: str,
        context: MutationContext,
    ) -> ReportRequestState:
        self._write()
        prior = self._report_for_callback(report_id, context)
        if prior.status == "running" and prior.dagster_run_id == dagster_run_id:
            return prior
        if prior.status != "pending":
            raise Conflict("Report cannot transition to running.", code="INVALID_STATE_TRANSITION")
        updated = prior.model_copy(
            update={
                "status": "running",
                "dagster_run_id": dagster_run_id,
                "updated_at": self._guard.now(),
                "version": prior.version + 1,
            }
        )
        self._update_report(updated)
        return updated

    def complete_report(
        self,
        result: ReportResult,
        context: MutationContext,
    ) -> ReportRequestState:
        self._write()
        prior = self._report_for_callback(result.report_id, context)
        if prior.result == result:
            return prior
        if prior.status not in {"running", "pending"}:
            raise Conflict("Report cannot transition to a result.", code="INVALID_STATE_TRANSITION")
        updated = prior.model_copy(
            update={
                "status": result.status,
                "result": result,
                "updated_at": self._guard.now(),
                "version": prior.version + 1,
            }
        )
        self._update_report(updated)
        return updated

    def fail_report(
        self,
        report_id: ReportId,
        safe_code: str,
        context: MutationContext,
    ) -> ReportRequestState:
        self._write()
        prior = self._report_for_callback(report_id, context)
        if prior.status == "failed" and prior.safe_error_code == safe_code:
            return prior
        if prior.status in {"released", "ready_for_review"}:
            raise Conflict("Completed report cannot fail.", code="INVALID_STATE_TRANSITION")
        updated = prior.model_copy(
            update={
                "status": "failed",
                "safe_error_code": safe_code,
                "updated_at": self._guard.now(),
                "version": prior.version + 1,
            }
        )
        self._update_report(updated)
        return updated

    def _update_report(self, state: ReportRequestState) -> None:
        row = self._db.execute(
            "SELECT payload_json FROM reports_report_request WHERE tenant_id = ? AND report_id = ?",
            (state.tenant_id, str(state.report_id)),
        ).fetchone()
        state_payload = state.model_dump(mode="json")
        if row is not None:
            try:
                prior_payload = parse_json(row["payload_json"])
            except (TypeError, ValueError, json.JSONDecodeError):
                prior_payload = None
            if isinstance(prior_payload, dict) and "_request" in prior_payload:
                state_payload["_request"] = prior_payload["_request"]
        self._db.execute(
            "UPDATE reports_report_request SET status = ?, version = ?, updated_at = ?, "
            "payload_json = ? WHERE tenant_id = ? AND report_id = ?",
            (
                state.status,
                state.version,
                utc_text(state.updated_at),
                canonical_json_dumps(state_payload),
                state.tenant_id,
                str(state.report_id),
            ),
        )

    # Agent runs
    def create_agent_run(
        self,
        request: CreateAgentRunRequest,
        context: MutationContext,
    ) -> AgentRunState:
        db = self._write()
        self._context_matches(context)
        principal = self._context_principal()
        self._policy.require(
            principal,
            "agent:run",
            ResourceRef(
                resource_type="agent_run_collection",
                resource_id=self._scope(context.tenant_id),
                tenant_id=context.tenant_id,
            ),
        )
        if request.request.case_id and context.tenant_id:
            require_row(
                db.execute(
                    "SELECT 1 FROM cases_case WHERE tenant_id = ? AND case_id = ?",
                    (context.tenant_id, request.request.case_id),
                ).fetchone(),
                "Case",
            )
        idempotency_hash = hash_ref(request.idempotency_key).hex_digest
        request_hash = hash_ref(request.request).hex_digest
        scope = self._scope(context.tenant_id)
        existing = db.execute(
            "SELECT request_hash, payload_json FROM agent_agent_run "
            "WHERE tenant_scope = ? AND principal_id = ? AND idempotency_key_hash = ?",
            (scope, context.principal_id, idempotency_hash),
        ).fetchone()
        if existing:
            if existing["request_hash"] != request_hash:
                raise Conflict("Agent idempotency key was reused for a different request.")
            return load_model(AgentRunState, existing["payload_json"])
        now = self._guard.now()
        state = AgentRunState(
            agent_run_id=self._guard.new_id("agent"),
            tenant_id=context.tenant_id,
            principal_id=context.principal_id,
            request_hash=hash_ref(request.request),
            status="pending",
            model=None,
            prompt_version=None,
            result=None,
            safe_error_code=None,
            created_at=now,
            updated_at=now,
        )
        db.execute(
            "INSERT INTO agent_agent_run VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?)",
            (
                str(state.agent_run_id),
                scope,
                context.tenant_id,
                context.principal_id,
                idempotency_hash,
                request_hash,
                utc_text(now),
                dump_model(state),
            ),
        )
        return state

    def get_agent_run(
        self,
        agent_run_id: AgentRunId,
        context: ReadContext,
    ) -> AgentRunState:
        self._context_matches(context)
        principal = self._context_principal()
        self._policy.require(
            principal,
            "agent:read",
            ResourceRef(
                resource_type="agent_run",
                resource_id=str(agent_run_id),
                tenant_id=context.tenant_id,
            ),
        )
        row = require_row(
            self._db.execute(
                "SELECT payload_json FROM agent_agent_run "
                "WHERE tenant_scope = ? AND agent_run_id = ?",
                (self._scope(context.tenant_id), str(agent_run_id)),
            ).fetchone(),
            "Agent run",
        )
        state = load_model(AgentRunState, row["payload_json"])
        if state.principal_id != context.principal_id and "*" not in principal.permissions:
            raise Forbidden(
                "The agent run belongs to another principal.", code="PRINCIPAL_SCOPE_MISMATCH"
            )
        return state

    def _agent_for_mutation(self, agent_run_id: AgentRunId) -> AgentRunState:
        context = self._guard.context
        principal = self._context_principal()
        internal = (
            "internal:agent_callback" in principal.permissions or "*" in principal.permissions
        )
        if context.tenant_id is None and internal:
            row = require_row(
                self._db.execute(
                    "SELECT payload_json FROM agent_agent_run WHERE agent_run_id = ?",
                    (str(agent_run_id),),
                ).fetchone(),
                "Agent run",
            )
        else:
            row = require_row(
                self._db.execute(
                    "SELECT payload_json FROM agent_agent_run "
                    "WHERE tenant_scope = ? AND agent_run_id = ?",
                    (self._scope(context.tenant_id), str(agent_run_id)),
                ).fetchone(),
                "Agent run",
            )
        state = load_model(AgentRunState, row["payload_json"])
        owns = state.principal_id == context.principal_id
        if not owns and not internal:
            raise Forbidden(
                "The agent run belongs to another principal.", code="PRINCIPAL_SCOPE_MISMATCH"
            )
        return state

    def mark_agent_running(
        self,
        agent_run_id: AgentRunId,
        model: str,
        prompt_version: str,
    ) -> AgentRunState:
        self._write()
        prior = self._agent_for_mutation(agent_run_id)
        if (
            prior.status == "running"
            and prior.model == model
            and prior.prompt_version == prompt_version
        ):
            return prior
        if prior.status != "pending":
            raise Conflict(
                "Agent run cannot transition to running.", code="INVALID_STATE_TRANSITION"
            )
        updated = prior.model_copy(
            update={
                "status": "running",
                "model": model,
                "prompt_version": prompt_version,
                "updated_at": self._guard.now(),
            }
        )
        self._update_agent(updated)
        return updated

    def append_tool_call(
        self,
        agent_run_id: AgentRunId,
        call: RecordedToolCall,
    ) -> RecordedToolCall:
        db = self._write()
        state = self._agent_for_mutation(agent_run_id)
        if state.status != "running" or call.agent_run_id != agent_run_id:
            raise Conflict("Tool call does not belong to a running agent run.")
        existing = db.execute(
            "SELECT payload_json FROM agent_tool_call WHERE tool_call_id = ?",
            (call.tool_call_id,),
        ).fetchone()
        if existing:
            prior = load_model(RecordedToolCall, existing["payload_json"])
            if prior != call:
                raise Conflict("Tool call ID already contains different content.")
            return prior
        expected = db.execute(
            "SELECT COALESCE(max(ordinal), 0) + 1 FROM agent_tool_call WHERE agent_run_id = ?",
            (str(agent_run_id),),
        ).fetchone()[0]
        if call.ordinal != expected:
            raise Conflict("Tool call ordinal is not contiguous.", code="TOOL_ORDINAL_CONFLICT")
        db.execute(
            "INSERT INTO agent_tool_call VALUES (?, ?, ?, ?)",
            (call.tool_call_id, str(agent_run_id), call.ordinal, dump_model(call)),
        )
        return call

    def complete_agent_run(
        self,
        agent_run_id: AgentRunId,
        result: AgentRunResult,
    ) -> AgentRunState:
        self._write()
        prior = self._agent_for_mutation(agent_run_id)
        if result.agent_run_id != agent_run_id:
            raise ContractViolation(
                "Agent result ID does not match the run.", code="AGENT_RUN_MISMATCH"
            )
        if prior.result == result:
            return prior
        if prior.status not in {"pending", "running"}:
            raise Conflict(
                "Agent run cannot transition to a result.", code="INVALID_STATE_TRANSITION"
            )
        updated = prior.model_copy(
            update={
                "status": result.status,
                "model": result.model,
                "prompt_version": result.prompt_version,
                "result": result,
                "updated_at": self._guard.now(),
            }
        )
        self._update_agent(updated)
        return updated

    def fail_agent_run(self, agent_run_id: AgentRunId, safe_code: str) -> AgentRunState:
        self._write()
        prior = self._agent_for_mutation(agent_run_id)
        if prior.status == "failed" and prior.safe_error_code == safe_code:
            return prior
        if prior.status not in {"pending", "running"}:
            raise Conflict(
                "Agent run cannot transition to failed.", code="INVALID_STATE_TRANSITION"
            )
        updated = prior.model_copy(
            update={
                "status": "failed",
                "safe_error_code": safe_code,
                "updated_at": self._guard.now(),
            }
        )
        self._update_agent(updated)
        return updated

    def _update_agent(self, state: AgentRunState) -> None:
        self._db.execute(
            "UPDATE agent_agent_run SET status = ?, updated_at = ?, payload_json = ? "
            "WHERE tenant_scope = ? AND agent_run_id = ?",
            (
                state.status,
                utc_text(state.updated_at),
                dump_model(state),
                self._scope(state.tenant_id),
                str(state.agent_run_id),
            ),
        )

    # Audit
    @staticmethod
    def _audit_hash_payload(event: AuditEvent) -> dict[str, Any]:
        return event.model_dump(mode="json", exclude={"event_hash"})

    def append_audit(
        self,
        event: AuditEventInput,
        context: ReadContext | MutationContext,
    ) -> AuditEvent:
        db = self._write()
        self._context_matches(context)
        if context.principal_id is None:
            raise Unauthorized("Audit events require an authenticated principal.")
        tenant_id = (
            event.resource.tenant_id if event.resource.tenant_id is not None else context.tenant_id
        )
        if (
            context.tenant_id is not None
            and tenant_id is not None
            and tenant_id != context.tenant_id
        ):
            raise Forbidden(
                "Audit resource is outside the active tenant.", code="TENANT_SCOPE_MISMATCH"
            )
        scope = self._scope(tenant_id)
        prior_row = db.execute(
            "SELECT event_hash FROM audit_audit_event WHERE tenant_scope = ? "
            "ORDER BY sequence DESC LIMIT 1",
            (scope,),
        ).fetchone()
        prior_hash = None if prior_row is None else hash_ref_from_digest(prior_row["event_hash"])
        provisional = AuditEvent(
            audit_event_id=self._guard.new_id("audit"),
            tenant_id=tenant_id,
            principal_id=context.principal_id,
            trace_id=context.trace_id,
            event=event,
            prior_event_hash=prior_hash,
            event_hash=hash_ref({}),
            created_at=self._guard.now(),
        )
        final = provisional.model_copy(
            update={"event_hash": hash_ref(self._audit_hash_payload(provisional))}
        )
        db.execute(
            "INSERT INTO audit_audit_event "
            "(audit_event_id, tenant_scope, tenant_id, principal_id, resource_type, resource_id, "
            "prior_event_hash, event_hash, created_at, payload_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                final.audit_event_id,
                scope,
                tenant_id,
                final.principal_id,
                event.resource.resource_type,
                event.resource.resource_id,
                prior_hash.hex_digest if prior_hash else None,
                final.event_hash.hex_digest,
                utc_text(final.created_at),
                dump_model(final),
            ),
        )
        return final

    def list_audit_for_object(
        self,
        resource: ResourceRef,
        page: CursorPageRequest,
        context: ReadContext,
    ) -> CursorPage[AuditEvent]:
        self._context_matches(context)
        tenant_id = self._tenant_context(context, resource.tenant_id or context.tenant_id)
        self._require("audit:read", resource.resource_type, resource.resource_id, tenant_id)
        cursor = cursor_decode(
            page.cursor, f"audit:{tenant_id}:{resource.resource_type}:{resource.resource_id}"
        )
        parameters: list[Any] = [
            self._scope(tenant_id),
            resource.resource_type,
            resource.resource_id,
        ]
        clause = ""
        if cursor:
            clause = "AND sequence < ?"
            parameters.append(int(cursor[0]))
        rows = self._db.execute(
            "SELECT sequence, payload_json FROM audit_audit_event "  # noqa: S608
            "WHERE tenant_scope = ? AND resource_type = ? AND resource_id = ? "
            f"{clause} ORDER BY sequence DESC LIMIT ?",
            (*parameters, page.limit + 1),
        ).fetchall()
        next_cursor = None
        if len(rows) > page.limit:
            next_cursor = cursor_encode(
                f"audit:{tenant_id}:{resource.resource_type}:{resource.resource_id}",
                [str(rows[page.limit - 1]["sequence"])],
            )
            rows = rows[: page.limit]
        return CursorPage(
            items=[load_model(AuditEvent, row["payload_json"]) for row in rows],
            next_cursor=next_cursor,
        )

    def verify_chain(self, tenant_id: str, start_id: str | None = None) -> AuditChainResult:
        self._guard.check()
        context_tenant = self._guard.context.tenant_id
        if context_tenant is not None and context_tenant != tenant_id:
            raise Forbidden(
                "Audit tenant is outside the active tenant.", code="TENANT_SCOPE_MISMATCH"
            )
        parameters: list[Any] = [self._scope(tenant_id)]
        start_clause = ""
        if start_id:
            row = require_row(
                self._db.execute(
                    "SELECT sequence FROM audit_audit_event "
                    "WHERE tenant_scope = ? AND audit_event_id = ?",
                    (self._scope(tenant_id), start_id),
                ).fetchone(),
                "Audit event",
            )
            start_clause = "AND sequence >= ?"
            parameters.append(row["sequence"])
        rows = self._db.execute(
            "SELECT audit_event_id, prior_event_hash, event_hash, payload_json "  # noqa: S608
            f"FROM audit_audit_event WHERE tenant_scope = ? {start_clause} ORDER BY sequence",
            parameters,
        ).fetchall()
        expected_prior: str | None = None
        checked = 0
        first_failure: str | None = None
        for row in rows:
            checked += 1
            try:
                event = load_model(AuditEvent, row["payload_json"])
                actual = hash_ref(self._audit_hash_payload(event)).hex_digest
                prior = event.prior_event_hash.hex_digest if event.prior_event_hash else None
                valid = (
                    event.event_hash.hex_digest == actual
                    and row["event_hash"] == actual
                    and row["prior_event_hash"] == prior
                    and ((checked == 1 and start_id is not None) or prior == expected_prior)
                )
            except Exception:
                valid = False
            if not valid:
                first_failure = row["audit_event_id"]
                break
            expected_prior = row["event_hash"]
        return AuditChainResult(
            tenant_id=tenant_id,
            status="pass" if first_failure is None else "fail",
            checked_count=checked,
            first_failure_id=first_failure,
            checked_at=self._guard.now(),
        )


def hash_ref_from_digest(digest: str):
    from cpdi_contracts import HashRef

    return HashRef(hex_digest=digest)


class _Principals:
    def __init__(self, repo: ApplicationRepositories) -> None:
        self._r = repo

    def resolve_bearer(self, bearer_token: SecretStr) -> Principal:
        return self._r.resolve_bearer(bearer_token)

    def get_principal(self, principal_id: str) -> Principal:
        return self._r.get_principal(principal_id)

    def create_api_client(
        self, request: CreateApiClientRequest, context: MutationContext
    ) -> ApiClientSecretOnce:
        return self._r.create_api_client(request, context)

    def revoke_api_client(self, api_client_id: str, context: MutationContext) -> ApiClientRecord:
        return self._r.revoke_api_client(api_client_id, context)


class _Authorization:
    def __init__(self, repo: ApplicationRepositories) -> None:
        self._r = repo

    def authorize(
        self, principal: Principal, action: str, resource: ResourceRef
    ) -> AuthorizationDecision:
        return self._r.authorize(principal, action, resource)

    def require(self, principal: Principal, action: str, resource: ResourceRef) -> None:
        self._r.require(principal, action, resource)


class _Cases:
    def __init__(self, repo: ApplicationRepositories) -> None:
        self._r = repo
        self._opportunities = OpportunityCases(repo)

    def save_opportunity(
        self, body: SaveOpportunityRequest, snapshot: BuyerSnapshot, context: MutationContext
    ) -> OpportunityCaseEvidence:
        return self._opportunities.save_opportunity(body, snapshot, context)

    def find_opportunity_replay(
        self, request: SaveOpportunityRequest, context: MutationContext
    ) -> OpportunityCaseEvidence | None:
        return self._opportunities.find_opportunity_replay(request, context)

    def get_opportunity(self, case_id: str, context: ReadContext) -> OpportunityCaseEvidence:
        return self._opportunities.get_opportunity(case_id, context)

    def get_opportunity_operation(
        self, operation_key: str, request_sha256: str, context: ReadContext
    ) -> OpportunityCaseEvidence:
        return self._opportunities.get_opportunity_operation(operation_key, request_sha256, context)

    def create(self, request: CreateCaseRequest, context: MutationContext) -> CaseDetail:
        return self._r.create_case(request, context)

    def get(self, case_id: str, context: ReadContext) -> CaseDetail:
        return self._r.get_case(case_id, context)

    def list(
        self, filters: CaseFilters, page: CursorPageRequest, context: ReadContext
    ) -> CursorPage[CaseSummary]:
        return self._r.list_cases(filters, page, context)

    def update(
        self, case_id: str, patch: UpdateCaseRequest, context: MutationContext
    ) -> CaseDetail:
        return self._r.update_case(case_id, patch, context)

    def add_note(
        self, case_id: str, request: AddCaseNoteRequest, context: MutationContext
    ) -> CaseNote:
        return self._r.add_note(case_id, request, context)

    def add_subject(
        self, case_id: str, request: AddCaseSubjectRequest, context: MutationContext
    ) -> CaseSubject:
        return self._r.add_subject(case_id, request, context)


class _CaseQuarantine:
    """Local operator extension, deliberately outside the HTTP CaseRepository API."""

    def __init__(self, repo: ApplicationRepositories) -> None:
        self._r = repo

    def set(
        self,
        case_id: str,
        context: MutationContext,
        *,
        expected_version: int,
        reason_code: str,
        expected_event_id: str | None,
        restore: bool = False,
    ) -> dict[str, Any]:
        return self._r.set_case_quarantine(
            case_id,
            context,
            expected_version=expected_version,
            reason_code=reason_code,
            expected_event_id=expected_event_id,
            restore=restore,
        )


class _Reports:
    def __init__(self, repo: ApplicationRepositories) -> None:
        self._r = repo

    def create(self, request: ReportRequest, context: MutationContext) -> ReportRequestState:
        return self._r.create_report(request, context)

    def get(self, report_id: ReportId, context: ReadContext) -> ReportRequestState:
        return self._r.get_report(report_id, context)

    def get_request(self, report_id: ReportId, context: ReadContext) -> ReportRequest:
        return self._r.get_report_request(report_id, context)

    def get_state(self, report_id: ReportId, context: ReadContext) -> ReportRequestState:
        return self._r.get_report_state(report_id, context)

    def list_pending(
        self, page: CursorPageRequest, context: ReadContext
    ) -> CursorPage[ReportRequestState]:
        return self._r.list_pending(page, context)

    def mark_running(
        self, report_id: ReportId, dagster_run_id: str, context: MutationContext
    ) -> ReportRequestState:
        return self._r.mark_report_running(report_id, dagster_run_id, context)

    def complete(self, result: ReportResult, context: MutationContext) -> ReportRequestState:
        return self._r.complete_report(result, context)

    def fail(
        self, report_id: ReportId, safe_code: str, context: MutationContext
    ) -> ReportRequestState:
        return self._r.fail_report(report_id, safe_code, context)


class _AgentRuns:
    def __init__(self, repo: ApplicationRepositories) -> None:
        self._r = repo

    def create(self, request: CreateAgentRunRequest, context: MutationContext) -> AgentRunState:
        return self._r.create_agent_run(request, context)

    def get(self, agent_run_id: AgentRunId, context: ReadContext) -> AgentRunState:
        return self._r.get_agent_run(agent_run_id, context)

    def mark_running(
        self, agent_run_id: AgentRunId, model: str, prompt_version: str
    ) -> AgentRunState:
        return self._r.mark_agent_running(agent_run_id, model, prompt_version)

    def append_tool_call(
        self, agent_run_id: AgentRunId, call: RecordedToolCall
    ) -> RecordedToolCall:
        return self._r.append_tool_call(agent_run_id, call)

    def complete(self, agent_run_id: AgentRunId, result: AgentRunResult) -> AgentRunState:
        return self._r.complete_agent_run(agent_run_id, result)

    def fail(self, agent_run_id: AgentRunId, safe_code: str) -> AgentRunState:
        return self._r.fail_agent_run(agent_run_id, safe_code)


class _Audit:
    def __init__(self, repo: ApplicationRepositories) -> None:
        self._r = repo

    def append(self, event: AuditEventInput, context: ReadContext | MutationContext) -> AuditEvent:
        return self._r.append_audit(event, context)

    def list_for_object(
        self,
        resource: ResourceRef,
        page: CursorPageRequest,
        context: ReadContext,
    ) -> CursorPage[AuditEvent]:
        return self._r.list_audit_for_object(resource, page, context)

    def verify_chain(self, tenant_id: str, start_id: str | None = None) -> AuditChainResult:
        return self._r.verify_chain(tenant_id, start_id)


class ApplicationSession:
    def __init__(self, guard: _SessionGuard) -> None:
        from cpdi_app_state.document_retention import DocumentRetentionRepository
        from cpdi_app_state.documents import DocumentRepository
        from cpdi_app_state.feedback import FeedbackRepository
        from cpdi_app_state.identity import IdentityRepository
        from cpdi_app_state.identity_mappings import IdentityMappingRepository
        from cpdi_app_state.kyb import KybRepository
        from cpdi_app_state.lifecycle import LifecycleRepository
        from cpdi_app_state.ownership import OwnershipRepository
        from cpdi_app_state.policies import PolicyRepository
        from cpdi_app_state.repeated_work import RepeatedWorkRepository

        # Usage metering, support and platform source operations (p05_0026-0027).
        from cpdi_app_state.report_views import ReportViewRepository
        from cpdi_app_state.review_queue import ReviewQueueRepository
        from cpdi_app_state.screening_usage import ScreeningUsageRepository
        from cpdi_app_state.service_accounts import ServiceAccountRepository
        from cpdi_app_state.source_generation_audit import SourceGenerationAuditRepository
        from cpdi_app_state.source_incidents import SourceIncidentRepository
        from cpdi_app_state.source_operations import SourceOperationRepository
        from cpdi_app_state.source_probes import SourceProbeRepository
        from cpdi_app_state.support import SupportRepository
        from cpdi_app_state.usage import UsageRepository
        from cpdi_app_state.webhooks import WebhookRepository
        from cpdi_app_state.workflow_identity import WorkflowDirectoryRepository
        from cpdi_app_state.workflows import WorkflowRepository

        repository = ApplicationRepositories(guard)
        self.workflows = WorkflowRepository(repository)
        self.screening_usage = ScreeningUsageRepository(repository)
        self.report_views = ReportViewRepository(repository)
        self.report_retention = ReportRetentionRepository(repository)
        self.identity = IdentityRepository(repository)
        self.lifecycle = LifecycleRepository(repository)
        self.policies = PolicyRepository(repository)
        self.feedback = FeedbackRepository(repository)
        self.review_queue = ReviewQueueRepository(repository)
        self.service_accounts = ServiceAccountRepository(repository)
        self.workflow_directory = WorkflowDirectoryRepository(repository)
        self.identity_mappings = IdentityMappingRepository(repository)
        self.webhooks = WebhookRepository(repository)
        self.repeated_work = RepeatedWorkRepository(repository)
        from cpdi_app_state.private_lists import (
            PrivateListRepository,
            WorkflowPrivateListRepository,
        )

        self.private_lists = PrivateListRepository(repository)
        from cpdi_app_state.private_list_retention import PrivateListRetentionRepository

        self.private_list_retention = PrivateListRetentionRepository(repository)
        self.workflow_private_lists = WorkflowPrivateListRepository(repository)
        from cpdi_app_state.investigations import InvestigationRepository

        self.investigations = InvestigationRepository(repository)
        # Workspace productivity: private drafts and the complete case library.
        from cpdi_app_state.workspace import CaseLibraryRepository, DraftRepository

        self.drafts = DraftRepository(repository)
        self.case_library = CaseLibraryRepository(repository)
        from cpdi_app_state.unfinished_work import UnfinishedWorkRepository

        self.unfinished_work = UnfinishedWorkRepository(repository)
        from cpdi_app_state.case_assignment import CaseAssignmentRepository

        self.case_assignments = CaseAssignmentRepository(repository)
        self.usage = UsageRepository(repository)
        self.support = SupportRepository(repository)
        self.source_operations = SourceOperationRepository(repository)
        self.source_incidents = SourceIncidentRepository(repository)
        self.source_probes = SourceProbeRepository(repository)
        self.source_generation_audit = SourceGenerationAuditRepository(repository)
        # Customer documents, KYB requests and declared ownership (P05 0020-0022).
        self.documents = DocumentRepository(repository)
        self.document_retention = DocumentRetentionRepository(repository)
        self.kyb = KybRepository(repository)
        self.ownership = OwnershipRepository(repository)
        self.principals = _Principals(repository)
        self.authorization = _Authorization(repository)
        self.cases = _Cases(repository)
        self.case_quarantine = _CaseQuarantine(repository)
        self.reports = _Reports(repository)
        self.agent_runs = _AgentRuns(repository)
        self.audit = _Audit(repository)


_preview = ContextVar("public_preview", default=False)


@contextmanager
def preview_reads():
    """Enable worker-local statement reuse for read-only public preview calls."""
    token = _preview.set(True)
    try:
        yield
    finally:
        _preview.reset(token)


class SQLiteApplicationState:
    """P05 state owner. Callers receive guarded sessions, never a database handle."""

    def __init__(
        self,
        db_path: Path,
        *,
        clock: Any,
        id_factory: Any,
        pepper_file: Path,
        migrations_dir: Path | None = None,
        production: bool = False,
        busy_timeout_ms: int = 5_000,
        token_factory: TokenFactory | None = None,
    ) -> None:
        self._clock = clock
        self._id_factory = id_factory
        self._pepper_file = Path(pepper_file).resolve(strict=False)
        self._production = production
        self._password_hash = PasswordHash.recommended()
        self._preview_reader = threading.local()
        self._bearer_proofs = BearerProofCache()
        self._token_factory = token_factory or (lambda: secrets.token_urlsafe(32))
        self._database = ApplicationDatabase(
            db_path,
            migrations_dir=migrations_dir,
            production=production,
            busy_timeout_ms=busy_timeout_ms,
        )

    def report_publication_root(self) -> Path:
        """Canonical shared-volume namespace; no database handle leaves P05."""
        path = self._database.path
        if (
            not path.is_absolute()
            or path != path.resolve()
            or not path.is_file()
            or path.stat().st_nlink != 1
        ):
            raise DependencyUnavailable(
                "Report publication fence is unavailable.", code="REPORT_FENCE_UNAVAILABLE"
            )
        return path.parent / ("." + path.name + ".report-publication")

    def initialize(self) -> MigrationSummary:
        summary = self._database.initialize(self._clock.now_utc())
        with self._database.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                for role, permissions in ROLE_PERMISSIONS.items():
                    connection.execute(
                        "INSERT OR IGNORE INTO identity_role VALUES (?, ?, 1)",
                        (role, role.replace("_", " ").title()),
                    )
                    for permission in permissions:
                        connection.execute(
                            "INSERT OR IGNORE INTO identity_permission VALUES (?, ?)",
                            (permission, permission),
                        )
                        connection.execute(
                            "INSERT OR IGNORE INTO identity_role_permission VALUES (?, ?)",
                            (role, permission),
                        )
                connection.execute("COMMIT")
            except Exception:
                connection.execute("ROLLBACK")
                raise
        return summary

    def bootstrap_tenant(self, tenant_id: str, admin_principal_id: str) -> None:
        """Create the first tenant administrator during trusted deployment setup."""
        now = self._clock.now_utc()
        permissions = permissions_for_roles(["platform_admin"])
        with self._database.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                connection.execute(
                    "INSERT OR IGNORE INTO identity_tenant VALUES (?, 'active', ?)",
                    (tenant_id, utc_text(now)),
                )
                existing = connection.execute(
                    "SELECT tenant_id, principal_type FROM identity_principal "
                    "WHERE principal_id = ?",
                    (admin_principal_id,),
                ).fetchone()
                if existing and (
                    existing["tenant_id"] != tenant_id or existing["principal_type"] != "user"
                ):
                    raise Conflict("Bootstrap principal already has a different identity.")
                connection.execute(
                    "INSERT OR IGNORE INTO identity_principal VALUES (?, 'user', ?, ?, ?, 1, ?)",
                    (
                        admin_principal_id,
                        tenant_id,
                        canonical_json_dumps(["platform_admin"]),
                        canonical_json_dumps(permissions),
                        utc_text(now),
                    ),
                )
                connection.execute("COMMIT")
            except Exception:
                connection.execute("ROLLBACK")
                raise

    def register_internal_service(self, principal_id: str) -> None:
        """Register a local callback/sensor identity during trusted deployment setup."""
        now = self._clock.now_utc()
        roles = ["internal_service"]
        permissions = permissions_for_roles(roles)
        with self._database.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                connection.execute(
                    "INSERT OR IGNORE INTO identity_principal "
                    "VALUES (?, 'internal_service', NULL, ?, ?, 1, ?)",
                    (
                        principal_id,
                        canonical_json_dumps(roles),
                        canonical_json_dumps(permissions),
                        utc_text(now),
                    ),
                )
                # Trusted startup upgrades the code-owned service role, while
                # preserving explicit revocation and never converting a user.
                connection.execute(
                    "UPDATE identity_principal SET permissions_json=? "
                    "WHERE principal_id=? AND principal_type='internal_service' "
                    "AND tenant_id IS NULL AND active=1 AND roles_json=?",
                    (canonical_json_dumps(permissions), principal_id, canonical_json_dumps(roles)),
                )
                connection.execute("COMMIT")
            except Exception:
                connection.execute("ROLLBACK")
                raise

    def _guard(
        self,
        connection: sqlite3.Connection,
        writable: bool,
        context: ApplicationContext,
    ) -> _SessionGuard:
        return _SessionGuard(
            connection=connection,
            writable=writable,
            context=context,
            clock=self._clock,
            id_factory=self._id_factory,
            password_hash=self._password_hash,
            bearer_proofs=self._bearer_proofs,
            pepper_file=self._pepper_file,
            token_factory=self._token_factory,
            production=self._production,
        )

    @contextmanager
    def _read_connection(self):
        if not _preview.get():
            with self._database.connection() as connection:
                yield connection
            return
        # SQLite connections stay on their creating worker. Take the handle
        # out while leased, so even a nested read cannot share a transaction.
        worker = self._preview_reader
        path = self._database.path
        info = path.stat()
        identity = (info.st_dev, info.st_ino)
        cached = getattr(worker, "idle", None)
        worker.idle = None
        if cached and (cached[0] != identity or time.monotonic() >= cached[1]):
            cached[2].close()
            cached = None
        if cached is None:
            connection = self._database.connect()
            connection.execute("PRAGMA cache_size=-2048")
            cached = identity, time.monotonic() + 60, connection
        try:
            yield cached[2]
        except BaseException:
            cached[2].close()
            raise
        if worker.idle is None and not cached[2].in_transaction:
            worker.idle = cached
        else:
            cached[2].close()

    @contextmanager
    def read(self, context: ReadContext) -> Iterator[ApplicationSession]:
        # Every read, including the second capability check, gets a new
        # transaction. Decisions, principals and result data are never pooled.
        with self._read_connection() as connection:
            guard = self._guard(connection, False, context)
            try:
                connection.execute("PRAGMA query_only = ON")
                connection.execute("BEGIN")
                yield ApplicationSession(guard)
            finally:
                guard.active = False
                if connection.in_transaction:
                    connection.execute("ROLLBACK")

    @contextmanager
    def write(self, context: MutationContext) -> Iterator[ApplicationSession]:
        if not context.idempotency_key:
            raise ContractViolation(
                "Application writes require an idempotency key.",
                code="IDEMPOTENCY_KEY_REQUIRED",
            )
        connection = self._database.connect()
        guard = self._guard(connection, True, context)
        try:
            connection.execute("BEGIN IMMEDIATE")
            yield ApplicationSession(guard)
            connection.execute("COMMIT")
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            guard.active = False
            connection.close()

    def integrity_check(self) -> IntegrityCheckResult:
        return self._database.integrity_check(self._clock.now_utc())

    def quick_integrity_check(self) -> IntegrityCheckResult:
        return self._database.integrity_check(self._clock.now_utc(), quick=True)


class SQLitePendingReportRequestService:
    """Read-only P21 facade; it cannot acquire an application write session."""

    def __init__(self, state: SQLiteApplicationState, context: ReadContext) -> None:
        self._state = state
        self._context = context

    @property
    def read_context(self) -> ReadContext:
        """Return the fixed internal context used by this read-only facade."""

        return self._context

    def list_pending(
        self,
        page: CursorPageRequest,
        context: ReadContext,
    ) -> CursorPage[ReportRequestState]:
        if context != self._context:
            raise Forbidden("Pending-report context changed.", code="CONTEXT_MISMATCH")
        with self._state.read(context) as session:
            return session.reports.list_pending(page, context)

    def get_request(self, report_id: ReportId, context: ReadContext) -> ReportRequest:
        """Return one request without exposing a writable P05 session."""

        if context != self._context:
            raise Forbidden("Pending-report context changed.", code="CONTEXT_MISMATCH")
        with self._state.read(context) as session:
            return session.reports.get_request(report_id, context)

    def get_state(self, report_id: ReportId, context: ReadContext) -> ReportRequestState:
        """Read current state for idempotent worker replays."""

        if context != self._context:
            raise Forbidden("Pending-report context changed.", code="CONTEXT_MISMATCH")
        with self._state.read(context) as session:
            return session.reports.get_state(report_id, context)


__all__ = ["SQLiteApplicationState", "SQLitePendingReportRequestService", "TokenFactory"]
