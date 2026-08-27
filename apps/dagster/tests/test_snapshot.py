"""Canonical deployment snapshot tests."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from cpdi_orchestration.models import CONCURRENCY_POOLS, REQUIRED_RUN_TAGS
from cpdi_orchestration.snapshot import export_graph_snapshot, graph_snapshot

ROOT = Path(__file__).resolve().parents[3]
REGISTRY_PATH = ROOT / "spec/native-stack-r1/ORCHESTRATION_REGISTRY.json"


def test_snapshot_matches_frozen_orchestration_registry() -> None:
    frozen = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
    snapshot = graph_snapshot()
    assert [
        {key: item[key] for key in ("key", "upstream", "partition_keys", "pool")}
        for item in snapshot["assets"]
    ] == [
        {key: item[key] for key in ("key", "upstream", "partition_keys", "pool")}
        for item in frozen["assets"]
    ]
    assert snapshot["jobs"] == frozen["jobs"]
    assert [item["name"] for item in snapshot["schedules"]] == [
        item["name"] for item in frozen["schedules"]
    ]
    assert snapshot["sensors"] == [item["name"] for item in frozen["sensors"]]
    assert snapshot["required_run_tags"] == frozen["required_run_tags"]


def test_snapshot_declares_all_pools_and_cancelled_slot_release() -> None:
    snapshot = graph_snapshot()
    assert snapshot["concurrency_pools"] == CONCURRENCY_POOLS
    assert tuple(snapshot["required_run_tags"]) == REQUIRED_RUN_TAGS
    assert snapshot["run_monitoring"]["free_slots_after_run_end_seconds"] == 300


def test_snapshot_export_is_canonical_and_deterministic(tmp_path: Path) -> None:
    first = tmp_path / "first.json"
    second = tmp_path / "second.json"
    first_hash = export_graph_snapshot(first)
    second_hash = export_graph_snapshot(second)
    assert first.read_bytes() == second.read_bytes()
    assert first_hash == second_hash == hashlib.sha256(first.read_bytes()).hexdigest()
    assert first.read_bytes().endswith(b"\n")
