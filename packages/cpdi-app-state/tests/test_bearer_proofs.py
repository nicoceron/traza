"""Positive proofs accelerate hashing only; live authority is never reused."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier, Event
from unittest.mock import Mock

import pytest
from pydantic import SecretStr
from test_app_state import initialized_state, mutation, read
from test_service_accounts import issue

from cpdi_app_state.bearer_proofs import BearerProofCache
from cpdi_contracts import (
    CreateApiClientRequest,
    DependencyUnavailable,
    Forbidden,
    ResourceRef,
    Unauthorized,
)


def credential(state, key="issue-bearer-proof"):
    ctx = mutation(key=key)
    with state.write(ctx) as session:
        return session.principals.create_api_client(
            CreateApiClientRequest(
                tenant_id="tenant-a", display_name="Isolated proof", roles=["analyst"]
            ),
            ctx,
        )


def resolve(state, token):
    with state.read(read()) as session:
        return session.principals.resolve_bearer(token)


def counting_verifier(state):
    original = state._password_hash
    state._password_hash = Mock(wraps=original)
    return state._password_hash.verify


def test_real_hash_verified_once_and_no_token_or_input_or_verifier_retained(tmp_path):
    state = initialized_state(tmp_path)
    issued = credential(state)
    verify = counting_verifier(state)
    first, second = resolve(state, issued.bearer_token), resolve(state, issued.bearer_token)
    assert first.principal_id == second.principal_id
    assert first.authenticated_at < second.authenticated_at
    assert verify.call_count == 1
    cache = state._bearer_proofs
    assert len(cache._proofs) == 1 and cache._pending == {}
    assert all(type(key) is bytes and len(key) == 32 for key in cache._proofs)
    assert all(type(until) is float for until in cache._proofs.values())
    assert issued.bearer_token.get_secret_value() not in repr(cache.__dict__)
    assert verify.call_args.args[0] not in repr(cache.__dict__)
    assert verify.call_args.args[1] not in repr(cache.__dict__)


@pytest.mark.parametrize("change", ["token", "credential", "verifier", "pepper", "expired"])
def test_warm_proof_is_bound_to_exact_credential_and_secret_inputs(tmp_path, change):
    state = initialized_state(tmp_path)
    issued = credential(state)
    original = issued.bearer_token
    resolve(state, original)
    verify = counting_verifier(state)
    token = original
    if change == "token":
        token = SecretStr(original.get_secret_value() + "wrong")
    elif change == "credential":
        other = credential(state, key="issue-other-credential")
        token = other.bearer_token  # Same fixture secret suffix, distinct credential ID.
    elif change == "verifier":
        with state._database.connection() as db:
            db.execute(
                "UPDATE identity_api_client SET token_verifier=?",
                (state._password_hash.hash("unrelated"),),
            )
    elif change == "pepper":
        state._pepper_file.write_bytes(b"q" * 32)
    else:
        state._bearer_proofs._clock = lambda: float("inf")
    if change in {"token", "verifier", "pepper"}:
        with pytest.raises(Unauthorized):
            resolve(state, token)
    else:
        resolve(state, token)
    assert verify.call_count == 1


@pytest.mark.parametrize("change", ["client", "revoked", "principal", "expiry"])
def test_live_credential_refusals_precede_a_warm_proof(tmp_path, change):
    state = initialized_state(tmp_path)
    issued = credential(state)
    resolve(state, issued.bearer_token)
    verify = counting_verifier(state)
    with state._database.connection() as db:
        if change == "client":
            db.execute("UPDATE identity_api_client SET active=0")
        elif change == "revoked":
            db.execute("UPDATE identity_api_client SET revoked_at='2020-01-01'")
        elif change == "principal":
            db.execute("UPDATE identity_principal SET active=0 WHERE principal_type='api_client'")
        else:
            db.execute("UPDATE identity_api_client SET expires_at='2020-01-01'")
    with pytest.raises(Unauthorized):
        resolve(state, issued.bearer_token)
    verify.assert_not_called()


@pytest.mark.parametrize("change", ["tenant", "issuer", "scope", "roles"])
def test_managed_service_authority_is_rechecked_on_warm_proof(tmp_path, change):
    state = initialized_state(tmp_path)
    issued = issue(state)
    resolve(state, issued.bearer_token)
    verify = counting_verifier(state)
    with state._database.connection() as db:
        if change == "tenant":
            db.execute("UPDATE identity_tenant SET status='offboarded' WHERE tenant_id='tenant-a'")
        elif change == "issuer":
            db.execute("UPDATE identity_principal SET active=0 WHERE principal_id='admin-a'")
        elif change == "scope":
            db.execute(
                "UPDATE identity_principal SET permissions_json='[]' WHERE principal_id='admin-a'"
            )
        else:
            db.execute("UPDATE identity_api_client SET roles_json='[\"workspace_admin\"]'")
    with pytest.raises(Unauthorized):
        resolve(state, issued.bearer_token)
    verify.assert_not_called()


def test_warm_proof_returns_current_permissions_for_route_authorization(tmp_path):
    state = initialized_state(tmp_path)
    issued = credential(state)
    first = resolve(state, issued.bearer_token)
    verify = counting_verifier(state)
    with state._database.connection() as db:
        db.execute(
            "UPDATE identity_principal SET permissions_json='[]' WHERE principal_id=?",
            (first.principal_id,),
        )
        db.execute("UPDATE identity_api_client SET roles_json='[]'")
    current = resolve(state, issued.bearer_token)
    assert current.permissions == [] and current.roles == []
    with state.read(read()) as session, pytest.raises(Forbidden):
        session.authorization.require(
            current,
            "case:read",
            ResourceRef(resource_type="case", resource_id="private", tenant_id="tenant-a"),
        )
    verify.assert_not_called()


def test_expiry_during_cold_verification_is_still_rejected(tmp_path):
    state = initialized_state(tmp_path)
    issued = credential(state)
    with state._database.connection() as db:
        db.execute(
            "UPDATE identity_api_client SET expires_at=?",
            ((state._clock.value + timedelta(seconds=1)).isoformat(),),
        )
    original = state._password_hash.verify

    def delayed(*args):
        valid = original(*args)
        state._clock.value += timedelta(seconds=2)
        return valid

    state._password_hash = Mock(verify=delayed)
    with pytest.raises(Unauthorized):
        resolve(state, issued.bearer_token)


def test_ttl_does_not_slide_and_lru_size_is_bounded():
    now = [10.0]
    cache = BearerProofCache(monotonic=lambda: now[0])
    cache.MAX_ENTRIES = 2
    verify = Mock(return_value=True)
    for identity in ("a", "b", "a", "c"):
        assert cache.verify(identity, "input", "verifier", verify)
    assert len(cache._proofs) == 2 and verify.call_count == 3
    cache.verify("b", "input", "verifier", verify)
    assert verify.call_count == 4  # LRU b was evicted.
    now[0] = 39.0
    cache.verify("b", "input", "verifier", verify)
    assert verify.call_count == 4
    now[0] = 40.0
    cache.verify("b", "input", "verifier", verify)
    assert verify.call_count == 5  # Hit at 39 did not extend the deadline.


@pytest.mark.parametrize("failure", [False, RuntimeError("isolated verifier error")])
def test_failure_or_exception_cannot_poison_proof_or_pending_slot(failure):
    cache = BearerProofCache()
    bad = Mock(side_effect=failure) if isinstance(failure, Exception) else Mock(return_value=False)
    for _ in range(2):
        if isinstance(failure, Exception):
            with pytest.raises(RuntimeError):
                cache.verify("client", "input", "verifier", bad)
        else:
            assert not cache.verify("client", "input", "verifier", bad)
        assert cache._proofs == {} and cache._pending == {}
    assert bad.call_count == 2
    assert cache.verify("client", "input", "verifier", lambda: True)


def test_concurrent_same_proof_verifies_once_and_unrelated_proof_does_not_wait():
    cache = BearerProofCache()
    began, release, joined = Event(), Event(), Event()

    def expensive():
        began.set()
        assert release.wait(3)
        return True

    verify = Mock(side_effect=expensive)
    with ThreadPoolExecutor(max_workers=3) as pool:
        first = pool.submit(cache.verify, "one", "input", "verifier", verify)
        assert began.wait(3)
        pending = next(iter(cache._pending.values()))
        actual_wait = pending.wait
        pending.wait = lambda timeout: (joined.set(), actual_wait(timeout))[1]
        duplicate = pool.submit(cache.verify, "one", "input", "verifier", verify)
        assert joined.wait(3)
        unrelated = pool.submit(cache.verify, "two", "input", "verifier", lambda: True)
        assert unrelated.result(1)
        release.set()
        assert first.result(3) and duplicate.result(3)
    assert verify.call_count == 1 and cache._pending == {}


def test_pending_capacity_and_wait_are_bounded_without_negative_cache():
    cache = BearerProofCache()
    cache.MAX_PENDING, cache.WAIT_SECONDS = 2, 0.02
    barrier, release = Barrier(3), Event()

    def expensive():
        barrier.wait(3)
        assert release.wait(3)
        return True

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(cache.verify, str(i), "input", "verifier", expensive) for i in range(2)
        ]
        barrier.wait(3)
        try:
            with pytest.raises(DependencyUnavailable, match="busy"):
                cache.verify("overflow", "input", "verifier", lambda: pytest.fail("over bound"))
            with pytest.raises(DependencyUnavailable, match="busy"):
                cache.verify("0", "input", "verifier", lambda: pytest.fail("same key"))
            assert len(cache._pending) == 2 and cache._proofs == {}
        finally:
            release.set()
        assert all(f.result(3) for f in futures)
