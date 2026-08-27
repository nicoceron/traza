"""Operational status CLI."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from cpdi_observability.status import OPERATIONAL_QUERIES, OperationalStatusService


class SnapshotProvider:
    def __init__(self, root: Path) -> None:
        self._root = root.resolve()

    def query(self, name: str) -> Any:
        path = (self._root / f"{name}.json").resolve()
        if path.parent != self._root:
            raise ValueError("STATUS_PATH_FORBIDDEN")
        return json.loads(path.read_text(encoding="utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot-dir", type=Path, required=True)
    parser.add_argument("--query", choices=(*OPERATIONAL_QUERIES, "all"), default="all")
    args = parser.parse_args()
    status = OperationalStatusService(SnapshotProvider(args.snapshot_dir))
    result = status.all() if args.query == "all" else status.get(args.query)
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
