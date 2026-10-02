"""Lost-reply recovery through real P05 identity, workflow and API authorization."""

import sqlite3
from dataclasses import replace
from uuid import uuid4

from fastapi.testclient import TestClient
from test_operations_routes import relationship_case

from cpdi_api import create_app
from cpdi_api.identity_routes import SESSION_COOKIE, OIDCConfiguration
from cpdi_contracts import MutationContext, ReadContext, canonical_json_hash
from cpdi_contracts.identity import InviteMember, UpdateMember, VerifiedIdentity
from cpdi_contracts.workflows import UpdateWorkRequest

ORIGIN = "https://api.example.test"


def context(actor, key):
    return MutationContext(
        trace_id="workflow-recovery-test",
        tenant_id="tenant-a",
        principal_id=actor,
        purpose_code="isolated_test",
        idempotency_key=key,
    )


def member_login(bundle, claims, invitation=None):
    invitation_token = invitation.token.get_secret_value() if invitation else None
    with bundle.state.read(ReadContext(trace_id="workflow-recovery-login")) as session:
        target = session.identity.login_target(
            claims, invite_token=invitation_token, tenant_id="tenant-a"
        )
    ctx = context(target.principal_id, str(uuid4()))
    with bundle.state.write(ctx) as session:
        return session.identity.complete_login(
            claims, ctx, invite_token=invitation_token, tenant_id="tenant-a"
        )


def use_session(client, login):
    client.cookies.clear()
    client.cookies.set(SESSION_COOKIE, login.token.get_secret_value())
    return {"Origin": ORIGIN, "X-CSRF-Token": login.csrf_token.get_secret_value()}


def test_lost_committed_reply_role_downgrade_and_exact_receipt_recovery(api_bundle):
    work = relationship_case(api_bundle)
    ctx = context("admin-a", "invite-workflow-reviewer")
    with api_bundle.state.write(ctx) as session:
        invitation = session.identity.invite(
            InviteMember(email="workflow-reader@example.test", role="analyst"), ctx
        )
    # Verified identity fixture enters through the normal P05 login transaction;
    # this test does not claim an external provider or customer login acceptance.
    claims = VerifiedIdentity(
        issuer="https://identity.example.test",
        subject="workflow-recovery-reader",
        email="workflow-reader@example.test",
        email_verified=True,
    )
    login = member_login(api_bundle, claims, invitation)
    configuration = OIDCConfiguration(
        issuer=claims.issuer,
        client_id="isolated-workflow-client",
        client_secret="isolated-workflow-secret",  # noqa: S106
        cookie_secret="isolated-workflow-cookie-key-" * 3,
        public_origin=ORIGIN,
        callback_url=ORIGIN + "/v1/auth/callback",
    )
    app = create_app(
        api_bundle.settings.model_copy(
            update={"max_request_bytes": 8192, "cors_allowed_origins": [ORIGIN]}
        ),
        replace(api_bundle.services, customer_identity=configuration),
    )
    body = UpdateWorkRequest(
        expected_revision=work.revision,
        content=work.content.model_copy(update={"note": "Isolated accepted edit"}),
    ).model_dump(mode="json")
    key = str(uuid4())
    digest = canonical_json_hash({"action": f"update:{work.case_id}", "body": body})
    operation = f"/v1/workflow-operations/{key}?request_sha256={digest}"
    path = f"/v1/workflows/{work.case_id}"
    with TestClient(app, base_url=ORIGIN) as client:
        headers = use_session(client, login)
        absent = client.get(operation)
        assert absent.status_code == 404
        assert absent.json()["error"]["code"] == "WORK_OPERATION_NOT_FOUND"
        # The server commits; deliberately do not consume its response body.
        assert (
            client.post(path, json=body, headers={**headers, "Idempotency-Key": key}).status_code
            == 200
        )
        with sqlite3.connect(api_bundle.settings.app_db_path) as db:
            rows_before = db.execute(
                "SELECT revision,sha256,payload_json FROM work_revision "
                "WHERE case_id=? ORDER BY revision",
                (work.case_id,),
            ).fetchall()
        assert [row[0] for row in rows_before] == [1, 2]
        ctx = context("admin-a", "downgrade-workflow-reader")
        with api_bundle.state.write(ctx) as session:
            session.identity.update_member(
                login.principal_id,
                UpdateMember(role="viewer", active=True, expected_version=1),
                ctx,
            )
        # The old session is revoked, so even recovery cannot infer absence.
        expired = client.get(operation)
        assert expired.status_code == 401
        assert expired.json()["error"]["code"] == "SESSION_INVALID"
        headers = use_session(client, member_login(api_bundle, claims))
        refused = client.post(path, json=body, headers={**headers, "Idempotency-Key": key})
        assert refused.status_code == 403
        assert refused.json()["error"]["code"] == "PERMISSION_DENIED"
        # Current read authority can recover the original command without write
        # authority. Neither the role change nor retry erased its receipt.
        recovered = client.get(operation)
        assert recovered.status_code == 200, recovered.text
        value = recovered.json()
        assert value["revision"] == 2 and value["content"]["note"] == body["content"]["note"]
        assert value["sha256"] == rows_before[-1][1]
        assert client.get(path, params={"revision": 2}).json() == value
        assert client.get(operation, headers=api_bundle.auth).status_code == 409
        with sqlite3.connect(api_bundle.settings.app_db_path) as db:
            assert (
                db.execute(
                    "SELECT revision,sha256,payload_json FROM work_revision "
                    "WHERE case_id=? ORDER BY revision",
                    (work.case_id,),
                ).fetchall()
                == rows_before
            )
            assert (
                db.execute(
                    "SELECT count(*) FROM work_operation WHERE tenant_id=? AND key_hash=?",
                    ("tenant-a", canonical_json_hash(key)),
                ).fetchone()[0]
                == 1
            )


def test_validation_absence_is_distinct_from_unauthorized_recovery(api_bundle):
    work = relationship_case(api_bundle)
    body = UpdateWorkRequest(expected_revision=work.revision + 1, content=work.content).model_dump(
        mode="json"
    )
    key = str(uuid4())
    digest = canonical_json_hash({"action": f"update:{work.case_id}", "body": body})
    operation = f"/v1/workflow-operations/{key}?request_sha256={digest}"
    settings = api_bundle.settings.model_copy(update={"max_request_bytes": 8192})
    with TestClient(create_app(settings, api_bundle.services), base_url=ORIGIN) as client:
        rejected = client.post(
            f"/v1/workflows/{work.case_id}",
            json=body,
            headers={**api_bundle.auth, "Idempotency-Key": key},
        )
        assert rejected.status_code == 409
        assert rejected.json()["error"]["code"] == "VERSION_CONFLICT"
        assert client.get(operation).status_code == 401
        absent = client.get(operation, headers=api_bundle.auth)
        assert absent.status_code == 404
        assert absent.json()["error"]["code"] == "WORK_OPERATION_NOT_FOUND"
        current = client.get(f"/v1/workflows/{work.case_id}", headers=api_bundle.auth).json()
        assert current["sha256"] == work.sha256 and current["revision"] == work.revision
