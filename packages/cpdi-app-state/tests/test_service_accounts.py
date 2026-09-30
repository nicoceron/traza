"""Scoped service credentials in isolated temporary state only."""

import json

import pytest
from test_app_state import initialized_state, mutation, read

from cpdi_contracts import Conflict, ContractViolation, Forbidden, NotFound, Unauthorized
from cpdi_contracts.service_accounts import CreateServiceAccount


def request(**changes):
    return CreateServiceAccount(
        display_name="Isolated case reader",
        scopes=["case:read"],
        expires_in_days=7,
        reason="Read case status for the approved integration",
        **changes,
    )


def issue(state, key="issue-service-account", body=None):
    ctx = mutation(key=key)
    with state.write(ctx) as session:
        return session.service_accounts.create(body or request(), ctx)


def test_existing_engine_scoped_secret_once_receipt_and_revocation(tmp_path):
    state = initialized_state(tmp_path)
    created = issue(state)
    token = created.bearer_token
    client = created.receipt.account
    assert created.receipt.replayed is False and client.scopes == ["case:read"]
    assert issue(state).bearer_token is None
    assert issue(state).receipt.account == client
    with state.read(read()) as session:
        principal = session.principals.resolve_bearer(token)
        assert principal.permissions == ["case:read"] and principal.roles == []
        assert session.service_accounts.operation("issue-service-account", read()).account == client
    with state._database.connection() as db:
        assert token.get_secret_value() not in "".join(db.iterdump())
    ctx = mutation(key="revoke-service-account")
    with state.write(ctx) as session:
        receipt = session.service_accounts.revoke(
            client.api_client_id, "Integration is no longer needed", ctx
        )
        assert not receipt.account.usable and receipt.account.blocked_reason == "revoked"
        assert session.service_accounts.revoke(
            client.api_client_id, "Integration is no longer needed", ctx
        ).replayed
    with state.read(read()) as session:
        with pytest.raises(Unauthorized):
            session.principals.resolve_bearer(token)
    with pytest.raises(Conflict):
        issue(
            state,
            body=CreateServiceAccount(
                display_name="Other integration",
                scopes=["case:read"],
                reason="A different planned integration",
            ),
        )


def test_tenant_boundary_and_receipt_actor_boundary(tmp_path):
    state = initialized_state(tmp_path)
    account = issue(state).receipt.account
    other = read("tenant-b", "admin-b")
    with state.read(other) as session:
        with pytest.raises(NotFound):
            session.service_accounts.get(account.api_client_id, other)
        with pytest.raises(NotFound):
            session.service_accounts.operation("issue-service-account", other)
        assert session.service_accounts.list(other) == []
    with state._database.connection() as db:
        db.execute(
            "INSERT INTO identity_principal SELECT "
            "'second-admin',principal_type,tenant_id,roles_json,permissions_json,active,created_at "
            "FROM identity_principal WHERE principal_id='admin-a'"
        )
    with state.read(read(principal="second-admin")) as session:
        with pytest.raises(NotFound):
            session.service_accounts.operation(
                "issue-service-account", read(principal="second-admin")
            )


@pytest.mark.parametrize(
    "change",
    ["tenant", "issuer_disabled", "issuer_scope", "credential_expiry", "principal_disabled"],
)
def test_existing_bearer_resolution_revalidates_live_authority(tmp_path, change):
    state = initialized_state(tmp_path)
    created = issue(state)
    with state._database.connection() as db:
        if change == "tenant":
            db.execute("UPDATE identity_tenant SET status='offboarded' WHERE tenant_id='tenant-a'")
        if change == "issuer_disabled":
            db.execute("UPDATE identity_principal SET active=0 WHERE principal_id='admin-a'")
        if change == "issuer_scope":
            db.execute(
                "UPDATE identity_principal SET "
                "permissions_json='[\"service_account:manage\"]' WHERE principal_id='admin-a'"
            )
        if change == "credential_expiry":
            db.execute(
                "UPDATE identity_api_client SET expires_at='2000-01-01' WHERE api_client_id=?",
                (created.receipt.account.api_client_id,),
            )
        if change == "principal_disabled":
            db.execute(
                "UPDATE identity_principal SET active=0 WHERE principal_id=?",
                (created.receipt.account.api_client_id,),
            )
    with state.read(read()) as session:
        with pytest.raises(Unauthorized):
            session.principals.resolve_bearer(created.bearer_token)


