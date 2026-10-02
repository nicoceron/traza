"""Trusted-host issuance of an expired public viewer's replacement via P05.

This does not bootstrap authority, migrate state, update Kubernetes, or transmit
credentials. The operator owns the authenticated host and explicit handoff.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import stat
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pydantic import SecretStr

from cpdi_app_state import ROLE_PERMISSIONS, SQLiteApplicationState
from cpdi_contracts import (
    AuditEventInput,
    CreateApiClientRequest,
    MutationContext,
    ResourceRef,
    Unauthorized,
)

ACTION = "public_reader.rotate_expired"


class RotationRefused(RuntimeError):
    """Safe operator-facing reason; never include a credential in this message."""


class _Clock:
    def now_utc(self):
        return datetime.now(UTC)


class _Ids:
    def new_uuid(self):
        return str(uuid.uuid4())


def _regular(path: Path, *, private=False):
    value = path.lstat()
    if (
        not stat.S_ISREG(value.st_mode)
        or value.st_nlink != 1
        or (private and (stat.S_IMODE(value.st_mode) != 0o600 or value.st_uid != os.getuid()))
    ):
        raise RotationRefused("ROTATION_FILE_UNSAFE")


def _sync_directory(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _write_once(path, payload):
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "wb") as output:
        output.write(payload)
        output.flush()
        os.fsync(output.fileno())
    _sync_directory(path.parent)


def _metadata(database, tenant, predecessor, now):
    # Read-only metadata while P05 holds BEGIN IMMEDIATE: another writer cannot
    # replace authority or race the predecessor's one-rotation audit check.
    with sqlite3.connect(database.as_uri() + "?mode=ro", uri=True) as db:
        db.row_factory = sqlite3.Row
        row = db.execute(
            "SELECT c.*,p.permissions_json,p.roles_json AS principal_roles,"
            "p.active AS principal_active,p.tenant_id AS principal_tenant,"
            "p.principal_type FROM identity_api_client c JOIN identity_principal p "
            "ON p.principal_id=c.api_client_id WHERE c.api_client_id=?",
            (predecessor,),
        ).fetchone()
        if (
            row is None
            or row["tenant_id"] != tenant
            or row["principal_tenant"] != tenant
            or row["principal_type"] != "api_client"
            or not row["active"]
            or not row["principal_active"]
            or row["revoked_at"] is not None
            or json.loads(row["roles_json"]) != ["viewer"]
            or json.loads(row["principal_roles"]) != ["viewer"]
            or sorted(json.loads(row["permissions_json"])) != sorted(ROLE_PERMISSIONS["viewer"])
            or db.execute(
                "SELECT 1 FROM identity_tenant WHERE tenant_id=? AND status='active'", (tenant,)
            ).fetchone()
            is None
            or db.execute(
                "SELECT 1 FROM identity_service_account WHERE api_client_id=?", (predecessor,)
            ).fetchone()
            is not None
        ):
            raise RotationRefused("PREDECESSOR_NOT_ACTIVE_LEGACY_VIEWER")
        try:
            expires = datetime.fromisoformat(row["expires_at"])
            expired = expires.tzinfo is not None and expires <= now
        except (ValueError, TypeError):
            expired = False
        if not expired:
            raise RotationRefused("PREDECESSOR_NOT_EXPIRED")
        if db.execute(
            "SELECT 1 FROM audit_audit_event WHERE tenant_id=? AND resource_type='api_client' "
            "AND resource_id=? AND json_extract(payload_json,'$.event.action')=? LIMIT 1",
            (tenant, predecessor, ACTION),
        ).fetchone():
            raise RotationRefused("PREDECESSOR_ROTATION_ALREADY_RECORDED")
        return expires.isoformat()


def rotate(
    *,
    database: Path,
    pepper_file: Path,
    tenant: str,
    operator: str,
    predecessor: str,
    predecessor_token_file: Path,
    handoff_dir: Path,
    request_key: str,
    clock=None,
):
    """Return only a secret-free receipt; a once-only token stays in the private directory."""
    database = database.absolute()
    _regular(database)
    _regular(pepper_file, private=True)
    _regular(predecessor_token_file, private=True)
    raw = predecessor_token_file.read_bytes()
    if not 1 <= len(raw) <= 4096:
        raise RotationRefused("PREDECESSOR_TOKEN_INVALID")
    try:
        token = raw.decode("ascii")
    except UnicodeDecodeError:
        raise RotationRefused("PREDECESSOR_TOKEN_INVALID") from None
    if (
        token.partition(".")[0] != predecessor
        or "." not in token
        or any(c.isspace() for c in token)
    ):
        raise RotationRefused("PREDECESSOR_TOKEN_ID_MISMATCH")
    clock = clock or _Clock()
    context = MutationContext(
        trace_id=request_key,
        tenant_id=tenant,
        principal_id=operator,
        purpose_code="public_reader_rotation",
        idempotency_key=request_key,
        reason="Replace the expired server-only public viewer for a finite 30-day lifetime.",
    )
    # Exclusive private directory journals every attempt, including a crash. A
    # leftover directory must be reconciled; it is never silently overwritten.
    handoff_dir.mkdir(mode=0o700)
    # fsGroup-backed Kubernetes emptyDir can inherit setgid even for mkdir0700.
    # Normalize only this newly created, owned directory through its descriptor;
    # never relax the final owner-only mode or modify an existing handoff.
    descriptor = os.open(handoff_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        created = os.fstat(descriptor)
        if created.st_uid != os.getuid() or not stat.S_ISDIR(created.st_mode):
            raise RotationRefused("HANDOFF_DIRECTORY_UNSAFE")
        os.fchmod(descriptor, 0o700)
        if stat.S_IMODE(os.fstat(descriptor).st_mode) != 0o700:
            raise RotationRefused("HANDOFF_DIRECTORY_UNSAFE")
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    _sync_directory(handoff_dir.parent)
    _write_once(
        handoff_dir / "intent.json",
        json.dumps(
            {
                "tenant_id": tenant,
                "operator": operator,
                "predecessor": predecessor,
                "request_key": request_key,
                "state": "unresolved",
            },
            sort_keys=True,
        ).encode(),
    )
    state = SQLiteApplicationState(
        database,
        clock=clock,
        id_factory=_Ids(),
        pepper_file=pepper_file,
        production=True,
    )
    # Deliberately no initialize/bootstrap and no direct SQL mutations.
    with state.write(context) as session:
        principal = session.principals.get_principal(operator)
        if (
            not principal.active
            or principal.tenant_id != tenant
            or principal.principal_type != "user"
        ):
            raise RotationRefused("OPERATOR_NOT_CURRENT_TENANT_USER")
        resource = ResourceRef(resource_type="tenant", resource_id=tenant, tenant_id=tenant)
        session.authorization.require(principal, "api_client:create", resource)
        now = clock.now_utc()
        prior_expiry = _metadata(database, tenant, predecessor, now)
        try:
            session.principals.resolve_bearer(SecretStr(token))
        except Unauthorized:
            pass
        else:
            raise RotationRefused("PREDECESSOR_STILL_AUTHENTICATES")
        issued = session.principals.create_api_client(
            CreateApiClientRequest(
                tenant_id=tenant,
                display_name="Server-only public reader",
                roles=["viewer"],
                expires_at=now + timedelta(days=30),
            ),
            context,
        )
        accepted = session.principals.resolve_bearer(issued.bearer_token)
        if accepted.roles != ["viewer"] or sorted(accepted.permissions) != sorted(
            ROLE_PERMISSIONS["viewer"]
        ):
            raise RotationRefused("REPLACEMENT_SCOPE_MISMATCH")
        receipt = {
            "tenant_id": tenant,
            "operator": operator,
            "request_key": request_key,
            "predecessor": predecessor,
            "predecessor_expires_at": prior_expiry,
            "replacement": issued.client.api_client_id,
            "created_at": issued.client.created_at.isoformat(),
            "expires_at": issued.client.expires_at.isoformat(),
            "roles": ["viewer"],
            "predecessor_authenticates": False,
            "replacement_authenticates": True,
        }
        event = session.audit.append(
            AuditEventInput(
                event_type="credential_rotation",
                action=ACTION,
                resource=ResourceRef(
                    resource_type="api_client", resource_id=predecessor, tenant_id=tenant
                ),
                decision="allowed",
                reason_code="PUBLIC_READER_EXPIRED",
                metadata=receipt,
            ),
            context,
        )
        receipt.update(
            audit_event_id=event.audit_event_id, audit_event_sha256=event.event_hash.hex_digest
        )
        _write_once(
            handoff_dir / "public-reader.bearer", issued.bearer_token.get_secret_value().encode()
        )
        _write_once(handoff_dir / "prepared.json", json.dumps(receipt, sort_keys=True).encode())
    # This file is the only success marker. On uncertainty, keep the directory
    # and reconcile its replacement against P05; never rerun to mint blindly.
    receipt["committed"] = True
    _write_once(handoff_dir / "receipt.json", json.dumps(receipt, sort_keys=True).encode())
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("database", "pepper-file", "predecessor-token-file", "handoff-dir"):
        parser.add_argument("--" + name, type=Path, required=True)
    for name in ("tenant", "operator", "predecessor", "request-key"):
        parser.add_argument("--" + name, required=True)
    args = parser.parse_args()
    try:
        receipt = rotate(**vars(args))
    except Exception as error:
        # No traceback or arbitrary exception message can expose sensitive input.
        code = str(error) if isinstance(error, RotationRefused) else type(error).__name__
        print(json.dumps({"status": "refused_or_uncertain", "code": code}))
        return 1
    print(json.dumps(receipt, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
