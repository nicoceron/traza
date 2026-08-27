"""Canonical graph snapshot used by deployment and release verification."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

from cpdi_orchestration.assets import ASSET_RECORDS
from cpdi_orchestration.definitions import JOB_SELECTIONS, SCHEDULE_RECORDS
from cpdi_orchestration.descriptors import SOURCE_DESCRIPTORS
from cpdi_orchestration.models import CONCURRENCY_POOLS, REQUIRED_RUN_TAGS


def graph_snapshot() -> dict[str, Any]:
    return {
        "contract_version": "1.0",
        "assets": [
            {
                "key": item.key,
                "upstream": list(item.upstream),
                "partition_keys": list(item.partition_keys),
                "pool": item.pool,
                "service_path": item.service_path,
            }
            for item in ASSET_RECORDS
        ],
        "jobs": [
            {"name": name, "assets": list(selection)} for name, selection in JOB_SELECTIONS.items()
        ],
        "schedules": [
            {"name": name, "cron": cron, "job": job, "default_enabled": False}
            for name, cron, job in SCHEDULE_RECORDS
        ],
        "sensors": [
            "report_request_sensor",
            "stale_asset_sensor",
            "reconciliation_sensor",
        ],
        "source_descriptors": [item.model_dump(mode="json") for item in SOURCE_DESCRIPTORS],
        "concurrency_pools": CONCURRENCY_POOLS,
        "required_run_tags": list(REQUIRED_RUN_TAGS),
        "run_monitoring": {"free_slots_after_run_end_seconds": 300},
    }


def export_graph_snapshot(destination: Path) -> str:
    payload = json.dumps(
        graph_snapshot(), sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    output = Path(destination)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(payload + "\n", encoding="utf-8")
    return hashlib.sha256((payload + "\n").encode()).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(export_graph_snapshot(args.output))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = ["export_graph_snapshot", "graph_snapshot"]