def test_least_privilege_contract_and_manager_scope_recheck(tmp_path):
    state = initialized_state(tmp_path)
    for scopes in (
        ["*"],
        ["membership:manage"],
        ["report:create"],
        ["case:write"],
        ["case:read", "case:read"],
    ):
        with pytest.raises(ValueError):
            CreateServiceAccount(
                display_name="Bad scope", scopes=scopes, reason="Integration permission test"
            )
    with state._database.connection() as db:
        db.execute(
            "UPDATE identity_principal SET permissions_json=? WHERE principal_id='admin-a'",
            (
                json.dumps(
                    [
                        "service_account:manage",
                        "api_client:create",
                        "api_client:revoke",
                        "catalog:read",
                    ]
                ),
            ),
        )
    with pytest.raises(Forbidden):
        issue(state)
    with state._database.connection() as db:
        assert db.execute("SELECT count(*) FROM identity_service_account").fetchone()[0] == 0


@pytest.mark.parametrize(
    "column,value",
    [("permissions_json", '["case:read","case:write"]'), ("roles_json", '["analyst"]')],
)
def test_managed_bearer_rejects_scope_or_role_drift(tmp_path, column, value):
    state = initialized_state(tmp_path)
    created = issue(state)
    with state._database.connection() as db:
        db.execute(
            f"UPDATE identity_principal SET {column}=? WHERE principal_id=?",  # noqa: S608 - fixed parameterized test columns
            (value, created.receipt.account.api_client_id),
        )
    with state.read(read()) as session:
        with pytest.raises(Unauthorized):
            session.principals.resolve_bearer(created.bearer_token)
        assert (
            session.service_accounts.get(
                created.receipt.account.api_client_id, read()
            ).blocked_reason
            == "scope_drift"
        )


def test_membership_role_endpoint_cannot_promote_a_service_account(tmp_path):
    from cpdi_contracts.identity import UpdateMember

    state = initialized_state(tmp_path)
    created = issue(state)
    ctx = mutation(key="forbidden-service-promotion")
    with state.write(ctx) as session:
        with pytest.raises(NotFound):
            session.identity.update_member(
                created.receipt.account.api_client_id,
                UpdateMember(role="workspace_admin", active=True, expected_version=1),
                ctx,
            )
    with state.read(read()) as session:
        assert session.principals.resolve_bearer(created.bearer_token).permissions == ["case:read"]


def test_token_engine_role_metadata_cannot_widen_managed_account(tmp_path):
    state = initialized_state(tmp_path)
    created = issue(state)
    with state._database.connection() as db:
        db.execute(
            "UPDATE identity_api_client SET roles_json='[\"workspace_admin\"]' "
            "WHERE api_client_id=?",
            (created.receipt.account.api_client_id,),
        )
    with state.read(read()) as session:
        with pytest.raises(Unauthorized):
            session.principals.resolve_bearer(created.bearer_token)


def test_manager_expiry_invalidates_managed_account_at_first_microsecond(tmp_path):
    from datetime import UTC, datetime, timedelta

    from cpdi_contracts import CreateApiClientRequest

    state = initialized_state(tmp_path)
    deadline = datetime(2026, 8, 28, tzinfo=UTC)
    ctx = mutation(key="expiring-manager")
    with state.write(ctx) as session:
        manager = session.principals.create_api_client(
            CreateApiClientRequest(
                tenant_id="tenant-a",
                display_name="Isolated manager",
                roles=["workspace_admin"],
                expires_at=deadline,
            ),
            ctx,
        )
    ctx = mutation(principal=manager.client.api_client_id, key="managed-by-expiring-issuer")
    with state.write(ctx) as session:
        created = session.service_accounts.create(request(), ctx)
    state._clock.value = deadline + timedelta(microseconds=1)
    with state.read(read()) as session:
        assert (
            session.service_accounts.get(
                created.receipt.account.api_client_id, read()
            ).blocked_reason
            == "issuer_authority"
        )
        with pytest.raises(Unauthorized):
            session.principals.resolve_bearer(created.bearer_token)


