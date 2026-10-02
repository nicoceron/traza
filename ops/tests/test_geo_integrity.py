"""Real retained Geo files and P05 incidents, entirely in disposable local stores."""

import asyncio
import hashlib
import os
import time
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from ops.runtime.geo_integrity import (
    GeoIntegrityMonitor,
    confirm_geo_integrity,
    revalidate_geo_integrity,
)
from test_geo_source_operations_index import retained

from cpdi_app_state import SQLiteApplicationState
from cpdi_contracts import (
    Conflict,
    ContractViolation,
    DependencyUnavailable,
    Forbidden,
    IntegrityFailure,
    MutationContext,
    ReadContext,
)
from cpdi_contracts.source_operations import CapabilityDecisionCommand, CapabilityGate
from cpdi_geography import CityGeoService, CityLayerStore

CAPABILITY = "geo:bogota-census-2018"


@pytest.fixture
def environment(tmp_path):
    clock = SimpleNamespace(now_utc=lambda: datetime.now(UTC))
    pepper = tmp_path / "pepper"
    pepper.write_bytes(b"isolated-geo-integrity-" * 3)
    state = SQLiteApplicationState(
        tmp_path / "app.sqlite",
        pepper_file=pepper,
        clock=clock,
        id_factory=SimpleNamespace(new_uuid=lambda: str(uuid.uuid4())),
        production=False,
    )
    state.initialize()
    state.bootstrap_tenant("isolated", "isolated-admin")
    state.register_internal_service("source-monitor")
    manifest, _ = retained(tmp_path)
    service = CityGeoService(
        tmp_path / "geo",
        scratch=tmp_path / "serve-integrity",
        memory_limit_mb=256,
        integrity_observer=GeoIntegrityMonitor(state, clock),
    )
    directory = CityLayerStore(tmp_path / "geo").revision_dir(
        manifest.layer_id, manifest.revision_id
    )
    path = directory / "features.parquet"
    return SimpleNamespace(
        state=state,
        service=service,
        manifest=manifest,
        path=path,
        original=path.read_bytes(),
        root=tmp_path,
        clock=clock,
    )


def active(env):
    with env.state.read(ReadContext(trace_id="isolated-integrity")) as session:
        return session.source_incidents.active(CAPABILITY)


def tamper(env):
    env.path.write_bytes(bytes([env.original[0] ^ 1]) + env.original[1:])


def detect(env):
    tamper(env)
    with pytest.raises(IntegrityFailure):
        env.service.retained_manifest(env.manifest.layer_id)
    return active(env)


def proof(env):
    return asyncio.run(
        revalidate_geo_integrity(
            env.service,
            CAPABILITY,
            active(env),
            env.clock.now_utc,
        )
    )


def restore(env, value, key="restore-isolated", principal="isolated-admin"):
    context = MutationContext(
        trace_id=key,
        principal_id=principal,
        tenant_id="isolated",
        purpose_code="source_operations",
        idempotency_key=key,
    )
    with env.state.write(context) as session:
        confirm_geo_integrity(env.service, value)
        return session.source_operations.decide(
            CAPABILITY,
            CapabilityDecisionCommand(
                action="restore",
                reason="Reviewed the exact retained file recovery proof.",
                customer_message="La capa volvió después de verificar sus archivos.",
                incident_snapshot_sha256=value.snapshot_sha256,
            ),
            context,
            gates=[
                CapabilityGate(
                    gate="schema",
                    state="passed",
                    code="GEO_RETAINED_REVISION_VERIFIED",
                    detail="Exact retained proof.",
                )
            ],
            index_sha256="a" * 64,
            schema_proof=value,
        )


def test_warm_cache_digest_mismatch_is_exact_durable_bounded_and_scoped(environment):
    env = environment
    env.service.retained_manifest(env.manifest.layer_id)  # warm normal R5 proof cache
    before = env.path.stat()
    incidents = detect(env)
    assert len(incidents) == 1
    observation = incidents[0].incident.first_observation
    assert observation.evidence.expected_sha256 == hashlib.sha256(env.original).hexdigest()
    assert observation.evidence.observed_sha256 == hashlib.sha256(env.path.read_bytes()).hexdigest()
    assert observation.manifest_sha256 == env.manifest.sha256
    # Restoring mtime does not bypass the cache: ctime remains part of its identity.
    os.utime(env.path, ns=(before.st_atime_ns, before.st_mtime_ns))
    for _ in range(4):
        assert env.service.catalog().layers == []
    assert active(env) == incidents
    with env.state._database.connection() as db:
        assert db.execute("SELECT COUNT(*) FROM source_schema_observation").fetchone()[0] == 1
    with env.state.read(ReadContext(trace_id="isolated-scope")) as session:
        assert session.source_operations.serving_state(CAPABILITY).state == "quarantined"
        assert session.source_operations.serving_state("geo:bogota-buildings").state == "active"
        assert session.source_operations.serving_state("buyer_discovery").state == "active"
    env.state.initialize()  # startup/replay cannot erase the durable decision
    assert active(env) == incidents
    assert env.manifest.sha256 == observation.manifest_sha256


