"""Real P05 issuance without bootstrapping/migrating during rotation."""

import json
import os
import sqlite3
import stat
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from ops.runtime import rotate_public_reader as rotation
from pydantic import SecretStr

from cpdi_app_state import SQLiteApplicationState
from cpdi_contracts import (
    CreateApiClientRequest,
    Forbidden,
    MutationContext,
    ReadContext,
    Unauthorized,
)


class Clock:
    value = datetime(2026, 10, 2, 15, tzinfo=UTC)

    def now_utc(self):
        return self.value


@pytest.fixture
def fixture(tmp_path):
    pepper = tmp_path / "pepper"
    pepper.write_bytes(b"p" * 32)
    pepper.chmod(0o600)
    database = tmp_path / "app.sqlite"
    clock = Clock()
    state = SQLiteApplicationState(
        database, pepper_file=pepper, clock=clock, id_factory=rotation._Ids(), production=True
    )
    state.initialize()
    state.bootstrap_tenant("tenant-a", "bootstrap-admin")
    context = MutationContext(
        trace_id="seed-reader",
        tenant_id="tenant-a",
        principal_id="bootstrap-admin",
        purpose_code="setup",
        idempotency_key="seed-reader",
    )
    with state.write(context) as session:
        prior = session.principals.create_api_client(
            CreateApiClientRequest(
                tenant_id="tenant-a",
                display_name="Public reader",
                roles=["viewer"],
                expires_at=clock.value - timedelta(seconds=1),
            ),
            context,
        )
    token_file = tmp_path / "prior-token"
    token_file.write_text(prior.bearer_token.get_secret_value())
    token_file.chmod(0o600)
    args = dict(
        database=database,
        pepper_file=pepper,
        tenant="tenant-a",
        operator="bootstrap-admin",
        predecessor=prior.client.api_client_id,
        predecessor_token_file=token_file,
        handoff_dir=tmp_path / "handoff",
        request_key="rotate-public-reader-test",
        clock=clock,
    )
    return state, args, prior


def counts(database):
    with sqlite3.connect(database) as db:
        return tuple(
            db.execute(query).fetchone()[0]
            for query in (
                "SELECT COUNT(*) FROM identity_api_client",
                "SELECT COUNT(*) FROM audit_audit_event",
                "SELECT COUNT(*) FROM schema_migration",
            )
        )


def test_rotation_exact_scope_expiry_audit_no_secret_logs_and_no_reissue(fixture, monkeypatch):
    state, args, prior = fixture
    before = counts(args["database"])
    monkeypatch.setattr(
        SQLiteApplicationState, "initialize", lambda *_: pytest.fail("must not initialize")
    )
    monkeypatch.setattr(
        SQLiteApplicationState, "bootstrap_tenant", lambda *_: pytest.fail("must not bootstrap")
    )
    receipt = rotation.rotate(**args)
    token_path = args["handoff_dir"] / "public-reader.bearer"
    secret = token_path.read_text()
    assert token_path.stat().st_mode & 0o777 == 0o600
    assert receipt["committed"] and receipt["roles"] == ["viewer"]
    assert datetime.fromisoformat(receipt["expires_at"]) == args["clock"].value + timedelta(days=30)
    assert secret not in json.dumps(receipt)
    assert prior.bearer_token.get_secret_value() not in json.dumps(receipt)
    read = ReadContext(
        trace_id="verify", tenant_id="tenant-a", principal_id="bootstrap-admin", purpose_code="test"
    )
    with state.read(read) as session:
        assert session.principals.resolve_bearer(SecretStr(secret)).roles == ["viewer"]
        with pytest.raises(Unauthorized):
            session.principals.resolve_bearer(prior.bearer_token)
        assert session.audit.verify_chain("tenant-a").status == "pass"
    assert counts(args["database"]) == (before[0] + 1, before[1] + 1, before[2])
    with pytest.raises(FileExistsError):
        rotation.rotate(**args)
    with pytest.raises(rotation.RotationRefused, match="ALREADY_RECORDED"):
        rotation.rotate(**{**args, "handoff_dir": args["handoff_dir"].with_name("alternate")})
    assert counts(args["database"]) == (before[0] + 1, before[1] + 1, before[2])


