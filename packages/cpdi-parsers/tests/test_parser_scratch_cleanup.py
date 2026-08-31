from __future__ import annotations

from pathlib import Path

import pytest

from cpdi_contracts import (
    ContractViolation,
    IntegrityFailure,
    ObjectKey,
    ObjectMetadata,
    RunContext,
    TableContract,
)
from cpdi_object_store import LocalFilesystemObjectStore
from cpdi_parsers import ParseService, default_parser_registry


def _contract() -> TableContract:
    return TableContract(
        contract_id="scratch-contract",
        contract_version="1.0",
        zone="bronze",
        table_name="scratch_rows",
        owner_package_id="P08",
        columns=[],
        key_columns=[],
        partition_columns=[],
        write_mode="append",
        source_dependencies=["fixture"],
        quality_rule_ids=[],
    )


def _context() -> RunContext:
    return RunContext(
        trace_id="parser-scratch-test",
        pipeline_run_id="parser-scratch-pipeline",
        package_id="P08",
        idempotency_key="parser-scratch-0001",
        requested_by="pytest",
    )


def _prepared(tmp_path: Path):
    store = LocalFilesystemObjectStore(tmp_path / "objects")
    service = ParseService(
        default_parser_registry(),
        store,
        quarantine_workspace=tmp_path / "quarantine",
    )
    source = tmp_path / "rows.csv"
    source.write_bytes(b"id,name\n1,one\n")
    object_ref = store.put_file(
        source,
        ObjectKey("fixtures/rows.csv"),
        ObjectMetadata(content_type="text/csv"),
    )
    artifact = service.prepare(object_ref, tmp_path / "prepared")
    plan = service.plan(
        artifact,
        _contract(),
        {
            "source_asset_id": "asset-test",
            "source_revision_id": "revision-test",
        },
    )
    return service, artifact, plan


def test_parse_removes_prepared_scratch_after_success(tmp_path: Path) -> None:
    service, artifact, plan = _prepared(tmp_path)
    assert artifact.local_path.exists()

    emitted = list(service.parse(artifact, plan, _context()))

    assert sum(batch.batch.num_rows for batch in emitted) == 1
    assert not artifact.local_path.exists()


def test_parse_removes_prepared_scratch_after_integrity_failure(tmp_path: Path) -> None:
    service, artifact, plan = _prepared(tmp_path)
    artifact.local_path.write_bytes(b"tampered")

    with pytest.raises(IntegrityFailure, match="Prepared parser artifact changed"):
        list(service.parse(artifact, plan, _context()))

    assert not artifact.local_path.exists()


def test_plan_removes_prepared_scratch_after_plan_failure(tmp_path: Path) -> None:
    service, artifact, _plan = _prepared(tmp_path)

    with pytest.raises(ContractViolation, match="Parser hint must be a string"):
        service.plan(artifact, _contract(), {"parser_hint": 123})

    assert not artifact.local_path.exists()