@pytest.mark.parametrize("fault", ["missing", "size", "leaf_link", "parent_link", "permission"])
def test_unknown_or_unavailable_files_are_not_cryptographic_incidents(
    environment, monkeypatch, fault
):
    env = environment
    env.service.retained_manifest(env.manifest.layer_id)
    if fault == "missing":
        env.path.unlink()
    elif fault == "size":
        env.path.write_bytes(b"short")
    elif fault == "leaf_link":
        original = env.path.with_name("isolated-source")
        env.path.rename(original)
        env.path.symlink_to(original)
    elif fault == "parent_link":
        directory = env.path.parent
        moved = directory.with_name("isolated-source")
        directory.rename(moved)
        directory.symlink_to(moved, target_is_directory=True)
    else:
        # Invalidate the warm cache so the actual open is attempted.
        os.utime(env.path, None)
        monkeypatch.setattr(os, "open", lambda *a, **kw: (_ for _ in ()).throw(PermissionError()))
    with pytest.raises(IntegrityFailure):
        env.service.retained_manifest(env.manifest.layer_id)
    assert active(env) == []


def test_persistence_failure_and_identity_change_never_accept_or_quarantine(
    environment, monkeypatch
):
    env = environment
    tamper(env)
    original = env.state.write
    monkeypatch.setattr(env.state, "write", lambda *a, **kw: (_ for _ in ()).throw(OSError()))
    with pytest.raises(DependencyUnavailable, match="persistence"):
        env.service.catalog()
    assert active(env) == []

    def changing_write(context):
        env.path.write_bytes(env.original)
        return original(context)

    monkeypatch.setattr(env.state, "write", changing_write)
    with pytest.raises(DependencyUnavailable, match="persistence"):
        env.service.catalog()
    assert active(env) == []


def test_explicit_restore_requires_exact_bytes_fresh_hashes_and_final_identity(environment):
    env = environment
    first = detect(env)[0].incident
    with pytest.raises(IntegrityFailure):
        proof(env)
    env.path.write_bytes(env.original)
    value = proof(env)
    assert value.geo_current.manifest_sha256 == env.manifest.sha256
    assert value.geo_current.pointer_identity is not None
    assert active(env)  # Healthy bytes never auto-resolve the incident.
    # A changed descriptor with identical bytes invalidates the final writer fence.
    env.path.write_bytes(env.original)
    with pytest.raises(IntegrityFailure, match="before restoration"):
        restore(env, value)
    value = proof(env)
    saved = restore(env, value)
    assert active(env) == []
    assert restore(env, value) == saved
    recurrent = detect(env)[0].incident
    assert recurrent.incident_id != first.incident_id


def test_fresh_proof_bypasses_cache_and_refuses_missing_historical_revision(environment):
    env = environment
    env.service.retained_manifest(env.manifest.layer_id)
    detect(env)
    env.path.write_bytes(env.original)
    value = proof(env)
    assert value.sources[0].verified.files[0].sha256 == env.manifest.features.sha256
    env.path.unlink()
    with pytest.raises(IntegrityFailure):
        proof(env)
    assert active(env)
    with pytest.raises(TimeoutError):
        env.service.integrity_proof(env.manifest.layer_id, None, deadline=time.monotonic() - 1)