@pytest.mark.parametrize(
    "change,expected",
    [
        (
            "UPDATE identity_principal SET active=0 WHERE principal_id='bootstrap-admin'",
            "Forbidden",
        ),
        (
            "UPDATE identity_principal SET permissions_json='[]' "
            "WHERE principal_id='bootstrap-admin'",
            "Forbidden",
        ),
        (
            "UPDATE identity_api_client SET expires_at='2099-01-01T00:00:00Z'",
            "PREDECESSOR_NOT_EXPIRED",
        ),
        (
            "UPDATE identity_principal SET permissions_json='[]' WHERE principal_type='api_client'",
            "PREDECESSOR_NOT_ACTIVE",
        ),
        (
            "UPDATE identity_api_client SET revoked_at='2026-01-01T00:00:00Z'",
            "PREDECESSOR_NOT_ACTIVE",
        ),
        ("UPDATE identity_tenant SET status='suspended'", "PREDECESSOR_NOT_ACTIVE"),
    ],
)
def test_current_authority_and_exact_predecessor_required(fixture, change, expected):
    _, args, _ = fixture
    with sqlite3.connect(args["database"]) as db:
        db.execute(change)
    before = counts(args["database"])
    with pytest.raises((rotation.RotationRefused, Forbidden, Unauthorized)) as error:
        rotation.rotate(**args)
    if expected != "Forbidden":
        assert expected in str(error.value)
    assert counts(args["database"]) == before
    assert not (args["handoff_dir"] / "public-reader.bearer").exists()


def test_audit_failure_rolls_back_new_credential(fixture):
    _, args, _ = fixture
    with sqlite3.connect(args["database"]) as db:
        db.execute(
            "CREATE TRIGGER fail_rotation BEFORE INSERT ON audit_audit_event "
            "BEGIN SELECT RAISE(ABORT,'test'); END"
        )
    before = counts(args["database"])
    with pytest.raises(sqlite3.IntegrityError):
        rotation.rotate(**args)
    assert counts(args["database"]) == before
    assert not (args["handoff_dir"] / "receipt.json").exists()
    assert not (args["handoff_dir"] / "public-reader.bearer").exists()


def test_handoff_failure_rolls_back_and_retains_intent(fixture, monkeypatch):
    _, args, _ = fixture
    before = counts(args["database"])
    real = rotation._write_once

    def fail(path, payload):
        if path.name == "prepared.json":
            raise OSError("disk full")
        return real(path, payload)

    monkeypatch.setattr(rotation, "_write_once", fail)
    with pytest.raises(OSError):
        rotation.rotate(**args)
    assert counts(args["database"]) == before
    assert (args["handoff_dir"] / "intent.json").exists()
    assert not (args["handoff_dir"] / "receipt.json").exists()


def test_concurrent_distinct_handoff_paths_issue_only_once(fixture):
    _, args, _ = fixture
    before = counts(args["database"])

    def invoke(index):
        try:
            return rotation.rotate(
                **{**args, "handoff_dir": args["handoff_dir"].with_name(f"handoff-{index}")}
            )
        except rotation.RotationRefused as error:
            return str(error)

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(invoke, range(2)))
    assert sum(isinstance(value, dict) for value in outcomes) == 1
    assert "PREDECESSOR_ROTATION_ALREADY_RECORDED" in outcomes
    assert counts(args["database"]) == (before[0] + 1, before[1] + 1, before[2])


def test_foreign_tenant_and_mismatched_token_refuse(fixture):
    _, args, _ = fixture
    before = counts(args["database"])
    with pytest.raises(rotation.RotationRefused, match="ID_MISMATCH"):
        rotation.rotate(**{**args, "predecessor": "different-client"})
    with pytest.raises(Forbidden, match="outside the active tenant"):
        rotation.rotate(**{**args, "tenant": "tenant-b"})
    assert counts(args["database"]) == before


def test_new_handoff_under_setgid_parent_is_normalized_before_secret(fixture, monkeypatch):
    _, args, _ = fixture
    parent = args["handoff_dir"].with_name("fs-group-parent")
    parent.mkdir(mode=0o700)
    parent.chmod(0o2700)
    target = parent / "handoff"
    original = os.mkdir
    observed = []

    def inherited(path, mode=0o777, *, dir_fd=None):
        original(path, mode, dir_fd=dir_fd)
        if path == target:
            # Linux emptyDir inheritance, including on test hosts that do not
            # inherit setgid for the current user's primary group.
            os.chmod(path, os.stat(path).st_mode | stat.S_ISGID)
            observed.append(stat.S_IMODE(os.stat(path).st_mode))

    monkeypatch.setattr(os, "mkdir", inherited)
    receipt = rotation.rotate(**{**args, "handoff_dir": target})
    assert observed == [0o2700]
    assert receipt["committed"]
    assert stat.S_IMODE(target.stat().st_mode) == 0o700
    assert stat.S_IMODE((target / "public-reader.bearer").stat().st_mode) == 0o600
    with pytest.raises(FileExistsError):
        rotation.rotate(**{**args, "handoff_dir": target})
    assert stat.S_IMODE(target.stat().st_mode) == 0o700
