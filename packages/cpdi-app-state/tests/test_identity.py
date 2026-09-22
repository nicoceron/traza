"""Identity lifecycle tests use isolated accounts and do not contact an OIDC provider."""

from datetime import timedelta

import pytest
from test_app_state import initialized_state, make_state, mutation, read

from cpdi_contracts import Conflict, Forbidden, NotFound, ReadContext, Unauthorized
from cpdi_contracts.identity import (
    InviteMember,
    OnboardOrganization,
    UpdateMember,
    VerifiedIdentity,
)


def claims(
    email="member@example.test", subject="provider-subject", issuer="https://id.example.test"
):
    return VerifiedIdentity(issuer=issuer, subject=subject, email=email, email_verified=True)


def invite(state, email="member@example.test", role="analyst", hours=72):
    context = mutation()
    with state.write(context) as session:
        return session.identity.invite(
            InviteMember(email=email, role=role, expires_in_hours=hours), context
        )


def login(state, identity=None, invitation=None, tenant_id=None):
    identity = identity or claims()
    token = invitation.token.get_secret_value() if invitation else None
    with state.read(ReadContext(trace_id="test")) as session:
        target = session.identity.login_target(identity, invite_token=token, tenant_id=tenant_id)
    context = mutation(target.tenant_id, target.principal_id)
    with state.write(context) as session:
        return session.identity.complete_login(
            identity, context, invite_token=token, tenant_id=tenant_id
        )


def test_invite_login_session_restart_logout_and_audit(tmp_path):
    state = initialized_state(tmp_path)
    invitation = invite(state)
    authenticated = login(state, invitation=invitation)
    assert authenticated.tenant_id == "tenant-a"
    assert authenticated.principal_id != "admin-a"
    token = authenticated.token.get_secret_value()
    assert token != invitation.token.get_secret_value()
    state = make_state(tmp_path)
    state.initialize()
    context = read("tenant-a", authenticated.principal_id)
    with state.read(context) as session:
        assert session.identity.resolve_session(token).principal_id == authenticated.principal_id
        principal = session.principals.get_principal(authenticated.principal_id)
        assert principal.roles == ["analyst"] and "*" not in principal.permissions
    context = mutation("tenant-a", authenticated.principal_id)
    with state.write(context) as session:
        session.identity.logout(token, context)
    with state.read(read()) as session:
        with pytest.raises(Unauthorized):
            session.identity.resolve_session(token)
        assert session.audit.verify_chain("tenant-a").status == "pass"


def test_claims_cannot_choose_roles_or_tenants_and_no_email_auto_link(tmp_path):
    state = initialized_state(tmp_path)
    invitation = invite(state)
    with pytest.raises(Unauthorized):
        login(state, claims(email="other@example.test"), invitation)
    with pytest.raises(Unauthorized):
        login(state, invitation=invitation, tenant_id="tenant-b")
    authenticated = login(state, invitation=invitation)
    for identity in [
        claims(subject="another-subject"),
        claims(issuer="https://other.example.test"),
    ]:
        with pytest.raises(Unauthorized):
            login(state, identity)
    with state.read(read("tenant-b", "admin-b")) as session:
        with pytest.raises(Forbidden):
            session.identity.resolve_session(authenticated.token.get_secret_value())
    with pytest.raises(ValueError):
        VerifiedIdentity(
            issuer="https://id.example.test",
            subject="x",
            email="x@example.test",
            email_verified=False,
        )


def test_expired_revoked_replayed_and_duplicate_invites(tmp_path):
    state = initialized_state(tmp_path)
    invitation = invite(state, hours=1)
    with pytest.raises(Conflict, match="already exists"):
        invite(state)
    state._clock.value += timedelta(hours=2)
    with pytest.raises(Unauthorized):
        login(state, invitation=invitation)
    revoked = invite(state)
    context = mutation()
    with state.write(context) as session:
        session.identity.revoke_invite(revoked.invite.invite_id, context)
    with pytest.raises(Unauthorized):
        login(state, invitation=revoked)
    accepted = invite(state)
    login(state, invitation=accepted)
    with pytest.raises(Unauthorized):
        login(state, invitation=accepted)