def test_expired_accounts_are_unusable_and_release_capacity_at_first_microsecond(tmp_path):
    from datetime import UTC, datetime, timedelta

    state = initialized_state(tmp_path)
    for index in range(50):
        created = issue(state, key=f"capacity-{index}")
    with pytest.raises(ContractViolation):
        issue(state, key="capacity-overflow")
    deadline = datetime(2026, 8, 28, tzinfo=UTC)
    with state._database.connection() as db:
        db.execute(
            "UPDATE identity_api_client SET expires_at=? WHERE api_client_id IN "
            "(SELECT api_client_id FROM identity_service_account)",
            ("2026-08-28T00:00:00Z",),
        )
    state._clock.value = deadline + timedelta(microseconds=1)
    with state.read(read()) as session:
        assert (
            session.service_accounts.get(
                created.receipt.account.api_client_id, read()
            ).blocked_reason
            == "expired"
        )
    assert issue(state, key="capacity-after-expiry").receipt.account.usable


def test_whole_second_issuer_expiry_revokes_dependent_credential(tmp_path):
    from datetime import UTC, datetime, timedelta

    from cpdi_contracts import CreateApiClientRequest

    state = initialized_state(tmp_path)
    expires = datetime(2026, 8, 28, tzinfo=UTC)
    ctx = mutation(key="issue-expiring-manager")
    with state.write(ctx) as session:
        manager = session.principals.create_api_client(
            CreateApiClientRequest(
                tenant_id="tenant-a",
                display_name="Expiring manager",
                roles=["workspace_admin"],
                expires_at=expires,
            ),
            ctx,
        )
    ctx = mutation(principal=manager.client.api_client_id, key="managed-before-expiry")
    with state.write(ctx) as session:
        created = session.service_accounts.create(request(), ctx)
    state._clock.value = expires + timedelta(microseconds=1)
    with state.read(read()) as session:
        account = session.service_accounts.get(created.receipt.account.api_client_id, read())
        assert not account.usable and account.blocked_reason == "issuer_authority"
        with pytest.raises(Unauthorized):
            session.principals.resolve_bearer(created.bearer_token)
    with state.write(
        mutation(principal=manager.client.api_client_id, key="expired-manager-create")
    ) as session:
        with pytest.raises(Forbidden):
            session.service_accounts.create(
                request(),
                mutation(principal=manager.client.api_client_id, key="expired-manager-create"),
            )


def test_whole_second_managed_expiry_releases_capacity_without_rewriting_dates(tmp_path):
    from datetime import UTC, datetime, timedelta

    from cpdi_contracts import ContractViolation

    state = initialized_state(tmp_path)
    created = [issue(state, key=f"capacity-{index}") for index in range(50)]
    with pytest.raises(ContractViolation, match="Revoke unused"):
        issue(state, key="capacity-over-limit")
    expires = datetime(2026, 8, 28, tzinfo=UTC)
    expired_id = created[0].receipt.account.api_client_id
    with state._database.connection() as db:
        db.execute(
            "UPDATE identity_api_client SET expires_at=? WHERE api_client_id=?",
            ("2026-08-28T00:00:00Z", expired_id),
        )
    state._clock.value = expires + timedelta(microseconds=1)
    with state.read(read()) as session:
        record = session.service_accounts.get(expired_id, read())
        assert not record.usable and record.blocked_reason == "expired"
        with pytest.raises(Unauthorized):
            session.principals.resolve_bearer(created[0].bearer_token)
    assert issue(state, key="capacity-after-expiry").receipt.account.usable
    with state._database.connection() as db:
        assert (
            db.execute(
                "SELECT expires_at FROM identity_api_client WHERE api_client_id=?", (expired_id,)
            ).fetchone()[0]
            == "2026-08-28T00:00:00Z"
        )
