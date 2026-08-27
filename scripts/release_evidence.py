"""Build a canonical release manifest from validated ReleaseEvidenceInputs JSON."""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path

from cpdi_contracts import ReleaseEvidenceInputs
from cpdi_observability import ReleaseEvidenceBuilder, write_release_manifest


class FixedClock:
    def __init__(self, value: datetime) -> None:
        self._value = value

    def now_utc(self) -> datetime:
        return self._value


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--generated-at", type=datetime.fromisoformat, required=True)
    parser.add_argument("--acceptance", type=Path)
    args = parser.parse_args()
    inputs = ReleaseEvidenceInputs.model_validate_json(args.inputs.read_text(encoding="utf-8"))
    acceptance = json.loads(args.acceptance.read_text(encoding="utf-8")) if args.acceptance else {}
    generated_at = args.generated_at
    if generated_at.tzinfo is None:
        generated_at = generated_at.replace(tzinfo=UTC)
    builder = ReleaseEvidenceBuilder(FixedClock(generated_at), acceptance_summary=acceptance)
    manifest = builder.build(inputs.release_id, inputs)
    print(write_release_manifest(args.output, manifest))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