def test_different_incident_during_revalidation_and_unprivileged_restore_are_refused(environment):
    env = environment
    detect(env)
    env.path.write_bytes(env.original)
    value = proof(env)
    with pytest.raises(Forbidden):
        restore(env, value, principal="source-monitor")
    other = bytes([env.original[0] ^ 2]) + env.original[1:]
    env.path.write_bytes(other)
    with pytest.raises(IntegrityFailure):
        env.service.retained_manifest(env.manifest.layer_id)
    env.path.write_bytes(env.original)
    fresh = proof(env)
    # File proof is current, but the old immutable incident set is stale.
    changed = fresh.model_copy(
        update={"snapshot_sha256": value.snapshot_sha256, "incident_ids": value.incident_ids}
    )
    with pytest.raises(Conflict):
        restore(env, changed)
    assert len(active(env)) == 2


def test_geo_restore_proof_rejects_wrong_artifact_hash_and_capability(environment):
    env = environment
    detect(env)
    env.path.write_bytes(env.original)
    value = proof(env)
    payload = value.model_dump(mode="json")
    payload["sources"][0]["verified"]["files"][0]["sha256"] = "e" * 64
    with env.state.read(ReadContext(trace_id="proof-binding")) as session:
        with pytest.raises(ContractViolation, match="artifact"):
            session.source_incidents.validate_restore(
                CAPABILITY, type(value).model_validate(payload)
            )
    payload = value.model_dump(mode="json")
    payload["sources"][0]["capability_id"] = "geo:bogota-buildings"
    with pytest.raises(ValueError):
        type(value).model_validate(payload)


def test_manifest_replaced_before_hash_cannot_bind_a_false_incident(environment, monkeypatch):
    env = environment
    tamper(env)
    original = env.service._store.current

    def changed_manifest(layer):
        manifest = original(layer)
        payload = manifest.model_dump(mode="json", exclude={"sha256"})
        payload["title"] += " · isolated concurrent replacement"
        replacement = type(manifest).sign(payload)
        (env.path.parent / "manifest.json").write_text(replacement.model_dump_json())
        return manifest

    monkeypatch.setattr(env.service._store, "current", changed_manifest)
    with pytest.raises(DependencyUnavailable):
        env.service.retained_manifest(env.manifest.layer_id)
    assert active(env) == []


@pytest.mark.parametrize("count", [4, 20])
def test_every_admitted_incident_revision_can_restore_with_separate_current_head(
    environment, count
):
    """Keep explicit recovery copies: normal publication still prunes to two revisions."""
    import shutil
    from datetime import timedelta

    env = environment
    store = CityLayerStore(env.root / "geo")
    base = env.root / "isolated-original-revision"
    shutil.copytree(env.path.parent, base)
    recovered = []
    for index in range(count + 1):
        payload = env.manifest.model_dump(mode="json", exclude={"sha256"})
        built_at = env.manifest.built_at + timedelta(seconds=index + 1)
        payload.update(
            revision_id=built_at.strftime("%Y%m%dT%H%M%SZ-") + env.manifest.features.sha256[:12],
            built_at=built_at,
        )
        manifest = type(env.manifest).sign(payload)
        staged = env.root / f"isolated-stage-{index}"
        shutil.copytree(base, staged)
        (staged / "manifest.json").write_text(manifest.model_dump_json())
        directory = store.publish(manifest, staged)
        if index == count:
            current = manifest
            break
        archive = env.root / f"isolated-recovery-{index}"
        shutil.copytree(directory, archive)
        recovered.append((directory, archive))
        path = directory / "features.parquet"
        path.write_bytes(bytes([env.original[0] ^ 1]) + env.original[1:])
        with pytest.raises(IntegrityFailure):
            env.service.retained_manifest(manifest.layer_id, manifest.revision_id)
        path.write_bytes(env.original)
    assert len(active(env)) == count
    assert len(list((store.layer_dir(env.manifest.layer_id) / "revisions").iterdir())) == 2
    # Explicit test-only recovery of the original immutable bytes. Restoration
    # may not substitute the current head for any lost historical artifact.
    for directory, archive in recovered:
        if not directory.exists():
            shutil.copytree(archive, directory)
    value = proof(env)
    assert len(value.sources) == count
    assert value.geo_current.revision_id == current.revision_id
    assert current.revision_id not in {source.revision_id for source in value.sources}
    restore(env, value)
    assert active(env) == []
    with env.state._database.connection() as db:
        assert db.execute("SELECT COUNT(*) FROM source_schema_resolution").fetchone()[0] == count
        length = db.execute(
            "SELECT MAX(length(payload_json)) FROM source_schema_resolution"
        ).fetchone()[0]
        assert length <= 65536
        if count == 20:
            assert length > 16384  # Genuine previous envelope exhaustion is covered.