def test_member_change_revokes_all_sessions_and_enforces_tenant_and_version(tmp_path):
    state = initialized_state(tmp_path)
    first = login(state, invitation=invite(state))
    second = login(state)
    context = mutation("tenant-b", "admin-b")
    with state.write(context) as session:
        with pytest.raises(NotFound):
            session.identity.update_member(
                first.principal_id,
                UpdateMember(role="viewer", active=True, expected_version=1),
                context,
            )
    context = mutation()
    with state.write(context) as session:
        changed = session.identity.update_member(
            first.principal_id,
            UpdateMember(role="viewer", active=True, expected_version=1),
            context,
        )
        assert changed.version == 2
        with pytest.raises(Conflict):
            session.identity.update_member(
                first.principal_id,
                UpdateMember(role="analyst", active=True, expected_version=1),
                context,
            )
    with state.read(read()) as session:
        for secret in (first, second):
            with pytest.raises(Unauthorized):
                session.identity.resolve_session(secret.token.get_secret_value())
    third = login(state)
    with state.read(read()) as session:
        assert session.principals.get_principal(third.principal_id).roles == ["viewer"]
    with state.write(context) as session:
        session.identity.update_member(
            first.principal_id,
            UpdateMember(role="viewer", active=False, expected_version=2),
            context,
        )
    with pytest.raises(Unauthorized):
        login(state)


def test_workspace_admin_cannot_create_organizations_and_last_admin_protected(tmp_path):
    state = initialized_state(tmp_path)
    admin = login(state, invitation=invite(state, role="workspace_admin"))
    context = mutation("tenant-a", admin.principal_id)
    with state.write(context) as session:
        with pytest.raises(Forbidden):
            session.identity.onboard(
                OnboardOrganization(
                    tenant_id="new-tenant",
                    administrator=InviteMember(email="new@example.test", role="workspace_admin"),
                ),
                context,
            )
        with pytest.raises(Conflict, match="at least one"):
            session.identity.update_member(
                admin.principal_id,
                UpdateMember(role="viewer", active=False, expected_version=1),
                context,
            )
    with state.read(read()) as session:
        assert "*" not in session.principals.get_principal(admin.principal_id).permissions


def test_platform_onboarding_and_session_expiry(tmp_path):
    state = initialized_state(tmp_path)
    context = mutation()
    with state.write(context) as session:
        invitation = session.identity.onboard(
            OnboardOrganization(
                tenant_id="customer-one",
                administrator=InviteMember(email="member@example.test", role="workspace_admin"),
            ),
            context,
        )
    logged_in = login(state, invitation=invitation)
    assert logged_in.tenant_id == "customer-one"
    state._clock.value += timedelta(hours=9)
    with state.read(ReadContext(trace_id="test")) as session:
        with pytest.raises(Unauthorized):
            session.identity.resolve_session(logged_in.token.get_secret_value())


def test_session_capacity_and_no_plaintext_session_or_invite_storage(tmp_path):
    state = initialized_state(tmp_path)
    invitation = invite(state)
    sessions = [login(state, invitation=invitation)] + [login(state) for _ in range(5)]
    with state.read(read()) as session:
        with pytest.raises(Unauthorized):
            session.identity.resolve_session(sessions[0].token.get_secret_value())
        for active in sessions[1:]:
            session.identity.resolve_session(active.token.get_secret_value())
    database_bytes = (tmp_path / "app.sqlite").read_bytes()
    assert invitation.token.get_secret_value().encode() not in database_bytes
    for secret in sessions:
        assert secret.token.get_secret_value().encode() not in database_bytes
